"""WA2 custom glyph-code text decoding helpers.

The PC CK-GAL and PS3 Chinese patch archives store translated text as
two-byte glyph codes (byte >= 0x81) mixed with single-byte ASCII.
This module is pure standard library and contains no machine-local paths.
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from typing import Iterable, Iterator, Mapping


TOKEN_HIGH_BYTE = 0x81

# Deterministic single-character orthography variants observed between the
# PC CK-GAL translation (which mixed JP/TC/SC forms) and the PS3 Chinese patch.
CJK_VARIANT_FOLD: dict[str, str] = {
    "穂": "穗",
    "円": "元",
    "宮": "宫",
    "診": "诊",
    "鱈": "鳕",
    "梱": "捆",
    "曽": "曾",
    "馬": "马",
    "緒": "绪",
    "瀬": "濑",
    "輩": "辈",
    "沢": "泽",
    "別": "别",
    "時": "时",
    "対": "对",
    "長": "长",
    "話": "话",
    "鈴": "铃",
    "確": "确",
    "東": "东",
    "飯": "饭",
    "結": "结",
    "純": "纯",
    "圧": "压",
    "間": "间",
    "節": "节",
    "―": "－",
    "─": "－",
    "—": "－",
    "%": "％",
}

_VARIANT_TRANS = str.maketrans(CJK_VARIANT_FOLD)


def fold_cjk_variants(text: str) -> str:
    """Fold known single-character JP/TC/SC orthography variants."""
    return text.translate(_VARIANT_TRANS)


def iter_custom_tokens(raw: bytes) -> Iterator[int]:
    """Yield glyph tokens from raw custom-encoded bytes.

    A byte >= 0x81 starts a two-byte token ``(b1 << 8) | b2``.  A byte
    below 0x81 is yielded as its single-byte ASCII value.  A dangling
    high byte at end of input is yielded unchanged so callers can record
    it as an unmapped token instead of raising.
    """
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b >= TOKEN_HIGH_BYTE:
            if i + 1 < n:
                yield (b << 8) | raw[i + 1]
                i += 2
            else:
                yield b
                i += 1
        else:
            yield b
            i += 1


def tokenize_custom(raw: bytes) -> list[int]:
    """Return the token list for ``raw`` (same rules as iter_custom_tokens)."""
    out: list[int] = []
    append = out.append
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b >= TOKEN_HIGH_BYTE:
            if i + 1 < n:
                append((b << 8) | raw[i + 1])
                i += 2
            else:
                append(b)
                i += 1
        else:
            append(b)
            i += 1
    return out


def load_glyph_table(path: str | Path) -> dict[int, str]:
    """Load a glyph table JSON produced by solve_glyph_tables.py.

    Expected schema: ``{"codes": {"8175": "「", ...}, ...}``.  A plain
    mapping of hex code -> character is also accepted.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("codes"), dict):
        raw_codes = data["codes"]
    elif isinstance(data, dict):
        raw_codes = data
    else:
        raise ValueError("glyph table JSON must be an object")
    table: dict[int, str] = {}
    for key, value in raw_codes.items():
        if not isinstance(value, str):
            continue
        try:
            code = int(str(key), 16)
        except ValueError:
            continue
        if 0 <= code <= 0xFFFF and value:
            table[code] = value
    return table


def format_unknown_token(code: int, tag: str = "UNK") -> str:
    """Format an unmapped token as an explicit placeholder."""
    return f"[{tag}:{code:04x}]"


def decode_tokens(
    tokens: Iterable[int],
    table: Mapping[int, str],
    tag: str = "UNK",
) -> tuple[str, Counter[int]]:
    """Decode a token stream with ``table`` and count unmapped codes."""
    chars: list[str] = []
    unknown: Counter[int] = Counter()
    for token in tokens:
        if token < TOKEN_HIGH_BYTE:
            chars.append(chr(token))
            continue
        ch = table.get(token)
        if ch is None:
            unknown[token] += 1
            chars.append(format_unknown_token(token, tag))
        else:
            chars.append(ch)
    return "".join(chars), unknown


def decode_custom_bytes(
    raw: bytes,
    table: Mapping[int, str],
    tag: str = "UNK",
) -> tuple[str, Counter[int]]:
    """Safely decode custom-encoded bytes.

    Returns ``(text, unknown_counter)``.  Unmapped two-byte codes become
    explicit ``[tag:xxxx]`` placeholders and are counted by code.
    """
    return decode_tokens(iter_custom_tokens(raw), table, tag=tag)
