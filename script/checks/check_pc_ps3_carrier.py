"""Acceptance gate C for the PC↔PS3 carrier map.

Usage:
    python script/checks/check_pc_ps3_carrier.py

Checks:
1. Script coverage for all common scripts.
2. Exact interval conservation (no gaps, no overlaps, monotonic).
3. Block shape constraints for match / pc_only / ps3_only / diff_gap.
4. Non-zero output counts; prints script/row/anchor/suspect counts.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


VALID_KINDS = {"match", "pc_only", "ps3_only", "diff_gap"}
VALID_BASES = {"voice", "voice+text", "text", "none"}


def fail(message: str) -> None:
    raise AssertionError(message)


def check_map(data: dict, allow_degraded: bool = False) -> dict[str, int]:
    meta = data.get("meta")
    scripts = data.get("scripts")
    if not isinstance(meta, dict) or not isinstance(scripts, dict):
        fail("Top-level schema must contain meta object and scripts object")

    common = meta.get("common_scripts")
    if not isinstance(common, list) or not common:
        fail("meta.common_scripts must be a non-empty list")
    if len(set(common)) != len(common):
        fail("meta.common_scripts contains duplicates")
    missing = [sid for sid in common if sid not in scripts]
    if missing:
        fail(f"Missing common scripts in carrier map: {missing[:10]}")
    expected_count = meta.get("common_script_count")
    if expected_count != len(common):
        fail(f"common_script_count {expected_count} != len(common) {len(common)}")

    total_pc_rows = 0
    total_ps3_rows = 0
    total_anchors = 0
    total_voice_anchors = 0
    total_text_anchors = 0
    total_blocks = 0
    total_suspect_blocks = 0
    total_suspect_pairs = 0
    counted_matches = 0

    for script_id in common:
        entry = scripts[script_id]
        if not isinstance(entry, dict):
            fail(f"{script_id}: script entry is not an object")
        pc_rows = entry.get("pc_rows")
        ps3_rows = entry.get("ps3_rows")
        blocks = entry.get("blocks")
        if not isinstance(pc_rows, int) or pc_rows < 0:
            fail(f"{script_id}: invalid pc_rows {pc_rows!r}")
        if not isinstance(ps3_rows, int) or ps3_rows < 0:
            fail(f"{script_id}: invalid ps3_rows {ps3_rows!r}")
        if not isinstance(blocks, list):
            fail(f"{script_id}: blocks is not a list")
        total_pc_rows += pc_rows
        total_ps3_rows += ps3_rows

        pc_cursor = 0
        ps3_cursor = 0
        script_voice_anchors = 0
        script_text_anchors = 0
        script_suspect_blocks = 0
        script_matches = 0
        for block_idx, block in enumerate(blocks):
            if not isinstance(block, dict):
                fail(f"{script_id}: block {block_idx} is not an object")
            kind = block.get("kind")
            if kind not in VALID_KINDS:
                fail(f"{script_id}: block {block_idx} invalid kind {kind!r}")
            basis = block.get("anchor_basis")
            if basis not in VALID_BASES:
                fail(f"{script_id}: block {block_idx} invalid anchor_basis {basis!r}")
            pc_range = block.get("pc_range")
            ps3_range = block.get("ps3_range")
            if (
                not isinstance(pc_range, list)
                or len(pc_range) != 2
                or not all(isinstance(x, int) for x in pc_range)
            ):
                fail(f"{script_id}: block {block_idx} invalid pc_range {pc_range!r}")
            if (
                not isinstance(ps3_range, list)
                or len(ps3_range) != 2
                or not all(isinstance(x, int) for x in ps3_range)
            ):
                fail(f"{script_id}: block {block_idx} invalid ps3_range {ps3_range!r}")
            r0, r1 = pc_range
            k0, k1 = ps3_range
            if r0 != pc_cursor or k0 != ps3_cursor:
                fail(
                    f"{script_id}: block {block_idx} starts at ({r0},{k0}) "
                    f"but cursor is ({pc_cursor},{ps3_cursor})"
                )
            if r1 < r0 or k1 < k0:
                fail(f"{script_id}: block {block_idx} has inverted range")
            if r1 > pc_rows or k1 > ps3_rows:
                fail(f"{script_id}: block {block_idx} exceeds script row bounds")
            pc_len = r1 - r0
            ps3_len = k1 - k0
            if kind == "match":
                if not (pc_len == ps3_len and pc_len > 0):
                    fail(
                        f"{script_id}: block {block_idx} match requires equal positive "
                        f"lengths, got pc={pc_len} ps3={ps3_len}"
                    )
                if basis not in ("voice", "voice+text", "text"):
                    fail(
                        f"{script_id}: block {block_idx} match has invalid basis {basis!r}"
                    )
                script_matches += pc_len
                if "voice" in basis:
                    script_voice_anchors += pc_len
                if basis == "text":
                    script_text_anchors += pc_len
            elif kind == "pc_only":
                if not (ps3_len == 0 and pc_len > 0):
                    fail(
                        f"{script_id}: block {block_idx} pc_only requires ps3_len==0 "
                        f"and pc_len>0, got pc={pc_len} ps3={ps3_len}"
                    )
            elif kind == "ps3_only":
                if not (pc_len == 0 and ps3_len > 0):
                    fail(
                        f"{script_id}: block {block_idx} ps3_only requires pc_len==0 "
                        f"and ps3_len>0, got pc={pc_len} ps3={ps3_len}"
                    )
            elif kind == "diff_gap":
                if not (pc_len > 0 and ps3_len > 0):
                    fail(
                        f"{script_id}: block {block_idx} diff_gap requires both lengths>0, "
                        f"got pc={pc_len} ps3={ps3_len}"
                    )
            if kind != "match" and basis != "none":
                fail(f"{script_id}: block {block_idx} non-match requires basis none")
            suspect = block.get("content_suspect")
            if not isinstance(suspect, bool):
                fail(f"{script_id}: block {block_idx} content_suspect must be bool")
            suspect_pairs = block.get("suspect_pairs")
            if not isinstance(suspect_pairs, list):
                fail(f"{script_id}: block {block_idx} suspect_pairs must be list")
            if suspect:
                script_suspect_blocks += 1
                total_suspect_blocks += 1
                total_suspect_pairs += len(suspect_pairs)
                if kind == "match" and not suspect_pairs:
                    fail(
                        f"{script_id}: block {block_idx} content_suspect=true "
                        "without suspect_pairs detail"
                    )
            relocated = block.get("relocated_hits")
            if not isinstance(relocated, list):
                fail(f"{script_id}: block {block_idx} relocated_hits must be list")
            pc_cursor = r1
            ps3_cursor = k1
            total_blocks += 1

        if pc_cursor != pc_rows or ps3_cursor != ps3_rows:
            fail(
                f"{script_id}: blocks end at ({pc_cursor},{ps3_cursor}) "
                f"but script has ({pc_rows},{ps3_rows}) rows"
            )
        if entry.get("anchor_count") != script_matches:
            fail(
                f"{script_id}: anchor_count {entry.get('anchor_count')} != "
                f"match rows {script_matches}"
            )
        if entry.get("voice_anchor_count") != script_voice_anchors:
            fail(
                f"{script_id}: voice_anchor_count {entry.get('voice_anchor_count')} != "
                f"{script_voice_anchors}"
            )
        if entry.get("text_anchor_count") != script_text_anchors:
            fail(
                f"{script_id}: text_anchor_count {entry.get('text_anchor_count')} != "
                f"{script_text_anchors}"
            )
        if entry.get("content_suspect_count") != script_suspect_blocks:
            fail(
                f"{script_id}: content_suspect_count {entry.get('content_suspect_count')} != "
                f"{script_suspect_blocks}"
            )
        total_anchors += script_matches
        total_voice_anchors += script_voice_anchors
        total_text_anchors += script_text_anchors
        counted_matches += script_matches

    counts = meta.get("counts", {})
    checks = {
        "pc_rows": total_pc_rows,
        "ps3_rows": total_ps3_rows,
        "anchor_count": total_anchors,
        "voice_anchor_count": total_voice_anchors,
        "text_anchor_count": total_text_anchors,
        "block_count": total_blocks,
        "content_suspect_blocks": total_suspect_blocks,
        "script_count": len(common),
    }
    for key, value in checks.items():
        if key in counts and counts[key] != value:
            fail(f"meta.counts.{key} {counts[key]} != computed {value}")
    if len(common) <= 0:
        fail("Script coverage count is 0")
    if total_pc_rows <= 0 or total_ps3_rows <= 0:
        fail("Total PC/PS3 row counts must be non-zero")
    if total_anchors <= 0:
        fail("Total anchor count must be non-zero")
    if total_blocks <= 0:
        fail("Total block count must be non-zero")

    is_degraded = bool(meta.get("degraded")) or not bool(meta.get("ps3_text_available"))
    if not is_degraded and total_text_anchors <= 0:
        fail("Non-degraded dual-anchor map must have text_anchor_count > 0")

    print(f"degraded: {is_degraded}")
    print(f"alignment_method: {meta.get('alignment_method')}")
    print(f"scripts checked: {len(common)}")
    print(f"total PC rows: {total_pc_rows}")
    print(f"total PS3 rows: {total_ps3_rows}")
    print(f"total blocks: {total_blocks}")
    print(
        f"total anchors: {total_anchors} "
        f"(voice={total_voice_anchors}, text={total_text_anchors})"
    )
    print(f"content_suspect blocks: {total_suspect_blocks}")
    print(f"content_suspect pairs: {total_suspect_pairs}")
    if is_degraded:
        if not allow_degraded:
            fail(
                "Carrier map is degraded (PS3 text is not original Japanese); "
                "re-run with clean Japanese EBOOT.ELF or pass --allow-degraded for structural check only."
            )
        print(
            "WARNING: PS3 text is not original Japanese; structural check passed "
            "under --allow-degraded, NOT dual-anchor P1-C acceptance."
        )
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--carrier-map", "--map", dest="carrier_map", default="resource/pc_ps3_carrier_map.json"
    )
    ap.add_argument(
        "--allow-degraded",
        action="store_true",
        help="Allow structural-only pass when meta.degraded is true",
    )
    args = ap.parse_args()
    path = Path(args.carrier_map)
    if not path.is_file():
        print(f"FAIL: carrier map not found: {path}", file=sys.stderr)
        return 1
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        check_map(data, allow_degraded=args.allow_degraded)
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("PASS: carrier map gate C passed")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
