"""Read-only parser for STING modern-engine ``P*.mes.bin`` script streams.

Companion to ``tool/stingpck.py`` (which reads the ``Script.sdat`` container).
Only empirically verified structure is decoded:

    0x0f + u16 msg_id (LE) + byte[5] header_flags + UTF-8 text + 0x0000

``header_flags[0]`` is always ``0x00``; the remaining bytes (commonly described
as ``param`` / ``attr``) and non-text instruction operands are NOT interpreted.
They remain ``pending_s0_calibration``. This module emits no semantic verdicts
and never guesses opcode meanings.

Usage:
    python tool/stingmes.py --sdat <path/to/Script.sdat>
    python tool/stingmes.py --mes <path/to/P00110.mes.bin>
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.stingpck import StingPckArchive  # noqa: E402

CONTROL_CODES = ("\\k", "\\n", "\\r", "\\f")
MAX_TEXT_BYTES = 512
SEMANTIC_STATUS = "pending_s0_calibration"
VERIFIED_LAYOUT = "0x0f + u16 msg_id (LE) + byte[5] header_flags (flags[0]==0x00) + utf8_text + 0x0000"


@dataclass(frozen=True)
class MesTextRecord:
    """One verified ``0x0f`` text record with its byte offset and raw header flags."""

    offset: int
    msg_id: int
    header_flags: bytes
    text: str
    control_codes: tuple[str, ...]


@dataclass(frozen=True)
class MesInstructionSpan:
    """Non-text byte span between / around text records (opcodes unverified)."""

    offset: int
    end: int
    data: bytes


def parse_mes(data: bytes) -> tuple[list[MesTextRecord], list[MesInstructionSpan]]:
    """Split a ``.mes.bin`` stream into verified text records and instruction spans."""
    records: list[MesTextRecord] = []
    spans: list[MesInstructionSpan] = []
    pos = 0
    span_start = 0
    while pos + 8 <= len(data):
        i = data.find(b"\x0f", pos)
        if i < 0 or i + 8 > len(data):
            break
        if data[i + 3] != 0:
            pos = i + 1
            continue
        msg_id, = struct.unpack_from("<H", data, i + 1)
        header_flags = data[i + 3 : i + 8]
        end = data.find(b"\x00\x00", i + 8)
        if end < 0:
            break
        raw = data[i + 8 : end]
        if not 3 <= len(raw) <= MAX_TEXT_BYTES:
            pos = i + 1
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            pos = i + 1
            continue
        if any(ord(ch) < 0x20 and ch not in "\n\r\t" for ch in text):
            pos = i + 1
            continue
        if i > span_start:
            spans.append(MesInstructionSpan(span_start, i, data[span_start:i]))
        codes = tuple(token for token in CONTROL_CODES if token in text)
        records.append(MesTextRecord(i, msg_id, header_flags, text, codes))
        pos = end + 2
        span_start = pos
    if span_start < len(data):
        spans.append(MesInstructionSpan(span_start, len(data), data[span_start:]))
    return records, spans


def iter_sdat_mes(sdat_path: str | Path) -> Iterator[tuple[str, bytes]]:
    """Yield ``(member_name, bytes)`` for every ``.mes.bin`` in a ``Script.sdat``."""
    with StingPckArchive(sdat_path) as archive:
        for entry in archive:
            if entry.name.lower().endswith(".mes.bin"):
                yield entry.name, archive.read_entry(entry)


def _flags_hex(record: MesTextRecord) -> str:
    return record.header_flags.hex(" ")


def _accumulate(
    summaries: Counter[str],
    data: bytes,
    records: list[MesTextRecord],
    spans: list[MesInstructionSpan],
) -> None:
    summaries["mes_total_bytes"] += len(data)
    summaries["text_rows_total"] += len(records)
    if records:
        summaries["files_with_text_rows"] += 1
        if len(records) != records[-1].msg_id + 1:
            summaries["non_sequential_id_files"] += 1
    for rec in records:
        summaries[f"flags:{_flags_hex(rec)}"] += 1
        for token in rec.control_codes:
            summaries[f"control:{token}"] += 1
    for span in spans:
        if len(span.data) >= 2:
            summaries[f"lead:{span.data[0]}"] += 1
            summaries[f"first2:{span.data[:2].hex(' ')}"] += 1


def _pack_dist(summaries: Counter[str], prefix: str, limit: int | None = 60) -> dict[str, int]:
    items = [(k[len(prefix) :], v) for k, v in summaries.items() if k.startswith(prefix)]
    items.sort(key=lambda kv: -kv[1])
    return dict(items[:limit]) if limit is not None else dict(items)


def summarize_sdat(sdat_path: str | Path) -> dict[str, object]:
    """Return an empirical byte-layout summary for a ``Script.sdat`` (no verdicts)."""
    path = Path(sdat_path)
    with StingPckArchive(path) as archive:
        sdat_members = len(archive)
        files = [(entry.name, archive.read_entry(entry)) for entry in archive if entry.name.lower().endswith(".mes.bin")]

    acc: Counter[str] = Counter()
    sizes: list[int] = []
    for name, data in files:
        sizes.append(len(data))
        records, spans = parse_mes(data)
        _accumulate(acc, data, records, spans)

    return {
        "schema": "sting_mes_summary/v1",
        "semantic_status": SEMANTIC_STATUS,
        "verified_layout": VERIFIED_LAYOUT,
        "sdat_members": sdat_members,
        "mes_files": len(files),
        "mes_total_bytes": sum(sizes),
        "mes_size_min": min(sizes) if sizes else 0,
        "mes_size_max": max(sizes) if sizes else 0,
        "files_with_text_rows": acc["files_with_text_rows"],
        "text_rows_total": acc["text_rows_total"],
        "non_sequential_id_files": acc["non_sequential_id_files"],
        "header_flags_dist": _pack_dist(acc, "flags:", None),
        "control_code_line_counts": _pack_dist(acc, "control:", 20),
        "gap_lead_byte_dist": {str(k): v for k, v in _pack_dist(acc, "lead:", 40).items()},
        "gap_first2_dist": _pack_dist(acc, "first2:", 60),
    }


def summarize_mes(data: bytes) -> dict[str, object]:
    """Return an empirical byte-layout summary for a single ``.mes.bin`` stream."""
    records, spans = parse_mes(data)
    acc: Counter[str] = Counter()
    _accumulate(acc, data, records, spans)
    return {
        "schema": "sting_mes_summary/v1",
        "semantic_status": SEMANTIC_STATUS,
        "verified_layout": VERIFIED_LAYOUT,
        "mes_total_bytes": len(data),
        "text_rows_total": len(records),
        "non_sequential_id_files": 0,
        "header_flags_dist": _pack_dist(acc, "flags:", None),
        "control_code_line_counts": _pack_dist(acc, "control:", 20),
        "gap_lead_byte_dist": {str(k): v for k, v in _pack_dist(acc, "lead:", 40).items()},
        "gap_first2_dist": _pack_dist(acc, "first2:", 60),
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser(description="Read-only STING .mes.bin text/span survey")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--sdat", help="path to Script.sdat")
    group.add_argument("--mes", help="path to a single .mes.bin")
    args = ap.parse_args()

    if args.sdat:
        summary = summarize_sdat(args.sdat)
    else:
        summary = summarize_mes(Path(args.mes).read_bytes())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
