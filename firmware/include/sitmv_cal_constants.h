/* Auto-generated from attested SITMV v1.3.0 Digital Twin
 * Cosign/Rekor Manifest SHA-256: 067c24814c342d81e0c55acc.. (Rekor logIndex=4337890705)
 * CAD SHA-256: SITMV.kicad_sch=22cec96d9e744863.. | SITMV.kicad_pcb=b401bd44062a0cc3..
 * Mutation Kill Matrix: 12/12 (100.0%)
 * Do not edit manually; regenerate via scripts/audit_release_and_gen_fw_cal.py
 */
#ifndef SITMV_CAL_CONSTANTS_H
#define SITMV_CAL_CONSTANTS_H

#define SITMV_HW_RELEASE_TAG          "v1.3.0"
#define SITMV_REKOR_LOG_INDEX         4337890705ULL
#define SITMV_REKOR_INTEGRATED_TIME   1796937368ULL
#define SITMV_SCH_SHA256_PREFIX       "22cec96d9e744863"
#define SITMV_PCB_SHA256_PREFIX       "b401bd44062a0cc3"

/* Analog Front-End & Anti-Aliasing Filter Bounds (U2 + RC AAF) */
#define SITMV_AAF_VCM_NOMINAL_MV      1650.0f
#define SITMV_AAF_VCM_TOLERANCE_MV    35.0f
#define SITMV_AAF_FC_3DB_MHZ          1.5870f
#define SITMV_AAF_CMRR_DC_DB          78.92f
#define SITMV_POST_MAX_DC_OFFSET_UV   50.0f

/* Power Delivery Network (+3V3_DIG DC-Biased 36.15 uF MLCC Bounds) */
#define SITMV_PDN_NOMINAL_MV          3300.0f
#define SITMV_PDN_MAX_DROOP_MV        28.76f
#define SITMV_PDN_BROWN_OUT_LIMIT_MV  3150.0f

/* Sub-GHz SI4463 RF Matching & Regulatory TX Power Caps */
#define SITMV_RF_Z0_MICROSTRIP_OHM    53.76f
#define SITMV_RF_US_ISM_FREQ_MHZ      915.0f
#define SITMV_RF_US_FCC_MARGIN_DB     25.05f
#define SITMV_RF_US_MAX_TX_DBM        20.0f
#define SITMV_RF_EU_ISM_FREQ_MHZ      866.5f
#define SITMV_RF_EU_ETSI_MAX_TX_DBM   5.5f

#endif /* SITMV_CAL_CONSTANTS_H */
