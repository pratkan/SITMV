# SITMV (OMNINODE-V2) — Zero-Trust Hardware DVPR & Cryptographic Attestation Pipeline

[![SITMV Hardware Verification & Keyless Sigstore Attestation CI](https://github.com/pratkan/SITMV/actions/workflows/hardware-ci.yml/badge.svg)](https://github.com/pratkan/SITMV/actions/workflows/hardware-ci.yml)

**SITMV (OMNINODE-V2)** is a 4-layer mixed-signal and Sub-GHz RF hardware platform paired with an automated, cryptographically verifiable Design Verification Plan & Report (**DVPR**) pipeline. Every push to `main` executes headless KiCad 9 ERC/DRC, 4-layer Gerber/drill fabrication exports, RF Monte Carlo and Ngspice transient/AC circuit simulations, physical layout geometry audits, and keyless Sigstore (Fulcio OIDC + Rekor transparency log) signing.

---

## Repository & Portal Map (Two Tracks, Single Live Twin)

| Track / Folder | Purpose & Maturity | Entry Point |
| :--- | :--- | :--- |
| **Live Web Twin (`site/`)** | **GitHub Pages source of truth** deployed automatically by `hardware-ci.yml` (`path: site`) | [Live Portal (`index.html`)](https://pratkan.github.io/SITMV/) · [Hardware Dossier](https://pratkan.github.io/SITMV/dossier.html) · [v3.5-SRVS Study](https://pratkan.github.io/SITMV/v35_srvs.html) |
| **Local Audit & Docs (`docs/`)** | **Not deployed to Pages.** Auto-generated local Ed25519 audit (`docs/index.html` via `hardware_dvpr.py`) + engineering notes | [`ECO_v2.0_to_v2.1.md`](docs/ECO_v2.0_to_v2.1.md) · [`BENCH_BRINGUP_ACCEPTANCE_SHEET.md`](docs/BENCH_BRINGUP_ACCEPTANCE_SHEET.md) |
| **`v2.1-eco` Hardware Baseline** | **Fab-ready 4-layer KiCad 9 PCB** (DRC/ERC 0 errors; hardware bring-up pending) | `SITMV.kicad_pcb` · `site/index.html` |
| **`v3.5-SRVS` Architecture Study** | **Pre-schematic 3-tier computational proof** (OpenEMS 3D FDTD + `ngspice.dll` + 2nd-Order EKF) | `site/v35_srvs.html` · `verification/sim_dvpr09b..11*.py` |

### Hardware Baseline Visuals (`v2.1-eco`)

| Top Copper (`F.Cu`) | Bottom Copper (`B.Cu`) |
| :---: | :---: |
| ![SITMV Top Copper](site/layers/SITMV-F_Cu.svg) | ![SITMV Bottom Copper](site/layers/SITMV-B_Cu.svg) |

![DVPR-09 3D OpenEMS Cortical Tissue E-Field and SAR Map](site/tissue_efield_sar_map.png)
*Gate DVPR-09: Full-wave 3D OpenEMS tissue-phantom E-field penetration, 1g/10g SAR, and loaded S-parameters.*

---

## Hardware Architecture

- **EDA Stack:** KiCad 9 (`SITMV.kicad_pro`, `SITMV.kicad_sch`, `SITMV.kicad_pcb`) with local footprint and symbol libraries (`SITMV_Local.pretty`, `Auto.kicad_sym`).
- **Sub-GHz RF Front-End:** Dual-band 865-868 MHz (IN/EU) / 902-928 MHz (US) Pi-matching network (`C4 = C5 = 7.5 pF`, `L1 = 4.7 nH`, retuned for bare SI4463 QFN-20 `38 - 22j Ohm` load) with 48 ground fence vias within 3.0 mm of 12 RF trace segments.
- **Power Distribution & Analog Front-End:** Low-inductance ESP32 PDN (16 decoupling loops audited <= 3.5 mm) and a 1.58 MHz anti-aliasing filter (AAF).

---

## Automated DVPR Physics & Simulation Gates (5/5 Passed)

| Verification Gate | Method / Solver | Acceptance Limit | Verified Result | Status |
| :--- | :--- | :--- | :--- | :---: |
| **`dvpr_decoupling_loops`** | PCB Geometry Audit | Max loop <= `3.50 mm` | 16 pins audited, max = `3.46 mm` (0 failures) | PASS |
| **`dvpr_rf_via_fencing`** | PCB Geometry Audit | GND fence <= `3.00 mm` | 48 GND fence vias along 12 RF segments (238 GND vias total) | PASS |
| **`dvpr_06_em3d`** | 2-Port 3D openEMS FDTD (`C4=C5=7.5pF, L1=4.7nH`) | $S_{11} \le -14\text{ dB}$, $H_2 \le -15\text{ dB}$ | 866.5 MHz $S_{11} = -25.14\text{ dB}$ (VSWR 1.12), 915 MHz $S_{11} = -16.34\text{ dB}$ (VSWR 1.36), $G_T = -0.37/-0.60\text{ dB}$, $H_2 = -21.95\text{ dB}$, reciprocity = `0.0006 dB` | PASS |
| **`dvpr_aaf_filter`** | Ngspice AC Analysis | $f_c \approx 1.58\text{ MHz}$ | $f_c = 1.578\text{ MHz}$, attenuation @ 100 MHz = `-37.47 dB` | PASS |
| **`dvpr_esp32_pdn`** | Ngspice Transient Analysis | Droop < `50 mV` | Droop = `26.8 mV`, $V_{\min} = 3.2696\text{ V}$ | PASS |

---

## Zero-Trust Attestation Pipeline

1. **`verify-hardware` (`kicad/kicad:9.0`):** Runs `kicad-cli` ERC/DRC, exports 4-layer Gerbers and Excellon drill files, executes RF Monte Carlo and Ngspice PDN/AAF simulations, and runs the 5-gate physics audit.
2. **Trajectory Policy Engine (`verification/trajectory.py` & `policy.py`):** Evaluates Git commit provenance and change velocity on `SITMV.kicad_pcb` before allowing credential issuance.
3. **Merkle-Rooted DVPR Bundle (`verification/hardware_dvpr.py`):** Hashes all 10 audit events into a SHA-256 Merkle tree and signs a W3C Verifiable Credential (`sitmv_dvpr_bundle.json`).
4. **Keyless Sigstore Release Attestation (`dvpr-sigstore-keyless`):** Binds the PCB, schematic, Gerbers, simulation reports, and DVPR bundle into `sitmv_dvpr_manifest.json` and signs it via GitHub OIDC + Fulcio + Rekor (`sitmv_dvpr_manifest.json.sigstore.json`).

---

## Third-Party Offline Verification

Download the **`sitmv-sigstore-dvpr-bundle`** artifact from any green run on the [Actions tab](https://github.com/pratkan/SITMV/actions/workflows/hardware-ci.yml), extract it, and verify both the Fulcio/Rekor cryptographic signature and local CAD file hashes:

```bash
cosign verify-blob \
  --bundle sitmv_dvpr_manifest.json.sigstore.json \
  --certificate-identity-regexp "https://github\.com/pratkan/SITMV/\.github/workflows/hardware-ci\.yml@.*$" \
  --certificate-oidc-issuer "[https://token.actions.githubusercontent.com](https://token.actions.githubusercontent.com)" \
  sitmv_dvpr_manifest.json
```

Compare local CAD files against the attested manifest digests:

```bash
python -c 'import hashlib, json; from pathlib import Path; m=json.loads(Path("sitmv_dvpr_manifest.json").read_text()); [print(k, "MATCH" if hashlib.sha256(Path(k).read_bytes()).hexdigest()==v else "MISMATCH") for k,v in m["artifacts_sha256"].items() if Path(k).is_file()]'
```

---

## Live Git-Linked Interactive Twin & Proof Ledger

- **Interactive PCB, BOM & WebCrypto Proof Explorer:** [https://pratkan.github.io/SITMV/](https://pratkan.github.io/SITMV/)
- **Virtual Bring-Up Dossier (RF Trade Study, AAF & PDN Waveforms):** [https://pratkan.github.io/SITMV/dossier.html](https://pratkan.github.io/SITMV/dossier.html)
- **Immutable Hardware Release (`v1.0.0`):** [github.com/pratkan/SITMV/releases/tag/v1.0.0](https://github.com/pratkan/SITMV/releases/tag/v1.0.0)
- **Inspect Commit-Attached Rekor & Merkle Proofs in Git:**
  ```bash
  git proofs          # Fetches refs/notes/dvpr-proofs and verifies local CAD against HEAD
  git log -n 3        # Displays attached cryptographic proof notes inline
  ```

---

## Next-Gen Architecture Study: `SITMV v3.5-SRVS` (3-Tier Computational Proof)

> **Maturity Separation:** `v2.1-eco` (`0ad56d5`) is the frozen, DRC/ERC-clean 4-layer fab-ready PCB baseline (hardware bring-up pending). **`v3.5-SRVS`** is a pre-schematic **3-tier computational architecture study** addressing air-gap bounce, surface sweat shunting, and `AD8302` phase folding inside India's `865–868 MHz` WPC band.

**[Open the Live `v3.5-SRVS` GitHub Pages Dossier →](https://pratkan.github.io/SITMV/v35_srvs.html)** *(source: [`site/v35_srvs.html`](site/v35_srvs.html))*

<!-- SITMV_3D_VIDEO_README_START -->
> **3D Forearm Concept & OpenEMS FDTD Study Video** · *Maturity: Computational Architecture Study (Pre-Schematic)*
>
> [![Watch v3.5-SRVS 3D Forearm OpenEMS Study in the Live Interactive Twin](site/assets/sitmv_forearm_3d_poster.jpg)](https://pratkan.github.io/SITMV/#sitmv-3d-video-showcase)
>
> **[Launch in Live Interactive Twin (`index.html`) →](https://pratkan.github.io/SITMV/#sitmv-3d-video-showcase)** · **[Open on `v35_srvs.html` →](https://pratkan.github.io/SITMV/v35_srvs.html#sitmv-3d-video-showcase)** · **[Direct MP4 (2.1 MB) ↗](https://pratkan.github.io/SITMV/assets/sitmv_forearm_3d_validation.mp4)**
<!-- SITMV_3D_VIDEO_README_END -->

| Tier & Gate | Engine | Locked Quantitative Results | Plot |
| :--- | :--- | :--- | :--- |
| **Tier 1 (`DVPR-09B`)** 3D EM | OpenEMS v0.37.0 FDTD (`331,840` cells, `866.5 MHz`) | `κ_norm = 1.76`, deep⊥surface `59.92°`, `0 dBm` 1g SAR `0.02066 W/kg` (`77.5×` below FCC), `+21.61 dB` blind FDTD suppression | [PNG](verification/results/dvpr_09b_srvs_jacobian.png) |
| **Tier 2 (`DVPR-10`)** Mixed-Signal | Python + KiCad 9 `ngspice.dll` (`1,000`-trial MC, `15–45 °C`) | `ngspice` AAF parity `1.528 µV` (`0.004 µV` steady); `1 kHz` chop `0.00%` vs `95.00%` (`10 Hz` SRVS); `0.239°` RMS (`360°`, `0/1000` clips) vs `75.059°` (`AD8302`) | [PNG](verification/results/dvpr_10_srvs_vs_scalar.png) |
| **Tier 3 (`DVPR-11`)** Closed-Loop | Chained EKF + Red-Zone Sweep (`20%` curvature mismatch) | Deep RMSE `0.277%` (`r = 0.9877`), `+37.77 dB` vs `AD8302`, `+24.17 dB` vs 1-port `S31`, Gap `2.8 µm`, Sweat `4.1%`, Green limit `±0.75 mm` (`57.9 µs/frame`) | [PNG](verification/results/dvpr_11_closed_loop_inversion.png) |


### Visual Proof Gallery (`v3.5-SRVS` Chained 3-Tier Verification)

**Tier 1 (`DVPR-09B`) — 3-Port OpenEMS FDTD Jacobian & Blind Nonlinear Separability (`866.5 MHz`)**
![DVPR-09B 3-Port OpenEMS Jacobian](site/assets/dvpr_09b_srvs_jacobian.png)

**Tier 2 (`DVPR-10`) — KiCad 9 `ngspice.dll` Loaded-AAF Parity, `sinc3` Flushing & 1,000-Trial MC (`15–45 °C`)**
![DVPR-10 Mixed-Signal SRVS vs Scalar](site/assets/dvpr_10_srvs_vs_scalar.png)

**Tier 3 (`DVPR-11`) — Closed-Loop 2nd-Order EKF Inversion & Red-Zone Failure Boundaries (`20%` Mismatch)**
![DVPR-11 Closed-Loop EKF and Red-Zone Failure Map](site/assets/dvpr_11_closed_loop_inversion.png)

**Reproduce locally:** `python verification/sim_dvpr10_srvs_vs_scalar.py` → `sim_dvpr09b_srvs_jacobian.py` → `sim_dvpr11_closed_loop_inversion.py`.

**Scope boundaries:** `v3.5-SRVS` is pre-schematic (generic zero-IF I/Q class requiring 25 °C factory ellipse cal; final SKUs deferred to Core PCB freeze). Tier 3's `gap²` term comes directly from Tier 1 FDTD, while far-excursion `gap³` and `sweat × gap` terms are modeled perturbations pending NanoVNA phantom anchoring; `57.9 µs/frame` is x64 NumPy (~`100–300 µs` estimated in C on Cortex-M4F/ESP32-S3).
