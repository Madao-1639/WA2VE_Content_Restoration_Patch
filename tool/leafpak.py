"""Read-only readers for Leaf / AQUAPLUS PC archive formats (KCAP and LAC0)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct
from typing import BinaryIO, Iterator


MAGIC_KCAP = b"KCAP"
MAGIC_LAC0 = b"LAC\x00"


@dataclass(frozen=True)
class KcapEntry:
    index: int
    is_packed: bool
    name: str
    crc: int
    unpacked_size: int
    offset: int
    size: int


@dataclass(frozen=True)
class LacEntry:
    index: int
    name: str
    is_packed: bool
    size: int
    offset: int


def decompress_lzss(data: bytes, unpacked_size: int) -> bytes:
    """Decompress Leaf KCAP/LAC LZSS stream (4 KiB ring buffer, init 0x20, pos 0xFEE)."""
    ring = bytearray([0x20] * 0x1000)
    out = bytearray()
    ring_w = 0xFEE
    pos = 0
    end = len(data)
    append = out.append

    while pos < end and len(out) < unpacked_size:
        flags = data[pos]
        pos += 1
        for _ in range(8):
            if pos >= end or len(out) >= unpacked_size:
                break
            if flags & 1:
                b = data[pos]
                pos += 1
                ring[ring_w & 0xFFF] = b
                ring_w += 1
                append(b)
            else:
                if pos + 1 >= end:
                    break
                b1 = data[pos]
                b2 = data[pos + 1]
                pos += 2
                ring_r = b1 | ((b2 & 0xF0) << 4)
                count = (b2 & 0x0F) + 3
                wr = ring_w & 0xFFF
                rr = ring_r & 0xFFF
                dist = (wr - rr) & 0xFFF
                if (
                    dist >= count
                    and rr + count <= 0x1000
                    and wr + count <= 0x1000
                    and len(out) + count <= unpacked_size
                ):
                    seq = ring[rr : rr + count]
                    out.extend(seq)
                    ring[wr : wr + count] = seq
                    ring_w += count
                else:
                    for _ in range(count):
                        if len(out) >= unpacked_size:
                            break
                        b = ring[ring_r & 0xFFF]
                        ring_r += 1
                        ring[ring_w & 0xFFF] = b
                        ring_w += 1
                        append(b)
            flags >>= 1

    return bytes(out)


class KcapArchive:
    """Reader for Leaf KCAP v2 archives (16B header + 44B entries)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fp: BinaryIO = self.path.open("rb")
        header = self._fp.read(16)
        if len(header) != 16 or header[:4] != MAGIC_KCAP:
            self._fp.close()
            raise ValueError(f"Not a KCAP archive: {self.path}")
        self.meta_u32_1, self.meta_u32_2, count = struct.unpack_from("<III", header, 4)
        self.entries: list[KcapEntry] = []
        self._by_lower: dict[str, KcapEntry] = {}

        raw_index = self._fp.read(count * 44)
        if len(raw_index) != count * 44:
            self._fp.close()
            raise ValueError(f"Truncated KCAP index in {self.path}")

        for i in range(count):
            base = i * 44
            is_packed_i, = struct.unpack_from("<I", raw_index, base)
            name_raw = raw_index[base + 4 : base + 28].split(b"\x00", 1)[0]
            name = name_raw.decode("cp932", errors="replace")
            crc, unpacked_size, offset, size = struct.unpack_from("<IIII", raw_index, base + 28)
            entry = KcapEntry(
                index=i,
                is_packed=bool(is_packed_i),
                name=name,
                crc=crc,
                unpacked_size=unpacked_size,
                offset=offset,
                size=size,
            )
            self.entries.append(entry)
            self._by_lower[name.lower()] = entry

    def __enter__(self) -> "KcapArchive":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._fp.closed:
            self._fp.close()

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[KcapEntry]:
        return iter(self.entries)

    def get(self, name: str) -> KcapEntry | None:
        return self._by_lower.get(name.lower())

    def read_entry(self, entry: KcapEntry | str) -> bytes:
        ent = self._by_lower[entry.lower()] if isinstance(entry, str) else entry
        if ent.size == 0:
            return b""
        self._fp.seek(ent.offset)
        raw = self._fp.read(ent.size)
        if not ent.is_packed:
            return raw
        if len(raw) < 8:
            raise ValueError(f"Truncated packed KCAP entry {ent.name} in {self.path}")
        packed_len, unpacked_len = struct.unpack_from("<II", raw, 0)
        # Official Leaf packers store total entry size (including 8B header);
        # some fan-patch packers (e.g. ck-gal.pak) store payload size (ent.size - 8).
        # The game executable itself ignores packed_len and feeds (ent.size - 8).
        if packed_len not in (ent.size, ent.size - 8):
            raise ValueError(
                f"KCAP packed_len mismatch for {ent.name}: header={packed_len} index={ent.size}"
            )
        out = decompress_lzss(raw[8:], unpacked_len)
        if len(out) != unpacked_len:
            raise ValueError(
                f"KCAP unpacked size mismatch for {ent.name}: got={len(out)} expected={unpacked_len}"
            )
        return out


class LacArchive:
    """Reader for Leaf LAC0 archives (8B header + 40B entries, XOR 0xFF CP932 names)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fp: BinaryIO = self.path.open("rb")
        header = self._fp.read(8)
        if len(header) != 8 or header[:4] != MAGIC_LAC0:
            self._fp.close()
            raise ValueError(f"Not a LAC0 archive: {self.path}")
        count, = struct.unpack_from("<I", header, 4)
        self.entries: list[LacEntry] = []
        self._by_lower: dict[str, LacEntry] = {}

        raw_index = self._fp.read(count * 40)
        if len(raw_index) != count * 40:
            self._fp.close()
            raise ValueError(f"Truncated LAC0 index in {self.path}")

        for i in range(count):
            base = i * 40
            name_field = raw_index[base : base + 32]
            decoded_bytes = bytearray()
            for b in name_field[:31]:
                if b == 0:
                    break
                decoded_bytes.append(b ^ 0xFF)
            name = decoded_bytes.decode("cp932", errors="replace")
            is_packed = name_field[31] != 0
            size, offset = struct.unpack_from("<II", raw_index, base + 32)
            entry = LacEntry(
                index=i,
                name=name,
                is_packed=is_packed,
                size=size,
                offset=offset,
            )
            self.entries.append(entry)
            self._by_lower[name.lower()] = entry

    def __enter__(self) -> "LacArchive":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._fp.closed:
            self._fp.close()

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[LacEntry]:
        return iter(self.entries)

    def get(self, name: str) -> LacEntry | None:
        return self._by_lower.get(name.lower())

    def read_entry(self, entry: LacEntry | str) -> bytes:
        ent = self._by_lower[entry.lower()] if isinstance(entry, str) else entry
        if ent.size == 0:
            return b""
        self._fp.seek(ent.offset)
        raw = self._fp.read(ent.size)
        if not ent.is_packed:
            return raw
        if len(raw) <= 4:
            return raw
        first_u32, = struct.unpack_from("<I", raw, 0)
        pos = 4 if first_u32 == ent.size else 0
        unpacked_len, = struct.unpack_from("<I", raw, pos)
        pos += 4
        return decompress_lzss(raw[pos:], unpacked_len)
