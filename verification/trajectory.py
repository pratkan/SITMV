import subprocess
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
