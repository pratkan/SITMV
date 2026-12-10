/* SITMV Hardware-Locked Power-On Self-Test (POST) Implementation */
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
