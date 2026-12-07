from pathlib import Path

FILES: dict[str, str] = {
    "sandbox/candidate_sample.py": r'''import json
import sys


def handle_packet(packet: dict) -> dict:
    amount = packet.get("amount")
    if not isinstance(amount, (int, float)):
        return {"status": "quarantined", "reason": "invalid_amount_schema"}
    if packet.get("injected_delay_ms", 0) > 200:
        return {"status": "recovered", "strategy": "circuit_breaker_fallback"}
    return {"status": "ok", "processed_amount": amount}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        packet = json.loads(line)
        result = handle_packet(packet)
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
''',
    "sandbox/isolated_runner.py": r'''import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from hashlib import sha256
from pathlib import Path
from typing import Any


def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()


class IsolatedCandidateRunner:
    """Executes untrusted candidate code in a separate subprocess with a stripped env and temp CWD."""

    def __init__(self, script_path: str | Path, timeout_sec: float = 2.0) -> None:
        self.script_path = Path(script_path).resolve()
        if not self.script_path.exists():
            raise FileNotFoundError(f"Candidate script not found: {self.script_path}")
        self.timeout_sec = timeout_sec
        self.script_sha256 = file_sha256(self.script_path)
        self._jail_dir = Path(tempfile.mkdtemp(prefix="sitmv_jail_"))
        self._proc: subprocess.Popen[str] | None = None
        self._out_queue: queue.Queue[str] = queue.Queue()
        self._start_worker()

    def _sanitized_env(self) -> dict[str, str]:
        keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _reader_loop(self, stream: Any) -> None:
        try:
            for line in stream:
                self._out_queue.put(line)
        except Exception:
            pass

    def _start_worker(self) -> None:
        self._proc = subprocess.Popen(
            [sys.executable, "-I", str(self.script_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self._jail_dir),
            env=self._sanitized_env(),
            bufsize=1,
        )
        self._out_queue = queue.Queue()
        t = threading.Thread(
            target=self._reader_loop, args=(self._proc.stdout,), daemon=True
        )
        t.start()

    def _restart_worker(self) -> None:
        self._terminate_worker()
        self._start_worker()

    def _terminate_worker(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=2.0)
            except Exception:
                pass
            self._proc = None

    def __call__(self, packet: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self._restart_worker()

        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(packet) + "\n")
            self._proc.stdin.flush()
            raw = self._out_queue.get(timeout=self.timeout_sec)
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return {"status": "error", "reason": "non_dict_response"}
            return parsed
        except queue.Empty:
            self._restart_worker()
            return {"status": "timeout", "reason": f"exceeded_{self.timeout_sec}s"}
        except Exception as exc:
            self._restart_worker()
            return {"status": "error", "reason": type(exc).__name__}

    def close(self) -> None:
        self._terminate_worker()
        shutil.rmtree(self._jail_dir, ignore_errors=True)

    def __enter__(self) -> "IsolatedCandidateRunner":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
''',
    "verification/trajectory.py": r'''import subprocess
from pathlib import Path
from typing import Any


def _run_git(args: list[str], repo_dir: Path) -> tuple[int, str]:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return res.returncode, res.stdout.strip()
    except FileNotFoundError:
        return 127, ""


def analyze_git_trajectory(repo_dir: str | Path = ".", max_commits: int = 50) -> dict[str, Any]:
    root = Path(repo_dir).resolve()
    rc, inside = _run_git(["rev-parse", "--is-inside-work-tree"], root)
    if rc != 0 or inside.lower() != "true":
        return {
            "git_tracked": False,
            "commit_count": 0,
            "signed_commits": 0,
            "active_span_hours": 0.0,
            "max_single_commit_loc": 0,
            "max_timestamp_drift_hours": 0.0,
            "anomalies": ["NO_GIT_HISTORY: authorship trajectory unverified"],
        }

    rc, log_out = _run_git(
        ["log", f"-n{max_commits}", "--pretty=format:%H|%at|%ct|%G?"], root
    )
    if rc != 0 or not log_out:
        return {
            "git_tracked": True,
            "commit_count": 0,
            "signed_commits": 0,
            "active_span_hours": 0.0,
            "max_single_commit_loc": 0,
            "max_timestamp_drift_hours": 0.0,
            "anomalies": ["EMPTY_GIT_HISTORY: zero commits recorded"],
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
        rc_s, stat_out = _run_git(["show", "--numstat", "--format=", h], root)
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
        "head_commit": commit_hashes[0],
        "commit_count": len(commit_hashes),
        "signed_commits": signed,
        "active_span_hours": span_hours,
        "max_single_commit_loc": max_loc,
        "max_timestamp_drift_hours": drift_hours,
        "anomalies": anomalies,
    }
''',
    "verification/cosign_bridge.py": r'''import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def find_cosign() -> str | None:
    found = shutil.which("cosign")
    if found:
        return found
    venv_candidate = Path(sys.executable).parent / "cosign.exe"
    return str(venv_candidate) if venv_candidate.exists() else None


def _cosign_env(password: str) -> dict[str, str]:
    env = dict(os.environ)
    env["COSIGN_PASSWORD"] = password
    return env


def ensure_cosign_keypair(
    keys_dir: str | Path = "keys", password: str = "sitmv-local-dev-pass"
) -> tuple[Path, Path] | None:
    cosign = find_cosign()
    if not cosign:
        return None
    kdir = Path(keys_dir).resolve()
    kdir.mkdir(parents=True, exist_ok=True)
    priv = kdir / "cosign.key"
    pub = kdir / "cosign.pub"
    if not priv.exists() or not pub.exists():
        res = subprocess.run(
            [cosign, "generate-key-pair"],
            cwd=str(kdir),
            env=_cosign_env(password),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"cosign generate-key-pair failed: {res.stderr}")
    return priv, pub


def sign_blob_offline(
    artifact_path: str | Path,
    keys_dir: str | Path = "keys",
    password: str = "sitmv-local-dev-pass",
) -> dict[str, Any]:
    cosign = find_cosign()
    if not cosign:
        return {"signed": False, "reason": "cosign binary not found"}

    pair = ensure_cosign_keypair(keys_dir, password)
    assert pair is not None
    priv, pub = pair

    target = Path(artifact_path).resolve()
    sig_path = target.with_suffix(target.suffix + ".cosign.sig")

    # Cosign v3 offline key mode requires disabling signing-config + new-bundle-format;
    # fall back to v2 flags if running an older Cosign binary.
    cmd_v3 = [
        cosign,
        "sign-blob",
        "--yes",
        "--key",
        str(priv),
        "--use-signing-config=false",
        "--tlog-upload=false",
        "--new-bundle-format=false",
        "--output-signature",
        str(sig_path),
        str(target),
    ]
    res = subprocess.run(
        cmd_v3, env=_cosign_env(password), capture_output=True, text=True, check=False
    )
    if res.returncode != 0 and "unknown flag" in (res.stderr + res.stdout).lower():
        cmd_v2 = [
            cosign,
            "sign-blob",
            "--yes",
            "--key",
            str(priv),
            "--tlog-upload=false",
            "--output-signature",
            str(sig_path),
            str(target),
        ]
        res = subprocess.run(
            cmd_v2, env=_cosign_env(password), capture_output=True, text=True, check=False
        )

    if res.returncode != 0:
        return {"signed": False, "reason": res.stderr.strip() or res.stdout.strip()}

    return {
        "signed": True,
        "signature_path": str(sig_path),
        "public_key_path": str(pub),
        "mode": "offline_key_no_tlog",
    }


def verify_blob_offline(
    artifact_path: str | Path, sig_path: str | Path, pub_path: str | Path
) -> tuple[bool, str]:
    cosign = find_cosign()
    if not cosign:
        return False, "cosign binary not found"

    cmd = [
        cosign,
        "verify-blob",
        "--key",
        str(Path(pub_path).resolve()),
        "--signature",
        str(Path(sig_path).resolve()),
        "--insecure-ignore-tlog=true",
        str(Path(artifact_path).resolve()),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = (res.stdout + "\n" + res.stderr).strip()
    return res.returncode == 0, output
''',
    "verification/bundle.py": r'''import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from telemetry.ledger import ProofLedger


def export_proof_bundle(
    *,
    ledger: ProofLedger,
    run_id: str,
    audit_report: dict[str, Any],
    vc: dict[str, Any],
    trajectory_report: dict[str, Any],
    candidate_script: str,
    candidate_sha256: str,
    out_dir: str | Path = "data",
) -> Path:
    events = ledger.fetch_run(run_id)
    bundle = {
        "schema": "sitmv.proof_bundle.v1",
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "candidate": {
            "script": candidate_script,
            "sha256": candidate_sha256,
        },
        "audit_report": audit_report,
        "trajectory_audit": trajectory_report,
        "verifiable_credential": vc,
        "events": events,
    }
    out_path = Path(out_dir) / f"bundle_{run_id}.json"
    out_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    return out_path
''',
    "verify_bundle.py": r'''import json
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
    vc_merkle = vc.get("credentialSubject", {}).get("merkleRoot")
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
    print(f"Bundle:           {bundle_path}")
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
''',
    "run_hardened_pipeline.py": r'''import json
from pathlib import Path

from sandbox.isolated_runner import IsolatedCandidateRunner
from sandbox.simulator import ChaosSimulation
from telemetry.ledger import ProofLedger, canonical_json
from verification.attest import issue_verifiable_credential
from verification.auditor import audit_run
from verification.bundle import export_proof_bundle
from verification.cosign_bridge import sign_blob_offline
from verification.trajectory import analyze_git_trajectory
from verify_bundle import verify_bundle


def main() -> None:
    candidate_script = Path("sandbox/candidate_sample.py")
    ledger = ProofLedger("data/ledger.duckdb")
    try:
        sim = ChaosSimulation(ledger=ledger, intern_id="intern_001")

        # 1. Bind candidate code artifact & Git trajectory into the hash chain BEFORE execution
        trajectory = analyze_git_trajectory(".")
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

            # 2. Run chaos simulation against the isolated candidate subprocess
            run_id = sim.execute(runner)
            candidate_hash = runner.script_sha256

        # 3. Audit full chain (artifact + trajectory + OTel spans)
        report = audit_run(ledger, run_id)
        if report["verdict"] != "PASSED":
            print(json.dumps(report, indent=2))
            raise SystemExit("Audit failed; refusing to issue credential.")

        # 4. Issue W3C VC, export self-contained proof bundle, and Cosign it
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
        print("=== COSIGN ATTESTATION ===")
        print(json.dumps(cosign_res, indent=2))
        print()

        # 5. Run zero-trust offline verification against the exported bundle alone
        exit_code = verify_bundle(bundle_path)
        raise SystemExit(exit_code)
    finally:
        ledger.close()


if __name__ == "__main__":
    main()
''',
}


def main() -> None:
    for rel_path, content in FILES.items():
        p = Path(rel_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        print(f"WROTE: {p}")


if __name__ == "__main__":
    main()