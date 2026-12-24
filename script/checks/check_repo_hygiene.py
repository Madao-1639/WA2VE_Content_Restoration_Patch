"""Repository hygiene acceptance gate (privacy & Python script rules).

Usage:
    python script/checks/check_repo_hygiene.py

Checks every Git-tracked text file for:
1. Zero local absolute paths (Windows drive paths, UNC paths, /Users/, /home/)
   and zero personal local path markers outside remote URLs.
2. Zero Python shebang lines (``#!``) in tracked ``.py`` files.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]

LOCAL_PATH_PATTERNS = [
    (re.compile(r"\b[A-Za-z]:\\"), "Windows backslash drive path"),
    (re.compile(r"\b[A-Za-z]:/(?!/)"), "Windows forward-slash drive path"),
    (re.compile(r"(?<!\\)\\\\[A-Za-z][A-Za-z0-9_.-]{1,}\\[A-Za-z0-9_.-]+"), "UNC network path"),
    (re.compile(r"(?i)(?:^|[^A-Za-z0-9_])/[Uu]sers/[A-Za-z0-9_.-]+"), "macOS/Unix Users path"),
    (re.compile(r"(?i)(?:^|[^A-Za-z0-9_])/home/[A-Za-z0-9_.-]+"), "Linux home path"),
    (re.compile(r"(?i)SteamLibrary"), "local SteamLibrary path"),
]

BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".tga",
    ".bmp",
    ".ico",
    ".ogg",
    ".wav",
    ".mp3",
    ".bin",
    ".pak",
    ".dar",
    ".elf",
    ".exe",
    ".dll",
    ".zip",
    ".7z",
}


def tracked_files() -> list[Path]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files"],
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return [ROOT / line.strip() for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        files: list[Path] = []
        for base in ("tool", "script", "resource", "doc", ".github"):
            target = ROOT / base
            if target.is_dir():
                files.extend(p for p in target.rglob("*") if p.is_file())
        for name in ("AGENTS.md", "README.md", "VERSION", ".gitignore"):
            p = ROOT / name
            if p.is_file():
                files.append(p)
        return sorted(files)


def iter_json_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for item in obj:
            yield from iter_json_strings(item)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from iter_json_strings(v)


def main() -> int:
    files = tracked_files()
    if not files:
        print("FAIL: no tracked files found", file=sys.stderr)
        return 1

    leaks: list[str] = []
    shebangs: list[str] = []
    checked = 0
    self_path = Path(__file__).resolve()

    for path in files:
        if not path.is_file() or path.suffix.lower() in BINARY_SUFFIXES:
            continue
        checked += 1
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if path.suffix.lower() == ".py" and text.startswith("#!"):
            shebangs.append(rel)
        # Skip pattern-definition lines inside this checker itself.
        if path.resolve() == self_path:
            continue
        if path.suffix.lower() == ".json":
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if parsed is not None:
                for val in iter_json_strings(parsed):
                    for pat, label in LOCAL_PATH_PATTERNS:
                        if pat.search(val):
                            leaks.append(f"{rel}: {label}: {val[:100]}")
                continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for pat, label in LOCAL_PATH_PATTERNS:
                if pat.search(line):
                    leaks.append(f"{rel}:{lineno}: {label}: {line.strip()[:100]}")

    if leaks or shebangs:
        for item in shebangs:
            print(f"FAIL [shebang]: {item}", file=sys.stderr)
        for item in leaks[:30]:
            print(f"FAIL [local-path]: {item}", file=sys.stderr)
        print(
            f"FAIL: {len(leaks)} local-path leak(s), {len(shebangs)} shebang(s) "
            f"across {checked} tracked files",
            file=sys.stderr,
        )
        return 1

    print(f"PASS: repo hygiene passed ({checked} tracked files, 0 leaks, 0 shebangs)")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
