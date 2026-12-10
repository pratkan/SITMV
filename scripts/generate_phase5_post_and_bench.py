#!/usr/bin/env python3
"""
Phase 5: Generate ESP32-S3 Power-On Self-Test (POST) C11 Firmware Module,
Host Adversarial Fault-Injection Test, and Bench Bring-Up Acceptance Sheet.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

GIT = r"C:\Program Files\Git\cmd\git.exe"

POST_H = r"""/* SITMV Hardware-Locked Power-On Self-Test (POST) Interface
 * Binds ESP32-S3 boot diagnostics to attested digital-twin invariants.
 */
#ifndef SITMV_POST_H
#define SITMV_POST_H

#include <stdbool.h>
#include <stdint.h>
#include "sitmv_cal_constants.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    SITMV_REGION_US_915_MHZ = 0,
    SITMV_REGION_EU_866P5_MHZ = 1
} sitmv_region_t;

typedef enum {
    SITMV_POST_OK              = 0x00u,
    SITMV_POST_ERR_PDN_BROWNOUT = 0x01u,
    SITMV_POST_ERR_PDN_DROOP    = 0x02u,
    SITMV_POST_ERR_AAF_VCM      = 0x04u,
    SITMV_POST_ERR_RFI_OFFSET   = 0x08u
} sitmv_post_status_t;

typedef struct {
    float vdd_3v3_idle_mv;
    float vdd_3v3_burst_min_mv;
    float aaf_vcm_mv;
    float adc_offset_idle_uv;
    float adc_offset_rf_burst_uv;
} sitmv_post_telemetry_t;

uint32_t sitmv_post_evaluate(const sitmv_post_telemetry_t *meas);
float sitmv_post_clamp_tx_power_dbm(sitmv_region_t region, float requested_dbm);
void sitmv_post_format_banner(char *buf, uint32_t buf_len, uint32_t status_mask);

#ifdef __cplusplus
}
#endif

#endif /* SITMV_POST_H */
"""

POST_C = r"""/* SITMV Hardware-Locked Power-On Self-Test (POST) Implementation */
#include "sitmv_post.h"
#include <math.h>
#include <stdio.h>

uint32_t sitmv_post_evaluate(const sitmv_post_telemetry_t *meas)
{
    if (meas == NULL) {
        return (uint32_t)(SITMV_POST_ERR_PDN_BROWNOUT |
                          SITMV_POST_ERR_PDN_DROOP |
                          SITMV_POST_ERR_AAF_VCM |
                          SITMV_POST_ERR_RFI_OFFSET);
    }

    uint32_t flags = (uint32_t)SITMV_POST_OK;

    /* 1. +3V3_DIG rail brown-out & Rogue-Wave dynamic droop check */
    if (meas->vdd_3v3_idle_mv < SITMV_PDN_BROWN_OUT_LIMIT_MV ||
        meas->vdd_3v3_burst_min_mv < SITMV_PDN_BROWN_OUT_LIMIT_MV) {
        flags |= (uint32_t)SITMV_POST_ERR_PDN_BROWNOUT;
    }
    const float droop_mv = meas->vdd_3v3_idle_mv - meas->vdd_3v3_burst_min_mv;
    if (droop_mv > SITMV_PDN_MAX_DROOP_MV || droop_mv < 0.0f) {
        flags |= (uint32_t)SITMV_POST_ERR_PDN_DROOP;
    }

    /* 2. Mid-rail VCM symmetry check (protects even-order ESD cancellation) */
    if (fabsf(meas->aaf_vcm_mv - SITMV_AAF_VCM_NOMINAL_MV) > SITMV_AAF_VCM_TOLERANCE_MV) {
        flags |= (uint32_t)SITMV_POST_ERR_AAF_VCM;
    }

    /* 3. Cross-domain +20 dBm Sub-GHz -> AAF RFI rectification offset check */
    const float rfi_shift_uv = fabsf(meas->adc_offset_rf_burst_uv - meas->adc_offset_idle_uv);
    if (rfi_shift_uv > SITMV_POST_MAX_DC_OFFSET_UV) {
        flags |= (uint32_t)SITMV_POST_ERR_RFI_OFFSET;
    }

    return flags;
}

float sitmv_post_clamp_tx_power_dbm(sitmv_region_t region, float requested_dbm)
{
    const float cap_dbm = (region == SITMV_REGION_EU_866P5_MHZ)
                              ? SITMV_RF_EU_ETSI_MAX_TX_DBM
                              : SITMV_RF_US_MAX_TX_DBM;
    if (requested_dbm > cap_dbm) {
        return cap_dbm;
    }
    if (requested_dbm < -10.0f) {
        return -10.0f;
    }
    return requested_dbm;
}

void sitmv_post_format_banner(char *buf, uint32_t buf_len, uint32_t status_mask)
{
    if (buf == NULL || buf_len == 0u) {
        return;
    }
    (void)snprintf(
        buf,
        (size_t)buf_len,
        "[SITMV POST] release=%s rekor=%llu sch=%s pcb=%s status=0x%02X (%s)",
        SITMV_HW_RELEASE_TAG,
        (unsigned long long)SITMV_REKOR_LOG_INDEX,
        SITMV_SCH_SHA256_PREFIX,
        SITMV_PCB_SHA256_PREFIX,
        (unsigned int)status_mask,
        (status_mask == (uint32_t)SITMV_POST_OK) ? "PASS" : "FAULT_LOCKOUT");
}
"""

TEST_C = r"""/* Host Unit & Fault-Injection Test for SITMV POST Firmware Module */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "sitmv_post.h"

int main(void)
{
    /* 1. Nominal digital-twin telemetry must pass cleanly */
    sitmv_post_telemetry_t nom = {
        .vdd_3v3_idle_mv = 3298.9f,
        .vdd_3v3_burst_min_mv = 3270.2f,
        .aaf_vcm_mv = 1650.0f,
        .adc_offset_idle_uv = 4.2f,
        .adc_offset_rf_burst_uv = 4.2f
    };
    uint32_t st = sitmv_post_evaluate(&nom);
    assert(st == (uint32_t)SITMV_POST_OK);

    char banner[192];
    sitmv_post_format_banner(banner, (uint32_t)sizeof(banner), st);
    printf("%s\n", banner);
    assert(strstr(banner, "v1.3.0") != NULL);
    assert(strstr(banner, "4337890705") != NULL);

    /* 2. Injected PDN droop mutant (> 28.76 mV) must trigger fault lockout */
    sitmv_post_telemetry_t bad_pdn = nom;
    bad_pdn.vdd_3v3_burst_min_mv = 3240.0f;
    assert((sitmv_post_evaluate(&bad_pdn) & (uint32_t)SITMV_POST_ERR_PDN_DROOP) != 0u);

    /* 3. Injected VCM asymmetry mutant must trigger AAF VCM fault */
    sitmv_post_telemetry_t bad_vcm = nom;
    bad_vcm.aaf_vcm_mv = 1580.0f;
    assert((sitmv_post_evaluate(&bad_vcm) & (uint32_t)SITMV_POST_ERR_AAF_VCM) != 0u);

    /* 4. Injected RFI rectification offset (> 50 uV) must trigger RFI fault */
    sitmv_post_telemetry_t bad_rfi = nom;
    bad_rfi.adc_offset_rf_burst_uv = 68.5f;
    assert((sitmv_post_evaluate(&bad_rfi) & (uint32_t)SITMV_POST_ERR_RFI_OFFSET) != 0u);

    /* 5. Regulatory PA TX power caps (FCC 20.0 dBm vs ETSI 14.0 dBm) */
    assert(fabsf(sitmv_post_clamp_tx_power_dbm(SITMV_REGION_US_915_MHZ, 24.0f) - 20.0f) < 1e-4f);
    assert(fabsf(sitmv_post_clamp_tx_power_dbm(SITMV_REGION_EU_866P5_MHZ, 20.0f) - 14.0f) < 1e-4f);

    printf("[POST UNIT ] 5/5 nominal & fault-injection assertions passed\n");
    return 0;
}
"""

BENCH_MD = r"""# SITMV (OMNINODE-V2) Physical Bench Bring-Up & Acceptance Sheet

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
"""


def parse_cal_constants(header_path: Path) -> dict[str, float | int | str]:
    vals: dict[str, float | int | str] = {}
    for line in header_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^#define\s+(SITMV_\w+)\s+(.+)$", line.strip())
        if not m:
            continue
        k, raw = m.group(1), m.group(2).strip()
        if raw.startswith('"') and raw.endswith('"'):
            vals[k] = raw.strip('"')
        elif raw.endswith("ULL"):
            vals[k] = int(raw[:-3])
        elif raw.endswith("f"):
            vals[k] = float(raw[:-1])
    return vals


def verify_post_logic_python(cal: dict[str, float | int | str]) -> None:
    """Mirror sitmv_post.c in Python to verify exact header bounds even without gcc installed."""
    def eval_post(idle_mv: float, min_mv: float, vcm_mv: float, off_idle: float, off_tx: float) -> int:
        flags = 0
        if idle_mv < cal["SITMV_PDN_BROWN_OUT_LIMIT_MV"] or min_mv < cal["SITMV_PDN_BROWN_OUT_LIMIT_MV"]:
            flags |= 0x01
        droop = idle_mv - min_mv
        if droop > cal["SITMV_PDN_MAX_DROOP_MV"] or droop < 0.0:
            flags |= 0x02
        if abs(vcm_mv - cal["SITMV_AAF_VCM_NOMINAL_MV"]) > cal["SITMV_AAF_VCM_TOLERANCE_MV"]:
            flags |= 0x04
        if abs(off_tx - off_idle) > cal["SITMV_POST_MAX_DC_OFFSET_UV"]:
            flags |= 0x08
        return flags

    assert eval_post(3298.9, 3270.2, 1650.0, 4.2, 4.2) == 0x00
    assert (eval_post(3298.9, 3240.0, 1650.0, 4.2, 4.2) & 0x02) != 0
    assert (eval_post(3298.9, 3270.2, 1580.0, 4.2, 4.2) & 0x04) != 0
    assert (eval_post(3298.9, 3270.2, 1650.0, 4.2, 68.5) & 0x08) != 0
    assert cal["SITMV_REKOR_LOG_INDEX"] == 4337890705
    print("[POST CHECK] Header constants & 4/4 Python invariant checks passed")


def main() -> None:
    files = {
        Path("firmware/include/sitmv_post.h"): POST_H,
        Path("firmware/src/sitmv_post.c"): POST_C,
        Path("firmware/test/test_sitmv_post_host.c"): TEST_C,
        Path("docs/BENCH_BRINGUP_ACCEPTANCE_SHEET.md"): BENCH_MD,
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        print(f"[GENERATED ] {path.as_posix()} ({len(content)} bytes)")

    cal = parse_cal_constants(Path("firmware/include/sitmv_cal_constants.h"))
    verify_post_logic_python(cal)

    gcc = shutil.which("gcc") or shutil.which("clang")
    if gcc:
        exe = Path("firmware/test/test_sitmv_post_host.exe")
        subprocess.run(
            [gcc, "-std=c11", "-Wall", "-Wextra", "-Ifirmware/include", "firmware/src/sitmv_post.c", "firmware/test/test_sitmv_post_host.c", "-lm", "-o", str(exe)],
            check=True,
        )
        subprocess.run([str(exe)], check=True)
        exe.unlink(missing_ok=True)
    else:
        print("[C COMPILER] No host gcc/clang on PATH; C11 sources ready for ESP-IDF / PlatformIO")

    to_add = [
        "scripts/generate_phase5_post_and_bench.py",
        "firmware/include/sitmv_post.h",
        "firmware/src/sitmv_post.c",
        "firmware/test/test_sitmv_post_host.c",
        "docs/BENCH_BRINGUP_ACCEPTANCE_SHEET.md",
    ]
    subprocess.run([GIT, "add", *to_add], check=True)
    if subprocess.run([GIT, "diff", "--cached", "--quiet"]).returncode != 0:
        subprocess.run(
            [GIT, "commit", "-m", "Phase 5: add ESP32-S3 POST firmware module, fault tests, and bench bring-up sheet"],
            check=True,
        )
        subprocess.run([GIT, "push", "origin", "main"], check=True)
    subprocess.run([GIT, "status", "-s"], check=True)


if __name__ == "__main__":
    main()