# SITMV (OMNINODE-V2) Engineering Change Order: v2.0 to v2.1-eco

- **Board / Revision:** SITMV (OMNINODE-V2) `v2.1-eco`
- **PCB SHA-256 (`SITMV.kicad_pcb`):** `e73ee446b47e0e02cf345e183047b086b882b2e14e36394238bc77e7ea80f65c`
- **DVPR Run ID:** `dvpr_e73ee446b4_d96c8d`
- **DVPR Bundle:** `data/dvpr_bundle_dvpr_e73ee446b4_d96c8d.json` (`sitmv.hardware_dvpr_bundle.v1`)
- **Merkle Root:** `2cf11b1a6a31eeed7e46ea67c81fd4a0728ecdddcb07e27dbd044daae12afe8a`
- **Attestation:** `Ed25519 VC Sig: VERIFIED` | Policy Gate: `ALLOW` | Final Verdict: `PASS` (`5/5` gates, `11` audited events)

---

## 1. Summary of Hardware & BOM Changes (v2.0 -> v2.1-eco)

1. **AD8302 Phase/Gain Detector (`U11`, `AD8302ARUZ`, 14-TSSOP):**
   - Added `U11` with datasheet measurement-mode straps (pins 1/7 `COMM` to GND, pin 4 `VPOS` on `+3V3_ANA` with 100 nF within 3.5 mm, pins 2/6 `INPA`/`INPB` with 52.3 Ohm shunts + 1 nF AC coupling caps, pins 9+10 shorted, pins 12+13 shorted).
   - Expanded board outline north to `90.00 x 60.00 mm` (Option A) with 0 courtyard overlaps and GND-via fencing along `AD8302_INPA`/`INPB`.
   - Generated `FDA_REF_0V9` from `U11` pin 11 (`VREF = 1.8 V`) via 2x 10 kOhm (1%) divider into `R10`; replaced `C1` (100 pF) with `0R` to DC-couple `VPHS` into `U2`.
2. **Sub-GHz Si4463 TX/RX Match & Harmonic Filter — T5 Network (BOM #2):**
   - Upgraded to 7-element T5 harmonic-trap match synced across schematic, PCB, `ngspice`, and 3D OpenEMS:
     - `L1 = 5.1 nH`, `C5 = 3.6 pF`, `L6 = 1.8 nH` (shunt H2 trap), `L7 = 5.6 nH`, `C51 = 6.2 pF`, `L8 = 6.2 nH`, `C4 = 3.6 pF`.
   - Pulled all remaining inner-layer RF trace segments onto `F.Cu` (`INNER_RF_SEGS = 0`, `INNER_RF_TOTAL_MM = 0.000`).
3. **Bias Chokes, AAF, PDN & Return Continuity:**
   - Upgraded `L2`/`L3` from 0402 to 0603 (`LQW18AN82NG8ZD`, 82 nH +/-2%, 550 mA DC, 0.5 Ohm max DCR, 2.23 GHz SRF).
   - Updated differential AAF to `R1 = R2 = 1 kOhm (1%)`, `C2 = 15 nF NP0` (`fc = 5.00 kHz`, `-80.23 dB` at 100 MHz).
   - Relocated failing decoupling capacitors (`C35`, `C21`, `C22`) so all 17 audited pins sit at `<= 3.43 mm` (limit `<= 3.50 mm`).
   - Widened `+3V3_DIG` across all 4 layers (`w_eff`: `0.3097 -> 0.5154 mm`, `r_trace`: `81.8 -> 49.1 mOhm`) and expanded GND stitching to `55` total GND vias (`28` within `3.0 mm` of RF segments).
   - Preserved all 5 keepout zones (`Z0`, `Z1`, `Z3`, `Z4`, `Z5`), refilled copper zones with 0 starved thermals, and retained `J1`/`J2`/`J3` DNP.

---

## 2. 3D Full-Wave EM Sign-Off (`openEMS v0.37.0`)

- **Model & Mesh:** 2D-planar lumped elements at `z_top_cu` (`z = 0.2104 mm`) with pad- and trace-edge preservation (`0` grid-starved `F.Cu` primitives; dual `L6.2` GND return vias resolved across 3 Y-lines each; `161 x 105 x 43` grid, `min step = 0.0701 mm`).
- **Convergence:** `EndCriteria = 1e-6` reached on both ports:
  - Port 1: `-61.50 dB` at `56,520` timesteps (`2044.45 s`)
  - Port 2: `-60.29 dB` at `55,421` timesteps (`1200.92 s`)
- **Axioms (`verification/results/em_3d_sparameters.s2p`, 400–5200 MHz, 961 pts):**
  - Passivity: `max_singular_val = 0.99895` (`max(|S11|^2 + |S21|^2) = 0.9979`, PASS)
  - Reciprocity: `0.0094 dB` across `865–928 MHz` (gate `<= 0.10 dB`); full-band linear `max|S21 - S12| = 0.003589` across `400–5200 MHz` (gate `<= 0.01`)

| Band | Freq (MHz) | Worst S11 (38 - 22j Ohm) | S11 (50 Ohm) | S21 / Rejection |
|---|---|---|---|---|
| **EU ISM** | 865–870 | `-15.45 dB` (VSWR 1.41) | `-19.21 dB` | `-0.50` to `-0.48 dB` |
| **US ISM** | 902–928 | `-17.46 dB` (`-17.95 dB` @ 915 MHz, VSWR 1.29) | `-13.52 dB` | `-0.65` to `-0.60 dB` (`IL@915 = 0.627 dB`) |
| **H2_EU** | 1730–1740 | `-0.11 dB` | `-0.11 dB` | `-39.41` to `-39.19 dB` |
| **H2_US** | 1804–1856 | `-0.08 dB` | `-0.08 dB` | `-40.18` to `-39.15 dB` |
| **H3_EU** | 2595–2610 | `-0.02 dB` | `-0.02 dB` | `-53.14` to `-52.58 dB` |
| **H3_US** | 2706–2784 | `-0.01 dB` | `-0.01 dB` | `-57.07` to `-54.61 dB` |
| **H4** | 3460–3712 | `-0.01 dB` | `-0.01 dB` | `-71.19` to `-66.43 dB` |
| **H5** | 4325–4640 | `-0.01 dB` | `-0.01 dB` | `-104.69` to `-71.52 dB` |

*Trap note:* The physical `C5.2–L6.1` stub and dual-via GND return add `~1.27 nH` of real PCB inductance, placing the `-57.18 dB` series-trap null at `1515.0 MHz` while maintaining a flat `-39.2 dB` shelf across both EU and US H2.

---

## 3. PA Harmonic & SOA Sign-Off (`ngspice`, 7 Cases)

All 7 nominal and worst-case PA cases (`865.0`, `866.5`, `870.0`, `902.0`, `915.0`, `928.0 MHz`, and `wcH2@865`) passed:

- **Worst-case `wcH2@865`:** `Pf0 = 18.7 dBm`, `H2 = -67.4 dBm`, `H3 = -83.3 dBm`, `EU14 margin = +23.4 dB`, `EU20 margin = +17.4 dB`, `FCC 15.205 margin = +22.1 dB`, `Vpk = 7.69 V`.
- **Nominal sweep (`865–928 MHz`):** `Pf0 = 18.0–18.5 dBm`, `H2 = -68.0 to -75.2 dBm`, `H3 = -84.7 to -95.4 dBm`, `H4 = -103.8 to -109.9 dBm`, `H5 = -100.0 to -106.5 dBm`, `Vpk = 7.36–7.59 V`.

---

## 4. Verification Tooling Fixes Applied in v2.1-eco

- **`verification/sim_em_3d_openems.py`:** Transitioned to 2D-planar lumped elements at `z_top_cu`; protected transverse edges of axis-aligned RF/GND traces and sub-`0.015 mm` skewed traces (`L6.2` GND returns) from `_snap()` grid starvation; updated `reciprocity_max_err_db` to evaluate across the `865–928 MHz` passband (`<= 0.10 dB`) paired with full-band complex linear reciprocity `reciprocity_full_band_max_lin <= 0.01` (`400–5200 MHz`).
- **`verification/hardware_dvpr.py`:** Added enforcement of `reciprocity_full_band_max_lin <= 0.01` alongside `reciprocity_max_err_db <= 0.10 dB`.

---

## 5. Hardware Gate Sign-Off Summary

- **KiCad 9 ERC / DRC:** `0` ERC violations, `0` DRC violations, `0` unconnected items.
- **`verify_design.py`:** `4/4 PASS` (GND vias, AAF, ESP32 PDN, Decoupling loops).
- **`run_hardware_dvpr.py`:** `5/5 PASS`, Policy Gate `ALLOW`, Virtual Bring-Up Dossier stamped (`docs/index.html`).