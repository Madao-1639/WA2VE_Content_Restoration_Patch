"""Read-only survey of WA2 PC EE / EE_SP archives (scripts, Chinese patch, voices)."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tool.leafpak import KcapArchive, LacArchive


def summarize_kcap(pak_path: Path) -> dict:
    with KcapArchive(pak_path) as arc:
        ext_counts = Counter(Path(e.name).suffix.lower() for e in arc)
        packed_count = sum(1 for e in arc if e.is_packed)
        samples: dict[str, list[dict]] = {}
        for ext in sorted(ext_counts):
            picked = [e for e in arc if Path(e.name).suffix.lower() == ext][:3]
            samples[ext] = []
            for e in picked:
                data = arc.read_entry(e)
                item = {
                    "name": e.name,
                    "size": e.size,
                    "unpacked_len": len(data),
                    "header_hex": data[:24].hex(" "),
                }
                if ext == ".txt":
                    for enc in ("cp932", "gb18030", "utf-8"):
                        try:
                            preview = data[:240].decode(enc)
                            item[f"preview_{enc}"] = preview.splitlines()[:3]
                            break
                        except UnicodeDecodeError:
                            continue
                samples[ext].append(item)
        return {
            "path_name": pak_path.name,
            "count": len(arc),
            "packed_count": packed_count,
            "extensions": dict(sorted(ext_counts.items())),
            "names_sample_head": [e.name for e in arc.entries[:10]],
            "names_sample_tail": [e.name for e in arc.entries[-10:]],
            "samples": samples,
            "all_names": [e.name for e in arc.entries],
        }


def summarize_lac(pak_path: Path) -> dict:
    with LacArchive(pak_path) as arc:
        ext_counts = Counter(Path(e.name).suffix.lower() for e in arc)
        prefix_counts = Counter(e.name.split("_")[0][:4] for e in arc)
        head_entries = []
        for e in arc.entries[:5]:
            raw = arc.read_entry(e)
            head_entries.append({
                "name": e.name,
                "is_packed": e.is_packed,
                "size": e.size,
                "magic": raw[:4].decode("ascii", errors="replace"),
            })
        return {
            "path_name": pak_path.name,
            "count": len(arc),
            "extensions": dict(sorted(ext_counts.items())),
            "top_prefixes": prefix_counts.most_common(10),
            "head_entries": head_entries,
        }


def compare_name_sets(a_names: list[str], b_names: list[str]) -> dict:
    sa = {n.lower() for n in a_names}
    sb = {n.lower() for n in b_names}
    return {
        "a_count": len(sa),
        "b_count": len(sb),
        "common": len(sa & sb),
        "only_a": sorted(sa - sb)[:30],
        "only_a_total": len(sa - sb),
        "only_b": sorted(sb - sa)[:30],
        "only_b_total": len(sb - sa),
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Survey WA2 PC EE / EE_SP archives")
    parser.add_argument("--ee-dir", default=os.environ.get("WA2_ORIG_DIR"), required=False)
    parser.add_argument("--sp-dir", default=os.environ.get("WA2_SP_DIR"), required=False)
    parser.add_argument("--out", default=str(ROOT / "tmp" / "pc_ee_survey.json"))
    args = parser.parse_args()

    if not args.ee_dir:
        raise SystemExit("Missing --ee-dir or WA2_ORIG_DIR")

    ee = Path(args.ee_dir)
    report: dict = {"ee": {}, "comparisons": {}}

    cc_script = summarize_kcap(ee / "script.pak")
    ic_script = summarize_kcap(ee / "IC" / "script.pak")
    ck_gal = summarize_kcap(ee / "ck-gal.pak")

    report["ee"]["script.pak"] = {k: v for k, v in cc_script.items() if k != "all_names"}
    report["ee"]["IC/script.pak"] = {k: v for k, v in ic_script.items() if k != "all_names"}
    report["ee"]["ck-gal.pak"] = {k: v for k, v in ck_gal.items() if k != "all_names"}
    report["ee"]["VOICE.PAK"] = summarize_lac(ee / "VOICE.PAK")
    report["ee"]["IC/VOICE.PAK"] = summarize_lac(ee / "IC" / "VOICE.PAK")

    # Check IC/ck-gal or patch zip contents
    ic_paks = sorted(p.name for p in (ee / "IC").glob("*.pak"))
    report["ee"]["IC_pak_files"] = ic_paks

    patch_zips = list((ee / "汉化补丁").glob("*.zip")) if (ee / "汉化补丁").exists() else []
    if patch_zips:
        with zipfile.ZipFile(patch_zips[0]) as zf:
            report["ee"]["ck_gal_zip_entries"] = zf.namelist()[:40]

    # Compare script.pak vs ck-gal.pak, and IC/script.pak vs ck-gal.pak
    report["comparisons"]["cc_script_vs_ckgal"] = compare_name_sets(
        cc_script["all_names"], ck_gal["all_names"]
    )
    report["comparisons"]["ic_script_vs_ckgal"] = compare_name_sets(
        ic_script["all_names"], ck_gal["all_names"]
    )
    report["comparisons"]["ic_vs_cc_script"] = compare_name_sets(
        ic_script["all_names"], cc_script["all_names"]
    )

    # Check if ck-gal.pak entries are GBK/CP932 Chinese
    with KcapArchive(ee / "ck-gal.pak") as ck_arc:
        txt_entries = [e for e in ck_arc if e.name.lower().endswith(".txt")]
        if txt_entries:
            sample_raw = ck_arc.read_entry(txt_entries[0])
            report["ee"]["ckgal_first_txt_gb18030"] = sample_raw[:400].decode("gb18030", errors="replace").splitlines()[:5]

    if args.sp_dir:
        sp = Path(args.sp_dir)
        sp_jp = summarize_kcap(sp / "script.pak")
        sp_cn = summarize_kcap(sp / "script_cn.pak")
        report["ee_sp"] = {
            "script.pak": {k: v for k, v in sp_jp.items() if k != "all_names"},
            "script_cn.pak": {k: v for k, v in sp_cn.items() if k != "all_names"},
            "jp_vs_cn": compare_name_sets(sp_jp["all_names"], sp_cn["all_names"]),
        }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # Compact console summary
    print(f"EE script.pak:    {cc_script['count']} entries, exts={cc_script['extensions']}")
    print(f"EE IC/script.pak: {ic_script['count']} entries, exts={ic_script['extensions']}")
    print(f"EE ck-gal.pak:    {ck_gal['count']} entries, exts={ck_gal['extensions']}")
    print(f"EE VOICE.PAK:     {report['ee']['VOICE.PAK']['count']} entries, exts={report['ee']['VOICE.PAK']['extensions']}")
    print(f"EE IC/VOICE.PAK:  {report['ee']['IC/VOICE.PAK']['count']} entries, exts={report['ee']['IC/VOICE.PAK']['extensions']}")
    print(f"CC vs ck-gal:     {report['comparisons']['cc_script_vs_ckgal']}")
    print(f"IC vs ck-gal:     {report['comparisons']['ic_script_vs_ckgal']}")
    print(f"IC vs CC:         {report['comparisons']['ic_vs_cc_script']}")
    if "ee_sp" in report:
        print(f"SP script.pak:    {report['ee_sp']['script.pak']['count']} entries, exts={report['ee_sp']['script.pak']['extensions']}")
        print(f"SP jp vs cn:      {report['ee_sp']['jp_vs_cn']}")
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
