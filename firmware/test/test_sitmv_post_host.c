/* Host Unit & Fault-Injection Test for SITMV POST Firmware Module */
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
