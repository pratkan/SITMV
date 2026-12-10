/* SITMV Hardware-Locked Power-On Self-Test (POST) Interface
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
