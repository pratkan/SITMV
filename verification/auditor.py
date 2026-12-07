from datetime import datetime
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
