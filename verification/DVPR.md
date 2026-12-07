# SITMV (OMNINODE-V2) Design Verification Plan & Report (DVPR)

## 1. Stackup Contract (JLCPCB 4-Layer JLC04161H-7628, 1.6 mm Nominal)
| Layer | Role | Copper | Dielectric Below | Nominal $\varepsilon_r$ | Monte Carlo Corner |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `F.Cu` | RF Microstrip & Components | $35\ \mu\text{m}$ (1 oz) | $0.2104\text{ mm}$ (7628) | $4.40$ | $4.10 \text{ to } 4.70$ |
| `In1.Cu` | Solid Ground Reference (`GND`) | $17.5\ \mu\text{m}$ (0.5 oz) | $1.065\text{ mm}$ Core | $4.60$ | $4.30 \text{ to } 4.90$ |
| `In2.Cu` | Split Power Planes (`+5V_ANA`, `+3V3_*`) | $17.5\ \mu\text{m}$ (0.5 oz) | $0.2104\text{ mm}$ (7628) | $4.40$ | $4.10 \text{ to } 4.70$ |
| `B.Cu` | Low-Speed Control & Ground Return | $35\ \mu\text{m}$ (1 oz) | Solder Mask ($20\ \mu\text{m}$) | $3.50$ | $3.30 \text{ to } 3.80$ |

## 2. Quantitative Pass/Fail Thresholds
| Req ID | Subsystem | Metric | Pass Criterion | Verification Engine |
| :--- | :--- | :--- | :--- | :--- |
| `REQ-RF-01` | `J1 -> U3` (`RF_IN`) | Return Loss $S_{11}$ ($10\text{ MHz}–1\text{ GHz}$) | `<= -15.0 dB` | `openEMS` 3D FDTD |
| `REQ-RF-02` | `J1 -> U3` (`RF_IN`) | Launch TDR Impedance $Z(x)$ | `50.0 +/- 5.0 Ohm` | `scikit-rf` Step TDR |
| `REQ-RF-03` | `J3 <-> U4` (`SUBG_RF`) | Pi-Match $S_{11}$ ($865–868\text{ MHz}$ IN/EU & $902–928\text{ MHz}$ US) | `<= -14.0 dB` ($\ge 95\%$ MC yield) | `openEMS` + 100-run MC |
| `REQ-RF-04` | `J3 <-> U4` (`SUBG_RF`) | 2nd Harmonic Rejection ($1.73–1.86\text{ GHz}$) | `<= -12.0 dB` | Cascaded ABCD / Touchstone |
| `REQ-AFE-01` | `U2 -> U1` Differential AAF | $-3\text{ dB}$ Cutoff ($R=49.9\ \Omega, C=1\text{ nF}$) | `1.59 +/- 0.12 MHz` | `ngspice` AC Sweep |
| `REQ-PWR-01` | `U9 -> U5` (`+3V3_DIG`) | $380\text{ mA}$ ESP32-S3 TX Burst Droop | `<= 60.0 mV` | `ngspice` Transient |
| `REQ-PHY-01` | All ICs (`U1–U9`) | Decoupling Loop Distance | `<= 3.5 mm` | `verify_design.py` |
| `REQ-PHY-02` | RF Paths & `U5` Keepout | Via Fence Pitch & Antenna Keepout | `<= 5.0 mm` pitch, `0` copper intrusions | `verify_design.py` |