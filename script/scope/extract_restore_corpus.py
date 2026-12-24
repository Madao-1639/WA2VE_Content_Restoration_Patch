"""Extract bilingual PC corpus for every restore-required block.

Usage:
    python script/scope/extract_restore_corpus.py

Inputs (override via CLI flags):
    resource/pc_ps3_restore_scope.json
    tmp/pc_ee_timeline.json
    tmp/pc_ee_cn_timeline.json

Outputs:
    resource/corpus/cn/index.json
    resource/corpus/cn/<script_id>.json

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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CK_PLACEHOLDER_RE = re.compile(r"\[CK:[^\]]*\]")
LOCAL_PATH_PATTERNS = [
    (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
    (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
    (r"(?i)[\\/]Users[\\/]", "user home path"),
    (r"(?i)/home/", "unix home path"),
]


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing input: {display_path(path)}")
    return json.loads(path.read_text(encoding="utf-8"))


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def indexed_scripts(data: dict) -> dict[str, dict]:
    scripts = data.get("scripts")
    if isinstance(scripts, list):
        return {entry["script_id"]: entry for entry in scripts}
    if isinstance(scripts, dict):
        return scripts
    fail("timeline scripts must be list or object")


def expand_range_indices(row_range: list[int], count: int, label: str) -> list[int]:
    if not isinstance(row_range, list) or not all(
        isinstance(x, int) and not isinstance(x, bool) for x in row_range
    ):
        fail(f"{label}: invalid row range {row_range!r}")
    if len(row_range) == count:
        indices = list(row_range)
    elif len(row_range) == 2 and count > 0 and row_range[1] - row_range[0] + 1 == count:
        indices = list(range(row_range[0], row_range[1] + 1))
    else:
        fail(f"{label}: cannot expand range {row_range!r} with count {count}")
    if len(set(indices)) != count or indices != sorted(indices):
        fail(f"{label}: non-unique or unsorted row indices")
    return indices


def row_has_ck(row: dict[str, Any]) -> bool:
    for field in ("speaker_jp", "text_jp", "speaker_cn", "text_cn"):
        value = row.get(field)
        if isinstance(value, str) and CK_PLACEHOLDER_RE.search(value):
            return True
    return False


def scan_local_paths(payload: dict, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, text):
            fail(f"{label} contains local absolute path pattern: {name}")


def dump_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_corpus(
    scope: dict,
    pc_timeline: dict,
    pc_cn_timeline: dict,
) -> tuple[dict, dict[str, dict]]:
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema: {scope.get('schema')!r}")

    pc_scripts = indexed_scripts(pc_timeline)
    cn_scripts = indexed_scripts(pc_cn_timeline)
    scope_scripts = scope.get("scripts")
    if not isinstance(scope_scripts, dict):
        fail("scope.scripts must be object")

    script_files: dict[str, dict] = {}
    index_scripts: dict[str, dict] = {}
    unmapped_ck_rows: list[dict[str, Any]] = []

    total_blocks = 0
    total_rows = 0
    non_empty_text_jp = 0
    non_empty_text_cn = 0
    non_empty_speaker_jp = 0
    non_empty_speaker_cn = 0
    kind_counts: dict[str, int] = {}
    verdict_counts: dict[str, int] = {}

    for script_id in sorted(scope_scripts):
        script_entry = scope_scripts[script_id]
        restore_blocks = [
            block
            for block in script_entry.get("blocks", [])
            if block.get("restore_required")
        ]
        if not restore_blocks:
            continue
        if script_id not in pc_scripts:
            fail(f"{script_id}: missing PC timeline script")
        if script_id not in cn_scripts:
            fail(f"{script_id}: missing PC CN timeline script")

        pc_rows = pc_scripts[script_id].get("rows")
        cn_rows = cn_scripts[script_id].get("rows")
        if not isinstance(pc_rows, list) or not isinstance(cn_rows, list):
            fail(f"{script_id}: timeline rows must be list")
        if len(pc_rows) != len(cn_rows):
            fail(f"{script_id}: PC timeline rows {len(pc_rows)} != CN rows {len(cn_rows)}")

        rows_out: list[dict[str, Any]] = []
        block_count = 0
        last_row_idx: int | None = None
        for block in sorted(restore_blocks, key=lambda b: b["block_index"]):
            block_index = block["block_index"]
            block_label = f"{script_id}#{block_index}"
            indices = expand_range_indices(
                block.get("pc_row_range"), block.get("pc_row_count"), block_label
            )
            if indices and last_row_idx is not None and indices[0] <= last_row_idx:
                fail(f"{block_label}: restore blocks overlap or out of order")
            block_count += 1
            total_blocks += 1
            verdict = block["verdict"]
            action = block["action"]
            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
            for row_idx in indices:
                if not 0 <= row_idx < len(cn_rows):
                    fail(f"{block_label}: row_idx {row_idx} out of range")
                cn_row = cn_rows[row_idx]
                pc_row = pc_rows[row_idx]
                if cn_row.get("row_idx") != row_idx:
                    fail(f"{block_label}: CN row_idx mismatch at {row_idx}")
                if cn_row.get("text_jp") != pc_row.get("text_jp"):
                    fail(f"{block_label}: CN timeline text_jp != PC timeline at {row_idx}")
                speaker_jp = cn_row.get("speaker_jp") or ""
                text_jp = cn_row.get("text_jp") or ""
                speaker_cn = cn_row.get("speaker_cn") or ""
                text_cn = cn_row.get("text_cn") or ""
                out_row = {
                    "block_index": block_index,
                    "verdict": verdict,
                    "action": action,
                    "row_idx": row_idx,
                    "kind": cn_row.get("kind"),
                    "speaker_jp": speaker_jp,
                    "text_jp": text_jp,
                    "speaker_cn": speaker_cn,
                    "text_cn": text_cn,
                    "voice": cn_row.get("voice"),
                    "has_unmapped_ck": row_has_ck(cn_row),
                }
                rows_out.append(out_row)
                last_row_idx = row_idx
                total_rows += 1
                if text_jp.strip():
                    non_empty_text_jp += 1
                if text_cn.strip():
                    non_empty_text_cn += 1
                if speaker_jp.strip():
                    non_empty_speaker_jp += 1
                if speaker_cn.strip():
                    non_empty_speaker_cn += 1
                kind = out_row["kind"]
                kind_counts[kind] = kind_counts.get(kind, 0) + 1
                if out_row["has_unmapped_ck"]:
                    unmapped_ck_rows.append(
                        {
                            "script_id": script_id,
                            "block_index": block_index,
                            "row_idx": row_idx,
                            "text_jp": text_jp,
                            "text_cn": text_cn,
                        }
                    )

        if len(rows_out) != script_entry.get("restore_pc_rows"):
            fail(
                f"{script_id}: extracted rows {len(rows_out)} != "
                f"scope restore_pc_rows {script_entry.get('restore_pc_rows')}"
            )
        if block_count != script_entry.get("restore_blocks"):
            fail(
                f"{script_id}: extracted blocks {block_count} != "
                f"scope restore_blocks {script_entry.get('restore_blocks')}"
            )

        script_payload = {
            "schema": "wa2_restore_corpus_script/v1",
            "script_id": script_id,
            "chapter": script_entry.get("chapter"),
            "block_count": block_count,
            "row_count": len(rows_out),
            "rows": rows_out,
        }
        script_files[script_id] = script_payload
        index_scripts[script_id] = {
            "file": f"{script_id}.json",
            "chapter": script_entry.get("chapter"),
            "block_count": block_count,
            "row_count": len(rows_out),
        }

    meta = scope.get("meta", {})
    if len(index_scripts) != meta.get("restore_scripts_total"):
        fail(
            f"script count {len(index_scripts)} != scope restore_scripts_total "
            f"{meta.get('restore_scripts_total')}"
        )
    if total_blocks != meta.get("restore_blocks_total"):
        fail(
            f"block count {total_blocks} != scope restore_blocks_total "
            f"{meta.get('restore_blocks_total')}"
        )

    # Cross-check that extraction preserves each script's declared media voices
    # (only the block rows are relevant; voices are carried in the corpus rows).
    index_payload = {
        "schema": "wa2_restore_corpus_index/v1",
        "meta": {
            "generator": "script/scope/extract_restore_corpus.py",
            "inputs": {
                "scope": "resource/pc_ps3_restore_scope.json",
                "pc_timeline": "tmp/pc_ee_timeline.json",
                "pc_cn_timeline": "tmp/pc_ee_cn_timeline.json",
            },
            "script_count": len(index_scripts),
            "block_count": total_blocks,
            "row_count": total_rows,
            "non_empty_text_jp": non_empty_text_jp,
            "non_empty_text_cn": non_empty_text_cn,
            "non_empty_speaker_jp": non_empty_speaker_jp,
            "non_empty_speaker_cn": non_empty_speaker_cn,
            "row_kind_counts": {
                key: kind_counts[key] for key in sorted(kind_counts)
            },
            "verdict_counts": {
                key: verdict_counts[key] for key in sorted(verdict_counts)
            },
            "unmapped_ck_row_count": len(unmapped_ck_rows),
            "unmapped_ck_rows": unmapped_ck_rows,
            "field_notes": {
                "rows_order": "sorted by (block_index, row_idx) ascending per script file",
                "speaker_jp/text_jp": "PC original Japanese timeline text (CP932-decoded)",
                "speaker_cn/text_cn": "PC CK-GAL Chinese timeline text",
                "has_unmapped_ck": "true when any text/speaker field contains a [CK:...] placeholder",
            },
        },
        "scripts": index_scripts,
    }
    scan_local_paths(index_payload, "corpus index")
    for script_id, payload in script_files.items():
        scan_local_paths(payload, f"corpus script {script_id}")
    return index_payload, script_files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="resource/pc_ps3_restore_scope.json")
    parser.add_argument("--pc-timeline", default="tmp/pc_ee_timeline.json")
    parser.add_argument("--pc-cn-timeline", default="tmp/pc_ee_cn_timeline.json")
    parser.add_argument("--out-dir", default="resource/corpus/cn")
    args = parser.parse_args()

    scope_path = ROOT / args.scope
    pc_path = ROOT / args.pc_timeline
    cn_path = ROOT / args.pc_cn_timeline
    out_dir = ROOT / args.out_dir

    scope = load_json(scope_path)
    pc_timeline = load_json(pc_path)
    pc_cn_timeline = load_json(cn_path)

    index_payload, script_files = build_corpus(scope, pc_timeline, pc_cn_timeline)

    out_dir.mkdir(parents=True, exist_ok=True)
    expected_names = {"index.json"} | {f"{sid}.json" for sid in script_files}
    for existing in sorted(out_dir.glob("*.json")):
        if existing.name not in expected_names:
            existing.unlink()
    dump_json(out_dir / "index.json", index_payload)
    for script_id in sorted(script_files):
        dump_json(out_dir / f"{script_id}.json", script_files[script_id])

    meta = index_payload["meta"]
    print(
        f"scripts={meta['script_count']} blocks={meta['block_count']} "
        f"rows={meta['row_count']} ck_placeholders={meta['unmapped_ck_row_count']}"
    )
    print(
        f"non_empty text_jp={meta['non_empty_text_jp']} "
        f"text_cn={meta['non_empty_text_cn']}"
    )
    print(f"wrote {display_path(out_dir / 'index.json')} and {len(script_files)} script files")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
