import json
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
