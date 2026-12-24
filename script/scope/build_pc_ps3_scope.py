"""Build the PC↔PS3 semantic restoration scope table and review report.

Reads the P2-A diff index, diff packets and P2-B shard verdicts, validates
100% block coverage and closed enums, then writes:
  - resource/pc_ps3_restore_scope.json
  - tmp/p2_semantic_scope_report.md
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

REQUIRED_BLOCK_KEYS = {
    "script_id",
    "block_index",
    "kind",
    "pc_row_range",
    "ps3_row_range",
    "verdict",
    "censor_category",
    "action",
    "confidence",
    "rationale",
}


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing input: {path.as_posix()}")
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_range(indices: list[int]) -> list[int]:
    if not indices:
        return []
    return [min(indices), max(indices)]


def range_matches(declared: list[int], expected: list[int]) -> bool:
    if not declared and not expected:
        return True
    if not declared or not expected:
        return False
    return declared[0] == expected[0] and declared[-1] == expected[-1]


def validate_range(value: object, label: str) -> list[int]:
    if not isinstance(value, list):
        fail(f"{label}: row range must be a list, got {value!r}")
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in value):
        fail(f"{label}: row range must contain integers, got {value!r}")
    return value


def canonical_event(event: dict) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True)


def dedupe_events(events: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for event in events:
        key = canonical_event(event)
        if key in seen:
            continue
        seen.add(key)
        result.append(event)
    return result


def collect_pc_media(block: dict) -> dict:
    voices: list[str] = []
    voice_seen = set()
    cg_or_bg: list[dict] = []
    bgm_se: list[dict] = []
    for row in block.get("pc_rows", []):
        voice = row.get("voice")
        if isinstance(voice, str) and voice:
            if voice not in voice_seen:
                voice_seen.add(voice)
                voices.append(voice)
        for event in row.get("media_events") or []:
            kind = event.get("kind")
            if kind in ("cg", "bg"):
                cg_or_bg.append(event)
            elif kind in ("bgm", "se"):
                bgm_se.append(event)
    return {
        "voices": voices,
        "cg_or_bg_events": dedupe_events(cg_or_bg),
        "bgm_se_events": dedupe_events(bgm_se),
    }


def merge_media(target: dict, source: dict) -> None:
    seen_voices = set(target["voices"])
    for voice in source["voices"]:
        if voice not in seen_voices:
            seen_voices.add(voice)
            target["voices"].append(voice)
    target["cg_or_bg_events"] = dedupe_events(
        target["cg_or_bg_events"] + source["cg_or_bg_events"]
    )
    target["bgm_se_events"] = dedupe_events(
        target["bgm_se_events"] + source["bgm_se_events"]
    )


def clean_text(value: str) -> str:
    text = value.replace("\r", " ").replace("\n", " / ").replace("\\n", " / ")
    while "  " in text:
        text = text.replace("  ", " ")
    return text.strip()


def fmt_range(values: list[int]) -> str:
    if not values:
        return "[]"
    if len(values) <= 3:
        return str(values)
    return f"[{values[0]}..{values[-1]}]（{len(values)} 项）"


def excerpt_rows(rows: list[dict], limit_rows: int = 4, max_len: int = 220) -> str:
    parts = []
    for row in rows[:limit_rows]:
        text = clean_text(str(row.get("text_cn") or row.get("text_jp") or ""))
        if not text:
            continue
        speaker = clean_text(str(row.get("speaker_cn") or ""))
        parts.append(f"{speaker}：{text}" if speaker else text)
    joined = " | ".join(parts)
    if len(joined) > max_len:
        joined = joined[: max_len - 1] + "…"
    return joined if joined else "（无文本）"


def load_shard_verdicts(shard_dir: Path, manifest: dict | None) -> tuple[dict, list[str]]:
    files = sorted(shard_dir.glob("S??_verdicts.json")) + sorted(
        shard_dir.glob("R??_verdicts.json")
    )
    if manifest is not None:
        expected = list(manifest.get("done_shards", []))
        expected += [item["shard"] for item in manifest.get("rem_shards", [])]
        found = {path.name[:3] for path in files}
        if found != set(expected):
            fail(
                f"verdict shard set mismatch: expected={sorted(expected)} "
                f"found={sorted(found)}"
            )
    verdicts: dict[tuple[str, int], dict] = {}
    shard_names = []
    for path in files:
        data = load_json(path)
        if data.get("schema") != "wa2_p2b_shard_verdicts/v1":
            fail(f"{path.name}: unexpected schema {data.get('schema')!r}")
        shard = data.get("shard")
        expected_shard = path.name[:3]
        if shard != expected_shard:
            fail(f"{path.name}: shard field {shard!r} != {expected_shard}")
        shard_names.append(shard)
        entries = data.get("verdicts")
        if not isinstance(entries, list):
            fail(f"{path.name}: verdicts must be list")
        for entry in entries:
            if not isinstance(entry, dict):
                fail(f"{path.name}: verdict entry is not object")
            missing = REQUIRED_BLOCK_KEYS - set(entry.keys())
            if missing:
                fail(f"{path.name}: entry missing keys {sorted(missing)}")
            script_id = entry["script_id"]
            block_index = entry["block_index"]
            if not isinstance(script_id, str) or not script_id:
                fail(f"{path.name}: invalid script_id {script_id!r}")
            if not isinstance(block_index, int) or isinstance(block_index, bool):
                fail(f"{path.name}: invalid block_index {block_index!r}")
            verdict = entry["verdict"]
            action = entry["action"]
            if verdict not in VERDICT_ACTION:
                fail(f"{path.name}: illegal verdict {verdict!r}")
            if action != VERDICT_ACTION[verdict]:
                fail(
                    f"{path.name}: {script_id}#{block_index} action {action!r} "
                    f"does not match verdict {verdict!r}"
                )
            if entry["censor_category"] not in CENSOR_CATEGORIES:
                fail(
                    f"{path.name}: {script_id}#{block_index} illegal censor_category "
                    f"{entry['censor_category']!r}"
                )
            if entry["confidence"] not in CONFIDENCES:
                fail(
                    f"{path.name}: {script_id}#{block_index} illegal confidence "
                    f"{entry['confidence']!r}"
                )
            rationale = entry["rationale"]
            if not isinstance(rationale, str) or not rationale.strip():
                fail(f"{path.name}: {script_id}#{block_index} empty rationale")
            validate_range(
                entry["pc_row_range"], f"{script_id}#{block_index} pc_row_range"
            )
            validate_range(
                entry["ps3_row_range"], f"{script_id}#{block_index} ps3_row_range"
            )
            key = (script_id, block_index)
            if key in verdicts:
                fail(f"duplicate verdict key {script_id}#{block_index}")
            verdicts[key] = entry
    return verdicts, shard_names


def build_scope(diff_dir: Path, shard_dir: Path) -> tuple[dict, dict]:
    index = load_json(diff_dir / "index.json")
    if index.get("schema") != "wa2_cn_diff_packets_index/v1":
        fail(f"unexpected diff index schema {index.get('schema')!r}")
    scripts_index = index.get("scripts")
    if not isinstance(scripts_index, dict):
        fail("diff index scripts must be object")

    zero_diff_scripts = sorted(
        sid for sid, meta in scripts_index.items() if meta.get("zero_diff")
    )
    candidate_scripts = sorted(
        sid for sid, meta in scripts_index.items() if not meta.get("zero_diff")
    )
    if len(scripts_index) != 187:
        fail(f"expected 187 common scripts, got {len(scripts_index)}")
    if len(zero_diff_scripts) != 83:
        fail(f"expected 83 zero-diff scripts, got {len(zero_diff_scripts)}")
    if len(candidate_scripts) != 104:
        fail(f"expected 104 candidate scripts, got {len(candidate_scripts)}")
    if set(zero_diff_scripts) & set(candidate_scripts):
        fail("zero-diff and candidate script sets overlap")

    manifest_path = shard_dir / "r12_manifest.json"
    manifest = (
        load_json(manifest_path) if manifest_path.is_file() else None
    )
    verdicts, shard_names = load_shard_verdicts(shard_dir, manifest)

    expected_keys: set[tuple[str, int]] = set()
    out_scripts: dict[str, dict] = {}
    packets: dict[str, dict] = {}
    block_details: dict[tuple[str, int], dict] = {}

    total_blocks = 0
    blocks_by_kind: dict[str, int] = {}
    blocks_by_verdict: dict[str, int] = {}
    blocks_by_action: dict[str, int] = {}
    blocks_by_chapter: dict[str, dict] = {}
    restore_blocks_total = 0
    restore_scripts = 0
    all_pc_voices: set[str] = set()
    all_cg_bg: list[dict] = []
    all_bgm_se: list[dict] = []

    for script_id in candidate_scripts:
        meta = scripts_index[script_id]
        chapter = meta.get("chapter")
        if chapter not in VALID_CHAPTERS:
            fail(f"{script_id}: unknown chapter {chapter!r}")
        packet = load_json(diff_dir / meta.get("file", f"{script_id}.json"))
        if packet.get("script_id") != script_id:
            fail(f"{script_id}: packet script_id mismatch")
        packet_blocks = packet.get("blocks")
        if not isinstance(packet_blocks, list):
            fail(f"{script_id}: packet blocks missing")
        if len(packet_blocks) != meta.get("blocks"):
            fail(
                f"{script_id}: packet block count {len(packet_blocks)} != "
                f"index {meta.get('blocks')}"
            )
        packets[script_id] = packet

        script_blocks = []
        verdict_counts: dict[str, int] = {}
        script_restore_blocks = 0
        script_restore_media = {
            "voices": [],
            "cg_or_bg_events": [],
            "bgm_se_events": [],
        }
        script_pc_rows = int(meta.get("pc_rows", 0))
        script_ps3_rows = int(meta.get("ps3_rows", 0))

        for block in packet_blocks:
            block_index = block.get("block_index")
            kind = block.get("kind")
            if not isinstance(block_index, int):
                fail(f"{script_id}: invalid packet block_index {block_index!r}")
            if kind not in VALID_KINDS:
                fail(f"{script_id}#{block_index}: illegal kind {kind!r}")
            key = (script_id, block_index)
            if key in expected_keys:
                fail(f"{script_id}#{block_index}: duplicate packet block index")
            expected_keys.add(key)
            if key not in verdicts:
                fail(f"missing verdict for {script_id}#{block_index}")
            entry = verdicts[key]
            if entry["kind"] != kind:
                fail(
                    f"{script_id}#{block_index}: verdict kind {entry['kind']!r} "
                    f"!= packet kind {kind!r}"
                )
            packet_pc_range = normalize_range(block.get("pc_row_indices") or [])
            packet_ps3_range = normalize_range(block.get("ps3_row_indices") or [])
            if not range_matches(entry["pc_row_range"], packet_pc_range):
                fail(
                    f"{script_id}#{block_index}: pc_row_range "
                    f"{entry['pc_row_range']!r} != packet {packet_pc_range!r}"
                )
            if not range_matches(entry["ps3_row_range"], packet_ps3_range):
                fail(
                    f"{script_id}#{block_index}: ps3_row_range "
                    f"{entry['ps3_row_range']!r} != packet {packet_ps3_range!r}"
                )

            verdict = entry["verdict"]
            action = entry["action"]
            restore_required = verdict in RESTORE_VERDICTS
            out_block = {
                "block_index": block_index,
                "kind": kind,
                "pc_row_range": entry["pc_row_range"],
                "ps3_row_range": entry["ps3_row_range"],
                "pc_row_count": len(block.get("pc_row_indices") or []),
                "ps3_row_count": len(block.get("ps3_row_indices") or []),
                "verdict": verdict,
                "censor_category": entry["censor_category"],
                "action": action,
                "confidence": entry["confidence"],
                "rationale": entry["rationale"],
                "restore_required": restore_required,
            }
            if restore_required:
                pc_media = collect_pc_media(block)
                out_block["pc_media"] = pc_media
                merge_media(script_restore_media, pc_media)
                script_restore_blocks += 1
                restore_blocks_total += 1
                all_pc_voices.update(pc_media["voices"])
                all_cg_bg.extend(pc_media["cg_or_bg_events"])
                all_bgm_se.extend(pc_media["bgm_se_events"])
            script_blocks.append(out_block)

            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
            total_blocks += 1
            blocks_by_kind[kind] = blocks_by_kind.get(kind, 0) + 1
            blocks_by_verdict[verdict] = blocks_by_verdict.get(verdict, 0) + 1
            blocks_by_action[action] = blocks_by_action.get(action, 0) + 1

            chapter_stats = blocks_by_chapter.setdefault(
                chapter,
                {
                    "blocks_total": 0,
                    "restore_blocks": 0,
                    "verdicts": {},
                    "restore_pc_rows": 0,
                    "restore_voices": 0,
                    "restore_cg_or_bg_events": 0,
                    "restore_bgm_se_events": 0,
                },
            )
            chapter_stats["blocks_total"] += 1
            chapter_stats["verdicts"][verdict] = (
                chapter_stats["verdicts"].get(verdict, 0) + 1
            )
            if restore_required:
                chapter_stats["restore_blocks"] += 1
                chapter_stats["restore_pc_rows"] += len(
                    block.get("pc_row_indices") or []
                )
            camera_block = {
                "script_id": script_id,
                "block_index": block_index,
                "chapter": chapter,
                "kind": kind,
                "pc_row_range": entry["pc_row_range"],
                "ps3_row_range": entry["ps3_row_range"],
                "verdict": verdict,
                "censor_category": entry["censor_category"],
                "action": action,
                "confidence": entry["confidence"],
                "rationale": entry["rationale"],
                "restore_required": restore_required,
                "pc_excerpt": excerpt_rows(block.get("pc_rows") or []),
                "ps3_excerpt": excerpt_rows(block.get("ps3_rows") or []),
                "pc_row_count": len(block.get("pc_row_indices") or []),
                "ps3_row_count": len(block.get("ps3_row_indices") or []),
                "pc_media": out_block.get("pc_media"),
            }
            block_details[key] = camera_block

        if script_restore_blocks > 0:
            restore_scripts += 1
        script_restore_media["cg_or_bg_events"] = dedupe_events(
            script_restore_media["cg_or_bg_events"]
        )
        script_restore_media["bgm_se_events"] = dedupe_events(
            script_restore_media["bgm_se_events"]
        )
        out_scripts[script_id] = {
            "chapter": chapter,
            "pc_rows": script_pc_rows,
            "ps3_rows": script_ps3_rows,
            "blocks_total": len(script_blocks),
            "verdict_counts": verdict_counts,
            "restore_blocks": script_restore_blocks,
            "restore_pc_rows": sum(
                b["pc_row_count"] for b in script_blocks if b["restore_required"]
            ),
            "restore_media": script_restore_media,
            "blocks": script_blocks,
        }

    extra_keys = set(verdicts.keys()) - expected_keys
    if extra_keys:
        sample = sorted(extra_keys)[:10]
        fail(f"extra verdict keys not in diff packets: {sample}")
    if len(verdicts) != len(expected_keys):
        fail(f"coverage mismatch: verdicts={len(verdicts)} expected={len(expected_keys)}")
    if total_blocks != 1057:
        fail(f"expected 1057 total blocks, got {total_blocks}")
    if restore_blocks_total <= 0:
        fail("restore block count must be non-zero")

    for chapter_name in ("1xxx IC", "2xxx CC", "3xxx Coda"):
        if chapter_name not in blocks_by_chapter:
            fail(f"missing chapter {chapter_name}")
        if blocks_by_chapter[chapter_name]["restore_blocks"] <= 0:
            fail(f"chapter {chapter_name} has no restore blocks")
        stats = blocks_by_chapter[chapter_name]
        script_media_union = {
            "voices": [],
            "cg_or_bg_events": [],
            "bgm_se_events": [],
        }
        for script_id, entry in out_scripts.items():
            if entry["chapter"] != chapter_name:
                continue
            merge_media(script_media_union, entry["restore_media"])
        stats["restore_voices"] = len(script_media_union["voices"])
        stats["restore_cg_or_bg_events"] = len(script_media_union["cg_or_bg_events"])
        stats["restore_bgm_se_events"] = len(script_media_union["bgm_se_events"])

    out_chapter_stats = {}
    for chapter_name in ("1xxx IC", "2xxx CC", "3xxx Coda", "其他"):
        if chapter_name not in blocks_by_chapter:
            continue
        stats = blocks_by_chapter[chapter_name]
        out_chapter_stats[chapter_name] = {
            "blocks_total": stats["blocks_total"],
            "restore_blocks": stats["restore_blocks"],
            "restore_pc_rows": stats["restore_pc_rows"],
            "restore_voices": stats["restore_voices"],
            "restore_cg_or_bg_events": stats["restore_cg_or_bg_events"],
            "restore_bgm_se_events": stats["restore_bgm_se_events"],
            "verdicts": {
                key: stats["verdicts"][key]
                for key in sorted(stats["verdicts"].keys())
            },
        }

    scope = {
        "schema": "wa2_pc_ps3_restore_scope/v1",
        "meta": {
            "generator": "script/scope/build_pc_ps3_scope.py",
            "inputs": {
                "diff_index": "tmp/diff_packets/index.json",
                "diff_packets_dir": "tmp/diff_packets",
                "verdict_shards_dir": "tmp/p2b_shards",
                "verdict_shards": shard_names,
            },
            "common_scripts_total": len(scripts_index),
            "zero_diff_scripts_total": len(zero_diff_scripts),
            "candidate_scripts_total": len(candidate_scripts),
            "blocks_total": total_blocks,
            "restore_blocks_total": restore_blocks_total,
            "restore_scripts_total": restore_scripts,
            "blocks_by_kind": {
                key: blocks_by_kind[key] for key in sorted(blocks_by_kind.keys())
            },
            "blocks_by_verdict": {
                key: blocks_by_verdict[key]
                for key in sorted(blocks_by_verdict.keys())
            },
            "blocks_by_action": {
                key: blocks_by_action[key]
                for key in sorted(blocks_by_action.keys())
            },
            "chapters": out_chapter_stats,
            "restore_media_totals": {
                "voices": len(all_pc_voices),
                "cg_or_bg_events": len(dedupe_events(all_cg_bg)),
                "bgm_se_events": len(dedupe_events(all_bgm_se)),
            },
            "verdict_action_map": VERDICT_ACTION,
            "restore_verdicts": sorted(RESTORE_VERDICTS),
            "censor_categories": sorted(CENSOR_CATEGORIES),
        },
        "zero_diff_scripts": zero_diff_scripts,
        "scripts": {
            sid: out_scripts[sid] for sid in sorted(out_scripts.keys())
        },
    }

    details = {
        "block_details": block_details,
        "zero_diff_scripts": zero_diff_scripts,
        "candidate_scripts": candidate_scripts,
        "scripts_index": scripts_index,
    }
    return scope, details


def fmt_list(values: list[str]) -> str:
    return ", ".join(values) if values else "无"


def build_report(scope: dict, details: dict) -> str:
    meta = scope["meta"]
    block_details: dict[tuple[str, int], dict] = details["block_details"]
    scripts_index = details["scripts_index"]
    entries = [block_details[key] for key in sorted(block_details.keys())]

    lines: list[str] = []
    lines.append("# P2-B PC EE ↔ PS3 语义判读汇总报告")
    lines.append("")
    lines.append(
        "本报告由 `script/scope/build_pc_ps3_scope.py` 基于 `tmp/diff_packets/` 与 15 个分片判定文件（`S01`/`S02`/`S04` + `R01`–`R12`）自动汇总生成，判定内容本身由并行语义判读子代理逐条阅读双边文本后写入。"
    )
    lines.append("")
    lines.append("## 1. 全局统计")
    lines.append("")
    lines.append(
        f"- 共同剧本：{meta['common_scripts_total']}（零差异 {meta['zero_diff_scripts_total']} + 候选差异 {meta['candidate_scripts_total']}）"
    )
    lines.append(f"- 候选差异区间：{meta['blocks_total']}")
    lines.append(
        f"- 需要还原的区间：{meta['restore_blocks_total']}，涉及剧本 {meta['restore_scripts_total']} 个"
    )
    lines.append("")
    lines.append("| verdict | action | 区间数 | 占比 |")
    lines.append("|---|---|---:|---:|")
    for verdict in sorted(meta["blocks_by_verdict"].keys()):
        count = meta["blocks_by_verdict"][verdict]
        pct = count * 100.0 / meta["blocks_total"]
        lines.append(
            f"| `{verdict}` | `{VERDICT_ACTION[verdict]}` | {count} | {pct:.1f}% |"
        )
    lines.append(f"| **合计** | - | **{meta['blocks_total']}** | **100.0%** |")
    lines.append("")
    lines.append("| 差异形态（kind） | 区间数 |")
    lines.append("|---|---:|")
    for kind in sorted(meta["blocks_by_kind"].keys()):
        lines.append(f"| `{kind}` | {meta['blocks_by_kind'][kind]} |")
    lines.append("")
    lines.append(
        f"- 还原区间 PC 侧去重媒体引用：语音 {meta['restore_media_totals']['voices']} 条，"
        f"CG/BG 事件 {meta['restore_media_totals']['cg_or_bg_events']} 个，"
        f"BGM/SE 事件 {meta['restore_media_totals']['bgm_se_events']} 个"
    )
    lines.append("")

    lines.append("## 2. 分章统计")
    lines.append("")
    lines.append(
        "| 章节 | 候选区间 | 需还原 | 还原 PC 行数 | pure_delete | overwrite_censor | coexist_candidate | relocated_or_partial | ps3_pure_addition | non_story_system | no_action | 语音 | CG/BG | BGM/SE |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for chapter in ("1xxx IC", "2xxx CC", "3xxx Coda", "其他"):
        stats = meta["chapters"].get(chapter)
        if not stats:
            continue
        v = stats["verdicts"]
        lines.append(
            f"| {chapter} | {stats['blocks_total']} | {stats['restore_blocks']} | "
            f"{stats['restore_pc_rows']} | {v.get('pure_delete', 0)} | "
            f"{v.get('overwrite_censor', 0)} | {v.get('coexist_candidate', 0)} | "
            f"{v.get('relocated_or_partial', 0)} | {v.get('ps3_pure_addition', 0)} | "
            f"{v.get('non_story_system', 0)} | {v.get('no_action', 0)} | "
            f"{stats['restore_voices']} | {stats['restore_cg_or_bg_events']} | "
            f"{stats['restore_bgm_se_events']} |"
        )
    lines.append("")

    lines.append("## 3. 共存候选（coexist_candidate）清单")
    lines.append("")
    coexist = [e for e in entries if e["verdict"] == "coexist_candidate"]
    lines.append(f"共 {len(coexist)} 条，需维护者逐条拍板确认是否采用现场原生选项共存。")
    lines.append("")
    if not coexist:
        lines.append("- 无")
    for entry in coexist:
        lines.append(
            f"### `{entry['script_id']}#{entry['block_index']}`（{entry['chapter']}，PC {fmt_range(entry['pc_row_range'])} ↔ PS3 {fmt_range(entry['ps3_row_range'])}，kind=`{entry['kind']}`，置信度 `{entry['confidence']}`）"
        )
        lines.append("")
        lines.append(f"- **PC 原版简述**：{entry['pc_excerpt']}")
        lines.append(f"- **PS3 新写摘录**：{entry['ps3_excerpt']}")
        lines.append(f"- **判定理由**：{entry['rationale']}")
        lines.append("")

    lines.append("## 4. 挪位回述 / 混译拆句（relocated_or_partial）清单")
    lines.append("")
    relocated = [e for e in entries if e["verdict"] == "relocated_or_partial"]
    lines.append(
        f"共 {len(relocated)} 条，供防重与半句截断逐行落点审计。"
    )
    lines.append("")
    if not relocated:
        lines.append("- 无")
    for entry in relocated:
        lines.append(
            f"- **`{entry['script_id']}#{entry['block_index']}`**（{entry['chapter']}，PC {fmt_range(entry['pc_row_range'])} ↔ PS3 {fmt_range(entry['ps3_row_range'])}，置信度 `{entry['confidence']}`）"
        )
        lines.append(f"  - PC：{entry['pc_excerpt']}")
        lines.append(f"  - PS3：{entry['ps3_excerpt']}")
        lines.append(f"  - 理由：{entry['rationale']}")
    lines.append("")

    lines.append("## 5. 非 H / 净化与缝合改写清单（`overwrite_censor`，排除 `h_scene`）")
    lines.append("")
    non_h = [
        e
        for e in entries
        if e["verdict"] == "overwrite_censor" and e["censor_category"] != "h_scene"
    ]
    by_cat: dict[str, list[dict]] = {}
    for entry in non_h:
        by_cat.setdefault(entry["censor_category"], []).append(entry)
    lines.append(
        "口径：`verdict=overwrite_censor` 且 `censor_category != h_scene`，按类别分组展示，重点覆盖 `underage_drinking` / `smoking_or_other_cero` / `sexual_dialogue` 等非 H CERO D 净化及缝合过渡。"
    )
    lines.append("")
    lines.append("| censor_category | 区间数 |")
    lines.append("|---|---:|")
    for cat in sorted(by_cat.keys()):
        lines.append(f"| `{cat}` | {len(by_cat[cat])} |")
    if not by_cat:
        lines.append("| 无 | 0 |")
    lines.append("")
    for cat in sorted(by_cat.keys()):
        lines.append(f"### 5.{list(sorted(by_cat.keys())).index(cat) + 1} `{cat}`（{len(by_cat[cat])} 条）")
        lines.append("")
        for entry in by_cat[cat]:
            lines.append(
                f"- **`{entry['script_id']}#{entry['block_index']}`**（{entry['chapter']}，PC {fmt_range(entry['pc_row_range'])} ↔ PS3 {fmt_range(entry['ps3_row_range'])}，置信度 `{entry['confidence']}`）：{entry['rationale']}"
            )
            lines.append(f"  - PC：{entry['pc_excerpt']}")
            lines.append(f"  - PS3：{entry['ps3_excerpt']}")
        lines.append("")

    lines.append("## 6. 主要 H 场景删改脚本总览")
    lines.append("")
    h_related_entries = [
        e
        for e in entries
        if e["restore_required"]
        and e["censor_category"] in ("h_scene", "sexual_dialogue", "relocated_dialogue")
    ]
    h_scripts: dict[str, list[dict]] = {}
    for entry in h_related_entries:
        h_scripts.setdefault(entry["script_id"], []).append(entry)
    lines.append(
        "按剧本汇总 H / 亲密相关还原区间的 PC 行数、语音与素材引用数（按 PC 行数降序）。"
    )
    lines.append("")
    lines.append(
        "| 剧本 | 章节 | H相关区间 | 删除(pure_delete) | 覆盖(overwrite_censor) | 挪位 | 覆盖/替换 PC 行数 | 去重语音 | CG/BG 事件 | BGM/SE 事件 |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    h_rows = []
    for script_id, script_entries in h_scripts.items():
        pc_rows = sum(
            e["pc_row_count"] for e in script_entries if e["restore_required"]
        )
        voices = set()
        cg_bg = []
        bgm_se = []
        for e in script_entries:
            media = e.get("pc_media") or {}
            voices.update(media.get("voices") or [])
            cg_bg.extend(media.get("cg_or_bg_events") or [])
            bgm_se.extend(media.get("bgm_se_events") or [])
        cg_bg_unique = dedupe_events(cg_bg)
        bgm_se_unique = dedupe_events(bgm_se)
        h_rows.append(
            (
                script_id,
                script_entries[0]["chapter"],
                len(script_entries),
                sum(1 for e in script_entries if e["verdict"] == "pure_delete"),
                sum(1 for e in script_entries if e["verdict"] == "overwrite_censor"),
                sum(1 for e in script_entries if e["verdict"] == "relocated_or_partial"),
                pc_rows,
                len(voices),
                len(cg_bg_unique),
                len(bgm_se_unique),
            )
        )
    h_rows.sort(key=lambda item: (-item[6], item[0]))
    for row in h_rows:
        lines.append(
            f"| `{row[0]}` | {row[1]} | {row[2]} | {row[3]} | {row[4]} | {row[5]} | {row[6]} | {row[7]} | {row[8]} | {row[9]} |"
        )
    if not h_rows:
        lines.append("| 无 | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |")
    lines.append("")

    lines.append("## 7. `no_action` 抽样复核")
    lines.append("")
    no_actions = [e for e in entries if e["verdict"] == "no_action"]
    sample_count = min(20, len(no_actions))
    if sample_count <= 1:
        samples = no_actions[:sample_count]
    elif sample_count:
        samples = [
            no_actions[round(i * (len(no_actions) - 1) / (sample_count - 1))]
            for i in range(sample_count)
        ]
    else:
        samples = []
    lines.append(
        f"从全部 {len(no_actions)} 条 `no_action` 中按确定性等距抽样 {len(samples)} 条，展示判定理由与双边文本摘录供复核是否误放真删改。"
    )
    lines.append("")
    for entry in samples:
        lines.append(
            f"- **`{entry['script_id']}#{entry['block_index']}`**（{entry['chapter']}，kind=`{entry['kind']}`，PC {fmt_range(entry['pc_row_range'])} ↔ PS3 {fmt_range(entry['ps3_row_range'])}，category=`{entry['censor_category']}`，置信度 `{entry['confidence']}`）"
        )
        lines.append(f"  - 理由：{entry['rationale']}")
        lines.append(f"  - PC：{entry['pc_excerpt']}")
        lines.append(f"  - PS3：{entry['ps3_excerpt']}")
    if not samples:
        lines.append("- 无")
    lines.append("")

    lines.append("## 8. 复现与验收")
    lines.append("")
    lines.append(
        "- 生成：`python script/scope/build_pc_ps3_scope.py`（读取 `tmp/diff_packets/` 与 `tmp/p2b_shards/{S,R}*_verdicts.json`，幂等复跑）"
    )
    lines.append(
        "- 验收：`python script/checks/check_pc_ps3_scope.py`（独立校验覆盖闭合、枚举映射、章节覆盖与零本机绝对路径）"
    )
    lines.append(
        f"- 零差异剧本清单：`resource/pc_ps3_restore_scope.json` 的 `zero_diff_scripts`（{len(details['zero_diff_scripts'])} 个）"
    )
    lines.append("")
    return "\n".join(lines)


def scan_local_paths(scope: dict) -> None:
    text = json.dumps(scope, ensure_ascii=False)
    patterns = [
        (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
        (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
        (r"(?i)[\\/]Users[\\/]", "user home path"),
        (r"(?i)/home/", "unix home path"),
    ]
    for pattern, label in patterns:
        if re.search(pattern, text):
            fail(f"scope table contains local absolute path pattern: {label}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--diff-dir", default="tmp/diff_packets")
    parser.add_argument("--shard-dir", default="tmp/p2b_shards")
    parser.add_argument(
        "--out-scope", default="resource/pc_ps3_restore_scope.json"
    )
    parser.add_argument(
        "--out-report", default="tmp/p2_semantic_scope_report.md"
    )
    args = parser.parse_args()

    diff_dir = ROOT / args.diff_dir
    shard_dir = ROOT / args.shard_dir
    out_scope = ROOT / args.out_scope
    out_report = ROOT / args.out_report

    scope, details = build_scope(diff_dir, shard_dir)
    scan_local_paths(scope)
    report = build_report(scope, details)

    out_scope.parent.mkdir(parents=True, exist_ok=True)
    out_scope.write_text(
        json.dumps(scope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(report, encoding="utf-8")

    meta = scope["meta"]
    print(f"wrote {out_scope.relative_to(ROOT).as_posix()}")
    print(f"wrote {out_report.relative_to(ROOT).as_posix()}")
    print(
        f"scripts: {meta['common_scripts_total']} common = "
        f"{meta['zero_diff_scripts_total']} zero_diff + "
        f"{meta['candidate_scripts_total']} candidates"
    )
    print(f"blocks: {meta['blocks_total']} total, {meta['restore_blocks_total']} restore")
    for verdict in sorted(meta["blocks_by_verdict"].keys()):
        print(f"  {verdict}: {meta['blocks_by_verdict'][verdict]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
