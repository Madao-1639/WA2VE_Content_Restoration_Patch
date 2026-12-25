"""Offline acceptance gate for resource/pc_portrait_state_map.json.

Usage:
    python script/checks/check_pc_portrait_state_map.py

Checks (tracked resource files only, no tmp/ dependency):
1. archive entry counts match resource/pc_restore_asset_manifest.json inventory;
   prefix_groups cover all TGA names and no pose_index derived cache is stored.
2. command event counts and arg shapes are self-consistent with meta.counts;
   C/CW pose references partition exactly into matched and unresolved_poses.
3. mode_windows cover all EroMode/NevelMode events; unclosed_ero_mode matches
   the flagged windows; zero local absolute paths.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "resource" / "pc_portrait_state_map.json"
MANIFEST = ROOT / "resource" / "pc_restore_asset_manifest.json"

LOCAL_PATH_PATTERNS = [
    (r"\b[A-Za-z]:[\\/]", "drive-letter path"),
    (r"\\\\[A-Za-z0-9_.-]+\\", "UNC path"),
    (r"(?i)[\\/]Users[\\/]", "user home path"),
    (r"(?i)/home/", "unix home path"),
]
SPRITE_FNS = ("C", "CW", "CR", "CRW")
MODE_FNS = ("EroMode", "NevelMode")


def fail(message: str) -> None:
    raise AssertionError(message)


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def scan_local_paths(payload: object, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    for pattern, name in LOCAL_PATH_PATTERNS:
        if re.search(pattern, text):
            fail(f"{label} contains local absolute path pattern: {name}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not MAP.is_file():
        fail("missing resource/pc_portrait_state_map.json")
    if not MANIFEST.is_file():
        fail("missing resource/pc_restore_asset_manifest.json")
    data = json.loads(MAP.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    scan_local_paths(data, "pc_portrait_state_map.json")

    if data.get("schema") != "wa2_pc_portrait_state_map/v1":
        fail("invalid schema")
    meta = data["meta"]
    counts = meta["counts"]
    inv = manifest["meta"]["archive_inventory"]
    archives = data["char_archive"]["archives"]
    for label, expected in (("char.pak", "char.pak"), ("IC/char.pak", "IC/char.pak")):
        if label not in archives:
            fail(f"missing archive {label}")
        a = archives[label]
        if a["entries"] != inv[expected]["entry_count"]:
            fail(f"{label}: entries {a['entries']} != manifest {inv[expected]['entry_count']}")
        if a["tga_count"] + len(a["non_tga"]) != a["entries"]:
            fail(f"{label}: tga + non_tga != entries")
        if a["malformed_tga_names"]:
            fail(f"{label}: malformed TGA names {a['malformed_tga_names'][:3]}")
        if counts[f"char_entries_{'ic' if label.startswith('IC/') else 'main'}"] != a["entries"]:
            fail(f"{label}: count mismatch with meta.counts")

    main_archive = archives["char.pak"]
    if main_archive["pose_keys_count"] != counts["pose_keys_main"]:
        fail("pose_keys_main mismatch")
    if main_archive["pose_collision_keys"] != counts["pose_collision_keys"]:
        fail("pose_collision_keys mismatch")
    if any("pose_index" in a for a in archives.values()):
        fail("pose_index derived cache must not be stored in resource/")
    prefix_groups: dict[str, int] = {}
    for label, a in archives.items():
        pg = a["prefix_groups"]
        if sum(pg.values()) != a["tga_count"]:
            fail(f"{label}: prefix_groups sum != tga_count")
        for prefix, cnt in pg.items():
            if not re.fullmatch(r"[a-z]{3}", prefix) or not is_int(cnt) or cnt <= 0:
                fail(f"{label}: invalid prefix group {prefix!r}")
        if any(n.lower().endswith(".tga") for n in a["non_tga"]):
            fail(f"{label}: TGA member listed in non_tga")
        if label == "char.pak":
            prefix_groups = pg
    if len(prefix_groups) != counts["prefix_groups_main"]:
        fail("prefix_groups_main mismatch")

    commands = data["commands"]
    if set(commands) != set(SPRITE_FNS + MODE_FNS):
        fail("commands key set mismatch")
    sprite_total = 0
    for fn, entry in commands.items():
        if sum(entry["arg_shapes"].values()) != entry["event_count"]:
            fail(f"commands.{fn}: arg_shapes sum != event_count")
        if fn in SPRITE_FNS:
            sprite_total += entry["event_count"]
    if sprite_total != counts["sprite_events_total"]:
        fail("sprite_events_total mismatch")

    unresolved = data["unresolved_poses"]
    unresolved_ids = {item["pose_id"] for item in unresolved}
    if len(unresolved) != counts["unresolved_pose_count"] or len(unresolved_ids) != len(unresolved):
        fail("unresolved_poses duplicate or count mismatch")
    if commands["C"]["event_count"] + commands["CW"]["event_count"] != counts["pose_ref_events"]:
        fail("pose_ref_events mismatch")
    if sum(item["event_count"] for item in unresolved) + counts["pose_matched_events"] != counts["pose_ref_events"]:
        fail("pose ref events do not partition into matched + unresolved")
    if counts["pose_keys_referenced"] + len(unresolved_ids) != counts["unique_poses"]:
        fail("unique_poses mismatch")
    if counts["pose_keys_referenced"] > counts["pose_keys_main"]:
        fail("pose_keys_referenced exceeds pose_keys_main")

    windows = data["mode_windows"]
    ero_events = sum(len(w["events"]) for w in windows if w["fn"] == "EroMode")
    nevel_events = sum(len(w["events"]) for w in windows if w["fn"] == "NevelMode")
    if ero_events != counts["ero_mode_events"] or nevel_events != counts["nevel_mode_events"]:
        fail("mode_windows event count mismatch")
    if ero_events + nevel_events != counts["mode_events_total"]:
        fail("mode_events_total mismatch")
    if commands["EroMode"]["event_count"] != ero_events or commands["NevelMode"]["event_count"] != nevel_events:
        fail("commands mode count mismatch")
    unclosed = sorted(w["script_id"] for w in windows if w.get("status") == "unclosed_open")
    if unclosed != sorted(data["unclosed_ero_mode"]) or len(unclosed) != counts["unclosed_ero_mode_scripts"]:
        fail("unclosed_ero_mode mismatch")
    for w in windows:
        if w["fn"] == "EroMode" and w["status"] not in ("closed", "unclosed_open", "irregular"):
            fail(f"invalid EroMode status in {w['script_id']}")
        if w["fn"] == "NevelMode" and w["status"] != "system_mode_set":
            fail(f"invalid NevelMode status in {w['script_id']}")
        if [e["row_idx"] for e in w["events"]] != sorted(e["row_idx"] for e in w["events"]):
            fail(f"mode events not sorted in {w['script_id']}")

    print("schema:", data["schema"])
    print("char.pak:", main_archive["entries"], "entries /", main_archive["tga_count"], "TGA /",
          counts["pose_keys_main"], "pose keys /", counts["pose_collision_keys"], "collisions")
    print("sprite events:", sprite_total, "| pose refs:", counts["pose_ref_events"],
          "| unresolved poses:", len(unresolved))
    print("mode events:", ero_events, "EroMode +", nevel_events, "NevelMode | unclosed:",
          len(unclosed))
    print("PASS: pc_portrait_state_map offline gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
