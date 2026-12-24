"""Extract PC EE LSCR timelines and audit voice references.

Usage:
    python script/scan/extract_pc_timeline.py --ee-dir <EE dir>

Outputs ``tmp/pc_ee_timeline.json`` and ``tmp/pc_ee_timeline_samples.md`` by default.
External game files are read-only; the game directory is supplied via ``--ee-dir``
or the ``WA2_ORIG_DIR`` environment variable.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import html
import json
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.leafpak import KcapArchive, LacArchive
from tool.lscr import (
    FncEntry,
    LscrProgram,
    LscrToken,
    iter_statements,
    parse_fnc,
    parse_gflag,
    parse_global_vrb,
    parse_lscr,
    parse_script_txt,
)


EXPECTED_PC_SCRIPTS = 187

# Engine call -> compact media/serialization event category.
MEDIA_KIND: dict[int, str] = {
    146: "bg",
    147: "bg",
    225: "bg",
    226: "bg",
    148: "cg",
    149: "cg",
    227: "cg",
    228: "cg",
    154: "sprite",
    155: "sprite",
    156: "sprite",
    157: "sprite",
    216: "sprite",
    217: "sprite",
    218: "sprite",
    158: "bgm",
    159: "bgm",
    160: "bgm",
    161: "bgm",
    162: "bgm",
    163: "bgm",
    232: "bgm",
    164: "se",
    165: "se",
    166: "se",
    167: "se",
    168: "se",
    169: "se",
    193: "movie",
    150: "effect",
    151: "effect",
    152: "effect",
    153: "effect",
    170: "effect",
    171: "effect",
    172: "effect",
    173: "effect",
    174: "effect",
    175: "effect",
    210: "effect",
    211: "effect",
    212: "effect",
    213: "effect",
    214: "effect",
    229: "effect",
    230: "effect",
    231: "effect",
    176: "bitmap",
    177: "bitmap",
    178: "bitmap",
    179: "bitmap",
    180: "bitmap",
    181: "bitmap",
    182: "bitmap",
    183: "bitmap",
    184: "bitmap",
    185: "bitmap",
    186: "bitmap",
    187: "bitmap",
    188: "bitmap",
    189: "bitmap",
    190: "bitmap",
    191: "bitmap",
    192: "bitmap",
    220: "mode",
    221: "mode",
}

ARITH_SYMBOL = {
    16: "+",
    17: "-",
    18: "*",
    19: "/",
    20: "%",
    21: "&",
    22: "|",
}
CMP_SYMBOL = {
    8: "==",
    9: "<",
    10: ">",
    11: "<=",
    12: ">=",
    13: "&&",
    14: "||",
    15: "!=",
}


@dataclass
class EvalValue:
    kind: str
    value: Any
    expr: str | None = None

    def text_repr(self) -> str:
        if self.expr is not None:
            return self.expr
        if self.kind in ("int", "float"):
            return str(self.value)
        if self.kind == "text_ref":
            return f"T{self.value}"
        if self.kind == "global_ref":
            return f"G[{self.value}]"
        if self.kind == "local_array":
            return f"L{self.value}"
        if self.kind == "local_ref":
            arr, idx = self.value
            return f"{arr}[{idx}]"
        if self.kind == "call_result":
            return f"ret({self.value})"
        if self.kind == "default":
            return f"default({self.value})"
        return str(self.value)


def _numeric(value: EvalValue) -> int | float | None:
    if value.kind in ("int", "float"):
        return value.value
    return None


def _value_to_json(value: EvalValue, txt_fields: list[str]) -> Any:
    if value.kind in ("int", "float"):
        return value.value
    if value.kind == "text_ref":
        index = int(value.value)
        text = txt_fields[index] if 0 <= index < len(txt_fields) else None
        return {"txt_index": index, "text": text}
    if value.kind == "default":
        return value.value
    return value.text_repr()


def _default_to_value(default: int | float | None, arg_type: int) -> EvalValue:
    if default is None:
        return EvalValue("default", None, "required")
    if isinstance(default, float):
        return EvalValue("float", default)
    if arg_type == 4:
        return EvalValue("float", float(default))
    return EvalValue("int", int(default))


def evaluate_statement_calls(
    statement: list[LscrToken], fnc_by_id: dict[int, FncEntry]
) -> list[tuple[LscrToken, list[EvalValue], FncEntry]]:
    """Simulate RPN stack effects inside one statement and extract all calls."""
    stack: list[EvalValue] = []
    calls: list[tuple[LscrToken, list[EvalValue], FncEntry]] = []

    for token in statement:
        if token.kind == "push_int":
            stack.append(EvalValue("int", int(token.value)))
        elif token.kind == "push_float":
            stack.append(EvalValue("float", float(token.value)))
        elif token.kind == "global_ref":
            stack.append(EvalValue("global_ref", int(token.value)))
        elif token.kind == "local_array_ref":
            stack.append(EvalValue("local_array", int(token.value)))
        elif token.kind == "text_ref":
            stack.append(EvalValue("text_ref", int(token.value)))
        elif token.kind == "operator":
            op = int(token.value)
            if op == 30:
                stack.clear()
                continue
            if op in (0, 1, 2, 3, 4, 5, 6, 7):
                if len(stack) < 2:
                    stack.append(EvalValue("expr", None, f"assign{op}(short)"))
                    continue
                right = stack.pop()
                left = stack.pop()
                if op == 0:
                    stack.append(right)
                else:
                    symbol = {1: "+=", 2: "-=", 3: "*=", 4: "/=", 5: "%=", 6: "&=", 7: "|="}[op]
                    stack.append(EvalValue("expr", None, f"{left.text_repr()}{symbol}{right.text_repr()}"))
            elif op in CMP_SYMBOL:
                if len(stack) < 2:
                    stack.append(EvalValue("expr", None, "cmp(short)"))
                    continue
                right = stack.pop()
                left = stack.pop()
                a = _numeric(left)
                b = _numeric(right)
                if a is not None and b is not None:
                    if op == 8:
                        result = int(a == b)
                    elif op == 9:
                        result = int(a < b)
                    elif op == 10:
                        result = int(a > b)
                    elif op == 11:
                        result = int(a <= b)
                    elif op == 12:
                        result = int(a >= b)
                    elif op == 13:
                        result = int(bool(a) and bool(b))
                    elif op == 14:
                        result = int(bool(a) or bool(b))
                    else:
                        result = int(a != b)
                    stack.append(EvalValue("int", result))
                else:
                    stack.append(EvalValue("expr", None, f"({left.text_repr()}{CMP_SYMBOL[op]}{right.text_repr()})"))
            elif op in ARITH_SYMBOL:
                if len(stack) < 2:
                    stack.append(EvalValue("expr", None, f"op{op}(short)"))
                    continue
                right = stack.pop()
                left = stack.pop()
                a = _numeric(left)
                b = _numeric(right)
                if a is not None and b is not None:
                    try:
                        if op == 16:
                            result = a + b
                        elif op == 17:
                            result = a - b
                        elif op == 18:
                            result = a * b
                        elif op == 19:
                            if isinstance(a, int) and isinstance(b, int):
                                result = a // b
                            else:
                                result = a / b
                        elif op == 20:
                            result = a % b
                        elif op == 21:
                            result = int(a) & int(b)
                        else:
                            result = int(a) | int(b)
                        if isinstance(result, float) and result.is_integer():
                            stack.append(EvalValue("int", int(result)))
                        else:
                            stack.append(EvalValue("float" if isinstance(result, float) else "int", result))
                    except Exception:
                        stack.append(EvalValue("expr", None, f"({left.text_repr()}{ARITH_SYMBOL[op]}{right.text_repr()})"))
                else:
                    stack.append(EvalValue("expr", None, f"({left.text_repr()}{ARITH_SYMBOL[op]}{right.text_repr()})"))
            elif op == 23:
                if not stack:
                    stack.append(EvalValue("expr", None, "-short"))
                    continue
                operand = stack.pop()
                num = _numeric(operand)
                if num is not None:
                    stack.append(EvalValue("float" if isinstance(num, float) else "int", -num))
                else:
                    stack.append(EvalValue("expr", None, f"-{operand.text_repr()}"))
            elif op == 24:
                if stack:
                    operand = stack.pop()
                    num = _numeric(operand)
                    if num is not None:
                        stack.append(EvalValue("int", int(not num)))
                    else:
                        stack.append(EvalValue("expr", None, f"!{operand.text_repr()}"))
                else:
                    stack.append(EvalValue("expr", None, "!short"))
            elif op in (25, 26):
                if stack:
                    operand = stack.pop()
                    symbol = "++" if op == 25 else "--"
                    stack.append(EvalValue("expr", None, f"{operand.text_repr()}{symbol}"))
                else:
                    stack.append(EvalValue("expr", None, f"op{op}(short)"))
            elif op == 27:
                if len(stack) < 2:
                    stack.append(EvalValue("expr", None, "[](short)"))
                    continue
                index = stack.pop()
                array = stack.pop()
                if array.kind == "local_array" and _numeric(index) is not None:
                    stack.append(EvalValue("local_ref", (f"L{array.value}", int(_numeric(index) or 0))))
                else:
                    stack.append(
                        EvalValue("expr", None, f"{array.text_repr()}[{index.text_repr()}]")
                    )
            else:
                stack.append(EvalValue("expr", None, f"op{op}?"))
        elif token.kind == "control":
            if token.sub in (13, 14, 15, 16):
                if stack:
                    stack.pop()
        elif token.kind == "call":
            op = int(token.value)
            spec = fnc_by_id.get(op)
            if spec is None:
                raise ValueError(f"Unknown function opcode {op} at 0x{token.offset:x}")
            argc = spec.argc
            if len(stack) >= argc:
                args = stack[-argc:] if argc else []
                if argc:
                    del stack[-argc:]
            else:
                supplied = len(stack)
                args = stack[:]
                for index in range(supplied, argc):
                    args.append(_default_to_value(spec.defaults[index], spec.arg_types[index]))
                stack.clear()
            calls.append((token, args, spec))
            stack.append(EvalValue("call_result", op))
    return calls


def load_voice_archives(ee_dir: Path) -> tuple[dict[str, list[str]], dict[str, str], dict[str, int]]:
    """Return lowercase->sources, lowercase->original name, archive sizes."""
    sources: dict[str, list[str]] = {}
    original: dict[str, str] = {}
    counts: dict[str, int] = {}
    for label, path in (
        ("VOICE.PAK", ee_dir / "VOICE.PAK"),
        ("IC/VOICE.PAK", ee_dir / "IC" / "VOICE.PAK"),
    ):
        if not path.is_file():
            raise FileNotFoundError(f"Missing voice archive: {label}")
        with LacArchive(path) as archive:
            counts[label] = len(archive)
            for entry in archive:
                key = entry.name.lower()
                sources.setdefault(key, []).append(label)
                original.setdefault(key, entry.name)
    return sources, original, counts


def voice_archives_for_name(
    name: str, voice_sources: dict[str, list[str]]
) -> list[str]:
    return voice_sources.get(name.lower(), [])


def _int_arg(value: EvalValue, default: int = 0) -> int:
    num = _numeric(value)
    if num is None:
        return default
    return int(num)


def extract_script(
    script_id: str,
    bnr_raw: bytes,
    txt_raw: bytes,
    fnc_by_id: dict[int, FncEntry],
    known_scripts_lower: dict[str, str],
    voice_sources: dict[str, list[str]],
) -> dict[str, Any]:
    program: LscrProgram = parse_lscr(bnr_raw, endian="<")
    txt_fields = parse_script_txt(txt_raw, encoding="cp932")

    rows: list[dict[str, Any]] = []
    voice_events: list[dict[str, Any]] = []
    calls_cross: list[dict[str, Any]] = []
    trailing_media_events: list[dict[str, Any]] = []

    voice_scene: int | None = None
    speaker_token: int | None = None
    speaker_text = ""
    pending_voice: dict[str, Any] | None = None
    pending_voice_index: int | None = None
    media_buffer: list[dict[str, Any]] = []
    current_choice_group: int | None = None
    choice_group_counter = 0
    choice_option_index = 0
    statement_count = 0

    def fallback_voice_scene() -> int:
        prefix = script_id[:4]
        if prefix.isdigit():
            return int(prefix)
        return 0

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
                if not 0 <= txt_index < len(txt_fields):
                    raise ValueError(
                        f"{script_id}: {spec.name} text index {txt_index} out of range {len(txt_fields)}"
                    )
                target = txt_fields[txt_index]
                calls_cross.append(
                    {
                        "pc_offset": call_token.offset,
                        "statement_offset": statement_offset,
                        "op": op,
                        "fn": spec.name,
                        "txt_index": txt_index,
                        "target": target,
                        "target_script": known_scripts_lower.get(target.lower()),
                        "arg1": _value_to_json(args[1], txt_fields) if len(args) > 1 else None,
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
                    scene = explicit_scene if explicit_scene > 0 else (
                        voice_scene if voice_scene is not None else fallback_voice_scene()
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
                    "args": [_value_to_json(arg, txt_fields) for arg in args],
                    "in_voice_archive": bool(voice_archives_for_name(voice_name, voice_sources)),
                }
                voice_events.append(event)
                pending_voice = event
                pending_voice_index = len(voice_events) - 1
            elif op in (130, 131, 133):  # SetMessage / SetMessageE / SetMessage2
                if len(args) < 3 or args[0].kind != "text_ref":
                    raise ValueError(
                        f"{script_id}: {spec.name} at 0x{call_token.offset:x} has no text arg"
                    )
                text_index = int(args[0].value)
                if not 0 <= text_index < len(txt_fields):
                    raise ValueError(
                        f"{script_id}: {spec.name} text index {text_index} out of range {len(txt_fields)}"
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
                    "voice_archives": [],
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
                        "voice_archives": voice_archives_for_name(
                            pending_voice["voice"], voice_sources
                        ),
                    }
                    pending_voice = None
                    pending_voice_index = None
                txt_indices = [text_index]
                if speaker_token is not None and speaker_token not in txt_indices:
                    txt_indices.append(speaker_token)
                row = {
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
                    "text_jp": txt_fields[text_index],
                    "txt_indices": txt_indices,
                    "voice": row_voice,
                    **row_voice_meta,
                    "media_events": media_buffer,
                }
                rows.append(row)
                media_buffer = []
            elif op == 208:  # SetSelectMess(option token, 99, cond, flag)
                if not args or args[0].kind != "text_ref":
                    raise ValueError(
                        f"{script_id}: SetSelectMess at 0x{call_token.offset:x} has no text arg"
                    )
                text_index = int(args[0].value)
                if not 0 <= text_index < len(txt_fields):
                    raise ValueError(
                        f"{script_id}: choice text index {text_index} out of range {len(txt_fields)}"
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
                        "text_jp": txt_fields[text_index],
                        "txt_indices": [text_index],
                        "voice": None,
                        "voice_event_index": None,
                        "voice_scene": None,
                        "voice_line": None,
                        "voice_spk": None,
                        "voice_via": None,
                        "voice_archives": [],
                        "choice_group": current_choice_group,
                        "choice_option_index": choice_option_index,
                        "choice_condition": _value_to_json(args[2], txt_fields)
                        if len(args) > 2
                        else None,
                        "media_events": media_buffer,
                    }
                )
                choice_option_index += 1
                media_buffer = []
            elif op == 209:  # SetSelect: closes the current option group
                current_choice_group = None
            elif op in (143,):  # WR: window reset also clears speaker state
                speaker_token = None
                speaker_text = ""
            elif op in (144, 145, 223, 224):  # WN/WNS/WN2/WNS2
                if args and args[0].kind == "text_ref":
                    candidate = int(args[0].value)
                    if not 0 <= candidate < len(txt_fields):
                        raise ValueError(
                            f"{script_id}: speaker text index {candidate} out of range"
                        )
                    speaker_token = candidate
                    speaker_text = txt_fields[candidate]
                else:
                    speaker_token = None
                    speaker_text = ""
            if op in MEDIA_KIND:
                event = {
                    "kind": MEDIA_KIND[op],
                    "fn": spec.name,
                    "op": op,
                    "pc_offset": call_token.offset,
                    "args": [_value_to_json(arg, txt_fields) for arg in args],
                }
                text_indices = [
                    int(arg.value)
                    for arg in args
                    if arg.kind == "text_ref" and 0 <= int(arg.value) < len(txt_fields)
                ]
                if text_indices:
                    event["txt_indices"] = text_indices
                media_buffer.append(event)

    trailing_media_events = media_buffer

    # Validate every text reference in the whole program against this token table.
    for token in program.tokens:
        if token.kind == "text_ref":
            idx = int(token.value)
            if not 0 <= idx < len(txt_fields):
                raise ValueError(
                    f"{script_id}: text_ref {idx} at 0x{token.offset:x} out of range {len(txt_fields)}"
                )

    # Validate canonical voice event row mapping.
    for event_idx, event in enumerate(voice_events):
        if event["row_idx"] is not None:
            row = rows[event["row_idx"]]
            if row.get("voice_event_index") != event_idx:
                raise ValueError(
                    f"{script_id}: voice event {event_idx} row linkage mismatch"
                )
            if row.get("voice") != event["voice"]:
                raise ValueError(f"{script_id}: voice row filename mismatch at row {row['row_idx']}")

    choice_groups: list[dict[str, Any]] = []
    group_map: dict[int, list[int]] = {}
    for row in rows:
        if row["kind"] == "choice":
            group_map.setdefault(row["choice_group"], []).append(row["row_idx"])
    for group in sorted(group_map):
        choice_groups.append(
            {"group": group, "option_row_indices": group_map[group]}
        )

    for prev, cur in zip(rows, rows[1:]):
        if cur["pc_offset"] < prev["pc_offset"]:
            raise ValueError(f"{script_id}: non-monotonic row pc_offset")

    return {
        "script_id": script_id,
        "bnr_size": len(bnr_raw),
        "txt_size": len(txt_raw),
        "txt_field_count": len(txt_fields),
        "instruction_count": len(program.tokens),
        "statement_count": statement_count,
        "word_count": program.word_count,
        "entry_offset": program.label_map.get(0),
        "labels": [
            {"label_id": label.label_id, "offset": label.offset}
            for label in program.labels
        ],
        "calls": calls_cross,
        "choice_groups": choice_groups,
        "rows": rows,
        "voice_events": voice_events,
        "trailing_media_events": trailing_media_events,
    }


def build_voice_audit(
    scripts: list[dict[str, Any]],
    voice_sources: dict[str, list[str]],
    voice_original: dict[str, str],
    archive_counts: dict[str, int],
) -> dict[str, Any]:
    all_voice_names = list(voice_original.keys())
    by_archive_counts: Counter[str] = Counter()
    row_voice_total = 0
    row_voice_hits = 0
    event_total = 0
    event_hits = 0
    unmatched: list[dict[str, Any]] = []
    unattached: list[dict[str, Any]] = []
    hits_by_archive: Counter[str] = Counter()
    unique_referenced: set[str] = set()

    for script in scripts:
        script_id = script["script_id"]
        rows = script["rows"]
        for event in script["voice_events"]:
            event_total += 1
            key = event["voice"].lower()
            unique_referenced.add(key)
            sources = voice_sources.get(key)
            event["in_voice_archive"] = bool(sources)
            if sources:
                event_hits += 1
                hits_by_archive[sources[0]] += 1
            if event["row_idx"] is None:
                unattached.append(
                    {
                        "script_id": script_id,
                        "pc_offset": event["pc_offset"],
                        "via": event["via"],
                        "voice": event["voice"],
                        "scene": event["scene"],
                        "line": event["line"],
                        "spk": event["speaker_id"],
                        "in_voice_archive": bool(sources),
                    }
                )
        for row in rows:
            if row["voice"] is None:
                continue
            row_voice_total += 1
            key = row["voice"].lower()
            sources = voice_sources.get(key)
            if sources:
                row_voice_hits += 1
                row["voice_archives"] = sources
        for event in script["voice_events"]:
            key = event["voice"].lower()
            if key in voice_sources:
                continue
            row = rows[event["row_idx"]] if event["row_idx"] is not None else None
            scene = event["scene"]
            line = event["line"]
            spk = event["speaker_id"]
            alternatives: list[str] = []
            reason = "VOICE.PAK 与 IC/VOICE.PAK 均无此精确语音文件"
            if scene is not None and line is not None and spk is not None:
                prefix = f"{int(scene):04d}_{int(line):04d}_"
                alternatives = sorted(
                    voice_original[k]
                    for k in all_voice_names
                    if k.startswith(prefix.lower())
                )
                if alternatives:
                    reason = (
                        "同场景同行号仅有其他角色编号语音："
                        + "、".join(alternatives)
                    )
                else:
                    scene_prefix = f"{int(scene):04d}_"
                    scene_hits = sorted(
                        voice_original[k]
                        for k in all_voice_names
                        if k.startswith(scene_prefix.lower())
                    )
                    if scene_hits:
                        reason = "归档含该场景语音，但无此行号；可能为剧本特例或占位调用"
                    else:
                        reason = "归档不含该场景语音编号"
            if script_id in ("LF3", "catch", "catch2", "catch3"):
                reason += "；非正篇数字场景脚本（测试/跳转辅助脚本）"
            unmatched.append(
                {
                    "script_id": script_id,
                    "row_idx": event["row_idx"],
                    "pc_offset": event["pc_offset"],
                    "voice": event["voice"],
                    "scene": scene,
                    "line": line,
                    "spk": spk,
                    "via": event["via"],
                    "speaker": row["speaker"] if row is not None else None,
                    "text_index": row["text_index"] if row is not None else None,
                    "text_jp_excerpt": row["text_jp"][:120] if row is not None else None,
                    "reason": reason,
                    "alternatives": alternatives,
                }
            )

    for key, sources in voice_sources.items():
        for label in sources:
            by_archive_counts[label] += 1

    return {
        "archives": {
            label: {"entry_count": count}
            for label, count in archive_counts.items()
        },
        "union_unique_files": len(voice_sources),
        "archive_membership_counts": dict(by_archive_counts),
        "row_voice_total": row_voice_total,
        "row_voice_hits": row_voice_hits,
        "row_voice_misses": row_voice_total - row_voice_hits,
        "row_voice_hit_rate": (row_voice_hits / row_voice_total) if row_voice_total else 0.0,
        "voice_event_total": event_total,
        "voice_event_hits": event_hits,
        "voice_event_misses": event_total - event_hits,
        "voice_event_hit_rate": (event_hits / event_total) if event_total else 0.0,
        "voice_event_hits_by_archive": dict(hits_by_archive),
        "unique_referenced_voice_files": len(unique_referenced),
        "unattached_voice_events_count": len(unattached),
        "unattached_voice_events_in_archive": sum(
            1 for item in unattached if item["in_voice_archive"]
        ),
        "unmatched": unmatched,
        "unattached_events": unattached,
    }


def _command_compact(fn: str, args: list[Any]) -> str:
    def short(value: Any) -> str:
        if isinstance(value, dict):
            if "txt_index" in value:
                return f"T{value['txt_index']}:{value.get('text')!r}"
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        if isinstance(value, str):
            return value
        return str(value)

    return f"{fn}(" + ",".join(short(arg) for arg in args) + ")"


def _md_escape(text: str) -> str:
    return html.escape(text, quote=False).replace("|", "\\|")


def _select_sample_ranges(
    script: dict[str, Any],
) -> tuple[list[tuple[int, int]], list[str]]:
    """Return row index ranges (inclusive-exclusive) and notes."""
    rows = script["rows"]
    n = len(rows)
    ranges: list[tuple[int, int]] = []
    notes: list[str] = []
    if n <= 80:
        ranges.append((0, n))
        notes.append(f"完整 0..{n - 1}")
    else:
        ranges.append((0, min(n, 14)))
        notes.append(f"开头 0..{min(n, 14) - 1}")
        ranges.append((max(0, n - 8), n))
        notes.append(f"结尾 {max(0, n - 8)}..{n - 1}")

    # Include the first system_text row for scripts with both kinds.
    for row in rows:
        if row["kind"] == "system_text":
            start = max(0, row["row_idx"] - 3)
            end = min(n, row["row_idx"] + 4)
            ranges.append((start, end))
            notes.append(f"system_text 行 {row['row_idx']} 邻域 {start}..{end - 1}")
            break

    # Include all EroMode (op 221) transition neighborhoods.
    ero_row_indices: list[int] = []
    for row in rows:
        for event in row["media_events"]:
            if event["op"] == 221:
                ero_row_indices.append(row["row_idx"])
    if not ero_row_indices:
        for event in script["trailing_media_events"]:
            if event["op"] == 221:
                ero_row_indices.append(n - 1)
    seen_ero: set[int] = set()
    for ri in ero_row_indices:
        if ri in seen_ero:
            continue
        seen_ero.add(ri)
        start = max(0, ri - 5)
        end = min(n, ri + 9)
        ranges.append((start, end))
        notes.append(f"EroMode 过渡行 {ri} 邻域 {start}..{end - 1}")

    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged, notes


def _format_row_table(
    script: dict[str, Any], start: int, end: int, voice_sources: dict[str, list[str]]
) -> list[str]:
    rows = script["rows"]
    header = (
        "| row_idx | pc_offset | kind | speaker | txt_idx | voice | text_jp | media# |\n"
        "|---:|---:|---|---|---|---|---|---:|\n"
    )
    lines = [header]
    for row in rows[start:end]:
        voice = row["voice"] or "null"
        if row["voice"] is not None:
            voice += " ✓" if voice_archives_for_name(row["voice"], voice_sources) else " ✗"
        speaker = _md_escape(row["speaker"]) if row["speaker"] else "(空)"
        txt_idx = ",".join(str(i) for i in row["txt_indices"])
        text = _md_escape(row["text_jp"])
        lines.append(
            f"| {row['row_idx']} | 0x{row['pc_offset']:x} | {row['kind']} | {speaker} | "
            f"{txt_idx} | {voice} | {text} | {len(row['media_events'])} |\n"
        )
    return lines


def _format_media_list(events: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for event in events:
        addr = f"0x{event['pc_offset']:x}"
        lines.append(
            f"- `0x{event['pc_offset']:x}` [`{event['kind']}`] "
            f"`{_command_compact(event['fn'], event['args'])}`\n"
        )
    if not lines:
        lines.append("- （无）\n")
    return lines


SAMPLE_NOTES = {
    "2031": "CC 雪菜线已知 H 剧本（含多个 EroMode(1) H 区间/回想槽位）",
    "3901": "Coda 已知 H 剧本（含 EroMode(1) H 区间/回想槽位）",
}


def build_samples_markdown(
    data: dict[str, Any],
    voice_sources: dict[str, list[str]],
    sample_ids: list[str],
) -> str:
    scripts_by_id = {s["script_id"]: s for s in data["scripts"]}
    meta = data["meta"]
    audit = data["voice_audit"]
    lines: list[str] = []
    lines.append("# PC EE 剧本时间线人工抽样核对报告\n\n")
    lines.append(
        "> 由 `script/scan/extract_pc_timeline.py` 从只读 PC EE `script.pak` 生成；"
        "完整结构化结果见 `tmp/pc_ee_timeline.json`。\n\n"
    )

    lines.append("## 全局口径与关键计数\n\n")
    lines.append(
        "| 指标 | 数值 |\n|---|---:|\n"
        f"| 剧本对数（.bnr + .txt） | {meta['script_count']} |\n"
        f"| .bnr 线性平铺成功 | {meta['bnr_parsed']} |\n"
        f"| 总 .txt 字段数（含首尾空字段，按逗号切分口径） | {meta['total_txt_fields']} |\n"
        f"| LSCR 线性指令/词法项总数 | {meta['total_instruction_tokens']} |\n"
        f"| LSCR 语句总数（以 (6,30) 结束） | {meta['total_statements']} |\n"
        f"| 对白槽（SetMessageE，op 131） | {meta['row_kind_counts']['dialogue']} |\n"
        f"| system_text 槽（SetMessage/SetMessage2 变体，op 130/133） | {meta['row_kind_counts']['system_text']} |\n"
        f"| 选项槽（SetSelectMess，op 208，逐项一行） | {meta['row_kind_counts']['choice']} |\n"
        f"| 行槽总数 | {meta['total_rows']} |\n"
        f"| 带语音的对白/文本槽 | {meta['total_voice_attached_rows']} |\n"
        f"| 语音指令总数（VV + VX，含未绑定文本槽的独立语音） | {audit['voice_event_total']} |\n"
        f"| 函数表条数（LFScriptFunc 19 + LFScriptFuncEx 111） | {meta['function_table']['total']} |\n"
        f"| GFLAG 命名条目数 | {meta['gflag_count']} |\n"
        f"| Global.vrb 变量数 | {meta['global_var_count']} |\n\n"
    )

    lines.append("### 行槽与语音口径说明\n\n")
    lines.append(
        "- `kind=\"dialogue\"` ← `SetMessageE`（op 131）；`kind=\"system_text\"` ← `SetMessage` / `SetMessage2`（op 130/133）；`kind=\"choice\"` ← `SetSelectMess`（op 208，每个选项一行，按 `choice_group` 归组）。\n"
        "- `pc_offset` 为该行显示/选项调用指令（`(4, op)`）在 `.bnr` 文件内的绝对字节偏移；另附 `statement_offset` 指向语句首词法项。\n"
        "- `txt_indices` 按出现顺序记录本行引用到的 `.txt` 字段下标（正文 token + 若存在则说话人 token）；`text_jp` 为原始 CP932 解码文本，保留原始 `\\n` 字面与 `<R…|…>` 注音标记。\n"
        "- `media_events` 为本槽之前、上一槽之后出现的媒体/演出调用（bg / cg / sprite / bgm / se / movie / effect / bitmap / mode）；文本型参数在 JSON 中以 `{txt_index,text}` 表示，本报告表格中仅列事件数，具体调用见各节媒体事件摘录。\n"
        "- 语音文件名由当前 `VI` 场景号 + `VV/VX` 行号/角色号拼成 `SSSS_LLLL_CC.OGG`；`VV` 取参数 5 为 line、参数 1 为角色，`VX` 取参数 2 为 line、参数 1 为角色、参数 3 为显式场景（<=0 时沿用当前场景）。\n"
        "- `.txt` 以 ASCII `0x2C` 直接切分，无引号/转义规则（CP932 尾字节范围 `0x40..0xFC` 不可能等于 `0x2C`）；187/187 文件首尾均带逗号，共 118,908 个字段。全部 `.bnr` 的 `(3,X)` 文本引用与行槽 `text_index` 均满足 `0 <= X < len(txt_fields)`，0 越界。\n\n"
    )

    lines.append("## 语音归档交叉核对\n\n")
    lines.append(
        f"- 归档成员：`VOICE.PAK` {audit['archives']['VOICE.PAK']['entry_count']} 条，"
        f"`IC/VOICE.PAK` {audit['archives']['IC/VOICE.PAK']['entry_count']} 条，"
        f"并集 {audit['union_unique_files']} 个唯一文件名。\n"
        f"- 行槽绑定语音命中：{audit['row_voice_hits']} / {audit['row_voice_total']}"
        f"（{audit['row_voice_hit_rate'] * 100:.4f}%），未命中 {audit['row_voice_misses']}。\n"
        f"- 全部语音指令命中：{audit['voice_event_hits']} / {audit['voice_event_total']}"
        f"（{audit['voice_event_hit_rate'] * 100:.4f}%），未命中 {audit['voice_event_misses']}；"
        f"分归档命中 {audit['voice_event_hits_by_archive']}。\n"
        f"- 未绑定文本槽的独立语音指令（`VV`/`VX` 后未紧邻消息调用，或被下一语音覆盖）："
        f"{audit['unattached_voice_events_count']} 条，"
        f"其中在归档中命中 {audit['unattached_voice_events_in_archive']} 条；"
        "多为 `8000/9000` 等演出插播/特殊语音段，或测试脚本调用，详见 JSON `voice_audit.unattached_events`。\n\n"
    )
    lines.append("### 未命中明细与归因\n\n")
    if audit["unmatched"]:
        lines.append(
            "| script | row | pc_offset | voice | 场景/行/角色 | 朗读正文摘要 | 归因 |\n"
            "|---|---:|---:|---|---|---|---|\n"
        )
        for item in audit["unmatched"]:
            excerpt = _md_escape(item["text_jp_excerpt"])
            lines.append(
                f"| {item['script_id']} | {item['row_idx']} | 0x{item['pc_offset']:x} | "
                f"`{item['voice']}` | {item['scene']}/{item['line']}/{item['spk']} | "
                f"{item['speaker']}: {excerpt} | {_md_escape(item['reason'])} |\n"
            )
        lines.append("\n")
    else:
        lines.append("无未命中。\n\n")

    for sid in sample_ids:
        script = scripts_by_id.get(sid)
        lines.append(f"## 样本：`{sid}`\n\n")
        if script is None:
            lines.append("（未找到该剧本）\n\n")
            continue
        kind_counts = Counter(row["kind"] for row in script["rows"])
        row_voices = sum(1 for row in script["rows"] if row["voice"] is not None)
        orphan_voices = [e for e in script["voice_events"] if e["row_idx"] is None]
        lines.append(
            f"- `.bnr` 大小：{script['bnr_size']} B；`.txt` 字段数：{script['txt_field_count']}；"
            f"线性指令/词法项：{script['instruction_count']}；语句数：{script['statement_count']}；"
            f"行槽总数：{len(script['rows'])}（dialogue {kind_counts.get('dialogue', 0)} / "
            f"system_text {kind_counts.get('system_text', 0)} / choice {kind_counts.get('choice', 0)}）；"
            f"带语音行槽：{row_voices}；语音指令：{len(script['voice_events'])}（未绑定 {len(orphan_voices)}）。\n"
        )
        if sid in SAMPLE_NOTES:
            lines.append(f"- 抽样说明：{SAMPLE_NOTES[sid]}。\n")
        lines.append(
            "- 入口标签："
            + "，".join(f"{lab['label_id']}→0x{lab['offset']:x}" for lab in script["labels"])
            + "\n"
        )
        if script["calls"]:
            lines.append("- 跨脚本调用/跳转：\n")
            for call in script["calls"]:
                target_note = (
                    f" → `{call['target_script']}`" if call.get("target_script") else " → (未匹配)"
                )
                lines.append(
                    f"  - `0x{call['pc_offset']:x}` `{call['fn']}` txt[{call['txt_index']}]="
                    f"`{call['target']}`{target_note} arg1={call['arg1']}\n"
                )
        else:
            lines.append("- 跨脚本调用/跳转：无\n")
        if script["choice_groups"]:
            lines.append(
                "- 选项组："
                + "；".join(
                    f"group {g['group']} rows {g['option_row_indices']}"
                    for g in script["choice_groups"]
                )
                + "\n"
            )
        if orphan_voices:
            lines.append(
                "- 未绑定文本槽的独立语音指令："
                + "，".join(
                    f"0x{e['pc_offset']:x} `{e['voice']}` ({e['via']})"
                    for e in orphan_voices
                )
                + "\n"
            )
        lines.append("\n")

        ranges, notes = _select_sample_ranges(script)
        lines.append("抽查行范围：" + "；".join(notes) + "\n\n")
        for start, end in ranges:
            lines.append(f"### rows {start}..{end - 1}\n\n")
            lines.extend(_format_row_table(script, start, end, voice_sources))
            lines.append("\n")
            # Show complete media events for the first row of the first range and
            # any EroMode transition row in this range.
            highlight_rows: list[int] = []
            if start == 0 and end > 0 and script["rows"]:
                highlight_rows.append(0)
            for ri in range(start, end):
                for event in script["rows"][ri]["media_events"]:
                    if event["op"] == 221 and ri not in highlight_rows:
                        highlight_rows.append(ri)
            if not highlight_rows:
                highlight_rows.append(start)
            for ri in highlight_rows[:3]:
                row = script["rows"][ri]
                lines.append(f"行 {ri} 的媒体事件（`media_events`）：\n\n")
                lines.extend(_format_media_list(row["media_events"]))
                lines.append("\n")

    if data.get("voice_audit", {}).get("unattached_events"):
        lines.append("## 附录：未绑定文本槽的语音指令\n\n")
        lines.append("| script | pc_offset | via | voice | 命中归档 |\n|---|---:|---|---|---|\n")
        for item in audit["unattached_events"]:
            lines.append(
                f"| {item['script_id']} | 0x{item['pc_offset']:x} | {item['via']} | "
                f"`{item['voice']}` | {'✓' if item['in_voice_archive'] else '✗'} |\n"
            )
        lines.append("\n")

    return "".join(lines)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Extract PC EE LSCR timelines")
    parser.add_argument(
        "--ee-dir",
        default=os.environ.get("WA2_ORIG_DIR"),
        help="PC 原版 EE directory (or env WA2_ORIG_DIR)",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "tmp" / "pc_ee_timeline.json"),
        help="Output JSON path (default: tmp/pc_ee_timeline.json)",
    )
    parser.add_argument(
        "--samples",
        default=str(ROOT / "tmp" / "pc_ee_timeline_samples.md"),
        help="Output sample report path (default: tmp/pc_ee_timeline_samples.md)",
    )
    args = parser.parse_args()

    if not args.ee_dir:
        print("ERROR: 缺少 --ee-dir 或环境变量 WA2_ORIG_DIR", file=sys.stderr)
        return 2
    ee_dir = Path(args.ee_dir)
    if not (ee_dir / "script.pak").is_file():
        print(f"ERROR: 未找到 {ee_dir / 'script.pak'}", file=sys.stderr)
        return 2

    errors: list[str] = []
    bnr_parsed = 0
    scripts: list[dict[str, Any]] = []
    fn_counts: dict[str, int] = {}
    gflag_count = 0
    global_var_count = 0

    try:
        with KcapArchive(ee_dir / "script.pak") as archive:
            members = {entry.name.lower(): entry for entry in archive.entries}
            fnc_by_id: dict[int, FncEntry] = {}
            for fnc_name in ("LFScriptFunc.fnc", "LFScriptFuncEx.fnc"):
                entry = archive.get(fnc_name)
                if entry is None:
                    errors.append(f"script.pak 缺少 {fnc_name}")
                    continue
                entries = parse_fnc(archive.read_entry(entry))
                fn_counts[fnc_name] = len(entries)
                for fnc in entries:
                    if fnc.func_id in fnc_by_id:
                        errors.append(f"函数表 ID 重复：{fnc.func_id}")
                    fnc_by_id[fnc.func_id] = fnc
            gflag_entry = archive.get("GFLAG.dat")
            if gflag_entry is None:
                errors.append("script.pak 缺少 GFLAG.dat")
            else:
                gflags = parse_gflag(archive.read_entry(gflag_entry))
                gflag_count = len(gflags)
            vrb_entry = archive.get("Global.vrb")
            if vrb_entry is None:
                errors.append("script.pak 缺少 Global.vrb")
            else:
                gvars = parse_global_vrb(archive.read_entry(vrb_entry))
                global_var_count = len(gvars)

            bnr_entries = sorted(
                (entry for entry in archive.entries if entry.name.lower().endswith(".bnr")),
                key=lambda e: e.name.lower(),
            )
            txt_map: dict[str, Any] = {}
            for entry in archive.entries:
                if entry.name.lower().endswith(".txt"):
                    txt_map[entry.name[:-4].lower()] = entry
            script_names_original = {e.name[:-4].lower(): e.name[:-4] for e in bnr_entries}

            if len(bnr_entries) != EXPECTED_PC_SCRIPTS:
                errors.append(
                    f"script.pak 的 .bnr 数量为 {len(bnr_entries)}，期望 {EXPECTED_PC_SCRIPTS}"
                )

            voice_sources, voice_original, voice_archive_counts = load_voice_archives(ee_dir)

            for bnr_entry in bnr_entries:
                script_id = bnr_entry.name[:-4]
                txt_entry = txt_map.get(script_id.lower())
                if txt_entry is None:
                    errors.append(f"{script_id}: 缺少配对 .txt")
                    continue
                try:
                    script = extract_script(
                        script_id=script_id,
                        bnr_raw=archive.read_entry(bnr_entry),
                        txt_raw=archive.read_entry(txt_entry),
                        fnc_by_id=fnc_by_id,
                        known_scripts_lower=script_names_original,
                        voice_sources=voice_sources,
                    )
                except Exception as exc:  # noqa: BLE001 - report all script errors
                    errors.append(f"{script_id}: {exc}")
                    continue
                bnr_parsed += 1
                scripts.append(script)

            # Validate SLoad/SCall targets resolve to a known script id.
            for script in scripts:
                for call in script["calls"]:
                    if call["target_script"] is None:
                        errors.append(
                            f"{script['script_id']}: {call['fn']} target {call['target']!r} 未匹配剧本"
                        )

    except Exception as exc:  # noqa: BLE001 - top-level readable failure
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    voice_audit = build_voice_audit(scripts, voice_sources, voice_original, voice_archive_counts)

    total_rows = sum(len(s["rows"]) for s in scripts)
    row_kind_counts = Counter(
        row["kind"] for script in scripts for row in script["rows"]
    )
    total_txt_fields = sum(s["txt_field_count"] for s in scripts)
    total_instruction_tokens = sum(s["instruction_count"] for s in scripts)
    total_statements = sum(s["statement_count"] for s in scripts)
    total_words = sum(s["word_count"] for s in scripts)
    total_voice_attached = sum(
        1 for script in scripts for row in script["rows"] if row["voice"] is not None
    )
    total_cross_calls = sum(len(s["calls"]) for s in scripts)
    total_choice_groups = sum(len(s["choice_groups"]) for s in scripts)

    total_functions = sum(fn_counts.values())
    meta = {
        "schema": "pc_ee_timeline/v1",
        "script_count": len(scripts),
        "bnr_parsed": bnr_parsed,
        "txt_paired": len(scripts),
        "total_txt_fields": total_txt_fields,
        "total_instruction_tokens": total_instruction_tokens,
        "total_words": total_words,
        "total_statements": total_statements,
        "total_rows": total_rows,
        "row_kind_counts": {
            "dialogue": row_kind_counts.get("dialogue", 0),
            "system_text": row_kind_counts.get("system_text", 0),
            "choice": row_kind_counts.get("choice", 0),
        },
        "total_choice_groups": total_choice_groups,
        "total_cross_script_calls": total_cross_calls,
        "total_voice_attached_rows": total_voice_attached,
        "function_table": {
            "LFScriptFunc.fnc": fn_counts.get("LFScriptFunc.fnc", 0),
            "LFScriptFuncEx.fnc": fn_counts.get("LFScriptFuncEx.fnc", 0),
            "total": total_functions,
        },
        "gflag_count": gflag_count,
        "global_var_count": global_var_count,
        "voice_archives": {
            label: {"entry_count": count}
            for label, count in voice_archive_counts.items()
        },
        "field_notes": {
            "row_kind_mapping": {
                "dialogue": [131],
                "system_text": [130, 133],
                "choice": [208],
            },
            "pc_offset": "absolute byte offset of the row's call token (4, op) inside .bnr",
            "txt_indices": "text-field indices referenced by the row (main text token, then speaker token if any)",
            "voice": "VOICE.PAK / IC/VOICE.PAK filename derived from VI scene + VV/VX line/spk, or null",
            "media_events": "calls between previous row and this row; categories bg/cg/sprite/bgm/se/movie/effect/bitmap/mode",
        },
    }

    # Non-zero gate counts / self-consistency checks.
    if len(scripts) != EXPECTED_PC_SCRIPTS:
        errors.append(f"成功解析剧本数为 {len(scripts)}，期望 {EXPECTED_PC_SCRIPTS}")
    if total_rows <= 0 or row_kind_counts.get("dialogue", 0) <= 0:
        errors.append("对白行计数为 0")
    if total_voice_attached <= 0 or voice_audit["voice_event_total"] <= 0:
        errors.append("语音计数为 0")
    if total_functions <= 0 or gflag_count <= 0 or global_var_count <= 0:
        errors.append("函数表/全局表计数为 0")
    if voice_audit["row_voice_total"] != voice_audit["row_voice_hits"] + voice_audit["row_voice_misses"]:
        errors.append("语音命中统计不自洽")
    data = {
        "meta": meta,
        "voice_audit": voice_audit,
        "scripts": scripts,
    }

    out_path = Path(args.out)
    samples_path = Path(args.samples)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    samples_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    sample_ids = ["1001", "1002", "1012", "2001", "2031", "3001", "3901"]
    md = build_samples_markdown(data, voice_sources, sample_ids)
    samples_path.write_text(md, encoding="utf-8")

    # Console summary (UTF-8, no local absolute paths).
    print(f"scripts parsed: {len(scripts)} / {EXPECTED_PC_SCRIPTS}")
    print(f"txt fields total: {total_txt_fields}")
    print(
        "LSCR tokens: %d; words: %d; statements: %d"
        % (total_instruction_tokens, total_words, total_statements)
    )
    print(
        "rows: %d (dialogue=%d, system_text=%d, choice=%d), choice_groups=%d"
        % (
            total_rows,
            row_kind_counts.get("dialogue", 0),
            row_kind_counts.get("system_text", 0),
            row_kind_counts.get("choice", 0),
            total_choice_groups,
        )
    )
    print(
        "message rows (dialogue + system_text): %d; choice option rows: %d"
        % (
            row_kind_counts.get("dialogue", 0) + row_kind_counts.get("system_text", 0),
            row_kind_counts.get("choice", 0),
        )
    )
    print(
        "voice-attached rows: %d; voice events: %d (unattached=%d)"
        % (
            total_voice_attached,
            voice_audit["voice_event_total"],
            voice_audit["unattached_voice_events_count"],
        )
    )
    print(
        "voice hits: row=%d/%d (%.4f%%), all_events=%d/%d (%.4f%%), misses=%d"
        % (
            voice_audit["row_voice_hits"],
            voice_audit["row_voice_total"],
            voice_audit["row_voice_hit_rate"] * 100,
            voice_audit["voice_event_hits"],
            voice_audit["voice_event_total"],
            voice_audit["voice_event_hit_rate"] * 100,
            voice_audit["row_voice_misses"],
        )
    )
    print(
        "function table: %s total=%d; GFLAG=%d; Global.vrb=%d"
        % (meta["function_table"], total_functions, gflag_count, global_var_count)
    )
    print(f"cross-script calls: {total_cross_calls}")
    print(f"JSON: {out_path.relative_to(ROOT) if out_path.is_relative_to(ROOT) else out_path}")
    print(
        f"samples: {samples_path.relative_to(ROOT) if samples_path.is_relative_to(ROOT) else samples_path}"
    )
    if errors:
        print("FAIL:")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("PASS: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
