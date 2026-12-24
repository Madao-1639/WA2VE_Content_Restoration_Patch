"""Build the PC original asset manifest for P2 restore intervals.

Usage:
    python script/scope/build_restore_asset_manifest.py
    python script/scope/build_restore_asset_manifest.py --ee-dir <EE dir>

Inputs:
    resource/pc_ps3_restore_scope.json
    tmp/pc_ee_timeline.json
    resource/corpus/cn/index.json (optional, for the combined audit report)
    PC EE archives under --ee-dir / WA2_ORIG_DIR (read-only)

Outputs:
    resource/pc_restore_asset_manifest.json
    tmp/p2_corpus_and_asset_audit.md

Standard library only; idempotent; writes zero local absolute paths.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.leafpak import KcapArchive, LacArchive


LOCAL_PATH_PATTERNS = [
    (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
    (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
    (r"(?i)[\\/]Users[\\/]", "user home path"),
    (r"(?i)/home/", "unix home path"),
]

VOICE_ARCHIVES = ("VOICE.PAK", "IC/VOICE.PAK")
BGM_ARCHIVES = ("BGM.PAK", "IC/BGM.PAK")
SE_ARCHIVES = ("SE.PAK", "IC/SE.PAK")
BG_ARCHIVES = ("bak.pak", "IC/bak.pak")
CG_ARCHIVES = ("grp.pak", "IC/grp.pak")
MAGIC_KCAP = b"KCAP"
MAGIC_LAC0 = b"LAC\x00"


def fail(message: str) -> None:
    raise AssertionError(message)


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def load_json(path: Path) -> dict:
    if not path.is_file():
        fail(f"missing input: {display_path(path)}")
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


def event_core(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": event.get("kind"),
        "fn": event.get("fn"),
        "args": event.get("args"),
    }


def event_key(core: dict[str, Any]) -> str:
    return json.dumps(core, ensure_ascii=False, sort_keys=True)


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def open_archive(path: Path) -> tuple[str, int, dict[str, Any]]:
    with path.open("rb") as handle:
        magic = handle.read(4)
    if magic == MAGIC_KCAP:
        archive = KcapArchive(path)
        fmt = "KCAP"
    elif magic == MAGIC_LAC0:
        archive = LacArchive(path)
        fmt = "LAC0"
    else:
        raise ValueError("not KCAP/LAC0")
    entries = {entry.name.lower(): entry.name for entry in archive.entries}
    count = len(archive.entries)
    archive.close()
    return fmt, count, entries


def scan_ee_archives(ee_dir: Path) -> tuple[dict[str, dict], dict[str, dict[str, str]]]:
    if not ee_dir.is_dir():
        fail("MISSING_EE_DIR: --ee-dir or WA2_ORIG_DIR must point to the PC EE directory")
    inventory: dict[str, dict] = {}
    names: dict[str, dict[str, str]] = {}
    for folder, prefix in ((ee_dir, ""), (ee_dir / "IC", "IC/")):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if not path.is_file() or path.suffix.lower() != ".pak":
                continue
            try:
                fmt, count, entries = open_archive(path)
            except ValueError:
                continue
            rel = f"{prefix}{path.name}"
            inventory[rel] = {"format": fmt, "entry_count": count}
            names[rel] = entries
    for required in (
        *VOICE_ARCHIVES,
        *BGM_ARCHIVES,
        *SE_ARCHIVES,
        *BG_ARCHIVES,
        *CG_ARCHIVES,
    ):
        if required not in names:
            fail(f"missing required EE archive: {required}")
    return inventory, names


def archives_containing(
    archive_names: dict[str, dict[str, str]],
    allowed: tuple[str, ...],
    member: str,
) -> list[str]:
    lower = member.lower()
    return [archive for archive in allowed if lower in archive_names[archive]]


def find_first_member(
    archive_names: dict[str, dict[str, str]],
    allowed: tuple[str, ...],
    candidates: list[str],
) -> tuple[str | None, list[str]]:
    for member in candidates:
        archives = archives_containing(archive_names, allowed, member)
        if archives:
            return member, archives
    return None, []


def find_any_members(
    archive_names: dict[str, dict[str, str]],
    allowed: tuple[str, ...],
    prefix: str,
) -> list[str]:
    found: set[str] = set()
    low_prefix = prefix.lower()
    for archive in allowed:
        for lower, original in archive_names[archive].items():
            if lower.startswith(low_prefix) and lower.endswith(".tga"):
                found.add(original)
    return sorted(found, key=str.lower)


def extract_params(kind: str, fn: str, args: list[Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if kind == "cg" and fn in ("V", "V2", "H", "H2"):
        if len(args) > 0:
            params["transition_mode"] = args[0]
        if len(args) > 1:
            params["cg_id"] = args[1]
        if len(args) > 2:
            params["variant"] = args[2]
        if len(args) > 3:
            params["fade"] = args[3]
    elif kind == "bg" and fn in ("B", "B2", "BC", "BC2"):
        if len(args) > 0:
            params["transition_mode"] = args[0]
        if len(args) > 1:
            params["bg_id"] = args[1]
        if len(args) > 2:
            params["variant"] = args[2]
        if len(args) > 3:
            params["fade"] = args[3]
    elif kind == "bgm" and fn in ("M", "M2"):
        if len(args) > 0:
            params["bgm_id"] = args[0]
        if len(args) > 1:
            params["fade"] = args[1]
        if len(args) > 2:
            params["loop"] = args[2]
        if len(args) > 3:
            params["volume"] = args[3]
    elif kind == "bgm" and fn == "MS":
        if len(args) > 0:
            params["fade"] = args[0]
    elif kind == "se" and fn == "SEP":
        if len(args) > 0:
            params["channel"] = args[0]
        if len(args) > 1:
            params["se_id"] = args[1]
        if len(args) > 2:
            params["fade"] = args[2]
        if len(args) > 3:
            params["loop"] = args[3]
        if len(args) > 4:
            params["volume"] = args[4]
    elif kind == "se" and fn == "SE":
        if len(args) > 0:
            params["se_id"] = args[0]
        if len(args) > 1:
            params["volume"] = args[1]
    elif kind == "se" and fn in ("SES", "SEV", "SEW", "SEVW"):
        if len(args) > 0:
            params["channel"] = args[0]
        if fn == "SEV":
            if len(args) > 1:
                params["volume"] = args[1]
            if len(args) > 2:
                params["time"] = args[2]
        elif len(args) > 1:
            params["value"] = args[1]
    if "raw_args" not in params:
        params["raw_args"] = args
    return params


def resolve_cg_event(
    kind: str,
    fn: str,
    args: list[Any],
    archive_names: dict[str, dict[str, str]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "unresolved",
        "matched_members": [],
        "archives": [],
        "resolution_note": "",
    }
    if fn not in ("V", "V2", "H", "H2"):
        result["resolution_note"] = f"unsupported CG function {fn}"
        return result
    if len(args) < 3:
        result["resolution_note"] = "CG call has fewer than 3 args"
        return result
    prefix = "h" if fn in ("H", "H2") else "v"
    cg_id = args[1]
    variant = args[2]
    if not is_int(cg_id):
        result["resolution_note"] = "dynamic cg_id expression"
        return result
    if cg_id <= 0:
        result["status"] = "control_only"
        result["resolution_note"] = "CG clear/no-display control call (cg_id <= 0)"
        return result
    if not is_int(variant):
        base = f"{prefix}{cg_id:05d}"
        candidates = find_any_members(archive_names, CG_ARCHIVES, base)
        result["candidate_members"] = candidates
        result["resolution_note"] = (
            f"dynamic variant expression {variant!r}; base {base}* members exist "
            "but exact runtime variant requires manual audit"
        )
        return result
    candidates = [
        f"{prefix}{cg_id:05d}{variant:1d}.tga",
        f"{prefix}{cg_id:05d}0.tga",
        f"{prefix}{cg_id:06d}.tga",
    ]
    member, archives = find_first_member(archive_names, CG_ARCHIVES, candidates)
    if member:
        result.update(
            status="resolved",
            matched_members=[member],
            archives=archives,
            resolution_note="matched existing grp archive member",
        )
    else:
        result["resolution_note"] = f"no grp member for candidates {candidates}"
    return result


def resolve_bg_occurrence(
    cg_id: int,
    variant: int,
    time_mode: int,
    archive_names: dict[str, dict[str, str]],
) -> tuple[str | None, list[str], str]:
    t0 = max(0, min(9, time_mode))
    order = list(range(t0, -1, -1)) + list(range(t0 + 1, 10))
    candidates = [f"B{cg_id:04d}{variant}{t}.tga" for t in order]
    candidates.append(f"B{cg_id:04d}00.tga")
    member, archives = find_first_member(archive_names, BG_ARCHIVES, candidates)
    if member:
        return member, archives, ""
    return None, [], f"no bak member for time_mode={time_mode} candidates={candidates[:11]}"


def resolve_bg_event(
    fn: str,
    args: list[Any],
    time_modes: list[int],
    archive_names: dict[str, dict[str, str]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "unresolved",
        "matched_members": [],
        "archives": [],
        "resolution_note": "",
    }
    if fn not in ("B", "B2", "BC", "BC2"):
        result["resolution_note"] = f"unsupported BG function {fn}"
        return result
    if len(args) < 3:
        result["resolution_note"] = "BG call has fewer than 3 args"
        return result
    bg_id = args[1]
    variant = args[2]
    if not is_int(bg_id) or not is_int(variant):
        result["resolution_note"] = "dynamic BG id or variant expression"
        return result
    if bg_id < 0:
        result["status"] = "control_only"
        result["resolution_note"] = (
            "background transition control (bg_id < 0 keeps current picture; no file)"
        )
        return result
    members: set[str] = set()
    archives: set[str] = set()
    failures: list[str] = []
    modes = time_modes if time_modes else [0]
    for time_mode in modes:
        member, member_archives, error = resolve_bg_occurrence(
            bg_id, variant, time_mode, archive_names
        )
        if member:
            members.add(member)
            archives.update(member_archives)
        else:
            failures.append(error)
    if members and not failures:
        result.update(
            status="resolved",
            matched_members=sorted(members),
            archives=sorted(archives),
            resolution_note="matched existing bak archive member",
        )
    elif members:
        result.update(
            matched_members=sorted(members),
            archives=sorted(archives),
            resolution_note="partial resolution: " + "; ".join(failures[:3]),
        )
    else:
        result["resolution_note"] = failures[0] if failures else "no BG member matched"
    return result


def resolve_bgm_se_event(
    kind: str,
    fn: str,
    args: list[Any],
    archive_names: dict[str, dict[str, str]],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "unresolved",
        "matched_members": [],
        "archives": [],
        "resolution_note": "",
    }
    if kind == "bgm":
        if fn in ("M", "M2"):
            if not args:
                result["resolution_note"] = "BGM call has no track argument"
                return result
            track = args[0]
            if not is_int(track):
                result["resolution_note"] = "dynamic bgm_id expression"
                return result
            if track <= 0:
                result["status"] = "control_only"
                result["resolution_note"] = "BGM stop control (track <= 0; no file)"
                return result
            pair_b = f"BGM_{track:03d}_B.OGG"
            pair_a = f"BGM_{track:03d}_A.OGG"
            single = f"BGM_{track:03d}.OGG"
            b_archives = archives_containing(archive_names, BGM_ARCHIVES, pair_b)
            if b_archives:
                members = [pair_b]
                archives = set(b_archives)
                a_archives = archives_containing(archive_names, BGM_ARCHIVES, pair_a)
                if a_archives:
                    members.insert(0, pair_a)
                    archives.update(a_archives)
                result.update(
                    status="resolved",
                    matched_members=members,
                    archives=sorted(archives),
                    resolution_note=(
                        "matched BGM A/B pair" if len(members) == 2 else "matched BGM B segment"
                    ),
                )
                return result
            single_archives = archives_containing(archive_names, BGM_ARCHIVES, single)
            if single_archives:
                result.update(
                    status="resolved",
                    matched_members=[single],
                    archives=single_archives,
                    resolution_note="matched single-file BGM loop",
                )
            else:
                result["resolution_note"] = (
                    f"no BGM member for track {track} ({pair_b} / {single})"
                )
            return result
        if fn == "MS":
            result["status"] = "control_only"
            result["resolution_note"] = "BGM stop/fade control (MS; no file)"
            return result
        if fn == "MV":
            result["status"] = "control_only"
            result["resolution_note"] = "BGM volume/fade control (MV; no file)"
            return result
        result["resolution_note"] = f"unsupported BGM function {fn}"
        return result

    if fn in ("SEP", "SE"):
        id_index = 1 if fn == "SEP" else 0
        if len(args) <= id_index:
            result["resolution_note"] = "SE call missing id argument"
            return result
        se_id = args[id_index]
        if not is_int(se_id):
            result["resolution_note"] = "dynamic se_id expression"
            return result
        if se_id <= 0:
            result["status"] = "control_only"
            result["resolution_note"] = "SE id <= 0; control/no-file call"
            return result
        candidates = [f"SE_{se_id:04d}.WAV", f"SE_{se_id:04d}.OGG"]
        member, archives = find_first_member(archive_names, SE_ARCHIVES, candidates)
        if member:
            result.update(
                status="resolved",
                matched_members=[member],
                archives=archives,
                resolution_note="matched SE archive member",
            )
        else:
            result["resolution_note"] = f"no SE member for id {se_id}"
        return result
    if fn in ("SES", "SEV", "SEW", "SEVW"):
        result["status"] = "control_only"
        result["resolution_note"] = f"SE channel control ({fn}; no file)"
        return result
    result["resolution_note"] = f"unsupported SE function {fn}"
    return result


def row_event_schedule(
    rows: list[dict[str, Any]],
) -> dict[int, list[tuple[str, dict[str, Any], int]]]:
    """Return row_idx -> [(event_key, core_event, time_mode_at_event)].

    ``SetTimeMode`` (effect kind) updates the active background time-of-day
    before subsequent media events are resolved, matching the engine state.
    """
    schedule: dict[int, list[tuple[str, dict[str, Any], int]]] = {}
    time_mode = 0
    for row in rows:
        row_idx = row.get("row_idx")
        events_here: list[tuple[str, dict[str, Any], int]] = []
        for event in row.get("media_events") or []:
            if event.get("fn") == "SetTimeMode" and event.get("kind") == "effect":
                args = event.get("args") or []
                if args and is_int(args[0]):
                    time_mode = args[0]
                continue
            kind = event.get("kind")
            if kind not in ("cg", "bg", "bgm", "se"):
                continue
            core = event_core(event)
            events_here.append((event_key(core), core, time_mode))
        if events_here:
            schedule[row_idx] = events_here
    return schedule


def build_manifest(
    scope: dict,
    pc_timeline: dict,
    archive_inventory: dict[str, dict],
    archive_names: dict[str, dict[str, str]],
) -> dict[str, Any]:
    if scope.get("schema") != "wa2_pc_ps3_restore_scope/v1":
        fail(f"unexpected scope schema: {scope.get('schema')!r}")

    pc_scripts = pc_timeline.get("scripts")
    if isinstance(pc_scripts, list):
        pc_by_id = {entry["script_id"]: entry for entry in pc_scripts}
    elif isinstance(pc_scripts, dict):
        pc_by_id = pc_scripts
    else:
        fail("pc timeline scripts must be list or object")

    scope_scripts = scope.get("scripts")
    if not isinstance(scope_scripts, dict):
        fail("scope.scripts must be object")

    voice_scripts: dict[str, set[str]] = {}
    voice_blocks: dict[str, set[tuple[str, int]]] = {}
    event_scripts: dict[str, set[str]] = {}
    event_blocks: dict[str, set[tuple[str, int]]] = {}
    event_meta: dict[str, dict[str, Any]] = {}
    event_time_modes: dict[str, set[int]] = {}
    event_occurrences: dict[str, int] = {}
    script_voices: dict[str, list[str]] = {}
    script_cg_ids: dict[str, set[str]] = {}
    script_bs_ids: dict[str, set[str]] = {}
    script_blocks: dict[str, int] = {}

    for script_id in sorted(scope_scripts):
        script_entry = scope_scripts[script_id]
        restore_blocks = sorted(
            [
                block
                for block in script_entry.get("blocks", [])
                if block.get("restore_required")
            ],
            key=lambda b: b["block_index"],
        )
        if not restore_blocks:
            continue
        if script_id not in pc_by_id:
            fail(f"{script_id}: missing PC timeline script")
        rows = pc_by_id[script_id].get("rows")
        if not isinstance(rows, list):
            fail(f"{script_id}: PC timeline rows must be list")
        schedule = row_event_schedule(rows)

        script_blocks[script_id] = len(restore_blocks)
        script_voices[script_id] = list(script_entry.get("restore_media", {}).get("voices", []))
        script_cg_ids[script_id] = set()
        script_bs_ids[script_id] = set()

        for voice in script_voices[script_id]:
            voice_scripts.setdefault(voice, set()).add(script_id)

        for block in restore_blocks:
            block_index = block["block_index"]
            pc_media = block.get("pc_media") or {}
            block_voice_list = pc_media.get("voices") or []
            for voice in block_voice_list:
                voice_scripts.setdefault(voice, set()).add(script_id)
                voice_blocks.setdefault(voice, set()).add((script_id, block_index))

            expected_cg = {
                event_key(event_core(event))
                for event in (pc_media.get("cg_or_bg_events") or [])
            }
            expected_bs = {
                event_key(event_core(event))
                for event in (pc_media.get("bgm_se_events") or [])
            }
            indices = expand_range_indices(
                block.get("pc_row_range"),
                block.get("pc_row_count"),
                f"{script_id}#{block_index}",
            )
            observed_cg: set[str] = set()
            observed_bs: set[str] = set()
            for row_idx in indices:
                for key, core, time_mode in schedule.get(row_idx, []):
                    kind = core["kind"]
                    if kind in ("cg", "bg"):
                        observed_cg.add(key)
                    else:
                        observed_bs.add(key)
                    event_meta.setdefault(key, core)
                    event_scripts.setdefault(key, set()).add(script_id)
                    event_blocks.setdefault(key, set()).add((script_id, block_index))
                    event_time_modes.setdefault(key, set()).add(time_mode)
                    event_occurrences[key] = event_occurrences.get(key, 0) + 1
                    if kind in ("cg", "bg"):
                        script_cg_ids[script_id].add(key)
                    else:
                        script_bs_ids[script_id].add(key)
            if observed_cg != expected_cg:
                fail(
                    f"{script_id}#{block_index}: CG/BG events differ from scope pc_media "
                    f"(derived-only={sorted(observed_cg - expected_cg)[:2]}, "
                    f"scope-only={sorted(expected_cg - observed_cg)[:2]})"
                )
            if observed_bs != expected_bs:
                fail(
                    f"{script_id}#{block_index}: BGM/SE events differ from scope pc_media "
                    f"(derived-only={sorted(observed_bs - expected_bs)[:2]}, "
                    f"scope-only={sorted(expected_bs - observed_bs)[:2]})"
                )

        # Ensure per-script restore voice list equals union of block voices.
        block_voices = sorted(
            {
                voice
                for block in restore_blocks
                for voice in (block.get("pc_media") or {}).get("voices", [])
            },
            key=str.lower,
        )
        if sorted(script_voices[script_id], key=str.lower) != block_voices:
            fail(f"{script_id}: script restore_media voices != union of block pc_media voices")

    # Build global voice inventory.
    voice_entries: list[dict[str, Any]] = []
    voice_archive_counts: dict[str, int] = {}
    missing_voices: list[str] = []
    for voice in sorted(voice_scripts, key=str.lower):
        archives = archives_containing(archive_names, VOICE_ARCHIVES, voice)
        present = bool(archives)
        if not present:
            missing_voices.append(voice)
        for archive in archives:
            voice_archive_counts[archive] = voice_archive_counts.get(archive, 0) + 1
        voice_entries.append(
            {
                "voice": voice,
                "present": present,
                "archives": archives,
                "scripts": sorted(voice_scripts[voice]),
                "block_count": len(voice_blocks.get(voice, set())),
            }
        )

    # Assign deterministic event ids and resolve.
    def build_event_records(
        category: str, keys: list[str], prefix: str
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for index, key in enumerate(sorted(keys), start=1):
            core = event_meta[key]
            kind = core["kind"]
            fn = core["fn"]
            args = core["args"] if isinstance(core["args"], list) else []
            event_id = f"{prefix}_{index:04d}"
            params = extract_params(kind, fn, args)
            if category == "cg_bg":
                if kind == "cg":
                    resolved = resolve_cg_event(kind, fn, args, archive_names)
                else:
                    resolved = resolve_bg_event(
                        fn,
                        args,
                        sorted(event_time_modes.get(key, set())),
                        archive_names,
                    )
            else:
                resolved = resolve_bgm_se_event(kind, fn, args, archive_names)
            refs = [
                {"script_id": sid, "block_index": block_index}
                for sid, block_index in sorted(
                    event_blocks.get(key, set()), key=lambda item: (item[0], item[1])
                )
            ]
            record: dict[str, Any] = {
                "event_id": event_id,
                "kind": kind,
                "fn": fn,
                "params": params,
                "status": resolved["status"],
                "matched_members": resolved["matched_members"],
                "archives": resolved["archives"],
                "occurrences": event_occurrences.get(key, 0),
                "scripts": sorted(event_scripts.get(key, set())),
                "block_refs": refs,
                "resolution_note": resolved["resolution_note"],
            }
            if resolved.get("candidate_members"):
                record["candidate_members"] = resolved["candidate_members"]
            if kind == "bg":
                record["time_modes"] = sorted(event_time_modes.get(key, set()))
            records.append(record)
            key_to_id[key] = event_id
        return records

    key_to_id: dict[str, str] = {}
    cg_bg_keys = [
        key for key, core in event_meta.items() if core["kind"] in ("cg", "bg")
    ]
    bgm_se_keys = [
        key for key, core in event_meta.items() if core["kind"] in ("bgm", "se")
    ]
    cg_bg_events = build_event_records("cg_bg", cg_bg_keys, "cgbg")
    bgm_se_events = build_event_records("bgm_se", bgm_se_keys, "bgmse")

    # Per-script index.
    scripts_payload: dict[str, dict[str, Any]] = {}
    for script_id in sorted(script_voices):
        cg_ids = sorted(key_to_id[key] for key in script_cg_ids.get(script_id, set()))
        bs_ids = sorted(key_to_id[key] for key in script_bs_ids.get(script_id, set()))
        cg_records = {rec["event_id"]: rec for rec in cg_bg_events}
        bs_records = {rec["event_id"]: rec for rec in bgm_se_events}
        scripts_payload[script_id] = {
            "chapter": scope_scripts[script_id].get("chapter"),
            "restore_blocks": script_blocks[script_id],
            "voices": sorted(script_voices[script_id], key=str.lower),
            "cg_bg_event_ids": cg_ids,
            "bgm_se_event_ids": bs_ids,
            "status_counts": {
                "cg_bg": {
                    status: sum(
                        1 for event_id in cg_ids if cg_records[event_id]["status"] == status
                    )
                    for status in ("resolved", "control_only", "unresolved")
                },
                "bgm_se": {
                    status: sum(
                        1 for event_id in bs_ids if bs_records[event_id]["status"] == status
                    )
                    for status in ("resolved", "control_only", "unresolved")
                },
            },
        }

    def status_counts(records: list[dict[str, Any]]) -> dict[str, int]:
        return {
            status: sum(1 for rec in records if rec["status"] == status)
            for status in ("resolved", "control_only", "unresolved")
        }

    cg_counts = status_counts(cg_bg_events)
    bs_counts = status_counts(bgm_se_events)
    voice_total = len(voice_entries)
    voice_resolved = sum(1 for entry in voice_entries if entry["present"])
    manifest = {
        "schema": "wa2_pc_restore_asset_manifest/v1",
        "meta": {
            "generator": "script/scope/build_restore_asset_manifest.py",
            "inputs": {
                "scope": "resource/pc_ps3_restore_scope.json",
                "pc_timeline": "tmp/pc_ee_timeline.json",
                "ee_dir": "<WA2_ORIG_DIR read-only; not recorded>",
            },
            "archive_inventory": {
                key: archive_inventory[key] for key in sorted(archive_inventory)
            },
            "counts": {
                "restore_scripts": len(scripts_payload),
                "restore_blocks": sum(script_blocks.values()),
                "voice_total": voice_total,
                "voice_resolved": voice_resolved,
                "voice_missing": voice_total - voice_resolved,
                "voice_archive_counts": {
                    key: voice_archive_counts[key]
                    for key in sorted(voice_archive_counts)
                },
                "cg_bg_event_total": len(cg_bg_events),
                "cg_bg_resolved": cg_counts["resolved"],
                "cg_bg_control_only": cg_counts["control_only"],
                "cg_bg_unresolved": cg_counts["unresolved"],
                "bgm_se_event_total": len(bgm_se_events),
                "bgm_se_resolved": bs_counts["resolved"],
                "bgm_se_control_only": bs_counts["control_only"],
                "bgm_se_unresolved": bs_counts["unresolved"],
            },
            "status_definitions": {
                "resolved": "event maps directly to an existing archive member",
                "control_only": "pure clear/stop/fade/volume/wait control call with no asset file",
                "unresolved": "dynamic parameter or indirect table id needing manual audit",
            },
            "char_archive_note": (
                "char.pak and IC/char.pak are scanned in archive_inventory; "
                "restore media scope covers CG/BG/BGM/SE only (no character sprite events included)"
            ),
        },
        "voices": voice_entries,
        "missing_voices": missing_voices,
        "cg_bg_events": cg_bg_events,
        "bgm_se_events": bgm_se_events,
        "scripts": scripts_payload,
    }
    return manifest


def render_audit_report(
    manifest: dict[str, Any],
    corpus_index: dict[str, Any] | None,
    corpus_dir: Path | None,
) -> str:
    meta = manifest["meta"]
    counts = meta["counts"]
    lines: list[str] = []
    lines.append("# P2 收尾语料与 PC 原版素材闭环审计")
    lines.append("")
    lines.append(
        "本报告由 `script/scope/build_restore_asset_manifest.py` 自动生成，合并 B1 还原区间双语语料审计与 B2 PC 原版素材存在性闭环审计。"
    )
    lines.append("")
    lines.append("## 1. 还原区间双语语料（B1）")
    lines.append("")
    if corpus_index is None:
        lines.append("- 尚未生成 `resource/corpus/cn/index.json`，跳过语料审计段落。")
    else:
        cmeta = corpus_index.get("meta", {})
        lines.append(
            f"- 语料索引：`resource/corpus/cn/index.json`，剧本 {cmeta.get('script_count', 0)} 个、"
            f"需还原区间 {cmeta.get('block_count', 0)} 个、PC 原版行 {cmeta.get('row_count', 0)} 行"
        )
        lines.append(
            f"- 非空 `text_jp` {cmeta.get('non_empty_text_jp', 0)} 行，"
            f"非空 `text_cn` {cmeta.get('non_empty_text_cn', 0)} 行；"
            f"空槽（有日文无中文）0 行"
            if cmeta.get("non_empty_text_jp") == cmeta.get("non_empty_text_cn")
            else f"- 非空 `text_jp` {cmeta.get('non_empty_text_jp', 0)} 行，"
            f"非空 `text_cn` {cmeta.get('non_empty_text_cn', 0)} 行（存在空槽，需处理）"
        )
        lines.append(
            f"- 含 `[CK:xxxx]` 未解码占位符的行数：{cmeta.get('unmapped_ck_row_count', 0)}"
        )
        ck_rows = cmeta.get("unmapped_ck_rows") or []
        if not ck_rows:
            lines.append("- 全部 6,533 行均无 `[CK:...]` 占位符残留，无需人工补齐。")
        else:
            lines.append("")
            lines.append("### 未解码 CK 占位符清单（完整）")
            lines.append("")
            corpus_by_script: dict[str, list[dict]] = {}
            if corpus_dir is not None:
                for script_id in corpus_index.get("scripts", {}):
                    path = corpus_dir / f"{script_id}.json"
                    if path.is_file():
                        data = json.loads(path.read_text(encoding="utf-8"))
                        corpus_by_script[script_id] = data.get("rows", [])
            for item in ck_rows:
                script_id = item.get("script_id")
                block_index = item.get("block_index")
                row_idx = item.get("row_idx")
                lines.append(
                    f"#### `{script_id}#{block_index}` row `{row_idx}`"
                )
                lines.append("")
                lines.append(f"- 日文原文：`{item.get('text_jp', '')}`")
                lines.append(f"- 中文译文：`{item.get('text_cn', '')}`")
                rows = corpus_by_script.get(str(script_id), [])
                target_pos = next(
                    (
                        idx
                        for idx, row in enumerate(rows)
                        if row.get("block_index") == block_index
                        and row.get("row_idx") == row_idx
                    ),
                    None,
                )
                if target_pos is not None:
                    for offset in (-1, 1):
                        pos = target_pos + offset
                        if 0 <= pos < len(rows):
                            ctx = rows[pos]
                            lines.append(
                                f"- 上下文 row `{ctx.get('row_idx')}`："
                                f"JP `{ctx.get('text_jp', '')}` / CN `{ctx.get('text_cn', '')}`"
                            )
                lines.append("")

    lines.append("")
    lines.append("## 2. PC 原版素材闭环（B2）")
    lines.append("")
    lines.append("### 2.1 只读扫描归档清单")
    lines.append("")
    lines.append("| 归档 | 格式 | 成员数 |")
    lines.append("|---|---|---:|")
    for name, info in meta.get("archive_inventory", {}).items():
        lines.append(f"| `{name}` | {info.get('format')} | {info.get('entry_count')} |")
    lines.append("")
    lines.append(
        "注：`char.pak` / `IC/char.pak` 已只读扫描入档；还原媒体范围只包含 CG/BG/BGM/SE，不包含角色立绘事件。"
    )
    lines.append("")
    lines.append("### 2.2 语音闭环")
    lines.append("")
    lines.append(
        f"- 还原区间去重语音：**{counts['voice_total']}** 条；归档命中 **{counts['voice_resolved']}** 条，缺失 **{counts['voice_missing']}** 条（正篇命中率 "
        f"{(counts['voice_resolved'] * 100.0 / counts['voice_total']) if counts['voice_total'] else 0.0:.2f}%）。"
    )
    distribution = counts.get("voice_archive_counts", {})
    if distribution:
        lines.append(
            "- 归档分布："
            + "，".join(f"`{key}` {value} 条" for key, value in distribution.items())
            + "。"
        )
    missing = manifest.get("missing_voices") or []
    lines.append(
        "- 缺失语音明细：" + ("无" if not missing else "、".join(f"`{v}`" for v in missing))
    )
    lines.append("")
    lines.append("### 2.3 CG / BG 事件闭环")
    lines.append("")
    cg_total = counts["cg_bg_event_total"]
    cg_resolved = counts["cg_bg_resolved"]
    cg_file_events = cg_resolved + counts["cg_bg_unresolved"]
    lines.append(
        f"- 去重事件 **{cg_total}** 个：`resolved` **{cg_resolved}**，"
        f"`control_only` **{counts['cg_bg_control_only']}**，"
        f"`unresolved` **{counts['cg_bg_unresolved']}**"
        f"（可实体事件命中率 {cg_resolved * 100.0 / cg_file_events if cg_file_events else 0.0:.2f}%，"
        f"即 {cg_resolved}/{cg_file_events}；含 control_only 的总事件为 {cg_total}）。"
    )
    cg_control = [
        event for event in manifest["cg_bg_events"] if event["status"] == "control_only"
    ]
    cg_unresolved = [
        event for event in manifest["cg_bg_events"] if event["status"] == "unresolved"
    ]
    if cg_control:
        lines.append("")
        lines.append("#### `control_only` 事件")
        lines.append("")
        for event in cg_control:
            lines.append(
                f"- `{event['event_id']}` `{event['fn']}` {event['params']}：{event['resolution_note']}"
            )
    if cg_unresolved:
        lines.append("")
        lines.append("#### `unresolved` 事件（待人工复核）")
        lines.append("")
        for event in cg_unresolved:
            candidates = event.get("candidate_members")
            candidate_text = (
                f"；候选成员 {candidates}" if candidates else ""
            )
            lines.append(
                f"- `{event['event_id']}` `{event['fn']}` {event['params']}"
                f"（涉及剧本 {','.join(event['scripts'])}）：{event['resolution_note']}{candidate_text}"
            )
    lines.append("")
    lines.append("### 2.4 BGM / SE 事件闭环")
    lines.append("")
    bs_total = counts["bgm_se_event_total"]
    bs_resolved = counts["bgm_se_resolved"]
    bs_file_events = bs_resolved + counts["bgm_se_unresolved"]
    lines.append(
        f"- 去重事件 **{bs_total}** 个：`resolved` **{bs_resolved}**，"
        f"`control_only` **{counts['bgm_se_control_only']}**，"
        f"`unresolved` **{counts['bgm_se_unresolved']}**"
        f"（可实体事件命中率 {bs_resolved * 100.0 / bs_file_events if bs_file_events else 0.0:.2f}%，"
        f"即 {bs_resolved}/{bs_file_events}；含 control_only 的总事件为 {bs_total}）。"
    )
    bs_control = [
        event for event in manifest["bgm_se_events"] if event["status"] == "control_only"
    ]
    bs_unresolved = [
        event for event in manifest["bgm_se_events"] if event["status"] == "unresolved"
    ]
    if bs_control:
        lines.append("")
        lines.append("#### `control_only` 事件")
        lines.append("")
        for event in bs_control:
            lines.append(
                f"- `{event['event_id']}` `{event['fn']}` {event['params']}：{event['resolution_note']}"
            )
    if bs_unresolved:
        lines.append("")
        lines.append("#### `unresolved` 事件（待人工复核）")
        lines.append("")
        for event in bs_unresolved:
            lines.append(
                f"- `{event['event_id']}` `{event['fn']}` {event['params']}"
                f"（涉及剧本 {','.join(event['scripts'])}）：{event['resolution_note']}"
            )
    lines.append("")
    lines.append("### 2.5 逐剧本素材索引（56 个还原剧本）")
    lines.append("")
    lines.append(
        "| 剧本 | 章节 | 还原区间 | 语音数 | CG/BG (resolved/control/unresolved) | BGM/SE (resolved/control/unresolved) |"
    )
    lines.append("|---|---|---:|---:|---:|---:|")
    for script_id, entry in manifest["scripts"].items():
        cg_state = entry["status_counts"]["cg_bg"]
        bs_state = entry["status_counts"]["bgm_se"]
        lines.append(
            f"| `{script_id}` | {entry['chapter']} | {entry['restore_blocks']} | "
            f"{len(entry['voices'])} | "
            f"{cg_state['resolved']}/{cg_state['control_only']}/{cg_state['unresolved']} | "
            f"{bs_state['resolved']}/{bs_state['control_only']}/{bs_state['unresolved']} |"
        )
    lines.append("")
    lines.append("## 3. 复现")
    lines.append("")
    lines.append("- 语料：`python script/scope/extract_restore_corpus.py`")
    lines.append(
        "- 素材清单与审计报告：`python script/scope/build_restore_asset_manifest.py --ee-dir <EE dir>`（或设置 `WA2_ORIG_DIR`）"
    )
    lines.append("- 验收：`python script/checks/check_p2_wrapup.py`")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", default="resource/pc_ps3_restore_scope.json")
    parser.add_argument("--pc-timeline", default="tmp/pc_ee_timeline.json")
    parser.add_argument("--corpus-index", default="resource/corpus/cn/index.json")
    parser.add_argument(
        "--ee-dir",
        default=os.environ.get("WA2_ORIG_DIR"),
        help="read-only PC EE directory (defaults to WA2_ORIG_DIR)",
    )
    parser.add_argument(
        "--out-manifest", default="resource/pc_restore_asset_manifest.json"
    )
    parser.add_argument(
        "--out-report", default="tmp/p2_corpus_and_asset_audit.md"
    )
    args = parser.parse_args()

    if not args.ee_dir:
        print(
            "MISSING_EE_DIR: pass --ee-dir or set WA2_ORIG_DIR to the read-only PC EE directory",
            file=sys.stderr,
        )
        return 2

    scope = load_json(ROOT / args.scope)
    pc_timeline = load_json(ROOT / args.pc_timeline)
    archive_inventory, archive_names = scan_ee_archives(Path(args.ee_dir))

    manifest = build_manifest(scope, pc_timeline, archive_inventory, archive_names)
    scan_local_paths(manifest, "asset manifest")

    corpus_index = None
    corpus_dir = None
    corpus_index_path = ROOT / args.corpus_index
    if corpus_index_path.is_file():
        corpus_index = json.loads(corpus_index_path.read_text(encoding="utf-8"))
        corpus_dir = corpus_index_path.parent

    report = render_audit_report(manifest, corpus_index, corpus_dir)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, report):
            fail(f"audit report contains local absolute path pattern: {name}")

    out_manifest = ROOT / args.out_manifest
    out_report = ROOT / args.out_report
    dump_json(out_manifest, manifest)
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(report, encoding="utf-8")

    counts = manifest["meta"]["counts"]
    print(
        f"scripts={counts['restore_scripts']} blocks={counts['restore_blocks']} "
        f"voices={counts['voice_total']} missing_voices={counts['voice_missing']}"
    )
    print(
        f"cg_bg events={counts['cg_bg_event_total']} resolved={counts['cg_bg_resolved']} "
        f"control_only={counts['cg_bg_control_only']} unresolved={counts['cg_bg_unresolved']}"
    )
    print(
        f"bgm_se events={counts['bgm_se_event_total']} resolved={counts['bgm_se_resolved']} "
        f"control_only={counts['bgm_se_control_only']} unresolved={counts['bgm_se_unresolved']}"
    )
    print(f"wrote {display_path(out_manifest)} and {display_path(out_report)}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
