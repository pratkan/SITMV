#!/usr/bin/env python3
"""
Full 2-Port 3D openEMS FDTD verification of the retuned SI4463 (38 - 22j Ohm) Pi-network:
C4 = 7.5 pF, L1 = 4.7 nH, C5 = 7.5 pF (zero PCB respin).
Generates before/after SVG plot and updates dvpr_06_em3d.json.
"""

from __future__ import annotations

import csv
import json
import math
import os
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_em_3d_openems as sim

Z0 = 50.0
Z_SI4463 = 38.0 - 22.0j
F_REF = 915e6

# Retuned E24 BOM (Q_L = 45.9 @ 915 MHz => Rs = 0.588 Ohm; C ESR = 0.08 Ohm)
RETUNED_BOM = {
    "PI_C4": {"C": 7.5e-12, "R": 0.08},
    "PI_L1": {"L": 4.7e-9,  "R": 0.588},
    "PI_C5": {"C": 7.5e-12, "R": 0.08},
}


def build_retuned_model(geom, mesh_x, mesh_y, mesh_z, z_top_cu, dz_sub, excite_port: int):
    fdtd = sim.openEMS(NrTS=sim.NR_TS, EndCriteria=sim.END_CRITERIA)
    fdtd.SetGaussExcite(sim.F0_HZ, sim.FC_HZ)
    fdtd.SetBoundaryCond(["PML_8"] * 6)

    csx = sim.ContinuousStructure()
    fdtd.SetCSX(csx)
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)
    grid.SetLines("x", mesh_x)
    grid.SetLines("y", mesh_y)
    grid.SetLines("z", mesh_z)

    for mat_def in geom["materials"]:
        mat = csx.AddMaterial(mat_def["name"])
        mat.SetMaterialProperty(epsilon=mat_def["er"], kappa=mat_def["kappa"])
        for b in mat_def["boxes"]:
            mat.AddBox(b["p1"], b["p2"], priority=b["priority"])

    for met_def in geom["metals"]:
        met = csx.AddMetal(met_def["name"])
        for pr in met_def["primitives"]:
            if pr["type"] == "Box":
                met.AddBox(pr["p1"], pr["p2"], priority=pr["priority"])
            elif pr["type"] == "Cylinder":
                met.AddCylinder(pr["p1"], pr["p2"], pr["radius"], priority=pr["priority"])

    dir_map = {0: "x", 1: "y", 2: "z"}
    w0 = 2.0 * math.pi * F_REF
    for le_def in geom["lumped"]:
        nm = le_def["name"]
        kw = dict(RETUNED_BOM.get(nm, {k: le_def[k] for k in ("R", "L", "C") if k in le_def}))
        if "R" in kw and "C" in kw and "L" not in kw:
            rs, cs = kw["R"], kw["C"]
            q = (1.0 / (w0 * cs)) / rs
            kw["R"] = rs * (1.0 + q * q)
            kw["C"] = cs / (1.0 + 1.0 / (q * q))
        elif "R" in kw and "L" in kw and "C" not in kw:
            rs, ls = kw["R"], kw["L"]
            q = (w0 * ls) / rs
            kw["R"] = rs * (1.0 + q * q)
            kw["L"] = ls * (1.0 + 1.0 / (q * q))
        if excite_port == 1:
            print(f"  [RETUNED LEtype=0] {nm}: {kw}")
        le = csx.AddLumpedElement(nm, ny=dir_map[le_def["direction"]], caps=le_def["caps"], LEtype=0, **kw)
        for b in le_def["boxes"]:
            p1, p2 = list(b["p1"]), list(b["p2"])
            if le_def["direction"] in (0, 1) and abs(min(p1[2], p2[2]) - z_top_cu) < 0.02:
                p1[2] = z_top_cu
                p2[2] = z_top_cu + dz_sub
            le.AddBox(p1, p2, priority=b["priority"])

    ports = {}
    for pnr in sorted(geom["ports"]):
        pdef = geom["ports"][pnr]
        ports[pnr] = fdtd.AddLumpedPort(
            pnr, pdef["R"], pdef["p1"], pdef["p2"], "z",
            excite=1.0 if pnr == excite_port else 0.0,
            priority=pdef["priority"],
        )
    return fdtd, csx, ports


def render_before_after_svg(freqs_mhz, base_s11_si, new_s11_si, new_gt_si, out_svg: Path) -> None:
    W, H, ml, mr, mt, mb = 920, 460, 68, 28, 46, 54
    pw, ph = W - ml - mr, H - mt - mb
    fx = lambda x: ml + (x - 500.0) / 1500.0 * pw
    fy = lambda y: mt + (0.0 - max(-35.0, min(0.0, y))) / 35.0 * ph
    poly = lambda xs, ys: " ".join(f"{fx(a):.1f},{fy(b):.1f}" for a, b in zip(xs, ys))

    grid = "".join(
        [
            f'<line x1="{ml}" y1="{fy(y):.1f}" x2="{W-mr}" y2="{fy(y):.1f}" stroke="#243041" stroke-dasharray="3,3"/>'
            f'<text x="{ml-8}" y="{fy(y)+4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{y}</text>'
            for y in range(0, -36, -5)
        ]
        + [
            f'<line x1="{fx(x):.1f}" y1="{mt}" x2="{fx(x):.1f}" y2="{H-mb}" stroke="#243041" stroke-dasharray="3,3"/>'
            f'<text x="{fx(x):.1f}" y="{H-mb+18}" fill="#94a3b8" font-size="11" text-anchor="middle">{x}</text>'
            for x in range(500, 2001, 250)
        ]
    )
    bands = (
        f'<rect x="{fx(865):.1f}" y="{mt}" width="{fx(868)-fx(865):.1f}" height="{ph}" fill="#10b981" opacity="0.24"/>'
        f'<rect x="{fx(902):.1f}" y="{mt}" width="{fx(928)-fx(902):.1f}" height="{ph}" fill="#38bdf8" opacity="0.18"/>'
        f'<rect x="{fx(1730):.1f}" y="{mt}" width="{fx(1860)-fx(1730):.1f}" height="{ph}" fill="#f59e0b" opacity="0.14"/>'
        f'<line x1="{ml}" y1="{fy(-14.0):.1f}" x2="{W-mr}" y2="{fy(-14.0):.1f}" stroke="#ef4444" stroke-width="1.1" stroke-dasharray="6,4" opacity="0.7"/>'
        f'<text x="{ml+6}" y="{fy(-14.0)-5:.1f}" fill="#fca5a5" font-size="10">-14 dB Target (VSWR 1.5)</text>'
    )

    i866 = int(np.argmin(np.abs(freqs_mhz - 866.5)))
    i915 = int(np.argmin(np.abs(freqs_mhz - 915.0)))
    m_h2 = (freqs_mhz >= 1730.0) & (freqs_mhz <= 1860.0)
    h2_max = float(np.max(new_gt_si[m_h2]))

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Consolas,monospace">'
        f'<rect width="{W}" height="{H}" fill="#0b1120" rx="8"/>{bands}{grid}'
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#475569"/>'
        f'<polyline fill="none" stroke="#f97316" stroke-width="1.8" stroke-dasharray="5,4" points="{poly(freqs_mhz, base_s11_si)}"/>'
        f'<polyline fill="none" stroke="#38bdf8" stroke-width="2.4" points="{poly(freqs_mhz, new_s11_si)}"/>'
        f'<polyline fill="none" stroke="#10b981" stroke-width="2.2" points="{poly(freqs_mhz, new_gt_si)}"/>'
        f'<text x="{ml}" y="27" fill="#f8fafc" font-size="13.5" font-weight="bold">'
        f'SITMV 3D openEMS FDTD (SI4463 38-22j Ohm): Before vs. After Pi-Network Retune</text>'
        f'<text x="{ml+pw/2:.1f}" y="{H-12}" fill="#cbd5e1" font-size="12" text-anchor="middle">Frequency (MHz)</text>'
        f'<text x="18" y="{mt+ph/2:.1f}" fill="#cbd5e1" font-size="12" text-anchor="middle" transform="rotate(-90 18 {mt+ph/2:.1f})">Magnitude (dB)</text>'
        f'<g font-size="11">'
        f'<rect x="{W-355}" y="54" width="318" height="72" fill="#0f172a" stroke="#334155" rx="4"/>'
        f'<line x1="{W-344}" y1="73" x2="{W-318}" y2="73" stroke="#f97316" stroke-width="1.8" stroke-dasharray="5,4"/>'
        f'<text x="{W-310}" y="77" fill="#fdba74">Baseline (4.7/7.5/5.6): {base_s11_si[i866]:.1f} @ 866.5 | {base_s11_si[i915]:.1f} @ 915</text>'
        f'<line x1="{W-344}" y1="92" x2="{W-318}" y2="92" stroke="#38bdf8" stroke-width="2.4"/>'
        f'<text x="{W-310}" y="96" fill="#e2e8f0">Retuned S11 (7.5/4.7/7.5): {new_s11_si[i866]:.1f} @ 866.5 | {new_s11_si[i915]:.1f} @ 915</text>'
        f'<line x1="{W-344}" y1="111" x2="{W-318}" y2="111" stroke="#10b981" stroke-width="2.2"/>'
        f'<text x="{W-310}" y="115" fill="#e2e8f0">Retuned Gt: {new_gt_si[i866]:.2f} @ 866.5 | {new_gt_si[i915]:.2f} @ 915 | H2 {h2_max:.1f}</text>'
        f'</g></svg>'
    )
    out_svg.write_text(svg, encoding="utf-8")


def main() -> None:
    geom = sim.load_geometry_from_xml(sim.SOURCE_XML)
    sub_box = geom["materials"][0]["boxes"][0]
    bx0, bx1 = sorted([sub_box["p1"][0], sub_box["p2"][0]])
    by0, by1 = sorted([sub_box["p1"][1], sub_box["p2"][1]])
    z_gnd, z_top_cu = sorted([sub_box["p1"][2], sub_box["p2"][2]])
    dz_sub = (z_top_cu - z_gnd) / sim.PREPREG_Z_CELLS

    port_x, port_y = [], []
    for p in geom["ports"].values():
        x0, x1 = sorted([p["p1"][0], p["p2"][0]])
        y0, y1 = sorted([p["p1"][1], p["p2"][1]])
        port_x.extend([x0, 0.5 * (x0 + x1), x1])
        port_y.extend([y0, 0.5 * (y0 + y1), y1])

    trace_x, trace_y = [], []
    for m in geom["metals"]:
        if "TRACE" in m["name"].upper():
            for pr in m["primitives"]:
                if pr["type"] == "Box":
                    trace_x.extend([pr["p1"][0], pr["p2"][0]])
                    trace_y.extend([pr["p1"][1], pr["p2"][1]])

    lump_x, lump_y = [], []
    for le in geom["lumped"]:
        for b in le["boxes"]:
            lump_x.extend([b["p1"][0], b["p2"][0]])
            lump_y.extend([b["p1"][1], b["p2"][1]])

    x_anchors = sim.snap_priority_anchors([port_x, trace_x, lump_x, [bx0, bx1]], sim.MIN_GAP_XY_MM)
    y_anchors = sim.snap_priority_anchors([port_y, trace_y, lump_y, [by0, by1]], sim.MIN_GAP_XY_MM)
    mesh_x = sim.build_xy_axis(x_anchors, bx0, bx1)
    mesh_y = sim.build_xy_axis(y_anchors, by0, by1)
    mesh_z = sim.build_z_axis(z_gnd, z_top_cu, dz_sub)

    d1, d2 = sim.SIM_DIR / "retuned_p1", sim.SIM_DIR / "retuned_p2"
    d1.mkdir(parents=True, exist_ok=True)
    d2.mkdir(parents=True, exist_ok=True)

    fdtd1, csx1, ports1 = build_retuned_model(geom, mesh_x, mesh_y, mesh_z, z_top_cu, dz_sub, excite_port=1)
    csx1.Write2XML(str(d1 / "sitmv_retuned_p1.xml"))
    fdtd2, csx2, ports2 = build_retuned_model(geom, mesh_x, mesh_y, mesh_z, z_top_cu, dz_sub, excite_port=2)
    csx2.Write2XML(str(d2 / "sitmv_retuned_p2.xml"))

    for label, fdtd, folder in [("Pass 1 (Port 1 J3.1)", fdtd1, d1), ("Pass 2 (Port 2 U4.3)", fdtd2, d2)]:
        req = [folder / n for n in ("port_ut_1", "port_it_1", "port_ut_2", "port_it_2")]
        if os.environ.get("SITMV_RETUNED_POST_ONLY") != "1" or not all(f.exists() and f.stat().st_size > 1000 for f in req):
            print(f"\n=== Running Retuned 3D FDTD {label} ===")
            cwd = os.getcwd()
            try:
                fdtd.Run(str(folder), cleanup=False)
            finally:
                os.chdir(cwd)

    freqs = np.linspace(sim.F_SWEEP_START, sim.F_SWEEP_STOP, sim.F_SWEEP_PTS)
    for p in ports1.values():
        p.CalcPort(str(d1), freqs)
    for p in ports2.values():
        p.CalcPort(str(d2), freqs)

    r1, r2 = geom["ports"][1]["R"], geom["ports"][2]["R"]
    s11 = ports1[1].uf_ref / ports1[1].uf_inc
    s21 = (ports1[2].uf_ref / ports1[1].uf_inc) * math.sqrt(r1 / r2)
    s22 = ports2[2].uf_ref / ports2[2].uf_inc
    s12 = (ports2[1].uf_ref / ports2[2].uf_inc) * math.sqrt(r2 / r1)

    gamma_l = (Z_SI4463 - Z0) / (Z_SI4463 + Z0)
    s11_si = s11 + (s12 * s21 * gamma_l) / (1.0 - s22 * gamma_l)
    zin_si = Z0 * (1.0 + s11_si) / (1.0 - s11_si)
    zout_u4 = Z0 * (1.0 + s22) / (1.0 - s22)
    gt_si = (1.0 - abs(gamma_l) ** 2) * (np.abs(s21) ** 2) / (np.abs(1.0 - s22 * gamma_l) ** 2)

    db = lambda x: 20.0 * np.log10(np.maximum(np.abs(x), 1e-12))
    vswr_fn = lambda g: (1.0 + np.minimum(np.abs(g), 0.999999)) / (1.0 - np.minimum(np.abs(g), 0.999999))

    s11_db, s21_db, s12_db, s22_db = db(s11), db(s21), db(s12), db(s22)
    s11_si_db = db(s11_si)
    gt_si_db = 10.0 * np.log10(np.maximum(gt_si, 1e-12))
    vswr_si = vswr_fn(s11_si)

    s2p_out = sim.SIM_DIR / "sitmv_rf_3d_retuned.s2p"
    with s2p_out.open("w", encoding="utf-8") as fh:
        fh.write("! SITMV 3D openEMS FDTD Retuned 2-Port (C4=7.5pF, L1=4.7nH, C5=7.5pF)\n")
        fh.write("# MHz S RI R 50\n")
        for f, a11, a21, a12, a22 in zip(freqs / 1e6, s11, s21, s12, s22):
            fh.write(
                f"{f:.3f} {a11.real:.6e} {a11.imag:.6e} {a21.real:.6e} {a21.imag:.6e} "
                f"{a12.real:.6e} {a12.imag:.6e} {a22.real:.6e} {a22.imag:.6e}\n"
            )

    csv_out = sim.SIM_DIR / "s_params_retuned_2port.csv"
    np.savetxt(
        csv_out,
        np.column_stack([
            freqs / 1e6, s11_db, s21_db, s12_db, s22_db,
            s11_si_db, gt_si_db, vswr_si, zin_si.real, zin_si.imag, zout_u4.real, zout_u4.imag,
        ]),
        delimiter=",",
        header="freq_mhz,s11_50_db,s21_50_db,s12_50_db,s22_50_db,s11_si4463_db,gt_si4463_db,vswr_si4463,zin_si_re,zin_si_im,zout_u4_re,zout_u4_im",
        comments="",
    )

    base_rows = list(csv.DictReader((sim.SIM_DIR / "s_params_2port.csv").open(encoding="utf-8")))
    base_s11_si = np.array([float(r["s11_si4463_db"]) for r in base_rows])
    svg_out = sim.SIM_DIR / "sitmv_3d_fdtd_before_after.svg"
    render_before_after_svg(freqs / 1e6, base_s11_si, s11_si_db, gt_si_db, svg_out)

    idx = lambda f: int(np.argmin(np.abs(freqs - f)))
    m_eu = (freqs >= 865e6) & (freqs <= 868e6)
    m_us = (freqs >= 902e6) & (freqs <= 928e6)
    m_h2 = (freqs >= 1.73e9) & (freqs <= 1.86e9)
    m_ism = (freqs >= 850e6) & (freqs <= 950e6)
    i866, i915 = idx(866.5e6), idx(915e6)

    summary = {
        "bom": {"C4_pF": 7.5, "L1_nH": 4.7, "C5_pF": 7.5},
        "reciprocity_max_delta_db_850_950mhz": round(float(np.max(np.abs(s12_db[m_ism] - s21_db[m_ism]))), 4),
        "zout_u4_915_mhz_ohm": f"{zout_u4[i915].real:.2f}{zout_u4[i915].imag:+.2f}j",
        "si4463_load_38_minus_22j": {
            "at_866p5_mhz": {
                "s11_db": round(float(s11_si_db[i866]), 2),
                "gt_db": round(float(gt_si_db[i866]), 2),
                "vswr": round(float(vswr_si[i866]), 3),
                "zin_j3_ohm": f"{zin_si[i866].real:.2f}{zin_si[i866].imag:+.2f}j",
            },
            "at_915_mhz": {
                "s11_db": round(float(s11_si_db[i915]), 2),
                "gt_db": round(float(gt_si_db[i915]), 2),
                "vswr": round(float(vswr_si[i915]), 3),
                "zin_j3_ohm": f"{zin_si[i915].real:.2f}{zin_si[i915].imag:+.2f}j",
            },
            "in_eu_865_868_worst_s11_db": round(float(np.max(s11_si_db[m_eu])), 2),
            "us_902_928_worst_s11_db": round(float(np.max(s11_si_db[m_us])), 2),
            "us_902_928_max_vswr": round(float(np.max(vswr_si[m_us])), 3),
            "h2_1730_1860_max_gt_db": round(float(np.max(gt_si_db[m_h2])), 2),
        },
        "svg_before_after": str(svg_out),
        "s2p_retuned": str(s2p_out),
    }

    dvpr = json.loads(sim.DVPR_JSON.read_text(encoding="utf-8"))
    dvpr["retuned_bom_3d_fdtd_si4463"] = summary
    sim.DVPR_JSON.write_text(json.dumps(dvpr, indent=2), encoding="utf-8")

    print("\n=== RETUNED 3D FDTD (C4=7.5pF, L1=4.7nH, C5=7.5pF) | SI4463 (38-22j OHM) ===")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()