#!/usr/bin/env python3
"""
Monte Carlo RF Pi-Match Analysis + Ngspice AFE/PDN Transient Verification for SITMV.
Uses actual routed trace lengths from board_geometry.json when available.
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


def simulate_subg_pi_match_mc(n_runs: int = 100, seed: int = 42) -> dict:
    """100-run Monte Carlo on J3 -> SUBG_RF -> C4(3.3pF)-L1(12nH)-C5(3.3pF) -> SUBG_MATCH -> U4(SI4463)."""
    rng = np.random.default_rng(seed)
    freqs = np.linspace(400e6, 2.0e9, 801)
    w = 2.0 * np.pi * freqs

    len_in = get_net_length_m("SUBG_RF@F.Cu", 12.0)
    len_out = get_net_length_m("SUBG_MATCH@F.Cu", 13.5)

    s11_all = np.zeros((n_runs, len(freqs)))
    s21_all = np.zeros((n_runs, len(freqs)))

    z_src = 50.0
    z_load = 38.0 - 22.0j  # SI4463 Sub-GHz port impedance

    for i in range(n_runs):
        c4 = 3.3e-12 * rng.normal(1.0, 0.025)
        l1 = 12.0e-9 * rng.normal(1.0, 0.025)
        c5 = 3.3e-12 * rng.normal(1.0, 0.025)
        er_eff = rng.uniform(3.15, 3.65)
        z0_trace = 50.0 * np.sqrt(3.40 / er_eff)

        z_c4 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c4))
        z_c5 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c5))
        z_l1 = (w * l1) / 45.0 + 1j * (w * l1)

        t_in = abcd_tline(freqs, length_m=len_in, z0=z0_trace, er_eff=er_eff)
        t_out = abcd_tline(freqs, length_m=len_out, z0=z0_trace, er_eff=er_eff)

        abcd = (
            t_in
            @ abcd_shunt_y(1.0 / z_c4)
            @ abcd_series_z(z_l1)
            @ abcd_shunt_y(1.0 / z_c5)
            @ t_out
        )
        A, B, C, D = abcd[:, 0, 0], abcd[:, 0, 1], abcd[:, 1, 0], abcd[:, 1, 1]
        denom = A * z_load + B + C * z_src * z_load + D * z_src
        s11 = (A * z_load + B - C * np.conj(z_src) * z_load - D * np.conj(z_src)) / denom
        s21 = (2.0 * np.sqrt(np.real(z_src) * np.real(z_load))) / denom

        s11_all[i] = 20.0 * np.log10(np.maximum(np.abs(s11), 1e-9))
        s21_all[i] = 20.0 * np.log10(np.maximum(np.abs(s21), 1e-9))

    ism_in_eu = (freqs >= 865e6) & (freqs <= 868e6)
    ism_us = (freqs >= 902e6) & (freqs <= 928e6)
    ism_all = ism_in_eu | ism_us
    h2_mask = (freqs >= 1.73e9) & (freqs <= 1.86e9)

    best_in_eu = np.min(s11_all[:, ism_in_eu], axis=1)
    best_us = np.min(s11_all[:, ism_us], axis=1)
    best_any = np.min(s11_all[:, ism_all], axis=1)
    worst_s11 = np.max(s11_all[:, ism_all], axis=1)
    h2_rej = np.max(s21_all[:, h2_mask], axis=1)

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

    return {
        "in_eu_865_868_min_s11_p50_db": round(float(np.median(best_in_eu)), 2),
        "us_902_928_min_s11_p50_db": round(float(np.median(best_us)), 2),
        "ism_worst_s11_p95_db": round(float(np.percentile(worst_s11, 95)), 2),
        "mc_pass_yield_pct": round(float(np.mean(best_any <= -14.0) * 100.0), 1),
        "h2_max_s21_p95_db": round(float(np.percentile(h2_rej, 95)), 2),
    }


def write_ngspice_decks() -> tuple[Path, Path]:
    aaf_deck = RESULTS_DIR / "sitmv_aaf_ac.cir"
    aaf_deck.write_text(
        """* SITMV Differential Anti-Aliasing Filter (U2 VGA -> R1/R2 49.9R -> C2 1nF -> U1 24-bit ADC)
Vdiff in_p in_n DC 0 AC 1
R1 in_p adc_p 49.9
R2 in_n adc_n 49.9
C2 adc_p c2_mid 1n
Rc2 c2_mid c2_l 0.04
Lc2 c2_l adc_n 0.4n
Radc adc_p adc_n 10Meg
Cadc adc_p adc_n 4p
.ac dec 200 1k 100Meg
.control
run
wrdata verification/results/aaf_ac.txt vdb(adc_p,adc_n) vp(adc_p,adc_n)
quit
.endc
.end
""",
        encoding="utf-8",
    )

    pdn_deck = RESULTS_DIR / "sitmv_esp32_pdn_tran.cir"
    pdn_deck.write_text(
        """* SITMV +3V3_DIG PDN Transient (U9 LDO -> C20 10uF + C14 10uF + C15 100nF -> U5 ESP32-S3 TX Burst)
Vldo n_ldo 0 DC 3.30
Rldo n_ldo n_rail 0.08
Lldo n_rail n_c20 3n
C20 n_c20 c20_r 6.5u
Rc20 c20_r 0 0.015
Ltrace n_c20 n_u5 6n
C14 n_u5 c14_r 6.5u
Rc14 c14_r 0 0.015
C15 n_u5 c15_r 100n
Rc15 c15_r 0 0.025
Lc15 c15_r 0 0.45n
Iesp n_u5 0 PULSE(0.045 0.380 2u 200n 200n 15u 40u)
.tran 10n 25u
.control
run
wrdata verification/results/pdn_tran.txt v(n_u5)
quit
.endc
.end
""",
        encoding="utf-8",
    )
    return aaf_deck, pdn_deck


def run_ngspice_if_available(deck: Path) -> bool:
    try:
        subprocess.run(["ngspice", "-b", str(deck)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


if __name__ == "__main__":
    rf_summary = simulate_subg_pi_match_mc(n_runs=100)
    aaf_deck, pdn_deck = write_ngspice_decks()
    summary = {
        "rf_pi_match_mc": rf_summary,
        "ngspice_aaf_ran": run_ngspice_if_available(aaf_deck),
        "ngspice_pdn_ran": run_ngspice_if_available(pdn_deck),
    }
    (RESULTS_DIR / "sim_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))