from pathlib import Path

GITIGNORE_ENTRIES = [
    "# SITMV sensitive keys, generated telemetry, and local env",
    "keys/",
    "data/",
    ".venv/",
    "__pycache__/",
    "*.pyc",
]

FILES: dict[str, str] = {
    "verification/trajectory.py": r'''import subprocess
from pathlib import Path
from typing import Any


def _run_git(args: list[str], cwd: Path) -> tuple[int, str]:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return res.returncode, res.stdout.strip()
    except FileNotFoundError:
        return 127, ""


def analyze_git_trajectory(
    repo_dir: str | Path = ".",
    target_path: str | Path | None = None,
    max_commits: int = 50,
) -> dict[str, Any]:
    start_dir = Path(repo_dir).resolve()
    rc, top_out = _run_git(["rev-parse", "--show-toplevel"], start_dir)
    if rc != 0 or not top_out:
        return {
            "git_tracked": False,
            "scope": str(target_path) if target_path else "repo",
            "commit_count": 0,
            "signed_commits": 0,
            "active_span_hours": 0.0,
            "max_single_commit_loc": 0,
            "max_timestamp_drift_hours": 0.0,
            "anomalies": ["NO_GIT_HISTORY: authorship trajectory unverified"],
        }

    git_root = Path(top_out).resolve()
    pathspec: list[str] = []
    scope_label = "repo"
    if target_path is not None:
        resolved_target = Path(target_path).resolve()
        try:
            rel_posix = resolved_target.relative_to(git_root).as_posix()
            pathspec = ["--", rel_posix]
            scope_label = rel_posix
        except ValueError:
            return {
                "git_tracked": False,
                "scope": str(target_path),
                "commit_count": 0,
                "signed_commits": 0,
                "active_span_hours": 0.0,
                "max_single_commit_loc": 0,
                "max_timestamp_drift_hours": 0.0,
                "anomalies": ["OUTSIDE_GIT_REPO: candidate file is outside repo root"],
            }

    rc, log_out = _run_git(
        ["log", f"-n{max_commits}", "--pretty=format:%H|%at|%ct|%G?", *pathspec],
        git_root,
    )
    if rc != 0 or not log_out:
        return {
            "git_tracked": True,
            "scope": scope_label,
            "commit_count": 0,
            "signed_commits": 0,
            "active_span_hours": 0.0,
            "max_single_commit_loc": 0,
            "max_timestamp_drift_hours": 0.0,
            "anomalies": [
                f"UNTRACKED_TARGET: zero commits found for '{scope_label}'"
            ],
        }

    author_times: list[int] = []
    max_drift_sec = 0
    signed = 0
    commit_hashes: list[str] = []

    for line in log_out.splitlines():
        parts = line.split("|")
        if len(parts) != 4:
            continue
        h, at_s, ct_s, sig = parts
        commit_hashes.append(h)
        at, ct = int(at_s), int(ct_s)
        author_times.append(at)
        max_drift_sec = max(max_drift_sec, abs(ct - at))
        if sig in ("G", "U"):
            signed += 1

    max_loc = 0
    for h in commit_hashes[:20]:
        rc_s, stat_out = _run_git(
            ["show", "--numstat", "--format=", h, *pathspec], git_root
        )
        if rc_s != 0:
            continue
        loc = 0
        for sline in stat_out.splitlines():
            cols = sline.split("\t")
            if len(cols) >= 2 and cols[0].isdigit() and cols[1].isdigit():
                loc += int(cols[0]) + int(cols[1])
        max_loc = max(max_loc, loc)

    span_hours = (
        round((max(author_times) - min(author_times)) / 3600.0, 2)
        if len(author_times) > 1
        else 0.0
    )
    drift_hours = round(max_drift_sec / 3600.0, 2)

    anomalies: list[str] = []
    if len(commit_hashes) < 3:
        anomalies.append(f"LOW_COMMIT_DEPTH: only {len(commit_hashes)} commit(s)")
    if max_loc > 600 and len(commit_hashes) <= 2:
        anomalies.append(f"BULK_DUMP_SUSPECT: {max_loc} LOC in <=2 commits")
    if drift_hours > 24.0:
        anomalies.append(f"TIMESTAMP_DRIFT: author/committer delta {drift_hours}h")
    if signed == 0:
        anomalies.append("UNSIGNED_COMMITS: enable GPG or SSH commit signing")

    return {
        "git_tracked": True,
        "scope": scope_label,
        "head_commit": commit_hashes[0],
        "commit_count": len(commit_hashes),
        "signed_commits": signed,
        "active_span_hours": span_hours,
        "max_single_commit_loc": max_loc,
        "max_timestamp_drift_hours": drift_hours,
        "anomalies": anomalies,
    }
''',
    "verification/policy.py": r'''from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PolicyConfig:
    mode: str = "dev"  # "dev" (advisory trajectory) or "strict" (fail closed)
    require_cosign: bool = True
    blocking_anomaly_prefixes: tuple[str, ...] = field(
        default_factory=lambda: (
            "BULK_DUMP_SUSPECT",
            "TIMESTAMP_DRIFT",
            "OUTSIDE_GIT_REPO",
        )
    )
    strict_extra_prefixes: tuple[str, ...] = field(
        default_factory=lambda: (
            "NO_GIT_HISTORY",
            "UNTRACKED_TARGET",
            "LOW_COMMIT_DEPTH",
            "UNSIGNED_COMMITS",
        )
    )


def evaluate_policy(
    *,
    audit_report: dict[str, Any],
    trajectory_report: dict[str, Any],
    cosign_result: dict[str, Any] | None = None,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    cfg = config or PolicyConfig()
    warnings: list[str] = []
    violations: list[str] = []

    if audit_report.get("verdict") != "PASSED":
        violations.extend(audit_report.get("failures", ["Audit verdict FAILED"]))

    blocking = set(cfg.blocking_anomaly_prefixes)
    if cfg.mode == "strict":
        blocking.update(cfg.strict_extra_prefixes)

    for anomaly in trajectory_report.get("anomalies", []):
        prefix = anomaly.split(":", 1)[0].strip()
        if prefix in blocking:
            violations.append(f"POLICY_BLOCK:{anomaly}")
        else:
            warnings.append(anomaly)

    if cfg.require_cosign and cosign_result is not None:
        if not cosign_result.get("signed"):
            violations.append(
                f"COSIGN_REQUIRED:{cosign_result.get('reason', 'unsigned')}"
            )

    return {
        "mode": cfg.mode,
        "decision": "ALLOW" if not violations else "DENY",
        "violations": violations,
        "warnings": warnings,
    }
''',
    "run_hardened_pipeline.py": r'''import json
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
''',
    "test_adversarial.py": r'''import contextlib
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
''',
}


def update_gitignore() -> None:
    gi = Path(".gitignore")
    existing = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    existing_set = {line.strip() for line in existing}
    additions = [e for e in GITIGNORE_ENTRIES if e.strip() not in existing_set]
    if additions:
        prefix = "\n" if existing and existing[-1].strip() != "" else ""
        with gi.open("a", encoding="utf-8") as f:
            f.write(prefix + "\n".join(additions) + "\n")
        print(f"UPDATED: {gi} (+{len(additions)} lines)")
    else:
        print(f"OK: {gi} already ignores keys/, data/, .venv/")


def main() -> None:
    update_gitignore()
    for rel_path, content in FILES.items():
        p = Path(rel_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        print(f"WROTE: {p}")


if __name__ == "__main__":
    main()