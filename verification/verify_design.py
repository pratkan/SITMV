#!/usr/bin/env python3
"""
Automated Physics Linter & Virtual Bring-Up Dossier Generator for SITMV.
Supports KiCad 8/9 multi-line S-expressions and enforces DVPR hardware gates.
"""
import csv
import json
import math
import re
import sys
from pathlib import Path

PCB_PATH = Path("SITMV.kicad_pcb") if Path("SITMV.kicad_pcb").is_file() else Path("hardware/SITMV.kicad_pcb")
RESULTS_DIR = Path("verification/results")
DOCS_DIR = Path("docs")
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
DOCS_DIR.mkdir(parents=True, exist_ok=True)

POWER_TOKENS = ("+5V", "+3V3", "VDD", "VCC", "AVDD", "DVDD")
GND_NETS = {"GND", "AGND", "DGND"}
RF_NETS = {"RF_IN", "RF_SW_OUT", "RF_VGA_IN", "SUBG_RF", "SUBG_MATCH", "AD8302_INPA", "AD8302_INPB"}


def parse_pcb(pcb_text: str):
    nets = dict(re.findall(r'\(net\s+(\d+)\s+"([^"]*)"\)', pcb_text))
    footprints = []
    for blk in re.split(r"\(footprint\s+", pcb_text)[1:]:
        ref_m = re.search(r'(?:property\s+"Reference"|fp_text\s+reference)\s+"?([^"\s)]+)', blk)
        at_m = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)(?:\s+([-0-9.]+))?\)", blk)
        if not ref_m or not at_m:
            continue
        ref = ref_m.group(1)
        fx, fy = float(at_m.group(1)), float(at_m.group(2))
        frot = math.radians(float(at_m.group(3) or 0.0))
        pads = []
        for p in re.split(r"\(pad\s+", blk)[1:]:
            pn = re.match(r'"?([^"\s]+)"?', p)
            pat = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)", p)
            pnet = re.search(r'\(net\s+\d+\s+"([^"]*)"\)', p)
            if pn and pat:
                lx, ly = float(pat.group(1)), float(pat.group(2))
                wx = fx + lx * math.cos(frot) + ly * math.sin(frot)
                wy = fy - lx * math.sin(frot) + ly * math.cos(frot)
                pads.append({"num": pn.group(1), "x": wx, "y": wy, "net": pnet.group(1) if pnet else ""})
        footprints.append({"ref": ref, "x": fx, "y": fy, "pads": pads})

    vias = []
    for v in re.split(r"\(via\s+", pcb_text)[1:]:
        at = re.search(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)\)", v)
        nid = re.search(r"\(net\s+(\d+)\)", v)
        if at and nid:
            vias.append({"x": float(at.group(1)), "y": float(at.group(2)), "net": nets.get(nid.group(1), "")})

    segments = []
    for s in re.split(r"\(segment\s+", pcb_text)[1:]:
        st = re.search(r"\(start\s+([-0-9.]+)\s+([-0-9.]+)\)", s)
        en = re.search(r"\(end\s+([-0-9.]+)\s+([-0-9.]+)\)", s)
        w = re.search(r"\(width\s+([0-9.]+)\)", s)
        ly = re.search(r'\(layer\s+"([^"]+)"\)', s)
        nid = re.search(r"\(net\s+(\d+)\)", s)
        if st and en and w and ly and nid:
            segments.append({
                "x1": float(st.group(1)), "y1": float(st.group(2)),
                "x2": float(en.group(1)), "y2": float(en.group(2)),
                "w": float(w.group(1)), "layer": ly.group(1),
                "net": nets.get(nid.group(1), ""),
            })
    return footprints, vias, segments


def point_seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def build_svg_plot(csv_path: Path) -> str:
    if not csv_path.is_file():
        return "<p><em>Run sim_rf_and_spice.py to generate the Monte Carlo S11 envelope plot.</em></p>"
    rows = []
    with csv_path.open("r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append((float(r["freq_mhz"]), float(r["s11_p50_db"]), float(r["s11_p05_db"]), float(r["s11_p95_db"])))
    w, h, pad = 860, 260, 42
    f_min, f_max, db_min, db_max = rows[0][0], rows[-1][0], -35.0, 0.0
    tx = lambda f: pad + (f - f_min) / (f_max - f_min) * (w - 2 * pad)
    ty = lambda db: pad + (db_max - max(db_min, min(db_max, db))) / (db_max - db_min) * (h - 2 * pad)
    p50_pts = " ".join(f"{tx(f):.1f},{ty(p50):.1f}" for f, p50, _, _ in rows)
    poly_pts = " ".join(
        f"{x:.1f},{y:.1f}"
        for x, y in ([(tx(f), ty(p95)) for f, _, _, p95 in rows] + [(tx(f), ty(p05)) for f, _, p05, _ in reversed(rows)])
    )
    y_spec = ty(-14.0)
    return f"""<svg viewBox="0 0 {w} {h}" style="width:100%;height:auto;background:#0f172a;border-radius:8px">
  <polygon points="{poly_pts}" fill="rgba(56,189,248,0.22)" />
  <polyline points="{p50_pts}" fill="none" stroke="#38bdf8" stroke-width="2.2" />
  <line x1="{pad}" y1="{y_spec:.1f}" x2="{w-pad}" y2="{y_spec:.1f}" stroke="#f87171" stroke-dasharray="6,4" stroke-width="1.5" />
  <text x="{pad+6}" y="{y_spec-6:.1f}" fill="#fca5a5" font-size="12" font-family="monospace">DVPR Limit: -14.0 dB (Active CAD Pi-Match -> SI4463 38-22j Ohm)</text>
  <text x="{pad}" y="{h-12}" fill="#94a3b8" font-size="12" font-family="monospace">{f_min:.0f} MHz</text>
  <text x="{w/2-90:.0f}" y="{h-12}" fill="#e2e8f0" font-size="12" font-family="monospace">Sub-GHz S11 Median &amp; 5-95% MC Envelope</text>
  <text x="{w-pad-65}" y="{h-12}" fill="#94a3b8" font-size="12" font-family="monospace">{f_max:.0f} MHz</text>
</svg>"""


def audit_physics():
    text = PCB_PATH.read_text(encoding="utf-8", errors="ignore")
    fps, vias, segs = parse_pcb(text)

    caps = [f for f in fps if re.match(r"^C\d+$", f["ref"])]
    ics = [f for f in fps if re.match(r"^U\d+$", f["ref"])]
    decoupling_failures, decoupling_rows = [], []

    for ic in sorted(ics, key=lambda x: x["ref"]):
        for pad in ic["pads"]:
            net = pad["net"]
            if not any(net.startswith(tok) for tok in POWER_TOKENS):
                continue
            best_d, best_c = 999.0, "NONE"
            for c in caps:
                for cp in c["pads"]:
                    if cp["net"] == net:
                        d = math.hypot(pad["x"] - cp["x"], pad["y"] - cp["y"])
                        if d < best_d:
                            best_d, best_c = d, c["ref"]
            ok = best_d <= 3.5
            if not ok:
                decoupling_failures.append(f"{ic['ref']}.{pad['num']} ({net}) -> {best_c} = {best_d:.2f} mm")
            decoupling_rows.append((ic["ref"], pad["num"], net, f"{best_c} ({best_d:.2f} mm)", "PASS" if ok else "FAIL"))

    gnd_vias = [v for v in vias if v["net"] in GND_NETS]
    rf_segs = [s for s in segs if s["net"] in RF_NETS]
    rf_via_nearby = sum(
        1 for v in gnd_vias
        if any(point_seg_dist(v["x"], v["y"], s["x1"], s["y1"], s["x2"], s["y2"]) <= 3.0 for s in rf_segs)
    )

    sim_file = RESULTS_DIR / "sim_summary.json"
    sim_data = json.loads(sim_file.read_text(encoding="utf-8")) if sim_file.is_file() else {}
    report = {
        "gnd_vias_total": len(gnd_vias),
        "gnd_vias_near_rf": rf_via_nearby,
        "decoupling_failures": decoupling_failures,
        "simulation": sim_data,
    }
    (RESULTS_DIR / "physics_audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    build_dossier_html(decoupling_rows, report)

    print("=== SITMV PHYSICS AUDIT ===")
    print(f"GND Stitching Vias   : {len(gnd_vias)} total ({rf_via_nearby} within 3.0 mm of RF traces)")
    aaf = sim_data.get("aaf_filter", {})
    pdn = sim_data.get("pdn_esp32_burst", {})
    if aaf:
        print(f"Differential AAF     : fc = {float(aaf['fc_3db_mhz'])*1000:.2f} kHz ({aaf['fc_3db_mhz']} MHz, 100 MHz atten = {aaf['atten_100mhz_db']} dB) -> {'PASS' if aaf['pass'] else 'FAIL'}")
    if pdn:
        print(f"ESP32 +3V3_DIG PDN   : droop = {pdn['max_droop_mv']} mV (min = {pdn['v_min_v']} V) -> {'PASS' if pdn['pass'] else 'FAIL'}")
    if decoupling_failures:
        print(f"Decoupling Loops     : {len(decoupling_failures)} FAILURES")
        for f in decoupling_failures:
            print("  [FAIL]", f)
        sys.exit(1)
    print("Decoupling Loops     : PASS")


def build_dossier_html(decoupling_rows, report):
    sim = report.get("simulation", {})
    aaf = sim.get("aaf_filter", {})
    pdn = sim.get("pdn_esp32_burst", {})

    em3d_path = RESULTS_DIR / "dvpr_06_em3d.json"
    em3d = json.loads(em3d_path.read_text(encoding="utf-8")) if em3d_path.is_file() else {}
    em_m = em3d.get("metrics", {})
    em_c = em3d.get("convergence", {})
    em_b = em3d.get("bom_pi_values", {})
    em_v = em3d.get("via_and_gnd_audit", {})
    bom_str = f"C4={em_b.get('C4','?')}, L1={em_b.get('L1','?')}, C5={em_b.get('C5','?')}"
    s11_915_v = em_m.get("s11_915_si4463_db")
    vswr_915_s = f"{(1 + 10**(s11_915_v/20)) / max(1 - 10**(s11_915_v/20), 1e-6):.2f}" if isinstance(s11_915_v, (int, float)) else "N/A"

    svg_3d_path = RESULTS_DIR / "openems_3d" / "sitmv_3d_fdtd_before_after.svg"
    if svg_3d_path.is_file():
        svg_chart = svg_3d_path.read_text(encoding="utf-8").strip().replace(
            "<svg ",
            '<svg style="width:100%;max-width:920px;height:auto;display:block;margin:0.5rem 0;border-radius:8px" ',
            1,
        )
    else:
        svg_chart = build_svg_plot(RESULTS_DIR / "subg_mc_envelope.csv")

    b866 = base_si.get("at_866p5_mhz", {})
    r866 = ret_si.get("at_866p5_mhz", {})
    b915 = base_si.get("at_915_mhz", {})
    r915 = ret_si.get("at_915_mhz", {})

    rows_html = "\n".join(
        f"<tr><td>{r[0]}</td><td>{r[1]}</td><td><code>{r[2]}</code></td><td>{r[3]}</td>"
        f"<td style='color:{'#16a34a' if r[4]=='PASS' else '#dc2626'};font-weight:bold'>{r[4]}</td></tr>"
        for r in decoupling_rows
    )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>SITMV Virtual Bring-Up Dossier</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#0f172a;background:#f8fafc}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:1.25rem;margin-bottom:1.25rem}}
table{{width:100%;border-collapse:collapse}} th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #e2e8f0}}
th{{background:#f1f5f9}} .badge{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#dcfce7;color:#166534;margin-right:6px}}
</style></head><body>
<h1>SITMV (OMNINODE-V2) &mdash; Virtual Bring-Up Dossier</h1>
<p><span class="badge">GND VIAS: {report['gnd_vias_total']}</span><span class="badge">RF FENCE VIAS (&le;3mm): {report['gnd_vias_near_rf']}</span>
<span class="badge">AAF fc: {aaf.get('fc_3db_mhz', 'N/A')} MHz</span><span class="badge">PDN DROOP: {pdn.get('max_droop_mv', 'N/A')} mV</span></p>
<div class="card"><h2>1. Full-Wave 3D openEMS FDTD RF Verification (SI4463 QFN-20: 38 &minus; 22j &Omega;)</h2>
{svg_chart}
<table style="margin-top:1rem">
  <tr>
    <th>Metric (Active Pi-Match: {bom_str})</th>
    <th>Target</th>
    <th>Verified 3D FDTD Result</th>
  </tr>
  <tr><td>915.0 MHz Return Loss S11 / VSWR (SI4463 load)</td><td>&le; -14.0 dB (&le; 1.50)</td><td><b>{em_m.get('s11_915_si4463_db', 'N/A')} dB ({vswr_915_s})</b></td></tr>
  <tr><td>915.0 MHz Insertion Loss (50 &Omega;)</td><td>&le; 1.00 dB</td><td><b>{em_m.get('il_915_50r_db', 'N/A')} dB</b></td></tr>
  <tr><td>865&ndash;870 MHz Worst-Case S11 (EU ISM)</td><td>&le; -14.0 dB</td><td><b>{em_m.get('eu_865_870_worst_s11_db', 'N/A')} dB</b></td></tr>
  <tr><td>902&ndash;928 MHz Worst-Case S11 (US ISM)</td><td>&le; -14.0 dB</td><td><b>{em_m.get('us_902_928_worst_s11_db', 'N/A')} dB</b></td></tr>
  <tr><td>Full-Band Worst S11 (50 &Omega;) / Max IL</td><td>&mdash;</td><td><b>{em_m.get('full_band_worst_s11_50r_db', 'N/A')} dB / {em_m.get('max_insertion_loss_50r_db', 'N/A')} dB</b></td></tr>
  <tr><td>2-Port FDTD Reciprocity |S12 &minus; S21|</td><td>&le; 0.10 dB</td><td><b>{em_c.get('reciprocity_max_err_db', 'N/A')} dB</b></td></tr>
</table>
<p style="margin-top:0.65rem;font-size:0.85rem;color:#64748b">
  <b>Solver:</b> {em3d.get('solver', 'OpenEMS_3D_FDTD_2Port')} (max res {em_c.get('max_res_mm', 'N/A')} mm, nr_ts {em_c.get('nr_ts', 'N/A')}, end criteria {em_c.get('end_criteria', 'N/A')}; {em_v.get('via_count', 'N/A')} RF-audited vias).
</p></div>
<div class="card"><h2>2. Power Rail Decoupling Loop Audit (&le; 3.5 mm)</h2>
<table><tr><th>IC</th><th>Pin</th><th>Rail</th><th>Nearest Cap</th><th>Status</th></tr>{rows_html}</table></div>
</body></html>"""
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    audit_physics()
