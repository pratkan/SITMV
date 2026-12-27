#!/usr/bin/env python3
"""Gate DVPR-09B (Tier 1): 3-Port OpenEMS FDTD Jacobian & Surface-vs-Deep Separability Proof.
-------------------------------------------------------------------------------------------
Runs 5 full-wave 3D FDTD simulations on a 100% FROZEN Cartesian mesh at 866.5 MHz (India WPC):
  1. base        : gap=2.0 mm, dry skin, nominal deep tissue (+ 0 dBm 1g/10g SAR check)
  2. +gap        : gap=2.5 mm (+0.5 mm air-gap lift)
  3. +sweat      : 0.5 mm conductive sweat film (eps_r=65.0, sigma=1.80 S/m) at z in [0, 0.5] mm
  4. +deep       : +10% dielectric shift in deep tissue box (z in [8, 28] mm forearm / [11, 31] mm cortical)
  5. blind_mixed : Simultaneous nonlinear FDTD test (gap=1.5 mm [-0.5], sweat=0.5, deep=0.5)

Outputs:
  - 6x3 real Jacobian J = d[Re/Im(S11, S21_short, S31_long)] / d[gap_mm, sweat, deep_10pct]
  - Singular values, condition number kappa(J), and deep-vs-surface subspace angle (deg)
  - Cramér-Rao noise floor linked to DVPR-10 (0.239 deg RMS / 0.025 dB)
  - Blind nonlinear 3D FDTD recovery vs. naive 1-port S31_long-only sensor
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
OUT_DIR = ROOT / "verification" / "results"
SIM_DIR = OUT_DIR / "openems_srvs_3port"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sim_em_3d_tissue_sar import (  # noqa: E402
    CORTICAL_LAYERS,
    _read_sar_h5,
    _setup_openems_dlls,
    compute_cube_sar_w_kg,
)

# 3-layer Forearm RMG stack (~866.5 MHz IT'IS / Gabriel values)
FOREARM_LAYERS = [
    {"name": "skin",        "z0": 0.0, "z1": 2.0,  "eps_r": 41.4, "sigma": 0.87, "rho": 1109.0},
    {"name": "fat",         "z0": 2.0, "z1": 5.0,  "eps_r": 5.5,  "sigma": 0.05, "rho": 911.0},
    {"name": "muscle_deep", "z0": 5.0, "z1": 46.0, "eps_r": 55.0, "sigma": 0.97, "rho": 1050.0},
]

SWEAT_FILM_PROPS = {"eps_r": 65.0, "sigma": 1.80, "rho": 1020.0}  # heavy saline sweat-hydrated top 0.5 mm


def _build_frozen_mesh_lines(layers: list[dict], ph_xy_half: float, sub_x_half: float, sub_y_half: float,
                             y_short: float, y_tx: float, y_long: float,
                             len_tx: float, len_short: float, len_long: float,
                             w_half: float, gap_half: float, deep_z: tuple[float, float],
                             res_xy: float) -> tuple[list[float], list[float], list[float]]:
    pad_xy, pad_z_top, pad_z_bot = 60.0, 60.0, 36.0
    ph_z_max = layers[-1]["z1"]

    x_key = [
        -ph_xy_half - pad_xy, -ph_xy_half, -sub_x_half,
        -0.5 * len_tx, -40.0, -0.5 * len_short, -gap_half, 0.0,
        +gap_half, +0.5 * len_short, +40.0, +0.5 * len_tx,
        +sub_x_half, +ph_xy_half, +ph_xy_half + pad_xy,
    ]
    x_core = list(np.arange(-sub_x_half, sub_x_half + 0.01, res_xy))
    x_lines = sorted({round(float(v), 4) for v in x_key + x_core})

    y_key = [
        -ph_xy_half - pad_xy, -ph_xy_half, -sub_y_half,
        y_short - w_half, y_short, y_short + w_half,
        y_tx - w_half, y_tx, y_tx + w_half,
        y_long - w_half, y_long, y_long + w_half,
        +sub_y_half, +ph_xy_half, +ph_xy_half + pad_xy,
    ]
    y_core = list(np.arange(-sub_y_half, sub_y_half + 0.01, res_xy))
    y_lines = sorted({round(float(v), 4) for v in y_key + y_core})

    # Frozen 0.5 mm Z-grid covers ALL gap heights (1.5, 2.0, 2.5 mm), 1.5 mm FR-4, and 0.5 mm sweat film
    z_fine = list(np.arange(-4.0, 2.01, 0.5))
    z_mid = list(np.arange(3.0, 14.01, 1.0))
    z_deep = list(np.arange(16.0, ph_z_max + 0.01, 2.0))
    z_edges = [lay["z0"] for lay in layers] + [lay["z1"] for lay in layers] + [deep_z[0], deep_z[1]]
    z_key = [-4.0 - pad_z_top, ph_z_max + pad_z_bot] + z_edges
    z_lines = sorted({round(float(v), 4) for v in z_fine + z_mid + z_deep + z_key})
    return x_lines, y_lines, z_lines


def run_single_case(
    case_name: str,
    layers: list[dict],
    gap_mm: float,
    sweat_frac: float,
    deep_frac: float,
    deep_z: tuple[float, float],
    compute_sar: bool,
    tx_dbm: float,
    nr_ts: int,
    end_criteria: float,
    res_xy: float,
) -> dict:
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    # Pod Geometry (mm): RX_short (-25) <--14mm--> TX (-11) <--36mm--> RX_long (+25)
    sub_h_mm = 1.5
    len_tx = 96.0
    len_short = 52.0
    len_long = 96.0
    w_half = 1.5
    gap_half = 1.0
    y_short, y_tx, y_long = -25.0, -11.0, +25.0
    sub_x_half, sub_y_half = 60.0, 36.0
    ph_xy_half = 86.0
    ph_z_max = layers[-1]["z1"]

    t0 = time.perf_counter()
    fdtd_kwargs = {"NrTS": nr_ts, "EndCriteria": end_criteria}
    try:
        fdtd = openEMS(CellConstantMaterial=1, **fdtd_kwargs)
    except TypeError:
        fdtd = openEMS(**fdtd_kwargs)
    fdtd.SetGaussExcite(890e6, 450e6)
    fdtd.SetBoundaryCond(["PML_8"] * 6)

    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    # 1. Base Tissue Stack
    for idx, lay in enumerate(layers):
        mat = csx.AddMaterial(lay["name"], epsilon=lay["eps_r"], kappa=lay["sigma"], density=lay["rho"])
        mat.AddBox([-ph_xy_half, -ph_xy_half, lay["z0"]], [ph_xy_half, ph_xy_half, lay["z1"]], priority=10 + idx)

    # 2. Optional 0.5 mm Surface Sweat Layer (priority 30 overrides top 0.5 mm of skin)
    if sweat_frac > 0.0:
        skin = layers[0]
        eps_s = skin["eps_r"] + sweat_frac * (SWEAT_FILM_PROPS["eps_r"] - skin["eps_r"])
        sig_s = skin["sigma"] + sweat_frac * (SWEAT_FILM_PROPS["sigma"] - skin["sigma"])
        rho_s = skin["rho"] + sweat_frac * (SWEAT_FILM_PROPS["rho"] - skin["rho"])
        sw = csx.AddMaterial("sweat_film", epsilon=eps_s, kappa=sig_s, density=rho_s)
        sw.AddBox([-ph_xy_half, -ph_xy_half, 0.0], [ph_xy_half, ph_xy_half, 0.5], priority=30)

    # 3. Optional Deep Tissue Dielectric Shift (+10% per unit deep_frac, priority 31)
    if deep_frac != 0.0:
        base_deep = layers[-1]
        scale = 1.0 + 0.10 * deep_frac
        dm = csx.AddMaterial(
            "deep_perturb",
            epsilon=base_deep["eps_r"] * scale,
            kappa=base_deep["sigma"] * scale,
            density=base_deep["rho"],
        )
        dm.AddBox([-40.0, -36.0, deep_z[0]], [+40.0, +36.0, deep_z[1]], priority=31)

    # 4. FR-4 Pod Carrier (1.5 mm thick, exact mesh lines for gap in {1.5, 2.0, 2.5} mm)
    z_ant = -gap_mm
    z_sub_top = z_ant - sub_h_mm
    fr4 = csx.AddMaterial("FR4_pod", epsilon=4.4, kappa=0.0044)
    fr4.AddBox([-sub_x_half, -sub_y_half, z_sub_top], [sub_x_half, sub_y_half, z_ant], priority=20)

    # 5. Three Planar PEC Dipoles (Port 1 = TX active, Port 2 = RX_short, Port 3 = RX_long)
    for name, yc, dlen in (("tx_dip", y_tx, len_tx), ("rx_short", y_short, len_short), ("rx_long", y_long, len_long)):
        ah = 0.5 * dlen
        m = csx.AddMetal(name)
        m.AddBox([-ah, yc - w_half, z_ant], [-gap_half, yc + w_half, z_ant], priority=40)
        m.AddBox([+gap_half, yc - w_half, z_ant], [+ah, yc + w_half, z_ant], priority=40)

    p1 = fdtd.AddLumpedPort(1, 50.0, [-gap_half, y_tx - w_half, z_ant],    [+gap_half, y_tx + w_half, z_ant],    "x", excite=1.0)
    p2 = fdtd.AddLumpedPort(2, 50.0, [-gap_half, y_short - w_half, z_ant], [+gap_half, y_short + w_half, z_ant], "x", excite=0.0)
    p3 = fdtd.AddLumpedPort(3, 50.0, [-gap_half, y_long - w_half, z_ant],  [+gap_half, y_long + w_half, z_ant],  "x", excite=0.0)

    # 6. Frozen Cartesian Mesh
    xl, yl, zl = _build_frozen_mesh_lines(
        layers, ph_xy_half, sub_x_half, sub_y_half,
        y_short, y_tx, y_long, len_tx, len_short, len_long, w_half, gap_half, deep_z, res_xy,
    )
    mesh.AddLine("x", xl)
    mesh.AddLine("y", yl)
    mesh.AddLine("z", zl)
    mesh.SmoothMeshLines("x", 8.0, 1.35)
    mesh.SmoothMeshLines("y", 8.0, 1.35)
    mesh.SmoothMeshLines("z", 8.0, 1.35)

    n_cells = (len(mesh.GetLines("x")) - 1) * (len(mesh.GetLines("y")) - 1) * (len(mesh.GetLines("z")) - 1)
    print(f"\n[DVPR-09B] Case={case_name:<11} | gap={gap_mm:.1f}mm sweat={sweat_frac:.2f} deep={deep_frac:+.2f} | cells={n_cells:,}", flush=True)

    eval_f = [866.5e6]
    if compute_sar:
        sar_dump = csx.AddDump("SAR_raw", dump_type=29, file_type=1, dump_mode=2, frequency=eval_f)
        sar_dump.AddBox([-56.0, -48.0, 0.0], [56.0, 48.0, ph_z_max])

    case_dir = SIM_DIR / case_name
    case_dir.mkdir(parents=True, exist_ok=True)
    fdtd.Run(str(case_dir), cleanup=True, verbose=0)
    elapsed_s = time.perf_counter() - t0

    # Wideband + Exact India WPC Band Extraction
    freqs_wb = np.linspace(500e6, 1200e6, 351)
    for p in (p1, p2, p3):
        p.CalcPort(str(case_dir), freqs_wb)
    s11_wb = p1.uf_ref / p1.uf_inc
    s21_wb = p2.uf_ref / p1.uf_inc
    s31_wb = p3.uf_ref / p1.uf_inc
    passivity_max = float(np.max(np.abs(s11_wb) ** 2 + np.abs(s21_wb) ** 2 + np.abs(s31_wb) ** 2))

    freqs_spot = np.array([865.0e6, 866.5e6, 868.0e6])
    for p in (p1, p2, p3):
        p.CalcPort(str(case_dir), freqs_spot)
    s11_sp = p1.uf_ref / p1.uf_inc
    s21_sp = p2.uf_ref / p1.uf_inc
    s31_sp = p3.uf_ref / p1.uf_inc

    s_866 = {"s11": complex(s11_sp[1]), "s21": complex(s21_sp[1]), "s31": complex(s31_sp[1])}
    f_res_mhz = float(freqs_wb[int(np.argmin(np.abs(s11_wb)))] / 1e6)

    sar_summary = None
    if compute_sar:
        h5_path = case_dir / "SAR_raw.h5"
        sd = _read_sar_h5(h5_path, layers, 1)
        e_mag2 = np.sum(np.abs(sd["e_fields"][0]) ** 2, axis=-1)
        pabs_sim = 0.5 * sd["sigma"] * e_mag2 * sd["vol"]
        mass_kg = sd["rho"] * sd["vol"]
        p_inc_sim = float(np.real(p1.P_inc[1]))
        p_acc_sim = float(np.real(p1.P_acc[1]))
        p_tx_w = 10.0 ** ((tx_dbm - 30.0) / 10.0)
        s1g = compute_cube_sar_w_kg(pabs_sim * (p_tx_w / max(p_inc_sim, 1e-30)), mass_kg, sd["rho"],
                                    sd["cx_mm"], sd["cy_mm"], sd["cz_mm"], 1.0)
        s10g = compute_cube_sar_w_kg(pabs_sim * (p_tx_w / max(p_inc_sim, 1e-30)), mass_kg, sd["rho"],
                                     sd["cx_mm"], sd["cy_mm"], sd["cz_mm"], 10.0)
        ratio_acc = p_inc_sim / max(p_acc_sim, 1e-30)
        sar_summary = {
            "tx_dbm": tx_dbm,
            "sar_1g_avail_cw_w_kg": round(s1g["peak_sar_w_kg"], 5),
            "sar_1g_acc_cw_w_kg": round(s1g["peak_sar_w_kg"] * ratio_acc, 5),
            "sar_10g_acc_cw_w_kg": round(s10g["peak_sar_w_kg"] * ratio_acc, 5),
            "fcc_1g_margin_x": round(1.6 / max(s1g["peak_sar_w_kg"] * ratio_acc, 1e-12), 1),
        }

    print(
        f"  Done in {elapsed_s:.1f}s | f_res={f_res_mhz:.1f} MHz | passiv={passivity_max:.4f} | "
        f"866.5 MHz: S11={20*math.log10(abs(s_866['s11'])):+.2f}dB({math.degrees(np.angle(s_866['s11'])):+.1f}°) "
        f"S21s={20*math.log10(abs(s_866['s21'])):+.2f}dB({math.degrees(np.angle(s_866['s21'])):+.1f}°) "
        f"S31l={20*math.log10(abs(s_866['s31'])):+.2f}dB({math.degrees(np.angle(s_866['s31'])):+.1f}°)",
        flush=True,
    )

    return {
        "case": case_name,
        "gap_mm": gap_mm,
        "sweat_frac": sweat_frac,
        "deep_frac": deep_frac,
        "cells": n_cells,
        "elapsed_s": round(elapsed_s, 1),
        "f_res_mhz": round(f_res_mhz, 2),
        "passivity_max": round(passivity_max, 5),
        "s866": s_866,
        "s_spot": {
            f"{f/1e6:.1f}_MHz": {
                "s11": [round(float(a.real), 7), round(float(a.imag), 7)],
                "s21": [round(float(b.real), 7), round(float(b.imag), 7)],
                "s31": [round(float(c.real), 7), round(float(c.imag), 7)],
            }
            for f, a, b, c in zip(freqs_spot, s11_sp, s21_sp, s31_sp)
        },
        "sar": sar_summary,
        "_wb": {"freqs_mhz": freqs_wb / 1e6, "s11": s11_wb, "s21": s21_wb, "s31": s31_wb},
    }


def s_to_vec6(s: dict[str, complex]) -> np.ndarray:
    return np.array([
        s["s11"].real, s["s11"].imag,
        s["s21"].real, s["s21"].imag,
        s["s31"].real, s["s31"].imag,
    ], dtype=float)


def vec_angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    cos_v = np.clip(abs(float(np.dot(a, b))) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-30), 0.0, 1.0)
    return math.degrees(math.acos(cos_v))


def subspace_angle_deg(v: np.ndarray, basis_cols: np.ndarray) -> float:
    """Angle between vector v and the span of columns in basis_cols (0 deg = indistinguishable)."""
    q, _ = np.linalg.qr(basis_cols)
    proj = q @ (q.T @ v)
    orth = v - proj
    return math.degrees(math.atan2(float(np.linalg.norm(orth)), float(np.linalg.norm(proj)) + 1e-30))


def load_dvpr10_noise() -> tuple[float, float]:
    """Pull v3.5-SRVS full-cal phase RMS from DVPR-10 JSON if available."""
    p = OUT_DIR / "dvpr_10_srvs_vs_scalar.json"
    if p.is_file():
        d = json.loads(p.read_text(encoding="utf-8"))
        ph = float(d["monte_carlo"]["full_360"]["modes"]["v35_srvs_full_cal"]["rms_deg"])
        return ph, 0.025
    return 0.239, 0.025


def make_figure(out_png: Path, anatomy: str, base: dict, J: np.ndarray,
                cases: dict[str, dict], blind_eval: dict) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13.4, 8.8), dpi=160)
    plt.subplots_adjust(hspace=0.34, wspace=0.25)

    # Panel A: Wideband 3-port S-parameters (Base 2.0 mm)
    ax = axes[0, 0]
    wb = base["_wb"]
    ax.plot(wb["freqs_mhz"], 20 * np.log10(np.maximum(np.abs(wb["s11"]), 1e-9)), lw=1.8, color="#dc2626", label="|S11| (TX Reflect)")
    ax.plot(wb["freqs_mhz"], 20 * np.log10(np.maximum(np.abs(wb["s21"]), 1e-9)), lw=1.8, color="#d97706", label="|S21| (RX_short 14 mm)")
    ax.plot(wb["freqs_mhz"], 20 * np.log10(np.maximum(np.abs(wb["s31"]), 1e-9)), lw=2.0, color="#0f766e", label="|S31| (RX_long 36 mm)")
    ax.axvspan(865.0, 868.0, color="#16a34a", alpha=0.22, label="India WPC 865–868 MHz")
    ax.set_title(f"A. 3-Port SRVS Baseline ({anatomy}, 2.0 mm gap)")
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel("Magnitude (dB)")
    ax.set_ylim(-40, 2)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7.8)

    # Panel B: Port Sensitivity Fingerprint (|dS_k / du_j|, normalized per perturbation)
    ax = axes[0, 1]
    port_names = ["|ΔS11|\n(Gap Lock)", "|ΔS21|\n(Short 14mm)", "|ΔS31|\n(Long 36mm)"]
    mags = np.zeros((3, 3))
    for j in range(3):
        for k in range(3):
            mags[k, j] = math.hypot(J[2 * k, j], J[2 * k + 1, j])
    mags_norm = mags / (np.sum(mags, axis=0, keepdims=True) + 1e-12) * 100.0
    x = np.arange(3)
    w = 0.25
    ax.bar(x - w, mags_norm[:, 0], w, color="#dc2626", label="Air-Gap (+1 mm)")
    ax.bar(x,     mags_norm[:, 1], w, color="#2563eb", label="Sweat Film (+1.0)")
    ax.bar(x + w, mags_norm[:, 2], w, color="#0f766e", label="Deep Tissue (+10%)")
    ax.set_xticks(x)
    ax.set_xticklabels(port_names, fontsize=8.5)
    ax.set_ylabel("Share of 3-Port |ΔS| Response (%)")
    ax.set_title("B. Normalized Sensitivity Fingerprint @ 866.5 MHz")
    ax.set_ylim(0, 100)
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(fontsize=8)

    # Panel C: Complex ΔS Vector Directions (Unit-Normalized Port Ratios)
    ax = axes[1, 0]
    ports = [("S11", 0, "#dc2626"), ("S21_short", 1, "#d97706"), ("S31_long", 2, "#0f766e")]
    pert_styles = [("Gap", 0, "-"), ("Sweat", 1, "--"), ("Deep", 2, ":")]
    # Plot raw dS31/dS11 phase-normalized scatter of perturbation vectors
    y0 = s_to_vec6(base["s866"])
    for cname, lab, col, mk in [
        ("base", "Base", "#111827", "o"),
        ("gap_p05", "+0.5mm Gap", "#dc2626", "^"),
        ("sweat_100", "Sweat 100%", "#2563eb", "s"),
        ("deep_p10", "Deep +10%", "#0f766e", "D"),
        ("blind_mixed", "Blind Mixed", "#9333ea", "*"),
    ]:
        s = cases[cname]["s866"]
        ax.scatter(s["s31"].real, s["s31"].imag, s=110 if mk == "*" else 60, color=col, marker=mk, label=lab, zorder=4)
        ax.annotate("", xy=(s["s31"].real, s["s31"].imag), xytext=(base["s866"]["s31"].real, base["s866"]["s31"].imag),
                    arrowprops=dict(arrowstyle="->", color=col, lw=1.1, alpha=0.6))
    ax.set_title("C. Complex S31_long Constellation @ 866.5 MHz")
    ax.set_xlabel("Re(S31)")
    ax.set_ylabel("Im(S31)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7.8, loc="best")

    # Panel D: Blind Nonlinear 3D FDTD Recovery (True vs 3-Port SRVS vs Naive 1-Port)
    ax = axes[1, 1]
    u_true = blind_eval["u_true"]
    u_srvs = blind_eval["u_hat_srvs_3port"]
    naive_deep = blind_eval["naive_1port_deep_est"]
    cats = ["ΔGap (mm)", "ΔSweat (frac)", "ΔDeep (+10% u)"]
    xc = np.arange(3)
    ax.bar(xc - 0.22, u_true, 0.22, color="#111827", label="FDTD Ground Truth")
    ax.bar(xc,        u_srvs, 0.22, color="#0f766e", label="v3.5-SRVS 3-Port Inv.")
    ax.bar([2 + 0.22], [naive_deep], 0.22, color="#dc2626", label="Naive 1-Port S31 Only")
    ax.axhline(0, color="#6b7280", lw=0.8)
    ax.set_xticks(xc)
    ax.set_xticklabels(cats, fontsize=8.5)
    ax.set_ylabel("Recovered Physical State")
    ax.set_title("D. Blind Nonlinear 3D FDTD Inversion Test")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(fontsize=7.8)

    fig.suptitle(f"SITMV Gate DVPR-09B (Tier 1): 3-Port OpenEMS Jacobian & Separability Proof ({anatomy}, 866.5 MHz)",
                 fontsize=12, fontweight="bold")
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(description="DVPR-09B: 3-Port OpenEMS SRVS Jacobian Verification")
    ap.add_argument("--anatomy", choices=("forearm", "cortical"), default="forearm")
    ap.add_argument("--tx-dbm", type=float, default=0.0, help="v3.5 TX power in dBm (default 0.0 dBm = 1 mW)")
    ap.add_argument("--res-xy", type=float, default=2.5, help="Core XY mesh step (mm)")
    ap.add_argument("--nr-ts", type=int, default=55000)
    ap.add_argument("--end-criteria", type=float, default=1e-4)
    args = ap.parse_args()

    _setup_openems_dlls()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SIM_DIR.mkdir(parents=True, exist_ok=True)

    if args.anatomy == "forearm":
        layers = FOREARM_LAYERS
        deep_z = (8.0, 28.0)
        suffix = ""
    else:
        layers = CORTICAL_LAYERS
        deep_z = (11.0, 31.0)
        suffix = "_cortical"

    # Run all 5 frozen-mesh 3D FDTD cases
    c_base  = run_single_case("base",        layers, 2.0, 0.0, 0.0, deep_z, True,  args.tx_dbm, args.nr_ts, args.end_criteria, args.res_xy)
    c_gap   = run_single_case("gap_p05",     layers, 2.5, 0.0, 0.0, deep_z, False, args.tx_dbm, args.nr_ts, args.end_criteria, args.res_xy)
    c_sweat = run_single_case("sweat_100",   layers, 2.0, 1.0, 0.0, deep_z, False, args.tx_dbm, args.nr_ts, args.end_criteria, args.res_xy)
    c_deep  = run_single_case("deep_p10",    layers, 2.0, 0.0, 1.0, deep_z, False, args.tx_dbm, args.nr_ts, args.end_criteria, args.res_xy)
    c_blind = run_single_case("blind_mixed", layers, 1.5, 0.5, 0.5, deep_z, False, args.tx_dbm, args.nr_ts, args.end_criteria, args.res_xy)

    cases = {"base": c_base, "gap_p05": c_gap, "sweat_100": c_sweat, "deep_p10": c_deep, "blind_mixed": c_blind}

    # Build 6x3 Real Jacobian J at 866.5 MHz
    y0 = s_to_vec6(c_base["s866"])
    j_gap   = (s_to_vec6(c_gap["s866"])   - y0) / 0.5   # per +1.0 mm gap
    j_sweat = (s_to_vec6(c_sweat["s866"]) - y0) / 1.0   # per +1.0 full sweat film
    j_deep  = (s_to_vec6(c_deep["s866"])  - y0) / 1.0   # per +10% deep dielectric shift
    J = np.column_stack([j_gap, j_sweat, j_deep])

    # SVD, Condition Numbers & Subspace Orthogonality
    sv_raw = np.linalg.svd(J, compute_uv=False)
    col_norms = np.linalg.norm(J, axis=0)
    J_unit = J / (col_norms[None, :] + 1e-30)
    sv_norm = np.linalg.svd(J_unit, compute_uv=False)

    kappa_raw = float(sv_raw[0] / max(sv_raw[-1], 1e-30))
    kappa_norm = float(sv_norm[0] / max(sv_norm[-1], 1e-30))
    theta_deep_perp_surf = subspace_angle_deg(j_deep, np.column_stack([j_gap, j_sweat]))
    theta_gap_sweat = vec_angle_deg(j_gap, j_sweat)
    theta_gap_deep = vec_angle_deg(j_gap, j_deep)
    theta_sweat_deep = vec_angle_deg(j_sweat, j_deep)

    # Link DVPR-10 Electronics Noise -> Physical Detection Floor (Cramér-Rao)
    ph_rms_deg, mag_rms_db = load_dvpr10_noise()
    ph_rad = math.radians(ph_rms_deg)
    mag_frac = 10.0 ** (mag_rms_db / 20.0) - 1.0
    s0 = c_base["s866"]
    # Per-component (Re/Im) 1-sigma S-parameter error from phase + gain RMS + thermal floor
    sig_y = []
    for k in ("s11", "s21", "s31"):
        amp = max(abs(s0[k]), 0.05)
        sig_k = math.hypot(amp * ph_rad, amp * mag_frac) / math.sqrt(2.0)
        sig_k = math.hypot(sig_k, 1e-4)  # conservative coupler/thermal floor
        sig_y.extend([sig_k, sig_k])
    W_inv = np.diag([1.0 / (v ** 2) for v in sig_y])
    cov_u = np.linalg.inv(J.T @ W_inv @ J)
    crlb_1sig = np.sqrt(np.diag(cov_u))

    # Blind Nonlinear 3D FDTD Test (True = [-0.5 mm gap, +0.5 sweat, +0.5 deep (+5%)])
    u_true = np.array([-0.5, 0.5, 0.5])
    dy_blind = s_to_vec6(c_blind["s866"]) - y0
    u_hat_srvs = np.linalg.solve(J.T @ W_inv @ J, J.T @ W_inv @ dy_blind)
    err_srvs = u_hat_srvs - u_true

    # Compare against Naive 1-Port (S31_long only, attributing all dS31 to deep tissue)
    j_deep_s31 = j_deep[4:6]
    dy_s31 = dy_blind[4:6]
    naive_deep_est = float(np.dot(j_deep_s31, dy_s31) / (np.dot(j_deep_s31, j_deep_s31) + 1e-30))
    naive_deep_err = naive_deep_est - u_true[2]
    cmrr_deep_db = 20.0 * math.log10(max(abs(naive_deep_err), 1e-9) / max(abs(err_srvs[2]), 1e-9))

    blind_eval = {
        "u_true": [round(float(x), 4) for x in u_true],
        "u_hat_srvs_3port": [round(float(x), 4) for x in u_hat_srvs],
        "err_srvs_3port": [round(float(x), 4) for x in err_srvs],
        "naive_1port_deep_est": round(naive_deep_est, 4),
        "naive_1port_deep_err": round(naive_deep_err, 4),
        "surface_artifact_suppression_db": round(cmrr_deep_db, 2),
    }

    out_png = OUT_DIR / f"dvpr_09b_srvs_jacobian{suffix}.png"
    out_json = OUT_DIR / f"dvpr_09b_srvs_jacobian{suffix}.json"
    make_figure(out_png, args.anatomy, c_base, J, cases, blind_eval)

    def clean_case(c: dict) -> dict:
        d = {k: v for k, v in c.items() if k not in ("_wb", "s866")}
        d["s866_re_im"] = {k: [round(v.real, 7), round(v.imag, 7)] for k, v in c["s866"].items()}
        d["s866_db_deg"] = {
            k: [round(20 * math.log10(max(abs(v), 1e-12)), 3), round(math.degrees(np.angle(v)), 2)]
            for k, v in c["s866"].items()
        }
        return d

    payload = {
        "gate": "DVPR-09B",
        "anatomy": args.anatomy,
        "freq_mhz": 866.5,
        "geometry_mm": {"sub_h": 1.5, "y_short": -25.0, "y_tx": -11.0, "y_long": +25.0,
                        "len_tx": 96.0, "len_short": 52.0, "len_long": 96.0, "deep_z": list(deep_z)},
        "jacobian_6x3": [[round(float(v), 7) for v in row] for row in J],
        "jacobian_col_norms": [round(float(v), 6) for v in col_norms],
        "singular_values_raw": [round(float(v), 6) for v in sv_raw],
        "singular_values_col_norm": [round(float(v), 6) for v in sv_norm],
        "kappa_raw": round(kappa_raw, 3),
        "kappa_col_norm": round(kappa_norm, 3),
        "angles_deg": {
            "deep_perp_surface_span": round(theta_deep_perp_surf, 2),
            "gap_vs_sweat": round(theta_gap_sweat, 2),
            "gap_vs_deep": round(theta_gap_deep, 2),
            "sweat_vs_deep": round(theta_sweat_deep, 2),
        },
        "dvpr10_noise_link": {
            "phase_rms_deg": ph_rms_deg,
            "mag_rms_db": mag_rms_db,
            "crlb_gap_1sig_um": round(float(crlb_1sig[0]) * 1000.0, 2),
            "crlb_sweat_1sig_pct": round(float(crlb_1sig[1]) * 100.0, 2),
            "crlb_deep_1sig_pct_diel": round(float(crlb_1sig[2]) * 10.0, 3),
        },
        "blind_nonlinear_fdtd_test": blind_eval,
        "cases": {k: clean_case(v) for k, v in cases.items()},
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ---- Console Report ----
    print("\n================ DVPR-09B (TIER 1) 3-PORT JACOBIAN REPORT ================")
    print(f"Anatomy: {args.anatomy} | Freq: 866.5 MHz | Frozen cells: {c_base['cells']:,}")
    if c_base["sar"]:
        s = c_base["sar"]
        print(f"0 dBm SAR: 1g_avail={s['sar_1g_avail_cw_w_kg']} W/kg | 1g_acc={s['sar_1g_acc_cw_w_kg']} W/kg "
              f"({s['fcc_1g_margin_x']}x below FCC 1.6) | 10g_acc={s['sar_10g_acc_cw_w_kg']} W/kg")
    print(f"\nJacobian Col Norms (|dS|): gap={col_norms[0]:.5f}/mm | sweat={col_norms[1]:.5f}/film | deep={col_norms[2]:.5f}/(+10%)")
    print(f"Condition Number: kappa_raw = {kappa_raw:.2f} | kappa_col_norm = {kappa_norm:.2f}")
    print(f"Subspace Angles : deep _|_ span(gap,sweat) = {theta_deep_perp_surf:.2f} deg")
    print(f"  Pairwise      : gap-sweat={theta_gap_sweat:.2f}° | gap-deep={theta_gap_deep:.2f}° | sweat-deep={theta_sweat_deep:.2f}°")
    print(f"\nDVPR-10 Linked Detection Floor (1-sigma @ {ph_rms_deg:.3f}° RMS):")
    print(f"  Air-gap : ±{crlb_1sig[0]*1000:.2f} um | Sweat film: ±{crlb_1sig[1]*100:.2f}% | Deep eps/sig: ±{crlb_1sig[2]*10:.3f}%")
    print("\nBlind Nonlinear 3D FDTD Test (True: gap=-0.500 mm, sweat=+0.500, deep=+0.500 [+5%]):")
    print(f"  v3.5-SRVS 3-Port Inv : gap={u_hat_srvs[0]:+.4f} mm (err {err_srvs[0]:+.4f}) | "
          f"sweat={u_hat_srvs[1]:+.4f} (err {err_srvs[1]:+.4f}) | deep={u_hat_srvs[2]:+.4f} (err {err_srvs[2]:+.4f})")
    print(f"  Naive 1-Port S31 Only: deep={naive_deep_est:+.4f} (err {naive_deep_err:+.4f}) "
          f"-> SRVS Artifact Suppression = {cmrr_deep_db:+.2f} dB")
    print(f"\nWrote {out_json} and {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())