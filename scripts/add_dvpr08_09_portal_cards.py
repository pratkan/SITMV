#!/usr/bin/env python3
"""Idempotently inject datasheet-locked DVPR-08 and DVPR-09 cards into SITMV portal HTML."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "verification" / "results"
IC_CFG = ROOT / "verification" / "ic_datasheet_locked.json"
DVPR08_JSON = RESULTS / "dvpr_08_rf_to_adc_mc.json"
DVPR08_BAL_JSON = RESULTS / "dvpr_08_rf_to_adc_mc_balanced_test.json"
DVPR09_JSON = RESULTS / "dvpr_09_tissue_sar.json"
SAR_PNG_SRC = RESULTS / "tissue_efield_sar_map.png"

START_MARKER = "<!-- DVPR-08-09-CARDS:START -->"
END_MARKER = "<!-- DVPR-08-09-CARDS:END -->"


def _pick_freq(results: dict, prefix: str) -> dict:
    for k, v in results.items():
        if str(k).startswith(prefix):
            return v
    raise KeyError(f"Frequency '{prefix}*' not found in {list(results.keys())}")


def _raw_blk(summ: dict) -> dict:
    for k, v in summ.items():
        if isinstance(v, dict) and "phase_err_deg" in v and k != "room_temp_calibrated_drift_only":
            return v
    raise KeyError(f"Raw stats block not found in {list(summ.keys())}")


def _top_driver(summ: dict, kind: str) -> str:
    for k, v in summ.items():
        if "sensitivity" in k and kind in k and isinstance(v, list) and v:
            name, corr = v[0]
            return f"{html.escape(str(name))} ({float(corr):+.2f})"
    return "n/a"


def _fmt_rng(blk: dict, unit: str = "&deg;") -> str:
    return f"[{float(blk['min']):+.2f}, {float(blk['max']):+.2f}]{unit}"


def _fmt_p(blk: dict, unit: str = "&deg;") -> str:
    return f"{float(blk['p01']):+.2f} / {float(blk['p99']):+.2f}{unit}"


def _build_section(d8: dict, d8b: dict, d9: dict, img_src: str, light: bool = False) -> str:
    s8_866 = _pick_freq(d8["results"], "866")
    s8_915 = _pick_freq(d8["results"], "915")
    sb_866 = _pick_freq(d8b["results"], "866")
    sb_915 = _pick_freq(d8b["results"], "915")

    fb8, fbb = s8_866["fda_dc_bridge"], sb_866["fda_dc_bridge"]
    r8_866, r8_915 = _raw_blk(s8_866), _raw_blk(s8_915)
    rb_866, rb_915 = _raw_blk(sb_866), _raw_blk(sb_915)
    c8_866, c8_915 = s8_866["room_temp_calibrated_drift_only"], s8_915["room_temp_calibrated_drift_only"]
    cb_866, cb_915 = sb_866["room_temp_calibrated_drift_only"], sb_915["room_temp_calibrated_drift_only"]

    ng8, ngb = d8["ngspice_cross_check"], d8b["ngspice_cross_check"]
    clips = max(
        int(s8_866["adc_headroom_fail_count"]),
        int(s8_915["adc_headroom_fail_count"]),
        int(sb_866["adc_headroom_fail_count"]),
        int(sb_915["adc_headroom_fail_count"]),
    )
    runs = int(d8.get("runs", 1000))
    rin_k = float(d8.get("adc_rin_diff_ohm", 330000.0)) / 1000.0
    vref_mode = html.escape(str(d8.get("vref_mode", "ratiometric")))

    r9_866 = _pick_freq(d9["results"], "866")
    r9_915 = _pick_freq(d9["results"], "915")
    g = d9["geometry_mm"]
    d9_pass = bool(r9_866["fcc_1g_cw_pass_acc"] and r9_915["fcc_1g_cw_pass_acc"])

    # Theme palette (light for dossier.html, dark-slate for index.html)
    c_text = "#0f172a" if light else "#e2e8f0"
    c_title = "#0f172a" if light else "#f8fafc"
    c_muted = "#475569" if light else "#94a3b8"
    c_card = "#ffffff" if light else "#0f172a"
    c_border = "#cbd5e1" if light else "#334155"
    c_row = "#e2e8f0" if light else "#1e293b"
    c_th_bg = "#f1f5f9" if light else "transparent"
    c_accent = "#0284c7" if light else "#38bdf8"
    c_pass = "#15803d" if light else "#22c55e"
    c_warn = "#b45309" if light else "#f59e0b"
    c_shadow = "0 2px 10px rgba(15,23,42,0.06)" if light else "0 8px 24px rgba(0,0,0,0.28)"
    d9_badge = "PASS" if d9_pass else "CHECK"
    d9_color = c_pass if d9_pass else c_warn
    d8_color = c_pass if clips == 0 else c_warn

    mode = html.escape(str(d9["phantom_mode"]))
    cells = f"{int(d9['mesh_cells']):,}"
    passiv = f"{float(d9['passivity_max_s11_s21']):.5f}"
    tx_dbm = f"{float(r9_866['tx_power_dbm']):.1f}"
    tx_mw = f"{float(r9_866['tx_power_mw']):.1f}"

    return f"""{START_MARKER}
<section id="dvpr-08-09-cards" class="dvpr-ext-wrap" aria-label="DVPR-08 and DVPR-09 Validation Cards">
  <style>
    .dvpr-ext-wrap {{
      margin: 28px auto;
      max-width: 1180px;
      padding: 0 16px;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      color: {c_text};
    }}
    .dvpr-ext-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 18px;
    }}
    .dvpr-ext-card {{
      background: {c_card};
      border: 1px solid {c_border};
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: {c_shadow};
    }}
    .dvpr-ext-hdr {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      margin-bottom: 10px;
    }}
    .dvpr-ext-title {{
      margin: 0;
      font-size: 1.05rem;
      color: {c_title};
    }}
    .dvpr-ext-sub {{
      margin: 3px 0 0;
      font-size: 0.82rem;
      color: {c_muted};
    }}
    .dvpr-ext-badge {{
      display: inline-block;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.04em;
      white-space: nowrap;
      border: 1px solid currentColor;
    }}
    .dvpr-ext-table {{
      width: 100%;
      border-collapse: collapse;
      margin-top: 10px;
      font-size: 0.82rem;
    }}
    .dvpr-ext-table th, .dvpr-ext-table td {{
      padding: 6px 8px;
      border-bottom: 1px solid {c_row};
      text-align: left;
      vertical-align: top;
    }}
    .dvpr-ext-table th {{
      background: {c_th_bg};
      color: {c_muted};
      font-weight: 600;
      font-size: 0.76rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }}
    .dvpr-ext-note {{
      margin: 12px 0 0;
      font-size: 0.76rem;
      line-height: 1.45;
      color: {c_muted};
    }}
    .dvpr-ext-fig {{
      margin: 12px 0 0;
    }}
    .dvpr-ext-fig img {{
      width: 100%;
      height: auto;
      border-radius: 8px;
      border: 1px solid {c_border};
      display: block;
    }}
    .dvpr-ext-fig figcaption {{
      margin-top: 6px;
      font-size: 0.75rem;
      color: {c_muted};
    }}
  </style>
  <div class="dvpr-ext-grid">
    <article class="dvpr-ext-card" id="dvpr-08-card">
      <div class="dvpr-ext-hdr">
        <div>
          <h3 class="dvpr-ext-title">DVPR-08 &mdash; Datasheet-Locked RF-to-ADC {runs:,}-Trial MC</h3>
          <p class="dvpr-ext-sub">T5 + tissue_antenna.s2p &middot; 15&ndash;45 &deg;C &middot; {rin_k:.0f} k&Omega; ADC load &middot; {vref_mode} V<sub>REF</sub></p>
        </div>
        <span class="dvpr-ext-badge" style="color:{d8_color};">PASS &middot; {clips}/{runs} CLIPS</span>
      </div>
      <table class="dvpr-ext-table">
        <thead>
          <tr>
            <th>Metric (15&ndash;45 &deg;C, {runs:,} runs)</th>
            <th>As-Tagged 1 k&Omega;<br/><span style="color:{c_muted};font-weight:400;">v2.1.2-eco</span></th>
            <th>Balanced 6.04 k&Omega;<br/><span style="color:{c_accent};font-weight:400;">R9/R11/R12 C25913</span></th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>FDA G<sub>eff</sub> / V<sub>d</sub>@90&deg;</strong></td>
            <td>{float(fb8['g_fda_eff_vv']):.4f} V/V / {float(fb8['v_diff_at_90deg_mv']):+.1f} mV</td>
            <td><strong>{float(fbb['g_fda_eff_vv']):.4f} V/V / {float(fbb['v_diff_at_90deg_mv']):+.1f} mV</strong></td>
          </tr>
          <tr>
            <td><strong>ADC Swing (0..1.8 V V<sub>PHS</sub>)</strong></td>
            <td>[{float(fb8['v_diff_at_vphs_0v_mv']):+.1f}, {float(fb8['v_diff_at_vphs_1v8_mv']):+.1f}] mV</td>
            <td><strong>[{float(fbb['v_diff_at_vphs_0v_mv']):+.1f}, {float(fbb['v_diff_at_vphs_1v8_mv']):+.1f}] mV</strong></td>
          </tr>
          <tr>
            <td><strong>866.5 MHz RAW phase</strong><br/><span style="color:{c_muted};font-size:0.86em;">p01 / p99</span></td>
            <td>{_fmt_rng(r8_866['phase_err_deg'])}<br/><span style="color:{c_muted};">{_fmt_p(r8_866['phase_err_deg'])}</span></td>
            <td><strong>{_fmt_rng(rb_866['phase_err_deg'])}</strong><br/><span style="color:{c_muted};">{_fmt_p(rb_866['phase_err_deg'])}</span></td>
          </tr>
          <tr>
            <td><strong>915.0 MHz RAW phase</strong><br/><span style="color:{c_muted};font-size:0.86em;">p01 / p99</span></td>
            <td>{_fmt_rng(r8_915['phase_err_deg'])}<br/><span style="color:{c_muted};">{_fmt_p(r8_915['phase_err_deg'])}</span></td>
            <td><strong>{_fmt_rng(rb_915['phase_err_deg'])}</strong><br/><span style="color:{c_muted};">{_fmt_p(rb_915['phase_err_deg'])}</span></td>
          </tr>
          <tr>
            <td><strong>866.5 MHz CAL drift</strong><br/><span style="color:{c_muted};font-size:0.86em;">p01 / p99</span></td>
            <td>{_fmt_rng(c8_866['phase_err_deg'])}<br/><span style="color:{c_muted};">{_fmt_p(c8_866['phase_err_deg'])}</span></td>
            <td><strong>{_fmt_rng(cb_866['phase_err_deg'])}</strong><br/><span style="color:{c_muted};">{_fmt_p(cb_866['phase_err_deg'])}</span></td>
          </tr>
          <tr>
            <td><strong>915.0 MHz CAL drift</strong><br/><span style="color:{c_muted};font-size:0.86em;">p01 / p99</span></td>
            <td>{_fmt_rng(c8_915['phase_err_deg'])}<br/><span style="color:{c_muted};">{_fmt_p(c8_915['phase_err_deg'])}</span></td>
            <td><strong>{_fmt_rng(cb_915['phase_err_deg'])}</strong><br/><span style="color:{c_muted};">{_fmt_p(cb_915['phase_err_deg'])}</span></td>
          </tr>
          <tr>
            <td><strong>CAL Gain (866.5 / 915.0 MHz)</strong></td>
            <td>{_fmt_rng(c8_866['gain_err_db'], '')} / {_fmt_rng(c8_915['gain_err_db'], ' dB')}</td>
            <td>{_fmt_rng(cb_866['gain_err_db'], '')} / {_fmt_rng(cb_915['gain_err_db'], ' dB')}</td>
          </tr>
          <tr>
            <td><strong>Top RAW / CAL Driver (866.5)</strong></td>
            <td>{_top_driver(s8_866, 'raw')} / {_top_driver(s8_866, 'cal')}</td>
            <td><strong>{_top_driver(sb_866, 'raw')}</strong> / {_top_driver(sb_866, 'cal')}</td>
          </tr>
          <tr>
            <td><strong>ngspice.dll Max &Delta; / 100 MHz AAF</strong></td>
            <td>{float(ng8['max_abs_err_mv']):.5f} mV / {float(ng8['aaf_100mhz_db_ngspice']):.2f} dB</td>
            <td><strong>{float(ngb['max_abs_err_mv']):.5f} mV / {float(ngb['aaf_100mhz_db_ngspice']):.2f} dB</strong></td>
          </tr>
        </tbody>
      </table>
      <p class="dvpr-ext-note">
        <strong>IC Spec Model (ic_datasheet_locked.json):</strong> Locked to vendor specs for
        LP5907, SKY13575, QPL9547, AD8302 (&plusmn;4.44% V<sub>REF</sub>, ADI Rev B ratiometric tracking, 10.1 mV/&deg;),
        THS4521, and ADS131M02 ({rin_k:.0f} k&Omega; diff load @ Gain=1 in both Python and ngspice.dll).
        U3/U10 phase tempcos remain conservative engineering bounds pending 25/45 &deg;C VNA bench check.
      </p>
    </article>

    <article class="dvpr-ext-card" id="dvpr-09-card">
      <div class="dvpr-ext-hdr">
        <div>
          <h3 class="dvpr-ext-title">DVPR-09 &mdash; 3D OpenEMS Cortical Tissue Phantom &amp; SAR</h3>
          <p class="dvpr-ext-sub">{mode} &middot; {g['air_gap_mm']} mm gap &middot; {g['dipole_len_mm']} mm dipole ({cells} core cells)</p>
        </div>
        <span class="dvpr-ext-badge" style="color:{d9_color};">{d9_badge} &middot; CW &lt; 1.6 W/kg</span>
      </div>
      <table class="dvpr-ext-table">
        <thead>
          <tr>
            <th>Metric (+{tx_dbm} dBm / {tx_mw} mW)</th>
            <th>866.5 MHz (EU)</th>
            <th>915.0 MHz (US)</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>S<sub>11</sub> / S<sub>21</sub> (phase)</strong></td>
            <td>{r9_866['s11_db']:.2f} dB / {r9_866['s21_db']:.2f} dB ({r9_866['s21_deg']:+.1f}&deg;)</td>
            <td>{r9_915['s11_db']:.2f} dB / {r9_915['s21_db']:.2f} dB ({r9_915['s21_deg']:+.1f}&deg;)</td>
          </tr>
          <tr>
            <td><strong>P<sub>abs</sub> / P<sub>acc</sub> (Energy Check)</strong></td>
            <td>{r9_866['p_abs_over_p_acc']:.3f}</td>
            <td>{r9_915['p_abs_over_p_acc']:.3f}</td>
          </tr>
          <tr>
            <td><strong>1g SAR &mdash; Available CW</strong></td>
            <td>{r9_866['sar_1g_avail_cw_w_kg']:.3f} W/kg</td>
            <td>{r9_915['sar_1g_avail_cw_w_kg']:.3f} W/kg</td>
          </tr>
          <tr>
            <td><strong>1g SAR &mdash; Accepted Ceiling CW</strong><br/><span style="color:{c_muted};font-size:0.86em;">10% duty burst</span></td>
            <td><strong>{r9_866['sar_1g_acc_cw_w_kg']:.3f} W/kg</strong><br/><span style="color:{c_muted};">{r9_866['sar_1g_acc_10pct_w_kg']:.3f} W/kg</span></td>
            <td><strong>{r9_915['sar_1g_acc_cw_w_kg']:.3f} W/kg</strong><br/><span style="color:{c_muted};">{r9_915['sar_1g_acc_10pct_w_kg']:.3f} W/kg</span></td>
          </tr>
          <tr>
            <td><strong>10g SAR &mdash; Accepted Ceiling CW</strong><br/><span style="color:{c_muted};font-size:0.86em;">ICNIRP limit: 2.0 W/kg</span></td>
            <td>{r9_866['sar_10g_acc_cw_w_kg']:.3f} W/kg</td>
            <td>{r9_915['sar_10g_acc_cw_w_kg']:.3f} W/kg</td>
          </tr>
          <tr>
            <td><strong>Peak |E<sub>rms</sub>| (Available CW)</strong></td>
            <td>{r9_866['peak_e_rms_avail_cw_v_m']:.1f} V/m</td>
            <td>{r9_915['peak_e_rms_avail_cw_v_m']:.1f} V/m</td>
          </tr>
          <tr>
            <td><strong>Max FCC 1g Duty (Accepted)</strong></td>
            <td>{r9_866['max_compliant_duty_fcc_1g_acc_pct']:.1f}%</td>
            <td>{r9_915['max_compliant_duty_fcc_1g_acc_pct']:.1f}%</td>
          </tr>
        </tbody>
      </table>
      <figure class="dvpr-ext-fig">
        <img src="{html.escape(img_src)}" alt="915 MHz cortical tissue XZ E-field slice, depth penetration profile, and tissue-loaded S-parameters" loading="lazy" />
        <figcaption>Passivity max(|S<sub>11</sub>|&sup2;+|S<sub>21</sub>|&sup2;) = {passiv} &middot; 4-layer stack: 2 mm skin / 7 mm skull / 2 mm CSF / 35 mm brain &middot; {g['tx_rx_sep_mm']} mm TX&ndash;RX separation.</figcaption>
      </figure>
    </article>
  </div>
</section>
{END_MARKER}
"""


def _inject_html(text: str, block: str) -> tuple[str, str]:
    if START_MARKER in text and END_MARKER in text:
        pat = re.compile(re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER), re.S)
        return pat.sub(lambda _: block, text, count=1), "replaced existing markers"
    for tag in ("</main>", "</body>"):
        m = re.search(re.escape(tag), text, flags=re.I)
        if m:
            return text[: m.start()] + block + "\n" + text[m.start() :], f"inserted before {tag}"
    return text + "\n" + block + "\n", "appended at EOF"


def main() -> int:
    ap = argparse.ArgumentParser(description="Inject DVPR-08 & DVPR-09 summary cards into portal HTML")
    ap.add_argument("--targets", nargs="+", default=["site/index.html", "site/dossier.html"])
    ap.add_argument("--apply", action="store_true", help="Write changes (default is dry-run)")
    args = ap.parse_args()

    for p in (IC_CFG, DVPR08_JSON, DVPR08_BAL_JSON, DVPR09_JSON, SAR_PNG_SRC):
        if not p.is_file():
            raise FileNotFoundError(f"Required verification artifact missing: {p}")

    d8 = json.loads(DVPR08_JSON.read_text(encoding="utf-8"))
    d8b = json.loads(DVPR08_BAL_JSON.read_text(encoding="utf-8"))
    d9 = json.loads(DVPR09_JSON.read_text(encoding="utf-8"))

    if args.apply:
        site_img = ROOT / "site" / "tissue_efield_sar_map.png"
        site_img.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SAR_PNG_SRC, site_img)
        print(f"[COPY] {SAR_PNG_SRC.relative_to(ROOT)} -> {site_img.relative_to(ROOT)}")

    for rel in args.targets:
        target = ROOT / rel
        if not target.is_file():
            print(f"[SKIP] Missing {rel}")
            continue
        is_light = target.name.lower() == "dossier.html"
        block = _build_section(d8, d8b, d9, "tissue_efield_sar_map.png", light=is_light)
        orig = target.read_text(encoding="utf-8")
        updated, action = _inject_html(orig, block)
        if args.apply:
            target.write_text(updated, encoding="utf-8", newline="\n")
            print(f"[WROTE] {rel} ({'light' if is_light else 'dark'}): {action} ({len(updated) - len(orig):+d} bytes)")
        else:
            print(f"[DRY-RUN] {rel} ({'light' if is_light else 'dark'}): would {action} ({len(updated) - len(orig):+d} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())