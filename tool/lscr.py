"""Read-only parsers for Leaf WA2 script formats (LSCR, fnc, txt, GFLAG, Global.vrb).

All parsers are pure Python standard library and operate on already-decompressed
member bytes (see ``tool.leafpak.KcapArchive.read_entry``).
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Iterable


MAGIC_LSCR = b"LSCR"
FNC_HEADER_SIZE = 4
FNC_RECORD_SIZE = 120
ARG_TYPE_NAMES = {
    3: "int",
    4: "float",
    5: "string",
    6: "any",
    7: "index",
}
NO_DEFAULT = 0x80000000
CONTROL_LENGTHS = {
    0: 2,
    1: 2,
    2: 4,
    3: 3,
    4: 2,
    5: 6,
    6: 3,
    8: 2,
    10: 2,
    12: 3,
    13: 2,
    14: 2,
    15: 2,
    16: 2,
}


def _u32_list(raw: bytes, offset: int, count: int, endian: str) -> tuple[int, ...]:
    if count <= 0:
        return ()
    return struct.unpack_from(f"{endian}{count}I", raw, offset)


@dataclass(frozen=True)
class FncEntry:
    """One function signature from ``LFScriptFunc*.fnc``."""

    func_id: int
    name: str
    argc: int
    arg_types: tuple[int, ...]
    return_type: int
    flags: int
    defaults: tuple[int | float | None, ...]
    defaults_raw: tuple[int, ...]

    @property
    def yielding(self) -> bool:
        return bool(self.flags & 0x100)

    def arg_type_names(self) -> tuple[str, ...]:
        return tuple(ARG_TYPE_NAMES.get(t, f"type{t}") for t in self.arg_types)


def _decode_fnc_default(raw_bits: int, arg_type: int) -> int | float | None:
    if raw_bits == NO_DEFAULT:
        return None
    if arg_type == 4:
        return struct.unpack("<f", struct.pack("<I", raw_bits))[0]
    return raw_bits - 0x100000000 if raw_bits >= 0x80000000 else raw_bits


def parse_fnc(raw: bytes) -> list[FncEntry]:
    """Parse a Leaf ``*.fnc`` function table.

    Measured PC layout: a u32 first-function id, followed by 120-byte records
    ``name[32], u32 flags, u32 return_type, u8 arg_types[16], i32 defaults[16]``
    and ``argc`` trailing ``0x2C`` bytes. In ``flags`` the low byte is the
    argument count and bit ``0x100`` is the yielding (blocking) marker.
    """
    if len(raw) < FNC_HEADER_SIZE:
        raise ValueError("Truncated fnc header")
    base_id = struct.unpack_from("<I", raw, 0)[0]
    entries: list[FncEntry] = []
    offset = FNC_HEADER_SIZE
    while offset < len(raw):
        end = offset + FNC_RECORD_SIZE
        if end > len(raw):
            raise ValueError(f"Truncated fnc record at 0x{offset:x}")
        name_raw = raw[offset : offset + 32].split(b"\x00", 1)[0]
        name = name_raw.decode("cp932")
        flags, return_type = struct.unpack_from("<II", raw, offset + 32)
        argc = flags & 0xFF
        if argc > 16:
            raise ValueError(f"Invalid fnc argc {argc} at 0x{offset:x}")
        arg_types = tuple(raw[offset + 40 : offset + 40 + argc])
        defaults_raw = struct.unpack_from("<16I", raw, offset + 56)
        defaults = tuple(
            _decode_fnc_default(defaults_raw[i], arg_types[i]) for i in range(argc)
        )
        trailing = raw[end : end + argc]
        if len(trailing) != argc or trailing != b"," * argc:
            raise ValueError(
                f"Unexpected fnc record separator for {name!r} at 0x{offset:x}"
            )
        entries.append(
            FncEntry(
                func_id=base_id + len(entries),
                name=name,
                argc=argc,
                arg_types=arg_types,
                return_type=return_type,
                flags=flags,
                defaults=defaults,
                defaults_raw=defaults_raw,
            )
        )
        offset = end + argc
    return entries


def parse_script_txt(raw: bytes, encoding: str = "cp932") -> list[str]:
    """Split a Leaf ``*.txt`` comma-separated string table.

    The file starts and ends with ASCII comma ``0x2C``; splitting on that
    byte yields the exact index space addressed by LSCR ``(3, X)`` tokens,
    including the leading and trailing empty fields. Shift-JIS/CP932 trail
    bytes are always >= 0x40, so a raw byte comma can never be part of a
    double-byte character. No quoting or escaping is used.
    """
    return [field.decode(encoding) for field in raw.split(b",")]


@dataclass(frozen=True)
class LscrLabel:
    label_id: int
    offset: int


@dataclass(frozen=True)
class LscrToken:
    """One decoded LSCR word-level instruction/token."""

    index: int
    offset: int
    kind: str
    tag: int
    sub: int | None
    value: int | float | None
    operands: tuple[int, ...]
    words: tuple[int, ...]

    @property
    def length(self) -> int:
        return len(self.words)


@dataclass(frozen=True)
class LscrProgram:
    """Decoded ``*.bnr`` program in linear bytecode order."""

    magic: bytes
    endian: str
    header_size: int
    label_count: int
    labels: tuple[LscrLabel, ...]
    code_offset: int
    padding: bytes
    tokens: tuple[LscrToken, ...]
    word_count: int
    file_size: int

    @property
    def label_map(self) -> dict[int, int]:
        return {label.label_id: label.offset for label in self.labels}

    @property
    def token_offsets(self) -> set[int]:
        return {token.offset for token in self.tokens}

    @property
    def text_ref_tokens(self) -> list[LscrToken]:
        return [t for t in self.tokens if t.kind == "text_ref"]

    @property
    def call_tokens(self) -> list[LscrToken]:
        return [t for t in self.tokens if t.kind == "call"]

    @property
    def instruction_count(self) -> int:
        return len(self.tokens)


def _control_word_length(words: tuple[int, ...], pos: int) -> tuple[int, int, tuple[int, ...]]:
    """Return (sub, word_length, words) for the control token at word pos."""
    if pos + 1 >= len(words):
        raise ValueError(f"Truncated control token at word {pos}")
    sub = words[pos + 1]
    if sub == 7:
        if pos + 2 >= len(words):
            raise ValueError(f"Truncated switch token at word {pos}")
        switch_n = words[pos + 2]
        length = 4 + 2 * switch_n
    else:
        length = CONTROL_LENGTHS.get(sub)
        if length is None:
            raise ValueError(f"Unknown control sub-opcode {sub} at word {pos}")
    if pos + length > len(words):
        raise ValueError(f"Truncated control token sub={sub} at word {pos}")
    return sub, length, tuple(words[pos : pos + length])


def parse_lscr(raw: bytes, endian: str = "<") -> LscrProgram:
    """Parse a Leaf ``LSCR`` (``*.bnr``) file linearly.

    ``endian`` is the byte order for header fields and bytecode words; PC EE
    scripts use little-endian (``"<"``). Magic bytes stay ``b"LSCR"`` in both
    byte orders. Every code word from ``header_size + 8`` to EOF must decode
    as a known token; any unknown tag/control-sub/truncation raises ValueError.
    """
    if endian not in ("<", ">"):
        raise ValueError(f"Unsupported endianness: {endian!r}")
    if len(raw) < 20:
        raise ValueError("Truncated LSCR header")
    if raw[:4] != MAGIC_LSCR:
        raise ValueError(f"Not an LSCR file: magic={raw[:4]!r}")
    if len(raw) % 4 != 0:
        raise ValueError(f"LSCR size {len(raw)} is not 4-byte aligned")

    header_size, label_count, _unknown = struct.unpack_from(f"{endian}III", raw, 4)
    expected_header = 12 + 8 * label_count
    if header_size != expected_header:
        raise ValueError(
            f"LSCR header_size {header_size} != 12 + 8*{label_count} ({expected_header})"
        )
    if header_size + 8 > len(raw):
        raise ValueError("LSCR header exceeds file size")

    labels: list[LscrLabel] = []
    for i in range(label_count):
        label_id, label_offset = struct.unpack_from(
            f"{endian}II", raw, 12 + i * 8
        )
        labels.append(LscrLabel(label_id=label_id, offset=label_offset))

    code_offset = header_size + 8
    padding = raw[header_size:code_offset]
    words = _u32_list(raw, code_offset, (len(raw) - code_offset) // 4, endian)

    tokens: list[LscrToken] = []
    pos = 0
    while pos < len(words):
        tag = words[pos]
        if tag == 0:
            sub, length, token_words = _control_word_length(words, pos)
            token = LscrToken(
                index=len(tokens),
                offset=code_offset + pos * 4,
                kind="control",
                tag=0,
                sub=sub,
                value=sub,
                operands=token_words[2:],
                words=token_words,
            )
        elif tag == 5:
            if pos + 2 >= len(words):
                raise ValueError(f"Truncated push token at word {pos}")
            subtype = words[pos + 1]
            if subtype == 3:
                value: int | float = words[pos + 2]
                value = value - 0x100000000 if value >= 0x80000000 else value
                kind = "push_int"
            elif subtype == 4:
                value = struct.unpack("<f", struct.pack("<I", words[pos + 2]))[0]
                kind = "push_float"
            else:
                raise ValueError(
                    f"Unknown push subtype {subtype} at word {pos} (0x{code_offset + pos * 4:x})"
                )
            token_words = (tag, subtype, words[pos + 2])
            token = LscrToken(
                index=len(tokens),
                offset=code_offset + pos * 4,
                kind=kind,
                tag=5,
                sub=subtype,
                value=value,
                operands=(words[pos + 2],),
                words=token_words,
            )
            pos += 3
            tokens.append(token)
            continue
        elif tag in (1, 2, 3, 4, 6):
            if pos + 1 >= len(words):
                raise ValueError(f"Truncated tag-{tag} token at word {pos}")
            kind = {
                1: "global_ref",
                2: "local_array_ref",
                3: "text_ref",
                4: "call",
                6: "operator",
            }[tag]
            operand = words[pos + 1]
            token_words = (tag, operand)
            sub = operand if tag == 6 else None
            token = LscrToken(
                index=len(tokens),
                offset=code_offset + pos * 4,
                kind=kind,
                tag=tag,
                sub=sub,
                value=operand,
                operands=(operand,),
                words=token_words,
            )
            pos += 2
            tokens.append(token)
            continue
        else:
            raise ValueError(
                f"Unknown token tag {tag} at word {pos} (0x{code_offset + pos * 4:x})"
            )
        pos += len(token_words)
        tokens.append(token)

    if pos != len(words):
        raise ValueError(f"LSCR token stream ended at {pos}, expected {len(words)}")

    # Validate labels and control-flow targets: every non-zero target must land
    # on an actual token boundary (absolute byte offset from file start).
    valid_offsets = {token.offset for token in tokens}
    for label in labels:
        if label.offset not in valid_offsets:
            raise ValueError(
                f"LSCR label {label.label_id} target 0x{label.offset:x} is not a token boundary"
            )
    for token in tokens:
        if token.kind != "control":
            continue
        sub = token.sub
        operands = token.operands
        targets: list[int] = []
        if sub == 2:
            if operands[0] != 0:
                targets.append(operands[0])
            targets.append(operands[1])
        elif sub in (3, 6, 12):
            if operands[0] != 0:
                targets.append(operands[0])
        elif sub == 5:
            targets.extend(operands)
        elif sub == 7:
            switch_n = operands[0]
            payload = operands[1:]
            if len(payload) != 2 * switch_n + 1:
                raise ValueError(
                    f"Malformed switch at 0x{token.offset:x}: n={switch_n}, payload={len(payload)}"
                )
            targets.extend(payload[i] for i in range(0, 2 * switch_n, 2))
            targets.append(payload[2 * switch_n])
        for target in targets:
            if target not in valid_offsets:
                raise ValueError(
                    f"LSCR control sub={sub} at 0x{token.offset:x} target 0x{target:x} "
                    "is not a token boundary"
                )

    return LscrProgram(
        magic=raw[:4],
        endian=endian,
        header_size=header_size,
        label_count=label_count,
        labels=tuple(labels),
        code_offset=code_offset,
        padding=padding,
        tokens=tuple(tokens),
        word_count=len(words),
        file_size=len(raw),
    )


@dataclass(frozen=True)
class GflagEntry:
    index: int
    name: str


def parse_gflag(raw: bytes) -> list[GflagEntry]:
    """Parse ``GFLAG.dat``: u32 count + count × {u32 index, name[256]}."""
    if len(raw) < 4:
        raise ValueError("Truncated GFLAG header")
    count = struct.unpack_from("<I", raw, 0)[0]
    expected = 4 + count * 260
    if len(raw) != expected:
        raise ValueError(f"GFLAG size {len(raw)} != {expected} for count={count}")
    entries: list[GflagEntry] = []
    for i in range(count):
        base = 4 + i * 260
        index = struct.unpack_from("<I", raw, base)[0]
        name_raw = raw[base + 4 : base + 260].split(b"\x00", 1)[0]
        entries.append(GflagEntry(index=index, name=name_raw.decode("cp932")))
    return entries


@dataclass(frozen=True)
class GlobalVar:
    var_type: int
    name: str
    init: int


def parse_global_vrb(raw: bytes, encoding: str = "cp932") -> list[GlobalVar]:
    """Parse ``Global.vrb``: text CSV rows ``type,name,init`` (CRLF)."""
    text = raw.decode(encoding)
    entries: list[GlobalVar] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        fields = line.split(",")
        if len(fields) < 3:
            raise ValueError(f"Invalid Global.vrb row {line_no}: {line!r}")
        entries.append(
            GlobalVar(
                var_type=int(fields[0].strip()),
                name=fields[1].strip(),
                init=int(fields[2].strip()),
            )
        )
    return entries


def iter_statements(tokens: Iterable[LscrToken]) -> Iterable[list[LscrToken]]:
    """Yield statement token lists ending at operator ``(6,30)``.

    Trailing control tokens without a final ``(6,30)`` (e.g. the end-of-script
    ``(0,1)`` marker) are yielded as a final partial statement.
    """
    current: list[LscrToken] = []
    for token in tokens:
        current.append(token)
        if token.kind == "operator" and token.value == 30:
            yield current
            current = []
    if current:
        yield current
