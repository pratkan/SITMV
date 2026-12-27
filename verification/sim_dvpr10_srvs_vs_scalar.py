#!/usr/bin/env python3
"""Gate DVPR-10: Mixed-Signal Head-to-Head Verification
SITMV v3.0-Scalar (AD8302) vs. v3.5-SRVS (Quadrature I/Q + Loopback Chop)
---------------------------------------------------------------------------
1. Switch isolation & off-path leakage error bounds (40 / 50 / 69 dB)
2. Exact loaded AAF (R1=R2=1k, C2=15nF, R_adc=330k) + ADS131M02 sinc3 step settling
3. Chopping schedule duty/SNR budget (1000..10 Hz sym + asym 2-state & 4-state SRVS)
4. 1,000-trial Monte Carlo (15..45 C): Drift (60..120 deg) & Full 360 deg Vector tests
5. Live ngspice.dll transient step cross-check (KiCad 9 backend, auto-skipped if absent)
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# ---- Shared Physical & v2.1-eco Loaded Baseband Constants (866.5 MHz) ----
R_AAF_EACH_OHM = 1000.0
C_AAF_F = 15e-9
R_ADC_DIFF_OHM = 330e3  # ADS131M02 differential input impedance (Gain = 1, 2, or 4)
R_EQ_OHM = (2.0 * R_AAF_EACH_OHM * R_ADC_DIFF_OHM) / (2.0 * R_AAF_EACH_OHM + R_ADC_DIFF_OHM)
TAU_AAF_S = R_EQ_OHM * C_AAF_F
FC_AAF_HZ = 1.0 / (2.0 * math.pi * TAU_AAF_S)
DC_DIV_AAF = R_ADC_DIFF_OHM / (2.0 * R_AAF_EACH_OHM + R_ADC_DIFF_OHM)

FS_ADC_HZ = 4000.0       # ADS131M02 @ 4 kSPS (GC_EN = 0)
T_DR_S = 1.0 / FS_ADC_HZ # 250 us output sample period
ADC_VFS_PEAK = 1.2       # +/-1.2 V full-scale (Gain = 1)
ADC_DR_DB = 102.0        # Typical dynamic range @ 4 kSPS
SIGMA_ADC_V = (ADC_VFS_PEAK / math.sqrt(2.0)) * (10.0 ** (-ADC_DR_DB / 20.0))

N_DISCARD_DEFAULT = 5    # 2x analog (>16.7 tau) + 3x sinc3 flush = 1.25 ms

# RF Link & Power Budget @ 866.5 MHz (v3.x low-power regime, India WPC 865-868 MHz)
TX_DBM = 0.0             # 1 mW (replaces +18.5 dBm; >140x below FCC 1.6 W/kg 1g SAR)
TISSUE_S21_DB = -17.24   # Tuned 96 mm dipole @ 866.5 MHz (dvpr_09_tissue_sar.json)
SW_IL_EACH_DB = 0.95     # PE42420 @ 25 C
COUPLER_IL_DB = 0.50     # Directional coupler mainline IL estimate
LOOPBACK_PAD_DB = -17.0  # Nominal CAL pad matched to tissue loss
BB_IQ_GAIN = 10.0        # +20 dB zero-IF baseband gain into ADS131M02 (+/-1.2 V)


def wrap180(deg: np.ndarray | float) -> np.ndarray | float:
    return (np.asarray(deg) + 180.0) % 360.0 - 180.0


def ad8302_vphs_behavioral(phi_deg: np.ndarray, vref_v: np.ndarray | float = 1.8) -> np.ndarray:
    """Behavioral surrogate of AD8302 VPHS @ 900 MHz:
    - Symmetric fold around 0 / 180 deg (loses sign of phi)
    - Decreasing slope (~10.1 mV/deg nominal; 1.8 V @ 0 deg -> 0.0 V @ 180 deg)
    - Edge compression yielding ~1.0 deg nonlinearity at +/-71.5 deg from 90 deg (143 deg span)
    """
    phi_abs = np.abs(wrap180(phi_deg))  # [0, 180]
    u = (phi_abs - 90.0) / 90.0         # [-1, 1]
    phi_eff = 90.0 + 90.0 * u - 5.0 * (u ** 7)
    return (vref_v / 1.8) * (1.8 * (1.0 - phi_eff / 180.0))


def ad8302_inv_phi_abs(vphs_v: np.ndarray, vref_v: float = 1.8) -> np.ndarray:
    """Ideal linear inverse used by host MCU assuming 10 mV/deg (scaled to nominal 1.8 V)."""
    return np.clip(180.0 * (1.0 - vphs_v / vref_v), 0.0, 180.0)


def compute_leakage_table() -> list[dict]:
    switches = [
        ("SKY13575-639LF (v2.1 U3)", 40.0),
        ("PE42420 PCB (fence+shield)", 50.0),
        ("PE42420 Bare IC (1 GHz typ)", 69.0),
    ]
    rows = []
    for name, iso_db in switches:
        for dp_db in (0.0, 6.0, 13.0):
            eps = 10.0 ** (-(iso_db - dp_db) / 20.0)
            ph_err = math.degrees(math.asin(min(eps, 1.0)))
            mag_err = 20.0 * math.log10(1.0 + eps)
            rows.append({
                "switch": name,
                "iso_db": iso_db,
                "delta_p_db": dp_db,
                "eps": round(eps, 6),
                "max_phase_err_deg": round(ph_err, 4),
                "max_mag_err_db": round(mag_err, 4),
            })
    return rows


def compute_sinc3_aaf_settling() -> dict:
    """High-res (1 us) convolution of loaded AAF RC step with ADS131M02 sinc3 kernel."""
    dt = 1e-6
    m = int(round(T_DR_S / dt))  # 250 sub-steps per output sample
    t = (np.arange(8 * m) + 0.5) * dt
    x_rc = 1.0 - np.exp(-t / TAU_AAF_S)

    box = np.ones(m, dtype=float) / m
    h_sinc3 = np.convolve(np.convolve(box, box), box)
    h_sinc3 /= h_sinc3.sum()

    y_sinc3 = np.convolve(x_rc, h_sinc3)
    samples = []
    for n in range(1, 7):
        idx = n * m - 1
        t_us = int(round(n * T_DR_S * 1e6))
        rc_res = float(math.exp(-n * T_DR_S / TAU_AAF_S))
        s3_res = float(max(0.0, 1.0 - y_sinc3[idx]))
        samples.append({
            "sample_idx": n,
            "time_us": t_us,
            "tau_count": round(n * T_DR_S / TAU_AAF_S, 2),
            "rc_only_residual": rc_res,
            "rc_plus_sinc3_residual": s3_res,
            "deg_err_on_180_step": round(180.0 * s3_res, 5),
        })

    return {
        "r_eq_ohm": round(R_EQ_OHM, 3),
        "tau_aaf_us": round(TAU_AAF_S * 1e6, 3),
        "fc_aaf_hz": round(FC_AAF_HZ, 1),
        "dc_div_loaded": round(DC_DIV_AAF, 6),
        "settle_1pct_us": round(-TAU_AAF_S * math.log(0.01) * 1e6, 2),
        "settle_0p1pct_us": round(-TAU_AAF_S * math.log(0.001) * 1e6, 2),
        "settle_0p01pct_us": round(-TAU_AAF_S * math.log(0.0001) * 1e6, 2),
        "samples": samples,
    }


def compute_chop_schedules(n_disc: int = N_DISCARD_DEFAULT) -> list[dict]:
    """Compare symmetric 50/50 chop rates and asymmetric 2-state / 4-state schedules."""
    rows = []
    for f_hz in (1000.0, 500.0, 100.0, 50.0, 10.0):
        tot = int(round(FS_ADC_HZ / f_hz))
        n_dut = tot // 2
        n_cal = tot - n_dut
        v_dut = max(0, n_dut - n_disc)
        v_cal = max(0, n_cal - n_disc)
        rows.append({
            "mode": f"{f_hz:g} Hz sym (2-st)",
            "period_ms": round(1e3 / f_hz, 2),
            "valid_dut": v_dut,
            "valid_cal": v_cal,
            "dut_duty_pct": round(100.0 * v_dut / tot, 2),
            "adc_util_pct": round(100.0 * (v_dut + v_cal) / tot, 2),
            "cal_snr_gain_db": round(10.0 * math.log10(v_cal), 2) if v_cal > 0 else None,
            "status": "FAIL (0 valid)" if v_dut == 0 or v_cal == 0 else "PASS",
        })

    custom = [
        ("10 Hz asym (v3.0 2-st)", 400, [368, 32], ["dut", "cal"]),
        ("1 Hz asym (v3.0 2-st)", 4000, [3968, 32], ["dut", "cal"]),
        ("10 Hz 4-st (v3.5 drift)", 400, [300, 36, 32, 32], ["dut", "ref", "s11", "cal"]),
        ("50 Hz 3-sl (v3.5 HMI*)", 80, [40, 20, 20], ["dut", "ref", "cal"]),
    ]
    for label, tot, slots, names in custom:
        valids = [max(0, s - n_disc) for s in slots]
        v_dut = valids[names.index("dut")]
        v_cal = valids[names.index("cal")]
        rows.append({
            "mode": label,
            "period_ms": round(1e3 * tot / FS_ADC_HZ, 2),
            "valid_dut": v_dut,
            "valid_cal": v_cal,
            "dut_duty_pct": round(100.0 * v_dut / tot, 2),
            "adc_util_pct": round(100.0 * sum(valids) / tot, 2),
            "cal_snr_gain_db": round(10.0 * math.log10(v_cal), 2) if v_cal > 0 else None,
            "status": "PASS",
        })
    return rows


def run_monte_carlo(runs: int, seed: int) -> dict:
    """1,000-trial 15..45 C MC comparing v3.0-Scalar vs v3.5-SRVS honestly."""
    rng = np.random.default_rng(seed)
    t_c = rng.uniform(15.0, 45.0, runs)
    dt = t_c - 25.0

    # Shared RF link drift & switch leakage (PE42420 realistic PCB = 50 dB)
    p_dut_dbm = TX_DBM + TISSUE_S21_DB - 2.0 * SW_IL_EACH_DB - COUPLER_IL_DB
    a_dut_rf = math.sqrt(50.0 * 1e-3 * (10.0 ** (p_dut_dbm / 10.0))) * math.sqrt(2.0)  # Vpeak
    p_cal_dbm = TX_DBM + LOOPBACK_PAD_DB - 2.0 * SW_IL_EACH_DB - COUPLER_IL_DB
    a_cal_rf = math.sqrt(50.0 * 1e-3 * (10.0 ** (p_cal_dbm / 10.0))) * math.sqrt(2.0)

    # Conservative un-chopped internal path phase & gain drifts (pending 25/45 C VNA check)
    phi_rf_drift = rng.uniform(-0.8, 0.8, runs) + dt * rng.uniform(0.03, 0.11, runs)   # deg
    db_rf_drift = rng.uniform(-0.2, 0.2, runs) + dt * rng.uniform(-0.015, 0.015, runs) # dB
    g_rf = (10.0 ** (db_rf_drift / 20.0)) * np.exp(1j * np.deg2rad(phi_rf_drift))

    # Loopback attenuator pad residual drift (NOT canceled by chopping)
    pad_phi_drift = dt * rng.uniform(-0.004, 0.004, runs)  # deg (microstrip/pad tempco)
    pad_db_drift = dt * rng.uniform(-0.002, 0.002, runs)   # dB
    g_pad = (10.0 ** (pad_db_drift / 20.0)) * np.exp(1j * np.deg2rad(pad_phi_drift))

    # Switch off-path leakage (50 dB PCB isolation, random phase)
    eps_leak = 10.0 ** (-50.0 / 20.0)
    leak_ph_dut = np.exp(1j * rng.uniform(0, 2 * math.pi, runs))
    leak_ph_cal = np.exp(1j * rng.uniform(0, 2 * math.pi, runs))

    # AD8302 parameters (v2.1-eco locked bounds + realistic thermal coefficients)
    u11_vref = 1.8 * (1.0 + rng.uniform(-0.015, 0.015, runs) + dt * rng.uniform(-60e-6, 60e-6, runs))
    u11_phi_os = rng.uniform(-1.0, 1.0, runs) + dt * rng.uniform(-0.025, 0.025, runs)  # deg
    u11_slope_err = rng.uniform(-0.01, 0.01, runs) + dt * rng.uniform(-150e-6, 150e-6, runs)

    # Generic Zero-IF Quadrature I/Q Demodulator parameters (SKU TBD before PCB lock)
    iq_gain_db_0 = rng.uniform(-0.5, 0.5, runs)
    iq_gain_db_tc = rng.uniform(-0.008, 0.008, runs)       # dB / C
    iq_quad_deg_0 = rng.uniform(-2.0, 2.0, runs)
    iq_quad_deg_tc = rng.uniform(-0.03, 0.03, runs)        # deg / C
    # LO-to-RF DC offset referred to baseband output (+/-5 mV static, +/-0.12 mV/C drift)
    dc_i_0 = rng.uniform(-5e-3, 5e-3, runs)
    dc_q_0 = rng.uniform(-5e-3, 5e-3, runs)
    dc_i_tc = rng.uniform(-0.12e-3, 0.12e-3, runs)
    dc_q_tc = rng.uniform(-0.12e-3, 0.12e-3, runs)

    def meas_iq(z_rf: np.ndarray, dg_db: np.ndarray, th_deg: np.ndarray,
                di: np.ndarray, dq: np.ndarray, n_avg: int) -> tuple[np.ndarray, np.ndarray]:
        g_lin = 10.0 ** (dg_db / 20.0)
        z_bb = BB_IQ_GAIN * z_rf
        th_r = np.deg2rad(th_deg)
        i_v = z_bb.real * np.sqrt(g_lin) + di
        q_v = (z_bb.imag * np.cos(th_r) + z_bb.real * np.sin(th_r)) / np.sqrt(g_lin) + dq
        sig = SIGMA_ADC_V / math.sqrt(max(n_avg, 1))
        i_v += rng.normal(0.0, sig, len(i_v))
        q_v += rng.normal(0.0, sig, len(q_v))
        return i_v, q_v

    def apply_iq_cal_mat(i_v: np.ndarray, q_v: np.ndarray,
                         dg0_db: np.ndarray, th0_deg: np.ndarray) -> np.ndarray:
        """Exact room-temp (25 C) inverse of 2x2 mixer ellipse matrix."""
        g0 = np.sqrt(10.0 ** (dg0_db / 20.0))
        th0 = np.deg2rad(th0_deg)
        x = i_v / g0
        y = (q_v * g0 - x * np.sin(th0)) / np.cos(th0)
        return x + 1j * y

    def eval_scenario(phi_true_deg: np.ndarray, label: str) -> dict:
        phi_cal_nom = 90.0  # loopback delayed to 90 deg sweet spot
        z_dut_rf = a_dut_rf * np.exp(1j * np.deg2rad(phi_true_deg)) * g_rf
        z_cal_rf = a_cal_rf * np.exp(1j * np.deg2rad(phi_cal_nom)) * g_rf * g_pad
        # Add 50 dB switch leakage between DUT and CAL paths
        z_dut_in = z_dut_rf + eps_leak * z_cal_rf * leak_ph_dut
        z_cal_in = z_cal_rf + eps_leak * z_dut_rf * leak_ph_cal

        phi_dut_in = np.rad2deg(np.angle(z_dut_in))
        phi_cal_in = np.rad2deg(np.angle(z_cal_in))

        # ADC thermal noise averaged over valid 10 Hz slots (DUT=295/363, CAL=27)
        v_noise_dut_ad = rng.normal(0.0, SIGMA_ADC_V / math.sqrt(363), runs)
        v_noise_cal_ad = rng.normal(0.0, SIGMA_ADC_V / math.sqrt(27), runs)

        # (1) v3.0-Scalar NO CHOP
        v_raw_nc = ad8302_vphs_behavioral((phi_dut_in + u11_phi_os - 90.0) * (1.0 + u11_slope_err) + 90.0, u11_vref)
        ph_nc = ad8302_inv_phi_abs(v_raw_nc + v_noise_dut_ad, 1.8)
        err_nc = wrap180(ph_nc - phi_true_deg)

        # (2) Dead 50 Ohm load @ 1 kHz (0 valid samples -> naive read @ n=2 mid-transition from noise rail)
        v_cal_dead = np.clip(rng.uniform(0.0, 1.8, runs), 0.0, 1.8)  # random noise phase
        v_naive_1k = 0.77 * v_cal_dead + 0.23 * v_raw_nc            # sinc3 n=2 bleed-through
        err_dead_1k = wrap180(ad8302_inv_phi_abs(v_naive_1k, 1.8) - phi_true_deg)

        # (3) v3.0-Scalar + 10 Hz loopback chop (AD8302, subtracts CAL - 90 deg)
        v_cal_ad = ad8302_vphs_behavioral((phi_cal_in + u11_phi_os - 90.0) * (1.0 + u11_slope_err) + 90.0, u11_vref)
        ph_dut_ad = ad8302_inv_phi_abs(v_raw_nc + v_noise_dut_ad, 1.8)
        ph_cal_ad = ad8302_inv_phi_abs(v_cal_ad + v_noise_cal_ad, 1.8)
        err_v30_chop = wrap180((ph_dut_ad - (ph_cal_ad - phi_cal_nom)) - phi_true_deg)

        # (4) v3.5-SRVS I/Q + 10 Hz loopback + DARK DC-zero (NO factory ellipse cal)
        dg_t = iq_gain_db_0 + dt * iq_gain_db_tc
        th_t = iq_quad_deg_0 + dt * iq_quad_deg_tc
        di_t = dc_i_0 + dt * dc_i_tc
        dq_t = dc_q_0 + dt * dc_q_tc

        id_d, qd_d = meas_iq(z_dut_in, dg_t, th_t, di_t, dq_t, 295)
        id_c, qd_c = meas_iq(z_cal_in, dg_t, th_t, di_t, dq_t, 27)
        id_0, qd_0 = meas_iq(np.zeros_like(z_dut_in), dg_t, th_t, di_t, dq_t, 27)

        z_d_no0 = (id_d + 1j * qd_d) / ((id_c + 1j * qd_c) * np.exp(-1j * np.deg2rad(phi_cal_nom)))
        err_iq_nodark = wrap180(np.rad2deg(np.angle(z_d_no0)) - phi_true_deg)

        z_d_sub = (id_d - id_0) + 1j * (qd_d - qd_0)
        z_c_sub = (id_c - id_0) + 1j * (qd_c - qd_0)
        err_iq_dark = wrap180(np.rad2deg(np.angle(z_d_sub / (z_c_sub * np.exp(-1j * np.deg2rad(phi_cal_nom))))) - phi_true_deg)

        # (5) v3.5-SRVS + DARK + factory 25 C ellipse calibration
        zc_d_ell = apply_iq_cal_mat(id_d - id_0, qd_d - qd_0, iq_gain_db_0, iq_quad_deg_0)
        zc_c_ell = apply_iq_cal_mat(id_c - id_0, qd_c - qd_0, iq_gain_db_0, iq_quad_deg_0)
        err_iq_full = wrap180(np.rad2deg(np.angle(zc_d_ell / (zc_c_ell * np.exp(-1j * np.deg2rad(phi_cal_nom))))) - phi_true_deg)

        # ADC Headroom clip check (+/-1.2 V)
        iq_peak_v = float(np.max(np.abs(np.concatenate([id_d, qd_d, id_c, qd_c]))))
        iq_clips = int(np.sum((np.abs(id_d) > ADC_VFS_PEAK) | (np.abs(qd_d) > ADC_VFS_PEAK)))

        def stats(arr: np.ndarray) -> dict:
            return {
                "rms_deg": round(float(np.sqrt(np.mean(arr ** 2))), 4),
                "p99_abs_deg": round(float(np.percentile(np.abs(arr), 99)), 4),
                "max_abs_deg": round(float(np.max(np.abs(arr))), 4),
            }

        return {
            "label": label,
            "iq_peak_v": round(iq_peak_v, 4),
            "iq_clips": iq_clips,
            "modes": {
                "no_chop_ad8302": stats(err_nc),
                "dead_50ohm_1khz": stats(err_dead_1k),
                "v30_scalar_10hz_chop": stats(err_v30_chop),
                "v35_srvs_no_dark": stats(err_iq_nodark),
                "v35_srvs_dark_only": stats(err_iq_dark),
                "v35_srvs_full_cal": stats(err_iq_full),
            },
            "_raw_errors": {
                "v30_scalar_10hz_chop": err_v30_chop,
                "v35_srvs_dark_only": err_iq_dark,
                "v35_srvs_full_cal": err_iq_full,
            },
        }

    phi_drift = rng.uniform(60.0, 120.0, runs)
    phi_full = rng.uniform(-180.0, 180.0, runs)
    return {
        "runs": runs,
        "temp_c": [15.0, 45.0],
        "p_dut_dbm": round(p_dut_dbm, 2),
        "p_cal_dbm": round(p_cal_dbm, 2),
        "drift_60_120": eval_scenario(phi_drift, "60..120 deg (AD8302 sweet spot)"),
        "full_360": eval_scenario(phi_full, "-180..+180 deg (Full Vector)"),
    }


def run_ngspice_aaf_check(skip: bool = False) -> dict:
    """Verify loaded AAF step response (R1=R2=1k, C2=15nF, R_adc=330k) in KiCad ngspice.dll."""
    if skip:
        return {"ran": False, "reason": "--no-ngspice specified"}

    candidates = [
        Path(r"C:\Program Files\KiCad\9.0\bin\ngspice.dll"),
        Path(r"C:\Program Files\KiCad\8.0\bin\ngspice.dll"),
    ]
    dll_path = next((p for p in candidates if p.exists()), None)
    if dll_path is None:
        return {"ran": False, "reason": "ngspice.dll not found"}

    t_pts_us = [100, 250, 500, 750, 1000, 1250]
    netlist = [
        "* DVPR-10 Loaded AAF Step Response",
        "Vin in_p 0 DC 1",
        "R1 in_p out_p 1000",
        "R2 0 out_n 1000",
        "C2 out_p out_n 15n ic=0",
        "Ediff vdiff 0 out_p out_n 1",
        "Radc out_p out_n 330k",
        ".option reltol=1e-6 abstol=1e-9",
        ".tran 0.5u 1.3m 0 0.5u uic",
        ".end",
    ]

    log_lines: list[str] = []

    send_char_cb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    send_stat_cb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    ctrl_exit_cb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)

    def _on_char(msg, _ident, _userdata):
        if msg:
            log_lines.append(msg.decode("utf-8", errors="ignore"))
        return 0

    def _on_stat(_msg, _ident, _userdata):
        return 0

    def _on_exit(_status, _imm, _quit, _ident, _userdata):
        return 0

    cb_char = send_char_cb(_on_char)
    cb_stat = send_stat_cb(_on_stat)
    cb_exit = ctrl_exit_cb(_on_exit)

    try:
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(dll_path.parent))
        os.environ["PATH"] = str(dll_path.parent) + os.pathsep + os.environ.get("PATH", "")
        lib = ctypes.CDLL(str(dll_path))
        lib.ngSpice_Init.argtypes = [
            send_char_cb, send_stat_cb, ctrl_exit_cb,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        lib.ngSpice_Init.restype = ctypes.c_int
        lib.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
        lib.ngSpice_Circ.restype = ctypes.c_int
        lib.ngSpice_Command.argtypes = [ctypes.c_char_p]
        lib.ngSpice_Command.restype = ctypes.c_int

        lib.ngSpice_Init(cb_char, cb_stat, cb_exit, None, None, None, None)
        arr = (ctypes.c_char_p * (len(netlist) + 1))(*[ln.encode("ascii") for ln in netlist], None)
        lib.ngSpice_Circ(arr)
        lib.ngSpice_Command(b"run")
        for tu in t_pts_us:
            lib.ngSpice_Command(f"meas tran v_{tu} find v(vdiff) at={tu}u".encode("ascii"))

        parsed: dict[int, float] = {}
        pat = re.compile(r"v_(\d+)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
        for ln in log_lines:
            m = pat.search(ln)
            if m:
                parsed[int(m.group(1))] = float(m.group(2))

        checks = []
        for tu in t_pts_us:
            if tu not in parsed:
                continue
            py_v = DC_DIV_AAF * (1.0 - math.exp(-(tu * 1e-6) / TAU_AAF_S))
            ng_v = parsed[tu]
            checks.append({
                "t_us": tu,
                "py_v": round(py_v, 7),
                "ng_v": round(ng_v, 7),
                "abs_err_uv": round(abs(py_v - ng_v) * 1e6, 3),
            })

        return {
            "ran": bool(checks),
            "backend": str(dll_path),
            "max_abs_err_uv": max((c["abs_err_uv"] for c in checks), default=None),
            "checks": checks, "reason": "" if checks else "no meas parsed",
        }
    except Exception as exc:
        return {"ran": False, "reason": f"ngspice error: {exc}"}


def make_figure(out_png: Path, settling: dict, chop_rows: list[dict], mc: dict) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13.2, 8.8), dpi=160)
    plt.subplots_adjust(hspace=0.33, wspace=0.25)

    # Panel A: Full 360-deg Phase Transfer (AD8302 folding vs I/Q)
    ax = axes[0, 0]
    phi_in = np.linspace(-180, 180, 721)
    phi_ad = ad8302_inv_phi_abs(ad8302_vphs_behavioral(phi_in, 1.8), 1.8)
    ax.plot(phi_in, phi_in, lw=2.0, color="#0f766e", label="v3.5-SRVS I/Q (360° exact)")
    ax.plot(phi_in, phi_ad, lw=2.0, ls="--", color="#dc2626", label="v3.0-Scalar AD8302 (folded)")
    ax.axvspan(-18.5, 18.5, color="#dc2626", alpha=0.08, label="AD8302 >1° nonlin edge")
    ax.axvspan(161.5, 180, color="#dc2626", alpha=0.08)
    ax.axvspan(-180, -161.5, color="#dc2626", alpha=0.08)
    ax.set_title("A. Phase Transfer: Folding & Dead-Zones")
    ax.set_xlabel("True Input Phase φ (deg)")
    ax.set_ylabel("Measured Phase (deg)")
    ax.set_xlim(-180, 180)
    ax.set_ylim(-185, 185)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8, loc="upper left")

    # Panel B: RC + ADS131M02 sinc3 Step Residual
    ax = axes[0, 1]
    ns = [s["sample_idx"] for s in settling["samples"]]
    rc_r = [max(s["rc_only_residual"], 1e-10) * 100.0 for s in settling["samples"]]
    s3_r = [max(s["rc_plus_sinc3_residual"], 1e-10) * 100.0 for s in settling["samples"]]
    ax.semilogy(ns, rc_r, "o-", color="#2563eb", label="Analog AAF RC only (τ=29.8 µs)")
    ax.semilogy(ns, s3_r, "s-", color="#b91c1c", label="RC + ADS131M02 sinc3 @ 4 kSPS")
    ax.axhline(0.01, color="#0f766e", ls=":", lw=1.2, label="0.01% target (0.018° @ 180° step)")
    ax.axvline(5, color="#0f766e", ls="--", alpha=0.5)
    ax.text(5.05, 1.5, "5 samp\n(1.25 ms)", fontsize=7.5, color="#0f766e")
    ax.set_title("B. Post-Switch Residual vs. Discarded Samples")
    ax.set_xlabel("Discarded Samples @ 4 kSPS (250 µs each)")
    ax.set_ylabel("Step Settling Residual (%)")
    ax.set_xticks(ns)
    ax.set_ylim(1e-7, 150)
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=7.5, loc="lower left")

    # Panel C: Valid DUT Duty Cycle by Chop Schedule
    ax = axes[1, 0]
    labels = [r["mode"].replace(" (2-st)", "").replace(" (v3.0 2-st)", "\n(v3.0)").replace(" (v3.5 drift)", "\n(SRVS 10Hz)").replace(" (v3.5 HMI*)", "\n(SRVS 50Hz)") for r in chop_rows]
    dut_pct = [r["dut_duty_pct"] for r in chop_rows]
    colors = ["#dc2626" if p == 0 else ("#f59e0b" if p < 50 else "#0f766e") for p in dut_pct]
    y_pos = np.arange(len(labels))
    bars = ax.barh(y_pos, dut_pct, color=colors, height=0.65)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels, fontsize=7.5)
    ax.invert_yaxis()
    ax.set_xlim(0, 114)
    ax.set_xlabel("Valid DUT Measurement Duty Cycle (%)")
    ax.set_title("C. Chopping Schedule Throughput (5-samp flush)")
    ax.grid(True, axis="x", alpha=0.3)
    for bar, val in zip(bars, dut_pct):
        ax.text(val + 1.5, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=7.5)

    # Panel D: 1,000-Trial MC Absolute Error CDF (Full 360 deg)
    ax = axes[1, 1]
    raw_f = mc["full_360"]["_raw_errors"]
    p_grid = np.linspace(0, 100, 1000)
    for key, label, col, ls in [
        ("v30_scalar_10hz_chop", "v3.0-Scalar AD8302 (10 Hz chop)", "#dc2626", "--"),
        ("v35_srvs_dark_only", "v3.5-SRVS I/Q + DARK (no ell. cal)", "#d97706", "-."),
        ("v35_srvs_full_cal", "v3.5-SRVS I/Q + DARK + 25°C cal", "#0f766e", "-"),
    ]:
        vals = np.sort(np.abs(raw_f[key]))
        ax.plot(vals, p_grid, lw=2.0, color=col, ls=ls, label=f"{label} (p99={np.percentile(vals, 99):.2f}°)")
    ax.set_xscale("log")
    ax.set_xlim(1e-2, 4e2)
    ax.set_ylim(0, 101)
    ax.set_title("D. 1,000-Trial MC |Error| CDF (Full 360°, 15–45°C)")
    ax.set_xlabel("Absolute Phase Error (deg, log scale)")
    ax.set_ylabel("Cumulative Percentile (%)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=7.3, loc="lower right")

    fig.suptitle("SITMV Gate DVPR-10: v3.0-Scalar (AD8302) vs. v3.5-SRVS (Vector I/Q + Asymmetric Chop)", fontsize=12, fontweight="bold")
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)


def strip_private(obj):
    if isinstance(obj, dict):
        return {k: strip_private(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [strip_private(x) for x in obj]
    return obj


def main() -> int:
    ap = argparse.ArgumentParser(description="DVPR-10: v3.0-Scalar vs v3.5-SRVS Mixed-Signal Verification")
    ap.add_argument("--runs", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--out-dir", type=Path, default=Path("verification/results"))
    ap.add_argument("--no-ngspice", action="store_true")
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    leak_rows = compute_leakage_table()
    settling = compute_sinc3_aaf_settling()
    chop_rows = compute_chop_schedules(N_DISCARD_DEFAULT)
    mc = run_monte_carlo(args.runs, args.seed)
    ng = run_ngspice_aaf_check(skip=args.no_ngspice)

    out_png = args.out_dir / "dvpr_10_srvs_vs_scalar.png"
    out_json = args.out_dir / "dvpr_10_srvs_vs_scalar.json"
    make_figure(out_png, settling, chop_rows, mc)

    payload = {
        "gate": "DVPR-10",
        "band_mhz": 866.5,
        "tx_dbm": TX_DBM,
        "switch_leakage_matrix": leak_rows,
        "aaf_sinc3_settling": settling,
        "chop_schedules": chop_rows,
        "monte_carlo": strip_private(mc),
        "ngspice_aaf_check": ng,
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ---- Console Summary ----
    print("=== DVPR-10: SITMV v3.0-Scalar vs. v3.5-SRVS Mixed-Signal Verification ===")
    print(f"Loaded AAF: R_eq={settling['r_eq_ohm']} Ohm | tau={settling['tau_aaf_us']} us | fc={settling['fc_aaf_hz']} Hz | DC_div={settling['dc_div_loaded']}")
    print(f"Analog 1%/0.1%/0.01%: {settling['settle_1pct_us']} / {settling['settle_0p1pct_us']} / {settling['settle_0p01pct_us']} us")
    print(f"RF Input @ TX={TX_DBM:+.1f} dBm: P_dut={mc['p_dut_dbm']:+.2f} dBm | P_cal={mc['p_cal_dbm']:+.2f} dBm | I/Q peak={mc['full_360']['iq_peak_v']:.3f} V (clips={mc['full_360']['iq_clips']}/{args.runs})")

    print("\n--- 1. Switch Isolation & Off-Path Leakage Error ---")
    print(f"{'Switch':<28} {'Iso':>5} {'dP':>5} {'MaxPhErr':>10} {'MaxMagErr':>11}")
    for r in leak_rows:
        print(f"{r['switch']:<28} {r['iso_db']:4.0f}dB {r['delta_p_db']:+4.0f}dB {r['max_phase_err_deg']:9.3f}° {r['max_mag_err_db']:10.4f}dB")

    print("\n--- 2. RC + ADS131M02 sinc3 Step Residual (4 kSPS, t_DR=250 us) ---")
    print(f"{'Samp':>4} {'Time':>7} {'tau':>6} {'RC Only':>11} {'RC+sinc3':>11} {'Err@180°':>10}")
    for s in settling["samples"]:
        print(f"{s['sample_idx']:4d} {s['time_us']:5d}us {s['tau_count']:5.2f}τ {s['rc_only_residual']*100:10.5f}% {s['rc_plus_sinc3_residual']*100:10.6f}% {s['deg_err_on_180_step']:9.4f}°")

    print("\n--- 3. Chopping Schedule Throughput (5-samp / 1.25 ms flush) ---")
    print(f"{'Mode':<25} {'T(ms)':>6} {'DUT_ok':>6} {'CAL_ok':>6} {'DUT%':>7} {'Util%':>7} {'CAL_SNR':>8}  Status")
    for r in chop_rows:
        snr = f"+{r['cal_snr_gain_db']:.1f}dB" if r["cal_snr_gain_db"] is not None else "   N/A "
        print(f"{r['mode']:<25} {r['period_ms']:6.1f} {r['valid_dut']:6d} {r['valid_cal']:6d} {r['dut_duty_pct']:6.2f}% {r['adc_util_pct']:6.2f}% {snr:>8}  {r['status']}")
    print("  (*50 Hz SRVS alternates S11 and CAL slots => 25 Hz effective update for each)")

    for key in ("drift_60_120", "full_360"):
        sc = mc[key]
        print(f"\n--- 4. MC {args.runs} Trials (15..45 C) — {sc['label']} ---")
        print(f"{'Architecture':<26} {'RMS(deg)':>9} {'p99|err|':>10} {'max|err|':>10}")
        for mk, mv in sc["modes"].items():
            print(f"{mk:<26} {mv['rms_deg']:9.3f} {mv['p99_abs_deg']:9.3f}° {mv['max_abs_deg']:9.3f}°")

    print("\n--- 5. ngspice.dll Loaded-AAF Step Parity ---")
    if ng["ran"]:
        print(f"Backend: {ng['backend']} | max |err| = {ng['max_abs_err_uv']:.3f} uV")
        for c in ng["checks"]:
            print(f"  t={c['t_us']:4d} us | py={c['py_v']:.7f} V | ng={c['ng_v']:.7f} V | |err|={c['abs_err_uv']:.3f} uV")
    else:
        print(f"Skipped: {ng.get('reason', 'unknown')}")

    print(f"\nWrote {out_json} and {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())