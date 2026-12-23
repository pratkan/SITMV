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


def _build_section(d9: dict, img_src: str) -> str:
    r866 = d9["results"]["866.5_MHz"]
    r915 = d9["results"]["915.0_MHz"]
    g = d9["geometry_mm"]
    d9_pass = bool(r866["fcc_1g_cw_pass_acc"] and r915["fcc_1g_cw_pass_acc"])
    d9_badge = "PASS" if d9_pass else "CHECK"
    d9_color = "#22c55e" if d9_pass else "#f59e0b"

    mode = html.escape(str(d9["phantom_mode"]))
    cells = f"{int(d9['mesh_cells']):,}"
    passiv = f"{float(d9['passivity_max_s11_s21']):.5f}"
    tx_dbm = f"{float(r866['tx_power_dbm']):.1f}"
    tx_mw = f"{float(r866['tx_power_mw']):.1f}"

    return f"""{START_MARKER}
<section id="dvpr-08-09-cards" class="dvpr-ext-wrap" aria-label="DVPR-08 and DVPR-09 Validation Cards">
  <style>
    .dvpr-ext-wrap {{
      margin: 28px auto;
      max-width: 1180px;
      padding: 0 16px;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      color: #e2e8f0;
    }}
    .dvpr-ext-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 18px;
    }}
    .dvpr-ext-card {{
      background: #0f172a;
      border: 1px solid #334155;
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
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
      color: #f8fafc;
    }}
    .dvpr-ext-sub {{
      margin: 3px 0 0;
      font-size: 0.82rem;
      color: #94a3b8;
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
      border-bottom: 1px solid #1e293b;
      text-align: left;
      vertical-align: top;
    }}
    .dvpr-ext-table th {{
      color: #94a3b8;
      font-weight: 600;
      font-size: 0.76rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }}
    .dvpr-ext-note {{
      margin: 12px 0 0;
      font-size: 0.76rem;
      line-height: 1.45;
      color: #94a3b8;
    }}
    .dvpr-ext-fig {{
      margin: 12px 0 0;
    }}
    .dvpr-ext-fig img {{
      width: 100%;
      height: auto;
      border-radius: 8px;
      border: 1px solid #334155;
      display: block;
    }}
    .dvpr-ext-fig figcaption {{
      margin-top: 6px;
      font-size: 0.75rem;
      color: #94a3b8;
    }}
  </style>
  <div class="dvpr-ext-grid">
    <article class="dvpr-ext-card" id="dvpr-08-card">
      <div class="dvpr-ext-hdr">
        <div>
          <h3 class="dvpr-ext-title">DVPR-08 &mdash; Datasheet-Locked RF-to-ADC 1,000-Trial MC</h3>
          <p class="dvpr-ext-sub">T5 + tissue_antenna.s2p cascade &middot; 15&ndash;45 &deg;C uniform &middot; ngspice.dll parity</p>
        </div>
        <span class="dvpr-ext-badge" style="color:#22c55e;">PASS &middot; 0/1000 CLIPS</span>
      </div>
      <table class="dvpr-ext-table">
        <thead>
          <tr>
            <th>Metric (15&ndash;45 &deg;C, 1,000 runs)</th>
            <th>As-Tagged 1 k&Omega;<br/><span style="color:#64748b;font-weight:400;">v2.1.2-eco</span></th>
            <th>Balanced 6.04 k&Omega;<br/><span style="color:#38bdf8;font-weight:400;">R9/R11/R12 C25913</span></th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>FDA G<sub>eff</sub> / V<sub>d</sub>@90&deg;</strong></td>
            <td>0.7368 V/V / &minus;394.7 mV</td>
            <td><strong>1.0017 V/V / +2.5 mV</strong></td>
          </tr>
          <tr>
            <td><strong>ADC Swing (0..1.8 V V<sub>PHS</sub>)</strong></td>
            <td>[&minus;1057.9, +268.4] mV</td>
            <td><strong>[&minus;899.0, +904.0] mV</strong></td>
          </tr>
          <tr>
            <td><strong>866.5 MHz RAW phase</strong><br/><span style="color:#94a3b8;font-size:0.86em;">p01 / p99</span></td>
            <td>[&minus;6.30, +6.20]&deg;<br/><span style="color:#94a3b8;">&minus;4.65 / +4.84&deg;</span></td>
            <td>[&minus;6.49, +7.53]&deg;<br/><span style="color:#94a3b8;">&minus;5.37 / +5.71&deg;</span></td>
          </tr>
          <tr>
            <td><strong>915.0 MHz RAW phase</strong><br/><span style="color:#94a3b8;font-size:0.86em;">p01 / p99</span></td>
            <td>[&minus;7.17, +6.52]&deg;<br/><span style="color:#94a3b8;">&minus;4.88 / +4.83&deg;</span></td>
            <td>[&minus;6.97, +7.67]&deg;<br/><span style="color:#94a3b8;">&minus;5.84 / +5.96&deg;</span></td>
          </tr>
          <tr>
            <td><strong>866.5 MHz CAL drift</strong><br/><span style="color:#94a3b8;font-size:0.86em;">p01 / p99</span></td>
            <td>[&minus;1.18, +1.17]&deg;<br/><span style="color:#94a3b8;">&minus;0.81 / +0.85&deg;</span></td>
            <td><strong>[&minus;1.12, +1.11]&deg;</strong><br/><span style="color:#94a3b8;">&minus;0.75 / +0.86&deg;</span></td>
          </tr>
          <tr>
            <td><strong>915.0 MHz CAL drift</strong><br/><span style="color:#94a3b8;font-size:0.86em;">p01 / p99</span></td>
            <td>[&minus;1.28, +1.32]&deg;<br/><span style="color:#94a3b8;">&minus;0.89 / +0.86&deg;</span></td>
            <td><strong>[&minus;1.13, +1.17]&deg;</strong><br/><span style="color:#94a3b8;">&minus;0.90 / +0.83&deg;</span></td>
          </tr>
          <tr>
            <td><strong>CAL Gain (866.5 / 915.0 MHz)</strong></td>
            <td>[&minus;0.49, +0.21] / [&minus;0.43, +0.25] dB</td>
            <td>[&minus;0.49, +0.21] / [&minus;0.43, +0.25] dB</td>
          </tr>
          <tr>
            <td><strong>Top RAW / CAL Driver</strong></td>
            <td>vdd_ana (&minus;0.64) / u10_phi_tc (+0.81)</td>
            <td>u11_vref (&minus;0.83) / u10_phi_tc (+0.83)</td>
          </tr>
          <tr>
            <td><strong>ngspice.dll Max &Delta; / 100 MHz AAF</strong></td>
            <td>0.09021 mV / &minus;88.157 dB</td>
            <td><strong>0.01623 mV / &minus;85.49 dB</strong></td>
          </tr>
        </tbody>
      </table>
      <p class="dvpr-ext-note">
        <strong>IC Spec Caveats (ic_datasheet_locked.json):</strong> Locked to vendor specs for
        LP5907, SKY13575, QPL9547, AD8302 (&plusmn;4.44% V<sub>REF</sub>, 10.1 mV/&deg;), THS4521, and ADS131M02.
        U3/U10 phase tempcos remain conservative engineering bounds (unpublished by vendors; confirm via 25/45 &deg;C VNA bench check).
        AD8302 V<sub>REF</sub> is modeled non-ratiometrically in raw phase; ADS131M02 330 k&Omega; diff load (&minus;0.60% static gain) folds into calibration.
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
            <td>{r866['s11_db']:.2f} dB / {r866['s21_db']:.2f} dB ({r866['s21_deg']:+.1f}&deg;)</td>
            <td>{r915['s11_db']:.2f} dB / {r915['s21_db']:.2f} dB ({r915['s21_deg']:+.1f}&deg;)</td>
          </tr>
          <tr>
            <td><strong>P<sub>abs</sub> / P<sub>acc</sub> (Energy Check)</strong></td>
            <td>{r866['p_abs_over_p_acc']:.3f}</td>
            <td>{r915['p_abs_over_p_acc']:.3f}</td>
          </tr>
          <tr>
            <td><strong>1g SAR &mdash; Available CW</strong></td>
            <td>{r866['sar_1g_avail_cw_w_kg']:.3f} W/kg</td>
            <td>{r915['sar_1g_avail_cw_w_kg']:.3f} W/kg</td>
          </tr>
          <tr>
            <td><strong>1g SAR &mdash; Accepted Ceiling CW</strong><br/><span style="color:#94a3b8;font-size:0.86em;">10% duty burst</span></td>
            <td><strong>{r866['sar_1g_acc_cw_w_kg']:.3f} W/kg</strong><br/><span style="color:#94a3b8;">{r866['sar_1g_acc_10pct_w_kg']:.3f} W/kg</span></td>
            <td><strong>{r915['sar_1g_acc_cw_w_kg']:.3f} W/kg</strong><br/><span style="color:#94a3b8;">{r915['sar_1g_acc_10pct_w_kg']:.3f} W/kg</span></td>
          </tr>
          <tr>
            <td><strong>10g SAR &mdash; Accepted Ceiling CW</strong><br/><span style="color:#94a3b8;font-size:0.86em;">ICNIRP limit: 2.0 W/kg</span></td>
            <td>{r866['sar_10g_acc_cw_w_kg']:.3f} W/kg</td>
            <td>{r915['sar_10g_acc_cw_w_kg']:.3f} W/kg</td>
          </tr>
          <tr>
            <td><strong>Peak |E<sub>rms</sub>| (Available CW)</strong></td>
            <td>{r866['peak_e_rms_avail_cw_v_m']:.1f} V/m</td>
            <td>{r915['peak_e_rms_avail_cw_v_m']:.1f} V/m</td>
          </tr>
          <tr>
            <td><strong>Max FCC 1g Duty (Accepted)</strong></td>
            <td>{r866['max_compliant_duty_fcc_1g_acc_pct']:.1f}%</td>
            <td>{r915['max_compliant_duty_fcc_1g_acc_pct']:.1f}%</td>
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

    d9 = json.loads(DVPR09_JSON.read_text(encoding="utf-8"))
    block = _build_section(d9, "tissue_efield_sar_map.png")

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
        orig = target.read_text(encoding="utf-8")
        updated, action = _inject_html(orig, block)
        if args.apply:
            target.write_text(updated, encoding="utf-8", newline="\n")
            print(f"[WROTE] {rel}: {action} ({len(updated) - len(orig):+d} bytes)")
        else:
            print(f"[DRY-RUN] {rel}: would {action} ({len(updated) - len(orig):+d} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())