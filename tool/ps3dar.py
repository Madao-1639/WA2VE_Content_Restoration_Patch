"""Read-only reader for WA2 PS3 DAR archives (data.dar / voice.dar) and chunked ELZMA streams."""

from __future__ import annotations

from dataclasses import dataclass
import lzma
from pathlib import Path
import struct
from typing import BinaryIO, Iterator


MAGIC_DAR = 0x00000DAC
ELZMA_BLOCK_SIZE = 0x10000


@dataclass(frozen=True)
class DarEntry:
    index: int
    size: int
    zsize: int
    offset: int


def decompress_elzma(buf: bytes, expected_size: int = 0) -> bytes:
    """Decompress WA2 PS3 64 KiB block-chunked raw LZMA stream using stdlib lzma."""
    out = bytearray()
    pos = 0
    total = len(buf)

    while pos + 16 <= total:
        block_uncomp, block_comp = struct.unpack_from("<II", buf, pos)
        if block_uncomp == 0 and block_comp == 0:
            break
        props = buf[pos + 8 : pos + 13]
        if len(props) != 5:
            break
        lc_lp_pb = props[0]
        lc = lc_lp_pb % 9
        rem = lc_lp_pb // 9
        lp = rem % 5
        pb = rem // 5
        dict_size, = struct.unpack_from("<I", props, 1)
        payload = buf[pos + 16 : pos + 16 + block_comp]
        # WA2 ELZMA headers declare a fixed 16 KiB dictionary while the
        # encoder may emit matches reaching the whole 64 KiB block; use at
        # least block_uncomp so pure stdlib lzma accepts every valid block.
        decomp = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[{
                "id": lzma.FILTER_LZMA1,
                "lc": lc,
                "lp": lp,
                "pb": pb,
                "dict_size": max(dict_size, block_uncomp, 4096),
            }],
        )
        chunk = decomp.decompress(payload, max_length=block_uncomp)
        out.extend(chunk)
        step = ((block_comp + 0x1F) // 0x10) * 0x10
        pos += step
        if expected_size > 0 and len(out) >= expected_size:
            break

    if expected_size > 0:
        return bytes(out[:expected_size])
    return bytes(out)


def classify_dar_payload(data: bytes) -> str:
    """Classify decompressed/raw WA2 PS3 DAR payload by magic header."""
    if len(data) < 16:
        return "small"
    m1, m2, m3, m4 = struct.unpack_from("<IIII", data, 0)
    if data[:4] == b"RIFF":
        return "riff_at3"
    if data[:4] == b"LSCR":
        return "lscr"
    if m1 == 0x67452301:
        return "eg"
    if m1 == 0xFF010102:
        return "gtf"
    if m1 == 0x53414E49:  # "INAS"
        return "inas"
    if m1 > 0 and m2 == 0 and m3 == 0 and m4 == 0:
        return "pkgdds"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"\x89PNG":
        return "png"
    return f"other_{data[:4].hex()}"


class DarArchive:
    """Reader for WA2 PS3 data.dar / voice.dar (16B header + 32B entry table)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fp: BinaryIO = self.path.open("rb")
        header = self._fp.read(16)
        if len(header) != 16:
            self._fp.close()
            raise ValueError(f"Truncated DAR header: {self.path}")
        magic, part, count, reserved = struct.unpack("<IIII", header)
        if magic != MAGIC_DAR:
            self._fp.close()
            raise ValueError(f"Not a WA2 PS3 DAR archive (magic={magic:#x}): {self.path}")
        self.part = part
        self.reserved = reserved

        raw_index = self._fp.read(count * 32)
        if len(raw_index) != count * 32:
            self._fp.close()
            raise ValueError(f"Truncated DAR index in {self.path}")

        self.entries: list[DarEntry] = []
        for i in range(count):
            size, zsize, offset = struct.unpack_from("<IIQ", raw_index, i * 32)
            self.entries.append(DarEntry(index=i, size=size, zsize=zsize, offset=offset))

    def __enter__(self) -> "DarArchive":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self._fp.closed:
            self._fp.close()

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[DarEntry]:
        return iter(self.entries)

    def read_raw(self, entry: DarEntry | int) -> bytes:
        ent = self.entries[entry] if isinstance(entry, int) else entry
        read_len = ent.zsize if ent.zsize > 0 else ent.size
        self._fp.seek(ent.offset)
        return self._fp.read(read_len)

    def read_entry(self, entry: DarEntry | int) -> bytes:
        ent = self.entries[entry] if isinstance(entry, int) else entry
        raw = self.read_raw(ent)
        if ent.zsize == 0:
            return raw
        return decompress_elzma(raw, expected_size=ent.size)
