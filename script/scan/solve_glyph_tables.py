"""Solve PC CK-GAL and PS3 Chinese glyph-code tables from read-only inputs.

Usage:
    python script/scan/solve_glyph_tables.py --ee-dir <EE dir>

The EE directory is read-only and may also be supplied via ``WA2_ORIG_DIR``.
Inputs under ``tmp/`` are produced by the earlier scan stage:
``wa2_zh_ref/scripts/main/*.jsonl``, ``pc_ee_timeline.json``,
``ps3_timeline.json`` and ``EBOOT.ELF``.

Outputs:
    tmp/ckgal_glyph_table.json
    tmp/ps3_glyph_table.json
    tmp/glyph_decode_audit.md
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import difflib
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import unicodedata
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.glyphmap import (
    decode_custom_bytes,
    decode_tokens,
    fold_cjk_variants,
    tokenize_custom,
)
from tool.leafpak import KcapArchive


EBOOT_VALID_TABLE_OFFSET = 0x120D00
SAMPLE_SCRIPTS = ("1001", "1002", "2001", "2031", "3001")
SAMPLE_ROWS = 20


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def fingerprint(text: str) -> str:
    """Same normalized SHA-256 fingerprint used by wa2_zh_ref locate.py."""
    text = unicodedata.normalize("NFKC", text).replace("\\n", "")
    text = "".join(text.split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_fp(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\\n", "")
    return "".join(text.split())


def read_archive_txt_tokens(path: Path) -> dict[str, list[list[int]]]:
    with KcapArchive(path) as arc:
        out: dict[str, list[list[int]]] = {}
        for entry in arc.entries:
            if entry.name.lower().endswith(".txt"):
                raw_fields = arc.read_entry(entry).split(b",")
                out[entry.name[:-4]] = [
                    tokenize_custom(field) for field in raw_fields
                ]
        return out


def read_archive_txt_field_counts(path: Path) -> dict[str, int]:
    with KcapArchive(path) as arc:
        out: dict[str, int] = {}
        for entry in arc.entries:
            if entry.name.lower().endswith(".txt"):
                out[entry.name[:-4]] = len(
                    arc.read_entry(entry).split(b",")
                )
        return out


def load_zh_ref_rows(
    ref_dir: Path, ck_tokens: dict[str, list[list[int]]]
) -> list[tuple[str, int, list[int], str, str, bool]]:
    rows: list[tuple[str, int, list[int], str, str, bool]] = []
    main_dir = ref_dir / "scripts" / "main"
    for jf in sorted(main_dir.glob("*.jsonl")):
        sid = jf.stem
        fields = ck_tokens.get(sid)
        if not fields:
            continue
        with jf.open(encoding="utf-8") as fp:
            for line in fp:
                if not line.strip():
                    continue
                row = json.loads(line)
                idx = int(row["i"])
                if idx < 0 or idx >= len(fields):
                    continue
                zh = str(row["zh"])
                key = str(row["old_zh_key"])
                verified = fingerprint(zh) == key
                rows.append((sid, idx, fields[idx], zh, key, verified))
    return rows


def solve_pc_table(
    rows: list[tuple[str, int, list[int], str, str, bool]]
) -> tuple[dict[int, str], dict[int, str], dict[str, Any]]:
    verified_stats: dict[int, Counter[str]] = defaultdict(Counter)
    for _sid, _idx, tokens, zh, _key, verified in rows:
        if not verified or len(tokens) != len(zh):
            continue
        for token, ch in zip(tokens, zh):
            if token >= 0x81:
                verified_stats[token][ch] += 1

    table: dict[int, str] = {}
    provenance: dict[int, str] = {}
    conflicts: dict[str, Any] = {}
    for code, counter in verified_stats.items():
        ranked = counter.most_common()
        table[code] = ranked[0][0]
        provenance[code] = "verified_equal"
        if len(ranked) > 1:
            conflicts[f"{code:04x}"] = {
                "chosen": ranked[0][0],
                "counts": {ch: count for ch, count in ranked},
                "note": "NFKC-equivalent variants in hash-verified rows",
            }

    # Hash-verified equal-length rows containing unverified/revised text:
    # candidate chars come from the revised zh at equal positions, and the
    # whole decoded old sentence must match old_zh_key before acceptance.
    candidate_rows = [
        row
        for row in rows
        if len(row[2]) == len(row[3])
        and any(token >= 0x81 and token not in table for token in row[2])
    ]
    for _ in range(6):
        added = 0
        for _sid, _idx, tokens, zh, key, _verified in candidate_rows:
            if not any(token >= 0x81 and token not in table for token in tokens):
                continue
            candidates: dict[int, str] = {}
            bad = False
            for token, ch in zip(tokens, zh):
                if token < 0x81 or token in table:
                    continue
                if token in candidates and candidates[token] != ch:
                    bad = True
                    break
                candidates[token] = ch
            if bad or not candidates:
                continue
            chars: list[str] = []
            for token, ch in zip(tokens, zh):
                if token < 0x81:
                    chars.append(chr(token))
                else:
                    value = table.get(token)
                    chars.append(value if value is not None else candidates[token])
            if fingerprint("".join(chars)) == key:
                for token, ch in candidates.items():
                    if token not in table:
                        table[token] = ch
                        provenance[token] = "hash_candidate_row"
                        added += 1
        if not added:
            break

    # Bounded single-unknown hash recovery: for a row where every other
    # token is already mapped, test a finite Unicode alphabet against the
    # row's old_zh_key.  A candidate is only accepted on exact SHA-256 hit.
    # Only rows containing unresolved codes are indexed, and rows are queued
    # when their distinct unknown-code count drops to one.
    candidate_bytes = build_candidate_bytes(rows)
    unknown_rows: list[tuple[int, set[int]]] = []
    rows_by_code: dict[int, list[int]] = defaultdict(list)
    for row_index, (_sid, _idx, tokens, _zh, _key, _verified) in enumerate(rows):
        unknown = {
            token for token in tokens if token >= 0x81 and token not in table
        }
        if not unknown:
            continue
        local_index = len(unknown_rows)
        unknown_rows.append((row_index, unknown))
        for code in unknown:
            rows_by_code[code].append(local_index)

    queue = [
        local_index
        for local_index, (_row_index, unknown) in enumerate(unknown_rows)
        if len(unknown) == 1
    ]
    queued: set[int] = set(queue)
    tried_codes: set[int] = set()
    head = 0
    while head < len(queue):
        local_index = queue[head]
        head += 1
        row_index, unknown = unknown_rows[local_index]
        if len(unknown) != 1:
            continue
        code = next(iter(unknown))
        if code in table or code in tried_codes:
            continue
        _sid, _idx, tokens, _zh, key, _verified = rows[row_index]
        parts: list[bytes] = []
        current: list[str] = []
        for token in tokens:
            if token < 0x81:
                current.append(chr(token))
            else:
                value = table.get(token)
                if value is None:
                    parts.append(normalize_fp("".join(current)).encode("utf-8"))
                    current = []
                else:
                    current.append(value)
        parts.append(normalize_fp("".join(current)).encode("utf-8"))
        target = bytes.fromhex(key)
        found = search_single_candidate(parts, candidate_bytes, target)
        accepted = False
        if found is not None:
            decoded = "".join(
                chr(token)
                if token < 0x81
                else (found if token == code else table[token])
                for token in tokens
            )
            if fingerprint(decoded) == key:
                table[code] = found
                provenance[code] = "hash_single_unknown"
                accepted = True
        if not accepted:
            tried_codes.add(code)
            continue
        for other_local in rows_by_code.get(code, ()):
            _other_row, other_unknown = unknown_rows[other_local]
            if code in other_unknown:
                other_unknown.discard(code)
                if len(other_unknown) == 1 and other_local not in queued:
                    queued.add(other_local)
                    queue.append(other_local)
        unknown.clear()

    meta = {
        "verified_rows": sum(1 for row in rows if row[5]),
        "equal_rows": sum(1 for row in rows if len(row[2]) == len(row[3])),
        "conflicts": conflicts,
    }
    return table, provenance, meta


def build_candidate_bytes(
    rows: list[tuple[str, int, list[int], str, str, bool]]
) -> list[tuple[str, bytes]]:
    """Ordered finite candidate alphabet for exact hash confirmation.

    Order: revised-zh chars, GB2312 chars, remaining GBK chars, then the
    remaining BMP CJK/punctuation ranges as fallback.  The old CK-GAL
    translation characters are covered by GBK, so the fallback is rarely
    reached while keeping the search finite.
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def add(ch: str) -> None:
        if ch not in seen:
            seen.add(ch)
            ordered.append(ch)

    for _sid, _idx, _tokens, zh, _key, _verified in rows:
        for ch in zh:
            add(ch)

    # GB2312 (level 1 + level 2) in code-table order.
    for lead in range(0xB0, 0xF8):
        for trail in range(0xA1, 0xFF):
            try:
                add(bytes([lead, trail]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    # Remaining GBK two-byte characters.
    for lead in range(0x81, 0xFF):
        for trail in list(range(0x40, 0x7F)) + list(range(0x80, 0xFF)):
            try:
                add(bytes([lead, trail]).decode("gbk"))
            except UnicodeDecodeError:
                pass
    ranges = (
        (0x0020, 0x007F),
        (0x00A0, 0x0300),
        (0x2000, 0x2070),
        (0x2190, 0x2200),
        (0x3000, 0x3100),
        (0x3400, 0x4DC0),
        (0x4E00, 0xA000),
        (0xF900, 0xFB00),
        (0xFF00, 0xFFF0),
    )
    for lo, hi in ranges:
        for cp in range(lo, hi):
            if 0xD800 <= cp <= 0xDFFF:
                continue
            add(chr(cp))

    dedup: dict[bytes, str] = {}
    for ch in ordered:
        norm = normalize_fp(ch)
        if not norm:
            continue
        encoded = norm.encode("utf-8")
        if encoded not in dedup:
            dedup[encoded] = ch
    return [(ch, encoded) for encoded, ch in dedup.items()]


def search_single_candidate(
    parts: list[bytes], candidates: list[tuple[str, bytes]], target: bytes
) -> str | None:
    sha256 = hashlib.sha256
    if len(parts) == 2:
        prefix, suffix = parts
        for ch, cb in candidates:
            if sha256(prefix + cb + suffix).digest() == target:
                return ch
        return None
    between = len(parts) - 1
    for ch, cb in candidates:
        chunks: list[bytes] = [parts[0]]
        for i in range(between):
            chunks.append(cb)
            chunks.append(parts[i + 1])
        if sha256(b"".join(chunks)).digest() == target:
            return ch
    return None


def read_eboot_valid_codes(path: Path) -> set[int]:
    data = path.read_bytes()
    offset = EBOOT_VALID_TABLE_OFFSET
    values: list[int] = []
    previous = -1
    while offset + 2 <= len(data):
        value = struct.unpack_from(">H", data, offset)[0]
        if value <= previous:
            break
        values.append(value)
        previous = value
        offset += 2
    return set(values)


def voice_anchor_pairs(
    pc_rows: list[dict[str, Any]], ps3_rows: list[dict[str, Any]]
) -> list[tuple[int, int]]:
    pc_voice = [
        (idx, str(row["voice"]))
        for idx, row in enumerate(pc_rows)
        if row.get("voice")
    ]
    ps3_voice = [
        (idx, str(row["voice"]))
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


def decode_token_list(
    tokens: list[int], table: dict[int, str], tag: str
) -> tuple[list[str | None], str]:
    chars: list[str | None] = []
    rendered: list[str] = []
    for token in tokens:
        if token < 0x81:
            ch: str | None = chr(token)
        else:
            ch = table.get(token)
        chars.append(ch)
        rendered.append(ch if ch is not None else f"[{tag}:{token:04x}]")
    return chars, "".join(rendered)


def pc_row_tokens(
    row: dict[str, Any], fields: list[list[int]]
) -> tuple[list[int], list[int] | None]:
    idx = row.get("text_index")
    if idx is None or not isinstance(idx, int) or not (0 <= idx < len(fields)):
        return [], None
    tokens = fields[idx]
    return tokens, tokens


def ps3_row_raw_tokens(row: dict[str, Any], key: str = "text_raw_hex") -> list[int] | None:
    raw_hex = row.get(key)
    if not raw_hex:
        return None
    return tokenize_custom(bytes.fromhex(raw_hex))


def ps3_add(stats: dict[int, dict[str, int]], code: int, ch: str) -> None:
    bucket = stats.get(code)
    if bucket is None:
        stats[code] = {ch: 1}
    else:
        bucket[ch] = bucket.get(ch, 0) + 1


def accumulate_ps3_pair(
    stats: dict[int, dict[str, int]],
    pc_tokens: list[int],
    ps3_tokens: list[int],
    pc_table: dict[int, str],
    *,
    min_match_ratio: float = 0.0,
) -> bool:
    if len(pc_tokens) != len(ps3_tokens):
        return False
    if min_match_ratio > 0.0:
        comparable = 0
        matched = 0
        for pc_token, ps_token in zip(pc_tokens, ps3_tokens):
            if pc_token >= 0x81:
                pc_ch = pc_table.get(pc_token)
                if pc_ch is None:
                    continue
            else:
                pc_ch = chr(pc_token)
            if ps_token < 0x81:
                ps_ch = chr(ps_token)
            else:
                ps_ch = None  # PS3 mapping may still be partial
            if ps_ch is not None:
                comparable += 1
                if pc_ch == ps_ch:
                    matched += 1
        if comparable and matched / comparable < min_match_ratio:
            return False
    for pc_token, ps_token in zip(pc_tokens, ps3_tokens):
        if ps_token < 0x81:
            continue
        if pc_token < 0x81:
            pc_ch = chr(pc_token)
        else:
            pc_ch = pc_table.get(pc_token)
        if pc_ch is not None:
            ps3_add(stats, ps_token, pc_ch)
    return True


def build_ps3_table_from_stats(
    stats: dict[int, dict[str, int]],
) -> tuple[dict[int, str], dict[str, Any]]:
    table: dict[int, str] = {}
    conflicts: dict[str, Any] = {}
    single_support = 0
    for code, raw_counts in stats.items():
        folded: dict[str, int] = {}
        for ch, cnt in raw_counts.items():
            key = fold_cjk_variants(ch)
            folded[key] = folded.get(key, 0) + cnt
        ranked = sorted(folded.items(), key=lambda item: -item[1])
        total = sum(folded.values())
        top_ch, top_count = ranked[0]
        if top_count >= 2 and top_count / total >= 0.80:
            table[code] = top_ch
        elif top_count == 1 and total == 1:
            table[code] = top_ch
            single_support += 1
        elif len(ranked) > 1:
            conflicts[f"{code:04x}"] = {
                "chosen": None,
                "top": ranked[:4],
                "total": total,
            }
    meta = {
        "seen_codes": len(stats),
        "single_support_accepted": single_support,
        "conflicts": conflicts,
    }
    return table, meta


def solve_ps3_table(
    pc_scripts: list[dict[str, Any]],
    ps3_scripts: list[dict[str, Any]],
    ck_tokens: dict[str, list[list[int]]],
    ps3_tokens_by_id: dict[str, list[list[int] | None]],
    pc_table: dict[int, str],
    valid_codes: set[int],
    *,
    do_expand: bool = True,
) -> tuple[dict[int, str], dict[str, Any], dict[str, list[tuple[int, int]]]]:
    ps3_by_id = {str(s["script_id"]): s for s in ps3_scripts}
    stats: dict[int, dict[str, int]] = {}
    anchor_pairs_total = 0
    anchor_equal = 0
    anchor_unequal = 0
    anchor_pc_unknown = 0
    expansion_pairs = 0
    keys: dict[str, list[tuple[int, int]]] = {}

    for pc_script in pc_scripts:
        sid = str(pc_script["script_id"])
        ps3_script = ps3_by_id.get(sid)
        if ps3_script is None:
            continue
        pairs = voice_anchor_pairs(pc_script["rows"], ps3_script["rows"])
        keys[sid] = pairs
        fields = ck_tokens[sid]
        ps3_rows_cache = ps3_tokens_by_id[sid]
        for pc_idx, ps3_idx in pairs:
            anchor_pairs_total += 1
            pc_tokens, _ = pc_row_tokens(pc_script["rows"][pc_idx], fields)
            ps3_tokens = ps3_rows_cache[ps3_idx]
            if ps3_tokens is None:
                continue
            if len(pc_tokens) != len(ps3_tokens):
                anchor_unequal += 1
                continue
            anchor_equal += 1
            for pc_token in pc_tokens:
                if pc_token >= 0x81 and pc_token not in pc_table:
                    anchor_pc_unknown += 1
            accumulate_ps3_pair(stats, pc_tokens, ps3_tokens, pc_table)

    initial_table, initial_meta = build_ps3_table_from_stats(stats)
    table = dict(initial_table)
    final_meta = initial_meta
    expansion_meta: dict[str, Any] = {"pairs": 0, "accepted_stats": 0}

    if do_expand:
        # Lightweight expansion: only gaps bounded by adjacent voice anchors
        # where both sides have the exact same number of rows are paired
        # in order; each pair must also have equal token length and a
        # matching known-character ratio >= 0.80.
        expansion_stats: dict[int, dict[str, int]] = {}
        for pc_script in pc_scripts:
            sid = str(pc_script["script_id"])
            ps3_script = ps3_by_id.get(sid)
            if ps3_script is None:
                continue
            pc_rows = pc_script["rows"]
            ps3_rows = ps3_script["rows"]
            fields = ck_tokens[sid]
            ps3_rows_cache = ps3_tokens_by_id[sid]
            anchors = keys.get(sid, [])
            prev_pc, prev_ps3 = -1, -1
            boundaries = anchors + [(len(pc_rows), len(ps3_rows))]
            for next_pc, next_ps3 in boundaries:
                pc_gap = list(range(prev_pc + 1, next_pc))
                ps3_gap = list(range(prev_ps3 + 1, next_ps3))
                if (
                    pc_gap
                    and len(pc_gap) == len(ps3_gap)
                    and len(pc_gap) <= 64
                ):
                    for pc_idx, ps3_idx in zip(pc_gap, ps3_gap):
                        pc_tokens, _ = pc_row_tokens(pc_rows[pc_idx], fields)
                        ps3_tokens = ps3_rows_cache[ps3_idx]
                        if ps3_tokens is None:
                            continue
                        if len(pc_tokens) != len(ps3_tokens) or not pc_tokens:
                            continue
                        # Require enough known PS3 chars to avoid pairing
                        # unrelated short or placeholder-only rows.
                        known_ps3 = sum(
                            1
                            for token in ps3_tokens
                            if token < 0x81 or token in table
                        )
                        if known_ps3 == 0:
                            continue
                        if not accumulate_ps3_pair(
                            expansion_stats,
                            pc_tokens,
                            ps3_tokens,
                            pc_table,
                            min_match_ratio=0.80,
                        ):
                            continue
                        expansion_pairs += 1
                prev_pc, prev_ps3 = next_pc, next_ps3
        expansion_meta["pairs"] = expansion_pairs
        for code, counts in expansion_stats.items():
            bucket = stats.get(code)
            if bucket is None:
                stats[code] = dict(counts)
            else:
                for ch, count in counts.items():
                    bucket[ch] = bucket.get(ch, 0) + count
        table, final_meta = build_ps3_table_from_stats(stats)
        expansion_meta["accepted_stats"] = sum(
            sum(counts.values()) for counts in expansion_stats.values()
        )

    all_codes = {code for code in stats if code in valid_codes}
    invalid_codes = sorted(code for code in stats if code not in valid_codes)
    meta = {
        "valid_codes": len(valid_codes),
        "seen_in_anchors": initial_meta["seen_codes"],
        "mapped_codes": len(table),
        "anchor_pairs_total": anchor_pairs_total,
        "anchor_equal_length": anchor_equal,
        "anchor_unequal_length": anchor_unequal,
        "anchor_pc_unknown_occ": anchor_pc_unknown,
        "anchor_seen_codes": initial_meta["seen_codes"],
        "anchor_conflicts": len(initial_meta["conflicts"]),
        "expansion_pairs": expansion_pairs,
        "expansion_occurrences": expansion_meta["accepted_stats"],
        "single_support_accepted": initial_meta["single_support_accepted"],
        "stats_codes": len(all_codes),
        "invalid_codes": [f"{code:04x}" for code in invalid_codes],
        "conflicts": final_meta["conflicts"],
    }
    return table, meta, keys


def decode_pc_field(
    tokens: list[int], table: dict[int, str]
) -> tuple[str, Counter[int]]:
    return decode_tokens(tokens, table, tag="CK")


def decode_ps3_row_text(
    row: dict[str, Any], table: dict[int, str], key: str = "text_raw_hex"
) -> tuple[str, Counter[int]]:
    raw_hex = row.get(key)
    if not raw_hex:
        return "", Counter()
    return decode_custom_bytes(bytes.fromhex(raw_hex), table, tag="PS3")


def md_escape(text: str) -> str:
    return (
        text.replace("|", "\\|")
        .replace("\r", "")
        .replace("\n", "<br>")
        .replace("\\n", "\\n")
    )


def sample_rows_section(
    pc_scripts: list[dict[str, Any]],
    ps3_scripts: list[dict[str, Any]],
    ck_tokens: dict[str, list[list[int]]],
    pc_table: dict[int, str],
    ps3_table: dict[int, str],
    title: str,
) -> list[str]:
    lines = [f"### {title}", ""]
    pc_by_id = {str(s["script_id"]): s for s in pc_scripts}
    ps3_by_id = {str(s["script_id"]): s for s in ps3_scripts}
    for sid in SAMPLE_SCRIPTS:
        pc_script = pc_by_id.get(sid)
        ps3_script = ps3_by_id.get(sid)
        if pc_script is None:
            continue
        fields = ck_tokens[sid]
        ps3_rows = ps3_script["rows"] if ps3_script is not None else []
        lines.append(f"#### {sid} 前 {SAMPLE_ROWS} 句")
        lines.append("")
        lines.append("| row | JP | PC-CK 解码中文 | PS3 解码中文 |")
        lines.append("|---:|---|---|---|")
        rows = pc_script["rows"][:SAMPLE_ROWS]
        for row in rows:
            ri = int(row["row_idx"])
            jp = str(row.get("text_jp") or "")
            idx = row.get("text_index")
            if isinstance(idx, int) and 0 <= idx < len(fields):
                decoded, _ = decode_pc_field(fields[idx], pc_table)
            else:
                decoded = ""
            ps3_text = ""
            if ri < len(ps3_rows):
                ps3_text, _ = decode_ps3_row_text(ps3_rows[ri], ps3_table)
            lines.append(
                f"| {ri} | {md_escape(jp)} | {md_escape(decoded)} | {md_escape(ps3_text)} |"
            )
        lines.append("")
    return lines


def main() -> None:
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ee-dir",
        default=os.environ.get("WA2_ORIG_DIR", ""),
        help="Read-only PC EE directory containing ck-gal.pak and script.pak",
    )
    parser.add_argument(
        "--zh-ref",
        default=str(ROOT / "tmp" / "wa2_zh_ref"),
        help="Read-only wa2_zh_ref clone directory",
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
        "--eboot",
        default=str(ROOT / "tmp" / "EBOOT.ELF"),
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
    out_dir.mkdir(parents=True, exist_ok=True)
    zh_ref = Path(args.zh_ref)

    ck_tokens = read_archive_txt_tokens(ee_dir / "ck-gal.pak")
    jp_counts = read_archive_txt_field_counts(ee_dir / "script.pak")

    # Validate 187/187 .txt field counts script.pak vs ck-gal.pak.
    field_count_mismatches: list[dict[str, Any]] = []
    field_count_equal = 0
    for sid in sorted(ck_tokens):
        ck_len = len(ck_tokens[sid])
        jp_len = jp_counts.get(sid, 0)
        if ck_len == jp_len:
            field_count_equal += 1
        else:
            field_count_mismatches.append(
                {"script_id": sid, "script_pak_fields": jp_len, "ckgal_fields": ck_len}
            )

    rows = load_zh_ref_rows(zh_ref, ck_tokens)
    pc_table, pc_provenance, pc_solve_meta = solve_pc_table(rows)

    # Full archive coverage for PC CK-GAL.
    pc_unique_codes: set[int] = set()
    pc_code_occ: Counter[int] = Counter()
    total_2b_occ = 0
    mapped_2b_occ = 0
    ascii_occ = 0
    for fields in ck_tokens.values():
        for tokens in fields:
            for token in tokens:
                if token < 0x81:
                    ascii_occ += 1
                    continue
                total_2b_occ += 1
                pc_unique_codes.add(token)
                pc_code_occ[token] += 1
                if token in pc_table:
                    mapped_2b_occ += 1
    pc_unmapped_codes = sorted(pc_unique_codes - set(pc_table))
    pc_mapped_unique = len(pc_unique_codes) - len(pc_unmapped_codes)
    pc_2b_coverage = mapped_2b_occ / total_2b_occ if total_2b_occ else 0.0
    pc_all_char_coverage = (
        (mapped_2b_occ + ascii_occ) / (total_2b_occ + ascii_occ)
        if (total_2b_occ + ascii_occ)
        else 0.0
    )

    pc_table_doc = {
        "schema": "wa2_glyph_table/v1",
        "kind": "pc_ckgal",
        "tokenization": "byte>=0x81 => (b1<<8)|b2; else ASCII byte",
        "codes": {f"{code:04x}": ch for code, ch in sorted(pc_table.items())},
        "meta": {
            "unique_2b_codes": len(pc_unique_codes),
            "mapped_2b_codes": pc_mapped_unique,
            "unmapped_2b_codes": len(pc_unmapped_codes),
            "total_2b_occurrences": total_2b_occ,
            "mapped_2b_occurrences": mapped_2b_occ,
            "ascii_occurrences": ascii_occ,
            "two_byte_occurrence_coverage": pc_2b_coverage,
            "all_token_occurrence_coverage": pc_all_char_coverage,
            "provenance": dict(sorted(Counter(pc_provenance.values()).items())),
            "verified_rows": pc_solve_meta["verified_rows"],
            "equal_length_rows": pc_solve_meta["equal_rows"],
            "conflicts": pc_solve_meta["conflicts"],
            "unmapped_codes": [
                {"code": f"{code:04x}", "occurrences": pc_code_occ[code]}
                for code in pc_unmapped_codes
            ],
        },
    }
    (out_dir / "ckgal_glyph_table.json").write_text(
        json.dumps(pc_table_doc, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )

    # PS3 table solve.
    pc_timeline = json.loads(Path(args.timeline_pc).read_text(encoding="utf-8"))
    ps3_timeline = json.loads(Path(args.timeline_ps3).read_text(encoding="utf-8"))
    pc_scripts = pc_timeline["scripts"]
    ps3_scripts = ps3_timeline["scripts"]
    valid_codes = read_eboot_valid_codes(Path(args.eboot))
    ps3_tokens_by_id_cache: dict[str, list[list[int] | None]] = {}
    for ps3_script in ps3_scripts:
        sid = str(ps3_script["script_id"])
        cached: list[list[int] | None] = []
        for row in ps3_script["rows"]:
            raw_hex = row.get("text_raw_hex")
            cached.append(
                tokenize_custom(bytes.fromhex(raw_hex)) if raw_hex else None
            )
        ps3_tokens_by_id_cache[sid] = cached
    ps3_table, ps3_meta, anchor_pairs_by_id = solve_ps3_table(
        pc_scripts,
        ps3_scripts,
        ck_tokens,
        ps3_tokens_by_id_cache,
        pc_table,
        valid_codes,
        do_expand=True,
    )

    ps3_all_codes: Counter[int] = Counter()
    for script in ps3_scripts:
        sid = str(script["script_id"])
        cached_text = ps3_tokens_by_id_cache[sid]
        for row_idx, row in enumerate(script["rows"]):
            for tokens in (cached_text[row_idx],):
                if tokens:
                    for token in tokens:
                        if token >= 0x81:
                            ps3_all_codes[token] += 1
            raw_hex = row.get("speaker_raw_hex")
            if raw_hex:
                for token in tokenize_custom(bytes.fromhex(raw_hex)):
                    if token >= 0x81:
                        ps3_all_codes[token] += 1

    ps3_mapped_occ = sum(cnt for code, cnt in ps3_all_codes.items() if code in ps3_table)
    ps3_total_occ = sum(ps3_all_codes.values())
    ps3_all_coverage = ps3_mapped_occ / ps3_total_occ if ps3_total_occ else 0.0
    ps3_unmapped_codes = sorted(set(ps3_all_codes) - set(ps3_table))

    # Anchor exact-match audit between PC old Chinese and PS3 decoded text.
    ps3_by_id = {str(s["script_id"]): s for s in ps3_scripts}
    anchor_total = 0
    anchor_equal_len = 0
    anchor_exact_equal = 0
    anchor_diff_examples: list[dict[str, Any]] = []
    for pc_script in pc_scripts:
        sid = str(pc_script["script_id"])
        ps3_script = ps3_by_id.get(sid)
        if ps3_script is None:
            continue
        fields = ck_tokens[sid]
        ps3_tokens_cache = ps3_tokens_by_id_cache[sid]
        pairs = anchor_pairs_by_id.get(sid, [])
        for pc_idx, ps3_idx in pairs:
            anchor_total += 1
            pc_row = pc_script["rows"][pc_idx]
            ps3_row = ps3_script["rows"][ps3_idx]
            idx = pc_row.get("text_index")
            pc_tokens: list[int] = []
            if isinstance(idx, int) and 0 <= idx < len(fields):
                pc_tokens = fields[idx]
            ps3_tokens = ps3_tokens_cache[ps3_idx] or []
            if len(pc_tokens) == len(ps3_tokens):
                anchor_equal_len += 1
            equal_text = bool(pc_tokens) and len(pc_tokens) == len(ps3_tokens)
            if equal_text:
                for a, b in zip(pc_tokens, ps3_tokens):
                    ca = chr(a) if a < 0x81 else pc_table.get(a)
                    cb = chr(b) if b < 0x81 else ps3_table.get(b)
                    if ca is None or cb is None or ca != cb:
                        equal_text = False
                        break
            if equal_text:
                anchor_exact_equal += 1
            elif len(anchor_diff_examples) < 12:
                pc_text, _ = decode_tokens(pc_tokens, pc_table, tag="CK")
                ps3_text, _ = decode_tokens(ps3_tokens, ps3_table, tag="PS3")
                if pc_text or ps3_text:
                    anchor_diff_examples.append(
                        {
                            "script_id": sid,
                            "pc_row": int(pc_row["row_idx"]),
                            "ps3_row": int(ps3_row["row_idx"]),
                            "voice": pc_row.get("voice"),
                            "pc_cn": pc_text,
                            "ps3_cn": ps3_text,
                        }
                    )

    ps3_table_doc = {
        "schema": "wa2_glyph_table/v1",
        "kind": "ps3_cn_patch",
        "tokenization": "byte>=0x81 => (b1<<8)|b2; else ASCII byte",
        "codes": {f"{code:04x}": ch for code, ch in sorted(ps3_table.items())},
        "meta": {
            "unique_2b_codes_in_timeline": len(ps3_all_codes),
            "mapped_2b_codes": len(ps3_table),
            "unmapped_2b_codes": len(ps3_unmapped_codes),
            "total_2b_occurrences": ps3_total_occ,
            "mapped_2b_occurrences": ps3_mapped_occ,
            "all_ps3_occurrence_coverage": ps3_all_coverage,
            "valid_eboot_codes": len(valid_codes),
            "all_codes_in_valid_eboot_table": all(
                code in valid_codes for code in ps3_all_codes
            ),
            "anchor_pairs_total": anchor_total,
            "anchor_equal_length": anchor_equal_len,
            "anchor_exact_equal": anchor_exact_equal,
            "anchor_exact_equal_rate": (
                anchor_exact_equal / anchor_total if anchor_total else 0.0
            ),
            "anchor_equal_length_exact_rate": (
                anchor_exact_equal / anchor_equal_len if anchor_equal_len else 0.0
            ),
            "solve_meta": ps3_meta,
            "unmapped_codes": [
                {"code": f"{code:04x}", "occurrences": ps3_all_codes[code]}
                for code in ps3_unmapped_codes
            ],
        },
    }
    (out_dir / "ps3_glyph_table.json").write_text(
        json.dumps(ps3_table_doc, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )

    # Audit markdown.
    lines: list[str] = []
    lines.append("# WA2 PC CK-GAL / PS3 汉化码表解码审计")
    lines.append("")
    lines.append("## 1. PC ck-gal.pak 码表")
    lines.append("")
    lines.append(f"- 剧本 `.txt` 字段数核验（`script.pak` vs `ck-gal.pak`）：{field_count_equal}/{len(ck_tokens)} 一致")
    if field_count_mismatches:
        lines.append(f"- 不一致剧本：{len(field_count_mismatches)}（见下表）")
        lines.append("")
        lines.append("| script | script.pak | ck-gal.pak |")
        lines.append("|---|---:|---:|")
        for item in field_count_mismatches[:20]:
            lines.append(
                f"| {item['script_id']} | {item['script_pak_fields']} | {item['ckgal_fields']} |"
            )
    lines.append(f"- 全库唯一 2 字节码：{len(pc_unique_codes)}")
    lines.append(f"- 已解出 2 字节码：{pc_mapped_unique}（占唯一码位 {pc_mapped_unique / len(pc_unique_codes) * 100:.2f}%）")
    lines.append(f"- 未解出 2 字节码：{len(pc_unmapped_codes)}")
    lines.append(f"- 全库 2 字节 token 出现次数：{total_2b_occ}")
    lines.append(f"- 2 字节 token 字符覆盖率：{pc_2b_coverage * 100:.4f}%")
    lines.append(f"- 含 ASCII 的全字符 token 覆盖率：{pc_all_char_coverage * 100:.4f}%")
    lines.append(
        "- 映射来源："
        + ", ".join(
            f"{key}={value}"
            for key, value in sorted(Counter(pc_provenance.values()).items())
        )
    )
    if pc_solve_meta["conflicts"]:
        lines.append(
            f"- 哈希校验句内 NFKC 等价冲突码位：{len(pc_solve_meta['conflicts'])}（已取压倒性众数）"
        )
        for code, info in list(pc_solve_meta["conflicts"].items())[:10]:
            counts = ", ".join(
                f"{ch!r}×{count}" for ch, count in list(info["counts"].items())[:4]
            )
            lines.append(f"  - `0x{code}` -> {info['chosen']!r}：{counts}")
    if pc_unmapped_codes:
        lines.append("")
        lines.append("### PC 未解码码位清单")
        lines.append("")
        lines.append("| code | 全库出现次数 |")
        lines.append("|---|---:|")
        for code in pc_unmapped_codes:
            lines.append(f"| `{code:04x}` | {pc_code_occ[code]} |")
    lines.append("")
    lines.extend(
        sample_rows_section(
            pc_scripts,
            ps3_scripts,
            ck_tokens,
            pc_table,
            ps3_table,
            "PC 解码抽样（1001 / 1002 / 2001 / 2031 / 3001）",
        )
    )

    lines.append("## 2. PS3 汉化码表")
    lines.append("")
    lines.append(f"- EBOOT `0x120d00` 合法码位表数量：{len(valid_codes)}")
    lines.append(
        f"- PS3 timeline 全库唯一 2 字节码：{len(ps3_all_codes)}；全部落在 EBOOT 合法码位表：{ps3_table_doc['meta']['all_codes_in_valid_eboot_table']}"
    )
    lines.append(f"- 语音锚定对：{anchor_total}（等长 {anchor_equal_len}）")
    lines.append(
        f"- 已解出 2 字节码：{len(ps3_table)} / {len(ps3_all_codes)}"
        f"（占唯一码位 {len(ps3_table) / len(ps3_all_codes) * 100:.2f}%）"
    )
    lines.append(f"- 未解出 2 字节码：{len(ps3_unmapped_codes)}")
    lines.append(
        f"- 语音锚定行 PC 旧中文 vs PS3 解码中文完全一致率："
        f"{anchor_exact_equal}/{anchor_total} = {ps3_table_doc['meta']['anchor_exact_equal_rate'] * 100:.2f}%"
    )
    lines.append(
        f"- 等长锚定行完全一致率：{anchor_exact_equal}/{anchor_equal_len} = "
        f"{ps3_table_doc['meta']['anchor_equal_length_exact_rate'] * 100:.2f}%"
    )
    lines.append(
        f"- 全库 PS3 2 字节字符解码覆盖率：{ps3_all_coverage * 100:.4f}%"
        f"（{ps3_mapped_occ}/{ps3_total_occ}）"
    )
    lines.append(
        f"- 声学锚点求解初表：seen={ps3_meta['seen_in_anchors']}, "
        f"expansion_pairs={ps3_meta['expansion_pairs']}, single_support={ps3_meta['single_support_accepted']}"
    )
    if ps3_meta.get("invalid_codes"):
        lines.append(f"- 不在 EBOOT 合法码位表中的已见码：{ps3_meta['invalid_codes'][:20]}")
    ps3_conflicts = ps3_meta.get("conflicts") or {}
    if ps3_conflicts:
        lines.append("")
        lines.append("### PS3 冲突码位（未达 0.85 主候选占比，保留占位）")
        lines.append("")
        lines.append("| code | 总次数 | 候选分布 |")
        lines.append("|---|---:|---|")
        for code, info in list(ps3_conflicts.items())[:80]:
            top = ", ".join(f"{ch!r}×{count}" for ch, count in info.get("top", [])[:4])
            lines.append(f"| `{code}` | {info.get('total', 0)} | {top} |")
    if ps3_unmapped_codes:
        lines.append("")
        lines.append("### PS3 未解码码位清单（前 80 个，按出现次数降序）")
        lines.append("")
        lines.append("| code | 出现次数 |")
        lines.append("|---|---:|")
        for code in sorted(ps3_unmapped_codes, key=lambda c: -ps3_all_codes[c])[:80]:
            lines.append(f"| `{code:04x}` | {ps3_all_codes[code]} |")
        if len(ps3_unmapped_codes) > 80:
            lines.append(f"\n（其余 {len(ps3_unmapped_codes) - 80} 个见 `tmp/ps3_glyph_table.json`）")
    lines.append("")
    lines.extend(
        sample_rows_section(
            pc_scripts,
            ps3_scripts,
            ck_tokens,
            pc_table,
            ps3_table,
            "PC / PS3 抽样对照",
        )
    )
    if anchor_diff_examples:
        lines.append("### PS3 差异样例")
        lines.append("")
        lines.append("| script | PC row | PS3 row | voice | PC 中文 | PS3 中文 |")
        lines.append("|---|---:|---:|---|---|---|")
        for item in anchor_diff_examples:
            lines.append(
                f"| {item['script_id']} | {item['pc_row']} | {item['ps3_row']} | "
                f"{item['voice']} | {md_escape(item['pc_cn'])} | {md_escape(item['ps3_cn'])} |"
            )
        lines.append("")
    (out_dir / "glyph_decode_audit.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )

    print("PC ck-gal table:")
    print(f"  field count equal: {field_count_equal}/{len(ck_tokens)}")
    print(
        f"  unique 2B codes: {len(pc_unique_codes)}, mapped: {pc_mapped_unique}, "
        f"unmapped: {len(pc_unmapped_codes)}"
    )
    print(
        f"  occurrence coverage: 2B={pc_2b_coverage * 100:.4f}% "
        f"all={pc_all_char_coverage * 100:.4f}%"
    )
    print("PS3 glyph table:")
    print(
        f"  unique 2B codes: {len(ps3_all_codes)}, mapped: {len(ps3_table)}, "
        f"unmapped: {len(ps3_unmapped_codes)}"
    )
    print(
        f"  anchors: {anchor_total}, equal-length: {anchor_equal_len}, "
        f"exact equal: {anchor_exact_equal} ({anchor_total and anchor_exact_equal / anchor_total * 100:.2f}%)"
    )
    print(f"  all occurrence coverage: {ps3_all_coverage * 100:.4f}%")


if __name__ == "__main__":
    main()
