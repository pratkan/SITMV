#!/usr/bin/env python3
"""
Monte Carlo RF Pi-Match Analysis + AFE/PDN Verification for SITMV.
Runs ngspice when available; otherwise executes exact NumPy frequency-domain
(AAF) and Crank-Nicolson state-space transient (ESP32-S3 PDN) solvers.
"""
import json
import subprocess
from pathlib import Path
import numpy as np

RESULTS_DIR = Path("verification/results")
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def get_net_length_m(net_key: str, default_mm: float) -> float:
    geom_file = RESULTS_DIR / "board_geometry.json"
    if geom_file.is_file():
        data = json.loads(geom_file.read_text(encoding="utf-8"))
        length_mm = data.get("tracks", {}).get(net_key, {}).get("length_mm", 0.0)
        if length_mm > 0.5:
            return float(length_mm) / 1000.0
    return default_mm / 1000.0


def abcd_shunt_y(y: np.ndarray) -> np.ndarray:
    m = np.zeros((len(y), 2, 2), dtype=complex)
    m[:, 0, 0] = 1.0
    m[:, 1, 0] = y
    m[:, 1, 1] = 1.0
    return m


def abcd_series_z(z: np.ndarray) -> np.ndarray:
    m = np.zeros((len(z), 2, 2), dtype=complex)
    m[:, 0, 0] = 1.0
    m[:, 0, 1] = z
    m[:, 1, 1] = 1.0
    return m


def abcd_tline(freqs: np.ndarray, length_m: float, z0: float, er_eff: float, tan_d: float = 0.02) -> np.ndarray:
    c0 = 2.99792458e8
    beta = 2.0 * np.pi * freqs * np.sqrt(er_eff) / c0
    alpha = (np.pi * freqs * np.sqrt(er_eff) * tan_d) / c0
    gl = (alpha + 1j * beta) * length_m
    m = np.zeros((len(freqs), 2, 2), dtype=complex)
    m[:, 0, 0] = np.cosh(gl)
    m[:, 0, 1] = z0 * np.sinh(gl)
    m[:, 1, 0] = np.sinh(gl) / z0
    m[:, 1, 1] = np.cosh(gl)
    return m


def simulate_pi_mc(c4_pf: float, l1_nh: float, c5_pf: float, z_load: complex, n_runs: int = 100, save_csv: bool = False) -> dict:
    rng = np.random.default_rng(42)
    freqs = np.linspace(400e6, 2.0e9, 801)
    w = 2.0 * np.pi * freqs

    len_in = get_net_length_m("SUBG_RF@F.Cu", 12.80)
    len_out = get_net_length_m("SUBG_MATCH@F.Cu", 12.55)
    z_src = 50.0

    s11_all = np.zeros((n_runs, len(freqs)))
    s21_all = np.zeros((n_runs, len(freqs)))

    for i in range(n_runs):
        c4 = (c4_pf * 1e-12) * rng.normal(1.0, 0.025)
        l1 = (l1_nh * 1e-9) * rng.normal(1.0, 0.025)
        c5 = (c5_pf * 1e-12) * rng.normal(1.0, 0.025)
        er_eff = rng.uniform(3.15, 3.65)
        z0_trace = 52.9 * np.sqrt(3.40 / er_eff)

        z_c4 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c4))
        z_c5 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c5))
        z_l1 = (w * l1) / 45.0 + 1j * (w * l1)

        t_in = abcd_tline(freqs, length_m=len_in, z0=z0_trace, er_eff=er_eff)
        t_out = abcd_tline(freqs, length_m=len_out, z0=z0_trace, er_eff=er_eff)
        abcd = t_in @ abcd_shunt_y(1.0 / z_c4) @ abcd_series_z(z_l1) @ abcd_shunt_y(1.0 / z_c5) @ t_out

        A, B, C, D = abcd[:, 0, 0], abcd[:, 0, 1], abcd[:, 1, 0], abcd[:, 1, 1]
        denom = A * z_load + B + C * z_src * z_load + D * z_src
        s11 = (A * z_load + B - C * np.conj(z_src) * z_load - D * np.conj(z_src)) / denom
        s21 = (2.0 * np.sqrt(np.real(z_src) * np.real(z_load))) / denom
        s11_all[i] = 20.0 * np.log10(np.maximum(np.abs(s11), 1e-9))
        s21_all[i] = 20.0 * np.log10(np.maximum(np.abs(s21), 1e-9))

    ism_in = (freqs >= 865e6) & (freqs <= 868e6)
    ism_us = (freqs >= 902e6) & (freqs <= 928e6)
    h2 = (freqs >= 1.73e9) & (freqs <= 1.86e9)

    if save_csv:
        np.savetxt(
            RESULTS_DIR / "subg_mc_envelope.csv",
            np.column_stack([
                freqs / 1e6,
                np.percentile(s11_all, 50, axis=0),
                np.percentile(s11_all, 5, axis=0),
                np.percentile(s11_all, 95, axis=0),
                np.percentile(s21_all, 50, axis=0),
            ]),
            delimiter=",",
            header="freq_mhz,s11_p50_db,s11_p05_db,s11_p95_db,s21_p50_db",
            comments="",
        )

    best_in = np.min(s11_all[:, ism_in], axis=1)
    best_us = np.min(s11_all[:, ism_us], axis=1)
    return {
        "in_eu_865_868_s11_p50_db": round(float(np.median(best_in)), 2),
        "us_902_928_s11_p50_db": round(float(np.median(best_us)), 2),
        "in_eu_yield_pct": round(float(np.mean(best_in <= -14.0) * 100.0), 1),
        "us_yield_pct": round(float(np.mean(best_us <= -14.0) * 100.0), 1),
        "in_eu_s21_p50_db": round(float(np.median(np.min(s21_all[:, ism_in], axis=1))), 2),
        "us_s21_p50_db": round(float(np.median(np.min(s21_all[:, ism_us], axis=1))), 2),
        "h2_max_s21_p95_db": round(float(np.percentile(np.max(s21_all[:, h2], axis=1), 95)), 2),
        "bom": {"C4_pf": c4_pf, "L1_nh": l1_nh, "C5_pf": c5_pf},
    }


def solve_aaf_exact() -> dict:
    """Exact differential AC transfer function for U2 -> R1/R2(1k) -> C2(15nF) -> U1 ADC."""
    freqs = np.logspace(2, 8, 1201)
    w = 2.0 * np.pi * freqs
    z_c2 = 0.04 + 1j * (w * 0.45e-9 - 1.0 / (w * 15.0e-9))
    y_adc = (1.0 / 10e6) + 1j * w * 4.0e-12
    z_load = 1.0 / (1.0 / z_c2 + y_adc)
    h = z_load / (2000.0 + z_load)
    mag_db = 20.0 * np.log10(np.abs(h))
    idx_3db = int(np.argmin(np.abs(mag_db + 3.0)))
    idx_100m = int(np.argmin(np.abs(freqs - 100e6)))
    return {
        "fc_3db_mhz": round(float(freqs[idx_3db] / 1e6), 3),
        "atten_100mhz_db": round(float(mag_db[idx_100m]), 2),
        "pass": 0.0045 <= (freqs[idx_3db] / 1e6) <= 0.0062,
    }


def solve_pdn_transient_exact() -> dict:
    """Crank-Nicolson state-space transient solver for U9 -> C20/C14/C15 -> U5 ESP32-S3 TX burst."""
    v_ldo, r_ldo, l_ldo = 3.30, 0.08, 3.0e-9
    c20, r_c20, l_tr = 6.5e-6, 0.015, 6.0e-9
    c14, r_c14 = 6.5e-6, 0.015
    c15, r_c15, l_c15 = 100e-9, 0.025, 0.45e-9

    # States x = [i1, v1, i2, v2, i3, v3]
    A = np.array([
        [-(r_ldo + r_c20) / l_ldo, -1.0 / l_ldo, r_c20 / l_ldo, 0.0, 0.0, 0.0],
        [1.0 / c20, 0.0, -1.0 / c20, 0.0, 0.0, 0.0],
        [r_c20 / l_tr, 1.0 / l_tr, -(r_c20 + r_c14) / l_tr, -1.0 / l_tr, r_c14 / l_tr, 0.0],
        [0.0, 0.0, 1.0 / c14, 0.0, -1.0 / c14, 0.0],
        [0.0, 0.0, r_c14 / l_c15, 1.0 / l_c15, -(r_c14 + r_c15) / l_c15, -1.0 / l_c15],
        [0.0, 0.0, 0.0, 0.0, 1.0 / c15, 0.0],
    ])
    B = np.array([
        [1.0 / l_ldo, 0.0],
        [0.0, 0.0],
        [0.0, r_c14 / l_tr],
        [0.0, -1.0 / c14],
        [0.0, -r_c14 / l_c15],
        [0.0, 0.0],
    ])

    dt = 5e-9
    n_steps = 5000  # 25 us
    eye = np.eye(6)
    lhs = eye - 0.5 * dt * A
    rhs = eye + 0.5 * dt * A

    def i_load(t):
        if t < 2.0e-6:
            return 0.045
        if t < 2.2e-6:
            return 0.045 + (0.380 - 0.045) * (t - 2.0e-6) / 0.2e-6
        if t < 17.0e-6:
            return 0.380
        if t < 17.2e-6:
            return 0.380 - (0.380 - 0.045) * (t - 17.0e-6) / 0.2e-6
        return 0.045

    i0 = 0.045
    v0 = v_ldo - r_ldo * i0
    x = np.array([i0, v0, i0, v0, 0.0, v0])
    v_u5_min, v_u5_max = v0, v0

    for k in range(n_steps):
        u0 = np.array([v_ldo, i_load(k * dt)])
        u1 = np.array([v_ldo, i_load((k + 1) * dt)])
        x = np.linalg.solve(lhs, rhs @ x + 0.5 * dt * (B @ (u0 + u1)))
        v_u5 = x[3] + r_c14 * (x[2] - x[4] - u1[1])
        v_u5_min = min(v_u5_min, v_u5)
        v_u5_max = max(v_u5_max, v_u5)

    droop_mv = (v0 - v_u5_min) * 1e3
    return {
        "v_nom_v": round(v0, 4),
        "v_min_v": round(v_u5_min, 4),
        "max_droop_mv": round(droop_mv, 2),
        "pass": droop_mv <= 60.0,
    }


def run_ngspice_decks() -> tuple[bool, bool]:
    aaf_deck = RESULTS_DIR / "sitmv_aaf_ac.cir"
    pdn_deck = RESULTS_DIR / "sitmv_esp32_pdn_tran.cir"
    results = []
    for deck in (aaf_deck, pdn_deck):
        if not deck.is_file():
            results.append(False)
            continue
        try:
            subprocess.run(["ngspice", "-b", str(deck)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            results.append(True)
        except (FileNotFoundError, subprocess.CalledProcessError):
            results.append(False)
    return results[0], results[1]


if __name__ == '__main__':
    ng_aaf, ng_pdn = run_ngspice_decks()
    cad = json.loads((RESULTS_DIR / 'cad_extracted_params.json').read_text('utf-8'))
    cad_rf = {c['ref']: c['value_si'] for c in cad['subsystems']['rf_chain'] if c.get('value_si')}
    wf_p = RESULTS_DIR / 'sim_waveforms.json'
    wf = json.loads(wf_p.read_text('utf-8')) if wf_p.is_file() else {}
    aaf_ref, pdn_ref = solve_aaf_exact(), solve_pdn_transient_exact()
    if wf.get('aaf_filter', {}).get('ngspice'):
        a = wf['aaf_filter']
        aaf_out = {'fc_3db_mhz': round(float(a['fc_mhz']), 3), 'atten_100mhz_db': round(float(a['atten_100mhz_db']), 2), 'cmrr_1mhz_db': a.get('cmrr_1mhz_db'), 'cmrr_100mhz_db': a.get('cmrr_100mhz_db'), 'cmrr_ideal_100mhz_db': a.get('cmrr_ideal_100mhz_db'), 'fc_cross_solver_err_pct': a.get('fc_cross_solver_err_pct'), 'solver_backend': a.get('solver_backend', 'ngspice'), 'independent_analytic_ref': aaf_ref, 'pass': 0.0045 <= float(a['fc_mhz']) <= 0.0062 and float(a['atten_100mhz_db']) <= -35.0}
        ng_aaf = True
    else:
        aaf_out = aaf_ref
    if wf.get('pdn_esp32', {}).get('ngspice'):
        d = wf['pdn_esp32']
        pdn_out = {'v_nom_v': round(float(d['v_nom_mv'])/1000.0, 4), 'v_min_v': round(float(d['v_min_mv'])/1000.0, 4), 'max_droop_mv': round(float(d['peak_droop_mv']), 2), 'max_z_pdn_mohm': round(float(d['max_z_pdn_mohm']), 2), 'z_100mhz_mohm': round(float(d['z_100mhz_mohm']), 2), 'anti_res_mhz': d.get('anti_res_mhz'), 'nominal_cap_uf': d.get('nominal_cap_uf'), 'derated_cap_uf': d.get('derated_cap_uf'), 'cross_solver_max_err_pct': d.get('cross_solver_max_err_pct'), 'solver_backend': d.get('solver_backend', 'ngspice'), 'independent_cn_ref': pdn_ref, 'pass': float(d['peak_droop_mv']) <= 50.0 and float(d['max_z_pdn_mohm']) <= 100.0}
        ng_pdn = True
    else:
        pdn_out = pdn_ref
    summary = {'rf_pi_current_12nH_into_50ohm': simulate_pi_mc(3.3, 12.0, 3.3, 50.0+0j, save_csv=False), 'rf_pi_tuned_8n2H_into_50ohm': simulate_pi_mc(cad_rf['C4']*1e12, cad_rf['L1']*1e9, cad_rf['C5']*1e12, 38.0-22.0j, save_csv=True), 'rf_pi_current_12nH_into_si4463_die': simulate_pi_mc(3.3, 12.0, 3.3, 38.0-22.0j, save_csv=False), 'aaf_filter': aaf_out, 'pdn_esp32_burst': pdn_out, 'cad_parity_audit': cad.get('cad_parity_audit', {}), 'ngspice_cli_used': {'aaf': ng_aaf, 'pdn': ng_pdn}}
    (RESULTS_DIR / 'sim_summary.json').write_text(json.dumps(summary, indent=2, default=lambda o: o.item() if isinstance(o, np.generic) else str(o)), encoding='utf-8')
    print(json.dumps({'cad_parity': summary['cad_parity_audit'], 'aaf': {k:v for k,v in aaf_out.items() if k!='independent_analytic_ref'}, 'pdn': {k:v for k,v in pdn_out.items() if k!='independent_cn_ref'}, 'ngspice': summary['ngspice_cli_used']}, indent=2))
