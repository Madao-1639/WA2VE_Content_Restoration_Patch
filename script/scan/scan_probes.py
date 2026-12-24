"""Cross-probe survey: WA2 PC EE chapters, WA2 PS3 DARs, and WA1 Steam STING PCK/SDAT."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.leafpak import KcapArchive
from tool.ps3dar import DarArchive, classify_dar_payload
from tool.stingpck import StingPckArchive


def probe_ee_scripts(ee_dir: Path) -> dict:
    with KcapArchive(ee_dir / "script.pak") as arc:
        txts = sorted(e.name for e in arc if e.name.lower().endswith(".txt"))
        groups = Counter()
        for n in txts:
            stem = Path(n).stem
            if stem and stem[0].isdigit():
                groups[stem[0] + "xxx"] += 1
            else:
                groups["named"] += 1

        # Inspect GFLAG.dat and LFScriptFunc*.fnc
        gflag_raw = arc.read_entry("GFLAG.dat")
        gflag_cnt, = struct.unpack_from("<I", gflag_raw, 0)
        fnc_raw = arc.read_entry("LFScriptFunc.fnc")
        fncex_raw = arc.read_entry("LFScriptFuncEx.fnc")
        vrb_raw = arc.read_entry("Global.vrb").decode("cp932", errors="replace")

        # Count comma-delimited entries in 1001.txt and 1002.txt as sanity sample
        s1002 = arc.read_entry("1002.txt").decode("cp932", errors="replace")
        return {
            "total_txt_scripts": len(txts),
            "chapter_groups": dict(sorted(groups.items())),
            "named_scripts": [n for n in txts if not n[0].isdigit()],
            "1xxx_range": [n for n in txts if n.startswith("1")][:5] + ["..."] + [n for n in txts if n.startswith("1")][-3:],
            "2xxx_range": [n for n in txts if n.startswith("2")][:5] + ["..."] + [n for n in txts if n.startswith("2")][-3:],
            "3xxx_range": [n for n in txts if n.startswith("3")][:5] + ["..."] + [n for n in txts if n.startswith("3")][-3:],
            "gflag_count_u32": gflag_cnt,
            "gflag_size": len(gflag_raw),
            "lfscriptfunc_size": len(fnc_raw),
            "lfscriptfuncex_size": len(fncex_raw),
            "global_vrb_lines": len(vrb_raw.splitlines()),
            "sample_1002_len_chars": len(s1002),
            "sample_1002_comma_fields": len(s1002.split(",")),
        }


def probe_ps3_dars(ps3_dir: Path) -> dict:
    usrdir = ps3_dir / "PS3_GAME" / "USRDIR"
    out: dict = {}
    with DarArchive(usrdir / "data.dar") as darc:
        compressed = sum(1 for e in darc if e.zsize > 0)
        uncompressed = len(darc) - compressed
        # Classify first 80 + evenly sampled 120 entries across archive
        sample_idxs = sorted(set(list(range(min(80, len(darc)))) + list(range(0, len(darc), max(1, len(darc) // 120)))))
        kinds = Counter()
        size_ok = 0
        size_mismatch = 0
        for idx in sample_idxs:
            ent = darc.entries[idx]
            data = darc.read_entry(ent)
            if len(data) == ent.size:
                size_ok += 1
            else:
                size_mismatch += 1
            kinds[classify_dar_payload(data)] += 1
        out["data.dar"] = {
            "total_entries": len(darc),
            "compressed": compressed,
            "uncompressed": uncompressed,
            "sampled": len(sample_idxs),
            "elzma_size_ok": size_ok,
            "elzma_size_mismatch": size_mismatch,
            "sampled_types": dict(kinds.most_common()),
        }

    with DarArchive(usrdir / "voice.dar") as varc:
        compressed = sum(1 for e in varc if e.zsize > 0)
        sample_types = Counter()
        for idx in range(0, min(len(varc), 5000), 250):
            sample_types[classify_dar_payload(varc.read_entry(idx))] += 1
        out["voice.dar"] = {
            "total_entries": len(varc),
            "compressed": compressed,
            "uncompressed": len(varc) - compressed,
            "sampled_types": dict(sample_types.most_common()),
        }
    return out


def probe_wa1_sting(wa1_dir: Path) -> dict:
    out: dict = {}
    targets = [
        ("Data/Game/ENG/Script.sdat", True),
        ("Data/Game/Voice.pck", False),
        ("Data/Game/BG.pck", False),
        ("Data/Game/MP/C.pck", False),
        ("Data/Game/ENG/Font.pck", False),
    ]
    for rel, inspect_mes in targets:
        p = wa1_dir / rel
        if not p.exists():
            continue
        with StingPckArchive(p) as arc:
            exts = Counter(Path(e.name).suffix.lower() for e in arc)
            info = {
                "section_name_len": arc.section_name_len,
                "big_endian": arc.big_endian,
                "count": len(arc),
                "extensions": dict(exts.most_common(10)),
                "sample_names": [e.name for e in arc.entries[:5]],
            }
            if inspect_mes and arc.entries:
                sample = arc.read_entry(arc.entries[0])
                # Look for UTF-8/ASCII strings inside first .mes.bin
                ascii_runs = []
                cur = bytearray()
                for b in sample:
                    if 32 <= b <= 126:
                        cur.append(b)
                    else:
                        if len(cur) >= 8:
                            ascii_runs.append(cur.decode("ascii"))
                        cur.clear()
                info["first_mes_name"] = arc.entries[0].name
                info["first_mes_size"] = len(sample)
                info["first_mes_header_hex"] = sample[:32].hex(" ")
                info["first_mes_ascii_runs"] = ascii_runs[:10]
            out[rel] = info
    return out


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Cross-probe EE, PS3 DAR, and WA1 STING formats")
    parser.add_argument("--ee-dir", default=os.environ.get("WA2_ORIG_DIR"))
    parser.add_argument("--ps3-dir", default=os.environ.get("WA2_PS3_DIR"))
    parser.add_argument("--wa1-dir", default=os.environ.get("WA1_STEAM_DIR"))
    parser.add_argument("--out", default=str(ROOT / "tmp" / "cross_probe_report.json"))
    args = parser.parse_args()

    report: dict = {}
    if args.ee_dir:
        report["wa2_pc_ee"] = probe_ee_scripts(Path(args.ee_dir))
    if args.ps3_dir:
        report["wa2_ps3"] = probe_ps3_dars(Path(args.ps3_dir))
    if args.wa1_dir:
        report["wa1_steam"] = probe_wa1_sting(Path(args.wa1_dir))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
