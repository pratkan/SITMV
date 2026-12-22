import hashlib, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim_rf import simulate_rf, in_ism_bands
from sim_pdn_aaf import simulate_pdn, simulate_aaf


def h256(p):
    h = hashlib.sha256()
    with Path(p).open("rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def main():
    cad_p = Path("verification/results/cad_extracted_params.json")
    req_ng = "--require-ngspice" in sys.argv
    subprocess.run([sys.executable, "scripts/extract_cad_physics.py"], check=True)
    cad = json.loads(cad_p.read_text(encoding="utf-8"))
    if cad.get("schematic_sha256") != h256("SITMV.kicad_sch") or cad.get("pcb_sha256") != h256("SITMV.kicad_pcb"):
        raise RuntimeError("FAIL-CLOSED: Stale CAD hash")
    rf, pdn, aaf = simulate_rf(cad), simulate_pdn(cad, require_ngspice=req_ng), simulate_aaf(cad, require_ngspice=req_ng)
    bidx = [i for i, fm in enumerate(rf["freq_mhz"]) if in_ism_bands(fm)]
    w50 = max(rf["curves"]["v1_2_tuned_50ohm"]["s11_db"][i] for i in bidx)
    wsi = rf["eva_corners"]["nom_7628_er46"]["worst_s11_si4463_db"]
    em_fw = rf.get("em3d_fullwave", {})
    em_m = em_fw.get("metrics", {})
    em_ret = em_fw.get("si4463_load_38_minus_22j", {})
    s866 = em_m.get("eu_865_870_worst_s11_db", em_ret.get("at_866p5_mhz", {}).get("s11_db", "N/A"))
    s915 = em_m.get("s11_915_si4463_db", em_ret.get("at_915_mhz", {}).get("s11_db", "N/A"))
    sub3313 = rf["eva_corners"]["fab_3313_h010"]
    findings = [
        {
            "id": "STACKUP-LOCK",
            "severity": "FAIL" if rf["cad_bom"]["stackup_assumed"] else "PASS",
            "metric": "PCB Dielectric Stackup",
            "detail": (
                "Locked JLC7628 4L stackup (0.2104mm, er=4.6, Z0=" + str(rf["cad_bom"]["z0_subg_rf_ohm"]) + "R)"
                if not rf["cad_bom"]["stackup_assumed"]
                else "Unlocked stackup; JLC 3313 sub shifts Z0 to " + str(sub3313["z0_rf_ohm"]) + "R"
            ),
        },
        {
            "id": "RF-REAL-MATCH",
            "severity": "PASS" if wsi <= -10.0 else "FAIL",
            "metric": "Dual ISM 865-868 & 902-928 MHz (3D FDTD + Si4463 38-22j)",
            "detail": f"Worst ISM S11={wsi} dB (EU 865-870 worst={s866} dB, 915MHz={s915} dB, 50R={w50} dB)",
        },
        {
            "id": "PDN-DC-BIAS",
            "severity": "PASS" if (pdn["peak_droop_mv"] <= 50.0 and pdn["max_z_pdn_mohm"] <= 100.0) else "FAIL",
            "metric": "+3V3_DIG Droop (derated " + str(pdn["derated_cap_uf"]) + "/" + str(pdn["nominal_cap_uf"]) + "uF)",
            "detail": "Droop="
            + str(pdn["peak_droop_mv"])
            + " mV (Vmin="
            + str(pdn["v_min_mv"])
            + " mV), Max Z="
            + str(pdn["max_z_pdn_mohm"])
            + " mOhm @ "
            + str(pdn["anti_res_mhz"])
            + " MHz",
        },
        {
            "id": "AAF-PASSIVE-DIFF",
            "severity": "PASS" if (0.0045 <= aaf["fc_mhz"] <= 0.0062 and aaf["atten_100mhz_db"] <= -35.0) else "FAIL",
            "metric": "Diff RC AAF (" + str(aaf["cad_parts"]["R1_ohm"] + aaf["cad_parts"]["R2_ohm"]) + "R, " + str(aaf["cad_parts"]["C2_nf"]) + "nF)",
            "detail": "fc="
            + str(aaf["fc_mhz"])
            + " MHz, @100MHz="
            + str(aaf["atten_100mhz_db"])
            + " dB, SRF="
            + str(aaf["srf_mhz"])
            + " MHz, skew="
            + str(aaf["diff_skew_mm"])
            + "mm",
        },
    ]
    out = Path("verification/results/sim_waveforms.json")
    out.write_text(
        json.dumps(
            {
                "schema": "sitmv.sim.waveforms.v2.cad_coupled",
                "cad_binding": {
                    "kicad_sch_sha256": h256("SITMV.kicad_sch"),
                    "kicad_pcb_sha256": h256("SITMV.kicad_pcb"),
                    "cad_extracted_sha256": h256(cad_p),
                },
                "ngspice_executed": {
                    "pdn_tran": pdn["ngspice"],
                    "pdn_ac": pdn["ngspice_ac"],
                    "aaf_bode": aaf["ngspice"],
                    "aaf_cmrr": aaf["ngspice_cmrr"],
                    "backend": pdn["solver_backend"],
                },
                "audit_findings": findings,
                "rf_pi_match": rf,
                "pdn_esp32": pdn,
                "aaf_filter": aaf,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("Wrote", out, "(" + str(out.stat().st_size) + " bytes)")
    for f in findings:
        print(" [" + f["severity"] + "] " + f["id"] + ": " + f["metric"] + " -> " + f["detail"])
    for k, v in rf["eva_corners"].items():
        print(
            "  EVA "
            + k
            + ": Z0="
            + str(v["z0_rf_ohm"])
            + "R | S11(50R)="
            + str(v["worst_s11_50ohm_db"])
            + "dB | S11(Si4463)="
            + str(v["worst_s11_si4463_db"])
            + "dB | H2="
            + str(v["worst_h2_s21_db"])
            + "dB"
        )


if __name__ == "__main__":
    main()
