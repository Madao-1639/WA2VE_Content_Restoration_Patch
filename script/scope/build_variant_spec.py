"""Build the declarative variant coexist spec for PC↔PS3 coexist candidates.

Usage:
    python script/scope/build_variant_spec.py

Inputs:
    resource/pc_ps3_restore_scope.json
    tmp/pc_ee_timeline.json
    tmp/pc_ee_cn_timeline.json
    tmp/ps3_jp_timeline.json
    resource/pc_restore_asset_manifest.json

Outputs:
    resource/pc_ps3_variant_spec.json

Standard library only; idempotent; writes zero local absolute paths.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

LOCAL_PATH_PATTERNS = [
    (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
    (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
    (r"(?i)[\\/]Users[\\/]", "user home path"),
    (r"(?i)/home/", "unix home path"),
]

# Curated native-choice wording per coexist point. Wording is deliberately
# restrained and in-story (no fourth-wall/meta language); status stays
# "draft_pending_maintainer_approval" until the maintainer signs off.
CHOICE_UI: dict[tuple[str, int], dict[str, str]] = {
    ("1012_030", 52): {
        "prompt_zh": "夜还很长——",
        "prompt_jp": "夜は、まだ――",
        "option_a_zh": "与和纱一同沉入夜色",
        "option_a_jp": "かずさとともに夜に沈む",
        "option_b_zh": "想起雪菜写下的字句",
        "option_b_jp": "雪菜の綴った言葉を思い返す",
    },
    ("2511", 14): {
        "prompt_zh": "麻理姐就在眼前——",
        "prompt_jp": "麻理さんが、すぐそばに――",
        "option_a_zh": "握紧她的手，不再松开",
        "option_a_jp": "その手を握り返し、離さない",
        "option_b_zh": "静下心，听她把话说完",
        "option_b_jp": "静かに、彼女の言葉へ耳を傾ける",
    },
}

OPTION_SEMANTICS = {
    "a": "PC 原版路线（branch_a_original）",
    "b": "全年龄改写路线（branch_b_all_ages）",
}


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing input: {path.relative_to(ROOT).as_posix()}")
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def scan_local_paths(payload: dict, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, text):
            fail(f"{label} contains local absolute path pattern: {name}")


def expand_range_indices(row_range: list[int], count: int, label: str) -> list[int]:
    if not isinstance(row_range, list) or not all(
        isinstance(x, int) and not isinstance(x, bool) for x in row_range
    ):
        fail(f"{label}: invalid row range {row_range!r}")
    if count == 0 and not row_range:
        return []
    if len(row_range) == count:
        indices = list(row_range)
    elif len(row_range) == 2 and count > 0 and row_range[1] - row_range[0] + 1 == count:
        indices = list(range(row_range[0], row_range[1] + 1))
    else:
        fail(f"{label}: cannot expand range {row_range!r} with count {count}")
    return indices


def canonical_event(event: dict) -> str:
    return json.dumps(
        {
            "kind": event.get("kind"),
            "fn": event.get("fn"),
            "args": event.get("args"),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def normalize_text(text: str | None) -> str:
    return (text or "").replace("\\n", "").replace("\n", "").strip()


def rows_aligned(
    pc_row: dict[str, Any], ps3_row: dict[str, Any]
) -> tuple[bool, str]:
    pc_text = normalize_text(pc_row.get("text_jp"))
    ps3_text = normalize_text(ps3_row.get("text_jp"))
    if pc_text and pc_text == ps3_text:
        return True, "identical_text"
    pc_voice = pc_row.get("voice")
    ps3_voice = ps3_row.get("voice")
    if (
        isinstance(pc_voice, str)
        and pc_voice
        and isinstance(ps3_voice, str)
        and pc_voice.lower() == ps3_voice.lower()
    ):
        return True, "same_voice"
    return False, "unaligned"


def find_anchor(
    pc_rows: list[dict],
    ps3_rows: list[dict],
    cn_by_idx: dict[int, dict],
    start_pc: int,
    start_ps3: int,
    step: int,
    label: str,
) -> dict[str, Any]:
    pc_idx, ps3_idx = start_pc, start_ps3
    for _ in range(16):
        if pc_idx < 0 or ps3_idx < 0 or pc_idx >= len(pc_rows) or ps3_idx >= len(ps3_rows):
            break
        aligned, basis = rows_aligned(pc_rows[pc_idx], ps3_rows[ps3_idx])
        if aligned:
            cn_row = cn_by_idx.get(pc_idx, {})
            return {
                "pc_row_idx": pc_idx,
                "ps3_row_idx": ps3_idx,
                "text_jp": pc_rows[pc_idx].get("text_jp") or "",
                "text_cn": cn_row.get("text_cn") or "",
                "ps3_text_jp": ps3_rows[ps3_idx].get("text_jp") or "",
                "alignment_basis": basis,
            }
        pc_idx += step
        ps3_idx += step
    fail(f"{label}: cannot find an aligned anchor near ({start_pc}, {start_ps3})")


def compact_voice_range(voices: list[str]) -> str:
    if not voices:
        return ""
    stems = [voice.rsplit(".", 1)[0] if "." in voice else voice for voice in voices]
    if len(stems) == 1:
        return stems[0]
    ordered = sorted(stems, key=str.lower)
    return f"{ordered[0]}\u2013{ordered[-1]}"


def build_manifest_event_index(manifest: dict) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for key in ("cg_bg_events", "bgm_se_events"):
        for record in manifest.get(key) or []:
            raw_args = (record.get("params") or {}).get("raw_args")
            event = {
                "kind": record.get("kind"),
                "fn": record.get("fn"),
                "args": raw_args,
            }
            index[canonical_event(event)] = record
    return index


def build_variants(
    scope: dict,
    pc_tl: dict[str, dict],
    cn_tl: dict[str, dict],
    ps3_tl: dict[str, dict],
    manifest: dict,
) -> tuple[list[dict], dict]:
    event_index = build_manifest_event_index(manifest)
    variants: list[dict] = []
    for script_id in sorted(scope.get("scripts", {})):
        entry = scope["scripts"][script_id]
        pc_rows = pc_tl[script_id]["rows"]
        ps3_rows = ps3_tl[script_id]["rows"]
        cn_by_idx = {row["row_idx"]: row for row in cn_tl[script_id]["rows"]}
        pc_voice_set = {
            row.get("voice").lower()
            for row in pc_rows
            if isinstance(row.get("voice"), str) and row.get("voice")
        }
        for block in sorted(entry.get("blocks", []), key=lambda b: b["block_index"]):
            if block.get("verdict") != "coexist_candidate":
                continue
            block_index = block["block_index"]
            label = f"{script_id}#{block_index}"
            pc_indices = expand_range_indices(
                block.get("pc_row_range"), block.get("pc_row_count"), f"{label} pc"
            )
            ps3_indices = expand_range_indices(
                block.get("ps3_row_range"), block.get("ps3_row_count"), f"{label} ps3"
            )
            if not pc_indices or not ps3_indices:
                fail(f"{label}: coexist candidate requires both PC and PS3 rows")
            anchor_before = find_anchor(
                pc_rows,
                ps3_rows,
                cn_by_idx,
                pc_indices[0] - 1,
                ps3_indices[0] - 1,
                -1,
                f"{label} anchor_before",
            )
            anchor_after = find_anchor(
                pc_rows,
                ps3_rows,
                cn_by_idx,
                pc_indices[-1] + 1,
                ps3_indices[-1] + 1,
                1,
                f"{label} anchor_after",
            )

            pc_media = block.get("pc_media") or {}
            voices = list(pc_media.get("voices") or [])
            cg_bg_events: list[dict] = []
            for event in pc_media.get("cg_or_bg_events") or []:
                record = event_index.get(canonical_event(event), {})
                cg_bg_events.append(
                    {
                        "event_id": record.get("event_id"),
                        "kind": event.get("kind"),
                        "fn": event.get("fn"),
                        "args": event.get("args"),
                        "status": record.get("status"),
                        "matched_members": record.get("matched_members", []),
                        "archives": record.get("archives", []),
                    }
                )
            bgm_se_events: list[dict] = []
            for event in pc_media.get("bgm_se_events") or []:
                record = event_index.get(canonical_event(event), {})
                bgm_se_events.append(
                    {
                        "event_id": record.get("event_id"),
                        "kind": event.get("kind"),
                        "fn": event.get("fn"),
                        "args": event.get("args"),
                        "status": record.get("status"),
                        "matched_members": record.get("matched_members", []),
                        "archives": record.get("archives", []),
                    }
                )
            cg_members = [
                member
                for event in cg_bg_events
                for member in event.get("matched_members") or []
            ]
            media_summary_parts = []
            media_summary_parts.append(
                f"CG/BG 事件 {len(cg_bg_events)} 个"
                + (f"（成员 {', '.join(cg_members)}）" if cg_members else "（无）")
            )
            media_summary_parts.append(
                f"BGM/SE 事件 {len(bgm_se_events)} 个"
                + (
                    "（"
                    + "; ".join(
                        f"{event['fn']} {event['args']}" for event in bgm_se_events
                    )
                    + "）"
                    if bgm_se_events
                    else "（无）"
                )
            )
            media_summary_parts.append(f"PC 语音 {len(voices)} 条")

            ps3_range_voices: list[str] = []
            for idx in ps3_indices:
                voice = ps3_rows[idx].get("voice")
                if isinstance(voice, str) and voice and voice not in ps3_range_voices:
                    ps3_range_voices.append(voice)
            console_voices = [
                voice for voice in ps3_range_voices if voice.lower() not in pc_voice_set
            ]
            shared_voices = [
                voice for voice in ps3_range_voices if voice.lower() in pc_voice_set
            ]

            ui = CHOICE_UI.get((script_id, block_index))
            if ui is None:
                fail(f"{label}: missing curated choice_ui wording")
            for key in (
                "prompt_zh",
                "prompt_jp",
                "option_a_zh",
                "option_a_jp",
                "option_b_zh",
                "option_b_jp",
            ):
                if not isinstance(ui.get(key), str) or not ui[key].strip():
                    fail(f"{label}: choice_ui.{key} must be non-empty")

            variant_id = f"variant_{script_id}_b{block_index}"
            variant = {
                "variant_id": variant_id,
                "script_id": script_id,
                "block_index": block_index,
                "chapter": entry.get("chapter"),
                "trigger_basis": "story_independent_rewrite",
                "censor_category": block.get("censor_category"),
                "confidence": block.get("confidence"),
                "rationale": block.get("rationale"),
                "anchor_before": anchor_before,
                "anchor_after": anchor_after,
                "needs_global_flag": False,
                "needs_global_flag_basis": (
                    f"两支在单剧本 `{script_id}` 内由 anchor_after（PC r{anchor_after['pc_row_idx']} ↔ "
                    f"PS3 r{anchor_after['ps3_row_idx']}）闭环汇合，后续行文无分支差异，且无跨剧本回指该分支的读取；"
                    "故不需要全局标记变量。"
                ),
                "choice_ui": {
                    "prompt_zh": ui["prompt_zh"],
                    "prompt_jp": ui["prompt_jp"],
                    "option_a_zh": ui["option_a_zh"],
                    "option_a_jp": ui["option_a_jp"],
                    "option_b_zh": ui["option_b_zh"],
                    "option_b_jp": ui["option_b_jp"],
                },
                "option_semantics": {
                    "option_a": OPTION_SEMANTICS["a"],
                    "option_b": OPTION_SEMANTICS["b"],
                },
                "branch_a_original": {
                    "pc_row_range": block.get("pc_row_range"),
                    "pc_row_indices": pc_indices,
                    "line_count": len(pc_indices),
                    "voices": voices,
                    "cg_bg_events": cg_bg_events,
                    "bgm_se_events": bgm_se_events,
                    "media_summary": "；".join(media_summary_parts),
                },
                "branch_b_all_ages": {
                    "ps3_row_range": block.get("ps3_row_range"),
                    "ps3_row_indices": ps3_indices,
                    "line_count": len(ps3_indices),
                    "console_voices": console_voices,
                    "console_voice_range": compact_voice_range(console_voices),
                    "shared_voices": shared_voices,
                },
                "status": "draft_pending_maintainer_approval",
            }
            variants.append(variant)
        # end blocks
    summary = {
        "coexist_candidates_total": len(variants),
        "variant_ids": [variant["variant_id"] for variant in variants],
        "scripts": sorted({variant["script_id"] for variant in variants}),
    }
    return variants, summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="resource/pc_ps3_restore_scope.json")
    parser.add_argument("--pc-timeline", default="tmp/pc_ee_timeline.json")
    parser.add_argument("--cn-timeline", default="tmp/pc_ee_cn_timeline.json")
    parser.add_argument("--ps3-timeline", default="tmp/ps3_jp_timeline.json")
    parser.add_argument(
        "--manifest", default="resource/pc_restore_asset_manifest.json"
    )
    parser.add_argument("--out", default="resource/pc_ps3_variant_spec.json")
    args = parser.parse_args()

    scope = load_json(ROOT / args.scope)
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema {scope.get('schema')!r}")
    pc_tl = {
        entry["script_id"]: entry
        for entry in load_json(ROOT / args.pc_timeline)["scripts"]
    }
    cn_tl = {
        entry["script_id"]: entry
        for entry in load_json(ROOT / args.cn_timeline)["scripts"]
    }
    ps3_tl = {
        entry["script_id"]: entry
        for entry in load_json(ROOT / args.ps3_timeline)["scripts"]
    }
    manifest = load_json(ROOT / args.manifest)

    variants, summary = build_variants(scope, pc_tl, cn_tl, ps3_tl, manifest)
    scope_coexist = scope.get("meta", {}).get("blocks_by_verdict", {}).get(
        "coexist_candidate"
    )
    if scope_coexist != len(variants):
        fail(
            f"coexist candidate count mismatch: scope={scope_coexist} spec={len(variants)}"
        )

    payload = {
        "schema": "wa2_pc_ps3_variant_spec/v1",
        "meta": {
            "generator": "script/scope/build_variant_spec.py",
            "inputs": {
                "scope": args.scope,
                "pc_timeline": args.pc_timeline,
                "cn_timeline": args.cn_timeline,
                "ps3_timeline": args.ps3_timeline,
                "asset_manifest": args.manifest,
            },
            "summary": summary,
            "trigger_basis_definitions": {
                "story_independent_rewrite": (
                    "全年龄改写段在语义上构成独立新写情节（非单纯压缩/净化），"
                    "以现场原生选项让 PC 原版与全年龄改写两支共存"
                )
            },
            "status_definitions": {
                "draft_pending_maintainer_approval": (
                    "声明式规格草案，选项文案与升格槽位待维护者终审拍板"
                )
            },
            "field_notes": {
                "anchor_before": "分叉前最后共同行（PC/PS3 双锚点，附双语文本）",
                "anchor_after": "汇合后第一共同行（PC/PS3 双锚点，附双语文本）",
                "option_semantics": (
                    "option_a 对应 PC 原版还原分支；option_b 对应 PS3 全年龄改写分支"
                ),
            },
        },
        "ve_exclusive_cg_promotions": [],
        "ve_exclusive_cg_promotion_policy": {
            "status": "reserved_until_release",
            "reserved_slots": ["S1", "S2"],
            "slot_definitions": {
                "S1": "发售后 VE 差分核验确认的 VE 专属新绘 CG",
                "S2": "发售后图像比对确认无和谐改画、PS3/PC 均无的 VE 专属高清重绘 CG",
            },
            "promotion_entry_fields": [
                "slot",
                "script_id",
                "block_index",
                "anchor_before_row_idx",
                "anchor_after_row_idx",
                "ve_member",
                "promotion_basis",
            ],
            "description": (
                "发售后若确认 WA2VE 含有 PS3/PC 基线均无的专属新绘 CG（S1/S2 两类），"
                "在此数组追加声明式升格条目，复用本表 anchor/choice_ui 机制进入原生选项共存，"
                "不修改既有 PC/PS3 两支条目；当前保留空数组。"
            ),
        },
        "variants": variants,
    }
    scan_local_paths(payload, "variant spec")
    out_path = ROOT / args.out
    dump_json(out_path, payload)
    print(
        f"variants={len(variants)} ids={','.join(summary['variant_ids'])} "
        f"wrote {out_path.relative_to(ROOT).as_posix()}"
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
