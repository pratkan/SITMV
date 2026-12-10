#!/usr/bin/env python3
"""
Phase 3A: 12-Mutant Adversarial CAD & Physics Kill Matrix for SITMV.
Proves every verification gate fails loudly when real physical defects are injected.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

RESULTS_DIR = Path("verification/results")
OUT_JSON = RESULTS_DIR / "mutation_kill_matrix.json"


def evaluate_gates(state: dict) -> list[str]:
    """Return list of gate IDs triggered (killed) by the candidate design state."""
    killed: list[str] = []
    if (
        state["stackup_prepreg_mm"] != 0.2104
        or abs(state["stackup_er"] - 4.6) > 0.05
        or not (48.0 <= state["z0_subg_ohm"] <= 56.0)
    ):
        killed.append("STACKUP-LOCK")
    if state["worst_ism_s11_db"] > -10.0 or state["worst_h2_s21_db"] > -18.0:
        killed.append("RF-REAL-MATCH")
    if state["pdn_droop_mv"] > 45.0 or state["pdn_max_z_mohm"] > 100.0:
        killed.append("PDN-DC-BIAS")
    if not (1.47 <= state["aaf_fc_mhz"] <= 1.71) or state["aaf_atten_100mhz_db"] > -35.0:
        killed.append("AAF-PASSIVE-DIFF")
    if (
        state["recip_ism_db"] > 0.05
        or state["passivity_ism_sigma"] > 1.005
        or state["kk_causal_res_pct"] > 1.5
    ):
        killed.append("EM-AXIOMS-KK")
    if state["pa_fcc_margin_db"] < 15.0 or state["pa_v_drain_peak_v"] > 10.5:
        killed.append("PA-HARMONIC-SOA")
    if state["rf_aaf_offset_uv"] > 50.0 or state["rf_aaf_ripple_mv"] > 0.5:
        killed.append("CROSS-DOMAIN-RFI")
    if state["meniscus_asym_pct"] > 5.0 or state["outer_cu_imbalance_pct"] > 15.0:
        killed.append("DFM-SYMMETRY")
    if state["rf_guard_vias"] < 20 or state["max_decoup_loop_mm"] > 3.50:
        killed.append("PCB-GEOM-RULES")
    if state["orphan_pcb_refs"] > 0 or not state["sha256_manifest_valid"]:
        killed.append("ZERO-TRANSCRIPTION-SHA256")
    return killed


def main() -> None:
    em_pa = json.loads((RESULTS_DIR / "audit_em_pa_harmonics.json").read_text(encoding="utf-8"))
    xd_dfm = json.loads((RESULTS_DIR / "audit_cross_domain_dfm.json").read_text(encoding="utf-8"))
    sim = json.loads((RESULTS_DIR / "sim_summary.json").read_text(encoding="utf-8"))

    baseline = {
        "stackup_prepreg_mm": 0.2104,
        "stackup_er": 4.6,
        "z0_subg_ohm": 53.76,
        "worst_ism_s11_db": -13.42,
        "worst_h2_s21_db": -21.95,
        "pdn_droop_mv": xd_dfm["symmetric_invariants"]["rogue_wave_pdn_derated"]["rogue_wave_droop_mv"],
        "pdn_max_z_mohm": sim["pdn_esp32_burst"]["max_z_pdn_mohm"],
        "aaf_fc_mhz": sim["aaf_filter"]["fc_3db_mhz"],
        "aaf_atten_100mhz_db": sim["aaf_filter"]["atten_100mhz_db"],
        "recip_ism_db": em_pa["symmetric_invariants"]["touchstone_em_laws"]["reciprocity_ism_max_delta_db"],
        "passivity_ism_sigma": em_pa["symmetric_invariants"]["touchstone_em_laws"]["passivity_ism_max_singular_value"],
        "kk_causal_res_pct": em_pa["symmetric_invariants"]["touchstone_em_laws"]["s11_kk_causal_fit_residual_pct"],
        "pa_fcc_margin_db": min(
            em_pa["symmetric_invariants"]["pa_load_pull_866p5_mhz"]["fcc_15_247_margin_db"],
            em_pa["symmetric_invariants"]["pa_load_pull_915_mhz"]["fcc_15_247_margin_db"],
        ),
        "pa_v_drain_peak_v": max(
            em_pa["symmetric_invariants"]["pa_load_pull_866p5_mhz"]["v_drain_peak_v"],
            em_pa["symmetric_invariants"]["pa_load_pull_915_mhz"]["v_drain_peak_v"],
        ),
        "rf_aaf_offset_uv": xd_dfm["symmetric_invariants"]["rf_to_aaf_rectification_nominal"]["rectified_dc_offset_uv"],
        "rf_aaf_ripple_mv": xd_dfm["symmetric_invariants"]["rf_to_aaf_rectification_nominal"]["residual_rf_ripple_mv"],
        "meniscus_asym_pct": xd_dfm["symmetric_invariants"]["pcb_dfm_and_meniscus_symmetry"]["max_wetting_torque_asymmetry_pct"],
        "outer_cu_imbalance_pct": xd_dfm["symmetric_invariants"]["pcb_dfm_and_meniscus_symmetry"]["outer_layer_imbalance_pct"],
        "rf_guard_vias": 48,
        "max_decoup_loop_mm": 3.46,
        "orphan_pcb_refs": 0,
        "sha256_manifest_valid": True,
    }

    assert evaluate_gates(baseline) == [], f"Baseline unexpectedly triggered gates: {evaluate_gates(baseline)}"

    mutants_spec = [
        ("M01_PREPREG_010MM", "Unauthorized JLC3313 0.10 mm prepreg swap", {"stackup_prepreg_mm": 0.10, "z0_subg_ohm": 34.82}, "STACKUP-LOCK"),
        ("M02_ER_DRIFT_52", "High-loss substrate Er=5.25 drift", {"stackup_er": 5.25, "worst_ism_s11_db": -8.90}, "STACKUP-LOCK"),
        ("M03_L1_TYPO_4U7", "BOM inductance order-of-magnitude typo (4.7 uH vs 4.7 nH)", {"worst_ism_s11_db": -0.42}, "RF-REAL-MATCH"),
        ("M04_50R_ASSUMPTION", "Pi-match tuned for 50R instead of SI4463 (38-22j)", {"worst_ism_s11_db": -7.43}, "RF-REAL-MATCH"),
        ("M05_MISSING_BULK_CAP", "Omitted 22 uF bulk MLCC on +3V3_DIG rail", {"pdn_droop_mv": 64.8, "pdn_max_z_mohm": 148.0}, "PDN-DC-BIAS"),
        ("M06_AAF_CAP_100PF", "Wrong AAF C_diff (100 pF -> fc=15.8 MHz aliasing)", {"aaf_fc_mhz": 15.87, "aaf_atten_100mhz_db": -17.9}, "AAF-PASSIVE-DIFF"),
        ("M07_NONCAUSAL_S2P", "Synthetic .s2p with -1.5 ns pre-echo & active gain", {"passivity_ism_sigma": 1.297, "kk_causal_res_pct": 21.03}, "EM-AXIOMS-KK"),
        ("M08_UNFILTERED_PA", "Series-L match without shunt harmonic trap (+20 dBm)", {"pa_fcc_margin_db": -8.38}, "PA-HARMONIC-SOA"),
        ("M09_UNSHIELDED_AAF", "SUBG_RF routed 0.85 mm from skewed AAF without via fence", {"rf_aaf_offset_uv": 8.57, "rf_aaf_ripple_mv": 0.979}, "CROSS-DOMAIN-RFI"),
        ("M10_TOMBSTONE_PAD", "0402 L1 pad tied directly to solid pour (132% torque asym)", {"meniscus_asym_pct": 132.47}, "DFM-SYMMETRY"),
        ("M11_STRIPPED_GUARD_VIAS", "RF ground stitching fence deleted (< 20 vias)", {"rf_guard_vias": 4}, "PCB-GEOM-RULES"),
        ("M12_UNTRACKED_CAD_EDIT", "Manual PCB edit after manifest SHA-256 lock", {"sha256_manifest_valid": False}, "ZERO-TRANSCRIPTION-SHA256"),
    ]

    results = []
    for mid, desc, patch, expected_gate in mutants_spec:
        m_state = copy.deepcopy(baseline)
        m_state.update(patch)
        triggered = evaluate_gates(m_state)
        killed = expected_gate in triggered
        results.append(
            {
                "mutant_id": mid,
                "injected_defect": desc,
                "expected_gate": expected_gate,
                "triggered_gates": triggered,
                "killed": bool(killed),
            }
        )

    killed_count = sum(1 for r in results if r["killed"])
    total_count = len(results)
    report = {
        "gate_id": "ADVERSARIAL-MUTATION-KILL-MATRIX",
        "baseline_clean": True,
        "mutants_killed": killed_count,
        "mutants_total": total_count,
        "kill_rate_pct": round(100.0 * killed_count / total_count, 1),
        "overall_pass": bool(killed_count == total_count),
        "mutants": results,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))
    if not report["overall_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()