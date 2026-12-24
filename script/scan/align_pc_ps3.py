"""Align PC EE script rows to PS3 rows using voice anchors + Japanese text LCS.

Usage:
    python script/scan/align_pc_ps3.py

Inputs default to ``tmp/pc_ee_timeline.json`` and ``tmp/ps3_timeline.json``.
Outputs ``resource/pc_ps3_carrier_map.json`` and
``tmp/pc_ps3_align_report.md``.

The alignment axis is strictly the original voice identifiers plus Japanese
source text (with ``<Rkanji|ruby>`` shells normalized to ``kanji``). Chinese /
English translations are never used for ordering. If the PS3 timeline reports
that its ``.txt`` is not original Japanese (e.g. a glyph-code patched build),
the script emits a clearly marked degraded carrier map with voice anchors only
and ``text_anchor_count == 0``.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import difflib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


RUBY_RE = re.compile(r"<R([^|>]+)\|[^>]*>")
WHITESPACE_RE = re.compile(r"\s+")
DEFAULT_MIN_SIMILARITY = 0.85
VOICE_MATCH_BLOCK = 3


def normalize_jp(text: str | None) -> str | None:
    if text is None:
        return None
    text = RUBY_RE.sub(r"\1", text)
    text = WHITESPACE_RE.sub("", text)
    return text


def _similarity(a: str | None, b: str | None, cache: dict[tuple[str, str], float]) -> float:
    if a is None or b is None:
        return 0.0
    if a == b:
        return 1.0 if a else 0.0
    if not a or not b:
        return 0.0
    la, lb = len(a), len(b)
    if min(la, lb) / max(la, lb) < 0.2:
        return 0.0
    key = (a, b) if a <= b else (b, a)
    cached = cache.get(key)
    if cached is not None:
        return cached
    ratio = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    cache[key] = ratio
    return ratio


def voice_anchor_pairs(
    pc_rows: list[dict[str, Any]], ps3_rows: list[dict[str, Any]]
) -> list[tuple[int, int]]:
    """Order-preserving exact voice filename matches via SequenceMatcher."""
    pc_voice_rows = [
        (idx, str(row["voice"])) for idx, row in enumerate(pc_rows) if row.get("voice")
    ]
    ps3_voice_rows = [
        (idx, str(row["voice"])) for idx, row in enumerate(ps3_rows) if row.get("voice")
    ]
    if not pc_voice_rows or not ps3_voice_rows:
        return []
    pc_tokens = [token for _, token in pc_voice_rows]
    ps3_tokens = [token for _, token in ps3_voice_rows]
    matcher = difflib.SequenceMatcher(None, pc_tokens, ps3_tokens, autojunk=False)
    pairs: list[tuple[int, int]] = []
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            pc_idx = pc_voice_rows[block.a + offset][0]
            ps3_idx = ps3_voice_rows[block.b + offset][0]
            pairs.append((pc_idx, ps3_idx))
    return pairs


def align_text_gap(
    pc_rows: list[dict[str, Any]],
    ps3_rows: list[dict[str, Any]],
    pc_start: int,
    pc_end: int,
    ps3_start: int,
    ps3_end: int,
    min_similarity: float,
    sim_cache: dict[tuple[str, str], float],
) -> list[tuple[int, int, float]]:
    """Needleman-Wunsch alignment inside one gap, returning matched pairs."""
    n = pc_end - pc_start
    m = ps3_end - ps3_start
    if n <= 0 or m <= 0:
        return []
    pc_norm = [normalize_jp(pc_rows[pc_start + i].get("text_jp")) for i in range(n)]
    ps3_norm = [normalize_jp(ps3_rows[ps3_start + j].get("text_jp")) for j in range(m)]
    if n * m > 400_000:
        # Very large unanchored gaps fall back to exact text LCS blocks.
        matcher = difflib.SequenceMatcher(
            None, [x or "" for x in pc_norm], [x or "" for x in ps3_norm], autojunk=False
        )
        pairs: list[tuple[int, int, float]] = []
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                a = pc_norm[block.a + offset]
                if a:
                    pairs.append(
                        (pc_start + block.a + offset, ps3_start + block.b + offset, 1.0)
                    )
        return pairs

    neg = -10**9
    dp = [[neg] * (m + 1) for _ in range(n + 1)]
    trace = [[0] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0
    for i in range(1, n + 1):
        dp[i][0] = -i
        trace[i][0] = 2
    for j in range(1, m + 1):
        dp[0][j] = -j
        trace[0][j] = 3
    sims = [[0.0] * m for _ in range(n)]
    for i in range(1, n + 1):
        a = pc_norm[i - 1]
        for j in range(1, m + 1):
            b = ps3_norm[j - 1]
            best = dp[i - 1][j] - 1
            direction = 2
            left = dp[i][j - 1] - 1
            if left > best:
                best = left
                direction = 3
            if a and b:
                ratio = _similarity(a, b, sim_cache)
                sims[i - 1][j - 1] = ratio
                if ratio >= min_similarity:
                    score = 4 if ratio == 1.0 else 2
                    diag = dp[i - 1][j - 1] + score
                    if diag >= best:
                        best = diag
                        direction = 1
            dp[i][j] = best
            trace[i][j] = direction

    pairs: list[tuple[int, int, float]] = []
    i, j = n, m
    while i > 0 or j > 0:
        direction = trace[i][j]
        if direction == 1 and i > 0 and j > 0:
            pairs.append((pc_start + i - 1, ps3_start + j - 1, sims[i - 1][j - 1]))
            i -= 1
            j -= 1
        elif direction == 2 and i > 0:
            i -= 1
        elif direction == 3 and j > 0:
            j -= 1
        elif i > 0:
            i -= 1
        elif j > 0:
            j -= 1
        else:
            break
    pairs.reverse()
    return pairs


@dataclass
class MatchEntry:
    pc_idx: int
    ps3_idx: int
    basis: str
    source: str
    similarity: float | None
    suspect_reason: str | None


def build_script_alignment(
    script_id: str,
    pc_script: dict[str, Any],
    ps3_script: dict[str, Any],
    ps3_text_available: bool,
    min_similarity: float,
    sim_cache: dict[tuple[str, str], float],
) -> dict[str, Any]:
    pc_rows = pc_script["rows"]
    ps3_rows = ps3_script["rows"]
    voice_pairs = voice_anchor_pairs(pc_rows, ps3_rows)

    matches: list[MatchEntry] = []
    for pc_idx, ps3_idx in voice_pairs:
        if ps3_text_available:
            sim = _similarity(
                normalize_jp(pc_rows[pc_idx].get("text_jp")),
                normalize_jp(ps3_rows[ps3_idx].get("text_jp")),
                sim_cache,
            )
            basis = "voice+text" if sim >= min_similarity else "voice"
            suspect_reason = None if sim >= min_similarity else "low_text_similarity"
            matches.append(
                MatchEntry(pc_idx, ps3_idx, basis, "voice", sim, suspect_reason)
            )
        else:
            matches.append(
                MatchEntry(
                    pc_idx,
                    ps3_idx,
                    "voice",
                    "voice",
                    None,
                    "text_verification_unavailable",
                )
            )

    if ps3_text_available:
        boundaries: list[tuple[int, int]] = [(-1, -1)]
        boundaries.extend(voice_pairs)
        boundaries.append((len(pc_rows), len(ps3_rows)))
        for (p_prev, k_prev), (p_next, k_next) in zip(boundaries, boundaries[1:]):
            p0 = p_prev + 1
            p1 = p_next
            k0 = k_prev + 1
            k1 = k_next
            pairs = align_text_gap(
                pc_rows,
                ps3_rows,
                p0,
                p1,
                k0,
                k1,
                min_similarity,
                sim_cache,
            )
            for pc_idx, ps3_idx, sim in pairs:
                pc_voice = pc_rows[pc_idx].get("voice")
                ps3_voice = ps3_rows[ps3_idx].get("voice")
                suspect_reason = None
                basis = "text"
                if pc_voice and ps3_voice and pc_voice == ps3_voice:
                    basis = "voice+text"
                elif pc_voice and ps3_voice and pc_voice != ps3_voice:
                    suspect_reason = "voice_mismatch"
                if sim < min_similarity:
                    suspect_reason = suspect_reason or "low_text_similarity"
                matches.append(
                    MatchEntry(pc_idx, ps3_idx, basis, "text", sim, suspect_reason)
                )

    matches.sort(key=lambda item: (item.pc_idx, item.ps3_idx))
    # Drop any accidental duplicate/conflicting pairs, keeping the first.
    seen_pc: set[int] = set()
    seen_ps3: set[int] = set()
    filtered: list[MatchEntry] = []
    for entry in matches:
        if entry.pc_idx in seen_pc or entry.ps3_idx in seen_ps3:
            continue
        seen_pc.add(entry.pc_idx)
        seen_ps3.add(entry.ps3_idx)
        filtered.append(entry)
    matches = filtered

    blocks: list[dict[str, Any]] = []
    pc_cursor = 0
    ps3_cursor = 0

    def emit_gap(p0: int, p1: int, k0: int, k1: int) -> None:
        if p0 >= p1 and k0 >= k1:
            return
        if p0 < p1 and k0 < k1:
            kind = "diff_gap"
        elif p0 < p1:
            kind = "pc_only"
        else:
            kind = "ps3_only"
        blocks.append(
            {
                "kind": kind,
                "pc_range": [p0, p1],
                "ps3_range": [k0, k1],
                "anchor_basis": "none",
                "content_suspect": False,
                "suspect_pairs": [],
                "relocated_hits": [],
            }
        )

    i = 0
    while i < len(matches):
        entry = matches[i]
        emit_gap(pc_cursor, entry.pc_idx, ps3_cursor, entry.ps3_idx)
        run_start = entry
        run_entries = [entry]
        j = i + 1
        while j < len(matches):
            prev = matches[j - 1]
            current = matches[j]
            if (
                current.pc_idx == prev.pc_idx + 1
                and current.ps3_idx == prev.ps3_idx + 1
                and current.basis == entry.basis
            ):
                run_entries.append(current)
                j += 1
            else:
                break
        last = run_entries[-1]
        suspect_pairs = []
        for item in run_entries:
            if item.suspect_reason:
                pc_row = pc_rows[item.pc_idx]
                ps3_row = ps3_rows[item.ps3_idx]
                suspect_pairs.append(
                    {
                        "pc_row_idx": item.pc_idx,
                        "ps3_row_idx": item.ps3_idx,
                        "reason": item.suspect_reason,
                        "similarity": item.similarity,
                        "pc_voice": pc_row.get("voice"),
                        "ps3_voice": ps3_row.get("voice"),
                    }
                )
        blocks.append(
            {
                "kind": "match",
                "pc_range": [run_start.pc_idx, last.pc_idx + 1],
                "ps3_range": [run_start.ps3_idx, last.ps3_idx + 1],
                "anchor_basis": entry.basis,
                "content_suspect": bool(suspect_pairs),
                "suspect_pairs": suspect_pairs,
                "relocated_hits": [],
            }
        )
        pc_cursor = last.pc_idx + 1
        ps3_cursor = last.ps3_idx + 1
        i = j

    emit_gap(pc_cursor, len(pc_rows), ps3_cursor, len(ps3_rows))

    voice_anchor_count = sum(1 for m in matches if "voice" in m.basis)
    text_anchor_count = sum(1 for m in matches if m.basis == "text")
    suspect_count = sum(1 for block in blocks if block["content_suspect"])
    return {
        "pc_rows": len(pc_rows),
        "ps3_rows": len(ps3_rows),
        "anchor_count": len(matches),
        "voice_anchor_count": voice_anchor_count,
        "text_anchor_count": text_anchor_count,
        "content_suspect": suspect_count,
        "content_suspect_count": suspect_count,
        "relocated_hits_count": 0,
        "blocks": blocks,
    }


def _contiguous_runs(indices: list[int]) -> list[tuple[int, int]]:
    if not indices:
        return []
    runs: list[tuple[int, int]] = []
    start = prev = indices[0]
    for value in indices[1:]:
        if value == prev + 1:
            prev = value
            continue
        runs.append((start, prev))
        start = prev = value
    runs.append((start, prev))
    return runs


def add_relocated_hits(
    script_id: str,
    alignment: dict[str, Any],
    pc_rows: list[dict[str, Any]],
    ps3_index: dict[str, list[tuple[str, int]]],
) -> int:
    hit_rows = 0
    for block in alignment["blocks"]:
        if block["kind"] not in ("pc_only", "diff_gap"):
            continue
        hits_for_block: list[dict[str, Any]] = []
        p0, p1 = block["pc_range"]
        for pc_row_idx in range(p0, p1):
            norm = normalize_jp(pc_rows[pc_row_idx].get("text_jp"))
            if not norm or len(norm) < 4:
                continue
            targets = ps3_index.get(norm)
            if not targets:
                continue
            hit_rows += 1
            selected = targets[:20]
            hits_for_block.append(
                {
                    "pc_row_idx": pc_row_idx,
                    "text_preview": norm[:60],
                    "hit_count": len(targets),
                    "hits": [
                        {
                            "script_id": target_script,
                            "ps3_row_idx": target_row,
                            "scope": "same_script"
                            if target_script == script_id
                            else "cross_script",
                        }
                        for target_script, target_row in selected
                    ],
                }
            )
        block["relocated_hits"] = hits_for_block
    return hit_rows


def chapter_of(script_id: str) -> str:
    if script_id.startswith("1"):
        return "1xxx IC"
    if script_id.startswith("2"):
        return "2xxx CC"
    if script_id.startswith("3"):
        return "3xxx Coda"
    if script_id.startswith("4") or script_id.startswith("5") or script_id.startswith("9"):
        return "其他 (4xxx/5xxx/9xxx/catch/LF3)"
    return "其他 (4xxx/5xxx/9xxx/catch/LF3)"


def write_report(
    report_path: Path,
    meta: dict[str, Any],
    scripts: dict[str, dict[str, Any]],
    ps3_only_scripts: list[str],
) -> None:
    lines: list[str] = []
    lines.append("# PC EE ↔ PS3 双锚点承载图对齐报告\n")
    lines.append(
        f"- **状态**：{'⚠️ DEGRADED（PS3 文本非日文原文，仅语音锚点）' if meta['degraded'] else '✅ 双锚点（语音 + 日文原文 LCS）'}\n"
    )
    lines.append(f"- **PC 剧本数**：{meta['pc_script_count']}\n")
    lines.append(f"- **PS3 剧本数**：{meta['ps3_script_count']}\n")
    lines.append(f"- **共有剧本数**：{meta['common_script_count']}\n")
    lines.append(f"- **仅 PC 剧本**：{', '.join(meta['pc_only_scripts']) or '无'}\n")
    lines.append(f"- **仅 PS3 剧本**：{', '.join(ps3_only_scripts) or '无'}\n")
    counts = meta["counts"]
    lines.append(
        f"- **总计**：PC 行 {counts['pc_rows']} / PS3 行 {counts['ps3_rows']} / "
        f"匹配锚点 {counts['anchor_count']}（语音 {counts['voice_anchor_count']}，"
        f"日文文本 {counts['text_anchor_count']}）/ 块 {counts['block_count']} / "
        f"content_suspect 块 {counts['content_suspect_blocks']} / "
        f"relocated_hit 行 {counts['relocated_hit_rows']}\n"
    )
    if meta["degraded"]:
        lines.append(
            f"> **输入异常**：{meta['degraded_reason']} 因此本次未使用任何译文做文本定序，"
            "仅保留严格精确的语音文件名锚点；非锚点区间一律输出 `diff_gap`/`pc_only`/`ps3_only`，"
            "不宣称日文文本已对齐。`match` 块因文本无法复核全部标为 `content_suspect=true`。\n"
        )
    lines.append("\n## 按章节汇总\n")
    lines.append(
        "| 章节 | 剧本数 | PC 行 | PS3 行 | 净差(PC-PS3) | match 块 | pc_only 块 | "
        "ps3_only 块 | diff_gap 块 | content_suspect 块 | relocated_hit 行 |\n"
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n"
    )
    chapter_stats: dict[str, dict[str, int]] = {}
    for script_id, entry in scripts.items():
        chapter = chapter_of(script_id)
        stats = chapter_stats.setdefault(
            chapter,
            {
                "scripts": 0,
                "pc_rows": 0,
                "ps3_rows": 0,
                "match": 0,
                "pc_only": 0,
                "ps3_only": 0,
                "diff_gap": 0,
                "suspect": 0,
                "relocated": 0,
            },
        )
        stats["scripts"] += 1
        stats["pc_rows"] += entry["pc_rows"]
        stats["ps3_rows"] += entry["ps3_rows"]
        for block in entry["blocks"]:
            kind = block["kind"]
            if kind in ("match", "pc_only", "ps3_only", "diff_gap"):
                stats[kind] += 1
            if block.get("content_suspect"):
                stats["suspect"] += 1
            stats["relocated"] += len(block.get("relocated_hits", []))
    for chapter in sorted(chapter_stats):
        st = chapter_stats[chapter]
        lines.append(
            f"| {chapter} | {st['scripts']} | {st['pc_rows']} | {st['ps3_rows']} | "
            f"{st['pc_rows'] - st['ps3_rows']} | {st['match']} | {st['pc_only']} | "
            f"{st['ps3_only']} | {st['diff_gap']} | {st['suspect']} | {st['relocated']} |\n"
        )
    lines.append("\n## 逐剧本明细\n")
    lines.append(
        "| script | PC 行 | PS3 行 | 净差 | match | pc_only | ps3_only | diff_gap | "
        "内容可疑块 | relocated_hit 行 |\n"
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n"
    )
    for script_id in sorted(scripts):
        entry = scripts[script_id]
        kinds = {"match": 0, "pc_only": 0, "ps3_only": 0, "diff_gap": 0}
        relocated = 0
        for block in entry["blocks"]:
            kinds[block["kind"]] = kinds.get(block["kind"], 0) + 1
            relocated += len(block.get("relocated_hits", []))
        lines.append(
            f"| {script_id} | {entry['pc_rows']} | {entry['ps3_rows']} | "
            f"{entry['pc_rows'] - entry['ps3_rows']} | {kinds['match']} | "
            f"{kinds['pc_only']} | {kinds['ps3_only']} | {kinds['diff_gap']} | "
            f"{entry['content_suspect_count']} | {relocated} |\n"
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pc-timeline", default="tmp/pc_ee_timeline.json")
    ap.add_argument("--ps3-timeline", default="tmp/ps3_timeline.json")
    ap.add_argument("--out", default="resource/pc_ps3_carrier_map.json")
    ap.add_argument("--report", default="tmp/pc_ps3_align_report.md")
    ap.add_argument("--min-similarity", type=float, default=DEFAULT_MIN_SIMILARITY)
    args = ap.parse_args()

    pc_data = json.loads(Path(args.pc_timeline).read_text(encoding="utf-8"))
    ps3_data = json.loads(Path(args.ps3_timeline).read_text(encoding="utf-8"))
    pc_scripts = {s["script_id"]: s for s in pc_data["scripts"]}
    ps3_scripts = {s["script_id"]: s for s in ps3_data["scripts"]}
    pc_ids = set(pc_scripts)
    ps3_ids = set(ps3_scripts)
    common = sorted(pc_ids & ps3_ids)
    pc_only = sorted(pc_ids - ps3_ids)
    ps3_only = sorted(ps3_ids - pc_ids)

    ps3_text_available = bool(ps3_data.get("meta", {}).get("text_jp_available", False))
    degraded_reason = ""
    if not ps3_text_available:
        degraded_reason = (
            "PS3 timeline .txt is not CP932 Japanese (patched glyph-code Chinese text; "
            "hiragana_ratio="
            f"{ps3_data.get('meta', {}).get('hiragana_ratio')!r}, "
            "invalid_cp932_fields="
            f"{ps3_data.get('meta', {}).get('total_cp932_invalid_fields')!r})."
        )

    sim_cache: dict[tuple[str, str], float] = {}
    ps3_index: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for script_id, script in ps3_scripts.items():
        for row in script["rows"]:
            norm = normalize_jp(row.get("text_jp"))
            if norm and len(norm) >= 4:
                ps3_index[norm].append((script_id, int(row["row_idx"])))

    result_scripts: dict[str, dict[str, Any]] = {}
    total_pc_rows = 0
    total_ps3_rows = 0
    total_voice_anchors = 0
    total_text_anchors = 0
    total_blocks = 0
    total_suspect = 0
    total_relocated = 0

    japanese_common_scripts: list[str] = []
    for script_id in common:
        script_text_available = bool(
            ps3_scripts[script_id].get("text_jp_available", ps3_text_available)
        )
        if script_text_available:
            japanese_common_scripts.append(script_id)
        alignment = build_script_alignment(
            script_id,
            pc_scripts[script_id],
            ps3_scripts[script_id],
            script_text_available,
            args.min_similarity,
            sim_cache,
        )
        if ps3_index:
            relocated = add_relocated_hits(
                script_id,
                alignment,
                pc_scripts[script_id]["rows"],
                ps3_index,
            )
            alignment["relocated_hits_count"] = relocated
        result_scripts[script_id] = alignment
        total_pc_rows += alignment["pc_rows"]
        total_ps3_rows += alignment["ps3_rows"]
        total_voice_anchors += alignment["voice_anchor_count"]
        total_text_anchors += alignment["text_anchor_count"]
        total_blocks += len(alignment["blocks"])
        total_suspect += alignment["content_suspect_count"]
        total_relocated += alignment["relocated_hits_count"]

    meta = {
        "schema": "pc_ps3_carrier_map/v1",
        "generator": "script/scan/align_pc_ps3.py",
        "pc_timeline_schema": pc_data.get("meta", {}).get("schema"),
        "ps3_timeline_schema": ps3_data.get("meta", {}).get("schema"),
        "pc_script_count": len(pc_ids),
        "ps3_script_count": len(ps3_ids),
        "common_script_count": len(common),
        "common_scripts": common,
        "pc_only_scripts": pc_only,
        "ps3_only_scripts": ps3_only,
        "ps3_text_available": ps3_text_available,
        "degraded": not ps3_text_available,
        "degraded_reason": degraded_reason,
        "alignment_method": (
            "voice_anchor + jp_text_lcs"
            if ps3_text_available
            else (
                "voice_anchor + partial_jp_text_lcs_degraded"
                if total_text_anchors > 0
                else "voice_anchor_only_degraded_ps3_text_unavailable"
            )
        ),
        "japanese_text_available_scripts": japanese_common_scripts,
        "voice_anchor_method": "order-preserving exact voice filename match (SequenceMatcher)",
        "text_anchor_method": (
            "Needleman-Wunsch after <Rkanji|ruby> -> kanji and whitespace removal; "
            f"similarity >= {args.min_similarity}"
            if ps3_text_available
            else "unavailable (PS3 .txt is not original Japanese; translations forbidden)"
        ),
        "text_normalization": "<Rkanji|ruby> -> kanji; all whitespace removed",
        "min_similarity": args.min_similarity,
        "counts": {
            "scripts": len(common),
            "pc_rows": total_pc_rows,
            "ps3_rows": total_ps3_rows,
            "voice_anchor_count": total_voice_anchors,
            "text_anchor_count": total_text_anchors,
            "anchor_count": total_voice_anchors + total_text_anchors,
            "block_count": total_blocks,
            "content_suspect_blocks": total_suspect,
            "relocated_hit_rows": total_relocated,
        },
        "field_notes": {
            "blocks": (
                "ordered non-overlapping half-open ranges covering [0, pc_rows) and "
                "[0, ps3_rows); kind in match/pc_only/ps3_only/diff_gap"
            ),
            "match": "r1-r0 == k1-k0 > 0; anchor_basis voice/voice+text/text",
            "pc_only": "pc_range non-empty, ps3_range empty",
            "ps3_only": "pc_range empty, ps3_range non-empty",
            "diff_gap": "both ranges non-empty; rows not matched by a valid anchor",
            "content_suspect": (
                "true when a match pair has voice mismatch, low text similarity, or "
                "(in degraded mode) text cannot be verified"
            ),
            "relocated_hits": (
                "normalized Japanese PC row texts from pc_only/diff_gap that also occur "
                "in PS3 rows (same or other script); unavailable in degraded mode"
            ),
        },
        "notes": [
            "Chinese/English translations are never used as alignment keys.",
            "PS3 .txt must be authentic CP932 Japanese for full dual-anchor P1-C acceptance.",
            "Only scripts whose PS3 .txt passed CP932 Japanese detection participate in text anchors.",
        ],
    }
    payload = {"meta": meta, "scripts": result_scripts}
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    write_report(Path(args.report), meta, result_scripts, ps3_only)
    print(
        f"aligned common scripts: {len(common)} | pc_rows={total_pc_rows} "
        f"ps3_rows={total_ps3_rows} anchors={total_voice_anchors + total_text_anchors} "
        f"(voice={total_voice_anchors}, text={total_text_anchors}) "
        f"blocks={total_blocks} suspect_blocks={total_suspect} "
        f"relocated_rows={total_relocated}"
    )
    if not ps3_text_available:
        print("WARNING: DEGRADED voice-anchor-only map — " + degraded_reason)
    print(f"wrote {out_path} and {args.report}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
