import json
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
