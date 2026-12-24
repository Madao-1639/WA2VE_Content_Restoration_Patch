"""Extract WA2 PS3 EBOOT embedded scripts and build a timeline JSON.

Usage:
    python script/scan/extract_ps3_timeline.py --eboot-elf <EBOOT.ELF>
    python script/scan/extract_ps3_timeline.py --ps3-dir <PS3 root>

Standard library only. External directories are passed via CLI or the
``WA2_PS3_EBOOT_ELF`` / ``WA2_PS3_DIR`` environment variables. All members are
written under ``tmp/ps3_scripts`` by default; the timeline is written to
``tmp/ps3_timeline.json``.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from script.scan.extract_pc_timeline import (
    MEDIA_KIND,
    _int_arg,
    _value_to_json,
    evaluate_statement_calls,
)
from tool.lscr import (
    FncEntry,
    LscrProgram,
    iter_statements,
    parse_fnc,
    parse_lscr,
)
from tool.ps3eboot import extract_all_members

PC_TIMELINE_DEFAULT = "tmp/pc_ee_timeline.json"
HIRAGANA_RANGE = ("\u3040", "\u30ff")
JAPANESE_MIN_HIRAGANA_RATIO = 0.05


def resolve_eboot_elf(args: argparse.Namespace) -> Path:
    candidates: list[Path] = []
    if args.eboot_elf:
        candidates.append(Path(args.eboot_elf))
    env_elf = os.environ.get("WA2_PS3_EBOOT_ELF")
    if env_elf:
        candidates.append(Path(env_elf))
    ps3_dir = args.ps3_dir or os.environ.get("WA2_PS3_DIR")
    if ps3_dir:
        candidates.append(Path(ps3_dir) / "PS3_GAME" / "USRDIR" / "EBOOT.ELF")
    if not candidates:
        raise FileNotFoundError(
            "MISSING_EBOOT_ELF: pass --eboot-elf/--ps3-dir or set "
            "WA2_PS3_EBOOT_ELF/WA2_PS3_DIR"
        )
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "MISSING_EBOOT_ELF: checked " + ", ".join(str(p) for p in candidates)
    )


def analyze_text_encoding(txt_fields: list[bytes]) -> dict[str, Any]:
    invalid_fields = 0
    chars = 0
    hiragana = 0
    decoded_fields: list[str | None] = []
    for field in txt_fields:
        try:
            text = field.decode("cp932")
        except UnicodeDecodeError:
            invalid_fields += 1
            decoded_fields.append(None)
            text = field.decode("cp932", errors="ignore")
        else:
            decoded_fields.append(text)
        chars += len(text)
        hiragana += sum(1 for ch in text if HIRAGANA_RANGE[0] <= ch <= HIRAGANA_RANGE[1])
    ratio = hiragana / chars if chars else 0.0
    japanese_ok = invalid_fields == 0 and ratio >= JAPANESE_MIN_HIRAGANA_RATIO
    return {
        "mode": "cp932_japanese" if japanese_ok else "non_cp932_glyph_codes",
        "japanese_text_available": japanese_ok,
        "invalid_cp932_fields": invalid_fields,
        "decoded_chars": chars,
        "hiragana_chars": hiragana,
        "hiragana_ratio": ratio,
        "decoded_fields": decoded_fields,
    }


def extract_ps3_script(
    script_id: str,
    bnr_raw: bytes,
    txt_raw: bytes,
    fnc_by_id: dict[int, FncEntry],
    known_scripts_lower: dict[str, str],
    text_encoding: dict[str, Any],
) -> dict[str, Any]:
    program: LscrProgram = parse_lscr(bnr_raw, endian="<")
    raw_fields = txt_raw.split(b",")
    decoded_fields: list[str | None] = text_encoding["decoded_fields"]

    japanese_text_available = bool(text_encoding["japanese_text_available"])

    def text_value(idx: int) -> str | None:
        if not japanese_text_available:
            return None
        return decoded_fields[idx]

    rows: list[dict[str, Any]] = []
    voice_events: list[dict[str, Any]] = []
    calls_cross: list[dict[str, Any]] = []

    voice_scene: int | None = None
    speaker_token: int | None = None
    speaker_text: str | None = ""
    pending_voice: dict[str, Any] | None = None
    pending_voice_index: int | None = None
    media_buffer: list[dict[str, Any]] = []
    current_choice_group: int | None = None
    choice_group_counter = 0
    choice_option_index = 0
    statement_count = 0

    def fallback_voice_scene() -> int:
        prefix = script_id[:4]
        return int(prefix) if prefix.isdigit() else 0

    for statement in iter_statements(program.tokens):
        statement_count += 1
        statement_offset = statement[0].offset
        for call_token, args, spec in evaluate_statement_calls(statement, fnc_by_id):
            op = spec.func_id
            if op in (0, 1):
                if not args or args[0].kind != "text_ref":
                    raise ValueError(
                        f"{script_id}: {spec.name} at 0x{call_token.offset:x} has no text target"
                    )
                txt_index = int(args[0].value)
                if not 0 <= txt_index < len(raw_fields):
                    raise ValueError(
                        f"{script_id}: {spec.name} text index {txt_index} out of range {len(raw_fields)}"
                    )
                target = decoded_fields[txt_index]
                calls_cross.append(
                    {
                        "pc_offset": call_token.offset,
                        "statement_offset": statement_offset,
                        "op": op,
                        "fn": spec.name,
                        "txt_index": txt_index,
                        "target": target,
                        "target_script": known_scripts_lower.get(target.lower())
                        if target is not None
                        else None,
                        "arg1": _value_to_json(args[1], [f or "" for f in decoded_fields])
                        if len(args) > 1
                        else None,
                    }
                )
            elif op == 137:  # VI(nextLine, scene)
                if len(args) > 1 and args[1].kind == "int" and args[1].value > 0:
                    voice_scene = int(args[1].value)
            elif op in (138, 139):  # VV / VX
                if op == 138:
                    if len(args) < 5:
                        raise ValueError(f"{script_id}: VV at 0x{call_token.offset:x} short args")
                    spk = _int_arg(args[0])
                    line = _int_arg(args[4])
                    scene = voice_scene if voice_scene is not None else fallback_voice_scene()
                    via = "VV"
                else:
                    if len(args) < 6:
                        raise ValueError(f"{script_id}: VX at 0x{call_token.offset:x} short args")
                    spk = _int_arg(args[0])
                    line = _int_arg(args[1])
                    explicit_scene = _int_arg(args[2], -1)
                    scene = (
                        explicit_scene
                        if explicit_scene > 0
                        else (voice_scene if voice_scene is not None else fallback_voice_scene())
                    )
                    via = "VX"
                voice_name = f"{scene:04d}_{line:04d}_{spk:02d}.OGG"
                event = {
                    "pc_offset": call_token.offset,
                    "statement_offset": statement_offset,
                    "via": via,
                    "voice": voice_name,
                    "scene": scene,
                    "line": line,
                    "speaker_id": spk,
                    "row_idx": None,
                    "args": [
                        _value_to_json(arg, [f or "" for f in decoded_fields]) for arg in args
                    ],
                }
                voice_events.append(event)
                pending_voice = event
                pending_voice_index = len(voice_events) - 1
            elif op in (130, 131, 133):
                if len(args) < 3 or args[0].kind != "text_ref":
                    raise ValueError(
                        f"{script_id}: {spec.name} at 0x{call_token.offset:x} has no text arg"
                    )
                text_index = int(args[0].value)
                if not 0 <= text_index < len(raw_fields):
                    raise ValueError(
                        f"{script_id}: {spec.name} text index {text_index} out of range {len(raw_fields)}"
                    )
                row_idx = len(rows)
                kind = "dialogue" if op == 131 else "system_text"
                row_voice = None
                row_voice_meta: dict[str, Any] = {
                    "voice_event_index": None,
                    "voice_scene": None,
                    "voice_line": None,
                    "voice_spk": None,
                    "voice_via": None,
                }
                if pending_voice is not None:
                    pending_voice["row_idx"] = row_idx
                    row_voice = pending_voice["voice"]
                    row_voice_meta = {
                        "voice_event_index": pending_voice_index,
                        "voice_scene": pending_voice["scene"],
                        "voice_line": pending_voice["line"],
                        "voice_spk": pending_voice["speaker_id"],
                        "voice_via": pending_voice["via"],
                    }
                    pending_voice = None
                    pending_voice_index = None
                txt_indices = [text_index]
                if speaker_token is not None and speaker_token not in txt_indices:
                    txt_indices.append(speaker_token)
                rows.append(
                    {
                        "row_idx": row_idx,
                        "pc_offset": call_token.offset,
                        "statement_offset": statement_offset,
                        "kind": kind,
                        "op": op,
                        "speaker": speaker_text,
                        "speaker_token": speaker_token,
                        "text_index": text_index,
                        "line_arg": _int_arg(args[1], 0),
                        "flag_arg": _int_arg(args[2], 0),
                        "text_jp": text_value(text_index),
                        "text_raw_hex": raw_fields[text_index].hex(),
                        "speaker_raw_hex": raw_fields[speaker_token].hex()
                        if speaker_token is not None
                        else None,
                        "txt_indices": txt_indices,
                        "voice": row_voice,
                        **row_voice_meta,
                        "media_events": media_buffer,
                    }
                )
                media_buffer = []
            elif op == 208:
                if not args or args[0].kind != "text_ref":
                    raise ValueError(
                        f"{script_id}: SetSelectMess at 0x{call_token.offset:x} has no text arg"
                    )
                text_index = int(args[0].value)
                if not 0 <= text_index < len(raw_fields):
                    raise ValueError(
                        f"{script_id}: choice text index {text_index} out of range {len(raw_fields)}"
                    )
                if current_choice_group is None:
                    current_choice_group = choice_group_counter
                    choice_group_counter += 1
                    choice_option_index = 0
                row_idx = len(rows)
                rows.append(
                    {
                        "row_idx": row_idx,
                        "pc_offset": call_token.offset,
                        "statement_offset": statement_offset,
                        "kind": "choice",
                        "op": op,
                        "speaker": "",
                        "speaker_token": None,
                        "text_index": text_index,
                        "line_arg": None,
                        "flag_arg": _int_arg(args[3], 0) if len(args) > 3 else None,
                        "text_jp": text_value(text_index),
                        "text_raw_hex": raw_fields[text_index].hex(),
                        "speaker_raw_hex": None,
                        "txt_indices": [text_index],
                        "voice": None,
                        "voice_event_index": None,
                        "voice_scene": None,
                        "voice_line": None,
                        "voice_spk": None,
                        "voice_via": None,
                        "choice_group": current_choice_group,
                        "choice_option_index": choice_option_index,
                        "choice_condition": _value_to_json(
                            args[2], [f or "" for f in decoded_fields]
                        )
                        if len(args) > 2
                        else None,
                        "media_events": media_buffer,
                    }
                )
                choice_option_index += 1
                media_buffer = []
            elif op == 209:
                current_choice_group = None
            elif op == 143:
                speaker_token = None
                speaker_text = ""
            elif op in (144, 145, 223, 224):
                if args and args[0].kind == "text_ref":
                    candidate = int(args[0].value)
                    if not 0 <= candidate < len(raw_fields):
                        raise ValueError(
                            f"{script_id}: speaker text index {candidate} out of range"
                        )
                    speaker_token = candidate
                    speaker_text = decoded_fields[candidate] if japanese_text_available else None
                else:
                    speaker_token = None
                    speaker_text = ""
            if op in MEDIA_KIND:
                event = {
                    "kind": MEDIA_KIND[op],
                    "fn": spec.name,
                    "op": op,
                    "pc_offset": call_token.offset,
                    "args": [
                        _value_to_json(arg, [f or "" for f in decoded_fields]) for arg in args
                    ],
                }
                media_buffer.append(event)

    for token in program.tokens:
        if token.kind == "text_ref":
            idx = int(token.value)
            if not 0 <= idx < len(raw_fields):
                raise ValueError(
                    f"{script_id}: text_ref {idx} at 0x{token.offset:x} out of range {len(raw_fields)}"
                )

    for event_idx, event in enumerate(voice_events):
        if event["row_idx"] is not None:
            row = rows[event["row_idx"]]
            if row.get("voice_event_index") != event_idx:
                raise ValueError(f"{script_id}: voice event {event_idx} row linkage mismatch")
            if row.get("voice") != event["voice"]:
                raise ValueError(f"{script_id}: voice row filename mismatch")

    choice_groups: list[dict[str, Any]] = []
    group_map: dict[int, list[int]] = {}
    for row in rows:
        if row["kind"] == "choice":
            group_map.setdefault(row["choice_group"], []).append(row["row_idx"])
    for group in sorted(group_map):
        choice_groups.append({"group": group, "option_row_indices": group_map[group]})

    for prev, cur in zip(rows, rows[1:]):
        if cur["pc_offset"] < prev["pc_offset"]:
            raise ValueError(f"{script_id}: non-monotonic row pc_offset")

    return {
        "script_id": script_id,
        "bnr_size": len(bnr_raw),
        "txt_size": len(txt_raw),
        "txt_field_count": len(raw_fields),
        "text_encoding_mode": text_encoding["mode"],
        "text_jp_available": text_encoding["japanese_text_available"],
        "instruction_count": len(program.tokens),
        "statement_count": statement_count,
        "word_count": program.word_count,
        "entry_offset": program.label_map.get(0),
        "labels": [
            {"label_id": label.label_id, "offset": label.offset} for label in program.labels
        ],
        "calls": calls_cross,
        "choice_groups": choice_groups,
        "rows": rows,
        "voice_events": voice_events,
        "trailing_media_events": media_buffer,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eboot-elf")
    ap.add_argument("--ps3-dir")
    ap.add_argument("--out-scripts", default="tmp/ps3_scripts")
    ap.add_argument("--out-timeline", default="tmp/ps3_timeline.json")
    ap.add_argument("--pc-timeline", default=PC_TIMELINE_DEFAULT)
    args = ap.parse_args()

    try:
        eboot_elf = resolve_eboot_elf(args)
    except FileNotFoundError as exc:
        print(f"MISSING_EBOOT_ELF: {exc}", file=sys.stderr)
        return 2

    print(f"EBOOT ELF: {eboot_elf}")
    extracted = extract_all_members(eboot_elf)
    print(f"extracted members: {len(extracted)} (all ELZMA lengths verified)")

    out_scripts = Path(args.out_scripts)
    out_scripts.mkdir(parents=True, exist_ok=True)
    members: dict[str, bytes] = {}
    for member, data in extracted:
        (out_scripts / member.member_name).write_bytes(data)
        members[member.member_name] = data

    fnc_by_id: dict[int, FncEntry] = {}
    for name in ("LFScriptFunc.fnc", "LFScriptFuncEx.fnc"):
        if name not in members:
            raise FileNotFoundError(f"Missing {name} in EBOOT resources")
        for entry in parse_fnc(members[name]):
            fnc_by_id[entry.func_id] = entry

    bnr_ids = sorted(name[:-4] for name in members if name.endswith(".bnr"))
    txt_ids = {name[:-4] for name in members if name.endswith(".txt")}
    if len(bnr_ids) != len(txt_ids) or set(bnr_ids) != txt_ids:
        missing_txt = sorted(set(bnr_ids) - txt_ids)
        missing_bnr = sorted(txt_ids - set(bnr_ids))
        raise ValueError(
            f"Unpaired PS3 scripts: no txt={missing_txt[:10]}, no bnr={missing_bnr[:10]}"
        )
    known_scripts_lower = {sid.lower(): sid for sid in bnr_ids}

    scripts: list[dict[str, Any]] = []
    global_invalid = 0
    global_chars = 0
    global_hira = 0
    for script_id in bnr_ids:
        bnr_raw = members[f"{script_id}.bnr"]
        txt_raw = members[f"{script_id}.txt"]
        raw_fields = txt_raw.split(b",")
        enc = analyze_text_encoding(raw_fields)
        global_invalid += enc["invalid_cp932_fields"]
        global_chars += enc["decoded_chars"]
        global_hira += enc["hiragana_chars"]
        script = extract_ps3_script(
            script_id,
            bnr_raw,
            txt_raw,
            fnc_by_id,
            known_scripts_lower,
            enc,
        )
        script["txt_encoding"] = {
            "mode": enc["mode"],
            "invalid_cp932_fields": enc["invalid_cp932_fields"],
            "decoded_chars": enc["decoded_chars"],
            "hiragana_chars": enc["hiragana_chars"],
            "hiragana_ratio": enc["hiragana_ratio"],
        }
        scripts.append(script)

    total_hira_ratio = global_hira / global_chars if global_chars else 0.0
    ps3_text_available = (
        global_invalid == 0 and total_hira_ratio >= JAPANESE_MIN_HIRAGANA_RATIO
    )
    text_mode = "cp932_japanese" if ps3_text_available else "non_cp932_glyph_codes"

    pc_ids: list[str] = []
    if Path(args.pc_timeline).is_file():
        pc_data = json.loads(Path(args.pc_timeline).read_text(encoding="utf-8"))
        pc_scripts = pc_data.get("scripts", [])
        if isinstance(pc_scripts, list):
            pc_ids = [s["script_id"] for s in pc_scripts]
        elif isinstance(pc_scripts, dict):
            pc_ids = sorted(pc_scripts)
    pc_set = set(pc_ids)
    ps3_set = set(bnr_ids)
    common = sorted(pc_set & ps3_set)
    pc_only = sorted(pc_set - ps3_set)
    ps3_only = sorted(ps3_set - pc_set)

    total_rows = sum(len(s["rows"]) for s in scripts)
    kind_counts = Counter(row["kind"] for s in scripts for row in s["rows"])
    total_voice_rows = sum(1 for s in scripts for row in s["rows"] if row["voice"] is not None)
    total_voice_events = sum(len(s["voice_events"]) for s in scripts)

    payload = {
        "meta": {
            "schema": "ps3_timeline/v1",
            "eboot_elf_name": eboot_elf.name,
            "resource_member_count": len(extracted),
            "elzma_verified_members": len(extracted),
            "script_count": len(scripts),
            "total_rows": total_rows,
            "row_kind_counts": dict(kind_counts),
            "total_voice_attached_rows": total_voice_rows,
            "total_voice_events": total_voice_events,
            "total_cp932_invalid_fields": global_invalid,
            "total_decoded_chars": global_chars,
            "total_hiragana_chars": global_hira,
            "hiragana_ratio": total_hira_ratio,
            "text_encoding_mode": text_mode,
            "text_jp_available": ps3_text_available,
            "text_jp_note": (
                "PS3 .txt decoded as CP932 Japanese"
                if ps3_text_available
                else "PS3 .txt is not CP932 Japanese (Chinese patch glyph-code encoding); "
                "text_jp/speaker are null and raw bytes are kept in *_raw_hex"
            ),
            "pc_script_count": len(pc_ids),
            "script_set_diff": {
                "common": common,
                "pc_only": pc_only,
                "ps3_only": ps3_only,
            },
            "field_notes": {
                "pc_offset": "absolute byte offset of the row's call token (4, op) inside .bnr",
                "txt_indices": "text-field indices referenced by the row (main text, then speaker)",
                "voice": "PS3 VI/VV/VX-derived filename (SSSS_LLLL_CC.OGG), or null",
                "media_events": "calls between previous row and this row; PC-compatible media categories",
                "text_jp": "CP932-decoded text only when PS3 .txt is authentic Japanese; else null",
            },
        },
        "scripts": scripts,
    }
    out_timeline = Path(args.out_timeline)
    out_timeline.parent.mkdir(parents=True, exist_ok=True)
    out_timeline.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"scripts written: {len(scripts)}; members written: {len(members)}")
    print(
        f"rows={total_rows} kinds={dict(kind_counts)} "
        f"voice_rows={total_voice_rows} voice_events={total_voice_events}"
    )
    print(
        f"text_mode={text_mode} invalid_cp932_fields={global_invalid} "
        f"hiragana_ratio={total_hira_ratio:.6f}"
    )
    print(
        f"script sets: common={len(common)} pc_only={len(pc_only)} ps3_only={len(ps3_only)}"
    )
    if ps3_only:
        print("ps3_only:", ",".join(ps3_only))
    if pc_only:
        print("pc_only:", ",".join(pc_only))
    print(f"wrote {out_timeline}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
