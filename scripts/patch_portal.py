lt,gt,q=chr(60),chr(62),chr(34)
from pathlib import Path

HELPER = '''
def build_cad_coupled_cards(waveforms: dict) -> str:
    if not waveforms or 'cad_binding' not in waveforms:
        return ''
    cb = waveforms['cad_binding']
    findings = waveforms.get('audit_findings', [])
    eva = waveforms.get('rf_pi_match', {}).get('eva_corners', {})
    bom = waveforms.get('rf_pi_match', {}).get('cad_bom', {})
    f_rows = ''.join('tr'3 + '<td><code>' + html.escape(f['id']) + '</code></td><td>' + html.escape(f['metric']) + '</td><td>' + html.escape(f'detail']) + '</td><td><span class="' + ('pass' if f['severity']=='PASS' else 'fail') + '">' + html.escape(f'Severity'] if 'Severity' in f else html.escape(f['severity'])) + '</span></td></tr>' for f in findings).replace('tr', '<tr>')
    ranked = sorted(eva.items(), key=lambda kv: -kv[1]['worst_s11_si4463_db'])
    e_rows = ''.join('<tr><td><code>' + html.escape(k) + '</code></td><td>' + str(v['z0_rf_ohm']) + ' &Ogma;</td><td>' + str(v['worst_s11_50ohm_db']) + ' dB</td><td><strong>' + str(v['worst_s11_si4463_db']) + ' dB</strong></td><td>' + str(v['worst_h2_s21_db']) + ' dB</td><td><span class="' + ('pass' if v['worst_s11_si4463_db']<=-10.0 else 'fail') + '">' + f'{round(-10.0 - v["worst_s11_si4463_db"], 2):+}' + ' dB</span></td></tr>' for k, v in ranked)
    return ('<div class="card"><h2>Zero-Transcription CAD-to-Physics Binding &amp; What Breaks First? Audit</h2>'
            '<p style="font-size:0.86em;color:#8b949e;"><code>SITMV.kicad_sch</code> SHA-256: <code>' + cb['kicad_sch_sha256'][:24] + '...</code> &bull; <code>SITMV.kicad_pcb</code> SHA-256: <code>' + cb['kicad_pcb_sha256'][:24] + '...</code></p>'
            '<table><thead><tr><th>Gate</th><th>Subsystem</th><th>CAD-Extracted Physics Finding</th><th>Verdict</th></tr></thead><tbody>' + f_rows + '</tbody></table>'
            '<h3 style="margin-top:16px;">What Breaks First? &mdash; Process &amp; Stackup Sensitivity Ranking (Margin to -10 dB Failure)</h3>'
            '<table><thead><tr><th>Process / Stackup Corner</th><th>Z0 (SUBG_RF)</th><th>Worst S15 (50 &Ogma;)</th><th>Worst S15 (Si4463)</th><th>H2 Rejection</th><th>Margin to -10 dB</th></tr></thead><tbody>' + e_rows + '</tbody></table></div>'
            '<div class="card"><h2>Live Interactive Smith Chart &amp; Parameter Perturbation Bench</h2>'
            '<p style="font-size:0.86em;color:#8b949e;">Perturb <code>C4</code>, <code>L1</code>, <code>C5</code>, or PCB prepreg thickness <code>h</code> / <code>&epsilon;r</code> in real time against the locked CAD microstrip cascade (dashed = locked CAD locus, solid = live perturbed locus, red ring = VSWR 2:1, green ring = VSWR 1.5:1):</p>'
            '<div style="display:grid;grid-template-columns:minmax(320px,420px) 1fr;gap:18px;align-items:center;">'
            '<div><canvas id="cv-smith" width="390" height="390" style="width:100%;max-width:390px;border-radius:50%;background:#06090f;"></canvas><div id="rd-smith" style="font-family:monospace;font-size:0.84lm;margin-top:8px;text-align:center;"></div></div>'
            '<div style="display:grid;gap:10px;font-family:monospace;font-size:0.88em;">
            '<label>C4 Shunt (Antenna): <strong id="vl-c4">' + str(bom.get('C4_pf',4.7)) + '</strong> pF <input type="range" id="sl-c4" min="1.5" max="8.2" step="0.1" value="' + str(bom.get('C4_pf',4.7)) + '" oninput="renderSmith()" style="width:100%;"/></label>'
            '<label>L1 Series Inductor: <strong id="vl-l1">' + str(bom.get('L1_nh',7.5)) + '</strong> nH <input type="range" id="sl-l1" min="3.3" max="15.0" step="0.1" value="' + str(bom.get('L1_nh',7.5)) + '" oninput="renderSmith()" style="width:100%;"/></label>'
            '<label>C5 Shunt (Si4463): <strong id="vl-c5">' + str(bom.get('C5_pf',5.6)) + '</strong> pF <input type="range" id="sl-c5" min="1.5" max="8.2" step="0.1" value="' + str(bom.get('C5_pf',5.6)) + '" oninput="renderSmith()" style="width:100%;"/></label>'
            '<label>Prepreg h (F.Cu&rarr;In1): <strong id="vl-h">0.2104</strong> mm <input type="range" id="sl-h" min="0.09" max="0.30" step="0.005" value="0.2104" oninput="renderSmith()" style="width:100%;"/></label>'
            '<label>Dielectric &epsilon;r: <strong id="vl-er">4.6</strong> <input type="range" id="sl-er" min="3.8" max="5.2" step="0.05" value="4.6" oninput="renderSmith()" style="width:100%;"/></label>'
            '<div><button class="btn" type="button" onclick="resetBench()">Reset to Locked CAD BOM</button></div>'
            '</div></div></div>')
'''
p = Path('scripts/build_interactive_portal.py')
txt = p.read_text(encoding='utf-8')
if 'build_cad_coupled_cards' not in txt:
    txt = txt.replace('def main() -'+gt+' None:', HELPER + chr(10) + 'def main() -'+gt+' None:')
    txt = txt.replace('dvpr_rows_html = build_dvpr_rows(physics, sim)', 'dvpr_rows_html = build_dvpr_rows(physics, sim)' + chr(10) + '    cad_cards_html = build_cad_coupled_cards(waveforms)')
    txt = txt.replace('Tuned v1.2.0 BOM (5.6pF/8.2nH)', 'Tuned v1.2.0 BOM (4.7pF/7.5nH/5.6pF)')
    t1 = chr(39)+lt+'div class='+q+'panel'+q+' id='+q+'tab-1'+q+gt+chr(39)+','
    txt = txt.replace(t1, t1 + ' cad_cards_html,')
    t2 = chr(39)+lt+'/script'+gt+lt+'/body'+gt+lt+'/html'+gt+chr(39)+','
    txt = txt.replace(t2, 'Path('+chr(39)+'scripts/portal_smith_addon.js'+chr(39)+').read_text(encoding='+chr(39)+'utf-8'+chr(39)+'), ' + t2)
    p.write_text(txt, encoding='utf-8', newline=chr(10))
    print('Upgraded build_interactive_portal.py')
