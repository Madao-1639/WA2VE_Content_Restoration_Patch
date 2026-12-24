"""Acceptance gate for P2 wrap-up: restore corpus and PC asset manifest.

Usage:
    python script/checks/check_p2_wrapup.py

Validates:
1. resource/corpus/cn/index.json + all 56 script files exactly match
   resource/pc_ps3_restore_scope.json (script set, 779 restore blocks,
   6,533 PC rows, row payloads, no empty text_cn slot for non-empty text_jp).
2. resource/pc_restore_asset_manifest.json covers all 3,485 restore voices
   with zero missing archive hits and all 56 restore scripts.
3. Zero local absolute path leakage in both corpus and manifest outputs.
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

LOCAL_PATH_PATTERNS = [
    (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
    (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
    (r"(?i)[\\/]Users[\\/]", "user home path"),
    (r"(?i)/home/", "unix home path"),
]
CK_PLACEHOLDER_RE = re.compile(r"\[CK:[^\]]*\]")
CORPUS_ROW_FIELDS = {
    "block_index",
    "verdict",
    "action",
    "row_idx",
    "kind",
    "speaker_jp",
    "text_jp",
    "speaker_cn",
    "text_cn",
    "voice",
    "has_unmapped_ck",
}
VALID_EVENT_STATUSES = {"resolved", "control_only", "unresolved"}


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path, label: str) -> dict:
    if not path.is_file():
        fail(f"missing {label}: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def scan_local_paths(text: str, label: str) -> None:
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, text):
            fail(f"{label} contains local absolute path pattern: {name}")


def expand_range_indices(row_range: list[int], count: int, label: str) -> list[int]:
    if not isinstance(row_range, list) or not all(
        isinstance(x, int) and not isinstance(x, bool) for x in row_range
    ):
        fail(f"{label}: invalid row range")
    if count == 0 and not row_range:
        return []
    if len(row_range) == count:
        indices = list(row_range)
    elif len(row_range) == 2 and count > 0 and row_range[1] - row_range[0] + 1 == count:
        indices = list(range(row_range[0], row_range[1] + 1))
    else:
        fail(f"{label}: cannot expand row range with count {count}")
    if len(set(indices)) != len(indices):
        fail(f"{label}: duplicate row indices")
    return sorted(indices)


def expected_scope(scope: dict) -> dict[str, Any]:
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema {scope.get('schema')!r}")
    scripts = scope.get("scripts")
    if not isinstance(scripts, dict):
        fail("scope.scripts must be object")
    expected_scripts: dict[str, dict] = {}
    expected_voices: set[str] = set()
    expected_cg_events: set[str] = set()
    expected_bs_events: set[str] = set()
    total_blocks = 0
    total_rows = 0
    for script_id, entry in sorted(scripts.items()):
        restore_blocks = [
            block
            for block in entry.get("blocks", [])
            if block.get("restore_required")
        ]
        if not restore_blocks:
            continue
        block_info: dict[int, dict] = {}
        block_rows: dict[int, list[int]] = {}
        script_voices: set[str] = set()
        script_cg_events: set[str] = set()
        script_bs_events: set[str] = set()
        for block in sorted(restore_blocks, key=lambda b: b["block_index"]):
            block_index = block["block_index"]
            label = f"{script_id}#{block_index}"
            indices = expand_range_indices(
                block.get("pc_row_range"), block.get("pc_row_count"), label
            )
            pc_media = block.get("pc_media") or {}
            block_voices = set(pc_media.get("voices") or [])
            script_voices.update(block_voices)
            for event in pc_media.get("cg_or_bg_events") or []:
                key = json.dumps(
                    {
                        "kind": event.get("kind"),
                        "fn": event.get("fn"),
                        "args": event.get("args"),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                script_cg_events.add(key)
                expected_cg_events.add(key)
            for event in pc_media.get("bgm_se_events") or []:
                key = json.dumps(
                    {
                        "kind": event.get("kind"),
                        "fn": event.get("fn"),
                        "args": event.get("args"),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                script_bs_events.add(key)
                expected_bs_events.add(key)
            block_info[block_index] = {
                "verdict": block["verdict"],
                "action": block["action"],
                "pc_row_count": block["pc_row_count"],
            }
            block_rows[block_index] = indices
            total_blocks += 1
            total_rows += len(indices)
        if len(script_voices) != len(entry.get("restore_media", {}).get("voices", [])):
            fail(f"{script_id}: scope restore_media voices mismatch block voices")
        declared_voices = set(entry.get("restore_media", {}).get("voices") or [])
        if declared_voices != script_voices:
            fail(f"{script_id}: scope restore_media called voices differ from blocks")
        expected_voices.update(script_voices)
        if len(restore_blocks) != entry.get("restore_blocks"):
            fail(f"{script_id}: restore_blocks count mismatch")
        if sum(len(block_rows[b["block_index"]]) for b in restore_blocks) != entry.get(
            "restore_pc_rows"
        ):
            fail(f"{script_id}: restore_pc_rows mismatch")
        expected_scripts[script_id] = {
            "chapter": entry.get("chapter"),
            "blocks": block_info,
            "block_rows": block_rows,
            "voices": script_voices,
            "cg_events": script_cg_events,
            "bs_events": script_bs_events,
        }
    meta = scope.get("meta", {})
    if len(expected_scripts) != meta.get("restore_scripts_total"):
        fail(
            f"scope restore_scripts_total {meta.get('restore_scripts_total')} != "
            f"computed {len(expected_scripts)}"
        )
    if total_blocks != meta.get("restore_blocks_total"):
        fail(
            f"scope restore_blocks_total {meta.get('restore_blocks_total')} != "
            f"computed {total_blocks}"
        )
    return {
        "scripts": expected_scripts,
        "voices": expected_voices,
        "cg_events": expected_cg_events,
        "bs_events": expected_bs_events,
        "block_count": total_blocks,
        "row_count": total_rows,
    }


def check_corpus(
    corpus_dir: Path, expected: dict[str, Any]
) -> dict[str, Any]:
    index = load_json(corpus_dir / "index.json", "corpus index")
    scan_local_paths(
        json.dumps(index, ensure_ascii=False), "corpus index"
    )
    if index.get("schema") != "wa2_restore_corpus_index/v1":
        fail(f"unexpected corpus index schema {index.get('schema')!r}")
    meta = index.get("meta")
    index_scripts = index.get("scripts")
    if not isinstance(meta, dict) or not isinstance(index_scripts, dict):
        fail("corpus index requires meta object and scripts object")

    expected_scripts = expected["scripts"]
    if set(index_scripts) != set(expected_scripts):
        fail(
            "corpus script set mismatch: missing="
            f"{sorted(set(expected_scripts) - set(index_scripts))[:5]} extra="
            f"{sorted(set(index_scripts) - set(expected_scripts))[:5]}"
        )
    expected_block_count = expected["block_count"]
    expected_row_count = expected["row_count"]
    if meta.get("script_count") != len(expected_scripts):
        fail(
            f"corpus meta script_count {meta.get('script_count')} != "
            f"{len(expected_scripts)}"
        )
    if meta.get("block_count") != expected_block_count:
        fail(
            f"corpus meta block_count {meta.get('block_count')} != {expected_block_count}"
        )
    if meta.get("row_count") != expected_row_count:
        fail(
            f"corpus meta row_count {meta.get('row_count')} != {expected_row_count}"
        )

    total_rows = 0
    total_blocks = 0
    non_empty_text_jp = 0
    non_empty_text_cn = 0
    ck_rows: list[tuple[str, int, int]] = []
    expected_files: set[str] = set()
    for script_id, script_meta in sorted(index_scripts.items()):
        expected_entry = expected_scripts[script_id]
        file_name = script_meta.get("file")
        if file_name != f"{script_id}.json":
            fail(f"{script_id}: unexpected corpus file name {file_name!r}")
        expected_files.add(file_name)
        payload = load_json(corpus_dir / file_name, f"corpus script {script_id}")
        scan_local_paths(
            json.dumps(payload, ensure_ascii=False), f"corpus script {script_id}"
        )
        if payload.get("schema") != "wa2_restore_corpus_script/v1":
            fail(f"{script_id}: unexpected corpus script schema")
        if payload.get("script_id") != script_id:
            fail(f"{script_id}: corpus script_id mismatch")
        if payload.get("chapter") != expected_entry["chapter"]:
            fail(f"{script_id}: corpus chapter mismatch")
        rows = payload.get("rows")
        if not isinstance(rows, list):
            fail(f"{script_id}: corpus rows must be list")
        expected_block_count_script = len(expected_entry["blocks"])
        if payload.get("block_count") != expected_block_count_script:
            fail(
                f"{script_id}: corpus block_count {payload.get('block_count')} != "
                f"{expected_block_count_script}"
            )
        if script_meta.get("block_count") != expected_block_count_script:
            fail(f"{script_id}: index block_count mismatch")
        expected_pairs = {
            (block_index, row_idx)
            for block_index, row_indices in expected_entry["block_rows"].items()
            for row_idx in row_indices
        }
        expected_row_count_script = len(expected_pairs)
        if payload.get("row_count") != expected_row_count_script:
            fail(
                f"{script_id}: corpus row_count {payload.get('row_count')} != "
                f"{expected_row_count_script}"
            )
        if len(rows) != expected_row_count_script:
            fail(
                f"{script_id}: corpus rows length {len(rows)} != "
                f"{expected_row_count_script}"
            )
        if script_meta.get("row_count") != expected_row_count_script:
            fail(f"{script_id}: index row_count mismatch")
        total_blocks += expected_block_count_script
        total_rows += len(rows)

        previous_key: tuple[int, int] | None = None
        seen_pairs: set[tuple[int, int]] = set()
        for row in rows:
            if not isinstance(row, dict):
                fail(f"{script_id}: corpus row is not object")
            missing_fields = CORPUS_ROW_FIELDS - set(row.keys())
            if missing_fields:
                fail(f"{script_id}: corpus row missing fields {sorted(missing_fields)}")
            block_index = row.get("block_index")
            row_idx = row.get("row_idx")
            if not isinstance(block_index, int) or not isinstance(row_idx, int):
                fail(f"{script_id}: corpus row invalid block_index/row_idx")
            key_pair = (block_index, row_idx)
            if key_pair not in expected_pairs:
                fail(f"{script_id}: corpus row {key_pair} not in restore scope")
            if key_pair in seen_pairs:
                fail(f"{script_id}: duplicate corpus row {key_pair}")
            seen_pairs.add(key_pair)
            if previous_key is not None and key_pair <= previous_key:
                fail(f"{script_id}: corpus rows not sorted by (block_index, row_idx)")
            previous_key = key_pair
            block_meta = expected_entry["blocks"].get(block_index)
            if block_meta is None:
                fail(f"{script_id}: corpus row references non-restore block {block_index}")
            if row.get("verdict") != block_meta["verdict"]:
                fail(f"{script_id}#{block_index}: row verdict mismatch")
            if row.get("action") != block_meta["action"]:
                fail(f"{script_id}#{block_index}: row action mismatch")
            for text_field in ("speaker_jp", "text_jp", "speaker_cn", "text_cn"):
                if not isinstance(row.get(text_field), str):
                    fail(f"{script_id}#{block_index}: {text_field} must be string")
            text_jp = row.get("text_jp", "")
            text_cn = row.get("text_cn", "")
            if text_jp.strip():
                non_empty_text_jp += 1
                if not text_cn.strip():
                    fail(
                        f"{script_id}#{block_index} row {row_idx}: non-empty text_jp "
                        "has empty text_cn"
                    )
            if text_cn.strip():
                non_empty_text_cn += 1
            has_ck = any(
                CK_PLACEHOLDER_RE.search(row.get(field) or "")
                for field in ("speaker_jp", "text_jp", "speaker_cn", "text_cn")
            )
            if row.get("has_unmapped_ck") is not has_ck:
                fail(f"{script_id}#{block_index} row {row_idx}: has_unmapped_ck mismatch")
            if has_ck:
                ck_rows.append((script_id, block_index, row_idx))
        if seen_pairs != expected_pairs:
            fail(
                f"{script_id}: corpus row coverage differs from restore scope "
                "(missing rows="
                f"{len(expected_pairs - seen_pairs)}, extra={len(seen_pairs - expected_pairs)})"
            )

    actual_files = {p.name for p in corpus_dir.glob("*.json")}
    if actual_files != expected_files | {"index.json"}:
        fail(
            "corpus directory file set mismatch: "
            f"extra={sorted(actual_files - (expected_files | {'index.json'}))[:5]} "
            f"missing={sorted((expected_files | {'index.json'}) - actual_files)[:5]}"
        )
    if total_blocks != expected_block_count:
        fail(f"corpus total blocks {total_blocks} != {expected_block_count}")
    if total_rows != expected_row_count:
        fail(f"corpus total rows {total_rows} != {expected_row_count}")
    if meta.get("non_empty_text_jp") != non_empty_text_jp:
        fail(
            f"corpus meta non_empty_text_jp {meta.get('non_empty_text_jp')} != "
            f"{non_empty_text_jp}"
        )
    if meta.get("non_empty_text_cn") != non_empty_text_cn:
        fail(
            f"corpus meta non_empty_text_cn {meta.get('non_empty_text_cn')} != "
            f"{non_empty_text_cn}"
        )
    if meta.get("unmapped_ck_row_count") != len(ck_rows):
        fail(
            f"corpus meta unmapped_ck_row_count {meta.get('unmapped_ck_row_count')} != "
            f"{len(ck_rows)}"
        )
    reported_ck = {
        (item.get("script_id"), item.get("block_index"), item.get("row_idx"))
        for item in meta.get("unmapped_ck_rows") or []
    }
    if reported_ck != set(ck_rows):
        fail("corpus meta unmapped_ck_rows list does not match scanned rows")
    return {
        "scripts": len(expected_scripts),
        "blocks": total_blocks,
        "rows": total_rows,
        "ck_rows": len(ck_rows),
    }


def check_manifest(
    manifest_path: Path, expected: dict[str, Any]
) -> dict[str, Any]:
    manifest = load_json(manifest_path, "asset manifest")
    scan_local_paths(
        json.dumps(manifest, ensure_ascii=False), "asset manifest"
    )
    if manifest.get("schema") != "wa2_pc_restore_asset_manifest/v1":
        fail(f"unexpected asset manifest schema {manifest.get('schema')!r}")
    meta = manifest.get("meta")
    scripts = manifest.get("scripts")
    voices = manifest.get("voices")
    if not isinstance(meta, dict):
        fail("manifest.meta must be object")
    if not isinstance(scripts, dict):
        fail("manifest.scripts must be object")
    if not isinstance(voices, list):
        fail("manifest.voices must be list")
    counts = meta.get("counts")
    if not isinstance(counts, dict):
        fail("manifest.meta.counts must be object")

    expected_scripts = expected["scripts"]
    if set(scripts) != set(expected_scripts):
        fail(
            "manifest script coverage mismatch: missing="
            f"{sorted(set(expected_scripts) - set(scripts))[:5]} extra="
            f"{sorted(set(scripts) - set(expected_scripts))[:5]}"
        )
    expected_voice_set = expected["voices"]
    voice_entries = {}
    for entry in voices:
        if not isinstance(entry, dict):
            fail("manifest voice entry must be object")
        name = entry.get("voice")
        if not isinstance(name, str) or not name:
            fail("manifest voice entry has invalid voice name")
        if name in voice_entries:
            fail(f"duplicate voice entry {name}")
        voice_entries[name] = entry
    if set(voice_entries) != expected_voice_set:
        fail(
            "manifest voice set mismatch vs scope: missing="
            f"{len(expected_voice_set - set(voice_entries))} extra="
            f"{len(set(voice_entries) - expected_voice_set)}"
        )
    missing_voice_entries = [
        entry["voice"]
        for entry in voice_entries.values()
        if not entry.get("present") or not entry.get("archives")
    ]
    if missing_voice_entries:
        fail(
            f"manifest has {len(missing_voice_entries)} voices without archive hit: "
            f"{missing_voice_entries[:5]}"
        )
    declared_missing = manifest.get("missing_voices") or []
    if declared_missing:
        fail(f"manifest missing_voices is non-empty: {declared_missing[:5]}")
    if counts.get("voice_total") != len(expected_voice_set):
        fail(
            f"manifest voice_total {counts.get('voice_total')} != "
            f"{len(expected_voice_set)}"
        )
    if counts.get("voice_resolved") != len(expected_voice_set):
        fail(
            f"manifest voice_resolved {counts.get('voice_resolved')} != "
            f"{len(expected_voice_set)}"
        )
    if counts.get("voice_missing") != 0:
        fail(f"manifest voice_missing {counts.get('voice_missing')} != 0")
    if counts.get("restore_scripts") != len(expected_scripts):
        fail(
            f"manifest restore_scripts {counts.get('restore_scripts')} != "
            f"{len(expected_scripts)}"
        )
    if counts.get("restore_blocks") != expected["block_count"]:
        fail(
            f"manifest restore_blocks {counts.get('restore_blocks')} != "
            f"{expected['block_count']}"
        )

    # Validate event inventories and per-script references.
    def index_events(key: str, event_list: Any, expected_events: set[str]) -> dict[str, dict]:
        if not isinstance(event_list, list):
            fail(f"manifest.{key} must be list")
        by_id: dict[str, dict] = {}
        seen_event_keys: set[str] = set()
        for event in event_list:
            if not isinstance(event, dict):
                fail(f"manifest.{key} entry must be object")
            event_id = event.get("event_id")
            if not isinstance(event_id, str) or not event_id:
                fail(f"manifest.{key} entry missing event_id")
            if event_id in by_id:
                fail(f"duplicate event_id {event_id}")
            if event.get("status") not in VALID_EVENT_STATUSES:
                fail(f"{event_id}: invalid status {event.get('status')!r}")
            params = event.get("params")
            if not isinstance(params, dict):
                fail(f"{event_id}: params must be object")
            if not isinstance(event.get("matched_members"), list):
                fail(f"{event_id}: matched_members must be list")
            if not isinstance(event.get("archives"), list):
                fail(f"{event_id}: archives must be list")
            if event.get("status") == "resolved" and not event.get("matched_members"):
                fail(f"{event_id}: resolved event without matched_members")
            if event.get("status") == "resolved" and not event.get("archives"):
                fail(f"{event_id}: resolved event without archives")
            raw_args = params.get("raw_args")
            event_key = json.dumps(
                {
                    "kind": event.get("kind"),
                    "fn": event.get("fn"),
                    "args": raw_args,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            seen_event_keys.add(event_key)
            by_id[event_id] = event
        if seen_event_keys != expected_events:
            fail(
                f"manifest.{key} event set mismatch vs scope: "
                f"missing={len(expected_events - seen_event_keys)} "
                f"extra={len(seen_event_keys - expected_events)}"
            )
        return by_id

    cg_by_id = index_events(
        "cg_bg_events", manifest.get("cg_bg_events"), expected["cg_events"]
    )
    bs_by_id = index_events(
        "bgm_se_events", manifest.get("bgm_se_events"), expected["bs_events"]
    )
    for prefix, records, count_total_key, resolved_key, control_key, unresolved_key in (
        (
            "cg_bg",
            cg_by_id,
            "cg_bg_event_total",
            "cg_bg_resolved",
            "cg_bg_control_only",
            "cg_bg_unresolved",
        ),
        (
            "bgm_se",
            bs_by_id,
            "bgm_se_event_total",
            "bgm_se_resolved",
            "bgm_se_control_only",
            "bgm_se_unresolved",
        ),
    ):
        if counts.get(count_total_key) != len(records):
            fail(
                f"manifest {count_total_key} {counts.get(count_total_key)} != {len(records)}"
            )
        status_counts = {
            status: sum(1 for rec in records.values() if rec["status"] == status)
            for status in VALID_EVENT_STATUSES
        }
        for status_key, status in (
            (resolved_key, "resolved"),
            (control_key, "control_only"),
            (unresolved_key, "unresolved"),
        ):
            if counts.get(status_key) != status_counts[status]:
                fail(
                    f"manifest {status_key} {counts.get(status_key)} != "
                    f"{status_counts[status]}"
                )

    for script_id, entry in sorted(scripts.items()):
        expected_entry = expected_scripts[script_id]
        if not isinstance(entry, dict):
            fail(f"{script_id}: manifest script entry must be object")
        if entry.get("chapter") != expected_entry["chapter"]:
            fail(f"{script_id}: manifest chapter mismatch")
        if entry.get("restore_blocks") != len(expected_entry["blocks"]):
            fail(f"{script_id}: manifest restore_blocks mismatch")
        script_voices = entry.get("voices")
        if not isinstance(script_voices, list) or set(script_voices) != expected_entry["voices"]:
            fail(f"{script_id}: manifest voices mismatch scope block voices")
        if len(script_voices) != len(set(script_voices)):
            fail(f"{script_id}: manifest voices contains duplicates")
        cg_ids = entry.get("cg_bg_event_ids")
        bs_ids = entry.get("bgm_se_event_ids")
        if not isinstance(cg_ids, list) or not isinstance(bs_ids, list):
            fail(f"{script_id}: manifest event id lists must be lists")
        if len(cg_ids) != len(set(cg_ids)) or len(bs_ids) != len(set(bs_ids)):
            fail(f"{script_id}: duplicate event ids in script entry")
        for event_id in cg_ids:
            if event_id not in cg_by_id:
                fail(f"{script_id}: unknown cg_bg event id {event_id}")
        for event_id in bs_ids:
            if event_id not in bs_by_id:
                fail(f"{script_id}: unknown bgm_se event id {event_id}")
        expected_cg_ids = {
            event_id
            for event_id, rec in cg_by_id.items()
            if script_id in rec.get("scripts", [])
        }
        expected_bs_ids = {
            event_id
            for event_id, rec in bs_by_id.items()
            if script_id in rec.get("scripts", [])
        }
        if set(cg_ids) != expected_cg_ids:
            fail(f"{script_id}: cg_bg_event_ids mismatch event script index")
        if set(bs_ids) != expected_bs_ids:
            fail(f"{script_id}: bgm_se_event_ids mismatch event script index")

    return {
        "scripts": len(scripts),
        "voices": len(voice_entries),
        "cg_bg_events": len(cg_by_id),
        "bgm_se_events": len(bs_by_id),
        "missing_voices": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="resource/pc_ps3_restore_scope.json")
    parser.add_argument("--corpus-dir", default="resource/corpus/cn")
    parser.add_argument(
        "--manifest", default="resource/pc_restore_asset_manifest.json"
    )
    args = parser.parse_args()

    scope = load_json(ROOT / args.scope, "restore scope")
    expected = expected_scope(scope)
    corpus_summary = check_corpus(ROOT / args.corpus_dir, expected)
    manifest_summary = check_manifest(ROOT / args.manifest, expected)

    print(
        f"corpus: scripts={corpus_summary['scripts']} blocks={corpus_summary['blocks']} "
        f"rows={corpus_summary['rows']} ck_rows={corpus_summary['ck_rows']}"
    )
    print(
        f"manifest: scripts={manifest_summary['scripts']} "
        f"voices={manifest_summary['voices']} missing_voices={manifest_summary['missing_voices']} "
        f"cg_bg_events={manifest_summary['cg_bg_events']} "
        f"bgm_se_events={manifest_summary['bgm_se_events']}"
    )
    print("PASS: P2 wrap-up gate passed")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
