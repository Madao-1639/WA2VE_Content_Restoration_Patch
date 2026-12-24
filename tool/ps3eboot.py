"""Read-only extractor for script/data members embedded in the WA2 PS3 EBOOT ELF.

The PS3 ``EBOOT.BIN`` SELF decrypts to a 64-bit big-endian PowerPC ELF.
Scripts and tables are embedded as ELZMA-compressed members described by a
Big-Endian 16-byte-per-entry resource table (reference base ``0x10765c``;
member offsets are file offsets plus ``0x10000``). Each member's decompressed
length is checked against the table's ``uncomp_size``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct

from tool.ps3dar import decompress_elzma


MAGIC_ELF = b"\x7fELF"
EBOOT_OFFSET = 0x10000
DEFAULT_INDEX_OFFSET = 0x10765C
ENTRY_SIZE = 16
NAME_SCAN_ANCHOR = b"1001_bnr\x00"


@dataclass(frozen=True)
class EbootMember:
    index: int
    name: str
    member_name: str
    name_offset: int
    data_offset: int
    uncomp_size: int
    block_size: int

    @property
    def name_file_offset(self) -> int:
        return self.name_offset - EBOOT_OFFSET

    @property
    def data_file_offset(self) -> int:
        return self.data_offset - EBOOT_OFFSET


def validate_elf(raw: bytes) -> None:
    if len(raw) < 0x40 or raw[:4] != MAGIC_ELF:
        raise ValueError("Input is not an ELF file (missing 7f 45 4c 46 magic)")
    if raw[4] != 2 or raw[5] != 2:
        raise ValueError(
            f"Expected 64-bit big-endian ELF, got class={raw[4]} data={raw[5]}"
        )
    machine = struct.unpack_from(">H", raw, 0x12)[0]
    if machine != 21:
        raise ValueError(f"Expected EM_PPC64 (21), got machine {machine}")


def _read_cstring(raw: bytes, offset: int, limit: int = 128) -> str:
    if offset < 0 or offset >= len(raw):
        raise ValueError(f"Name offset 0x{offset:x} outside ELF")
    end = raw.find(b"\x00", offset, min(len(raw), offset + limit))
    if end < 0:
        raise ValueError(f"Unterminated resource name at 0x{offset:x}")
    name_raw = raw[offset:end]
    if not name_raw or any(c < 0x20 or c >= 0x7F for c in name_raw):
        raise ValueError(f"Invalid resource name bytes at 0x{offset:x}")
    return name_raw.decode("ascii")


def _member_name(name: str) -> str:
    if "_" in name:
        base, ext = name.rsplit("_", 1)
        if base and ext:
            return f"{base}.{ext}"
    return name


def _parse_table(raw: bytes, index_offset: int) -> list[EbootMember]:
    if index_offset < 0 or index_offset + ENTRY_SIZE > len(raw):
        raise ValueError(f"Resource table offset 0x{index_offset:x} outside ELF")
    members: list[EbootMember] = []
    seen_names: set[str] = set()
    pos = index_offset
    while True:
        if pos + ENTRY_SIZE > len(raw):
            raise ValueError("Resource table has no zero terminator")
        name_offset, data_offset, uncomp_size, block_size = struct.unpack_from(
            ">4I", raw, pos
        )
        if name_offset == 0:
            break
        if name_offset < EBOOT_OFFSET:
            raise ValueError(f"Invalid name_offset 0x{name_offset:x} at 0x{pos:x}")
        name = _read_cstring(raw, name_offset - EBOOT_OFFSET)
        if name in seen_names:
            raise ValueError(f"Duplicate resource name {name!r} at 0x{pos:x}")
        if data_offset < EBOOT_OFFSET:
            raise ValueError(f"Invalid data_offset 0x{data_offset:x} for {name}")
        if uncomp_size <= 0 or block_size <= 0:
            raise ValueError(
                f"Invalid sizes for {name}: uncomp={uncomp_size} block={block_size}"
            )
        data_pos = data_offset - EBOOT_OFFSET
        if data_pos + block_size > len(raw):
            raise ValueError(
                f"Resource {name} payload [0x{data_pos:x}, 0x{data_pos + block_size:x})"
                " exceeds ELF size"
            )
        seen_names.add(name)
        members.append(
            EbootMember(
                index=len(members),
                name=name,
                member_name=_member_name(name),
                name_offset=name_offset,
                data_offset=data_offset,
                uncomp_size=uncomp_size,
                block_size=block_size,
            )
        )
        pos += ENTRY_SIZE
    if not members:
        raise ValueError(f"No resource entries at 0x{index_offset:x}")
    return members


def _parse_single_entry(raw: bytes, pos: int) -> tuple[str, int, int, int, int] | None:
    if pos < 0 or pos + ENTRY_SIZE > len(raw):
        return None
    name_offset, data_offset, uncomp_size, block_size = struct.unpack_from(
        ">4I", raw, pos
    )
    if name_offset < EBOOT_OFFSET or data_offset < EBOOT_OFFSET:
        return None
    if uncomp_size <= 0 or block_size <= 0:
        return None
    data_pos = data_offset - EBOOT_OFFSET
    if data_pos + block_size > len(raw):
        return None
    try:
        name = _read_cstring(raw, name_offset - EBOOT_OFFSET)
    except ValueError:
        return None
    if "_" not in name:
        return None
    return name, name_offset, data_offset, uncomp_size, block_size


def _rewind_table_start(raw: bytes, pos: int, seen_names: set[str]) -> int:
    """Walk backwards by ENTRY_SIZE while preceding records are valid entries.

    Prevents silently truncating the head of the resource table when a
    preferred offset (e.g. v1.01's 0x10765c) lands inside another build's
    table (such as v1.00, where the table starts earlier by a multiple of 16).
    """
    names = set(seen_names)
    while pos >= ENTRY_SIZE:
        prev = pos - ENTRY_SIZE
        parsed = _parse_single_entry(raw, prev)
        if parsed is None:
            break
        name = parsed[0]
        if name in names:
            break
        names.add(name)
        pos = prev
    return pos


def locate_resource_table(
    raw: bytes, preferred_offset: int = DEFAULT_INDEX_OFFSET
) -> tuple[int, list[EbootMember]]:
    """Locate and validate the complete EBOOT resource table from entry 0.

    Tries ``preferred_offset`` first (rewinding to the true table head if it
    lands mid-table), then scans for the ``1001_bnr`` name pointer and rewinds
    to the true table head so all retail/patched EBOOT revisions return the
    full entry list without dropping leading members.
    """
    try:
        tail_members = _parse_table(raw, preferred_offset)
        if len(tail_members) >= 10:
            head = _rewind_table_start(
                raw, preferred_offset, {m.name for m in tail_members}
            )
            members = _parse_table(raw, head)
            if any(m.name == "1001_bnr" for m in members):
                return head, members
    except ValueError:
        pass

    start = 0
    while True:
        anchor = raw.find(NAME_SCAN_ANCHOR, start)
        if anchor < 0:
            break
        name_offset = anchor + EBOOT_OFFSET
        needle = struct.pack(">I", name_offset)
        ptr_pos = raw.find(needle)
        while ptr_pos >= 0:
            try:
                tail_members = _parse_table(raw, ptr_pos)
                if len(tail_members) >= 10 and tail_members[0].name == "1001_bnr":
                    head = _rewind_table_start(
                        raw, ptr_pos, {m.name for m in tail_members}
                    )
                    members = _parse_table(raw, head)
                    return head, members
            except ValueError:
                pass
            ptr_pos = raw.find(needle, ptr_pos + 1)
        start = anchor + 1
    raise ValueError("Could not locate a valid EBOOT resource table")


def read_eboot_member(raw: bytes, member: EbootMember) -> bytes:
    offset = member.data_file_offset
    blob = raw[offset : offset + member.block_size]
    out = decompress_elzma(blob, expected_size=member.uncomp_size)
    if len(out) != member.uncomp_size:
        raise ValueError(
            f"ELZMA size mismatch for {member.member_name}: "
            f"got {len(out)}, expected {member.uncomp_size}"
        )
    return out


def extract_all_members(elf_path: str | Path) -> list[tuple[EbootMember, bytes]]:
    raw = Path(elf_path).read_bytes()
    validate_elf(raw)
    _index_offset, members = locate_resource_table(raw)
    return [(member, read_eboot_member(raw, member)) for member in members]
