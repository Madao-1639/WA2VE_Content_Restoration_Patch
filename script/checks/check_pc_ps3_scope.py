"""Acceptance gate for the PC↔PS3 semantic restoration scope table.

Usage:
    python script/checks/check_pc_ps3_scope.py
    python script/checks/check_pc_ps3_scope.py --offline

Checks:
1. 187 common scripts = 83 zero-diff + 104 candidate (no overlap, no omission).
2. 1,057 candidate blocks fully covered, unique (script_id, block_index),
   contiguous per script, and reconciled against tmp/diff_packets/index.json
   when available.
3. Closed enums for verdict / action / censor_category / confidence,
   strict verdict↔action mapping, non-empty non-placeholder rationale.
4. Restore blocks exist and cover IC / CC / Coda chapters.
5. Restore media summaries are structurally valid and consistent.
6. Zero local absolute path leakage.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]

VERDICT_ACTION = {
    "pure_delete": "insert_pc_original",
    "overwrite_censor": "overwrite_with_pc",
    "coexist_candidate": "native_choice_coexist",
    "relocated_or_partial": "manual_line_audit",
    "ps3_pure_addition": "keep_target",
    "non_story_system": "no_action",
    "no_action": "no_action",
}

RESTORE_VERDICTS = {
    "pure_delete",
    "overwrite_censor",
    "coexist_candidate",
    "relocated_or_partial",
}

CENSOR_CATEGORIES = {
    "h_scene",
    "sexual_dialogue",
    "underage_drinking",
    "smoking_or_other_cero",
    "transition_glue",
    "relocated_dialogue",
    "independent_rewrite",
    "translation_polish",
    "platform_or_system",
    "other",
}

CONFIDENCES = {"high", "medium", "low"}
VALID_KINDS = {"voice_match_diff", "diff_gap", "ps3_only", "pc_only"}
VALID_CHAPTERS = {"1xxx IC", "2xxx CC", "3xxx Coda", "其他"}
PLACEHOLDER_RATIONALES = {
    "同义",
    "无变化",
    "翻译润色",
    "同上",
    "无",
    "-",
    "n/a",
    "none",
    "语义等价",
}


def fail(message: str) -> None:
    raise AssertionError(message)


def canonical_event(event: dict) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True)


def unique_events(events: list[dict]) -> set[str]:
    return {canonical_event(event) for event in events}


def check_media_shape(media: object, label: str) -> dict:
    if not isinstance(media, dict):
        fail(f"{label}: pc_media must be object")
    for key in ("voices", "cg_or_bg_events", "bgm_se_events"):
        if key not in media or not isinstance(media[key], list):
            fail(f"{label}: pc_media.{key} must be list")
    for voice in media["voices"]:
        if not isinstance(voice, str) or not voice:
            fail(f"{label}: invalid voice entry {voice!r}")
    if len(set(media["voices"])) != len(media["voices"]):
        fail(f"{label}: pc_media.voices contains duplicates")
    for key in ("cg_or_bg_events", "bgm_se_events"):
        for event in media[key]:
            if not isinstance(event, dict):
                fail(f"{label}: pc_media.{key} entry must be object")
        if len(unique_events(media[key])) != len(media[key]):
            fail(f"{label}: pc_media.{key} contains duplicate events")
    return media


def check_scope(
    data: dict, diff_index: dict | None, packets_dir: Path | None
) -> dict:
    if data.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected schema {data.get('schema')!r}")
    meta = data.get("meta")
    zero_diff = data.get("zero_diff_scripts")
    scripts = data.get("scripts")
    if not isinstance(meta, dict):
        fail("meta must be object")
    if not isinstance(zero_diff, list):
        fail("zero_diff_scripts must be list")
    if not isinstance(scripts, dict):
        fail("scripts must be object")

    if len(zero_diff) != len(set(zero_diff)):
        fail("zero_diff_scripts contains duplicates")
    if not all(isinstance(sid, str) and sid for sid in zero_diff):
        fail("zero_diff_scripts must contain non-empty strings")
    zero_set = set(zero_diff)
    candidate_set = set(scripts.keys())
    if zero_set & candidate_set:
        overlap = sorted(zero_set & candidate_set)
        fail(f"zero_diff and candidate scripts overlap: {overlap[:10]}")
    if len(zero_diff) != 83:
        fail(f"expected 83 zero_diff_scripts, got {len(zero_diff)}")
    if len(scripts) != 104:
        fail(f"expected 104 candidate scripts, got {len(scripts)}")
    if len(zero_set | candidate_set) != 187:
        fail(
            f"common script union expected 187, got {len(zero_set | candidate_set)}"
        )
    if meta.get("common_scripts_total") != 187:
        fail(f"meta.common_scripts_total != 187")
    if meta.get("zero_diff_scripts_total") != 83:
        fail("meta.zero_diff_scripts_total != 83")
    if meta.get("candidate_scripts_total") != 104:
        fail("meta.candidate_scripts_total != 104")

    if diff_index is not None:
        index_scripts = diff_index.get("scripts")
        if not isinstance(index_scripts, dict):
            fail("diff index scripts must be object")
        index_zero = {
            sid for sid, item in index_scripts.items() if item.get("zero_diff")
        }
        index_candidates = set(index_scripts.keys()) - index_zero
        if index_zero != zero_set:
            fail(
                f"zero_diff_scripts mismatch vs diff index: "
                f"missing={sorted(index_zero - zero_set)[:10]} "
                f"extra={sorted(zero_set - index_zero)[:10]}"
            )
        if index_candidates != candidate_set:
            fail(
                f"candidate scripts mismatch vs diff index: "
                f"missing={sorted(index_candidates - candidate_set)[:10]} "
                f"extra={sorted(candidate_set - index_candidates)[:10]}"
            )

    total_blocks = 0
    restore_blocks = 0
    verdict_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    chapter_stats: dict[str, dict[str, int]] = {}
    restore_scripts = 0
    seen_keys: set[tuple[str, int]] = set()

    for script_id in sorted(scripts.keys()):
        entry = scripts[script_id]
        if not isinstance(entry, dict):
            fail(f"{script_id}: entry must be object")
        chapter = entry.get("chapter")
        if chapter not in VALID_CHAPTERS:
            fail(f"{script_id}: invalid chapter {chapter!r}")
        blocks = entry.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            fail(f"{script_id}: blocks must be non-empty list")
        if entry.get("blocks_total") != len(blocks):
            fail(
                f"{script_id}: blocks_total {entry.get('blocks_total')} != {len(blocks)}"
            )
        if diff_index is not None:
            expected_meta = diff_index["scripts"].get(script_id)
            if not isinstance(expected_meta, dict):
                fail(f"{script_id}: missing from diff index")
            if expected_meta.get("chapter") != chapter:
                fail(
                    f"{script_id}: chapter {chapter!r} != index "
                    f"{expected_meta.get('chapter')!r}"
                )
            if expected_meta.get("blocks") != len(blocks):
                fail(
                    f"{script_id}: block count {len(blocks)} != index "
                    f"{expected_meta.get('blocks')}"
                )

        packet = None
        if packets_dir is not None and (packets_dir / f"{script_id}.json").is_file():
            packet = json.loads(
                (packets_dir / f"{script_id}.json").read_text(encoding="utf-8")
            )
            if len(packet.get("blocks", [])) != len(blocks):
                fail(f"{script_id}: block count != packet block count")

        script_verdict_counts: dict[str, int] = {}
        script_restore = 0
        script_restore_pc_rows = 0
        script_media_union = {
            "voices": [],
            "cg_or_bg_events": [],
            "bgm_se_events": [],
        }
        seen_blocks: set[int] = set()
        for block in blocks:
            if not isinstance(block, dict):
                fail(f"{script_id}: block must be object")
            block_index = block.get("block_index")
            if not isinstance(block_index, int) or isinstance(block_index, bool):
                fail(f"{script_id}: invalid block_index {block_index!r}")
            if block_index in seen_blocks:
                fail(f"{script_id}: duplicate block_index {block_index}")
            seen_blocks.add(block_index)
            key = (script_id, block_index)
            if key in seen_keys:
                fail(f"duplicate block key {script_id}#{block_index}")
            seen_keys.add(key)

            kind = block.get("kind")
            if kind not in VALID_KINDS:
                fail(f"{script_id}#{block_index}: invalid kind {kind!r}")
            verdict = block.get("verdict")
            if verdict not in VERDICT_ACTION:
                fail(f"{script_id}#{block_index}: illegal verdict {verdict!r}")
            action = block.get("action")
            if action != VERDICT_ACTION[verdict]:
                fail(
                    f"{script_id}#{block_index}: action {action!r} != expected "
                    f"{VERDICT_ACTION[verdict]!r} for verdict {verdict!r}"
                )
            category = block.get("censor_category")
            if category not in CENSOR_CATEGORIES:
                fail(
                    f"{script_id}#{block_index}: illegal censor_category {category!r}"
                )
            if block.get("confidence") not in CONFIDENCES:
                fail(
                    f"{script_id}#{block_index}: illegal confidence "
                    f"{block.get('confidence')!r}"
                )
            rationale = block.get("rationale")
            if not isinstance(rationale, str):
                fail(f"{script_id}#{block_index}: rationale must be string")
            stripped = rationale.strip()
            if len(stripped) < 8 or stripped.lower() in PLACEHOLDER_RATIONALES:
                fail(
                    f"{script_id}#{block_index}: rationale is empty or placeholder: "
                    f"{stripped!r}"
                )

            for range_key in ("pc_row_range", "ps3_row_range"):
                value = block.get(range_key)
                if not isinstance(value, list):
                    fail(f"{script_id}#{block_index}: invalid {range_key}")
                if not all(
                    isinstance(x, int) and not isinstance(x, bool) for x in value
                ):
                    fail(f"{script_id}#{block_index}: non-integer {range_key}")
            if kind in ("diff_gap", "voice_match_diff") and (
                not block["pc_row_range"] or not block["ps3_row_range"]
            ):
                fail(
                    f"{script_id}#{block_index}: {kind} requires non-empty ranges"
                )
            if kind == "pc_only" and (
                not block["pc_row_range"] or block["ps3_row_range"]
            ):
                fail(f"{script_id}#{block_index}: pc_only requires empty ps3 range")
            if kind == "ps3_only" and (
                block["pc_row_range"] or not block["ps3_row_range"]
            ):
                fail(f"{script_id}#{block_index}: ps3_only requires empty pc range")
            pc_row_count = block.get("pc_row_count")
            ps3_row_count = block.get("ps3_row_count")
            if not isinstance(pc_row_count, int) or pc_row_count < 0:
                fail(f"{script_id}#{block_index}: invalid pc_row_count")
            if not isinstance(ps3_row_count, int) or ps3_row_count < 0:
                fail(f"{script_id}#{block_index}: invalid ps3_row_count")
            restore_required = block.get("restore_required")
            if restore_required is not (verdict in RESTORE_VERDICTS):
                fail(
                    f"{script_id}#{block_index}: restore_required {restore_required!r} "
                    f"inconsistent with verdict {verdict!r}"
                )

            if packet is not None:
                packet_blocks = {
                    b.get("block_index"): b for b in packet.get("blocks", [])
                }
                pb = packet_blocks.get(block_index)
                if pb is None:
                    fail(f"{script_id}#{block_index}: missing in packet")
                if pb.get("kind") != kind:
                    fail(f"{script_id}#{block_index}: kind mismatch vs packet")
                pc_indices = pb.get("pc_row_indices") or []
                ps3_indices = pb.get("ps3_row_indices") or []
                pc_expected = [min(pc_indices), max(pc_indices)] if pc_indices else []
                ps3_expected = (
                    [min(ps3_indices), max(ps3_indices)] if ps3_indices else []
                )
                for declared, expected, name in (
                    (block["pc_row_range"], pc_expected, "pc_row_range"),
                    (block["ps3_row_range"], ps3_expected, "ps3_row_range"),
                ):
                    if not expected:
                        if declared:
                            fail(f"{script_id}#{block_index}: {name} should be empty")
                    elif (
                        not declared
                        or declared[0] != expected[0]
                        or declared[-1] != expected[-1]
                    ):
                        fail(
                            f"{script_id}#{block_index}: {name} {declared!r} "
                            f"!= packet {expected!r}"
                        )
                if pc_row_count != len(pc_indices):
                    fail(f"{script_id}#{block_index}: pc_row_count mismatch vs packet")
                if ps3_row_count != len(ps3_indices):
                    fail(
                        f"{script_id}#{block_index}: ps3_row_count mismatch vs packet"
                    )

            if restore_required:
                if "pc_media" not in block:
                    fail(f"{script_id}#{block_index}: restore block missing pc_media")
                media = check_media_shape(
                    block["pc_media"], f"{script_id}#{block_index}"
                )
                merge_seen = set(script_media_union["voices"])
                for voice in media["voices"]:
                    if voice not in merge_seen:
                        merge_seen.add(voice)
                        script_media_union["voices"].append(voice)
                for media_key in ("cg_or_bg_events", "bgm_se_events"):
                    existing = unique_events(script_media_union[media_key])
                    for event in media[media_key]:
                        ck = canonical_event(event)
                        if ck not in existing:
                            existing.add(ck)
                            script_media_union[media_key].append(event)
                script_restore += 1
                script_restore_pc_rows += pc_row_count
                restore_blocks += 1
                chapter_stats.setdefault(
                    chapter, {"blocks_total": 0, "restore_blocks": 0}
                )["restore_blocks"] += 1
            else:
                if "pc_media" in block:
                    fail(
                        f"{script_id}#{block_index}: non-restore block should not "
                        "carry pc_media"
                    )

            script_verdict_counts[verdict] = (
                script_verdict_counts.get(verdict, 0) + 1
            )
            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
            action_counts[action] = action_counts.get(action, 0) + 1
            chapter_stats.setdefault(
                chapter, {"blocks_total": 0, "restore_blocks": 0}
            )["blocks_total"] += 1
            total_blocks += 1

        expected_indices = set(range(len(blocks)))
        if seen_blocks != expected_indices:
            fail(
                f"{script_id}: block_index set is not contiguous 0..{len(blocks) - 1}"
            )
        if entry.get("verdict_counts") != script_verdict_counts:
            fail(f"{script_id}: verdict_counts mismatch")
        if entry.get("restore_blocks") != script_restore:
            fail(f"{script_id}: restore_blocks mismatch")
        if entry.get("restore_pc_rows") != script_restore_pc_rows:
            fail(f"{script_id}: restore_pc_rows mismatch")
        script_media = check_media_shape(
            entry.get("restore_media"), f"{script_id}.restore_media"
        )
        if script_media["voices"] != script_media_union["voices"]:
            fail(f"{script_id}: restore_media.voices inconsistent with blocks")
        if unique_events(script_media["cg_or_bg_events"]) != unique_events(
            script_media_union["cg_or_bg_events"]
        ):
            fail(f"{script_id}: restore_media.cg_or_bg_events inconsistent")
        if unique_events(script_media["bgm_se_events"]) != unique_events(
            script_media_union["bgm_se_events"]
        ):
            fail(f"{script_id}: restore_media.bgm_se_events inconsistent")
        if script_restore > 0:
            restore_scripts += 1

    if total_blocks != 1057:
        fail(f"expected 1057 total blocks, got {total_blocks}")
    if restore_blocks <= 0:
        fail("restore block count must be non-zero")
    if restore_scripts <= 0:
        fail("restore script count must be non-zero")
    if seen_keys != set(
        (sid, idx)
        for sid, entry in scripts.items()
        for idx in range(len(entry["blocks"]))
    ):
        fail("internal coverage key set mismatch")

    if diff_index is not None:
        index_total_blocks = sum(
            item.get("blocks", 0)
            for item in diff_index["scripts"].values()
            if not item.get("zero_diff")
        )
        if index_total_blocks != total_blocks:
            fail(
                f"total blocks {total_blocks} != diff index candidate blocks "
                f"{index_total_blocks}"
            )

    for chapter_name in ("1xxx IC", "2xxx CC", "3xxx Coda"):
        stats = chapter_stats.get(chapter_name)
        if not stats:
            fail(f"chapter {chapter_name} missing from scope table")
        if stats["restore_blocks"] <= 0:
            fail(f"chapter {chapter_name} has zero restore blocks")
        meta_stats = meta.get("chapters", {}).get(chapter_name)
        if not isinstance(meta_stats, dict):
            fail(f"meta.chapters missing {chapter_name}")
        if meta_stats.get("blocks_total") != stats["blocks_total"]:
            fail(f"{chapter_name}: meta blocks_total mismatch")
        if meta_stats.get("restore_blocks") != stats["restore_blocks"]:
            fail(f"{chapter_name}: meta restore_blocks mismatch")

    if meta.get("blocks_total") != total_blocks:
        fail(f"meta.blocks_total {meta.get('blocks_total')} != {total_blocks}")
    if meta.get("restore_blocks_total") != restore_blocks:
        fail(
            f"meta.restore_blocks_total {meta.get('restore_blocks_total')} "
            f"!= {restore_blocks}"
        )
    if meta.get("restore_scripts_total") != restore_scripts:
        fail(
            f"meta.restore_scripts_total {meta.get('restore_scripts_total')} "
            f"!= {restore_scripts}"
        )
    if meta.get("blocks_by_verdict") != verdict_counts:
        fail("meta.blocks_by_verdict mismatch")
    if meta.get("blocks_by_action") != action_counts:
        fail("meta.blocks_by_action mismatch")
    if meta.get("verdict_action_map") != VERDICT_ACTION:
        fail("meta.verdict_action_map mismatch")
    if set(meta.get("restore_verdicts", [])) != RESTORE_VERDICTS:
        fail("meta.restore_verdicts mismatch")
    if set(meta.get("censor_categories", [])) != CENSOR_CATEGORIES:
        fail("meta.censor_categories mismatch")

    if diff_index is not None:
        kind_counts: dict[str, int] = {}
        for entry in scripts.values():
            for block in entry["blocks"]:
                kind_counts[block["kind"]] = kind_counts.get(block["kind"], 0) + 1
        if meta.get("blocks_by_kind") != kind_counts:
            fail("meta.blocks_by_kind mismatch")
        index_kind_counts = diff_index.get("meta", {}).get("block_kind_counts")
        if isinstance(index_kind_counts, dict) and index_kind_counts != kind_counts:
            fail("blocks_by_kind != diff index meta.block_kind_counts")

    raw = json.dumps(data, ensure_ascii=False)
    path_patterns = [
        (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
        (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
        (r"(?i)[\\/]Users[\\/]", "user home path"),
        (r"(?i)/home/", "unix home path"),
    ]
    for pattern, label in path_patterns:
        if re.search(pattern, raw):
            fail(f"local absolute path leakage detected: {label}")

    return {
        "scripts": len(zero_set | candidate_set),
        "zero_diff": len(zero_diff),
        "candidates": len(scripts),
        "blocks": total_blocks,
        "restore_blocks": restore_blocks,
        "restore_scripts": restore_scripts,
        "verdict_counts": verdict_counts,
        "chapters": chapter_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--scope", default="resource/pc_ps3_restore_scope.json"
    )
    parser.add_argument(
        "--diff-index", default="tmp/diff_packets/index.json"
    )
    parser.add_argument(
        "--packets-dir", default="tmp/diff_packets"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip reconciliation against tmp/diff_packets when absent",
    )
    parser.add_argument(
        "--require-index",
        action="store_true",
        help="Fail if --diff-index is missing",
    )
    args = parser.parse_args()

    scope_path = ROOT / args.scope
    if not scope_path.is_file():
        print(f"FAIL: scope table not found: {args.scope}", file=sys.stderr)
        return 1
    index_path = ROOT / args.diff_index
    diff_index = None
    if index_path.is_file():
        diff_index = json.loads(index_path.read_text(encoding="utf-8"))
    elif args.require_index and not args.offline:
        print(f"FAIL: diff index not found: {args.diff_index}", file=sys.stderr)
        return 1
    elif not args.offline:
        print(
            "WARNING: diff index absent; running self-consistency checks only",
            file=sys.stderr,
        )

    packets_dir = ROOT / args.packets_dir
    if not packets_dir.is_dir() or args.offline:
        packets_dir = None

    try:
        data = json.loads(scope_path.read_text(encoding="utf-8"))
        summary = check_scope(data, diff_index, packets_dir)
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(f"scope table: {args.scope}")
    print(
        f"scripts: {summary['scripts']} common = "
        f"{summary['zero_diff']} zero_diff + {summary['candidates']} candidates"
    )
    print(
        f"blocks: {summary['blocks']} total, {summary['restore_blocks']} restore "
        f"across {summary['restore_scripts']} scripts"
    )
    for verdict in sorted(summary["verdict_counts"].keys()):
        print(f"  {verdict}: {summary['verdict_counts'][verdict]}")
    for chapter in ("1xxx IC", "2xxx CC", "3xxx Coda"):
        stats = summary["chapters"][chapter]
        print(
            f"  {chapter}: blocks={stats['blocks_total']} "
            f"restore={stats['restore_blocks']}"
        )
    print("PASS: pc_ps3_restore_scope gate passed")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
