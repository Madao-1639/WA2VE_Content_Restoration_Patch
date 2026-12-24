"""Aggregate the 39-block relocated_or_partial line audit.

Usage:
    python script/scope/build_relocation_audit.py

Inputs:
    resource/pc_ps3_restore_scope.json
    tmp/p2f_relocation_shards/<group>.json (line-by-line audit decisions)
    tmp/pc_ee_timeline.json
    tmp/pc_ee_cn_timeline.json
    tmp/ps3_jp_timeline.json

Outputs:
    resource/pc_ps3_relocation_audit.json
    tmp/p2_relocation_audit_report.md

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

RELOCATION_TYPES = (
    "moved_earlier",
    "moved_later",
    "merged_into_neighbor",
    "split_half_line",
    "mixed_delete_and_retain",
)

SHARD_SCHEMA = "wa2_p2f_relocation_shard/v1"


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
        fail(f"{label}: duplicate row indices in scope range")
    return sorted(indices)


def clean_text(value: object, limit: int = 160) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ⏎ ").replace("|", "\\|")
    text = text.strip()
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def validate_int_list(value: object, label: str) -> list[int]:
    if not isinstance(value, list) or not all(is_int(x) for x in value):
        fail(f"{label}: must be an integer array")
    if len(set(value)) != len(value):
        fail(f"{label}: duplicate row indices")
    return sorted(value)


def validate_partition(
    left: list[int],
    right: list[int],
    expected: list[int],
    label: str,
) -> None:
    left_set = set(left)
    right_set = set(right)
    if left_set & right_set:
        fail(f"{label}: left/right sets must be disjoint (overlap={sorted(left_set & right_set)[:5]})")
    if left_set | right_set != set(expected):
        missing = sorted(set(expected) - (left_set | right_set))
        extra = sorted((left_set | right_set) - set(expected))
        fail(f"{label}: partition mismatch (missing={missing[:5]}, extra={extra[:5]})")


def collect_scope_blocks(scope: dict) -> dict[tuple[str, int], dict]:
    blocks: dict[tuple[str, int], dict] = {}
    for script_id, entry in sorted(scope.get("scripts", {}).items()):
        for block in entry.get("blocks", []):
            if block.get("verdict") != "relocated_or_partial":
                continue
            key = (script_id, block["block_index"])
            if key in blocks:
                fail(f"duplicate scope block {key}")
            blocks[key] = {
                "scope_entry": entry,
                "block": block,
            }
    return blocks


def load_shards(shard_dir: Path) -> dict[tuple[str, int], tuple[str, dict]]:
    decisions: dict[tuple[str, int], tuple[str, dict]] = {}
    paths = sorted(shard_dir.glob("G*.json"))
    if not paths:
        fail(f"no relocation shard files found under {shard_dir.relative_to(ROOT).as_posix()}")
    for path in paths:
        data = load_json(path)
        if data.get("schema") != SHARD_SCHEMA:
            fail(f"{path.name}: unexpected shard schema {data.get('schema')!r}")
        group = data.get("group")
        if group != path.stem:
            fail(f"{path.name}: group {group!r} does not match file name")
        blocks = data.get("blocks")
        if not isinstance(blocks, list):
            fail(f"{path.name}: blocks must be a list")
        for raw in blocks:
            if not isinstance(raw, dict):
                fail(f"{path.name}: block entry must be object")
            script_id = raw.get("script_id")
            block_index = raw.get("block_index")
            if not isinstance(script_id, str) or not is_int(block_index):
                fail(f"{path.name}: invalid script_id/block_index")
            key = (script_id, block_index)
            if key in decisions:
                fail(f"{path.name}: duplicate block {key}")
            decisions[key] = (group, raw)
    return decisions


def validate_and_compose(
    scope: dict,
    decisions: dict[tuple[str, int], tuple[str, dict]],
) -> list[dict]:
    scope_blocks = collect_scope_blocks(scope)
    missing = sorted(set(scope_blocks) - set(decisions))
    extra = sorted(set(decisions) - set(scope_blocks))
    if missing:
        fail(f"audit shards missing {len(missing)} relocated blocks: {missing[:5]}")
    if extra:
        fail(f"audit shards contain {len(extra)} non-relocated blocks: {extra[:5]}")

    composed: list[dict] = []
    for key in sorted(scope_blocks, key=lambda item: (item[0], item[1])):
        script_id, block_index = key
        entry = scope_blocks[key]["scope_entry"]
        block = scope_blocks[key]["block"]
        group, raw = decisions[key]
        label = f"{script_id}#{block_index}"
        chapter = raw.get("chapter")
        if chapter != entry.get("chapter"):
            fail(f"{label}: chapter {chapter!r} != scope {entry.get('chapter')!r}")

        pc_row_set = expand_range_indices(
            block.get("pc_row_range"), block.get("pc_row_count"), f"{label} pc"
        )
        ps3_row_set = expand_range_indices(
            block.get("ps3_row_range"), block.get("ps3_row_count"), f"{label} ps3"
        )
        pc_insert = validate_int_list(
            raw.get("pc_rows_to_insert"), f"{label} pc_rows_to_insert"
        )
        pc_carried = validate_int_list(
            raw.get("pc_rows_already_carried"), f"{label} pc_rows_already_carried"
        )
        ps3_remove = validate_int_list(
            raw.get("ps3_rows_to_remove"), f"{label} ps3_rows_to_remove"
        )
        ps3_keep = validate_int_list(
            raw.get("ps3_rows_to_keep"), f"{label} ps3_rows_to_keep"
        )
        validate_partition(pc_insert, pc_carried, pc_row_set, f"{label} PC rows")
        validate_partition(ps3_remove, ps3_keep, ps3_row_set, f"{label} PS3 rows")

        relocation_type = raw.get("relocation_type")
        if relocation_type not in RELOCATION_TYPES:
            fail(f"{label}: invalid relocation_type {relocation_type!r}")

        script_block_indices = {
            b["block_index"] for b in entry.get("blocks", [])
        }
        paired_blocks = raw.get("paired_blocks")
        if not isinstance(paired_blocks, list) or not all(
            is_int(x) for x in paired_blocks
        ):
            fail(f"{label}: paired_blocks must be an integer array")
        if block_index not in paired_blocks:
            fail(f"{label}: paired_blocks must include the block itself")
        bad_pairs = sorted(set(paired_blocks) - script_block_indices)
        if bad_pairs:
            fail(f"{label}: paired_blocks unknown in same script: {bad_pairs[:5]}")

        line_mappings = raw.get("line_mappings")
        if not isinstance(line_mappings, list) or not line_mappings:
            fail(f"{label}: line_mappings must be a non-empty array")
        normalized_mappings: list[dict] = []
        for idx, mapping in enumerate(line_mappings):
            if not isinstance(mapping, dict):
                fail(f"{label}: line_mappings[{idx}] must be object")
            for field in ("pc_row_idx", "ps3_row_idx"):
                value = mapping.get(field)
                if value is not None and not is_int(value):
                    fail(f"{label}: line_mappings[{idx}].{field} must be int or null")
            relation = mapping.get("relation")
            note = mapping.get("note")
            if not isinstance(relation, str) or not relation.strip():
                fail(f"{label}: line_mappings[{idx}].relation must be non-empty string")
            if not isinstance(note, str) or not note.strip():
                fail(f"{label}: line_mappings[{idx}].note must be non-empty string")
            normalized_mappings.append(
                {
                    "pc_row_idx": mapping.get("pc_row_idx"),
                    "ps3_row_idx": mapping.get("ps3_row_idx"),
                    "relation": relation.strip(),
                    "note": note.strip(),
                }
            )

        anti_dup_note = raw.get("anti_dup_note")
        if not isinstance(anti_dup_note, str) or not anti_dup_note.strip():
            fail(f"{label}: anti_dup_note must be a non-empty string")

        composed.append(
            {
                "script_id": script_id,
                "block_index": block_index,
                "chapter": entry.get("chapter"),
                "kind": block.get("kind"),
                "censor_category": block.get("censor_category"),
                "confidence": block.get("confidence"),
                "paired_blocks": sorted(set(paired_blocks)),
                "relocation_type": relocation_type,
                "pc_row_range": block.get("pc_row_range"),
                "ps3_row_range": block.get("ps3_row_range"),
                "pc_row_count": block.get("pc_row_count"),
                "ps3_row_count": block.get("ps3_row_count"),
                "pc_rows_to_insert": pc_insert,
                "pc_rows_already_carried": pc_carried,
                "ps3_rows_to_remove": ps3_remove,
                "ps3_rows_to_keep": ps3_keep,
                "line_mappings": normalized_mappings,
                "anti_dup_note": anti_dup_note.strip(),
                "audit_group": group,
            }
        )
    return composed


def build_payload(
    scope: dict, composed: list[dict], shard_dir: Path
) -> dict:
    from collections import Counter

    type_counts = Counter(entry["relocation_type"] for entry in composed)
    script_ids = sorted({entry["script_id"] for entry in composed})
    meta = {
        "generator": "script/scope/build_relocation_audit.py",
        "inputs": {
            "scope": "resource/pc_ps3_restore_scope.json",
            "audit_shards_dir": shard_dir.relative_to(ROOT).as_posix(),
            "shard_files": sorted(p.name for p in shard_dir.glob("G*.json")),
            "timelines": [
                "tmp/pc_ee_timeline.json",
                "tmp/pc_ee_cn_timeline.json",
                "tmp/ps3_jp_timeline.json",
            ],
        },
        "blocks_total": len(composed),
        "scripts_total": len(script_ids),
        "scripts": script_ids,
        "relocation_types": list(RELOCATION_TYPES),
        "relocation_type_counts": {
            name: type_counts.get(name, 0) for name in RELOCATION_TYPES
        },
        "totals": {
            "pc_rows_to_insert": sum(len(e["pc_rows_to_insert"]) for e in composed),
            "pc_rows_already_carried": sum(
                len(e["pc_rows_already_carried"]) for e in composed
            ),
            "ps3_rows_to_remove": sum(
                len(e["ps3_rows_to_remove"]) for e in composed
            ),
            "ps3_rows_to_keep": sum(len(e["ps3_rows_to_keep"]) for e in composed),
        },
        "field_notes": {
            "paired_blocks": "同剧本内与本块存在挪位/配对关系的块号（含本块自身）",
            "relocation_type": (
                "封闭枚举：moved_earlier / moved_later / merged_into_neighbor / "
                "split_half_line / mixed_delete_and_retain"
            ),
            "pc_rows_to_insert": "还原时须从 PC 原版插回的精确 row_idx",
            "pc_rows_already_carried": (
                "PC 原行已无损存在于 PS3 保留位、无须重复插回的 row_idx"
            ),
            "ps3_rows_to_remove": "为防读两遍或防半句残留而须删去的 PS3 row_idx",
            "ps3_rows_to_keep": "该块内仍保留不动的 PS3 row_idx",
            "line_mappings": "逐处挪位/合并/拆句的 PC 原行与 PS3 对应行关系",
            "anti_dup_note": "防重复阅读与防半句截断结论",
        },
        "scope_meta_blocks_by_verdict_relocated_or_partial": (
            scope.get("meta", {}).get("blocks_by_verdict", {}).get(
                "relocated_or_partial"
            )
        ),
    }
    return {
        "schema": "wa2_pc_ps3_relocation_audit/v1",
        "meta": meta,
        "blocks": composed,
    }


def render_report(
    payload: dict,
    pc_tl: dict[str, dict],
    cn_tl: dict[str, dict],
    ps3_tl: dict[str, dict],
) -> str:
    meta = payload["meta"]
    lines: list[str] = []
    lines.append("# P2-F 39 处 `relocated_or_partial` 逐行防重落点审计报告")
    lines.append("")
    lines.append(
        "本报告由 `script/scope/build_relocation_audit.py` 生成，聚合 7 组并行逐行审读分片的落点结论。"
    )
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append(
        f"- 审计块数：**{meta['blocks_total']}**；涉及剧本 **{meta['scripts_total']}** 个："
        + "、".join(f"`{sid}`" for sid in meta["scripts"])
    )
    lines.append(
        "- 挪位类型分布："
        + "，".join(
            f"`{name}` {count}"
            for name, count in meta["relocation_type_counts"].items()
        )
    )
    totals = meta["totals"]
    lines.append(
        f"- 行级操作合计：PC 插回 **{totals['pc_rows_to_insert']}** 行；"
        f"PC 已承载 **{totals['pc_rows_already_carried']}** 行；"
        f"PS3 删去 **{totals['ps3_rows_to_remove']}** 行；"
        f"PS3 保留 **{totals['ps3_rows_to_keep']}** 行"
    )
    lines.append("")
    lines.append("## 汇总表")
    lines.append("")
    lines.append(
        "| 剧本 | 块 | 类型 | 配对块 | PC 插回 | PC 已承载 | PS3 删去 | PS3 保留 |"
    )
    lines.append("|---|---:|---|---|---|---|---|---|")
    for entry in payload["blocks"]:
        pairs = ",".join(f"#{x}" for x in entry["paired_blocks"])
        lines.append(
            f"| `{entry['script_id']}` | #{entry['block_index']} | "
            f"`{entry['relocation_type']}` | {pairs} | "
            f"{len(entry['pc_rows_to_insert'])} | "
            f"{len(entry['pc_rows_already_carried'])} | "
            f"{len(entry['ps3_rows_to_remove'])} | "
            f"{len(entry['ps3_rows_to_keep'])} |"
        )
    lines.append("")
    lines.append("## 逐块操作单")
    lines.append("")

    def row_text(timeline_rows: list[dict], idx: int, cn_by_idx: dict | None) -> str:
        if idx < 0 or idx >= len(timeline_rows):
            return "（越界）"
        row = timeline_rows[idx]
        parts = []
        voice = row.get("voice")
        if voice:
            parts.append(f"♪ {voice}")
        jp = clean_text(row.get("text_jp"))
        if jp:
            parts.append(f"JP: {jp}")
        if cn_by_idx is not None:
            cn = clean_text((cn_by_idx.get(idx) or {}).get("text_cn"))
            if cn:
                parts.append(f"CN: {cn}")
        text = " / ".join(parts)
        return text if text else "（无文本）"

    for entry in payload["blocks"]:
        script_id = entry["script_id"]
        block_index = entry["block_index"]
        pc_rows = pc_tl[script_id]["rows"]
        ps3_rows = ps3_tl[script_id]["rows"]
        cn_by_idx = {r["row_idx"]: r for r in cn_tl[script_id]["rows"]}
        lines.append(f"### `{script_id}#{block_index}`")
        lines.append("")
        lines.append(
            f"- 章节 `{entry['chapter']}`；kind `{entry['kind']}`；"
            f"censor_category `{entry['censor_category']}`；confidence `{entry['confidence']}`"
        )
        lines.append(
            f"- 挪位类型：`{entry['relocation_type']}`；"
            f"配对块：{', '.join('#' + str(x) for x in entry['paired_blocks'])}"
        )
        lines.append(
            f"- `pc_rows_to_insert`：`{entry['pc_rows_to_insert']}`；"
            f"`pc_rows_already_carried`：`{entry['pc_rows_already_carried']}`"
        )
        lines.append(
            f"- `ps3_rows_to_remove`：`{entry['ps3_rows_to_remove']}`；"
            f"`ps3_rows_to_keep`：`{entry['ps3_rows_to_keep']}`"
        )
        lines.append(f"- 防重结论：{entry['anti_dup_note']}")
        lines.append("")
        lines.append("#### 决策行对照")
        lines.append("")
        lines.append("| 侧 | row_idx | 操作 | 文本 |")
        lines.append("|---|---:|---|---|")
        for idx in entry["pc_rows_to_insert"]:
            lines.append(
                f"| PC | {idx} | insert_original | {row_text(pc_rows, idx, cn_by_idx)} |"
            )
        for idx in entry["pc_rows_already_carried"]:
            lines.append(
                f"| PC | {idx} | already_carried | {row_text(pc_rows, idx, cn_by_idx)} |"
            )
        for idx in entry["ps3_rows_to_remove"]:
            lines.append(f"| PS3 | {idx} | remove | {row_text(ps3_rows, idx, None)} |")
        for idx in entry["ps3_rows_to_keep"]:
            lines.append(f"| PS3 | {idx} | keep | {row_text(ps3_rows, idx, None)} |")
        lines.append("")
        lines.append("#### 逐行映射")
        lines.append("")
        lines.append("| PC 行 | PS3 行 | relation | 说明 |")
        lines.append("|---:|---:|---|---|")
        for mapping in entry["line_mappings"]:
            pc_idx = mapping.get("pc_row_idx")
            ps3_idx = mapping.get("ps3_row_idx")
            pc_cell = f"{pc_idx}" if pc_idx is not None else "—"
            ps3_cell = f"{ps3_idx}" if ps3_idx is not None else "—"
            lines.append(
                f"| {pc_cell} | {ps3_cell} | `{mapping['relation']}` | "
                f"{clean_text(mapping['note'], limit=240)} |"
            )
        lines.append("")
    lines.append("## 复现")
    lines.append("")
    lines.append(
        "- 材料与分片：`python tmp/render_relocation_materials.py`（材料）→ 7 组并行逐行审读产出 `tmp/p2f_relocation_shards/G*.json`"
    )
    lines.append("- 聚合：`python script/scope/build_relocation_audit.py`")
    lines.append(
        "- 验收：`python script/checks/check_relocation_and_variants.py`"
    )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="resource/pc_ps3_restore_scope.json")
    parser.add_argument("--shard-dir", default="tmp/p2f_relocation_shards")
    parser.add_argument("--pc-timeline", default="tmp/pc_ee_timeline.json")
    parser.add_argument("--cn-timeline", default="tmp/pc_ee_cn_timeline.json")
    parser.add_argument("--ps3-timeline", default="tmp/ps3_jp_timeline.json")
    parser.add_argument("--out", default="resource/pc_ps3_relocation_audit.json")
    parser.add_argument("--out-report", default="tmp/p2_relocation_audit_report.md")
    args = parser.parse_args()

    scope = load_json(ROOT / args.scope)
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema {scope.get('schema')!r}")
    shard_dir = ROOT / args.shard_dir
    decisions = load_shards(shard_dir)
    composed = validate_and_compose(scope, decisions)
    payload = build_payload(scope, composed, shard_dir)
    scan_local_paths(payload, "relocation audit")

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
    report = render_report(payload, pc_tl, cn_tl, ps3_tl)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, report):
            fail(f"audit report contains local absolute path pattern: {name}")

    out_path = ROOT / args.out
    out_report = ROOT / args.out_report
    dump_json(out_path, payload)
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(report, encoding="utf-8")
    print(
        f"blocks={payload['meta']['blocks_total']} "
        f"scripts={payload['meta']['scripts_total']} "
        f"types={payload['meta']['relocation_type_counts']}"
    )
    print(
        f"wrote {out_path.relative_to(ROOT).as_posix()} and "
        f"{out_report.relative_to(ROOT).as_posix()}"
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
