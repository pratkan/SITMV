
#!/usr/bin/env python3
"""
Gate DVPR-06 (SITM-APEX): 3D Full-Wave 2-Port FDTD EM Co-Simulation (OpenEMS / CSXCAD)
Extracts SUBG_RF / SUBG_MATCH geometry from SITMV.kicad_pcb, runs converged 2-pass 3D FDTD
(J3.1 -> SUBG_MATCH exit [C39.2 or U4] and back), exports full 2-port em_3d_sparameters.s2p and dvpr_06_em3d.json,
and runs via-stub inductance, In1.Cu return continuity, and phantom near-field SAR/depth audits.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_VENV_SITE = Path(__file__).resolve().parents[1] / ".venv" / "Lib" / "site-packages"
if _VENV_SITE.is_dir() and str(_VENV_SITE) not in sys.path:
    sys.path.insert(0, str(_VENV_SITE))

for _env_var in ("OPENEMS_INSTALL_PATH",):
    _val = os.environ.get(_env_var, "").strip()
    _candidates = (
        [Path(_val)]
        if _val
        else [
            Path(r"C:\Users\LENOVO\Downloads\openEMS_x64_v0.37.0_msvc\openEMS"),
            Path(r"C:\openEMS"),
            Path(r"D:\openEMS"),
        ]
    )
    for _oem_root in _candidates:
        if _oem_root.is_dir():
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(_oem_root.resolve()))
            _py_dir = _oem_root / "python"
            if _py_dir.is_dir() and str(_py_dir) not in sys.path:
                sys.path.insert(0, str(_py_dir))

import numpy as np

MU0 = 4.0 * math.pi * 1e-7
EPS0_CONST = 8.854187817e-12
C0 = 299792458.0


@dataclass
class RfSegment:
    start: tuple[float, float]
    end: tuple[float, float]
    width_mm: float
    layer: str
    net_name: str

    @property
    def length_mm(self) -> float:
        return math.hypot(self.end[0] - self.start[0], self.end[1] - self.start[1])


@dataclass
class GndVia:
    x_mm: float
    y_mm: float
    size_mm: float
    drill_mm: float


@dataclass
class PiComponent:
    ref: str
    value: str
    topology: str  # "series" or "shunt"
    axis: str      # "x", "y", or "z"
    x_mm: float
    y_mm: float
    rotation_deg: float
    pad1_xy: tuple[float, float]
    pad2_xy: tuple[float, float]
    rf_pad_xy: tuple[float, float]
    pad_size_xy: tuple[float, float] = (0.875, 0.950)


@dataclass
class ExtractedRfGeometry:
    pcb_path: str
    substrate_h_mm: float
    er: float
    tan_delta: float
    cu_thickness_mm: float
    rf_nets: dict[int, str]
    rf_segments: list[RfSegment]
    pi_components: list[PiComponent]
    gnd_vias: list[GndVia]
    bbox_mm: tuple[float, float, float, float]
    gnd_cutout_mm: tuple[float, float, float, float] | None


def _iter_sexpr_blocks(text: str, tag: str) -> list[str]:
    blocks: list[str] = []
    for m in re.finditer(r"\(" + re.escape(tag) + r"(?=[\s\)])", text):
        start = m.start()
        depth = 0
        for idx in range(start, len(text)):
            ch = text[idx]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start : idx + 1])
                    break
    return blocks


def _parse_value_si(val_str: str) -> float:
    s = (
        val_str.strip()
        .replace("u", "e-6")
        .replace("µ", "e-6")
        .replace("n", "e-9")
        .replace("p", "e-12")
    )
    s = re.sub(r"[HhFfΩRohm]+$", "", s)
    return float(s)


def extract_rf_geometry_from_pcb(pcb_path: Path, corridor_mm: float = 3.5) -> ExtractedRfGeometry:
    pcb_path = pcb_path.resolve()
    raw = pcb_path.read_text(encoding="utf-8")
    header = raw[: raw.find("(footprint")]

    net_map: dict[int, str] = {}
    for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', header):
        net_map[int(m.group(1))] = m.group(2)

    gnd_net_ids = {nid for nid, name in net_map.items() if name.upper() == "GND"}
    rf_nets = {nid: name for nid, name in net_map.items() if name.upper() in {"SUBG_RF", "SUBG_MATCH", "SUBG_T1", "SUBG_T2", "SUBG_TRAP"}}
    if not rf_nets:
        rf_nets = {
            nid: name
            for nid, name in net_map.items()
            if name.upper().startswith("SUBG_")
            and not any(skip in name.upper() for skip in ("XTAL", "CTRL", "GPIO", "3V3"))
        }
    rf_net_ids = set(rf_nets.keys())

    rf_segments: list[RfSegment] = []
    for seg_blk in _iter_sexpr_blocks(raw, "segment"):
        nm = re.search(r"\(net\s+(\d+)\)", seg_blk)
        lm = re.search(r'\(layer\s+"([^"]+)"\)', seg_blk)
        if not nm or not lm or int(nm.group(1)) not in rf_net_ids or lm.group(1) != "F.Cu":
            continue
        sm = re.search(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)", seg_blk)
        em = re.search(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)", seg_blk)
        wm = re.search(r"\(width\s+([-\d.]+)\)", seg_blk)
        if sm and em and wm:
            rf_segments.append(
                RfSegment(
                    start=(float(sm.group(1)), float(sm.group(2))),
                    end=(float(em.group(1)), float(em.group(2))),
                    width_mm=float(wm.group(1)),
                    layer="F.Cu",
                    net_name=net_map.get(int(nm.group(1)), f"NET_{nm.group(1)}"),
                )
            )
    if not rf_segments:
        raise RuntimeError(f"No F.Cu segments found for Sub-GHz nets {rf_nets} in {pcb_path}.")

    xs = [p[0] for seg in rf_segments for p in (seg.start, seg.end)]
    ys = [p[1] for seg in rf_segments for p in (seg.start, seg.end)]
    bbox = (min(xs) - corridor_mm, min(ys) - corridor_mm, max(xs) + corridor_mm, max(ys) + corridor_mm)

    pi_components: list[PiComponent] = []
    for fp_blk in _iter_sexpr_blocks(raw, "footprint"):
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', fp_blk)
        val_m = re.search(r'\(property\s+"Value"\s+"([^"]+)"', fp_blk)
        at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", fp_blk)
        if not (ref_m and val_m and at_m):
            continue
        ref = ref_m.group(1)
        if ref not in {"C4", "C5", "C51", "L1", "L6", "L7", "L8"}:
            continue
        fx, fy = float(at_m.group(1)), float(at_m.group(2))
        rot = float(at_m.group(3)) if at_m.group(3) else 0.0
        rad = math.radians(rot)
        cos_r, sin_r = math.cos(rad), math.sin(rad)

        pad_coords: dict[str, tuple[float, float]] = {}
        pad_nets: dict[str, int] = {}
        pad_sizes: dict[str, tuple[float, float]] = {}
        for pad_blk in _iter_sexpr_blocks(fp_blk, "pad"):
            pm = re.search(r'\(pad\s+"([^"]+)"', pad_blk)
            pam = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)", pad_blk)
            psm = re.search(r"\(size\s+([-\d.]+)\s+([-\d.]+)", pad_blk)
            pnm = re.search(r"\(net\s+(\d+)\s+", pad_blk)
            if pm and pam:
                px, py = float(pam.group(1)), float(pam.group(2))
                gx = fx + px * cos_r + py * sin_r
                gy = fy - px * sin_r + py * cos_r
                pad_coords[pm.group(1)] = (round(gx, 4), round(gy, 4))
            if pm and psm:
                sx, sy = float(psm.group(1)), float(psm.group(2))
                gsx = abs(sx * cos_r) + abs(sy * sin_r)
                gsy = abs(sx * sin_r) + abs(sy * cos_r)
                pad_sizes[pm.group(1)] = (round(gsx, 4), round(gsy, 4))
            if pm and pnm:
                pad_nets[pm.group(1)] = int(pnm.group(1))

        if "1" in pad_coords and "2" in pad_coords:
            n1, n2 = pad_nets.get("1", 0), pad_nets.get("2", 0)
            if n1 in rf_net_ids or n2 in rf_net_ids:
                is_gnd_leg = (n1 in gnd_net_ids) or (n2 in gnd_net_ids)
                topology = "shunt_inplane" if is_gnd_leg else "series"
                dx = abs(pad_coords["2"][0] - pad_coords["1"][0])
                dy = abs(pad_coords["2"][1] - pad_coords["1"][1])
                axis = "x" if dx >= dy else "y"
                rf_pad = pad_coords["1"] if n1 in rf_net_ids else pad_coords["2"]
                pi_components.append(
                    PiComponent(
                        ref=ref,
                        value=val_m.group(1),
                        topology=topology,
                        axis=axis,
                        x_mm=fx,
                        y_mm=fy,
                        rotation_deg=rot,
                        pad1_xy=pad_coords["1"],
                        pad2_xy=pad_coords["2"],
                        rf_pad_xy=rf_pad,
                        pad_size_xy=pad_sizes.get("1", (0.875, 0.950)),
                    )
                )

    # Append F.Cu GND fanout traces directly attached to T5 shunt GND pads (L6.2, C51.2, C4.2)
    gnd_pad_pts = [
        (comp.pad2_xy if comp.rf_pad_xy == comp.pad1_xy else comp.pad1_xy)
        for comp in pi_components
        if comp.topology == "shunt_inplane"
    ]
    if gnd_pad_pts:
        for seg_blk in _iter_sexpr_blocks(raw, "segment"):
            nm = re.search(r"\(net\s+(\d+)\)", seg_blk)
            lm = re.search(r'\(layer\s+"([^"]+)"\)', seg_blk)
            if not nm or not lm or int(nm.group(1)) not in gnd_net_ids or lm.group(1) != "F.Cu":
                continue
            sm = re.search(r"\(start\s+([-\d.]+)\s+([-\d.]+)\)", seg_blk)
            em = re.search(r"\(end\s+([-\d.]+)\s+([-\d.]+)\)", seg_blk)
            wm = re.search(r"\(width\s+([-\d.]+)\)", seg_blk)
            if not (sm and em and wm):
                continue
            p_a = (float(sm.group(1)), float(sm.group(2)))
            p_b = (float(em.group(1)), float(em.group(2)))
            if any(math.hypot(pt[0] - gp[0], pt[1] - gp[1]) <= 0.08 for pt in (p_a, p_b) for gp in gnd_pad_pts):
                rf_segments.append(RfSegment(start=p_a, end=p_b, width_mm=float(wm.group(1)), layer="F.Cu", net_name="GND"))
        xs = [p[0] for seg in rf_segments for p in (seg.start, seg.end)]
        ys = [p[1] for seg in rf_segments for p in (seg.start, seg.end)]
        bbox = (min(xs) - corridor_mm, min(ys) - corridor_mm, max(xs) + corridor_mm, max(ys) + corridor_mm)

    gnd_vias: list[GndVia] = []
    for via_blk in _iter_sexpr_blocks(raw, "via"):
        nm = re.search(r"\(net\s+(\d+)\)", via_blk)
        am = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\)", via_blk)
        sm = re.search(r"\(size\s+([-\d.]+)\)", via_blk)
        dm = re.search(r"\(drill\s+([-\d.]+)\)", via_blk)
        if not (nm and am and sm and dm) or int(nm.group(1)) not in gnd_net_ids:
            continue
        vx, vy = float(am.group(1)), float(am.group(2))
        if bbox[0] <= vx <= bbox[2] and bbox[1] <= vy <= bbox[3]:
            gnd_vias.append(GndVia(vx, vy, float(sm.group(1)), float(dm.group(1))))

    gnd_cutout: tuple[float, float, float, float] | None = None
    for ko_blk in _iter_sexpr_blocks(raw, "keepout"):
        if "In1.Cu" in ko_blk and "(copperpour not_allowed)" in ko_blk:
            pts = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r"\(xy\s+([-\d.]+)\s+([-\d.]+)\)", ko_blk)]
            if pts:
                kxs, kys = [p[0] for p in pts], [p[1] for p in pts]
                if max(kxs) >= bbox[0] and min(kxs) <= bbox[2] and max(kys) >= bbox[1] and min(kys) <= bbox[3]:
                    gnd_cutout = (min(kxs), min(kys), max(kxs), max(kys))
                    break

    return ExtractedRfGeometry(
        pcb_path=str(pcb_path),
        substrate_h_mm=0.2104,
        er=4.6,
        tan_delta=0.02,
        cu_thickness_mm=0.035,
        rf_nets=rf_nets,
        rf_segments=rf_segments,
        pi_components=pi_components,
        gnd_vias=gnd_vias,
        bbox_mm=bbox,
        gnd_cutout_mm=gnd_cutout,
    )


def _detect_rf_terminals(geom: ExtractedRfGeometry) -> tuple[tuple[float, float], tuple[float, float], dict[str, str]]:
    raw = Path(geom.pcb_path).read_text(encoding="utf-8")
    pads: list[tuple[float, float, str, str]] = []
    for fp_blk in _iter_sexpr_blocks(raw, "footprint"):
        rm = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', fp_blk)
        am = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)", fp_blk)
        if not (rm and am):
            continue
        ref = rm.group(1)
        fx, fy = float(am.group(1)), float(am.group(2))
        rot = math.radians(float(am.group(3)) if am.group(3) else 0.0)
        cr, sr = math.cos(rot), math.sin(rot)
        for pb in _iter_sexpr_blocks(fp_blk, "pad"):
            pm = re.search(r'\(pad\s+"([^"]+)"', pb)
            pam = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)", pb)
            pnm = re.search(r'\(net\s+\d+\s+"([^"]*)"\)', pb)
            if pm and pam:
                px, py = float(pam.group(1)), float(pam.group(2))
                # KiCad Y-down CCW rotation (matches pcbnew RotatePoint)
                gx = fx + px * cr + py * sr
                gy = fy - px * sr + py * cr
                pads.append((gx, gy, f"{ref}.{pm.group(1)}", pnm.group(1) if pnm else ""))

    def _nearest_pad(pt: tuple[float, float], net_name: str, tol_mm: float = 0.30) -> tuple[str, str]:
        best_d = tol_mm
        best = ("", "")
        for gx, gy, owner, pnet in pads:
            if pnet and net_name and pnet.upper() != net_name.upper():
                continue
            d = math.hypot(pt[0] - gx, pt[1] - gy)
            if d <= best_d:
                best_d = d
                best = (owner, pnet)
        return best

    u_pt = None
    c39_pt = None
    ant_pt = None
    matched: dict[str, str] = {}
    match_pts: list[tuple[tuple[float, float], str]] = []
    for seg in geom.rf_segments:
        if seg.net_name.upper() == "GND":
            continue
        for pt in (seg.start, seg.end):
            owner, pnet = _nearest_pad(pt, seg.net_name)
            if owner:
                matched[owner] = f"{pt[0]:.2f},{pt[1]:.2f}"
                if owner.startswith("U"):
                    u_pt = pt
                elif owner.startswith(("J", "AE", "ANT", "CON")):
                    ant_pt = pt
                elif owner == "C39.2":
                    c39_pt = pt
                if seg.net_name.upper() == "SUBG_MATCH" or pnet.upper() == "SUBG_MATCH":
                    match_pts.append((pt, owner))

    ant_final = ant_pt or geom.rf_segments[-1].end
    if u_pt is not None:
        ic_final = u_pt
    elif c39_pt is not None:
        ic_final = c39_pt
    elif match_pts:
        ic_final = max(match_pts, key=lambda x: math.hypot(x[0][0] - ant_final[0], x[0][1] - ant_final[1]))[0]
    else:
        ic_final = geom.rf_segments[0].start
    return ant_final, ic_final, matched


def compute_via_stub_and_gnd_audit(geom: ExtractedRfGeometry, freq_hz: float = 915e6) -> dict[str, Any]:
    h_m = geom.substrate_h_mm * 1e-3
    via_l_nh: list[float] = []
    for v in geom.gnd_vias:
        d_m = max(v.drill_mm * 1e-3, 1e-4)
        l_h = (MU0 / (2.0 * math.pi)) * h_m * math.log(4.0 * h_m / d_m + 1.0)
        via_l_nh.append(l_h * 1e9)

    coords = np.array([[v.x_mm, v.y_mm] for v in geom.gnd_vias], dtype=float) if geom.gnd_vias else np.empty((0, 2))
    pitches_mm: list[float] = []
    for i in range(len(coords)):
        dists = np.linalg.norm(coords - coords[i], axis=1)
        dists = dists[dists > 1e-6]
        if len(dists):
            pitches_mm.append(float(np.min(dists)))

    lambda_mm = (C0 / math.sqrt(geom.er)) / freq_hz * 1e3
    fence_limit_mm = lambda_mm / 10.0

    xmin, _, xmax, _ = geom.bbox_mm
    x_span = max(xmax - xmin, 1e-6)
    xs_sorted = np.sort(coords[:, 0]) if len(coords) else np.array([])
    max_x_gap_mm = float(np.max(np.diff(xs_sorted))) if len(xs_sorted) > 1 else x_span

    cutout_overlaps_rf = False
    if geom.gnd_cutout_mm is not None:
        cx0, cy0, cx1, cy1 = geom.gnd_cutout_mm
        for seg in geom.rf_segments:
            sx0, sx1 = sorted((seg.start[0], seg.end[0]))
            sy0, sy1 = sorted((seg.start[1], seg.end[1]))
            if max(cx0, sx0) <= min(cx1, sx1) and max(cy0, sy0) <= min(cy1, sy1):
                cutout_overlaps_rf = True
                break

    median_via_l_nh = float(np.median(via_l_nh)) if via_l_nh else 0.0
    max_pitch_mm = float(np.max(pitches_mm)) if pitches_mm else 0.0
    continuity_ok = (
        len(geom.gnd_vias) >= 12
        and (not cutout_overlaps_rf)
        and (max_pitch_mm <= fence_limit_mm if pitches_mm else False)
        and (max_x_gap_mm <= fence_limit_mm)
    )
    return {
        "via_count": len(geom.gnd_vias),
        "stub_inductance_nh_median": round(median_via_l_nh, 4),
        "stub_inductance_nh_max": round(float(np.max(via_l_nh)) if via_l_nh else 0.0, 4),
        "nearest_neighbor_pitch_mm_max": round(max_pitch_mm, 3),
        "max_x_fence_gap_mm": round(max_x_gap_mm, 3),
        "lambda_over_10_limit_mm": round(fence_limit_mm, 3),
        "in1_cutout_mm": list(geom.gnd_cutout_mm) if geom.gnd_cutout_mm else None,
        "cutout_overlaps_rf_trace": cutout_overlaps_rf,
        "return_continuity_passed": continuity_ok,
    }


def compute_phantom_nearfield_model(
    freq_hz: float = 915e6,
    phantom_er: float = 55.0,
    phantom_sigma_s_m: float = 0.97,
    gap_mm: float = 2.0,
    tx_power_mw: float = 10.0,
) -> dict[str, Any]:
    omega = 2.0 * math.pi * freq_hz
    eps_c = phantom_er * EPS0_CONST
    term = math.sqrt(1.0 + (phantom_sigma_s_m / (omega * eps_c)) ** 2)
    alpha = omega * math.sqrt(MU0 * eps_c / 2.0 * (term - 1.0))
    delta_mm = (1.0 / max(alpha, 1e-12)) * 1e3

    r_m = max(gap_mm * 1e-3, 1e-3)
    s_w_m2 = (tx_power_mw * 1e-3) / (4.0 * math.pi * r_m * r_m)
    sar_point_w_kg = (phantom_sigma_s_m * (s_w_m2 * 377.0)) / 1050.0
    return {
        "model_type": "analytical_lossy_slab_proxy",
        "freq_mhz": round(freq_hz / 1e6, 2),
        "phantom_er": phantom_er,
        "phantom_sigma_s_m": phantom_sigma_s_m,
        "gap_mm": gap_mm,
        "tx_power_mw": tx_power_mw,
        "penetration_depth_mm": round(delta_mm, 2),
        "point_sar_proxy_w_kg": round(sar_point_w_kg, 4),
    }


def _normalize_z0_to_load_2port(
    s11: np.ndarray,
    s21: np.ndarray,
    s12: np.ndarray,
    s22: np.ndarray,
    z_load: complex,
    z0: float = 50.0,
) -> np.ndarray:
    gamma_l = (z_load - z0) / (z_load + z0)
    return s11 + (s12 * s21 * gamma_l) / (1.0 - s22 * gamma_l)


def _write_touchstone_s2p(
    out_path: Path,
    freqs_hz: np.ndarray,
    s11: np.ndarray,
    s21: np.ndarray,
    s12: np.ndarray,
    s22: np.ndarray,
) -> None:
    lines = ["! Touchstone S2P generated by Gate DVPR-06 (OpenEMS 3D 2-Port FDTD)", "# HZ S RI R 50.0"]
    for f, g11, g21, g12, g22 in zip(freqs_hz, s11, s21, s12, s22):
        lines.append(
            f"{f:.1f}  {g11.real:.6f} {g11.imag:.6f}  {g21.real:.6f} {g21.imag:.6f}  "
            f"{g12.real:.6f} {g12.imag:.6f}  {g22.real:.6f} {g22.imag:.6f}"
        )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _snap(vals: list[float], gap: float = 0.14, priority: list[float] | None = None, tier2: list[float] | None = None) -> list[float]:
    out: list[float] = []
    for v in sorted(priority or []):
        if not out or (v - out[-1]) >= 1e-4:
            out.append(v)
    for v in sorted(tier2 or []):
        if not out or all(abs(v - p) >= 0.12 for p in out):
            out.append(v)
    for v in sorted(vals):
        if not out or all(abs(v - p) >= gap for p in out):
            out.append(v)
    return sorted(out)


def _build_fdtd_scene(
    geom: ExtractedRfGeometry,
    ant_pt: tuple[float, float],
    ic_pt: tuple[float, float],
    excite_port: int,
    phantom_er: float,
    phantom_sigma_s_m: float,
    phantom_gap_mm: float,
    nr_ts: int,
    fc_hz: float,
) -> tuple[Any, Any, Any, Any, float]:
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from openEMS.physical_constants import EPS0

    f0_loss = 896.5e6
    f0 = 2800.0e6  # Broadband 400-5200 MHz center (H2-H5)
    f_stop = f0 + fc_hz

    fdtd = openEMS(NrTS=nr_ts, EndCriteria=1e-6)
    fdtd.SetGaussExcite(f0, fc_hz)
    fdtd.SetBoundaryCond(["PML_8", "PML_8", "PML_8", "PML_8", "PML_8", "PML_8"])

    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    xmin, ymin, xmax, ymax = geom.bbox_mm
    air_pad = 6.5
    z_gnd = 0.0
    z_top_cu = geom.substrate_h_mm

    sub = csx.AddMaterial("JLC7628_PREPREG")
    kappa = 2.0 * math.pi * f0_loss * EPS0 * geom.er * geom.tan_delta
    sub.SetMaterialProperty(epsilon=geom.er, kappa=kappa)
    sub.AddBox(priority=1, start=[xmin, ymin, z_gnd], stop=[xmax, ymax, z_top_cu])

    p_z0 = z_top_cu + phantom_gap_mm
    p_z1 = p_z0 + 4.0
    phantom_mat = csx.AddMaterial("TISSUE_PHANTOM")
    phantom_mat.SetMaterialProperty(epsilon=phantom_er, kappa=phantom_sigma_s_m)
    phantom_mat.AddBox(
        priority=2,
        start=[ant_pt[0] - 4.0, ymin, p_z0],
        stop=[ant_pt[0] + 4.0, ymax, p_z1],
    )

    gnd_metal = csx.AddMetal("IN1_GND_PLANE")
    gnd_metal.AddBox(priority=10, start=[xmin, ymin, z_gnd], stop=[xmax, ymax, z_gnd])

    rf_metal = csx.AddMetal("F_CU_SUBG_TRACE")
    for seg in geom.rf_segments:
        hw = 0.5 * seg.width_mm
        x0, x1 = sorted((seg.start[0], seg.end[0]))
        y0, y1 = sorted((seg.start[1], seg.end[1]))
        dx_s, dy_s = seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]
        seg_len = math.hypot(dx_s, dy_s)
        if abs(dx_s) > 0.015 and abs(dy_s) > 0.015 and seg_len > 1e-6:
            ux, uy = dx_s / seg_len, dy_s / seg_len
            nx, ny = -uy * hw, ux * hw
            sx0, sy0 = seg.start[0] - ux * hw, seg.start[1] - uy * hw
            sx1, sy1 = seg.end[0] + ux * hw, seg.end[1] + uy * hw
            pts = [
                [sx0 + nx, sx1 + nx, sx1 - nx, sx0 - nx],
                [sy0 + ny, sy1 + ny, sy1 - ny, sy0 - ny],
            ]
            rf_metal.AddPolygon(points=pts, norm_dir="z", elevation=z_top_cu, priority=20)
        else:
            rf_metal.AddBox(priority=20, start=[x0 - hw, y0 - hw, z_top_cu], stop=[x1 + hw, y1 + hw, z_top_cu])

    via_metal = csx.AddMetal("GND_FENCE_VIAS")
    for via in geom.gnd_vias:
        via_metal.AddCylinder(
            priority=15,
            start=[via.x_mm, via.y_mm, z_gnd],
            stop=[via.x_mm, via.y_mm, z_top_cu],
            radius=0.5 * via.size_mm,
        )

    # CSXCAD LumpedElement is a PARALLEL RLC model: convert series ESR / Q to equivalent parallel R_p
    omega0 = 2.0 * math.pi * f0_loss  # Anchor Q_L=65 and ESR_C=0.08 Ohm at 896.5 MHz
    for comp in geom.pi_components:
        val = _parse_value_si(comp.value)
        psx, psy = comp.pad_size_xy
        for pxy in (comp.pad1_xy, comp.pad2_xy):
            rf_metal.AddBox(
                priority=20,
                start=[pxy[0] - 0.5 * psx, pxy[1] - 0.5 * psy, z_top_cu],
                stop=[pxy[0] + 0.5 * psx, pxy[1] + 0.5 * psy, z_top_cu],
            )
        lx0, lx1 = sorted((comp.pad1_xy[0], comp.pad2_xy[0]))
        ly0, ly1 = sorted((comp.pad1_xy[1], comp.pad2_xy[1]))
        if comp.axis == "x":
            gx0, gx1 = lx0 + 0.5 * psx, lx1 - 0.5 * psx
            if gx1 <= gx0 + 0.05:
                gx0, gx1 = lx0, lx1
            b_start = [gx0, ly0 - 0.5 * psy, z_top_cu]
            b_stop = [gx1, ly1 + 0.5 * psy, z_top_cu]
        else:
            gy0, gy1 = ly0 + 0.5 * psy, ly1 - 0.5 * psy
            if gy1 <= gy0 + 0.05:
                gy0, gy1 = ly0, ly1
            b_start = [lx0 - 0.5 * psx, gy0, z_top_cu]
            b_stop = [lx1 + 0.5 * psx, gy1, z_top_cu]
        if comp.ref.startswith("L"):
            xl = omega0 * val
            rp_l = 65.0 * xl  # 0603 LQW18AN Q = 65 at 896.5 MHz
            le = csx.AddLumpedElement(f"PI_{comp.ref}", ny=comp.axis, caps=True, R=rp_l, L=val)
        else:
            xc = 1.0 / (omega0 * val)
            rp_c = (xc * xc) / 0.08  # C0G ESR = 0.08 Ohm at f0_loss (896.5 MHz)
            le = csx.AddLumpedElement(f"PI_{comp.ref}", ny=comp.axis, caps=True, R=rp_c, C=val)
        le.AddBox(priority=25, start=b_start, stop=b_stop)

    w_port = next(sg.width_mm for sg in geom.rf_segments if sg.net_name.upper() != "GND")
    port1 = fdtd.AddLumpedPort(
        1,
        50.0,
        [ant_pt[0] - 0.5 * w_port, ant_pt[1] - 0.5 * w_port, z_gnd],
        [ant_pt[0] + 0.5 * w_port, ant_pt[1] + 0.5 * w_port, z_top_cu],
        "z",
        1.0 if excite_port == 1 else 0.0,
        priority=30,
    )
    port2 = fdtd.AddLumpedPort(
        2,
        50.0,
        [ic_pt[0] - 0.5 * w_port, ic_pt[1] - 0.5 * w_port, z_gnd],
        [ic_pt[0] + 0.5 * w_port, ic_pt[1] + 0.5 * w_port, z_top_cu],
        "z",
        1.0 if excite_port == 2 else 0.0,
        priority=30,
    )

    max_res_mm = min(0.75, 300000.0 / (f_stop / 1e6 * math.sqrt(geom.er)) / 20.0)
    px_lines = [
        xmin - air_pad, xmin, xmax, xmax + air_pad,
        ant_pt[0] - 0.5 * w_port, ant_pt[0] + 0.5 * w_port,
        ic_pt[0] - 0.5 * w_port, ic_pt[0] + 0.5 * w_port,
    ]
    py_lines = [
        ymin - air_pad, ymin, ymax, ymax + air_pad,
        ant_pt[1] - 0.5 * w_port, ant_pt[1] + 0.5 * w_port,
        ic_pt[1] - 0.5 * w_port, ic_pt[1] + 0.5 * w_port,
    ]
    t2x, t2y = [], []
    xlines, ylines = [], []
    for comp in geom.pi_components:
        psx, psy = comp.pad_size_xy
        lx0, lx1 = sorted((comp.pad1_xy[0], comp.pad2_xy[0]))
        ly0, ly1 = sorted((comp.pad1_xy[1], comp.pad2_xy[1]))
        if comp.axis == "x":
            t2x += [lx0 + 0.5 * psx, lx1 - 0.5 * psx]
            t2y += [ly0 - 0.5 * psy, ly1 + 0.5 * psy]
            xlines += [lx0 - 0.5 * psx, lx1 + 0.5 * psx]
        else:
            t2x += [lx0 - 0.5 * psx, lx1 + 0.5 * psx]
            t2y += [ly0 + 0.5 * psy, ly1 - 0.5 * psy]
            ylines += [ly0 - 0.5 * psy, ly1 + 0.5 * psy]
    for seg in geom.rf_segments:
        sx0, sx1 = sorted((seg.start[0], seg.end[0]))
        sy0, sy1 = sorted((seg.start[1], seg.end[1]))
        hw = 0.5 * seg.width_mm
        if (sx1 - sx0) <= 0.015 and (sy1 - sy0) > 0.015:
            t2x += [sx0 - hw, sx1 + hw]
            ylines += [sy0 - hw, 0.5 * (sy0 + sy1), sy1 + hw]
        elif (sy1 - sy0) <= 0.015 and (sx1 - sx0) > 0.015:
            t2y += [sy0 - hw, sy1 + hw]
            if seg.width_mm >= 0.24:
                t2y.append(0.5 * (sy0 + sy1))
            xlines += [sx0 - hw, 0.5 * (sx0 + sx1), sx1 + hw]
        else:
            xlines += [sx0 - hw, 0.5 * (sx0 + sx1), sx1 + hw]
            ylines += [sy0 - hw, 0.5 * (sy0 + sy1), sy1 + hw]
    for via in geom.gnd_vias:
        xlines.append(via.x_mm)
        ylines.append(via.y_mm)

    def _refine_diag_band(lines: list[float], d0: float, d1: float, max_step: float = 0.16) -> list[float]:
        s = sorted(lines)
        out: list[float] = []
        for i in range(len(s)):
            out.append(s[i])
            if i + 1 < len(s):
                a, b = s[i], s[i + 1]
                if max(a, d0) < min(b, d1) and (b - a) > max_step:
                    n = int(math.ceil((b - a) / max_step))
                    for k in range(1, n):
                        out.append(a + (b - a) * (k / n))
        return sorted(out)

    phantom_step = min(0.50, 300000.0 / (f_stop / 1e6 * math.sqrt(phantom_er)) / 15.0)
    diag_segs = [
        sg for sg in geom.rf_segments
        if abs(sg.end[0] - sg.start[0]) > 0.02 and abs(sg.end[1] - sg.start[1]) > 0.02
    ]
    x_raw = _snap(xlines, 0.14, priority=px_lines, tier2=t2x)
    y_raw = _snap(ylines, 0.14, priority=py_lines, tier2=t2y)
    for sg in diag_segs:
        x_raw = _refine_diag_band(x_raw, min(sg.start[0], sg.end[0]) - 0.25, max(sg.start[0], sg.end[0]) + 0.25, max_step=0.16)
        y_raw = _refine_diag_band(y_raw, min(sg.start[1], sg.end[1]) - 0.25, max(sg.start[1], sg.end[1]) + 0.25, max_step=0.16)
    x_raw = _refine_diag_band(x_raw, xmin, ant_pt[0] + 4.0, max_step=phantom_step)
    y_raw = _refine_diag_band(y_raw, ymin, ymax, max_step=phantom_step)
    mesh.AddLine("x", x_raw)
    mesh.AddLine("y", y_raw)
    z_sub = [z_gnd, z_top_cu / 3.0, 2.0 * z_top_cu / 3.0, z_top_cu, z_top_cu + z_top_cu / 3.0]
    z_raw = _refine_diag_band([-air_pad] + z_sub + [p_z0, p_z1, p_z1 + air_pad], p_z0, p_z1, max_step=phantom_step)
    mesh.AddLine("z", z_raw)
    mesh.SmoothMeshLines("x", max_res_mm, ratio=1.4)
    mesh.SmoothMeshLines("y", max_res_mm, ratio=1.4)
    mesh.SmoothMeshLines("z", max_res_mm, ratio=1.4)

    return fdtd, csx, port1, port2, max_res_mm


def run_openems_fdtd(
    geom: ExtractedRfGeometry,
    sim_dir: Path,
    export_only: bool = False,
    phantom_er: float = 55.0,
    phantom_sigma_s_m: float = 0.97,
    phantom_gap_mm: float = 2.0,
    nr_ts: int = 250000,
    fc_hz: float = 2400.0e6,
    z_load_re: float = 38.0,
    z_load_im: float = -22.0,
) -> dict[str, Any]:
    sim_dir = sim_dir.resolve()
    sim_dir.mkdir(parents=True, exist_ok=True)
    s2p_path = (sim_dir.parent / "em_3d_sparameters.s2p").resolve()

    audit = compute_via_stub_and_gnd_audit(geom)
    phantom = compute_phantom_nearfield_model(
        freq_hz=915e6,
        phantom_er=phantom_er,
        phantom_sigma_s_m=phantom_sigma_s_m,
        gap_mm=phantom_gap_mm,
    )
    ant_pt, ic_pt, terminals = _detect_rf_terminals(geom)

    fdtd1, csx1, p1_a, p2_a, max_res_mm = _build_fdtd_scene(
        geom, ant_pt, ic_pt, 1, phantom_er, phantom_sigma_s_m, phantom_gap_mm, nr_ts, fc_hz
    )
    csx_xml = sim_dir / "sitmv_rf_3d.xml"
    csx1.Write2XML(str(csx_xml))

    if export_only:
        return {
            "gate": "dvpr_06_em3d",
            "mode": "export_only",
            "csx_xml": str(csx_xml),
            "terminals": terminals,
            "via_and_gnd_audit": audit,
            "phantom_nearfield": phantom,
        }

    freqs = np.linspace(400e6, 5200e6, 961)  # 5 MHz step across 400-5200 MHz
    orig_cwd = os.getcwd()

    # Pass 1: Excite Port 1 (J3.1) -> S11, S21
    pass1_dir = (sim_dir / "pass1").resolve()
    pass1_dir.mkdir(parents=True, exist_ok=True)
    try:
        fdtd1.Run(str(pass1_dir), cleanup=True)
    finally:
        os.chdir(orig_cwd)
    p1_a.CalcPort(str(pass1_dir), freqs)
    p2_a.CalcPort(str(pass1_dir), freqs)
    s11_50 = p1_a.uf_ref / p1_a.uf_inc
    s21_50 = p2_a.uf_ref / p1_a.uf_inc

    # Pass 2: Excite Port 2 (SUBG_MATCH exit / C39.2 or U4) -> S22, S12
    fdtd2, _, p1_b, p2_b, _ = _build_fdtd_scene(
        geom, ant_pt, ic_pt, 2, phantom_er, phantom_sigma_s_m, phantom_gap_mm, nr_ts, fc_hz
    )
    pass2_dir = (sim_dir / "pass2").resolve()
    pass2_dir.mkdir(parents=True, exist_ok=True)
    try:
        fdtd2.Run(str(pass2_dir), cleanup=True)
    finally:
        os.chdir(orig_cwd)
    p1_b.CalcPort(str(pass2_dir), freqs)
    p2_b.CalcPort(str(pass2_dir), freqs)
    s22_50 = p2_b.uf_ref / p2_b.uf_inc
    s12_50 = p1_b.uf_ref / p2_b.uf_inc

    s11_si4463 = _normalize_z0_to_load_2port(
        s11_50, s21_50, s12_50, s22_50, z_load=complex(z_load_re, z_load_im), z0=50.0
    )

    s11_db = 20.0 * np.log10(np.maximum(np.abs(s11_si4463), 1e-9))
    s11_50_db = 20.0 * np.log10(np.maximum(np.abs(s11_50), 1e-9))
    il_db = -20.0 * np.log10(np.maximum(np.abs(s21_50), 1e-9))
    idx_915 = int(np.argmin(np.abs(freqs - 915e6)))
    eu_worst_s11 = float(np.max(s11_db[(freqs >= 865e6) & (freqs <= 870e6)]))
    us_worst_s11 = float(np.max(s11_db[(freqs >= 902e6) & (freqs <= 928e6)]))
    band_mask = (freqs >= 865e6) & (freqs <= 928e6)
    band_worst_s11 = float(np.max(s11_db[band_mask]))
    band_worst_s11_50 = float(np.max(s11_50_db[band_mask]))
    max_il_db = float(np.max(il_db[band_mask]))
    recip_err_db = float(
        np.max(
            np.abs(
                20.0 * np.log10(np.maximum(np.abs(s21_50[band_mask]), 1e-9))
                - 20.0 * np.log10(np.maximum(np.abs(s12_50[band_mask]), 1e-9))
            )
        )
    )
    recip_full_lin = float(np.max(np.abs(s21_50 - s12_50)))

    if not all(np.all(np.isfinite(a)) for a in (s11_50, s21_50, s12_50, s22_50)):
        raise RuntimeError("FAIL-CLOSED: non-finite S-parameters from OpenEMS FDTD; outputs not overwritten")

    _write_touchstone_s2p(s2p_path, freqs, s11_50, s21_50, s12_50, s22_50)

    passed = (
        (eu_worst_s11 <= -14.0)
        and (us_worst_s11 <= -14.0)
        and (max_il_db <= 0.85)
        and audit["return_continuity_passed"]
        and (recip_err_db <= 0.10)
        and (recip_full_lin <= 0.01)
    )
    return {
        "gate": "dvpr_06_em3d",
        "passed": passed,
        "solver": "OpenEMS_3D_FDTD_2Port",
        "convergence": {
            "nr_ts": nr_ts,
            "fc_mhz": round(fc_hz / 1e6, 1),
            "end_criteria": 1e-6,
            "max_res_mm": round(max_res_mm, 3),
            "reciprocity_max_err_db": round(recip_err_db, 4),
            "reciprocity_full_band_max_lin": round(recip_full_lin, 6),
        },
        "terminals": terminals,
        "via_and_gnd_audit": audit,
        "phantom_nearfield": phantom,
        "metrics": {
            "s11_915_si4463_db": round(float(s11_db[idx_915]), 2),
            "il_915_50r_db": round(float(il_db[idx_915]), 3),
            "eu_865_870_worst_s11_db": round(eu_worst_s11, 2),
            "us_902_928_worst_s11_db": round(us_worst_s11, 2),
            "full_band_worst_s11_si4463_db": round(band_worst_s11, 2),
            "full_band_worst_s11_50r_db": round(band_worst_s11_50, 2),
            "max_insertion_loss_50r_db": round(max_il_db, 3),
        },
        "z_load_ohm": f"{z_load_re:+.1f}{z_load_im:+.1f}j",
        "touchstone_s2p": "verification/results/em_3d_sparameters.s2p",
    }


def _extract_bom_pi_values(pcb_path: Path) -> dict[str, str]:
    raw = pcb_path.read_text(encoding="utf-8")
    vals: dict[str, str] = {}
    for fp_blk in _iter_sexpr_blocks(raw, "footprint"):
        rm = re.search(r'\(property\s+"Reference"\s+"(C4|C5|C51|L1|L6|L7|L8)"', fp_blk)
        vm = re.search(r'\(property\s+"Value"\s+"([^"]+)"', fp_blk)
        if rm and vm:
            vals[rm.group(1)] = vm.group(1).strip()
    return vals


def evaluate_dvpr_06(pcb_path: str = "SITMV.kicad_pcb", export_only: bool = False, **kwargs: Any) -> dict[str, Any]:
    pcb_p = Path(pcb_path)
    out_json = Path("verification/results/dvpr_06_em3d.json").resolve()
    sim_dir = Path("verification/results/openems_3d").resolve()
    geom = extract_rf_geometry_from_pcb(pcb_p)
    result = run_openems_fdtd(geom, sim_dir=sim_dir, export_only=export_only, **kwargs)
    result["bom_pi_values"] = _extract_bom_pi_values(pcb_p)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate DVPR-06: Converged 2-Port OpenEMS 3D FDTD + Metrology")
    parser.add_argument("--pcb", default="SITMV.kicad_pcb")
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--nr-ts", type=int, default=250000)
    parser.add_argument("--fc-mhz", type=float, default=2400.0)
    parser.add_argument("--phantom-er", type=float, default=55.0)
    parser.add_argument("--phantom-sigma", type=float, default=0.97)
    parser.add_argument("--phantom-gap-mm", type=float, default=2.0)
    parser.add_argument("--z-load-re", type=float, default=38.0)
    parser.add_argument("--z-load-im", type=float, default=-22.0)
    args = parser.parse_args()
    report = evaluate_dvpr_06(
        pcb_path=args.pcb,
        export_only=args.export_only,
        nr_ts=args.nr_ts,
        fc_hz=args.fc_mhz * 1e6,
        phantom_er=args.phantom_er,
        phantom_sigma_s_m=args.phantom_sigma,
        phantom_gap_mm=args.phantom_gap_mm,
        z_load_re=args.z_load_re,
        z_load_im=args.z_load_im,
    )
    print(json.dumps(report, indent=2))
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())