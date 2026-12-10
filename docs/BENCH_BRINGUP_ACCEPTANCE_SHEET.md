# SITMV (OMNINODE-V2) Physical Bench Bring-Up & Acceptance Sheet

* **Attested Hardware Release:** `v1.3.0` (`https://github.com/pratkan/SITMV/releases/tag/v1.3.0`)
* **Rekor Transparency Log:** `logIndex = 4337890705` (`integratedTime = 1796937368`)
* **CAD SHA-256 Prefixes:** `SITMV.kicad_sch = 22cec96d9e744863` | `SITMV.kicad_pcb = b401bd44062a0cc3`
* **Stackup Lock:** JLCPCB 4-Layer JLC3313 (`F.Cu / In1.Cu GND / In2.Cu Split Power / B.Cu`, `0.2104 mm` prepreg, $\varepsilon_r = 4.6$)

---

## Stage 1: Bare-Board & SMT Optical / Cold-Resistance Inspection (Unpowered)

| Check ID | Inspection Point | Instrument | Digital-Twin Target | Acceptance Window | Measured | Pass |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: |
| **B01** | `0402` RF Pi-match (`C4`, `L1`, `C5`) solder fillets | Stereo Microscope | `0.0%` meniscus torque asymmetry | Zero tombstoning / skewed fillets | ______ | `[ ]` |
| **B02** | `SUBG_RF` via fence & U.FL / SMA launch | Visual / Continuity | `48` stitching vias along `11.14 mm` zone | `< 0.2 Ω` GND-to-shield continuity | ______ | `[ ]` |
| **B03** | `+3V3_DIG` to `GND` cold resistance | DMM ($\Omega$) | No dead short across `36.15 µF` MLCC bank | `> 1.5 kΩ` after cap charge | ______ | `[ ]` |
| **B04** | `+3V3_ANA` to `GND` cold resistance | DMM ($\Omega$) | Isolated analog LDO domain | `> 2.0 kΩ` after cap charge | ______ | `[ ]` |

---

## Stage 2: Power Delivery Network (PDN) & Analog Front-End Bring-Up

| Check ID | Test Point / Rail | Instrument | Attested Twin Value | Acceptance Window | Measured | Pass |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: |
| **P01** | `+3V3_DIG` static rail (`TP_3V3D`) | 4.5-Digit DMM | `3298.9 mV` | `3265 mV – 3335 mV` | ______ | `[ ]` |
| **P02** | `+3V3_ANA` static rail (`TP_3V3A`) | 4.5-Digit DMM | `3300.0 mV` | `3275 mV – 3325 mV` | ______ | `[ ]` |
| **P03** | `VCM` mid-rail bias (`TP_VCM`) | 4.5-Digit DMM | `1650.0 mV` | `1615 mV – 1685 mV` (`±35 mV`) | ______ | `[ ]` |
| **P04** | `+3V3_DIG` transient droop during ESP32-S3 + TX burst | Oscilloscope (AC, 20 MHz BW) | `28.76 mV` max droop | `< 45.0 mV` (`Vmin > 3.15 V`) | ______ | `[ ]` |
| **P05** | Differential AAF `-3 dB` cutoff & DC CMRR | Function Gen + Scope | `fc = 1.587 MHz`, `CMRR = 78.92 dB` | `1.47 – 1.71 MHz`, `> 70 dB` | ______ | `[ ]` |

---

## Stage 3: Sub-GHz VNA Match, Conducted Harmonics & POST Firmware Lock

| Check ID | Measurement | Instrument | Attested Twin Value | Acceptance Window | Measured | Pass |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: |
| **R01** | Microstrip feed $Z_0$ / Port return loss (`866.5 MHz`) | Calibrated NanoVNA-H4 / VNA | `S11 = -13.42 dB` (`Z0 = 53.76 Ω`) | `S11 <= -10.0 dB` (`VSWR < 1.92`) | ______ | `[ ]` |
| **R02** | Port return loss (`915.0 MHz` US ISM) | Calibrated NanoVNA-H4 / VNA | `S11 = -13.42 dB` | `S11 <= -10.0 dB` (`VSWR < 1.92`) | ______ | `[ ]` |
| **R03** | Conducted `2f0` / `3f0` harmonic suppression (`+20 dBm`) | Spectrum Analyzer + `30 dB` atten | `H2/H3` margin `+21.50 / +25.05 dB` | `>= +15.0 dB` FCC 15.247 margin | ______ | `[ ]` |
| **R04** | Cross-domain RF-to-AAF rectified DC offset (`+20 dBm` TX) | ESP32-S3 ADC / DMM | `0.000 µV` shift | `< 50.0 µV` (`SITMV_POST_OK`) | ______ | `[ ]` |
| **F01** | ESP32-S3 UART boot banner | USB-UART (`115200 bps`) | `rekor=4337890705 status=0x00 (PASS)` | `status=0x00 (PASS)` | ______ | `[ ]` |
