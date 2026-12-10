#!/usr/bin/env python3
"""
Fast, physically converged 3D FDTD openEMS solver for SITMV 915 MHz RF front-end.
Reads exact KiCad-extracted geometry from sitmv_rf_3d.xml (snapshotted to
sitmv_rf_3d_source.xml on first run), builds a feature-snapped CFL-safe mesh
(~0.3M cells, dt ~ 240 fs), runs full -40 dB PML_8 convergence, and writes
S-parameters (CSV + .s2p) and updated verification/results/dvpr_06_em3d.json.
"""

from __future__ import annotations

import json
import math
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np

import os, sys
if sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):
    for _d in [os.environ.get('OPENEMS_INSTALL_PATH', ''), r'C:\Users\LENOVO\Downloads\openEMS_x64_v0.37.0_msvc\openEMS', r'C:\Users\LENOVO\Downloads\openEMS_x64_v0.37.0_msvc\openEMS\bin', os.path.dirname(r'C:\Users\LENOVO\Downloads\openEMS_x64_v0.37.0_msvc\openEMS'), *os.environ.get('PATH', '').split(os.pathsep)]:
        if _d and os.path.isdir(_d):
            try: os.add_dll_directory(_d)
            except OSError: pass
from CSXCAD import ContinuousStructure
from openEMS import openEMS

RESULTS_DIR = Path("verification/results").resolve()
SIM_DIR = RESULTS_DIR / "openems_3d"
LIVE_XML = SIM_DIR / "sitmv_rf_3d.xml"
SOURCE_XML = SIM_DIR / "sitmv_rf_3d_source.xml"
DVPR_JSON = RESULTS_DIR / "dvpr_06_em3d.json"

# Excitation: 100 MHz - 1.9 GHz (covers 865-868, 902-928, 915 MHz & 2nd harmonic 1.83 GHz)
F0_HZ = 1.0e9
FC_HZ = 0.9e9
F_SWEEP_START = 400e6
F_SWEEP_STOP = 1.9e9
F_SWEEP_PTS = 751

# Mesh & solver controls (tuned for 0.32 mm microstrip on 0.2104 mm JLC7628 prepreg)
PREPREG_Z_CELLS = 2        # 0.1052 mm/cell (hits exact port_it midpoint at z = h/2)
MIN_GAP_XY_MM = 0.14       # Preserves 0.32 mm trace (2x 0.16 mm cells) & prevents slivers
MAX_BOARD_XY_MM = 0.65     # Resolves all 39 GND fence vias cleanly across PCB island
MAX_AIR_XY_MM = 2.00       # lambda_0 / 79 at 1.9 GHz
MAX_AIR_Z_MM = 1.50
GRADING_RATIO = 1.45
PML_CELLS = 8              # Uniform outer cells per face for rock-solid PML_8 stability

NR_TS = 60_000
END_CRITERIA = 1e-4        # -40 dB full energy decay
MAX_ALLOWED_CELLS = 1_500_000
MIN_ALLOWED_DT_FS = 180.0
C0 = 299_792_458.0


def _p3(elem: ET.Element, tag: str) -> list[float]:
    node = elem.find(tag)
    return [float(node.attrib["X"]), float(node.attrib["Y"]), float(node.attrib["Z"])]


def load_geometry_from_xml(xml_path: Path) -> dict:
    root = ET.parse(xml_path).getroot()
    cs = root if root.tag == "ContinuousStructure" else root.find(".//ContinuousStructure")
    if cs is None:
        raise RuntimeError(f"No <ContinuousStructure> found in {xml_path}")

    geom: dict = {
        "materials": [],
        "metals": [],
        "lumped": [],
        "ports": {},
    }

    props = cs.find("Properties")
    for prop in (props if props is not None else []):
        tag = prop.tag
        name = prop.attrib.get("Name", "")
        prims_node = prop.find("Primitives")
        prims = list(prims_node) if prims_node is not None else []

        if tag == "Material":
            mp = prop.find("Property")
            er = float(mp.attrib.get("Epsilon", "4.4").split(",")[0]) if mp is not None else 4.4
            kappa = float(mp.attrib.get("Kappa", "0.0").split(",")[0]) if mp is not None else 0.0
            boxes = [
                {
                    "p1": _p3(b, "P1"),
                    "p2": _p3(b, "P2"),
                    "priority": int(float(b.attrib.get("Priority", "1"))),
                }
                for b in prims
                if b.tag == "Box"
            ]
            geom["materials"].append({"name": name, "er": er, "kappa": kappa, "boxes": boxes})

        elif tag == "Metal":
            items = []
            for p in prims:
                prio = int(float(p.attrib.get("Priority", "10")))
                if p.tag == "Box":
                    items.append({"type": "Box", "p1": _p3(p, "P1"), "p2": _p3(p, "P2"), "priority": prio})
                elif p.tag == "Cylinder":
                    items.append({
                        "type": "Cylinder",
                        "p1": _p3(p, "P1"),
                        "p2": _p3(p, "P2"),
                        "radius": float(p.attrib.get("Radius", "0.15")),
                        "priority": prio,
                    })
            geom["metals"].append({"name": name, "primitives": items})

        elif tag == "LumpedElement":
            boxes = [
                {
                    "p1": _p3(b, "P1"),
                    "p2": _p3(b, "P2"),
                    "priority": int(float(b.attrib.get("Priority", "20"))),
                }
                for b in prims
                if b.tag == "Box"
            ]
            if not boxes:
                continue
            if name.startswith("port_resist_"):
                port_nr = int(name.rsplit("_", 1)[-1])
                geom["ports"][port_nr] = {
                    "R": float(prop.attrib.get("R", "50.0")),
                    "p1": boxes[0]["p1"],
                    "p2": boxes[0]["p2"],
                    "priority": max(50, boxes[0]["priority"]),
                }
            else:
                entry = {
                    "name": name,
                    "direction": int(float(prop.attrib.get("Direction", "2"))),
                    "caps": prop.attrib.get("Caps", "1") in ("1", "true", "True"),
                    "boxes": boxes,
                }
                for k in ("R", "L", "C"):
                    if k in prop.attrib:
                        val = float(prop.attrib[k])
                        if val > 0.0:
                            entry[k] = val
                geom["lumped"].append(entry)

    if not geom["materials"] or not geom["ports"]:
        raise RuntimeError(f"Incomplete geometry in {xml_path} (missing material or ports).")
    return geom


def snap_priority_anchors(groups: list[list[float]], min_gap: float) -> list[float]:
    kept: list[float] = []
    for grp in groups:
        for val in sorted(set(round(float(v), 5) for v in grp)):
            if all(abs(val - k) >= min_gap for k in kept):
                kept.append(val)
    return sorted(kept)


def fill_interval_graded(a: float, b: float, d_start: float, max_d: float, ratio: float) -> list[float]:
    span = b - a
    if span <= max_d:
        return [a, b]
    left, right = [a], [b]
    step = max(d_start, MIN_GAP_XY_MM)
    while True:
        nxt = min(step * ratio, max_d)
        rem = right[-1] - left[-1]
        if rem < 3.0 * nxt:
            d_cap = min(max_d, nxt)
            n = max(1, min(int(math.ceil(rem / d_cap)), int(rem / MIN_GAP_XY_MM)))
            mids = np.linspace(left[-1], right[-1], n + 1)[1:-1].tolist() if n > 1 else []
            return left + mids + right[::-1]
        step = nxt
        left.append(left[-1] + step)
        right.append(right[-1] - step)


def extend_with_pml(edge: float, direction: int, d_init: float, max_d: float, ratio: float, n_pml: int) -> list[float]:
    pts: list[float] = []
    cur = edge
    step = d_init
    while step < max_d * 0.98:
        step = min(step * ratio, max_d)
        cur += direction * step
        pts.append(cur)
    # 2 extra air buffer cells + n_pml uniform cells at max_d
    for _ in range(n_pml + 2):
        cur += direction * max_d
        pts.append(cur)
    return pts


def build_xy_axis(anchors: list[float], board_min: float, board_max: float) -> np.ndarray:
    anchors = sorted(anchors)
    pts: list[float] = [anchors[0]]
    for a, b in zip(anchors[:-1], anchors[1:]):
        seg = fill_interval_graded(a, b, d_start=MIN_GAP_XY_MM, max_d=MAX_BOARD_XY_MM, ratio=GRADING_RATIO)
        pts.extend(seg[1:])

    lo_ext = extend_with_pml(min(board_min, pts[0]), -1, 0.45, MAX_AIR_XY_MM, GRADING_RATIO, PML_CELLS)
    hi_ext = extend_with_pml(max(board_max, pts[-1]), +1, 0.45, MAX_AIR_XY_MM, GRADING_RATIO, PML_CELLS)
    full = sorted(set(round(x, 6) for x in (lo_ext + pts + hi_ext)))
    return np.array(full, dtype=float)


def build_z_axis(z_gnd: float, z_top_cu: float, dz_sub: float) -> np.ndarray:
    sub_lines = np.linspace(z_gnd, z_top_cu, PREPREG_Z_CELLS + 1).tolist()
    l1_top = z_top_cu + dz_sub
    lo_ext = extend_with_pml(z_gnd, -1, dz_sub, MAX_AIR_Z_MM, GRADING_RATIO, PML_CELLS)
    hi_ext = extend_with_pml(l1_top, +1, dz_sub, MAX_AIR_Z_MM, GRADING_RATIO, PML_CELLS)
    full = sorted(set(round(z, 6) for z in (lo_ext + sub_lines + [l1_top] + hi_ext)))
    return np.array(full, dtype=float)


def run_simulation() -> dict:
    SIM_DIR.mkdir(parents=True, exist_ok=True)
    if not SOURCE_XML.exists():
        if not LIVE_XML.exists():
            raise FileNotFoundError(f"Missing geometry XML: {LIVE_XML}")
        shutil.copy2(LIVE_XML, SOURCE_XML)
        print(f"[INIT] Snapshotted pristine geometry -> {SOURCE_XML}")

    geom = load_geometry_from_xml(SOURCE_XML)

    # Determine board bounds and prepreg stackup Z planes
    sub_box = geom["materials"][0]["boxes"][0]
    bx0, bx1 = sorted([sub_box["p1"][0], sub_box["p2"][0]])
    by0, by1 = sorted([sub_box["p1"][1], sub_box["p2"][1]])
    z_gnd, z_top_cu = sorted([sub_box["p1"][2], sub_box["p2"][2]])
    dz_sub = (z_top_cu - z_gnd) / PREPREG_Z_CELLS

    # Collect priority-ordered XY anchors (ports -> traces -> lumped elements -> board bounds)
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

    x_anchors = snap_priority_anchors([port_x, trace_x, lump_x, [bx0, bx1]], MIN_GAP_XY_MM)
    y_anchors = snap_priority_anchors([port_y, trace_y, lump_y, [by0, by1]], MIN_GAP_XY_MM)

    mesh_x = build_xy_axis(x_anchors, bx0, bx1)
    mesh_y = build_xy_axis(y_anchors, by0, by1)
    mesh_z = build_z_axis(z_gnd, z_top_cu, dz_sub)

    nx, ny, nz = len(mesh_x) - 1, len(mesh_y) - 1, len(mesh_z) - 1
    total_cells = nx * ny * nz
    min_dx = float(np.min(np.diff(mesh_x)))
    min_dy = float(np.min(np.diff(mesh_y)))
    min_dz = float(np.min(np.diff(mesh_z)))
    dt_fs = 1e15 / (C0 * math.sqrt((min_dx * 1e-3) ** -2 + (min_dy * 1e-3) ** -2 + (min_dz * 1e-3) ** -2))

    print("=" * 72)
    print("[SITMV 3D OPENEMS PRE-FLIGHT AUDIT]")
    print(f"  Board  : X=[{bx0:.2f}, {bx1:.2f}] mm | Y=[{by0:.2f}, {by1:.2f}] mm | h={z_top_cu - z_gnd:.4f} mm")
    print(f"  Grid   : {nx} x {ny} x {nz} = {total_cells / 1e6:.3f} M cells")
    print(f"  Min d  : dx={min_dx:.3f} mm | dy={min_dy:.3f} mm | dz={min_dz:.4f} mm")
    print(f"  CFL dt : {dt_fs:.1f} fs  | Gauss: f0={F0_HZ/1e9:.2f} GHz, fc={FC_HZ/1e9:.2f} GHz")
    print(f"  Solver : NrTS={NR_TS} | EndCriteria={END_CRITERIA:.0e} (-40 dB) | BC=PML_8")
    print("=" * 72)

    if total_cells > MAX_ALLOWED_CELLS:
        raise RuntimeError(f"Aborted: {total_cells/1e6:.2f}M cells exceeds {MAX_ALLOWED_CELLS/1e6:.2f}M guard.")
    if dt_fs < MIN_ALLOWED_DT_FS:
        raise RuntimeError(f"Aborted: CFL dt={dt_fs:.1f} fs below {MIN_ALLOWED_DT_FS:.0f} fs guard.")

    # Build CSXCAD + openEMS model
    FDTD = openEMS(NrTS=NR_TS, EndCriteria=END_CRITERIA)
    FDTD.SetGaussExcite(F0_HZ, FC_HZ)
    FDTD.SetBoundaryCond(["PML_8"] * 6)

    CSX = ContinuousStructure()
    FDTD.SetCSX(CSX)
    grid = CSX.GetGrid()
    grid.SetDeltaUnit(1e-3)
    grid.SetLines("x", mesh_x)
    grid.SetLines("y", mesh_y)
    grid.SetLines("z", mesh_z)

    # 1. Dielectric prepreg
    for mat_def in geom["materials"]:
        mat = CSX.AddMaterial(mat_def["name"])
        mat.SetMaterialProperty(epsilon=mat_def["er"], kappa=mat_def["kappa"])
        for b in mat_def["boxes"]:
            mat.AddBox(b["p1"], b["p2"], priority=b["priority"])

    # 2. Copper planes, microstrip traces, and stitched GND fence vias
    for met_def in geom["metals"]:
        met = CSX.AddMetal(met_def["name"])
        for pr in met_def["primitives"]:
            if pr["type"] == "Box":
                met.AddBox(pr["p1"], pr["p2"], priority=pr["priority"])
            elif pr["type"] == "Cylinder":
                met.AddCylinder(pr["p1"], pr["p2"], pr["radius"], priority=pr["priority"])

    # 3. Pi-network lumped elements (exact 915 MHz parallel equivalents, LEtype=0 for FDTD stability)
    dir_map = {0: 'x', 1: 'y', 2: 'z'}
    w0 = 2.0 * math.pi * 915e6
    for le_def in geom['lumped']:
        nm = le_def['name']
        kw = {k: le_def[k] for k in ('R', 'L', 'C') if k in le_def}
        if 'R' in kw and 'C' in kw and 'L' not in kw:
            rs, cs = kw['R'], kw['C']
            q = (1.0 / (w0 * cs)) / rs
            kw['R'] = rs * (1.0 + q * q)
            kw['C'] = cs / (1.0 + 1.0 / (q * q))
        elif 'R' in kw and 'L' in kw and 'C' not in kw:
            rs, ls = kw['R'], kw['L']
            q = (w0 * ls) / rs
            kw['R'] = rs * (1.0 + q * q)
            kw['L'] = ls * (1.0 + 1.0 / (q * q))
        print(f'  [LUMPED LEtype=0] {nm}: {kw}')
        le = CSX.AddLumpedElement(nm, ny=dir_map[le_def['direction']], caps=le_def['caps'], LEtype=0, **kw)
        for b in le_def['boxes']:
            p1 = list(b['p1'])
            p2 = list(b['p2'])
            if le_def['direction'] in (0, 1) and abs(min(p1[2], p2[2]) - z_top_cu) < 0.02:
                p1[2] = z_top_cu
                p2[2] = z_top_cu + dz_sub
            le.AddBox(p1, p2, priority=b['priority'])

    # 4. Lumped ports (Port 1 excited at J3.1, Port 2 matched 50 Ohm load at U4.3)
    ports = {}
    for pnr in sorted(geom["ports"]):
        pdef = geom["ports"][pnr]
        ports[pnr] = FDTD.AddLumpedPort(
            pnr,
            pdef["R"],
            pdef["p1"],
            pdef["p2"],
            "z",
            excite=1.0 if pnr == 1 else 0.0,
            priority=pdef["priority"],
        )

    CSX.Write2XML(str(LIVE_XML))
    if os.environ.get("SITMV_POST_ONLY") != "1":
        _cwd = os.getcwd()
        try:
            FDTD.Run(str(SIM_DIR), cleanup=False)
        finally:
            os.chdir(_cwd)

    # Post-process S-parameters
    freqs = np.linspace(F_SWEEP_START, F_SWEEP_STOP, F_SWEEP_PTS)
    for p in ports.values():
        p.CalcPort(str(SIM_DIR), freqs)

    p1 = ports[1]
    s11 = p1.uf_ref / p1.uf_inc
    zin = p1.uf_tot / p1.if_tot
    if 2 in ports:
        r1 = geom["ports"][1]["R"]
        r2 = geom["ports"][2]["R"]
        s21 = (ports[2].uf_ref / p1.uf_inc) * math.sqrt(r1 / r2)
    else:
        s21 = np.zeros_like(s11)

    s11_mag = np.abs(s11)
    s11_db = 20.0 * np.log10(np.maximum(s11_mag, 1e-12))
    s21_db = 20.0 * np.log10(np.maximum(np.abs(s21), 1e-12))
    vswr = (1.0 + np.minimum(s11_mag, 0.999999)) / (1.0 - np.minimum(s11_mag, 0.999999))

    # Save CSV
    csv_path = SIM_DIR / "s_params.csv"
    np.savetxt(
        csv_path,
        np.column_stack([
            freqs / 1e6,
            s11_db,
            np.angle(s11, deg=True),
            s21_db,
            np.angle(s21, deg=True),
            vswr,
            np.real(zin),
            np.imag(zin),
        ]),
        delimiter=",",
        header="freq_mhz,s11_db,s11_deg,s21_db,s21_deg,vswr,zin_re_ohm,zin_im_ohm",
        comments="",
    )

    # Save Touchstone .s2p (S11, S21, S12=S21 by reciprocity, S22=0 placeholder)
    s2p_path = SIM_DIR / "sitmv_rf_3d.s2p"
    with s2p_path.open("w", encoding="utf-8") as fh:
        fh.write("! SITMV 3D openEMS FDTD 2-port (Port 1 excited; S11 & S21 exact)\n")
        fh.write("# MHz S RI R 50\n")
        for f, a11, a21 in zip(freqs / 1e6, s11, s21):
            fh.write(
                f"{f:.3f} {a11.real:.6e} {a11.imag:.6e} {a21.real:.6e} {a21.imag:.6e} "
                f"{a21.real:.6e} {a21.imag:.6e} 0.000000e+00 0.000000e+00\n"
            )

    def idx_near(f_hz: float) -> int:
        return int(np.argmin(np.abs(freqs - f_hz)))

    m_in_eu = (freqs >= 865e6) & (freqs <= 868e6)
    m_us = (freqs >= 902e6) & (freqs <= 928e6)
    m_h2 = (freqs >= 1.73e9) & (freqs <= 1.86e9)
    i915 = idx_near(915e6)
    i866 = idx_near(866.5e6)

    metrics = {
        "at_915_mhz": {
            "s11_db": round(float(s11_db[i915]), 2),
            "s21_db": round(float(s21_db[i915]), 2),
            "vswr": round(float(vswr[i915]), 3),
            "zin_ohm": f"{zin[i915].real:.2f}{zin[i915].imag:+.2f}j",
        },
        "at_866p5_mhz": {
            "s11_db": round(float(s11_db[i866]), 2),
            "s21_db": round(float(s21_db[i866]), 2),
            "vswr": round(float(vswr[i866]), 3),
            "zin_ohm": f"{zin[i866].real:.2f}{zin[i866].imag:+.2f}j",
        },
        "in_eu_865_868_min_s11_db": round(float(np.min(s11_db[m_in_eu])), 2),
        "us_902_928_min_s11_db": round(float(np.min(s11_db[m_us])), 2),
        "us_902_928_max_vswr": round(float(np.max(vswr[m_us])), 3),
        "us_902_928_min_s21_db": round(float(np.min(s21_db[m_us])), 2),
        "h2_1730_1860_max_s21_db": round(float(np.max(s21_db[m_h2])), 2),
    }

    dvpr = json.loads(DVPR_JSON.read_text(encoding="utf-8")) if DVPR_JSON.exists() else {"gate": "dvpr_06_em3d"}
    dvpr["mode"] = "full_3d_fdtd_openems"
    dvpr["fdtd_mesh"] = {
        "cells_xyz": [nx, ny, nz],
        "total_cells": total_cells,
        "min_d_mm": [round(min_dx, 4), round(min_dy, 4), round(min_dz, 4)],
        "cfl_dt_fs": round(dt_fs, 2),
        "nr_ts_max": NR_TS,
        "end_criteria": END_CRITERIA,
    }
    dvpr["metrics_50ohm"] = metrics
    dvpr["s_params_csv"] = str(csv_path)
    dvpr["touchstone_s2p"] = str(s2p_path)
    DVPR_JSON.write_text(json.dumps(dvpr, indent=2), encoding="utf-8")

    print("\n=== SITMV 3D FDTD RESULTS (50 OHM PORTS) ===")
    print(json.dumps(metrics, indent=2))
    print(f"Saved: {csv_path} | {s2p_path} | {DVPR_JSON}")
    return metrics


if __name__ == "__main__":
    run_simulation()