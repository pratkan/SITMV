import json
import math
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from telemetry.ledger import GENESIS_HASH, LedgerSpanExporter, ProofEvent, ProofLedger, canonical_json
from verification import verify_design as vd
from verification.attest import ensure_keypair
from verification.auditor import compute_merkle_root
from verification.cosign_bridge import sign_blob_offline
from verification.policy import PolicyConfig, evaluate_policy
from verification.trajectory import analyze_git_trajectory


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def locate_pcb() -> Path | None:
    candidates = [
        Path("SITMV.kicad_pcb"),
        Path("hardware/SITMV.kicad_pcb"),
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    found = list(Path(".").rglob("*.kicad_pcb"))
    return found[0].resolve() if found else None


def locate_sim_script() -> Path | None:
    candidates = [
        Path("sim_rf_and_spice.py"),
        Path("verification/sim_rf_and_spice.py"),
        Path("scripts/sim_rf_and_spice.py"),
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    found = list(Path(".").rglob("sim_rf_and_spice.py"))
    return found[0].resolve() if found else None


def audit_hardware_run(ledger: ProofLedger, run_id: str) -> dict[str, Any]:
    events = ledger.fetch_run(run_id)
    failures: list[str] = []

    if not events:
        return {"run_id": run_id, "verdict": "FAILED", "failures": ["No events found"]}

    expected_prev = GENESIS_HASH
    prev_ts: datetime | None = None
    event_hashes: list[str] = []
    gates: dict[str, dict[str, Any]] = {}
    pcb_sha256 = ""

    for idx, row in enumerate(events):
        if row["seq"] != idx:
            failures.append(f"Sequence gap at index {idx}: got {row['seq']}")
        if row["prev_event_hash"] != expected_prev:
            failures.append(f"Broken hash chain at seq {row['seq']}")

        reconstructed = ProofEvent(
            seq=row["seq"],
            event_id=row["event_id"],
            run_id=row["run_id"],
            intern_id=row["intern_id"],
            simulation_seed=row["simulation_seed"],
            event_type=row["event_type"],
            timestamp_utc=row["timestamp_utc"],
            metrics=row["metrics"],
            artifact_sha256=row["artifact_sha256"],
            prev_event_hash=row["prev_event_hash"],
        )
        if reconstructed.compute_hash() != row["event_hash"]:
            failures.append(f"Tampered payload detected at seq {row['seq']}")

        curr_ts = datetime.fromisoformat(row["timestamp_utc"])
        if prev_ts is not None and curr_ts < prev_ts:
            failures.append(f"Timestamp regression at seq {row['seq']}")
        prev_ts = curr_ts

        expected_prev = row["event_hash"]
        event_hashes.append(row["event_hash"])

        if row["event_type"] == "artifact:kicad_pcb":
            pcb_sha256 = row["metrics"].get("sha256", "")

        if row["event_type"].startswith("otel:dvpr_"):
            gate_name = row["event_type"].removeprefix("otel:")
            m = row["metrics"]
            passed = bool(m.get("passed", False))
            gates[gate_name] = {
                "passed": passed,
                "summary": m.get("summary", ""),
            }
            if not passed:
                failures.append(f"DVPR gate FAILED [{gate_name}]: {m.get('summary', 'failed')}")

    if not gates:
        failures.append("Zero DVPR hardware gates executed")

    passed_count = sum(1 for g in gates.values() if g["passed"])
    return {
        "run_id": run_id,
        "engineer_id": events[0]["intern_id"],
        "pcb_sha256": pcb_sha256,
        "design_fingerprint": events[0]["simulation_seed"],
        "event_count": len(events),
        "gates_passed": f"{passed_count}/{len(gates)}",
        "gates": gates,
        "merkle_root": compute_merkle_root(event_hashes),
        "verdict": "PASSED" if not failures else "FAILED",
        "failures": failures,
    }


def issue_hardware_dvpr_credential(
    audit_report: dict[str, Any],
    *,
    pcb_rel_path: str,
    physics_audit_sha256: str,
    sim_summary_sha256: str,
    keys_dir: str | Path = "keys",
    out_dir: str | Path = "data",
) -> tuple[dict[str, Any], Path]:
    priv_path, pub_path = ensure_keypair(keys_dir)
    private_key = serialization.load_pem_private_key(
        priv_path.read_bytes(), password=None
    )
    pub_fingerprint = sha256(pub_path.read_bytes()).hexdigest()

    vc_body = {
        "@context": ["https://www.w3.org/2018/credentials/v1"],
        "type": ["VerifiableCredential", "HardwareDVPRCredential"],
        "issuer": f"did:key:sitmv:{pub_fingerprint[:16]}",
        "issuanceDate": datetime.now(timezone.utc).isoformat(),
        "credentialSubject": {
            "project": "SITMV (OMNINODE-V2)",
            "engineerId": audit_report["engineer_id"],
            "runId": audit_report["run_id"],
            "pcbPath": pcb_rel_path,
            "pcbSha256": audit_report["pcb_sha256"],
            "physicsAuditSha256": physics_audit_sha256,
            "simSummarySha256": sim_summary_sha256,
            "eventCount": audit_report["event_count"],
            "gatesPassed": audit_report["gates_passed"],
            "merkleRoot": audit_report["merkle_root"],
            "verdict": audit_report["verdict"],
        },
    }

    payload = canonical_json(vc_body).encode("utf-8")
    signature = private_key.sign(payload)

    vc = dict(vc_body)
    vc["proof"] = {
        "type": "Ed25519Signature2020",
        "created": datetime.now(timezone.utc).isoformat(),
        "publicKeySha256": pub_fingerprint,
        "proofValue": signature.hex(),
    }

    out_path = Path(out_dir) / f"vc_dvpr_{audit_report['run_id']}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(vc, indent=2), encoding="utf-8")
    return vc, out_path


def _stamp_dossier_html(
    dossier_path: Path,
    *,
    run_id: str,
    pcb_sha256: str,
    merkle_root: str,
    issuer_did: str,
    cosign_signed: bool,
    verdict: str,
) -> None:
    if not dossier_path.is_file():
        return
    html = dossier_path.read_text(encoding="utf-8")
    marker = "<!-- SITMV-CRYPTO-ATTESTATION -->"
    if marker in html:
        html = html.split(marker)[0] + "</body></html>"

    color = "#16a34a" if verdict == "PASSED" else "#dc2626"
    stamp = f"""{marker}
<div class="card" style="border-left:4px solid {color}">
  <h2>3. Cryptographic Proof-of-Verification Attestation</h2>
  <table>
    <tr><th>Run ID</th><td><code>{run_id}</code></td></tr>
    <tr><th>KiCad PCB SHA-256</th><td><code>{pcb_sha256}</code></td></tr>
    <tr><th>Telemetry Merkle Root</th><td><code>{merkle_root}</code></td></tr>
    <tr><th>W3C VC Issuer (Ed25519)</th><td><code>{issuer_did}</code></td></tr>
    <tr><th>Cosign Blob Signature</th><td><b>{'SIGNED (Verified)' if cosign_signed else 'UNSIGNED'}</b></td></tr>
    <tr><th>Attested DVPR Verdict</th><td style="color:{color};font-weight:bold">{verdict}</td></tr>
  </table>
</div>
</body></html>"""
    html = html.replace("</body></html>", stamp)
    dossier_path.write_text(html, encoding="utf-8")


def run_hardware_dvpr_pipeline(
    *,
    engineer_id: str = "sitmv_lead",
    strict: bool = False,
    rerun_sim: bool = False,
    db_path: str | Path = "data/ledger.duckdb",
) -> tuple[Path | None, int]:
    pcb_path = locate_pcb()
    if pcb_path is None:
        raise FileNotFoundError(
            "Could not find SITMV.kicad_pcb (or any *.kicad_pcb) in project tree."
        )

    sim_file = vd.RESULTS_DIR / "sim_summary.json"
    sim_script = locate_sim_script()
    if (rerun_sim or not sim_file.is_file()) and sim_script is not None:
        print(f"Running SPICE/RF simulation script: {sim_script}")
        res = subprocess.run(
            [sys.executable, str(sim_script)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            print(f"[WARN] sim_rf_and_spice.py exited with {res.returncode}: {res.stderr.strip()}")

    pcb_bytes = pcb_path.read_bytes()
    pcb_sha256 = sha256(pcb_bytes).hexdigest()
    verifier_path = Path(vd.__file__).resolve()
    verifier_sha256 = _sha256_file(verifier_path)

    run_id = f"dvpr_{pcb_sha256[:10]}_{uuid.uuid4().hex[:6]}"
    try:
        pcb_rel = pcb_path.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        pcb_rel = str(pcb_path)

    ledger = ProofLedger(db_path)
    try:
        # 1. Bind PCB, verifier script, and scoped Git trajectory into hash chain BEFORE running gates
        trajectory = analyze_git_trajectory(".", target_path=pcb_path)
        ledger.append(
            run_id=run_id,
            intern_id=engineer_id,
            simulation_seed=pcb_sha256,
            event_type="artifact:kicad_pcb",
            metrics={"path": pcb_rel, "sha256": pcb_sha256, "bytes": len(pcb_bytes)},
            artifact_bytes=pcb_bytes,
        )
        ledger.append(
            run_id=run_id,
            intern_id=engineer_id,
            simulation_seed=pcb_sha256,
            event_type="artifact:verify_design_script",
            metrics={"path": verifier_path.name, "sha256": verifier_sha256},
            artifact_bytes=verifier_path.read_bytes(),
        )
        ledger.append(
            run_id=run_id,
            intern_id=engineer_id,
            simulation_seed=pcb_sha256,
            event_type="trajectory:git_audit",
            metrics=trajectory,
            artifact_bytes=canonical_json(trajectory).encode("utf-8"),
        )

        # 2. Configure OpenTelemetry exporter to write every DVPR physics/RF gate to the ledger
        provider = TracerProvider()
        exporter = LedgerSpanExporter(
            ledger=ledger,
            run_id=run_id,
            intern_id=engineer_id,
            simulation_seed=pcb_sha256,
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer("sitmv.hardware.dvpr")

        # 3. Parse PCB using your real verification/verify_design.py parser
        pcb_text = pcb_bytes.decode("utf-8", errors="ignore")
        fps, vias, segs = vd.parse_pcb(pcb_text)
        caps = [f for f in fps if re.match(r"^C\d+$", f["ref"])]
        ics = [f for f in fps if re.match(r"^U\d+$", f["ref"])]

        decoupling_failures: list[str] = []
        decoupling_rows: list[tuple[str, str, str, str, str]] = []
        max_loop_mm = 0.0
        checked_pins = 0

        with tracer.start_as_current_span("dvpr_decoupling_loops") as span:
            for ic in sorted(ics, key=lambda x: x["ref"]):
                for pad in ic["pads"]:
                    net = pad["net"]
                    if not any(net.startswith(tok) for tok in vd.POWER_TOKENS):
                        continue
                    checked_pins += 1
                    best_d, best_c = 999.0, "NONE"
                    for c in caps:
                        for cp in c["pads"]:
                            if cp["net"] == net:
                                d = math.hypot(pad["x"] - cp["x"], pad["y"] - cp["y"])
                                if d < best_d:
                                    best_d, best_c = d, c["ref"]
                    max_loop_mm = max(max_loop_mm, best_d)
                    ok = best_d <= 3.5
                    if not ok:
                        decoupling_failures.append(
                            f"{ic['ref']}.{pad['num']} ({net}) -> {best_c} = {best_d:.2f} mm"
                        )
                    decoupling_rows.append(
                        (ic["ref"], pad["num"], net, f"{best_c} ({best_d:.2f} mm)", "PASS" if ok else "FAIL")
                    )
            decoupling_ok = checked_pins > 0 and len(decoupling_failures) == 0
            span.set_attribute("checked_power_pins", checked_pins)
            span.set_attribute("max_loop_mm", round(max_loop_mm, 3))
            span.set_attribute("limit_mm", 3.5)
            span.set_attribute("failure_count", len(decoupling_failures))
            span.set_attribute("passed", decoupling_ok)
            span.set_attribute(
                "summary",
                f"{checked_pins} pins audited, max={max_loop_mm:.2f}mm (limit <=3.5mm), failures={len(decoupling_failures)}",
            )

        with tracer.start_as_current_span("dvpr_rf_via_fencing") as span:
            gnd_vias = [v for v in vias if v["net"] in vd.GND_NETS]
            rf_segs = [s for s in segs if s["net"] in vd.RF_NETS]
            rf_via_nearby = sum(
                1
                for v in gnd_vias
                if any(
                    vd.point_seg_dist(v["x"], v["y"], s["x1"], s["y1"], s["x2"], s["y2"]) <= 3.0
                    for s in rf_segs
                )
            )
            rf_fence_ok = (len(rf_segs) == 0) or (rf_via_nearby >= 1)
            span.set_attribute("gnd_vias_total", len(gnd_vias))
            span.set_attribute("rf_segments_total", len(rf_segs))
            span.set_attribute("gnd_vias_within_3mm_rf", rf_via_nearby)
            span.set_attribute("passed", rf_fence_ok)
            span.set_attribute(
                "summary",
                f"{rf_via_nearby} GND fence vias <=3.0mm of {len(rf_segs)} RF segments ({len(gnd_vias)} GND vias total)",
            )

        sim_data: dict[str, Any] = {}
        sim_summary_sha256 = ""
        if sim_file.is_file():
            sim_bytes = sim_file.read_bytes()
            sim_summary_sha256 = sha256(sim_bytes).hexdigest()
            sim_data = json.loads(sim_bytes.decode("utf-8"))
            ledger.append(
                run_id=run_id,
                intern_id=engineer_id,
                simulation_seed=pcb_sha256,
                event_type="artifact:sim_summary",
                metrics={"path": str(sim_file), "sha256": sim_summary_sha256},
                artifact_bytes=sim_bytes,
            )

        # Sub-GHz Pi-Match Gate (2-Port 3D openEMS FDTD for Bare SI4463 38 - 22j Ohm)
        em3d_file = vd.RESULTS_DIR / "dvpr_06_em3d.json"
        em3d_data: dict[str, Any] = {}
        if em3d_file.is_file():
            em3d_bytes = em3d_file.read_bytes()
            em3d_data = json.loads(em3d_bytes.decode("utf-8"))
            ledger.append(
                run_id=run_id,
                intern_id=engineer_id,
                simulation_seed=pcb_sha256,
                event_type="artifact:em3d_verification",
                metrics={"path": str(em3d_file), "sha256": sha256(em3d_bytes).hexdigest()},
                artifact_bytes=em3d_bytes,
            )

        with tracer.start_as_current_span("dvpr_subg_pi_match") as span:
            em_m = em3d_data.get("metrics", {})
            em_c = em3d_data.get("convergence", {})
            bom_pi = em3d_data.get("bom_pi_values", {})
            retuned_3d = em3d_data.get("retuned_bom_3d_fdtd_si4463", {})
            if em_m and bom_pi:
                pcb_vals: dict[str, str] = {}
                for ref in ("C4", "L1", "C5"):
                    m_val = re.search(
                        r'\(property\s+"Reference"\s+"' + ref + r'"[\s\S]{0,600}?\(property\s+"Value"\s+"([^"]+)"',
                        pcb_text,
                    )
                    if m_val:
                        pcb_vals[ref] = m_val.group(1).strip()

                norm = lambda s: s.replace(" ", "").lower()
                bom_ok = all(
                    bool(bom_pi.get(r)) and norm(pcb_vals.get(r, "")) == norm(str(bom_pi.get(r, "")))
                    for r in ("C4", "L1", "C5")
                )
                s11_eu = float(em_m.get("eu_865_870_worst_s11_db", 0.0))
                s11_915 = float(em_m.get("s11_915_si4463_db", 0.0))
                us_edge_s11 = float(em_m.get("us_902_928_worst_s11_db", 0.0))
                il_915 = float(em_m.get("il_915_50r_db", 99.0))
                max_il = float(em_m.get("max_insertion_loss_50r_db", 99.0))
                recip_db = float(em_c.get("reciprocity_max_err_db", 99.0))
                recip_lin = float(em_c.get("reciprocity_full_band_max_lin", 0.0))

                g_915 = 10.0 ** (s11_915 / 20.0)
                vswr_915 = (1.0 + g_915) / max(1.0 - g_915, 1e-6)
                g_eu = 10.0 ** (s11_eu / 20.0)
                vswr_eu = (1.0 + g_eu) / max(1.0 - g_eu, 1e-6)

                pi_ok = (
                    bom_ok
                    and bool(em3d_data.get("passed", False))
                    and s11_eu <= -14.0
                    and s11_915 <= -14.0
                    and us_edge_s11 <= -12.0
                    and il_915 <= 1.0
                    and max_il <= 1.0
                    and recip_db <= 0.10
                    and recip_lin <= 0.01
                )
                span.set_attribute("solver", str(em3d_data.get("solver", "OpenEMS_3D_FDTD_2Port")))
                span.set_attribute("pcb_bom_synced", bom_ok)
                span.set_attribute("eu_865_870_worst_s11_db", s11_eu)
                span.set_attribute("s11_915_mhz_db", s11_915)
                span.set_attribute("us_902_928_worst_s11_db", us_edge_s11)
                span.set_attribute("il_915_50r_db", il_915)
                span.set_attribute("max_il_50r_db", max_il)
                span.set_attribute("reciprocity_max_delta_db", recip_db)
                span.set_attribute("reciprocity_full_band_max_lin", recip_lin)
                span.set_attribute("passed", pi_ok)
                span.set_attribute(
                    "summary",
                    f"3D FDTD SI4463 (C4={bom_pi.get('C4')}, L1={bom_pi.get('L1')}, C5={bom_pi.get('C5')}): "
                    f"EU worst S11={s11_eu}dB (VSWR {vswr_eu:.2f}), 915MHz S11={s11_915}dB (VSWR {vswr_915:.2f}), "
                    f"US worst S11={us_edge_s11}dB, IL@915={il_915}dB, recip={recip_db}dB",
                )
            elif retuned_3d:
                pcb_vals = {}
                for ref in ("C4", "L1", "C5"):
                    m_val = re.search(
                        r'\(property\s+"Reference"\s+"' + ref + r'"[\s\S]{0,600}?\(property\s+"Value"\s+"([^"]+)"',
                        pcb_text,
                    )
                    if m_val:
                        pcb_vals[ref] = m_val.group(1).strip()

                bom_ok = (
                    pcb_vals.get("C4") == "7.5pF"
                    and pcb_vals.get("L1") == "4.7nH"
                    and pcb_vals.get("C5") == "7.5pF"
                )
                si = retuned_3d.get("si4463_load_38_minus_22j", {})
                s11_866 = float(si.get("at_866p5_mhz", {}).get("s11_db", 0.0))
                gt_866 = float(si.get("at_866p5_mhz", {}).get("gt_db", -99.0))
                vswr_866 = float(si.get("at_866p5_mhz", {}).get("vswr", 99.0))
                s11_915 = float(si.get("at_915_mhz", {}).get("s11_db", 0.0))
                gt_915 = float(si.get("at_915_mhz", {}).get("gt_db", -99.0))
                vswr_915 = float(si.get("at_915_mhz", {}).get("vswr", 99.0))
                us_edge_s11 = float(si.get("us_902_928_worst_s11_db", 0.0))
                h2_gt = float(si.get("h2_1730_1860_max_gt_db", 0.0))
                recip_db = float(retuned_3d.get("reciprocity_max_delta_db_850_950mhz", 99.0))

                pi_ok = (
                    bom_ok
                    and s11_866 <= -14.0
                    and s11_915 <= -14.0
                    and us_edge_s11 <= -12.0
                    and gt_866 >= -1.0
                    and gt_915 >= -1.0
                    and h2_gt <= -15.0
                    and recip_db <= 0.10
                )
                span.set_attribute("solver", "openEMS_3D_FDTD_2port")
                span.set_attribute("pcb_bom_synced", bom_ok)
                span.set_attribute("s11_866p5_mhz_db", s11_866)
                span.set_attribute("s11_915_mhz_db", s11_915)
                span.set_attribute("us_902_928_worst_s11_db", us_edge_s11)
                span.set_attribute("h2_max_gt_db", h2_gt)
                span.set_attribute("reciprocity_max_delta_db", recip_db)
                span.set_attribute("passed", pi_ok)
                span.set_attribute(
                    "summary",
                    f"3D FDTD SI4463 (legacy): 866.5MHz S11={s11_866}dB (VSWR {vswr_866:.2f}), "
                    f"915MHz S11={s11_915}dB (VSWR {vswr_915:.2f}), H2={h2_gt}dB, recip={recip_db}dB",
                )
            else:
                mc_tun = sim_data.get("rf_pi_tuned_8n2H_into_50ohm", {})
                if mc_tun:
                    eu_s11 = float(mc_tun.get("in_eu_865_868_s11_p50_db", 0.0))
                    us_s11 = float(mc_tun.get("us_902_928_s11_p50_db", 0.0))
                    eu_yield = float(mc_tun.get("in_eu_yield_pct", 0.0))
                    h2_s21 = float(mc_tun.get("h2_max_s21_p95_db", 0.0))
                    pi_ok = (
                        eu_s11 <= -14.0
                        and us_s11 <= -14.0
                        and eu_yield >= 95.0
                        and h2_s21 <= -12.0
                    )
                    span.set_attribute("passed", pi_ok)
                    span.set_attribute(
                        "summary",
                        f"EU S11={eu_s11}dB, US S11={us_s11}dB, yield={eu_yield}%, H2={h2_s21}dB",
                    )
                else:
                    span.set_attribute("passed", False)
                    span.set_attribute("summary", "Missing 3D FDTD and 1D RF verification summaries")

        # Differential Anti-Aliasing Filter (AAF) Gate
        with tracer.start_as_current_span("dvpr_aaf_filter") as span:
            aaf = sim_data.get("aaf_filter", {})
            if aaf:
                aaf_ok = bool(aaf.get("pass", False))
                span.set_attribute("fc_3db_mhz", float(aaf.get("fc_3db_mhz", 0.0)))
                span.set_attribute("atten_100mhz_db", float(aaf.get("atten_100mhz_db", 0.0)))
                span.set_attribute("passed", aaf_ok)
                span.set_attribute(
                    "summary",
                    f"fc={aaf.get('fc_3db_mhz')}MHz, atten@100MHz={aaf.get('atten_100mhz_db')}dB",
                )
            else:
                span.set_attribute("passed", False)
                span.set_attribute("summary", "Missing aaf_filter in sim_summary.json")

        # ESP32 +3V3_DIG PDN Burst Droop Gate
        with tracer.start_as_current_span("dvpr_esp32_pdn") as span:
            pdn = sim_data.get("pdn_esp32_burst", {})
            if pdn:
                pdn_ok = bool(pdn.get("pass", False))
                span.set_attribute("max_droop_mv", float(pdn.get("max_droop_mv", 0.0)))
                span.set_attribute("v_min_v", float(pdn.get("v_min_v", 0.0)))
                span.set_attribute("passed", pdn_ok)
                span.set_attribute(
                    "summary",
                    f"droop={pdn.get('max_droop_mv')}mV, vmin={pdn.get('v_min_v')}V",
                )
            else:
                span.set_attribute("passed", False)
                span.set_attribute("summary", "Missing pdn_esp32_burst in sim_summary.json")

        # 4. Write standard physics_audit.json + docs/index.html using your existing dossier generator
        physics_report = {
            "gnd_vias_total": len(gnd_vias),
            "gnd_vias_near_rf": rf_via_nearby,
            "decoupling_failures": decoupling_failures,
            "simulation": sim_data,
        }
        physics_audit_path = vd.RESULTS_DIR / "physics_audit.json"
        physics_audit_bytes = json.dumps(physics_report, indent=2).encode("utf-8")
        physics_audit_path.write_bytes(physics_audit_bytes)
        physics_audit_sha256 = sha256(physics_audit_bytes).hexdigest()
        vd.build_dossier_html(decoupling_rows, physics_report)

        ledger.append(
            run_id=run_id,
            intern_id=engineer_id,
            simulation_seed=pcb_sha256,
            event_type="artifact:physics_audit_json",
            metrics={"path": str(physics_audit_path), "sha256": physics_audit_sha256},
            artifact_bytes=physics_audit_bytes,
        )

        # 5. Audit hardware hash chain + policy gate
        audit_report = audit_hardware_run(ledger, run_id)
        policy = evaluate_policy(
            audit_report=audit_report,
            trajectory_report=trajectory,
            config=PolicyConfig(mode="strict" if strict else "dev"),
        )

        print("=== SITMV (OMNINODE-V2) HARDWARE DVPR AUDIT ===")
        print(json.dumps(audit_report, indent=2))
        print("\n=== POLICY GATE ===")
        print(json.dumps(policy, indent=2))

        if policy["decision"] != "ALLOW":
            _stamp_dossier_html(
                vd.DOCS_DIR / "index.html",
                run_id=run_id,
                pcb_sha256=pcb_sha256,
                merkle_root=audit_report["merkle_root"],
                issuer_did="DENIED_BY_POLICY_GATE",
                cosign_signed=False,
                verdict="FAILED",
            )
            return None, 1

        # 6. Issue Ed25519 HardwareDVPRCredential, export portable bundle, Cosign, and stamp HTML dossier
        vc, _ = issue_hardware_dvpr_credential(
            audit_report,
            pcb_rel_path=pcb_rel,
            physics_audit_sha256=physics_audit_sha256,
            sim_summary_sha256=sim_summary_sha256,
        )
        events = ledger.fetch_run(run_id)
        bundle = {
            "schema": "sitmv.hardware_dvpr_bundle.v1",
            "exported_utc": datetime.now(timezone.utc).isoformat(),
            "hardware_artifacts": {
                "pcb_path": pcb_rel,
                "pcb_sha256": pcb_sha256,
                "verify_design_sha256": verifier_sha256,
                "physics_audit_sha256": physics_audit_sha256,
                "sim_summary_sha256": sim_summary_sha256,
            },
            "audit_report": audit_report,
            "trajectory_audit": trajectory,
            "verifiable_credential": vc,
            "events": events,
        }
        bundle_path = Path("data") / f"dvpr_bundle_{run_id}.json"
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        bundle_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

        cosign_res = sign_blob_offline(bundle_path)
        print("\n=== COSIGN HARDWARE ATTESTATION ===")
        print(json.dumps(cosign_res, indent=2))

        _stamp_dossier_html(
            vd.DOCS_DIR / "index.html",
            run_id=run_id,
            pcb_sha256=pcb_sha256,
            merkle_root=audit_report["merkle_root"],
            issuer_did=vc["issuer"],
            cosign_signed=bool(cosign_res.get("signed")),
            verdict=audit_report["verdict"],
        )
        print(f"\nStamped Virtual Bring-Up Dossier: {vd.DOCS_DIR / 'index.html'}")
        return bundle_path, 0
    finally:
        ledger.close()
