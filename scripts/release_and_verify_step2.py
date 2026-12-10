#!/usr/bin/env python3
"""
Step 2 of 2:
  1. Wait for commit 953b594 CI & GitHub Pages deployment to finish green.
  2. Audit the live HTTPS response at https://pratkan.github.io/SITMV/.
  3. Create & push annotated tag v1.3.0 and verify the GitHub Release workflow.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

GIT = r"C:\Program Files\Git\cmd\git.exe"
REPO = "pratkan/SITMV"
PAGES_URL = "https://pratkan.github.io/SITMV/"
TAG = "v1.3.0"


def gh_get(url: str) -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": "SITMV-Release-Auditor/1.3"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_for_runs_on_sha(sha: str, timeout_s: int = 360) -> list[dict]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        data = gh_get(f"https://api.github.com/repos/{REPO}/actions/runs?head_sha={sha}&per_page=10")
        runs = data.get("workflow_runs", []) if isinstance(data, dict) else []
        if runs and all(r.get("status") == "completed" for r in runs):
            return runs
        summary = ", ".join(f"{r.get('name')}: {r.get('status')}" for r in runs) or "waiting for queue..."
        print(f"  [CI WAIT {sha[:7]}] {summary}")
        time.sleep(15)
    raise TimeoutError(f"Timed out waiting for GitHub Actions runs on {sha[:7]}")


def audit_live_pages(retries: int = 8) -> int:
    markers = [
        "Reviewer Lens Switcher",
        "12/12 Defects Caught",
        "0.0009%",
        "+25.05 dB",
        "28.76 mV",
    ]
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(
            f"{PAGES_URL}?t={int(time.time())}",
            headers={"User-Agent": "SITMV-Release-Auditor/1.3", "Cache-Control": "no-cache"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        missing = [m for m in markers if m not in html]
        if not missing:
            print(f"[PAGES LIVE] {PAGES_URL} verified ({len(html)} bytes, all 5 proof markers present)")
            return len(html)
        print(f"  [PAGES CDN {attempt}/{retries}] waiting for edge cache refresh (missing: {missing})...")
        time.sleep(15)
    raise RuntimeError(f"Live portal missing expected proof markers after retries: {missing}")


def main() -> None:
    head_sha = subprocess.check_output([GIT, "rev-parse", "HEAD"], text=True).strip()
    print(f"[HEAD SHA  ] {head_sha}")

    # 1. Verify CI & GitHub Pages workflows on HEAD pass
    runs = wait_for_runs_on_sha(head_sha)
    for r in runs:
        print(f"[CI RESULT ] {r.get('name')} -> {r.get('status')} / {r.get('conclusion')}")
        if r.get("conclusion") != "success":
            raise SystemExit(f"Workflow failed on {head_sha[:7]}: {r.get('html_url')}")

    # 2. Verify live HTTPS portal serves the new Phase 1-3 proof cards
    audit_live_pages()

    # 3. Create & push annotated release tag v1.3.0
    remote_tags = subprocess.check_output([GIT, "ls-remote", "--tags", "origin", f"refs/tags/{TAG}"], text=True).strip()
    if not remote_tags:
        subprocess.run(
            [
                GIT,
                "tag",
                "-f",
                "-a",
                TAG,
                "-m",
                "SITMV v1.3.0: 3D openEMS FDTD + Kramers-Kronig causality + Class-E PA harmonics + 12/12 mutation kill matrix",
            ],
            check=True,
        )
        subprocess.run([GIT, "push", "origin", TAG], check=True)
        print(f"[TAG PUSHED] {TAG} -> origin")
    else:
        print(f"[TAG EXISTS] {TAG} already present on origin")

    tag_sha = subprocess.check_output([GIT, "rev-list", "-n", "1", TAG], text=True).strip()
    tag_runs = wait_for_runs_on_sha(tag_sha)
    for r in tag_runs:
        print(f"[REL CI    ] {r.get('name')} -> {r.get('status')} / {r.get('conclusion')}")
        if r.get("conclusion") != "success":
            raise SystemExit(f"Release workflow failed on {TAG}: {r.get('html_url')}")

    # 4. Inspect published GitHub Release & attested assets
    try:
        rel = gh_get(f"https://api.github.com/repos/{REPO}/releases/tags/{TAG}")
        if isinstance(rel, dict):
            assets = [a.get("name") for a in rel.get("assets", [])]
            print(f"[RELEASE   ] {rel.get('html_url')}")
            print(f"[ASSETS    ] {assets}")
    except urllib.error.HTTPError as exc:
        print(f"[RELEASE   ] Tag {TAG} pushed (HTTP {exc.code} querying releases endpoint)")


if __name__ == "__main__":
    main()