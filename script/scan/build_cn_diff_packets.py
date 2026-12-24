"""Build PC / PS3 Chinese timelines and lightweight candidate diff packets.

Usage:
    python script/scan/build_cn_diff_packets.py --ee-dir <EE dir>

The EE directory is read-only and may also be supplied via ``WA2_ORIG_DIR``.
Inputs:
    tmp/pc_ee_timeline.json
    tmp/ps3_timeline.json
    tmp/ckgal_glyph_table.json
    tmp/ps3_glyph_table.json

Outputs:
    tmp/pc_ee_cn_timeline.json
    tmp/ps3_cn_timeline.json
    tmp/diff_packets/<script_id>.json
    tmp/diff_packets/index.json
    tmp/p2a_diff_summary.md
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import difflib
import json
import os
from pathlib import Path
import sys
import unicodedata
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.glyphmap import (
    decode_custom_bytes,
    fold_cjk_variants,
    load_glyph_table,
    tokenize_custom,
)
from tool.leafpak import KcapArchive


CONTEXT_ROWS = 5
SHARD_COUNT = 8


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def normalize_cn_key(text: str) -> str:
    """Exact-compare key ignoring whitespace, punctuation, width and CJK variants.

    For punctuation-only lines (e.g. ``………`` or ``「………」``), fall back to the
    whitespace-stripped NFKC text so identical ellipsis rows still align in LCS.
    """
    if not text:
        return ""
    norm = fold_cjk_variants(
        unicodedata.normalize("NFKC", text).replace("\\n", "").replace("\\k", "")
    )
    out: list[str] = []
    no_space: list[str] = []
    for ch in norm:
        if ch.isspace():
            continue
        no_space.append(ch)
        if unicodedata.category(ch).startswith("P"):
            continue
        out.append(ch)
    return "".join(out) if out else "".join(no_space)


def compact_value(value: Any, depth: int = 0) -> Any:
    if depth > 3:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= 80 else value[:77] + "..."
    if isinstance(value, dict):
        keep = {}
        for key in ("text", "txt_index", "name"):
            if key in value:
                keep[key] = compact_value(value[key], depth + 1)
        if keep:
            return keep
        return None
    if isinstance(value, (list, tuple)):
        return [compact_value(item, depth + 1) for item in value[:12]]
    return None


def summarize_media_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for event in events or []:
        entry: dict[str, Any] = {
            "kind": event.get("kind"),
            "fn": event.get("fn"),
        }
        args = compact_value(event.get("args"))
        if args not in (None, []):
            entry["args"] = args
        summary.append(entry)
    return summary


def voice_anchor_pairs(
    pc_rows: list[dict[str, Any]], ps3_rows: list[dict[str, Any]]
) -> list[tuple[int, int]]:
    pc_voice = [
        (idx, str(row.get("voice")))
        for idx, row in enumerate(pc_rows)
        if row.get("voice")
    ]
    ps3_voice = [
        (idx, str(row.get("voice")))
        for idx, row in enumerate(ps3_rows)
        if row.get("voice")
    ]
    if not pc_voice or not ps3_voice:
        return []
    matcher = difflib.SequenceMatcher(
        None,
        [item[1] for item in pc_voice],
        [item[1] for item in ps3_voice],
        autojunk=False,
    )
    pairs: list[tuple[int, int]] = []
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            pairs.append(
                (pc_voice[block.a + offset][0], ps3_voice[block.b + offset][0])
            )
    return pairs


def lcs_equal_unvoiced_pairs(
    pc_gap: list[int],
    ps3_gap: list[int],
    pc_rows: list[dict[str, Any]],
    ps3_rows: list[dict[str, Any]],
    pc_keys: list[str],
    ps3_keys: list[str],
) -> list[tuple[int, int]]:
    a: list[tuple[int, str]] = []
    for idx in pc_gap:
        if pc_rows[idx].get("voice"):
            continue
        key = pc_keys[idx]
        if key:
            a.append((idx, key))
    b: list[tuple[int, str]] = []
    for idx in ps3_gap:
        if ps3_rows[idx].get("voice"):
            continue
        key = ps3_keys[idx]
        if key:
            b.append((idx, key))
    if not a or not b:
        return []
    m, n = len(a), len(b)
    if m * n > 300000:
        matcher = difflib.SequenceMatcher(
            None, [item[1] for item in a], [item[1] for item in b], autojunk=False
        )
        pairs: list[tuple[int, int]] = []
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                pairs.append((a[block.a + offset][0], b[block.b + offset][0]))
        return pairs
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        ai = a[i - 1][1]
        row = dp[i]
        prev = dp[i - 1]
        for j in range(1, n + 1):
            if ai == b[j - 1][1]:
                row[j] = prev[j - 1] + 1
            elif prev[j] >= row[j - 1]:
                row[j] = prev[j]
            else:
                row[j] = row[j - 1]
    pairs = []
    i, j = m, n
    while i > 0 and j > 0:
        if a[i - 1][1] == b[j - 1][1]:
            pairs.append((a[i - 1][0], b[j - 1][0]))
            i -= 1
            j -= 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs


def chapter_of(script_id: str) -> str:
    if script_id.startswith("1"):
        return "1xxx IC"
    if script_id.startswith("2"):
        return "2xxx CC"
    if script_id.startswith("3"):
        return "3xxx Coda"
    return "其他"


def make_packet_row(
    row: dict[str, Any], side: str, metrics: tuple[int, int]
) -> dict[str, Any]:
    if side == "pc":
        return {
            "row_idx": int(row["row_idx"]),
            "kind": row.get("kind", ""),
            "speaker_jp": row.get("speaker_jp", ""),
            "text_jp": row.get("text_jp", ""),
            "speaker_cn": row.get("speaker_cn", ""),
            "text_cn": row.get("text_cn", ""),
            "voice": row.get("voice"),
            "media_events": summarize_media_events(row.get("media_events", [])),
        }
    return {
        "row_idx": int(row["row_idx"]),
        "kind": row.get("kind", ""),
        "speaker_cn": row.get("speaker_cn", ""),
        "text_cn": row.get("text_cn", ""),
        "voice": row.get("voice"),
        "media_events": summarize_media_events(row.get("media_events", [])),
    }


def build_packet_blocks(
    sid: str,
    pc_rows: list[dict[str, Any]],
    ps3_rows: list[dict[str, Any]],
    pc_keys: list[str],
    ps3_keys: list[str],
    pc_metrics: list[tuple[int, int]],
    ps3_metrics: list[tuple[int, int]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    anchors = voice_anchor_pairs(pc_rows, ps3_rows)
    anchor_set = set(anchors)
    gaps = []
    prev_pc, prev_ps3 = -1, -1
    for pc_idx, ps3_idx in anchors:
        gaps.append(
            (
                list(range(prev_pc + 1, pc_idx)),
                list(range(prev_ps3 + 1, ps3_idx)),
            )
        )
        prev_pc, prev_ps3 = pc_idx, ps3_idx
    gaps.append(
        (
            list(range(prev_pc + 1, len(pc_rows))),
            list(range(prev_ps3 + 1, len(ps3_rows))),
        )
    )
    lcs_pairs: list[tuple[int, int]] = []
    for pc_gap, ps3_gap in gaps:
        if pc_gap and ps3_gap:
            lcs_pairs.extend(
                lcs_equal_unvoiced_pairs(
                    pc_gap, ps3_gap, pc_rows, ps3_rows, pc_keys, ps3_keys
                )
            )
    lcs_set = set(lcs_pairs)
    boundaries = sorted(set(anchors) | lcs_set)
    voice_diff_pairs: set[tuple[int, int]] = set()
    retained_anchor_equal = 0
    for pair in anchors:
        pc_idx, ps3_idx = pair
        if pc_keys[pc_idx] == ps3_keys[ps3_idx]:
            retained_anchor_equal += 1
        else:
            voice_diff_pairs.add(pair)
    # LCS pairs are exact equal by construction.
    boundaries.sort()

    blocks: list[dict[str, Any]] = []
    diff_pc_mapped = 0
    diff_pc_total = 0
    diff_ps3_mapped = 0
    diff_ps3_total = 0

    def add_block(
        kind: str,
        pc_indices: list[int],
        ps3_indices: list[int],
        context_pc_start: int,
        context_pc_end: int,
        context_ps3_start: int,
        context_ps3_end: int,
    ) -> None:
        nonlocal diff_pc_mapped, diff_pc_total, diff_ps3_mapped, diff_ps3_total
        if not pc_indices and not ps3_indices:
            return
        pc_entries = [
            make_packet_row(pc_rows[i], "pc", pc_metrics[i]) for i in pc_indices
        ]
        ps3_entries = [
            make_packet_row(ps3_rows[i], "ps3", ps3_metrics[i]) for i in ps3_indices
        ]
        ctx_pc_before = [
            make_packet_row(pc_rows[i], "pc", pc_metrics[i])
            for i in range(max(0, context_pc_start - CONTEXT_ROWS), context_pc_start)
        ]
        ctx_pc_after = [
            make_packet_row(pc_rows[i], "pc", pc_metrics[i])
            for i in range(context_pc_end, min(len(pc_rows), context_pc_end + CONTEXT_ROWS))
        ]
        ctx_ps3_before = [
            make_packet_row(ps3_rows[i], "ps3", ps3_metrics[i])
            for i in range(max(0, context_ps3_start - CONTEXT_ROWS), context_ps3_start)
        ]
        ctx_ps3_after = [
            make_packet_row(ps3_rows[i], "ps3", ps3_metrics[i])
            for i in range(context_ps3_end, min(len(ps3_rows), context_ps3_end + CONTEXT_ROWS))
        ]
        pc_media: list[dict[str, Any]] = []
        for i in pc_indices:
            pc_media.extend(summarize_media_events(pc_rows[i].get("media_events", [])))
        ps3_media: list[dict[str, Any]] = []
        for i in ps3_indices:
            ps3_media.extend(summarize_media_events(ps3_rows[i].get("media_events", [])))
        for i in pc_indices:
            mapped, total = pc_metrics[i]
            diff_pc_mapped += mapped
            diff_pc_total += total
        for i in ps3_indices:
            mapped, total = ps3_metrics[i]
            diff_ps3_mapped += mapped
            diff_ps3_total += total
        blocks.append(
            {
                "block_index": len(blocks),
                "kind": kind,
                "pc_row_indices": [int(pc_rows[i]["row_idx"]) for i in pc_indices],
                "ps3_row_indices": [int(ps3_rows[i]["row_idx"]) for i in ps3_indices],
                "pc_rows": pc_entries,
                "ps3_rows": ps3_entries,
                "context_before": {"pc": ctx_pc_before, "ps3": ctx_ps3_before},
                "context_after": {"pc": ctx_pc_after, "ps3": ctx_ps3_after},
                "media_summary": {"pc": pc_media, "ps3": ps3_media},
            }
        )

    prev_pc, prev_ps3 = -1, -1
    for pc_idx, ps3_idx in boundaries:
        pc_gap = list(range(prev_pc + 1, pc_idx))
        ps3_gap = list(range(prev_ps3 + 1, ps3_idx))
        if pc_gap or ps3_gap:
            if pc_gap and ps3_gap:
                kind = "diff_gap"
            elif pc_gap:
                kind = "pc_only"
            else:
                kind = "ps3_only"
            add_block(
                kind,
                pc_gap,
                ps3_gap,
                prev_pc + 1,
                pc_idx,
                prev_ps3 + 1,
                ps3_idx,
            )
        if (pc_idx, ps3_idx) in voice_diff_pairs:
            add_block(
                "voice_match_diff",
                [pc_idx],
                [ps3_idx],
                pc_idx,
                pc_idx + 1,
                ps3_idx,
                ps3_idx + 1,
            )
        prev_pc, prev_ps3 = pc_idx, ps3_idx
    tail_pc = list(range(prev_pc + 1, len(pc_rows)))
    tail_ps3 = list(range(prev_ps3 + 1, len(ps3_rows)))
    if tail_pc or tail_ps3:
        if tail_pc and tail_ps3:
            kind = "diff_gap"
        elif tail_pc:
            kind = "pc_only"
        else:
            kind = "ps3_only"
        add_block(
            kind,
            tail_pc,
            tail_ps3,
            prev_pc + 1,
            len(pc_rows),
            prev_ps3 + 1,
            len(ps3_rows),
        )

    stats = {
        "anchor_pairs": len(anchors),
        "lcs_matched": len(lcs_set),
        "retained_anchor_equal": retained_anchor_equal,
        "voice_match_diff": len(voice_diff_pairs),
        "blocks": len(blocks),
        "block_kinds": dict(Counter(block["kind"] for block in blocks)),
        "diff_pc_mapped_2b": diff_pc_mapped,
        "diff_pc_total_2b": diff_pc_total,
        "diff_ps3_mapped_2b": diff_ps3_mapped,
        "diff_ps3_total_2b": diff_ps3_total,
    }
    return blocks, stats


def read_ckgal_fields(ckgal_path: Path) -> dict[str, list[bytes]]:
    with KcapArchive(ckgal_path) as arc:
        out: dict[str, list[bytes]] = {}
        for entry in arc.entries:
            if entry.name.lower().endswith(".txt"):
                out[entry.name[:-4]] = arc.read_entry(entry).split(b",")
        return out


def decode_ckgal_field(
    raw: bytes, table: dict[int, str]
) -> tuple[str, tuple[int, int]]:
    text, unknown = decode_custom_bytes(raw, table, tag="CK")
    tokens = tokenize_custom(raw)
    total = sum(1 for token in tokens if token >= 0x81)
    mapped = total - sum(unknown.values())
    return text, (mapped, total)


def decode_ps3_row_field(
    raw_hex: str | None, table: dict[int, str]
) -> tuple[str, tuple[int, int]]:
    if not raw_hex:
        return "", (0, 0)
    raw = bytes.fromhex(raw_hex)
    text, unknown = decode_custom_bytes(raw, table, tag="PS3")
    tokens = tokenize_custom(raw)
    total = sum(1 for token in tokens if token >= 0x81)
    mapped = total - sum(unknown.values())
    return text, (mapped, total)


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ee-dir",
        default=os.environ.get("WA2_ORIG_DIR", ""),
        help="Read-only PC EE directory containing ck-gal.pak",
    )
    parser.add_argument(
        "--timeline-pc",
        default=str(ROOT / "tmp" / "pc_ee_timeline.json"),
    )
    parser.add_argument(
        "--timeline-ps3",
        default=str(ROOT / "tmp" / "ps3_timeline.json"),
    )
    parser.add_argument(
        "--ckgal-table",
        default=str(ROOT / "tmp" / "ckgal_glyph_table.json"),
    )
    parser.add_argument(
        "--ps3-table",
        default=str(ROOT / "tmp" / "ps3_glyph_table.json"),
    )
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "tmp"),
    )
    args = parser.parse_args()
    ee_dir = Path(args.ee_dir) if args.ee_dir else None
    if ee_dir is None or not ee_dir.is_dir():
        parser.error("--ee-dir or WA2_ORIG_DIR must point to read-only EE directory")

    out_dir = Path(args.out_dir)
    packets_dir = out_dir / "diff_packets"
    packets_dir.mkdir(parents=True, exist_ok=True)

    pc_table = load_glyph_table(args.ckgal_table)
    ps3_table = load_glyph_table(args.ps3_table)
    pc_timeline = json.loads(Path(args.timeline_pc).read_text(encoding="utf-8"))
    ps3_timeline = json.loads(Path(args.timeline_ps3).read_text(encoding="utf-8"))
    ck_fields = read_ckgal_fields(ee_dir / "ck-gal.pak")

    # Build PC Chinese timeline.
    pc_cn_scripts: list[dict[str, Any]] = []
    pc_script_map: dict[str, dict[str, Any]] = {}
    pc_metrics_map: dict[str, list[tuple[int, int]]] = {}
    for pc_script in pc_timeline["scripts"]:
        sid = str(pc_script["script_id"])
        raw_fields = ck_fields.get(sid, [])
        field_cache: dict[int, tuple[str, tuple[int, int]]] = {}
        rows_out: list[dict[str, Any]] = []
        metrics: list[tuple[int, int]] = []
        for row in pc_script["rows"]:
            idx = row.get("text_index")
            if isinstance(idx, int) and 0 <= idx < len(raw_fields):
                if idx not in field_cache:
                    field_cache[idx] = decode_ckgal_field(raw_fields[idx], pc_table)
                text_cn, text_metric = field_cache[idx]
            else:
                text_cn, text_metric = "", (0, 0)
            speaker_token = row.get("speaker_token")
            if (
                isinstance(speaker_token, int)
                and 0 <= speaker_token < len(raw_fields)
            ):
                if speaker_token not in field_cache:
                    field_cache[speaker_token] = decode_ckgal_field(
                        raw_fields[speaker_token], pc_table
                    )
                speaker_cn = field_cache[speaker_token][0]
            else:
                speaker_cn = ""
            out_row = {
                "row_idx": int(row["row_idx"]),
                "kind": row.get("kind", ""),
                "speaker_jp": row.get("speaker") or "",
                "text_jp": row.get("text_jp") or "",
                "speaker_cn": speaker_cn,
                "text_cn": text_cn,
                "voice": row.get("voice"),
                "media_events": row.get("media_events") or [],
            }
            rows_out.append(out_row)
            metrics.append(text_metric)
        script_out = {"script_id": sid, "rows": rows_out}
        pc_cn_scripts.append(script_out)
        pc_script_map[sid] = script_out
        pc_metrics_map[sid] = metrics

    # Build PS3 Chinese timeline.
    ps3_cn_scripts: list[dict[str, Any]] = []
    ps3_script_map: dict[str, dict[str, Any]] = {}
    ps3_metrics_map: dict[str, list[tuple[int, int]]] = {}
    for ps3_script in ps3_timeline["scripts"]:
        sid = str(ps3_script["script_id"])
        rows_out = []
        metrics = []
        for row in ps3_script["rows"]:
            text_cn, text_metric = decode_ps3_row_field(
                row.get("text_raw_hex"), ps3_table
            )
            speaker_cn, _ = decode_ps3_row_field(
                row.get("speaker_raw_hex"), ps3_table
            )
            out_row = {
                "row_idx": int(row["row_idx"]),
                "kind": row.get("kind", ""),
                "speaker_cn": speaker_cn,
                "text_cn": text_cn,
                "voice": row.get("voice"),
                "media_events": row.get("media_events") or [],
            }
            rows_out.append(out_row)
            metrics.append(text_metric)
        script_out = {"script_id": sid, "rows": rows_out}
        ps3_cn_scripts.append(script_out)
        ps3_script_map[sid] = script_out
        ps3_metrics_map[sid] = metrics

    (out_dir / "pc_ee_cn_timeline.json").write_text(
        json.dumps(
            {
                "meta": {
                    "schema": "pc_ee_cn_timeline/v1",
                    "script_count": len(pc_cn_scripts),
                    "total_rows": sum(len(s["rows"]) for s in pc_cn_scripts),
                    "fields": [
                        "row_idx",
                        "speaker_jp",
                        "text_jp",
                        "speaker_cn",
                        "text_cn",
                        "voice",
                        "media_events",
                    ],
                },
                "scripts": pc_cn_scripts,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )
    (out_dir / "ps3_cn_timeline.json").write_text(
        json.dumps(
            {
                "meta": {
                    "schema": "ps3_cn_timeline/v1",
                    "script_count": len(ps3_cn_scripts),
                    "total_rows": sum(len(s["rows"]) for s in ps3_cn_scripts),
                    "fields": [
                        "row_idx",
                        "speaker_cn",
                        "text_cn",
                        "voice",
                        "media_events",
                    ],
                },
                "scripts": ps3_cn_scripts,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )

    # Build diff packets for the 187 common scripts.
    index_scripts: dict[str, Any] = {}
    chapter_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "scripts": 0,
            "zero_diff": 0,
            "with_candidates": 0,
            "blocks": 0,
            "kinds": Counter(),
            "pc_rows": 0,
            "ps3_rows": 0,
        }
    )
    total_blocks = 0
    total_kind_counts: Counter[str] = Counter()
    total_diff_pc_mapped = 0
    total_diff_pc_total = 0
    total_diff_ps3_mapped = 0
    total_diff_ps3_total = 0
    zero_diff_scripts: list[str] = []
    candidate_scripts: list[str] = []
    shard_scores: dict[str, float] = {}

    for pc_script in pc_cn_scripts:
        sid = str(pc_script["script_id"])
        ps3_script = ps3_script_map.get(sid)
        if ps3_script is None:
            continue
        pc_rows = pc_script["rows"]
        ps3_rows = ps3_script["rows"]
        pc_keys = [normalize_cn_key(row.get("text_cn", "")) for row in pc_rows]
        ps3_keys = [normalize_cn_key(row.get("text_cn", "")) for row in ps3_rows]
        blocks, stats = build_packet_blocks(
            sid,
            pc_rows,
            ps3_rows,
            pc_keys,
            ps3_keys,
            pc_metrics_map[sid],
            ps3_metrics_map[sid],
        )
        chapter = chapter_of(sid)
        payload = {
            "schema": "wa2_cn_diff_packet/v1",
            "script_id": sid,
            "chapter": chapter,
            "stats": stats,
            "blocks": blocks,
        }
        (packets_dir / f"{sid}.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        block_count = len(blocks)
        kind_counts = Counter(block["kind"] for block in blocks)
        is_zero = block_count == 0
        if is_zero:
            zero_diff_scripts.append(sid)
        else:
            candidate_scripts.append(sid)
            row_volume = sum(
                len(block["pc_rows"]) + len(block["ps3_rows"]) for block in blocks
            )
            shard_scores[sid] = block_count + row_volume / 20.0
        total_blocks += block_count
        total_kind_counts.update(kind_counts)
        total_diff_pc_mapped += stats["diff_pc_mapped_2b"]
        total_diff_pc_total += stats["diff_pc_total_2b"]
        total_diff_ps3_mapped += stats["diff_ps3_mapped_2b"]
        total_diff_ps3_total += stats["diff_ps3_total_2b"]

        chapter_entry = chapter_stats[chapter]
        chapter_entry["scripts"] += 1
        chapter_entry["pc_rows"] += len(pc_rows)
        chapter_entry["ps3_rows"] += len(ps3_rows)
        chapter_entry["blocks"] += block_count
        chapter_entry["kinds"].update(kind_counts)
        if is_zero:
            chapter_entry["zero_diff"] += 1
        else:
            chapter_entry["with_candidates"] += 1
        index_scripts[sid] = {
            "file": f"{sid}.json",
            "chapter": chapter,
            "pc_rows": len(pc_rows),
            "ps3_rows": len(ps3_rows),
            "anchor_pairs": stats["anchor_pairs"],
            "lcs_matched": stats["lcs_matched"],
            "blocks": block_count,
            "zero_diff": is_zero,
            "block_kinds": dict(kind_counts),
        }

    # Balanced P2-B shard suggestion (greedy LPT by workload score).
    shard_buckets: list[dict[str, Any]] = [
        {"shard": f"S{i + 1:02d}", "scripts": [], "score": 0.0, "blocks": 0}
        for i in range(SHARD_COUNT)
    ]
    for sid, score in sorted(
        shard_scores.items(), key=lambda item: (-item[1], item[0])
    ):
        target = min(shard_buckets, key=lambda item: (item["score"], item["shard"]))
        target["scripts"].append(sid)
        target["score"] += score
        target["blocks"] += index_scripts[sid]["blocks"]
    for bucket in shard_buckets:
        bucket["scripts"].sort()
        for sid in bucket["scripts"]:
            index_scripts[sid]["p2b_shard"] = bucket["shard"]

    index_doc = {
        "schema": "wa2_cn_diff_packets_index/v1",
        "meta": {
            "scripts_total": len(index_scripts),
            "scripts_zero_diff": len(zero_diff_scripts),
            "scripts_with_candidates": len(candidate_scripts),
            "total_blocks": total_blocks,
            "block_kind_counts": dict(total_kind_counts),
            "diff_region_pc_mapped_2b": total_diff_pc_mapped,
            "diff_region_pc_total_2b": total_diff_pc_total,
            "diff_region_pc_coverage": (
                total_diff_pc_mapped / total_diff_pc_total if total_diff_pc_total else 0.0
            ),
            "diff_region_ps3_mapped_2b": total_diff_ps3_mapped,
            "diff_region_ps3_total_2b": total_diff_ps3_total,
            "diff_region_ps3_coverage": (
                total_diff_ps3_mapped / total_diff_ps3_total if total_diff_ps3_total else 0.0
            ),
            "p2b_shards": [
                {
                    "shard": bucket["shard"],
                    "scripts": bucket["scripts"],
                    "blocks": bucket["blocks"],
                    "score": round(bucket["score"], 2),
                }
                for bucket in shard_buckets
            ],
        },
        "scripts": dict(sorted(index_scripts.items())),
    }
    (packets_dir / "index.json").write_text(
        json.dumps(index_doc, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    # Summary markdown.
    lines: list[str] = []
    lines.append("# P2-A 轻量中文差异包汇总（PC EE ↔ PS3）")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append(f"- 共同剧本数：{len(index_scripts)}")
    lines.append(f"- 零差异剧本数：{len(zero_diff_scripts)}")
    lines.append(f"- 有候选差异剧本数：{len(candidate_scripts)}")
    lines.append(f"- 总候选区间数：{total_blocks}")
    lines.append(
        "- 区间类型："
        + ", ".join(
            f"{kind}={count}" for kind, count in sorted(total_kind_counts.items())
        )
    )
    lines.append(
        f"- 差异区 PC 2字节字符覆盖率：{total_diff_pc_mapped}/{total_diff_pc_total} = "
        f"{(total_diff_pc_mapped / total_diff_pc_total * 100) if total_diff_pc_total else 0.0:.4f}%"
    )
    lines.append(
        f"- 差异区 PS3 2字节字符覆盖率：{total_diff_ps3_mapped}/{total_diff_ps3_total} = "
        f"{(total_diff_ps3_mapped / total_diff_ps3_total * 100) if total_diff_ps3_total else 0.0:.4f}%"
    )
    lines.append("")
    lines.append("## 按章节统计")
    lines.append("")
    lines.append(
        "| 章节 | 剧本数 | 零差异 | 有候选差异 | PC行 | PS3行 | 候选区间 | pc_only | ps3_only | diff_gap | voice_match_diff |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    order = ["1xxx IC", "2xxx CC", "3xxx Coda", "其他"]
    for chapter in order:
        if chapter not in chapter_stats:
            continue
        entry = chapter_stats[chapter]
        kinds = entry["kinds"]
        lines.append(
            f"| {chapter} | {entry['scripts']} | {entry['zero_diff']} | "
            f"{entry['with_candidates']} | {entry['pc_rows']} | {entry['ps3_rows']} | "
            f"{entry['blocks']} | {kinds.get('pc_only', 0)} | {kinds.get('ps3_only', 0)} | "
            f"{kinds.get('diff_gap', 0)} | {kinds.get('voice_match_diff', 0)} |"
        )
    lines.append("")
    lines.append("## 有候选差异剧本")
    lines.append("")
    lines.append("| 剧本 | 章节 | 候选区间 | pc_only | ps3_only | diff_gap | voice_match_diff | P2-B 分片 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---|")
    for sid in sorted(candidate_scripts):
        info = index_scripts[sid]
        kinds = info["block_kinds"]
        lines.append(
            f"| {sid} | {info['chapter']} | {info['blocks']} | "
            f"{kinds.get('pc_only', 0)} | {kinds.get('ps3_only', 0)} | "
            f"{kinds.get('diff_gap', 0)} | {kinds.get('voice_match_diff', 0)} | "
            f"{info.get('p2b_shard', '')} |"
        )
    lines.append("")
    lines.append("## 零差异剧本")
    lines.append("")
    lines.append(", ".join(sorted(zero_diff_scripts)) if zero_diff_scripts else "（无）")
    lines.append("")
    lines.append("## P2-B 并行 subagent 分片建议")
    lines.append("")
    lines.append(
        f"按工作量均衡（LPT 贪心，score = 候选区间数 + 差异行数/20）划分为 {SHARD_COUNT} 个分片；零差异剧本不进入语义判读。"
    )
    lines.append("")
    lines.append("| 分片 | 剧本数 | 候选区间 | 工作量评分 | 剧本列表 |")
    lines.append("|---|---:|---:|---:|---|")
    for bucket in shard_buckets:
        lines.append(
            f"| {bucket['shard']} | {len(bucket['scripts'])} | {bucket['blocks']} | "
            f"{bucket['score']:.1f} | {', '.join(bucket['scripts'])} |"
        )
    lines.append("")
    (out_dir / "p2a_diff_summary.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    print("PC timelines:", len(pc_cn_scripts), "scripts")
    print("PS3 timelines:", len(ps3_cn_scripts), "scripts")
    print(
        f"Scripts: {len(index_scripts)}, zero-diff: {len(zero_diff_scripts)}, "
        f"with candidates: {len(candidate_scripts)}"
    )
    print("Total blocks:", total_blocks, dict(total_kind_counts))
    print(
        f"Diff-region coverage: PC={total_diff_pc_mapped}/{total_diff_pc_total}, "
        f"PS3={total_diff_ps3_mapped}/{total_diff_ps3_total}"
    )


if __name__ == "__main__":
    main()
