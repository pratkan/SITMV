#!/usr/bin/env python3
"""Port-2 FDTD pass -> complete 2-port .s2p + exact SI4463 (38 - 22j Ohm) re-normalization."""
import json, math, os, sys
from pathlib import Path
import numpy as np

if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
    for _d in [os.environ.get("OPENEMS_INSTALL_PATH", ""), r"C:\Users\LENOVO\Downloads\openEMS_x64_v0.37.0_msvc\openEMS"]:
        if _d and os.path.isdir(_d):
            try: os.add_dll_directory(_d)
            except OSError: pass

from CSXCAD import ContinuousStructure
from openEMS import openEMS
import sim_em_3d_openems as sim

P2_DIR = (sim.SIM_DIR / "port2_run").resolve()
P2_DIR.mkdir(parents=True, exist_ok=True)
Z0 = 50.0
ZL_SI4463 = 38.0 - 22.0j

def load_s2p_p1(path: Path):
    rows = [ln.split() for ln in path.read_text("utf-8").splitlines() if ln.strip() and not ln.startswith(("!", "#"))]
    freqs = np.array([float(r[0]) * 1e6 for r in rows])
    s11 = np.array([float(r[1]) + 1j * float(r[2]) for r in rows])
    s21 = np.array([float(r[3]) + 1j * float(r[4]) for r in rows])
    return freqs, s11, s21

def main():
    geom = sim.load_geometry_from_xml(sim.SOURCE_XML)
    sub = geom["materials"][0]["boxes"][0]
    bx0, bx1 = sorted([sub["p1"][0], sub["p2"][0]])
    by0, by1 = sorted([sub["p1"][1], sub["p2"][1]])
    z_gnd, z_top = sorted([sub["p1"][2], sub["p2"][2]])
    dz_sub = (z_top - z_gnd) / sim.PREPREG_Z_CELLS

    px, py, tx, ty, lx, ly = [], [], [], [], [], []
    for p in geom["ports"].values():
        x0, x1 = sorted([p["p1"][0], p["p2"][0]])
        y0, y1 = sorted([p["p1"][1], p["p2"][1]])
        px.extend([x0, 0.5 * (x0 + x1), x1]); py.extend([y0, 0.5 * (y0 + y1), y1])
    for m in geom["metals"]:
        if "TRACE" in m["name"].upper():
            for pr in m["primitives"]:
                if pr["type"] == "Box":
                    tx.extend([pr["p1"][0], pr["p2"][0]]); ty.extend([pr["p1"][1], pr["p2"][1]])
    for le in geom["lumped"]:
        for b in le["boxes"]:
            lx.extend([b["p1"][0], b["p2"][0]]); ly.extend([b["p1"][1], b["p2"][1]])

    mx = sim.build_xy_axis(sim.snap_priority_anchors([px, tx, lx, [bx0, bx1]], sim.MIN_GAP_XY_MM), bx0, bx1)
    my = sim.build_xy_axis(sim.snap_priority_anchors([py, ty, ly, [by0, by1]], sim.MIN_GAP_XY_MM), by0, by1)
    mz = sim.build_z_axis(z_gnd, z_top, dz_sub)

    FDTD = openEMS(NrTS=sim.NR_TS, EndCriteria=sim.END_CRITERIA)
    FDTD.SetGaussExcite(sim.F0_HZ, sim.FC_HZ)
    FDTD.SetBoundaryCond(["PML_8"] * 6)
    CSX = ContinuousStructure()
    FDTD.SetCSX(CSX)
    g = CSX.GetGrid(); g.SetDeltaUnit(1e-3); g.SetLines("x", mx); g.SetLines("y", my); g.SetLines("z", mz)

    for md in geom["materials"]:
        mat = CSX.AddMaterial(md["name"]); mat.SetMaterialProperty(epsilon=md["er"], kappa=md["kappa"])
        for b in md["boxes"]: mat.AddBox(b["p1"], b["p2"], priority=b["priority"])
    for md in geom["metals"]:
        met = CSX.AddMetal(md["name"])
        for pr in md["primitives"]:
            if pr["type"] == "Box": met.AddBox(pr["p1"], pr["p2"], priority=pr["priority"])
            elif pr["type"] == "Cylinder": met.AddCylinder(pr["p1"], pr["p2"], pr["radius"], priority=pr["priority"])

    dir_map = {0: "x", 1: "y", 2: "z"}
    w0 = 2.0 * math.pi * 915e6
    for ld in geom["lumped"]:
        kw = {k: ld[k] for k in ("R", "L", "C") if k in ld}
        if "R" in kw and "C" in kw and "L" not in kw:
            rs, cs = kw["R"], kw["C"]; q = (1.0 / (w0 * cs)) / rs
            kw["R"] = rs * (1.0 + q * q); kw["C"] = cs / (1.0 + 1.0 / (q * q))
        elif "R" in kw and "L" in kw and "C" not in kw:
            rs, ls = kw["R"], kw["L"]; q = (w0 * ls) / rs
            kw["R"] = rs * (1.0 + q * q); kw["L"] = ls * (1.0 + 1.0 / (q * q))
        le = CSX.AddLumpedElement(ld["name"], ny=dir_map[ld["direction"]], caps=ld["caps"], LEtype=0, **kw)
        for b in ld["boxes"]:
            p1, p2 = list(b["p1"]), list(b["p2"])
            if ld["direction"] in (0, 1) and abs(min(p1[2], p2[2]) - z_top) < 0.02:
                p1[2], p2[2] = z_top, z_top + dz_sub
            le.AddBox(p1, p2, priority=b["priority"])

    ports = {}
    for pnr in sorted(geom["ports"]):
        pd = geom["ports"][pnr]
        ports[pnr] = FDTD.AddLumpedPort(pnr, pd["R"], pd["p1"], pd["p2"], "z", excite=1.0 if pnr == 2 else 0.0, priority=pd["priority"])

    CSX.Write2XML(str(P2_DIR / "sitmv_p2.xml"))
    cwd = os.getcwd()
    try: FDTD.Run(str(P2_DIR), cleanup=False)
    finally: os.chdir(cwd)

    freqs, s11, s21 = load_s2p_p1(sim.SIM_DIR / "sitmv_rf_3d.s2p")
    for p in ports.values(): p.CalcPort(str(P2_DIR), freqs)
    s22 = ports[2].uf_ref / ports[2].uf_inc
    s12 = ports[1].uf_ref / ports[2].uf_inc

    # Overwrite with full 2-port Touchstone
    with (sim.SIM_DIR / "sitmv_rf_3d.s2p").open("w", encoding="utf-8") as fh:
        fh.write("! SITMV 3D openEMS FDTD complete 2-port (Port 1 + Port 2 excited)\n# MHz S RI R 50\n")
        for f, a11, a21, a12, a22 in zip(freqs / 1e6, s11, s21, s12, s22):
            fh.write(f"{f:.3f} {a11.real:.6e} {a11.imag:.6e} {a21.real:.6e} {a21.imag:.6e} {a12.real:.6e} {a12.imag:.6e} {a22.real:.6e} {a22.imag:.6e}\n")

    # Exact complex-load re-normalization to SI4463 (38 - 22j Ohm) at Port 2
    gamma_l = (ZL_SI4463 - Z0) / (ZL_SI4463 + Z0)
    gamma_in = s11 + (s12 * s21 * gamma_l) / (1.0 - s22 * gamma_l)
    gt = (np.abs(s21) ** 2 * (1.0 - abs(gamma_l) ** 2)) / (np.abs(1.0 - s22 * gamma_l) ** 2)
    rl_db = 20.0 * np.log10(np.maximum(np.abs(gamma_in), 1e-12))
    gt_db = 10.0 * np.log10(np.maximum(gt, 1e-12))
    vswr = (1.0 + np.minimum(np.abs(gamma_in), 0.999999)) / (1.0 - np.minimum(np.abs(gamma_in), 0.999999))
    recip_err = float(np.max(np.abs(20*np.log10(np.maximum(np.abs(s21),1e-12)) - 20*np.log10(np.maximum(np.abs(s12),1e-12)))))

    i866, i915 = int(np.argmin(np.abs(freqs - 866.5e6))), int(np.argmin(np.abs(freqs - 915e6)))
    out = {
        "load_si4463_ohm": "38.0-22.0j",
        "reciprocity_max_err_db": round(recip_err, 3),
        "at_866p5_mhz": {"s11_db": round(float(rl_db[i866]), 2), "gt_db": round(float(gt_db[i866]), 2), "vswr": round(float(vswr[i866]), 3)},
        "at_915_mhz": {"s11_db": round(float(rl_db[i915]), 2), "gt_db": round(float(gt_db[i915]), 2), "vswr": round(float(vswr[i915]), 3)},
    }
    dvpr = json.loads(sim.DVPR_JSON.read_text("utf-8"))
    dvpr["metrics_si4463_load"] = out
    sim.DVPR_JSON.write_text(json.dumps(dvpr, indent=2), encoding="utf-8")
    print("\n=== EXACT 2-PORT SI4463 (38 - 22j OHM) RESULTS ===")
    print(json.dumps(out, indent=2))

if __name__ == "__main__":
    main()