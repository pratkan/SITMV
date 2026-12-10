

import html

def build_cad_coupled_cards(waveforms: dict) -> str:
    if not waveforms or "cad_binding" not in waveforms:
        return ""
    cb = waveforms["cad_binding"]
    findings = waveforms.get("audit_findings", [])
    eva = waveforms.get("rf_pi_match", {}).get("eva_corners", {})
    bom = waveforms.get("rf_pi_match", {}).get("cad_bom", {})
    f_rows = "".join(
        f'<tr><td><code>{html.escape(str(f.get("id", "")))}</code></td>'
        f'<td>{html.escape(str(f.get("metric", "")))}</td>'
        f'<td>{html.escape(str(f.get("detail", "")))}</td>'
        f'<td><span class="{"pass" if f.get("severity") == "PASS" else "fail"}">'
        f'{html.escape(str(f.get("severity", "")))}</span></td></tr>'
        for f in findings
    )
    ranked = sorted(eva.items(), key=lambda kv: (kv[0] == "fab_3313_h010", -kv[1]["worst_s11_si4463_db"]))
    def _e_row(k, v):
        margin = round(-10.0 - v["worst_s11_si4463_db"], 2)
        if k == "fab_3313_h010":
            lbl = f'<code>{html.escape(k)}</code> <span style="color:#d29922;font-size:0.84em;">(Negative control: unauthorized 0.10mm prepreg &mdash; blocked by STACKUP-LOCK)</span>'
            badge = f'<span style="background:#9e6a03;color:#fff;padding:2px 9px;border-radius:12px;font-size:0.8em;font-weight:700">{margin:+} dB (BLOCKED)</span>'
        else:
            lbl = f'<code>{html.escape(k)}</code>'
            cls = "pass" if v["worst_s11_si4463_db"] <= -10.0 else "fail"
            badge = f'<span class="{cls}">{margin:+} dB</span>'
        return f'<tr><td>{lbl}</td><td>{v["z0_rf_ohm"]} &Omega;</td><td>{v["worst_s11_50ohm_db"]} dB</td><td><strong>{v["worst_s11_si4463_db"]} dB</strong></td><td>{v["worst_h2_s21_db"]} dB</td><td>{badge}</td></tr>'
    e_rows = "".join(_e_row(k, v) for k, v in ranked)
    c4, l1, c5 = bom.get("C4_pf", 4.7), bom.get("L1_nh", 7.5), bom.get("C5_pf", 5.6)
    return (
        f'<div class="card"><h2>Zero-Transcription CAD-to-Physics Binding &amp; What Breaks First? Audit</h2>'
        f'<p style="font-size:0.86em;color:#8b949e;"><code>SITMV.kicad_sch</code> SHA-256: <code>{cb["kicad_sch_sha256"][:24]}...</code> &bull; '
        f'<code>SITMV.kicad_pcb</code> SHA-256: <code>{cb["kicad_pcb_sha256"][:24]}...</code></p>'
        f'<table><thead><tr><th>Gate</th><th>Subsystem</th><th>CAD-Extracted Physics Finding</th><th>Verdict</th></tr></thead>'
        f'<tbody>{f_rows}</tbody></table>'
        f'<h3 style="margin-top:16px;">What Breaks First? &mdash; Process &amp; Stackup Sensitivity Ranking (Margin to -10 dB Failure)</h3>'
        f'<table><thead><tr><th>Process / Stackup Corner</th><th>Z0 (SUBG_RF)</th><th>Worst S11 (50 &Omega;)</th>'
        f'<th>Worst S11 (Si4463)</th><th>H2 Rejection</th><th>Margin to -10 dB</th></tr></thead>'
        f'<tbody>{e_rows}</tbody></table></div>'
        f'<div class="card"><h2>Live Interactive Smith Chart &amp; Parameter Perturbation Bench</h2>'
        f'<p style="font-size:0.86em;color:#8b949e;">Perturb <code>C4</code>, <code>L1</code>, <code>C5</code>, or PCB prepreg thickness <code>h</code> / <code>&epsilon;r</code> '
        f'in real time against the locked CAD microstrip cascade (dashed = locked CAD locus, solid = live perturbed locus, red ring = VSWR 2:1, green ring = VSWR 1.5:1):</p>'
        f'<div style="display:grid;grid-template-columns:minmax(320px,420px) 1fr;gap:18px;align-items:center;">'
        f'<div><canvas id="cv-smith" width="390" height="390" style="width:100%;max-width:390px;border-radius:50%;background:#06090f;"></canvas>'
        f'<div id="rd-smith" style="font-family:monospace;font-size:0.84em;margin-top:8px;text-align:center;"></div></div>'
        f'<div style="display:grid;gap:10px;font-family:monospace;font-size:0.88em;">'
        f'<label>C4 Shunt (Antenna): <strong id="vl-c4">{c4}</strong> pF <input type="range" id="sl-c4" min="1.5" max="8.2" step="0.1" value="{c4}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>L1 Series Inductor: <strong id="vl-l1">{l1}</strong> nH <input type="range" id="sl-l1" min="3.3" max="15.0" step="0.1" value="{l1}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>C5 Shunt (Si4463): <strong id="vl-c5">{c5}</strong> pF <input type="range" id="sl-c5" min="1.5" max="8.2" step="0.1" value="{c5}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>Prepreg h (F.Cu&rarr;In1): <strong id="vl-h">0.2104</strong> mm <input type="range" id="sl-h" min="0.09" max="0.30" step="0.005" value="0.2104" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>Dielectric &epsilon;r: <strong id="vl-er">4.6</strong> <input type="range" id="sl-er" min="3.8" max="5.2" step="0.05" value="4.6" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<div><button class="btn" type="button" onclick="resetBench()">Reset to Locked CAD BOM</button></div>'
        f'</div></div></div>'

    )
