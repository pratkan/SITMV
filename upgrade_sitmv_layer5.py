#!/usr/bin/env python3
"""
SITMV Layer 5 Upgrade:
  1. Lock Sub-GHz Pi-match BOM to C4=C5=5.6 pF, L1=8.2 nH (REQ-RF-03 + REQ-RF-04 PASS)
  2. Update dossier labels & HTML entities in verification/verify_design.py
  3. Upgrade .github/workflows/hardware-ci.yml with valid YAML + Keyless Sigstore OIDC/Rekor
  4. Read-only CAD BOM drift check on C4, C5, L1 in SITMV.kicad_sch / SITMV.kicad_pcb
"""
import re
from pathlib import Path

ROOT = Path(".")


def patch_sim_rf_and_spice() -> None:
    p = ROOT / "verification" / "sim_rf_and_spice.py"
    src = p.read_text(encoding="utf-8")

    old_call = "simulate_pi_mc(3.3, 8.2, 3.3, 50.0 + 0j, save_csv=True)"
    new_call = "simulate_pi_mc(5.6, 8.2, 5.6, 50.0 + 0j, save_csv=True)"
    if old_call in src:
        src = src.replace(old_call, new_call, 1)
    elif new_call not in src:
        raise RuntimeError("Could not locate tuned Pi-match call in verification/sim_rf_and_spice.py")

    # Add passband insertion loss telemetry (non-breaking additive keys)
    if "in_eu_s21_p50_db" not in src:
        old_ret = '''        "h2_max_s21_p95_db": round(float(np.percentile(np.max(s21_all[:, h2], axis=1), 95)), 2),
    }'''
        new_ret = '''        "in_eu_s21_p50_db": round(float(np.median(np.min(s21_all[:, ism_in], axis=1))), 2),
        "us_s21_p50_db": round(float(np.median(np.min(s21_all[:, ism_us], axis=1))), 2),
        "h2_max_s21_p95_db": round(float(np.percentile(np.max(s21_all[:, h2], axis=1), 95)), 2),
        "bom": {"C4_pf": c4_pf, "L1_nh": l1_nh, "C5_pf": c5_pf},
    }'''
        if old_ret in src:
            src = src.replace(old_ret, new_ret, 1)

    p.write_text(src, encoding="utf-8")
    print("UPDATED: verification\\sim_rf_and_spice.py (C4=5.6pF, L1=8.2nH, C5=5.6pF)")


def patch_verify_design() -> None:
    p = ROOT / "verification" / "verify_design.py"
    src = p.read_text(encoding="utf-8")

    replacements = [
        ("DVPR Limit: -14.0 dB (Tuned L1=8.2 nH)", "DVPR Limit: -14.0 dB (Tuned C4/C5=5.6 pF, L1=8.2 nH)"),
        ("Current 12 nH vs. Tuned 8.2 nH", "Current 3.3 pF/12 nH vs. Tuned 5.6 pF/8.2 nH"),
        ("<th>Current (12 nH)</th><th>Tuned (8.2 nH)</th>", "<th>Current (3.3 pF / 12 nH)</th><th>Tuned (5.6 pF / 8.2 nH)</th>"),
        ("OMNINODE-V2) — Virtual", "OMNINODE-V2) &mdash; Virtual"),
        ("OMNINODE-V2) \u2014 Virtual", "OMNINODE-V2) &mdash; Virtual"),
        ("865–868", "865&ndash;868"),
        ("902–928", "902&ndash;928"),
        ("1.73–1.86", "1.73&ndash;1.86"),
    ]
    for old, new in replacements:
        src = src.replace(old, new)

    p.write_text(src, encoding="utf-8")
    print("UPDATED: verification\\verify_design.py")


def write_hardware_ci() -> None:
    wf = ROOT / ".github" / "workflows" / "hardware-ci.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    yml = """name: SITMV Hardware Verification & Keyless Sigstore Attestation CI

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read
  pages: write
  id-token: write

jobs:
  verify-hardware:
    runs-on: ubuntu-latest
    container:
      image: kicad/kicad:9.0
    steps:
      - uses: actions/checkout@v4

      - name: Install Simulation & Python Toolchain
        run: |
          apt-get update -qq
          apt-get install -y -qq ngspice python3-numpy python3-pip
          pip3 install --break-system-packages scikit-rf

      - name: KiCad 9 ERC & DRC Gate (Zero-Error Policy)
        run: |
          mkdir -p dist/gerbers verification/results
          kicad-cli sch erc --exit-code-violations --severity-error -o verification/results/erc.json SITMV.kicad_sch
          kicad-cli pcb drc --exit-code-violations --severity-error -o verification/results/drc.json SITMV.kicad_pcb

      - name: Export Manufacturing Gerbers & Drill
        run: |
          kicad-cli pcb export gerbers --layers "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Mask,B.Mask,Edge.Cuts" -o dist/gerbers/ SITMV.kicad_pcb
          kicad-cli pcb export drill -o dist/gerbers/ SITMV.kicad_pcb

      - name: Extract Geometry, Run RF MC + Ngspice + Physics Audit
        run: |
          if [ -f scripts/inspect_sitmv.py ]; then
            python3 scripts/inspect_sitmv.py SITMV.kicad_pcb
          fi
          python3 verification/sim_rf_and_spice.py
          python3 verification/verify_design.py

      - name: Upload Hardware Verification Artifacts
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: sitmv-virtual-bringup
          path: |
            docs/
            verification/results/
            dist/gerbers/

  dvpr-sigstore-keyless:
    needs: verify-hardware
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Download Verified Hardware Artifacts
        uses: actions/download-artifact@v4
        with:
          name: sitmv-virtual-bringup
          path: .

      - name: Set Up Python & Verification Dependencies
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install Crypto Dependencies
        run: pip install cryptography numpy

      - name: Install Cosign (Sigstore)
        uses: sigstore/cosign-installer@v3

      - name: Run SITMV DVPR Gate & Build Release Manifest
        run: |
          python3 - <<'PY'
          import hashlib, json, sys
          from datetime import datetime, timezone
          from pathlib import Path
          from verification.hardware_dvpr import run_hardware_dvpr_audit

          res = run_hardware_dvpr_audit(engineer_id="github-actions-ci")
          print(json.dumps(res, indent=2))
          if res.get("verdict") != "PASS":
              sys.exit(1)

          def sha256_file(path: Path) -> str:
              return hashlib.sha256(path.read_bytes()).hexdigest()

          tracked = [
              Path("SITMV.kicad_pcb"),
              Path("SITMV.kicad_sch"),
              Path("verification/results/sim_summary.json"),
              Path("verification/results/physics_audit.json"),
              Path("verification/results/erc.json"),
              Path("verification/results/drc.json"),
          ]
          gerbers = sorted(Path("dist/gerbers").glob("*")) if Path("dist/gerbers").is_dir() else []
          manifest = {
              "schema": "sitmv.hardware.release.v1",
              "timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "git_sha": "${{ github.sha }}",
              "git_ref": "${{ github.ref }}",
              "dvpr_audit": res,
              "artifacts_sha256": {
                  str(p.as_posix()): sha256_file(p)
                  for p in (*tracked, *gerbers)
                  if p.is_file()
              },
          }
          out = Path("verification/results/sitmv_dvpr_manifest.json")
          out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
          print(f"WROTE: {out}")
          PY

      - name: Keyless Cosign Sign (Fulcio OIDC + Rekor Transparency Log)
        run: |
          cosign sign-blob --yes \\
            --bundle verification/results/sitmv_dvpr_manifest.json.sigstore.json \\
            verification/results/sitmv_dvpr_manifest.json

      - name: Zero-Trust Verify Keyless Sigstore Bundle
        run: |
          cosign verify-blob \\
            --bundle verification/results/sitmv_dvpr_manifest.json.sigstore.json \\
            --certificate-identity-regexp "^https://github\\.com/${GITHUB_REPOSITORY}/\\.github/workflows/hardware-ci\\.yml@.*$" \\
            --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \\
            verification/results/sitmv_dvpr_manifest.json

      - name: Upload Signed Sigstore DVPR Bundle
        uses: actions/upload-artifact@v4
        with:
          name: sitmv-sigstore-dvpr-bundle
          path: |
            verification/results/sitmv_dvpr_manifest.json
            verification/results/sitmv_dvpr_manifest.json.sigstore.json
"""
    wf.write_text(yml, encoding="utf-8")
    print("WROTE: .github\\workflows\\hardware-ci.yml")


def check_cad_bom_drift() -> None:
    print("\n=== READ-ONLY CAD BOM DRIFT CHECK (Target: C4=5.6pF, L1=8.2nH, C5=5.6pF) ===")
    for fname in ("SITMV.kicad_sch", "SITMV.kicad_pcb"):
        p = ROOT / fname
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        print(f"[{fname}]")
        for ref in ("C4", "L1", "C5"):
            # KiCad 8/9 property blocks
            m = re.search(
                rf'\(property\s+"Reference"\s+"{ref}"[\s\S]{{0,600}}?\(property\s+"Value"\s+"([^"]+)"',
                text,
            )
            if not m:
                m = re.search(
                    rf'fp_text\s+reference\s+"?{ref}"?[\s\S]{{0,400}}?fp_text\s+value\s+"?([^"\s)]+)"?',
                    text,
                )
            val = m.group(1) if m else "NOT FOUND"
            target = "8.2nH" if ref == "L1" else "5.6pF"
            status = "MATCH" if val.replace(" ", "").lower() == target.lower() else f"DRIFT (expected {target})"
            print(f"  {ref:3s} -> Value='{val}'  [{status}]")


if __name__ == "__main__":
    patch_sim_rf_and_spice()
    patch_verify_design()
    write_hardware_ci()
    check_cad_bom_drift()