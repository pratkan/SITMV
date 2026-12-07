import json
import sys
from datetime import datetime
from pathlib import Path

from telemetry.ledger import GENESIS_HASH, ProofEvent
from verification.attest import verify_verifiable_credential
from verification.auditor import compute_merkle_root
from verification.cosign_bridge import verify_blob_offline


def verify_bundle(
    bundle_path: Path,
    ed25519_pub: Path = Path("keys/verifier_ed25519.pub.pem"),
    cosign_pub: Path = Path("keys/cosign.pub"),
) -> int:
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    schema = bundle.get("schema", "unknown")
    events = bundle.get("events", [])
    vc = bundle.get("verifiable_credential", {})
    failures: list[str] = []

    if not events:
        failures.append("Bundle contains zero ledger events.")

    expected_prev = GENESIS_HASH
    prev_ts: datetime | None = None
    hashes: list[str] = []

    for idx, row in enumerate(events):
        if row["seq"] != idx:
            failures.append(f"Sequence mismatch at index {idx}")
        if row["prev_event_hash"] != expected_prev:
            failures.append(f"Broken hash link at seq {row['seq']}")
        recomputed = ProofEvent(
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
        ).compute_hash()
        if recomputed != row["event_hash"]:
            failures.append(f"Payload hash tamper at seq {row['seq']}")
        ts = datetime.fromisoformat(row["timestamp_utc"])
        if prev_ts is not None and ts < prev_ts:
            failures.append(f"Timestamp regression at seq {row['seq']}")
        prev_ts = ts
        expected_prev = row["event_hash"]
        hashes.append(row["event_hash"])

    recomputed_merkle = compute_merkle_root(hashes)
    vc_subject = vc.get("credentialSubject", {})
    vc_merkle = vc_subject.get("merkleRoot")
    if recomputed_merkle != vc_merkle:
        failures.append(
            f"Merkle root mismatch: recomputed={recomputed_merkle} vs vc={vc_merkle}"
        )

    vc_ok = verify_verifiable_credential(vc, ed25519_pub)
    if not vc_ok:
        failures.append("Ed25519 Verifiable Credential signature INVALID.")

    sig_path = bundle_path.with_suffix(bundle_path.suffix + ".cosign.sig")
    cosign_status = "SKIPPED (no .cosign.sig found)"
    if sig_path.exists() and cosign_pub.exists():
        ok, msg = verify_blob_offline(bundle_path, sig_path, cosign_pub)
        cosign_status = "VERIFIED" if ok else f"FAILED ({msg})"
        if not ok:
            failures.append(f"Cosign signature verification failed: {msg}")

    print("=== ZERO-TRUST OFFLINE BUNDLE VERIFICATION ===")
    print(f"Schema:           {schema}")
    print(f"Bundle:           {bundle_path}")
    if schema == "sitmv.hardware_dvpr_bundle.v1":
        hw = bundle.get("hardware_artifacts", {})
        print(f"KiCad PCB:        {hw.get('pcb_path')} (sha256={hw.get('pcb_sha256', '')[:16]}...)")
        print(f"DVPR Gates:       {vc_subject.get('gatesPassed')}")
    print(f"Events Audited:   {len(events)}")
    print(f"Merkle Root:      {recomputed_merkle}")
    print(f"Ed25519 VC Sig:   {'VERIFIED' if vc_ok else 'FAILED'}")
    print(f"Cosign Blob Sig:  {cosign_status}")
    print(f"Trajectory Flags: {bundle.get('trajectory_audit', {}).get('anomalies', [])}")
    print(f"FINAL VERDICT:    {'PASS' if not failures else 'FAIL'}")

    if failures:
        for f in failures:
            print(f"  [!] {f}")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python verify_bundle.py <path_to_bundle.json>")
        raise SystemExit(2)
    raise SystemExit(verify_bundle(Path(sys.argv[1])))
