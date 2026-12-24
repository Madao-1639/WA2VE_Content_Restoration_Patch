"""Acceptance gate for relocation audit and declarative variant spec.

Usage:
    python script/checks/check_relocation_and_variants.py

Offline gate (tracked resource files only, no tmp/ dependency):
1. resource/pc_ps3_relocation_audit.json: 39/39 relocated_or_partial blocks
   closed; per block the PC partition (insert ∪ already_carried) equals the
   scope PC row set and is disjoint; the PS3 partition (remove ∪ keep) equals
   the scope PS3 row set and is disjoint; relocation_type in closed enum;
   paired_blocks / line_mappings / anti_dup_note valid; zero local paths.
2. resource/pc_ps3_variant_spec.json: 2/2 coexist_candidate blocks closed;
   branch ranges/voices/media exactly match pc_ps3_restore_scope.json;
   anchors/branch media cross-checked against the tracked asset manifest;
   bilingual choice_ui wording non-empty; zero local paths.
"""

from __future__ import annotations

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

RELOCATION_TYPES = {
    "moved_earlier",
    "moved_later",
    "merged_into_neighbor",
    "split_half_line",
    "mixed_delete_and_retain",
}

CHOICE_UI_FIELDS = (
    "prompt_zh",
    "prompt_jp",
    "option_a_zh",
    "option_a_jp",
    "option_b_zh",
    "option_b_jp",
)

VALID_EVENT_STATUSES = {"resolved", "control_only", "unresolved"}


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path, label: str) -> dict:
    if not path.is_file():
        fail(f"missing {label}: {path.relative_to(ROOT).as_posix()}")
    return json.loads(path.read_text(encoding="utf-8"))


def scan_local_paths(payload: object, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, text):
            fail(f"{label} contains local absolute path pattern: {name}")


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def expand_range_indices(row_range: list[int], count: int, label: str) -> list[int]:
    if not isinstance(row_range, list) or not all(is_int(x) for x in row_range):
        fail(f"{label}: invalid row range {row_range!r}")
    if count == 0 and not row_range:
        return []
    if len(row_range) == count:
        indices = list(row_range)
    elif len(row_range) == 2 and count > 0 and row_range[1] - row_range[0] + 1 == count:
        indices = list(range(row_range[0], row_range[1] + 1))
    else:
        fail(f"{label}: cannot expand range {row_range!r} with count {count}")
    if len(set(indices)) != len(indices):
        fail(f"{label}: duplicate row indices")
    return sorted(indices)


def validate_int_list(value: object, label: str) -> list[int]:
    if not isinstance(value, list) or not all(is_int(x) for x in value):
        fail(f"{label}: must be an integer array")
    if len(set(value)) != len(value):
        fail(f"{label}: duplicate row indices")
    return sorted(value)


def validate_partition(
    left: list[int], right: list[int], expected: list[int], label: str
) -> None:
    left_set, right_set = set(left), set(right)
    if left_set & right_set:
        fail(f"{label}: sets overlap: {sorted(left_set & right_set)[:5]}")
    if left_set | right_set != set(expected):
        missing = sorted(set(expected) - (left_set | right_set))
        extra = sorted((left_set | right_set) - set(expected))
        fail(f"{label}: partition mismatch (missing={missing[:5]}, extra={extra[:5]})")


def canonical_event(key: dict, event: dict) -> str:
    return json.dumps(
        {
            "kind": event.get("kind"),
            "fn": event.get("fn"),
            "args": event.get("args"),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def collect_scope_relocated(scope: dict) -> dict[tuple[str, int], dict]:
    result: dict[tuple[str, int], dict] = {}
    for script_id, entry in scope.get("scripts", {}).items():
        for block in entry.get("blocks", []):
            if block.get("verdict") == "relocated_or_partial":
                result[(script_id, block["block_index"])] = {
                    "script_entry": entry,
                    "block": block,
                }
    return result


def collect_scope_coexist(scope: dict) -> dict[tuple[str, int], dict]:
    result: dict[tuple[str, int], dict] = {}
    for script_id, entry in scope.get("scripts", {}).items():
        for block in entry.get("blocks", []):
            if block.get("verdict") == "coexist_candidate":
                result[(script_id, block["block_index"])] = {
                    "script_entry": entry,
                    "block": block,
                }
    return result


def check_relocation_audit(scope: dict, audit: dict) -> dict[str, Any]:
    if audit.get("schema") != "wa2_pc_ps3_relocation_audit/v1":
        fail(f"unexpected relocation audit schema {audit.get('schema')!r}")
    scan_local_paths(audit, "relocation audit")
    meta = audit.get("meta") or {}
    blocks = audit.get("blocks")
    if not isinstance(blocks, list):
        fail("relocation audit blocks must be a list")

    expected = collect_scope_relocated(scope)
    expected_count = scope.get("meta", {}).get("blocks_by_verdict", {}).get(
        "relocated_or_partial"
    )
    if len(expected) != expected_count:
        fail(
            f"scope relocated_or_partial count {len(expected)} != meta {expected_count}"
        )

    seen: dict[tuple[str, int], dict] = {}
    type_counts: dict[str, int] = {}
    for entry in blocks:
        if not isinstance(entry, dict):
            fail("relocation audit block entry must be object")
        script_id = entry.get("script_id")
        block_index = entry.get("block_index")
        if not isinstance(script_id, str) or not is_int(block_index):
            fail("relocation audit block invalid script_id/block_index")
        key = (script_id, block_index)
        if key in seen:
            fail(f"relocation audit duplicate block {key}")
        seen[key] = entry
        label = f"{script_id}#{block_index}"
        if key not in expected:
            fail(f"{label}: not a relocated_or_partial block in scope")
        scope_entry = expected[key]
        entry_chapter = scope_entry["script_entry"].get("chapter")
        block = scope_entry["block"]
        if entry.get("chapter") != entry_chapter:
            fail(f"{label}: chapter {entry.get('chapter')!r} != {entry_chapter!r}")

        pc_row_set = expand_range_indices(
            block.get("pc_row_range"), block.get("pc_row_count"), f"{label} scope pc"
        )
        ps3_row_set = expand_range_indices(
            block.get("ps3_row_range"), block.get("ps3_row_count"), f"{label} scope ps3"
        )
        pc_insert = validate_int_list(
            entry.get("pc_rows_to_insert"), f"{label} pc_rows_to_insert"
        )
        pc_carried = validate_int_list(
            entry.get("pc_rows_already_carried"), f"{label} pc_rows_already_carried"
        )
        ps3_remove = validate_int_list(
            entry.get("ps3_rows_to_remove"), f"{label} ps3_rows_to_remove"
        )
        ps3_keep = validate_int_list(
            entry.get("ps3_rows_to_keep"), f"{label} ps3_rows_to_keep"
        )
        validate_partition(pc_insert, pc_carried, pc_row_set, f"{label} PC rows")
        validate_partition(ps3_remove, ps3_keep, ps3_row_set, f"{label} PS3 rows")

        relocation_type = entry.get("relocation_type")
        if relocation_type not in RELOCATION_TYPES:
            fail(f"{label}: invalid relocation_type {relocation_type!r}")
        type_counts[relocation_type] = type_counts.get(relocation_type, 0) + 1

        script_block_indices = {
            b["block_index"] for b in scope_entry["script_entry"].get("blocks", [])
        }
        paired = entry.get("paired_blocks")
        if not isinstance(paired, list) or not all(is_int(x) for x in paired):
            fail(f"{label}: paired_blocks must be integer array")
        if block_index not in paired:
            fail(f"{label}: paired_blocks must include self")
        unknown = sorted(set(paired) - script_block_indices)
        if unknown:
            fail(f"{label}: paired_blocks unknown in same script: {unknown[:5]}")

        mappings = entry.get("line_mappings")
        if not isinstance(mappings, list) or not mappings:
            fail(f"{label}: line_mappings must be a non-empty array")
        for index, mapping in enumerate(mappings):
            if not isinstance(mapping, dict):
                fail(f"{label}: line_mappings[{index}] must be object")
            for field in ("pc_row_idx", "ps3_row_idx"):
                value = mapping.get(field)
                if value is not None and not is_int(value):
                    fail(f"{label}: line_mappings[{index}].{field} invalid")
            for field in ("relation", "note"):
                value = mapping.get(field)
                if not isinstance(value, str) or not value.strip():
                    fail(f"{label}: line_mappings[{index}].{field} empty")
        anti_dup = entry.get("anti_dup_note")
        if not isinstance(anti_dup, str) or not anti_dup.strip():
            fail(f"{label}: anti_dup_note empty")

    missing = sorted(set(expected) - set(seen))
    if missing:
        fail(f"relocation audit missing blocks: {missing[:5]}")
    if meta.get("blocks_total") != len(expected):
        fail(
            f"relocation audit meta.blocks_total {meta.get('blocks_total')} != "
            f"{len(expected)}"
        )
    declared_types = meta.get("relocation_type_counts") or {}
    for name in RELOCATION_TYPES:
        if declared_types.get(name, 0) != type_counts.get(name, 0):
            fail(
                f"relocation audit meta.relocation_type_counts[{name}] "
                f"{declared_types.get(name, 0)} != {type_counts.get(name, 0)}"
            )
    return {
        "blocks": len(seen),
        "scripts": len({key[0] for key in seen}),
        "type_counts": type_counts,
    }


def check_variant_spec(
    scope: dict, spec: dict, manifest: dict
) -> dict[str, Any]:
    if spec.get("schema") != "wa2_pc_ps3_variant_spec/v1":
        fail(f"unexpected variant spec schema {spec.get('schema')!r}")
    scan_local_paths(spec, "variant spec")
    if not isinstance(spec.get("ve_exclusive_cg_promotions"), list):
        fail("variant spec ve_exclusive_cg_promotions must be a list")
    policy = spec.get("ve_exclusive_cg_promotion_policy")
    if not isinstance(policy, dict):
        fail("variant spec requires ve_exclusive_cg_promotion_policy object")
    for field in ("status", "reserved_slots", "description"):
        if not policy.get(field):
            fail(f"variant spec promotion policy missing {field}")

    expected = collect_scope_coexist(scope)
    expected_count = scope.get("meta", {}).get("blocks_by_verdict", {}).get(
        "coexist_candidate"
    )
    if len(expected) != expected_count:
        fail(
            f"scope coexist_candidate count {len(expected)} != meta {expected_count}"
        )

    manifest_events: set[str] = set()
    for key in ("cg_bg_events", "bgm_se_events"):
        for record in manifest.get(key) or []:
            manifest_events.add(
                canonical_event(
                    key,
                    {
                        "kind": record.get("kind"),
                        "fn": record.get("fn"),
                        "args": (record.get("params") or {}).get("raw_args"),
                    },
                )
            )

    variants = spec.get("variants")
    if not isinstance(variants, list):
        fail("variant spec variants must be a list")
    seen: dict[tuple[str, int], dict] = {}
    variant_ids: set[str] = set()
    for variant in variants:
        if not isinstance(variant, dict):
            fail("variant entry must be object")
        variant_id = variant.get("variant_id")
        if not isinstance(variant_id, str) or not variant_id:
            fail("variant entry missing variant_id")
        if variant_id in variant_ids:
            fail(f"duplicate variant_id {variant_id}")
        variant_ids.add(variant_id)
        script_id = variant.get("script_id")
        block_index = variant.get("block_index")
        if not isinstance(script_id, str) or not is_int(block_index):
            fail(f"{variant_id}: invalid script_id/block_index")
        key = (script_id, block_index)
        if key in seen:
            fail(f"duplicate variant block {key}")
        seen[key] = variant
        label = f"{script_id}#{block_index}"
        if key not in expected:
            fail(f"{label}: not a coexist_candidate in scope")
        scope_entry = expected[key]
        block = scope_entry["block"]
        if variant.get("chapter") != scope_entry["script_entry"].get("chapter"):
            fail(f"{label}: chapter mismatch")
        if variant.get("trigger_basis") != "story_independent_rewrite":
            fail(f"{label}: trigger_basis must be story_independent_rewrite")
        if variant.get("needs_global_flag") is not False:
            fail(f"{label}: needs_global_flag must be false")
        if not isinstance(variant.get("needs_global_flag_basis"), str) or not variant[
            "needs_global_flag_basis"
        ].strip():
            fail(f"{label}: needs_global_flag_basis must be non-empty")
        if variant.get("status") != "draft_pending_maintainer_approval":
            fail(f"{label}: status must be draft_pending_maintainer_approval")

        ui = variant.get("choice_ui")
        if not isinstance(ui, dict):
            fail(f"{label}: choice_ui must be object")
        for field in CHOICE_UI_FIELDS:
            value = ui.get(field)
            if not isinstance(value, str) or not value.strip():
                fail(f"{label}: choice_ui.{field} must be non-empty string")

        pc_row_set = expand_range_indices(
            block.get("pc_row_range"), block.get("pc_row_count"), f"{label} pc"
        )
        ps3_row_set = expand_range_indices(
            block.get("ps3_row_range"), block.get("ps3_row_count"), f"{label} ps3"
        )
        branch_a = variant.get("branch_a_original")
        branch_b = variant.get("branch_b_all_ages")
        if not isinstance(branch_a, dict) or not isinstance(branch_b, dict):
            fail(f"{label}: branch_a_original / branch_b_all_ages must be objects")
        if branch_a.get("pc_row_range") != block.get("pc_row_range"):
            fail(f"{label}: branch_a pc_row_range mismatch scope")
        if branch_a.get("line_count") != block.get("pc_row_count"):
            fail(f"{label}: branch_a line_count mismatch scope")
        if branch_a.get("pc_row_indices") != pc_row_set:
            fail(f"{label}: branch_a pc_row_indices mismatch scope row set")
        pc_media = block.get("pc_media") or {}
        if branch_a.get("voices") != list(pc_media.get("voices") or []):
            fail(f"{label}: branch_a voices mismatch scope pc_media")
        expected_cg = {
            canonical_event("cg_bg", event)
            for event in pc_media.get("cg_or_bg_events") or []
        }
        expected_bs = {
            canonical_event("bgm_se", event)
            for event in pc_media.get("bgm_se_events") or []
        }
        actual_cg = {
            canonical_event("cg_bg", event)
            for event in branch_a.get("cg_bg_events") or []
        }
        actual_bs = {
            canonical_event("bgm_se", event)
            for event in branch_a.get("bgm_se_events") or []
        }
        if actual_cg != expected_cg:
            fail(f"{label}: branch_a cg_bg_events mismatch scope")
        if actual_bs != expected_bs:
            fail(f"{label}: branch_a bgm_se_events mismatch scope")
        for event in (branch_a.get("cg_bg_events") or []) + (
            branch_a.get("bgm_se_events") or []
        ):
            key_text = canonical_event("x", event)
            if key_text not in manifest_events:
                fail(f"{label}: branch_a event not found in asset manifest")
            status = event.get("status")
            if status not in VALID_EVENT_STATUSES:
                fail(f"{label}: branch_a event invalid status {status!r}")
            if status == "resolved" and not event.get("matched_members"):
                fail(f"{label}: resolved branch_a event missing matched_members")

        if branch_b.get("ps3_row_range") != block.get("ps3_row_range"):
            fail(f"{label}: branch_b ps3_row_range mismatch scope")
        if branch_b.get("line_count") != block.get("ps3_row_count"):
            fail(f"{label}: branch_b line_count mismatch scope")
        if branch_b.get("ps3_row_indices") != ps3_row_set:
            fail(f"{label}: branch_b ps3_row_indices mismatch scope row set")
        console_voices = branch_b.get("console_voices")
        if not isinstance(console_voices, list) or not all(
            isinstance(v, str) and v for v in console_voices
        ):
            fail(f"{label}: branch_b console_voices must be non-empty strings")
        if not console_voices:
            fail(f"{label}: branch_b requires at least one console newly recorded voice")
        if not isinstance(branch_b.get("console_voice_range"), str) or not branch_b[
            "console_voice_range"
        ].strip():
            fail(f"{label}: branch_b console_voice_range empty")

        anchor_before = variant.get("anchor_before")
        anchor_after = variant.get("anchor_after")
        for name, anchor in (("anchor_before", anchor_before), ("anchor_after", anchor_after)):
            if not isinstance(anchor, dict):
                fail(f"{label}: {name} must be object")
            for field in ("pc_row_idx", "ps3_row_idx"):
                if not is_int(anchor.get(field)):
                    fail(f"{label}: {name}.{field} must be integer")
            for field in ("text_jp", "text_cn"):
                if not isinstance(anchor.get(field), str) or not anchor[field].strip():
                    fail(f"{label}: {name}.{field} must be non-empty string")
        if anchor_before["pc_row_idx"] >= pc_row_set[0]:
            fail(f"{label}: anchor_before pc_row_idx must precede block PC rows")
        if anchor_before["ps3_row_idx"] >= ps3_row_set[0]:
            fail(f"{label}: anchor_before ps3_row_idx must precede block PS3 rows")
        if anchor_after["pc_row_idx"] <= pc_row_set[-1]:
            fail(f"{label}: anchor_after pc_row_idx must follow block PC rows")
        if anchor_after["ps3_row_idx"] <= ps3_row_set[-1]:
            fail(f"{label}: anchor_after ps3_row_idx must follow block PS3 rows")

    missing = sorted(set(expected) - set(seen))
    if missing:
        fail(f"variant spec missing coexist blocks: {missing[:5]}")
    declared_total = (spec.get("meta") or {}).get("summary", {}).get(
        "coexist_candidates_total"
    )
    if declared_total != len(expected):
        fail(
            f"variant spec meta.summary.coexist_candidates_total {declared_total} != "
            f"{len(expected)}"
        )
    return {"variants": len(seen), "variant_ids": sorted(variant_ids)}


def main() -> int:
    scope = load_json(ROOT / "resource" / "pc_ps3_restore_scope.json", "restore scope")
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema {scope.get('schema')!r}")
    audit = load_json(
        ROOT / "resource" / "pc_ps3_relocation_audit.json", "relocation audit"
    )
    spec = load_json(
        ROOT / "resource" / "pc_ps3_variant_spec.json", "variant spec"
    )
    manifest = load_json(
        ROOT / "resource" / "pc_restore_asset_manifest.json", "asset manifest"
    )
    audit_summary = check_relocation_audit(scope, audit)
    variant_summary = check_variant_spec(scope, spec, manifest)
    print(
        f"relocation audit: blocks={audit_summary['blocks']} "
        f"scripts={audit_summary['scripts']} types={audit_summary['type_counts']}"
    )
    print(
        f"variant spec: variants={variant_summary['variants']} "
        f"ids={','.join(variant_summary['variant_ids'])}"
    )
    print("PASS: relocation audit and variant spec gate passed")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
