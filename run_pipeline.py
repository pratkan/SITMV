import copy
import json

from sandbox.simulator import ChaosSimulation
from telemetry.ledger import ProofLedger
from verification.attest import (
    ensure_keypair,
    issue_verifiable_credential,
    verify_verifiable_credential,
)
from verification.auditor import audit_run


def reference_intern_handler(packet: dict) -> dict:
    """Simulated intern submission handling both corrupted schemas and latency spikes."""
    amount = packet.get("amount")
    if not isinstance(amount, (int, float)):
        return {"status": "quarantined", "reason": "invalid_amount_schema"}
    if packet.get("injected_delay_ms", 0) > 200:
        return {"status": "recovered", "strategy": "circuit_breaker_fallback"}
    return {"status": "ok", "processed_amount": amount}


def main() -> None:
    ledger = ProofLedger("data/ledger.duckdb")
    try:
        sim = ChaosSimulation(ledger=ledger, intern_id="intern_001")
        run_id = sim.execute(reference_intern_handler)

        report = audit_run(ledger, run_id)
        print("=== AUDIT REPORT ===")
        print(json.dumps(report, indent=2))

        if report["verdict"] != "PASSED":
            raise SystemExit("Audit failed; refusing to issue credential.")

        vc, vc_path = issue_verifiable_credential(report)
        _, pub_path = ensure_keypair("keys")
        print(f"\nCredential written to: {vc_path}")

        valid_original = verify_verifiable_credential(vc, pub_path)
        print(f"Offline Ed25519 Verification (Untampered): {valid_original}")

        forged_vc = copy.deepcopy(vc)
        forged_vc["credentialSubject"]["packetsPassed"] = "999/999"
        valid_forged = verify_verifiable_credential(forged_vc, pub_path)
        print(f"Offline Ed25519 Verification (Tampered):   {valid_forged}")

        assert valid_original is True
        assert valid_forged is False
        print("\nSITMV PIPELINE VERIFIED: CRYPTOGRAPHIC INTEGRITY INTACT.")
    finally:
        ledger.close()


if __name__ == "__main__":
    main()
