from pathlib import Path

FILES: dict[str, str] = {
    "sandbox/__init__.py": "",
    "telemetry/__init__.py": "",
    "verification/__init__.py": "",
    "telemetry/ledger.py": r'''import json
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from pydantic import BaseModel, Field

GENESIS_HASH = "0" * 64


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


class ProofEvent(BaseModel):
    seq: int
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    run_id: str
    intern_id: str
    simulation_seed: str
    event_type: str
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metrics: dict[str, Any]
    artifact_sha256: str
    prev_event_hash: str

    def compute_hash(self) -> str:
        payload = canonical_json(self.model_dump(mode="json")).encode("utf-8")
        return sha256(payload).hexdigest()


class ProofLedger:
    def __init__(self, db_path: str | Path = "data/ledger.duckdb") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = duckdb.connect(str(self.db_path))
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proof_events (
                seq INTEGER,
                event_id VARCHAR PRIMARY KEY,
                run_id VARCHAR,
                intern_id VARCHAR,
                simulation_seed VARCHAR,
                event_type VARCHAR,
                timestamp_utc VARCHAR,
                metrics_json VARCHAR,
                artifact_sha256 VARCHAR,
                prev_event_hash VARCHAR,
                event_hash VARCHAR
            )
            """
        )

    def _get_head(self, run_id: str) -> tuple[int, str]:
        row = self.conn.execute(
            """
            SELECT seq, event_hash FROM proof_events
            WHERE run_id = ?
            ORDER BY seq DESC
            LIMIT 1
            """,
            [run_id],
        ).fetchone()
        if row is None:
            return 0, GENESIS_HASH
        return int(row[0]) + 1, str(row[1])

    def append(
        self,
        *,
        run_id: str,
        intern_id: str,
        simulation_seed: str,
        event_type: str,
        metrics: dict[str, Any],
        artifact_bytes: bytes = b"",
    ) -> tuple[ProofEvent, str]:
        seq, prev_hash = self._get_head(run_id)
        event = ProofEvent(
            seq=seq,
            run_id=run_id,
            intern_id=intern_id,
            simulation_seed=simulation_seed,
            event_type=event_type,
            metrics=metrics,
            artifact_sha256=sha256(artifact_bytes).hexdigest(),
            prev_event_hash=prev_hash,
        )
        event_hash = event.compute_hash()
        self.conn.execute(
            """
            INSERT INTO proof_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                event.seq,
                event.event_id,
                event.run_id,
                event.intern_id,
                event.simulation_seed,
                event.event_type,
                event.timestamp_utc,
                canonical_json(event.metrics),
                event.artifact_sha256,
                event.prev_event_hash,
                event_hash,
            ],
        )
        return event, event_hash

    def fetch_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT seq, event_id, run_id, intern_id, simulation_seed,
                   event_type, timestamp_utc, metrics_json,
                   artifact_sha256, prev_event_hash, event_hash
            FROM proof_events
            WHERE run_id = ?
            ORDER BY seq ASC
            """,
            [run_id],
        ).fetchall()
        events = []
        for r in rows:
            events.append(
                {
                    "seq": r[0],
                    "event_id": r[1],
                    "run_id": r[2],
                    "intern_id": r[3],
                    "simulation_seed": r[4],
                    "event_type": r[5],
                    "timestamp_utc": r[6],
                    "metrics": json.loads(r[7]),
                    "artifact_sha256": r[8],
                    "prev_event_hash": r[9],
                    "event_hash": r[10],
                }
            )
        return events

    def close(self) -> None:
        self.conn.close()


class LedgerSpanExporter(SpanExporter):
    """Passively converts OpenTelemetry execution spans into hash-chained ledger events."""

    def __init__(
        self,
        ledger: ProofLedger,
        run_id: str,
        intern_id: str,
        simulation_seed: str,
    ) -> None:
        self.ledger = ledger
        self.run_id = run_id
        self.intern_id = intern_id
        self.simulation_seed = simulation_seed

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            duration_ms = 0.0
            if span.start_time and span.end_time:
                duration_ms = round((span.end_time - span.start_time) / 1_000_000, 4)
            attrs = dict(span.attributes) if span.attributes else {}
            attrs["duration_ms"] = duration_ms
            self.ledger.append(
                run_id=self.run_id,
                intern_id=self.intern_id,
                simulation_seed=self.simulation_seed,
                event_type=f"otel:{span.name}",
                metrics=attrs,
                artifact_bytes=canonical_json(attrs).encode("utf-8"),
            )
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass
''',
    "sandbox/simulator.py": r'''import random
import uuid
from hashlib import sha256
from typing import Callable

import simpy
from faker import Faker
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from telemetry.ledger import LedgerSpanExporter, ProofLedger


def derive_seed(intern_id: str, scenario_id: str, cohort_salt: str) -> str:
    raw = f"{intern_id}:{scenario_id}:{cohort_salt}".encode("utf-8")
    return sha256(raw).hexdigest()


class ChaosSimulation:
    def __init__(
        self,
        ledger: ProofLedger,
        intern_id: str,
        scenario_id: str = "stream_resilience_v1",
        cohort_salt: str = "SITMV-2026-Q4",
        packet_count: int = 20,
    ) -> None:
        self.ledger = ledger
        self.intern_id = intern_id
        self.scenario_id = scenario_id
        self.seed_hex = derive_seed(intern_id, scenario_id, cohort_salt)
        self.seed_int = int(self.seed_hex[:16], 16)
        self.run_id = f"{intern_id}_{scenario_id}_{self.seed_hex[:8]}_{uuid.uuid4().hex[:6]}"
        self.packet_count = packet_count

        self.rng = random.Random(self.seed_int)
        self.faker = Faker()
        self.faker.seed_instance(self.seed_int)

        provider = TracerProvider()
        exporter = LedgerSpanExporter(
            ledger=self.ledger,
            run_id=self.run_id,
            intern_id=self.intern_id,
            simulation_seed=self.seed_hex,
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        self.tracer = provider.get_tracer("sitmv.sandbox")

    def _generate_packet(self, idx: int) -> tuple[dict, str]:
        packet = {
            "tx_id": self.faker.uuid4(),
            "user": self.faker.user_name(),
            "amount": round(self.rng.uniform(10.0, 500.0), 2),
            "currency": "USD",
        }
        chaos_mode = "none"
        if idx in (6, 13):
            chaos_mode = "corrupt_schema"
            packet["amount"] = "NaN_CORRUPTED"
        elif idx in (10, 17):
            chaos_mode = "latency_spike"
            packet["injected_delay_ms"] = self.rng.randint(250, 600)
        return packet, chaos_mode

    def execute(self, candidate_handler: Callable[[dict], dict]) -> str:
        env = simpy.Environment()

        def stream_process():
            with self.tracer.start_as_current_span("simulation_init") as init_span:
                init_span.set_attribute("scenario_id", self.scenario_id)
                init_span.set_attribute("packet_count", self.packet_count)

            for idx in range(self.packet_count):
                packet, chaos_mode = self._generate_packet(idx)
                yield env.timeout(1)

                with self.tracer.start_as_current_span("process_packet") as span:
                    span.set_attribute("packet_idx", idx)
                    span.set_attribute("chaos_mode", chaos_mode)
                    try:
                        result = candidate_handler(packet)
                        status = result.get("status", "unknown")
                        recovered = (
                            chaos_mode != "none" and status in ("quarantined", "recovered")
                        )
                        passed = (chaos_mode == "none" and status == "ok") or recovered
                        span.set_attribute("passed", passed)
                        span.set_attribute("chaos_recovered", recovered)
                        span.set_attribute("handler_status", status)
                    except Exception as exc:
                        span.set_attribute("passed", False)
                        span.set_attribute("chaos_recovered", False)
                        span.set_attribute("error_type", type(exc).__name__)

        env.process(stream_process())
        env.run()
        return self.run_id
''',
    "verification/auditor.py": r'''from datetime import datetime
from hashlib import sha256
from typing import Any

from telemetry.ledger import GENESIS_HASH, ProofEvent, ProofLedger


def compute_merkle_root(hashes: list[str]) -> str:
    if not hashes:
        return sha256(b"").hexdigest()
    layer = list(hashes)
    while len(layer) > 1:
        if len(layer) % 2 == 1:
            layer.append(layer[-1])
        layer = [
            sha256((layer[i] + layer[i + 1]).encode("utf-8")).hexdigest()
            for i in range(0, len(layer), 2)
        ]
    return layer[0]


def audit_run(ledger: ProofLedger, run_id: str) -> dict[str, Any]:
    events = ledger.fetch_run(run_id)
    failures: list[str] = []

    if not events:
        return {"run_id": run_id, "verdict": "FAILED", "failures": ["No events found"]}

    expected_prev = GENESIS_HASH
    prev_ts: datetime | None = None
    event_hashes: list[str] = []

    total_packets = 0
    passed_packets = 0
    chaos_total = 0
    chaos_recovered = 0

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
        recomputed_hash = reconstructed.compute_hash()
        if recomputed_hash != row["event_hash"]:
            failures.append(f"Tampered payload detected at seq {row['seq']}")

        curr_ts = datetime.fromisoformat(row["timestamp_utc"])
        if prev_ts is not None and curr_ts < prev_ts:
            failures.append(f"Timestamp regression at seq {row['seq']}")
        prev_ts = curr_ts

        expected_prev = row["event_hash"]
        event_hashes.append(row["event_hash"])

        if row["event_type"] == "otel:process_packet":
            m = row["metrics"]
            total_packets += 1
            if m.get("passed"):
                passed_packets += 1
            if m.get("chaos_mode", "none") != "none":
                chaos_total += 1
                if m.get("chaos_recovered"):
                    chaos_recovered += 1

    if total_packets == 0:
        failures.append("Zero simulation packets executed")
    if chaos_total == 0:
        failures.append("No chaos perturbation events recorded (possible bypass)")
    if total_packets > 0 and (passed_packets / total_packets) < 0.95:
        failures.append(f"Pass rate too low: {passed_packets}/{total_packets}")
    if chaos_total > 0 and chaos_recovered < chaos_total:
        failures.append(f"Incomplete chaos recovery: {chaos_recovered}/{chaos_total}")

    return {
        "run_id": run_id,
        "intern_id": events[0]["intern_id"],
        "simulation_seed": events[0]["simulation_seed"],
        "event_count": len(events),
        "packets_passed": f"{passed_packets}/{total_packets}",
        "chaos_survived": f"{chaos_recovered}/{chaos_total}",
        "merkle_root": compute_merkle_root(event_hashes),
        "verdict": "PASSED" if not failures else "FAILED",
        "failures": failures,
    }
''',
    "verification/attest.py": r'''import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from telemetry.ledger import canonical_json


def ensure_keypair(keys_dir: str | Path = "keys") -> tuple[Path, Path]:
    kdir = Path(keys_dir)
    kdir.mkdir(parents=True, exist_ok=True)
    priv_path = kdir / "verifier_ed25519.pem"
    pub_path = kdir / "verifier_ed25519.pub.pem"

    if not priv_path.exists():
        private_key = Ed25519PrivateKey.generate()
        priv_bytes = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        priv_path.write_bytes(priv_bytes)
        pub_path.write_bytes(pub_bytes)
    return priv_path, pub_path


def issue_verifiable_credential(
    audit_report: dict[str, Any],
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
        "type": ["VerifiableCredential", "InternshipProofCredential"],
        "issuer": f"did:key:sitmv:{pub_fingerprint[:16]}",
        "issuanceDate": datetime.now(timezone.utc).isoformat(),
        "credentialSubject": {
            "internId": audit_report["intern_id"],
            "runId": audit_report["run_id"],
            "simulationSeed": audit_report["simulation_seed"],
            "eventCount": audit_report["event_count"],
            "packetsPassed": audit_report["packets_passed"],
            "chaosSurvived": audit_report["chaos_survived"],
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

    out_path = Path(out_dir) / f"vc_{audit_report['run_id']}.json"
    out_path.write_text(json.dumps(vc, indent=2), encoding="utf-8")
    return vc, out_path


def verify_verifiable_credential(vc: dict[str, Any], pub_key_path: str | Path) -> bool:
    pub_key = serialization.load_pem_public_key(Path(pub_key_path).read_bytes())
    assert isinstance(pub_key, Ed25519PublicKey)

    vc_copy = dict(vc)
    proof = vc_copy.pop("proof", None)
    if not proof or "proofValue" not in proof:
        return False

    payload = canonical_json(vc_copy).encode("utf-8")
    try:
        pub_key.verify(bytes.fromhex(proof["proofValue"]), payload)
        return True
    except (InvalidSignature, ValueError):
        return False
''',
    "run_pipeline.py": r'''import copy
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
''',
}


def main() -> None:
    for d in ("sandbox", "telemetry", "verification", "data", "keys"):
        Path(d).mkdir(parents=True, exist_ok=True)
    for rel_path, content in FILES.items():
        p = Path(rel_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        print(f"WROTE: {p}")


if __name__ == "__main__":
    main()