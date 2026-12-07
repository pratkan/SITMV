import json
import sys
from pathlib import Path

from sandbox.isolated_runner import IsolatedCandidateRunner
from sandbox.simulator import ChaosSimulation
from telemetry.ledger import ProofLedger, canonical_json
from verification.attest import issue_verifiable_credential
from verification.auditor import audit_run
from verification.bundle import export_proof_bundle
from verification.cosign_bridge import sign_blob_offline
from verification.policy import PolicyConfig, evaluate_policy
from verification.trajectory import analyze_git_trajectory
from verify_bundle import verify_bundle


def main() -> None:
    strict = "--strict" in sys.argv
    policy_cfg = PolicyConfig(mode="strict" if strict else "dev")

    candidate_script = Path("sandbox/candidate_sample.py")
    ledger = ProofLedger("data/ledger.duckdb")
    try:
        sim = ChaosSimulation(ledger=ledger, intern_id="intern_001")

        # 1. Scoped Git trajectory + candidate SHA-256 bound BEFORE execution
        trajectory = analyze_git_trajectory(".", target_path=candidate_script)
        with IsolatedCandidateRunner(candidate_script, timeout_sec=2.0) as runner:
            ledger.append(
                run_id=sim.run_id,
                intern_id=sim.intern_id,
                simulation_seed=sim.seed_hex,
                event_type="artifact:candidate_script",
                metrics={
                    "script": str(candidate_script),
                    "sha256": runner.script_sha256,
                    "isolation": "subprocess_python_I_temp_cwd",
                },
                artifact_bytes=candidate_script.read_bytes(),
            )
            ledger.append(
                run_id=sim.run_id,
                intern_id=sim.intern_id,
                simulation_seed=sim.seed_hex,
                event_type="trajectory:git_audit",
                metrics=trajectory,
                artifact_bytes=canonical_json(trajectory).encode("utf-8"),
            )

            run_id = sim.execute(runner)
            candidate_hash = runner.script_sha256

        # 2. Cryptographic ledger audit + policy gate
        report = audit_run(ledger, run_id)
        pre_policy = evaluate_policy(
            audit_report=report,
            trajectory_report=trajectory,
            config=policy_cfg,
        )
        print("=== POLICY GATE ===")
        print(json.dumps(pre_policy, indent=2))
        if pre_policy["decision"] != "ALLOW":
            raise SystemExit("Policy gate DENIED credential issuance.")

        # 3. Issue W3C VC, export bundle, and Cosign
        vc, _ = issue_verifiable_credential(report)
        bundle_path = export_proof_bundle(
            ledger=ledger,
            run_id=run_id,
            audit_report=report,
            vc=vc,
            trajectory_report=trajectory,
            candidate_script=str(candidate_script),
            candidate_sha256=candidate_hash,
        )
        cosign_res = sign_blob_offline(bundle_path)
        print("\n=== COSIGN ATTESTATION ===")
        print(json.dumps(cosign_res, indent=2))
        print()

        # 4. Zero-trust offline verification
        exit_code = verify_bundle(bundle_path)
        raise SystemExit(exit_code)
    finally:
        ledger.close()


if __name__ == "__main__":
    main()
