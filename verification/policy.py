from dataclasses import dataclass, field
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
