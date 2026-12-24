"""Read-only reader for AQUAPLUS / STING PCK and SDAT container archives.

Supports three observed header generations:
- Legacy / PS3 / 2012 PC: 8-byte section name ("Filename", "Pack    "), BE or LE
- Mid Steam (Utawarerumono): 12-byte section name ("Filename    ", "Pack        "), LE
- Modern Steam (2023 WA1): 20-byte section name ("Filename            ", "Pack                "), LE
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct
from typing import BinaryIO, Iterator


@dataclass(frozen=True)
class PckEntry:
    index: int
    name: str
    offset: int
    size: int


class StingPckArchive:
    """Read-only parser for STING / AQUAPLUS Filename+Pack archives (.pck / .sdat)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fp: BinaryIO = self.path.open("rb")
        file_size = self.path.stat().st_size
        probe = self._fp.read(32)
        if not probe.startswith(b"Filename"):
            self._fp.close()
            raise ValueError(f"Not a STING Filename/Pack archive: {self.path}")

        # Detect section name field width: 8, 12, or 20 bytes (padded with spaces)
        name_len = 8
        while name_len < 24 and probe[name_len] == 0x20:
            name_len += 1
        if name_len not in (8, 12, 20):
            # Fallback: try standard widths
            if probe[8:20] == b" " * 12:
                name_len = 20
            elif probe[8:12] == b" " * 4:
                name_len = 12
            else:
                name_len = 8

        self.section_name_len = name_len
        self.header_size = name_len + 4

        le_len, = struct.unpack_from("<I", probe, name_len)
        be_len, = struct.unpack_from(">I", probe, name_len)
        if self.header_size < le_len <= file_size:
            self.big_endian = False
            sec1_len = le_len
        elif self.header_size < be_len <= file_size:
            self.big_endian = True
            sec1_len = be_len
        else:
            self._fp.close()
            raise ValueError(f"Cannot determine endianness/length for {self.path}")

        u32_fmt = ">I" if self.big_endian else "<I"

        # Read Filename section payload
        self._fp.seek(self.header_size)
        fn_data = self._fp.read(sec1_len - self.header_size)
        first_off, = struct.unpack_from(u32_fmt, fn_data, 0)
        if first_off == 0 or first_off % 4 != 0 or first_off > len(fn_data):
            self._fp.close()
            raise ValueError(f"Invalid filename offset table in {self.path}")
        count = first_off // 4
        names: list[str] = []
        for i in range(count):
            off, = struct.unpack_from(u32_fmt, fn_data, i * 4)
            end = fn_data.index(b"\x00", off)
            names.append(fn_data[off:end].decode("utf-8", errors="replace"))

        # Locate Pack section (aligned after sec1_len)
        pos = sec1_len
        align = 8 if name_len >= 12 else 4
        if pos % align != 0:
            pos += align - (pos % align)
        self._fp.seek(pos)
        # Some archives pad to 0x100 before Pack; scan ahead up to 0x200 bytes
        window = self._fp.read(0x200)
        rel = window.find(b"Pack")
        if rel < 0:
            self._fp.close()
            raise ValueError(f"Pack section not found in {self.path}")
        pack_pos = pos + rel

        self._fp.seek(pack_pos + name_len)
        pack_len, pcount = struct.unpack(u32_fmt + u32_fmt[1], self._fp.read(8))
        if pcount != count:
            # Trust min/warn via attribute if mismatch
            self.count_mismatch = (count, pcount)
        else:
            self.count_mismatch = None

        table_raw = self._fp.read(pcount * 8)
        self.entries: list[PckEntry] = []
        self._by_lower: dict[str, PckEntry] = {}
        for i in range(min(count, pcount)):
            e_off, e_len = struct.unpack_from(u32_fmt + u32_fmt[1], table_raw, i * 8)
            ent = PckEntry(index=i, name=names[i], offset=e_off, size=e_len)
            self.entries.append(ent)
            self._by_lower[ent.name.lower()] = ent

    def __enter__(self) -> "StingPckArchive":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._fp.closed:
            self._fp.close()

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[PckEntry]:
        return iter(self.entries)

    def read_entry(self, entry: PckEntry | str) -> bytes:
        ent = self._by_lower[entry.lower()] if isinstance(entry, str) else entry
        self._fp.seek(ent.offset)
        return self._fp.read(ent.size)
