#!/usr/bin/env python3
"""Build JLCPCB-ready BOMs (1k as-tagged + 6.04k balanced) and CPL for fab_v2.1-eco/."""

from __future__ import annotations

import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAB = ROOT / "fab_v2.1-eco"
SCH = ROOT / "SITMV.kicad_sch"
LEGACY_BOM = ROOT / "fab_v1.3.0" / "SITMV_v1.3.0_JLC_BOM.csv"

BOM_IN = FAB / "SITMV_v2.1-eco_BOM.csv"
CPL_IN = FAB / "SITMV_v2.1-eco_CPL.csv"

BOM_1K_OUT = FAB / "SITMV_v2.1-eco_JLC_BOM_as_tagged_1k.csv"
BOM_6K04_OUT = FAB / "SITMV_v2.1-eco_JLC_BOM_balanced_6k04.csv"
CPL_OUT = FAB / "SITMV_v2.1-eco_JLC_CPL.csv"

# Verified v2.1-eco additions / balanced ECO swap
VERIFIED_V21_LCSC = {
    "U11": ("AD8302ARUZ", "C50493"),
    "R9_6K04": ("6.04k 1% 0402WGF6041TCE", "C25913"),
    "C4": ("GRM1555C1H3R6BA01D", "C162105"),
    "C5": ("GRM1555C1H3R6BA01D", "C162105"),
    "C51": ("GJM1555C1H6R2WB01D", "C3861659"),
    "L1": ("LQW18AS5N1G00D", "C7522751"),
    "L7": ("LQW18AN5N6C8ZD", "C3221695"),
    "L6": ("0603HP-1N8XJLW", "C22409843"),
    "L8": ("LQW18AN6N2C00D", "C98083"),
}

# Standard KiCad-to-JLCPCB rotation delta hints (always visually confirm in JLCPCB 3D preview)
JLC_ROT_HINTS = {
    "TSSOP-14": 270.0,
    "TSSOP-20": 270.0,
    "SOIC-8": 270.0,
    "QFN": 270.0,
    "SOT-23-5": 180.0,
}

DNP_PREFIXES = ("FID", "TP", "H", "MH")
DNP_EXACT = {"J1", "J2", "J3"}


def _parse_sch_lcsc(sch_path: Path) -> dict[str, str]:
    text = sch_path.read_text(encoding="utf-8", errors="ignore")
    out: dict[str, str] = {}
    for sym in re.split(r"\n\s*\(symbol\s+\(lib_id", text)[1:]:
        m_ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', sym)
        if not m_ref:
            continue
        ref = m_ref.group(1).strip().upper()
        for pname in ("LCSC", "LCSC Part", "LCSC_Part", "JLCPCB Part #", "LCSC Part #"):
            m_lc = re.search(rf'\(property\s+"{re.escape(pname)}"\s+"(C\d+)"', sym, re.I)
            if m_lc:
                out[ref] = m_lc.group(1).upper()
                break
    return out


def _parse_legacy_bom_lcsc(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            lc = (row.get("JLCPCB Part #") or row.get("LCSC Part #") or "").strip().upper()
            if not re.fullmatch(r"C\d+", lc):
                continue
            for ref in re.split(r"[\s,;]+", (row.get("Designator") or "").strip()):
                if ref:
                    out[ref.upper()] = lc
    return out


def _is_dnp(ref: str, dnp_col: str = "") -> bool:
    r = ref.upper()
    if dnp_col.strip().lower() in ("dnp", "yes", "true", "1", "x"):
        return True
    return r in DNP_EXACT or any(r.startswith(p) for p in DNP_PREFIXES)


def _write_jlc_bom(path: Path, parts: list[dict]) -> list[str]:
    grouped: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    missing: list[str] = []
    for p in parts:
        if not p["lcsc"]:
            missing.append(f"{p['ref']} ({p['val']}, {p['fp']})")
        grouped[(p["val"], p["fp"], p["lcsc"])].append(p["ref"])

    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["Comment", "Designator", "Footprint", "JLCPCB Part #"])
        w.writeheader()
        for (val, fp, lcsc), refs in sorted(grouped.items(), key=lambda kv: kv[1][0]):
            w.writerow({
                "Comment": val,
                "Designator": ",".join(sorted(refs)),
                "Footprint": fp,
                "JLCPCB Part #": lcsc or "VERIFY_LCSC",
            })
    return missing


def main() -> int:
    sch_lcsc = _parse_sch_lcsc(SCH) if SCH.is_file() else {}
    leg_lcsc = _parse_legacy_bom_lcsc(LEGACY_BOM)

    parts_1k: list[dict] = []
    parts_6k04: list[dict] = []

    with BOM_IN.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            refs = [r.strip().upper() for r in re.split(r"[\s,;]+", row.get("Refs", "")) if r.strip()]
            val = row.get("Value", "").strip()
            fp = row.get("Footprint", "").strip().split(":")[-1]
            dnp_col = row.get("DNP", "")
            for ref in refs:
                if _is_dnp(ref, dnp_col):
                    continue
                lcsc = sch_lcsc.get(ref) or leg_lcsc.get(ref) or ""
                if not lcsc and ref in VERIFIED_V21_LCSC:
                    lcsc = VERIFIED_V21_LCSC[ref][1]
                entry_1k = {"ref": ref, "val": val, "fp": fp, "lcsc": lcsc}
                parts_1k.append(entry_1k)
                if ref in ("R9", "R11", "R12"):
                    parts_6k04.append({
                        "ref": ref,
                        "val": "6.04k",
                        "fp": fp,
                        "lcsc": VERIFIED_V21_LCSC["R9_6K04"][1],
                    })
                else:
                    parts_6k04.append(dict(entry_1k))

    miss_1k = _write_jlc_bom(BOM_1K_OUT, parts_1k)
    miss_6k = _write_jlc_bom(BOM_6K04_OUT, parts_6k04)

    # Convert CPL to JLCPCB format (Designator, Mid X, Mid Y, Layer, Rotation)
    cpl_rows = []
    ic_audit = []
    with CPL_IN.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ref = row.get("Ref", "").strip().upper()
            if not ref or _is_dnp(ref):
                continue
            pkg = row.get("Package", "").strip()
            val = row.get("Val", "").strip()
            px = float(row["PosX"])
            py = float(row["PosY"])
            rot = float(row["Rot"]) % 360.0
            side = "Top" if row.get("Side", "top").strip().lower() == "top" else "Bottom"
            cpl_rows.append({
                "Designator": ref,
                "Mid X": f"{px:.4f}mm",
                "Mid Y": f"{py:.4f}mm",
                "Layer": side,
                "Rotation": f"{rot:.1f}",
            })
            if ref.startswith("U"):
                hint = next((d for k, d in JLC_ROT_HINTS.items() if k in pkg.upper()), None)
                ic_audit.append((ref, val, pkg, px, py, rot, (rot + hint) % 360.0 if hint else None))

    with CPL_OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        w.writeheader()
        w.writerows(cpl_rows)

    print(f"=== JLCPCB fab_v2.1-eco/ Export Summary ===")
    print(f"Populated SMT refs: {len(parts_1k)} (BOM) | {len(cpl_rows)} (CPL)")
    print(f"Wrote: {BOM_1K_OUT.name}")
    print(f"Wrote: {BOM_6K04_OUT.name}  [RECOMMENDED: R9/R11/R12 -> 6.04k 1% C25913]")
    print(f"Wrote: {CPL_OUT.name}")

    print("\n=== Missing LCSC Part # Audit (requires LCSC assignment before order) ===")
    if miss_6k:
        for m in sorted(miss_6k):
            print(f"  [ACTION] {m}")
    else:
        print("  [PASS] 0 missing LCSC part numbers!")

    print("\n=== IC Orientation & Rotation Audit (Verify Pin-1 dot in JLCPCB 3D Preview) ===")
    for ref, val, pkg, px, py, rot, jlc_sug in sorted(ic_audit, key=lambda t: int(re.sub(r"\D", "", t[0]) or 0)):
        sug_s = f" | typical JLC offset -> {jlc_sug:.1f} deg" if jlc_sug is not None else ""
        print(f"  {ref:<4} {val:<18} {pkg:<26} ({px:6.2f}, {py:7.2f}) KiCad={rot:5.1f} deg{sug_s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())