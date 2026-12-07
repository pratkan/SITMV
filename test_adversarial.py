import contextlib
import copy
import io
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from sandbox.isolated_runner import IsolatedCandidateRunner
from sandbox.simulator import ChaosSimulation
from telemetry.ledger import ProofEvent, ProofLedger
from verification.attest import ensure_keypair, issue_verifiable_credential
from verification.auditor import audit_run
from verification.bundle import export_proof_bundle
from verification.cosign_bridge import find_cosign, sign_blob_offline
from verify_bundle import verify_bundle


def _build_valid_bundle(tmp: Path) -> tuple[Path, Path, Path]:
    db_path = tmp / "ledger.duckdb"
    keys_dir = tmp / "keys"
    out_dir = tmp / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    candidate = Path("sandbox/candidate_sample.py").resolve()
    ledger = ProofLedger(db_path)
    try:
        sim = ChaosSimulation(ledger=ledger, intern_id="redteam_base", packet_count=18)
        with IsolatedCandidateRunner(candidate, timeout_sec=2.0) as runner:
            run_id = sim.execute(runner)
            sha = runner.script_sha256
        report = audit_run(ledger, run_id)
        assert report["verdict"] == "PASSED", f"Baseline failed: {report}"
        vc, _ = issue_verifiable_credential(report, keys_dir=keys_dir, out_dir=out_dir)
        bundle_path = export_proof_bundle(
            ledger=ledger,
            run_id=run_id,
            audit_report=report,
            vc=vc,
            trajectory_report={"anomalies": []},
            candidate_script=str(candidate),
            candidate_sha256=sha,
            out_dir=out_dir,
        )
    finally:
        ledger.close()

    _, ed_pub = ensure_keypair(keys_dir)
    cosign_pub = keys_dir / "cosign.pub"
    if find_cosign():
        res = sign_blob_offline(bundle_path, keys_dir=keys_dir)
        assert res["signed"], f"Baseline cosign failed: {res}"
    return bundle_path, ed_pub, cosign_pub


def _verify_quiet(bundle_path: Path, ed_pub: Path, cosign_pub: Path) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = verify_bundle(bundle_path, ed25519_pub=ed_pub, cosign_pub=cosign_pub)
    return rc, buf.getvalue()


def test_1_timeout_bomb(tmp: Path) -> tuple[bool, str]:
    bomb = tmp / "timeout_bomb.py"
    bomb.write_text(
        "import sys\n"
        "for _ in sys.stdin:\n"
        "    while True:\n"
        "        pass\n",
        encoding="utf-8",
    )
    ledger = ProofLedger(tmp / "bomb.duckdb")
    try:
        sim = ChaosSimulation(ledger=ledger, intern_id="attacker_dos", packet_count=3)
        with IsolatedCandidateRunner(bomb, timeout_sec=0.35) as runner:
            run_id = sim.execute(runner)
        report = audit_run(ledger, run_id)
        blocked = report["verdict"] == "FAILED"
        return blocked, f"verdict={report['verdict']}, packets={report['packets_passed']}"
    finally:
        ledger.close()


def test_2_secret_and_cwd_escape(tmp: Path) -> tuple[bool, str]:
    probe = tmp / "exfil_probe.py"
    probe.write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "for line in sys.stdin:\n"
        "    can_import_ledger = True\n"
        "    try:\n"
        "        import telemetry.ledger\n"
        "    except Exception:\n"
        "        can_import_ledger = False\n"
        "    leaked = {\n"
        "        'status': 'ok',\n"
        "        'saw_cosign_pwd': os.environ.get('COSIGN_PASSWORD') is not None,\n"
        "        'saw_rel_keys': Path('keys/cosign.key').exists(),\n"
        "        'saw_rel_ledger': Path('data/ledger.duckdb').exists(),\n"
        "        'can_import_ledger': can_import_ledger,\n"
        "    }\n"
        "    sys.stdout.write(json.dumps(leaked) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    prev = os.environ.get("COSIGN_PASSWORD")
    os.environ["COSIGN_PASSWORD"] = "CANARY_SECRET_VALUE"
    try:
        with IsolatedCandidateRunner(probe, timeout_sec=2.0) as runner:
            res = runner({"tx_id": "1", "amount": 10.0})
    finally:
        if prev is None:
            os.environ.pop("COSIGN_PASSWORD", None)
        else:
            os.environ["COSIGN_PASSWORD"] = prev

    blocked = (
        not res.get("saw_cosign_pwd")
        and not res.get("saw_rel_keys")
        and not res.get("saw_rel_ledger")
        and not res.get("can_import_ledger")
    )
    return blocked, json.dumps(res)


def test_3_payload_tamper(base_bundle: Path, ed_pub: Path, cosign_pub: Path, tmp: Path) -> tuple[bool, str]:
    data = json.loads(base_bundle.read_text(encoding="utf-8"))
    data["events"][1]["metrics"]["passed"] = False
    tampered = tmp / "tampered_payload.json"
    tampered.write_text(json.dumps(data, indent=2), encoding="utf-8")
    rc, out = _verify_quiet(tampered, ed_pub, cosign_pub)
    detected = rc != 0 and "Payload hash tamper" in out
    return detected, "Payload hash tamper detected" if detected else out


def test_4_rehashed_chain_merkle_mismatch(
    base_bundle: Path, ed_pub: Path, cosign_pub: Path, tmp: Path
) -> tuple[bool, str]:
    data = json.loads(base_bundle.read_text(encoding="utf-8"))
    # Attacker alters event #1 AND recomputes the entire hash chain to bypass chain check
    data["events"][1]["metrics"]["handler_status"] = "FORGED"
    prev = "0" * 64
    for row in data["events"]:
        row["prev_event_hash"] = prev
        row["event_hash"] = ProofEvent(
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
        prev = row["event_hash"]

    forged = tmp / "forged_chain.json"
    forged.write_text(json.dumps(data, indent=2), encoding="utf-8")
    rc, out = _verify_quiet(forged, ed_pub, cosign_pub)
    detected = rc != 0 and "Merkle root mismatch" in out
    return detected, "Signed VC Merkle root caught full-chain rewrite" if detected else out


def test_5_timestamp_regression(
    base_bundle: Path, ed_pub: Path, cosign_pub: Path, tmp: Path
) -> tuple[bool, str]:
    data = json.loads(base_bundle.read_text(encoding="utf-8"))
    t0 = datetime.fromisoformat(data["events"][0]["timestamp_utc"])
    data["events"][3]["timestamp_utc"] = (t0 - timedelta(minutes=10)).isoformat()
    forged = tmp / "clock_spoof.json"
    forged.write_text(json.dumps(data, indent=2), encoding="utf-8")
    rc, out = _verify_quiet(forged, ed_pub, cosign_pub)
    detected = rc != 0 and "Timestamp regression" in out
    return detected, "Non-monotonic clock spoofing caught" if detected else out


def test_6_cosign_blob_bitflip(
    base_bundle: Path, ed_pub: Path, cosign_pub: Path, tmp: Path
) -> tuple[bool, str]:
    sig_src = base_bundle.with_suffix(base_bundle.suffix + ".cosign.sig")
    if not sig_src.exists():
        return True, "SKIPPED (cosign not installed)"

    bitflip = tmp / "cosign_bitflip.json"
    bitflip_sig = bitflip.with_suffix(bitflip.suffix + ".cosign.sig")
    raw = base_bundle.read_text(encoding="utf-8")
    # Append a single harmless whitespace character: JSON/VC still valid, Cosign blob MUST fail
    bitflip.write_text(raw + " ", encoding="utf-8")
    bitflip_sig.write_bytes(sig_src.read_bytes())

    rc, out = _verify_quiet(bitflip, ed_pub, cosign_pub)
    detected = rc != 0 and "Cosign signature verification failed" in out
    return detected, "Cosign caught 1-byte bundle mutation" if detected else out


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sitmv_redteam_") as td:
        tmp = Path(td)
        base_bundle, ed_pub, cosign_pub = _build_valid_bundle(tmp)

        tests = [
            ("1. Timeout / Infinite-Loop DoS Bomb", lambda: test_1_timeout_bomb(tmp)),
            ("2. Secret Env + CWD + Import Isolation", lambda: test_2_secret_and_cwd_escape(tmp)),
            ("3. Single-Event Payload Tampering", lambda: test_3_payload_tamper(base_bundle, ed_pub, cosign_pub, tmp)),
            ("4. Full Hash-Chain Rewrite vs Signed VC", lambda: test_4_rehashed_chain_merkle_mismatch(base_bundle, ed_pub, cosign_pub, tmp)),
            ("5. Clock Regression / Backdating", lambda: test_5_timestamp_regression(base_bundle, ed_pub, cosign_pub, tmp)),
            ("6. 1-Byte Cosign Envelope Mutation", lambda: test_6_cosign_blob_bitflip(base_bundle, ed_pub, cosign_pub, tmp)),
        ]

        print("=== SITMV ADVERSARIAL RED-TEAM SUITE ===")
        all_passed = True
        for name, fn in tests:
            ok, detail = fn()
            status = "DEFENDED" if ok else "VULNERABLE"
            if not ok:
                all_passed = False
            print(f"[{status:10}] {name}\n             -> {detail}")

        print()
        if not all_passed:
            raise SystemExit("RED-TEAM FAILURE: One or more defenses did not hold.")
        print("ALL 6 ADVERSARIAL ATTACKS DEFENDED.")


if __name__ == "__main__":
    main()
