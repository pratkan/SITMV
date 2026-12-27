#!/usr/bin/env python3
"""Gate DVPR-11 (Tier 3): Closed-Loop Surface-vs-Deep Inversion & Red-Zone Failure Map.
---------------------------------------------------------------------------------------
Chains Tier 1 (dvpr_09b_srvs_jacobian.json: 3D OpenEMS Jacobian + FDTD nonlinear curvature)
with Tier 2 (dvpr_10_srvs_vs_scalar.json: 15..45 C vector I/Q & AD8302 noise/drift bounds).

Outputs:
  1. 60 s multi-physics time-series @ 10 Hz (thermal ramp + +/-0.25 mm bounce + sweat + +/-4% deep)
  2. Head-to-head RMSE & CMRR: 1-Port AD8302 vs 1-Port S31 vs SRVS Linear WLS vs SRVS 2nd-Order EKF
  3. Deterministic edge runtime benchmark (us/frame, zero cloud)
  4. Explicit Red-Zone Failure-Boundary Heatmap (|gap| in 0..1.2 mm x sweat in 0..150%)
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "verification" / "results"


def _sdict_to_vec6(s_re_im: dict[str, list[float]]) -> np.ndarray:
    return np.array([
        s_re_im["s11"][0], s_re_im["s11"][1],
        s_re_im["s21"][0], s_re_im["s21"][1],
        s_re_im["s31"][0], s_re_im["s31"][1],
    ], dtype=float)


def _add_rf_noise(y_clean: np.ndarray, ph_rad: float, mag_frac: float, rng: np.random.Generator) -> np.ndarray:
    y_out = np.empty_like(y_clean)
    for k in range(3):
        z = complex(y_clean[2 * k], y_clean[2 * k + 1])
        d_ph = rng.normal(0.0, ph_rad)
        d_mag = rng.normal(0.0, mag_frac)
        z_noisy = z * (1.0 + d_mag) * np.exp(1j * d_ph) + (rng.normal(0.0, 1e-4) + 1j * rng.normal(0.0, 1e-4))
        y_out[2 * k] = z_noisy.real
        y_out[2 * k + 1] = z_noisy.imag
    return y_out


def _build_meas_cov(y0: np.ndarray, ph_rad: float, mag_frac: float) -> np.ndarray:
    sig2 = []
    for k in range(3):
        amp = max(math.hypot(y0[2 * k], y0[2 * k + 1]), 0.05)
        sig_k = math.hypot(amp * ph_rad, amp * mag_frac) / math.sqrt(2.0)
        sig_k = math.hypot(sig_k, 1e-4)
        sig2.extend([sig_k ** 2, sig_k ** 2])
    return np.diag(sig2)


def solve_gauss_newton(y_meas: np.ndarray, y0: np.ndarray, J: np.ndarray,
                       h_cal: np.ndarray, W_inv: np.ndarray, n_iter: int = 4) -> np.ndarray:
    u = np.zeros(3, dtype=float)
    reg = np.diag([1e-9, 1e-9, 1e-9])
    for _ in range(n_iter):
        y_hat = y0 + J @ u + 0.5 * h_cal * (u[0] ** 2)
        J_loc = J.copy()
        J_loc[:, 0] += h_cal * u[0]
        r = y_meas - y_hat
        A = J_loc.T @ W_inv @ J_loc + reg
        du = np.linalg.solve(A, J_loc.T @ W_inv @ r)
        u += du
        if float(np.linalg.norm(du)) < 1e-7:
            break
    return u


def main() -> int:
    ap = argparse.ArgumentParser(description="DVPR-11: Closed-Loop SRVS Inversion & Failure Map")
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--curv-mismatch", type=float, default=0.20,
                    help="Fractional mismatch between plant and calibrated gap^2 curvature (default 20%%)")
    args = ap.parse_args()

    p09 = OUT_DIR / "dvpr_09b_srvs_jacobian.json"
    p10 = OUT_DIR / "dvpr_10_srvs_vs_scalar.json"
    if not p09.is_file():
        raise FileNotFoundError(f"Missing Tier 1 artifact: {p09}")
    if not p10.is_file():
        raise FileNotFoundError(f"Missing Tier 2 artifact: {p10}")

    d09 = json.loads(p09.read_text(encoding="utf-8"))
    d10 = json.loads(p10.read_text(encoding="utf-8"))

    J = np.asarray(d09["jacobian_6x3"], dtype=float)
    y0 = _sdict_to_vec6(d09["cases"]["base"]["s866_re_im"])
    y_blind = _sdict_to_vec6(d09["cases"]["blind_mixed"]["s866_re_im"])
    u_blind = np.asarray(d09["blind_nonlinear_fdtd_test"]["u_true"], dtype=float)

    # Extract authentic 2nd-order gap curvature from Tier 1 FDTD nonlinear residual:
    # r_nl = (y_blind - y0) - J @ u_blind ≈ 0.5 * h_gg * (u_blind[0]^2)
    r_nl_fdtd = (y_blind - y0) - (J @ u_blind)
    h_gg_plant = r_nl_fdtd / (0.5 * (u_blind[0] ** 2))
    # Honest estimator calibration mismatch (+20% bias on curvature; never assumes exact plant model)
    h_gg_cal = h_gg_plant * (1.0 - args.curv_mismatch)

    # Pull Tier 2 verified noise levels
    ph_srvs_deg = float(d10["monte_carlo"]["full_360"]["modes"]["v35_srvs_full_cal"]["rms_deg"])
    ph_ad_nochop_deg = float(d10["monte_carlo"]["drift_60_120"]["modes"]["no_chop_ad8302"]["rms_deg"])
    ph_rad = math.radians(ph_srvs_deg)
    mag_frac = 10.0 ** (0.025 / 20.0) - 1.0
    R_meas = _build_meas_cov(y0, ph_rad, mag_frac)
    W_inv = np.linalg.inv(R_meas)

    # =========================================================================
    # 1. 60-Second Closed-Loop Multi-Physics Gesture Stream (10 Hz, 600 frames)
    # =========================================================================
    rng = np.random.default_rng(args.seed)
    fs = 10.0
    n_pts = 600
    t = np.arange(n_pts) / fs

    # Ground-truth physical trajectories
    temp_c = 15.0 + 30.0 * (t / t[-1])  # 15 -> 45 C thermal ramp
    # Realistic rigid-cuff motion: 0.16 mm breathing (0.25 Hz) + 0.09 mm micro-shift (0.7 Hz) -> +/-0.25 mm peak
    gap_true = 0.16 * np.sin(2 * math.pi * 0.25 * t) + 0.09 * np.sin(2 * math.pi * 0.70 * t + 0.8)
    # Progressive sweat buildup: 0 -> 80% film over 60 s
    sweat_true = 0.80 / (1.0 + np.exp(-(t - 30.0) / 8.0))
    # Target 1-DOF forearm flexion pulses: +/-4.0% deep eps/sigma (+/-0.40 in +10%-units)
    deep_true = np.zeros(n_pts)
    for t_c in (8.0, 20.0, 32.0, 44.0, 54.0):
        deep_true += 0.40 * np.exp(-0.5 * ((t - t_c) / 1.4) ** 2)
    deep_true -= 0.10 * np.sin(2 * math.pi * 0.08 * t)

    U_true = np.column_stack([gap_true, sweat_true, deep_true])

    # Pre-build linear WLS operator & naive 1-port S31 projection
    G_wls = np.linalg.solve(J.T @ W_inv @ J, J.T @ W_inv)
    j_deep_s31 = J[4:6, 2]
    p_s31_deep = j_deep_s31 / (float(np.dot(j_deep_s31, j_deep_s31)) + 1e-30)

    # AD8302 scalar phase sensitivity of S31_long to deep tissue (charitable 90 deg coax offset so no 0-deg fold)
    z31_0 = complex(y0[4], y0[5])
    z31_deep = z31_0 + complex(J[4, 2], J[5, 2])
    dphi_s31_per_deep_deg = math.degrees(np.angle(z31_deep / z31_0))

    # Estimator storage
    est_ad8302_deep = np.zeros(n_pts)
    est_1port_s31_deep = np.zeros(n_pts)
    est_srvs_lin = np.zeros((n_pts, 3))
    est_srvs_gn = np.zeros((n_pts, 3))
    est_srvs_ekf = np.zeros((n_pts, 3))

    # EKF state & physical timescale process noise (10 Hz dt = 0.1 s)
    # gap: ~0.08 mm/step | sweat: very slow (~0.015/step) | deep: ~0.06 u/step
    x_ekf = np.zeros(3, dtype=float)
    P_ekf = np.diag([0.25 ** 2, 0.20 ** 2, 0.25 ** 2])
    Q_ekf = np.diag([0.08 ** 2, 0.015 ** 2, 0.07 ** 2])

    # Plant cross-term perturbation (mild 3% sweat*gap interaction for realism)
    h_cross = 0.03 * J[:, 1]

    t_bench_gn = 0.0
    t_bench_ekf = 0.0

    for k in range(n_pts):
        u = U_true[k]
        # True nonlinear plant S-vector + small unmodeled cross-term
        y_clean = y0 + J @ u + 0.5 * h_gg_plant * (u[0] ** 2) + h_cross * (u[0] * u[1])
        y_meas = _add_rf_noise(y_clean, ph_rad, mag_frac, rng)
        dy = y_meas - y0

        # (A) Naive 1-Port AD8302 (unchopped: adds 15..45 C drift + DVPR-10 unchopped RMS)
        z31_m = complex(y_clean[4], y_clean[5])
        phi_s31_deg = math.degrees(np.angle(z31_m / z31_0))
        ad_drift = 0.07 * (temp_c[k] - 25.0) + rng.normal(0.0, ph_ad_nochop_deg)
        est_ad8302_deep[k] = (phi_s31_deg + ad_drift) / dphi_s31_per_deep_deg

        # (B) Naive 1-Port Vector S31_long (chopped 0.239 deg, no S11 or short-ref)
        est_1port_s31_deep[k] = float(np.dot(p_s31_deep, dy[4:6]))

        # (C) v3.5-SRVS 1st-Order Linear WLS
        est_srvs_lin[k] = G_wls @ dy

        # (D) v3.5-SRVS 2nd-Order Gauss-Newton (pointwise, zero temporal memory)
        t0 = time.perf_counter()
        est_srvs_gn[k] = solve_gauss_newton(y_meas, y0, J, h_gg_cal, W_inv, n_iter=4)
        t_bench_gn += time.perf_counter() - t0

        # (E) v3.5-SRVS 2nd-Order EKF (exploits slow sweat vs fast motion/gesture)
        t0 = time.perf_counter()
        P_pred = P_ekf + Q_ekf
        y_pred = y0 + J @ x_ekf + 0.5 * h_gg_cal * (x_ekf[0] ** 2)
        H = J.copy()
        H[:, 0] += h_gg_cal * x_ekf[0]
        S_cov = H @ P_pred @ H.T + R_meas
        K = P_pred @ H.T @ np.linalg.inv(S_cov)
        x_ekf = x_ekf + K @ (y_meas - y_pred)
        I_KH = np.eye(3) - K @ H
        P_ekf = I_KH @ P_pred @ I_KH.T + K @ R_meas @ K.T
        est_srvs_ekf[k] = x_ekf
        t_bench_ekf += time.perf_counter() - t0

    # Metrics (convert deep units -> % dielectric shift by *10.0)
    def deep_metrics(pred_u: np.ndarray, true_u: np.ndarray) -> dict:
        err_pct = (pred_u - true_u) * 10.0
        rmse = float(np.sqrt(np.mean(err_pct ** 2)))
        corr = float(np.corrcoef(pred_u, true_u)[0, 1]) if np.std(pred_u) > 1e-12 else 0.0
        return {"deep_rmse_pct_diel": round(rmse, 3), "max_abs_err_pct": round(float(np.max(np.abs(err_pct))), 3),
                "pearson_r": round(corr, 4)}

    m_ad = deep_metrics(est_ad8302_deep, deep_true)
    m_1p = deep_metrics(est_1port_s31_deep, deep_true)
    m_lin = deep_metrics(est_srvs_lin[:, 2], deep_true)
    m_gn = deep_metrics(est_srvs_gn[:, 2], deep_true)
    m_ekf = deep_metrics(est_srvs_ekf[:, 2], deep_true)

    cmrr_vs_ad_db = 20.0 * math.log10(m_ad["deep_rmse_pct_diel"] / max(m_ekf["deep_rmse_pct_diel"], 1e-9))
    cmrr_vs_1p_db = 20.0 * math.log10(m_1p["deep_rmse_pct_diel"] / max(m_ekf["deep_rmse_pct_diel"], 1e-9))

    gap_rmse_um_ekf = float(np.sqrt(np.mean((est_srvs_ekf[:, 0] - gap_true) ** 2)) * 1000.0)
    sweat_rmse_pct_ekf = float(np.sqrt(np.mean((est_srvs_ekf[:, 1] - sweat_true) ** 2)) * 100.0)
    gap_rmse_um_lin = float(np.sqrt(np.mean((est_srvs_lin[:, 0] - gap_true) ** 2)) * 1000.0)
    sweat_rmse_pct_lin = float(np.sqrt(np.mean((est_srvs_lin[:, 1] - sweat_true) ** 2)) * 100.0)

    # =========================================================================
    # 2. Honest Red-Zone Failure-Boundary Heatmap (|Δgap| x Sweat)
    # =========================================================================
    gap_grid = np.linspace(0.0, 1.2, 25)     # 0.0 to 1.2 mm excursion
    sweat_grid = np.linspace(0.0, 1.5, 25)   # 0% to 150% heavy saline sweat
    # Extra 3rd-order plant breakdown term beyond |gap| > 0.6 mm (near-field breakdown)
    h_cubic = 0.35 * h_gg_plant
    err_map_lin = np.zeros((len(sweat_grid), len(gap_grid)))
    err_map_gn = np.zeros((len(sweat_grid), len(gap_grid)))

    n_mc_cell = 20
    for isw, sw_v in enumerate(sweat_grid):
        for ig, g_mag in enumerate(gap_grid):
            errs_l, errs_g = [], []
            for trial in range(n_mc_cell):
                g_val = g_mag if (trial % 2 == 0) else -g_mag
                d_val = 0.40  # +4% deep muscle signal
                u_c = np.array([g_val, sw_v, d_val])
                # Include 2nd-order + 3rd-order far-gap nonlinearity + sweat*gap interaction
                y_c = (y0 + J @ u_c
                       + 0.5 * h_gg_plant * (g_val ** 2)
                       + (1.0 / 6.0) * h_cubic * (g_val ** 3)
                       + h_cross * (g_val * sw_v))
                y_m = _add_rf_noise(y_c, ph_rad, mag_frac, rng)
                ul = G_wls @ (y_m - y0)
                ug = solve_gauss_newton(y_m, y0, J, h_gg_cal, W_inv, n_iter=5)
                errs_l.append((ul[2] - d_val) * 10.0)
                errs_g.append((ug[2] - d_val) * 10.0)
            err_map_lin[isw, ig] = float(np.sqrt(np.mean(np.square(errs_l))))
            err_map_gn[isw, ig] = float(np.sqrt(np.mean(np.square(errs_g))))

    # Find exact breakdown threshold at nominal 50% sweat (where deep RMSE crosses 1.0% and 2.5%)
    idx_sw50 = int(np.argmin(np.abs(sweat_grid - 0.50)))
    def _first_cross(vals: np.ndarray, thresh: float) -> float:
        hits = np.where(vals >= thresh)[0]
        return round(float(gap_grid[hits[0]]), 2) if len(hits) else float(gap_grid[-1])

    bounds = {
        "linear_wls_green_limit_mm_at_50pct_sweat": _first_cross(err_map_lin[idx_sw50], 1.0),
        "linear_wls_red_limit_mm_at_50pct_sweat": _first_cross(err_map_lin[idx_sw50], 2.5),
        "gn_2nd_order_green_limit_mm_at_50pct_sweat": _first_cross(err_map_gn[idx_sw50], 1.0),
        "gn_2nd_order_red_limit_mm_at_50pct_sweat": _first_cross(err_map_gn[idx_sw50], 2.5),
    }

    # =========================================================================
    # 3. 4-Panel Publication Figure
    # =========================================================================
    fig, axes = plt.subplots(2, 2, figsize=(13.6, 8.8), dpi=160)
    plt.subplots_adjust(hspace=0.35, wspace=0.26)

    # Panel A: Deep Tissue Recovery Time-Series
    ax = axes[0, 0]
    ax.plot(t, deep_true * 10.0, lw=2.4, color="#111827", label="Ground Truth Deep Muscle (Δε/σ %)")
    ax.plot(t, est_1port_s31_deep * 10.0, lw=1.0, alpha=0.45, color="#dc2626",
            label=f"1-Port S31 Only (RMSE={m_1p['deep_rmse_pct_diel']:.2f}%)")
    ax.plot(t, est_srvs_lin[:, 2] * 10.0, lw=1.2, alpha=0.75, color="#d97706", ls="--",
            label=f"SRVS Linear WLS (RMSE={m_lin['deep_rmse_pct_diel']:.2f}%)")
    ax.plot(t, est_srvs_ekf[:, 2] * 10.0, lw=1.9, color="#0f766e",
            label=f"SRVS 2nd-Order EKF (RMSE={m_ekf['deep_rmse_pct_diel']:.2f}%, r={m_ekf['pearson_r']:.3f})")
    ax.set_title("A. Deep Muscle Gesture Recovery (15–45°C, ±0.25 mm Bounce, 80% Sweat)")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Deep Dielectric Shift Δε/σ (%)")
    ax.set_ylim(-14, 14)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7.3, loc="lower left")

    # Panel B: Simultaneous Surface Self-Sensing (Gap + Sweat)
    ax = axes[0, 1]
    ax.plot(t, gap_true * 1000.0, lw=2.0, color="#111827", label="True Air-Gap (µm)")
    ax.plot(t, est_srvs_ekf[:, 0] * 1000.0, lw=1.5, ls="--", color="#2563eb",
            label=f"SRVS EKF Gap (RMSE={gap_rmse_um_ekf:.1f} µm)")
    ax2 = ax.twinx()
    ax2.plot(t, sweat_true * 100.0, lw=2.0, color="#7c3aed", alpha=0.75, label="True Sweat (%)")
    ax2.plot(t, est_srvs_ekf[:, 1] * 100.0, lw=1.5, ls=":", color="#db2777",
             label=f"SRVS EKF Sweat (RMSE={sweat_rmse_pct_ekf:.1f}%)")
    ax.set_title("B. Simultaneous Air-Gap & Sweat Self-Tracking (SRVS EKF)")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Air-Gap Δg (µm)", color="#2563eb")
    ax2.set_ylabel("Surface Sweat Film (%)", color="#7c3aed")
    ax.grid(True, alpha=0.3)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, fontsize=7.2, loc="upper left")

    # Panel C: Failure-Boundary Heatmap (1st-Order Linear WLS)
    ax = axes[1, 0]
    im1 = ax.imshow(np.clip(err_map_lin, 0, 8.0), origin="lower", aspect="auto",
                    extent=[gap_grid[0], gap_grid[-1], sweat_grid[0] * 100, sweat_grid[-1] * 100],
                    cmap="RdYlGn_r", vmin=0.0, vmax=5.0)
    cs1 = ax.contour(gap_grid, sweat_grid * 100, err_map_lin, levels=[1.0, 2.5], colors=["#111827", "#7f1d1d"], linewidths=1.5)
    ax.clabel(cs1, fmt={1.0: "1.0% (Safe)", 2.5: "2.5% (Fail)"}, fontsize=7.5)
    ax.axvline(0.30, color="#1d4ed8", ls="--", lw=1.4, label="Rigid Spacer Spec (±0.3 mm)")
    ax.set_title("C. Failure Map — SRVS 1st-Order Linear WLS (Deep RMSE %)")
    ax.set_xlabel("Air-Gap Excursion |Δg| (mm)")
    ax.set_ylabel("Surface Sweat Film (%)")
    ax.legend(fontsize=7.5, loc="upper right")
    fig.colorbar(im1, ax=ax, label="Deep RMSE (% Δε/σ)")

    # Panel D: Failure-Boundary Heatmap (2nd-Order Gauss-Newton, 20% Curvature Mismatch)
    ax = axes[1, 1]
    im2 = ax.imshow(np.clip(err_map_gn, 0, 8.0), origin="lower", aspect="auto",
                    extent=[gap_grid[0], gap_grid[-1], sweat_grid[0] * 100, sweat_grid[-1] * 100],
                    cmap="RdYlGn_r", vmin=0.0, vmax=5.0)
    cs2 = ax.contour(gap_grid, sweat_grid * 100, err_map_gn, levels=[1.0, 2.5], colors=["#111827", "#7f1d1d"], linewidths=1.5)
    ax.clabel(cs2, fmt={1.0: "1.0% (Safe)", 2.5: "2.5% (Fail)"}, fontsize=7.5)
    ax.axvline(0.30, color="#1d4ed8", ls="--", lw=1.4, label="Rigid Spacer Spec (±0.3 mm)")
    ax.set_title("D. Failure Map — SRVS 2nd-Order GN (20% Curv. Mismatch)")
    ax.set_xlabel("Air-Gap Excursion |Δg| (mm)")
    ax.set_ylabel("Surface Sweat Film (%)")
    ax.legend(fontsize=7.5, loc="upper right")
    fig.colorbar(im2, ax=ax, label="Deep RMSE (% Δε/σ)")

    fig.suptitle("SITMV Gate DVPR-11 (Tier 3): Closed-Loop Multi-Physics Inversion & Red-Zone Failure Boundaries",
                 fontsize=12, fontweight="bold")
    out_png = OUT_DIR / "dvpr_11_closed_loop_inversion.png"
    out_json = OUT_DIR / "dvpr_11_closed_loop_inversion.json"
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)

    payload = {
        "gate": "DVPR-11",
        "links": {"tier1": str(p09.name), "tier2": str(p10.name)},
        "scenario": {
            "duration_s": 60.0, "rate_hz": fs, "temp_ramp_c": [15.0, 45.0],
            "gap_peak_mm": 0.25, "sweat_max_pct": 80.0, "deep_pulse_pct": 4.0,
            "estimator_curv_mismatch_frac": args.curv_mismatch,
        },
        "estimators": {
            "naive_1port_ad8302": m_ad,
            "naive_1port_vector_s31": m_1p,
            "srvs_linear_wls": {**m_lin, "gap_rmse_um": round(gap_rmse_um_lin, 2), "sweat_rmse_pct": round(sweat_rmse_pct_lin, 2)},
            "srvs_2nd_order_gn": m_gn,
            "srvs_2nd_order_ekf": {**m_ekf, "gap_rmse_um": round(gap_rmse_um_ekf, 2), "sweat_rmse_pct": round(sweat_rmse_pct_ekf, 2)},
        },
        "rejection_cmrr_db": {
            "srvs_ekf_vs_ad8302": round(cmrr_vs_ad_db, 2),
            "srvs_ekf_vs_1port_s31": round(cmrr_vs_1p_db, 2),
        },
        "runtime_us_per_frame": {
            "gauss_newton_4iter": round(1e6 * t_bench_gn / n_pts, 2),
            "ekf_2nd_order": round(1e6 * t_bench_ekf / n_pts, 2),
        },
        "failure_boundaries": bounds,
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ---- Console Report ----
    print("================ DVPR-11 (TIER 3) CLOSED-LOOP INVERSION REPORT ================")
    print(f"Scenario: 60 s @ 10 Hz | 15->45 C ramp | +/-0.25 mm bounce | 0->80% sweat | +4% deep pulses")
    print(f"Noise   : DVPR-10 v3.5-SRVS ({ph_srvs_deg:.3f}° RMS) | Plant-vs-Estimator Curvature Mismatch = {args.curv_mismatch*100:.0f}%\n")
    print(f"{'Estimator':<28} {'Deep RMSE':>11} {'Max |Err|':>11} {'Pearson r':>10}")
    for name, m in [
        ("Naive 1-Port AD8302", m_ad),
        ("Naive 1-Port Vector S31", m_1p),
        ("v3.5-SRVS Linear WLS", m_lin),
        ("v3.5-SRVS 2nd-Order GN", m_gn),
        ("v3.5-SRVS 2nd-Order EKF", m_ekf),
    ]:
        print(f"{name:<28} {m['deep_rmse_pct_diel']:10.3f}% {m['max_abs_err_pct']:10.3f}% {m['pearson_r']:10.4f}")

    print(f"\nArtifact Rejection (SRVS EKF): +{cmrr_vs_ad_db:.2f} dB vs AD8302 | +{cmrr_vs_1p_db:.2f} dB vs 1-Port S31")
    print(f"Surface Tracking (Linear WLS): Gap RMSE = {gap_rmse_um_lin:.1f} um | Sweat RMSE = {sweat_rmse_pct_lin:.1f}%")
    print(f"Surface Tracking (2nd-Ord EKF): Gap RMSE = {gap_rmse_um_ekf:.1f} um | Sweat RMSE = {sweat_rmse_pct_ekf:.1f}%")
    print(f"Edge Compute Runtime         : GN = {payload['runtime_us_per_frame']['gauss_newton_4iter']:.1f} us/frame | "
          f"EKF = {payload['runtime_us_per_frame']['ekf_2nd_order']:.1f} us/frame (zero cloud)")
    print("\n--- Honest Red-Zone Failure Boundaries (@ 50% Sweat Film) ---")
    print(f"  SRVS Linear WLS   : Green (<1.0% RMSE) up to +/-{bounds['linear_wls_green_limit_mm_at_50pct_sweat']:.2f} mm | "
          f"Red Fail (>2.5%) >= +/-{bounds['linear_wls_red_limit_mm_at_50pct_sweat']:.2f} mm")
    print(f"  SRVS 2nd-Order GN : Green (<1.0% RMSE) up to +/-{bounds['gn_2nd_order_green_limit_mm_at_50pct_sweat']:.2f} mm | "
          f"Red Fail (>2.5%) >= +/-{bounds['gn_2nd_order_red_limit_mm_at_50pct_sweat']:.2f} mm")
    print(f"\nWrote {out_json} and {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())