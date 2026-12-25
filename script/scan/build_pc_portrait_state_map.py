"""Build a read-only survey of PC char.pak portraits and script performance state.

Usage:
    python script/scan/build_pc_portrait_state_map.py \
        --ee-dir <merged PC EE directory> \
        --pc-timeline tmp/pc_ee_timeline.json

``--ee-dir`` falls back to ``WA2_ORIG_DIR``; ``--pc-timeline`` defaults to
``tmp/pc_ee_timeline.json``. The merged EE directory must contain ``char.pak``
and ``IC/char.pak`` (DISC1 + DISC2 merged as installed). This script never
writes inside the read-only baseline and is idempotent.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.leafpak import KcapArchive
DEFAULT_OUT = ROOT / "resource" / "pc_portrait_state_map.json"
DEFAULT_TIMELINE = ROOT / "tmp" / "pc_ee_timeline.json"
TGA_NAME_RE = re.compile(r"^([a-z]{3})(\d{6})\.tga$")
SPRITE_FNS = ("C", "CW", "CR", "CRW")
MODE_FNS = ("EroMode", "NevelMode")
FN_OP = {"C": 154, "CW": 155, "CR": 156, "CRW": 157, "EroMode": 221, "NevelMode": 220}


def scan_archive(path: Path) -> dict[str, Any]:
    with KcapArchive(path) as archive:
        names = [entry.name for entry in archive.entries]
    tga = [n for n in names if n.lower().endswith(".tga")]
    non_tga = sorted(n for n in names if not n.lower().endswith(".tga"))
    prefix_groups: Counter[str] = Counter()
    pose_index: dict[int, list[str]] = defaultdict(list)
    malformed: list[str] = []
    for raw in tga:
        m = TGA_NAME_RE.match(raw.lower())
        if not m:
            malformed.append(raw)
            continue
        prefix_groups[m.group(1)] += 1
        pose_index[int(m.group(2))].append(raw.lower())
    return {
        "entries": len(names),
        "tga_count": len(tga),
        "non_tga": non_tga,
        "prefix_groups": dict(sorted(prefix_groups.items(), key=lambda kv: (-kv[1], kv[0]))),
        "pose_index": {str(k): sorted(pose_index[k]) for k in sorted(pose_index)},
        "malformed_tga_names": sorted(malformed),
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser(description="Survey PC char.pak portraits and performance state")
    ap.add_argument("--ee-dir", default=os.environ.get("WA2_ORIG_DIR"))
    ap.add_argument("--pc-timeline", default=str(DEFAULT_TIMELINE))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    if not args.ee_dir:
        print("ERROR: missing --ee-dir or WA2_ORIG_DIR", file=sys.stderr)
        return 2
    ee_dir = Path(args.ee_dir)
    timeline_path = Path(args.pc_timeline)
    for rel in ("char.pak", "IC/char.pak"):
        if not (ee_dir / rel).is_file():
            print(f"ERROR: missing {rel} under {ee_dir}", file=sys.stderr)
            return 2
    if not timeline_path.is_file():
        print(f"ERROR: missing PC timeline: {timeline_path}", file=sys.stderr)
        return 2

    main_char = scan_archive(ee_dir / "char.pak")
    ic_char = scan_archive(ee_dir / "IC/char.pak")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))

    fn_shape: dict[str, Counter[str]] = defaultdict(Counter)
    fn_count: Counter[str] = Counter()
    slot_dist: Counter[int] = Counter()
    pose_refs: Counter[int] = Counter()
    script_sprite: Counter[str] = Counter()
    mode_windows: list[dict[str, Any]] = []
    unclosed_ero: list[str] = []

    for script in timeline["scripts"]:
        sid = script["script_id"]
        mode_events: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in script["rows"]:
            for ev in row.get("media_events", []):
                fn = ev["fn"]
                if fn not in SPRITE_FNS and fn not in MODE_FNS:
                    continue
                args_list = ev.get("args", [])
                shape = ",".join(type(x).__name__ for x in args_list)
                fn_shape[fn][shape] += 1
                fn_count[fn] += 1
                if fn in SPRITE_FNS:
                    script_sprite[sid] += 1
                    slot_dist[int(args_list[0])] += 1
                    if fn in ("C", "CW"):
                        pose_refs[int(args_list[1])] += 1
                if fn in MODE_FNS:
                    mode_events[fn].append({"row_idx": row["row_idx"], "args": args_list})
        for fn in MODE_FNS:
            events = mode_events.get(fn, [])
            if not events:
                continue
            entry: dict[str, Any] = {"script_id": sid, "fn": fn, "events": events}
            if fn == "EroMode":
                opens = sum(1 for e in events if e["args"][0] == 1)
                closes = sum(1 for e in events if e["args"][0] == 0)
                if opens > closes:
                    entry["status"] = "unclosed_open"
                    entry["note"] = "script boundary or recall script copy; clear on engine state reset (pending S0 verification)"
                    unclosed_ero.append(sid)
                elif opens == closes and events[-1]["args"][0] == 0:
                    entry["status"] = "closed"
                else:
                    entry["status"] = "irregular"
            else:
                entry["status"] = "system_mode_set"
            mode_windows.append(entry)

    pose_index = main_char["pose_index"]
    matched_events = sum(cnt for pose, cnt in pose_refs.items() if str(pose) in pose_index)
    total_pose_events = sum(pose_refs.values())
    collision_keys = sum(1 for files in pose_index.values() if len(files) > 1)
    unresolved = [
        {"pose_id": pose, "event_count": cnt, "status": "pending_s0_calibration"}
        for pose, cnt in sorted(pose_refs.items())
        if str(pose) not in pose_index
    ]

    payload = {
        "schema": "wa2_pc_portrait_state_map/v1",
        "meta": {
            "generator": "script/scan/build_pc_portrait_state_map.py",
            "inputs": {
                "char_archives": ["char.pak", "IC/char.pak"],
                "pc_timeline": "tmp/pc_ee_timeline.json",
            },
            "counts": {
                "char_entries_main": main_char["entries"],
                "char_entries_ic": ic_char["entries"],
                "tga_main": main_char["tga_count"],
                "tga_ic": ic_char["tga_count"],
                "prefix_groups_main": len(main_char["prefix_groups"]),
                "pose_keys_main": len(pose_index),
                "pose_collision_keys": collision_keys,
                "sprite_events_total": sum(fn_count[f] for f in SPRITE_FNS),
                "pose_ref_events": total_pose_events,
                "pose_matched_events": matched_events,
                "pose_match_rate": round(matched_events / total_pose_events, 6) if total_pose_events else 0.0,
                "unique_poses": len(pose_refs),
                "pose_keys_referenced": sum(1 for p in pose_refs if str(p) in pose_index),
                "unresolved_pose_count": len(unresolved),
                "mode_events_total": sum(fn_count[f] for f in MODE_FNS),
                "ero_mode_events": fn_count["EroMode"],
                "nevel_mode_events": fn_count["NevelMode"],
                "unclosed_ero_mode_scripts": len(unclosed_ero),
            },
            "status_definitions": {
                "closed": "EroMode open/close balanced within the script",
                "unclosed_open": "EroMode opened without explicit close in the script; reset at script boundary or by engine (pending S0)",
                "irregular": "EroMode close/open ordering not balanced",
                "system_mode_set": "NevelMode set by system/test script",
                "pending_s0_calibration": "pose_id has no matching char.pak TGA; do not guess, verify after S0 engine calibration",
            },
            "field_notes": {
                "pose_id_rule": "C/CW arg[1] equals int(6-digit numeric field) of <prefix3><digits6>.tga",
                "collision": "multiple character prefixes may share one pose_id; disambiguation requires script context and S0 verification",
                "char_archive_note": "IC/char.pak is included for completeness; pose_index is built from char.pak only",
            },
        },
        "char_archive": {
            "naming_pattern": TGA_NAME_RE.pattern,
            "archives": {
                "char.pak": main_char,
                "IC/char.pak": ic_char,
            },
        },
        "commands": {
            fn: {
                "op": FN_OP[fn],
                "arg_shapes": dict(fn_shape[fn]),
                "event_count": fn_count[fn],
            }
            for fn in SPRITE_FNS + MODE_FNS
        },
        "mode_windows": mode_windows,
        "unclosed_ero_mode": unclosed_ero,
        "unresolved_poses": unresolved,
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {out.relative_to(ROOT).as_posix()}")
    print("counts:", json.dumps(payload["meta"]["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
