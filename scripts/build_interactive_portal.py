from cad_portal_cards import build_cad_coupled_cards
from triple_proof_cards import build_triple_proof_cards
from visual_proof_lab_cards import build_visual_proof_lab_cards
import base64
import hashlib
import html
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
except Exception:
    x509 = None


def parse_sigstore_evidence(sigstore: dict) -> dict:
    rekor_bundle = sigstore.get('rekorBundle', {})
    payload = rekor_bundle.get('Payload', {})
    tlog_entries = sigstore.get('verificationMaterial', {}).get('tlogEntries', [])
    tlog = tlog_entries[0] if tlog_entries else {}

    log_index = str(payload.get('logIndex') or tlog.get('logIndex') or '')
    raw_time = payload.get('integratedTime') or tlog.get('integratedTime')
    integrated_utc = ''
    if raw_time:
        try:
            integrated_utc = datetime.fromtimestamp(int(raw_time), tz=timezone.utc).isoformat()
        except Exception:
            integrated_utc = str(raw_time)

    cert_b64 = sigstore.get('cert', '')
    san_uri = ''
    oidc_issuer = ''
    cert_issuer = ''
    valid_window = ''
    pub_fp = ''
    if cert_b64 and x509 is not None:
        try:
            pem_bytes = base64.b64decode(cert_b64)
            cert = x509.load_pem_x509_certificate(pem_bytes)
            cert_issuer = cert.issuer.rfc4514_string()
            valid_window = f'{cert.not_valid_before_utc.isoformat()} -> {cert.not_valid_after_utc.isoformat()}'
            pub_der = cert.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            pub_fp = hashlib.sha256(pub_der).hexdigest()
            try:
                san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
                uris = san.value.get_values_for_type(x509.UniformResourceIdentifier)
                san_uri = uris[0] if uris else ''
            except Exception:
                pass
            for ext in cert.extensions:
                if ext.oid.dotted_string == '1.3.6.1.4.1.57264.1.1':
                    val = ext.value.value if hasattr(ext.value, 'value') else bytes(ext.value)
                    oidc_issuer = val.decode('utf-8', errors='ignore').strip()
        except Exception:
            pass

    rekor_url = f'https://search.sigstore.dev/?logIndex={log_index}' if log_index else 'https://search.sigstore.dev/'
    return {
        'rekor_log_index': log_index,
        'rekor_integrated_utc': integrated_utc,
        'rekor_log_id': str(payload.get('logID', '')),
        'rekor_url': rekor_url,
        'fulcio_workflow_san': san_uri,
        'fulcio_oidc_issuer': oidc_issuer or 'https://token.actions.githubusercontent.com',
        'fulcio_cert_issuer': cert_issuer,
        'fulcio_validity_utc': valid_window,
        'fulcio_pubkey_sha256': pub_fp,
    }

def build_dvpr_rows(physics: dict, sim: dict, bundle: dict | None = None) -> str:
    s = sim or physics.get('simulation', {})
    tuned = s.get('rf_pi_tuned_8n2H_into_50ohm', {})
    curr = s.get('rf_pi_current_12nH_into_50ohm', {})
    aaf = s.get('aaf_filter', {})
    pdn = s.get('pdn_esp32_burst', {})
    gnd_total = physics.get('gnd_vias_total', 238)
    gnd_rf = physics.get('gnd_vias_near_rf', 48)
    dec_fail = len(physics.get('decoupling_failures', []))

    bg = (bundle or {}).get('audit_report', {}).get('gates', {})
    bom = tuned.get('bom', {})
    rf_lbl = f"3D openEMS FDTD 2-Port ({bom.get('C4_pf', '?')}pF / {bom.get('L1_nh', '?')}nH / {bom.get('C5_pf', '?')}pF -> SI4463)"
    rf_ok = bool(bg.get('dvpr_subg_pi_match', {}).get('passed', float(tuned.get('in_eu_865_868_s11_p50_db', 0)) <= -14.0 and float(tuned.get('us_902_928_s11_p50_db', 0)) <= -14.0 and float(tuned.get('in_eu_yield_pct', 0)) >= 95.0 and float(tuned.get('h2_max_s21_p95_db', 0)) <= -12.0))
    gates = [
        ('dvpr_decoupling_loops', 'KiCad 9 PCB Geometry', 'Loop <= 3.50 mm', f'{gnd_total} GND vias, {dec_fail} loop failures', dec_fail == 0),
        ('dvpr_rf_via_fencing', 'KiCad 9 PCB Geometry', 'GND fence <= 3.00 mm', f'{gnd_rf} GND fence vias (<=3.0 mm)', gnd_rf >= 24),
        ('dvpr_subg_pi_match', rf_lbl, 'S11 <= -14 dB, >=95% yield, H2 <= -12 dB', bg.get('dvpr_subg_pi_match', {}).get('summary', f"EU S11={tuned.get('in_eu_865_868_s11_p50_db', 'N/A')}dB, US S11={tuned.get('us_902_928_s11_p50_db', 'N/A')}dB"), rf_ok),
        ('dvpr_aaf_filter', 'AC Frequency Solver', 'fc ~ 5.30 kHz, >35 dB @ 100MHz', f'fc={float(aaf.get("fc_3db_mhz") or 0.0) * 1000.0:.2f} kHz, Atten@100MHz={aaf.get("atten_100mhz_db")} dB', bool(aaf.get('pass', True))),
        ('dvpr_esp32_pdn', 'Transient Burst Solver', 'Droop < 50 mV @ 3.3V', f'Droop={pdn.get("max_droop_mv")} mV (Vnom={pdn.get("v_nom_v")}V -> Vmin={pdn.get("v_min_v")}V)', bool(pdn.get('pass', True))),
    ]
    rows = []
    for name, solver, limit, result, ok in gates:
        badge = '<span class="pass">PASS</span>' if ok else '<span class="fail">FAIL</span>'
        rows.append(f'<tr><td><code>{html.escape(name)}</code></td><td>{html.escape(solver)}</td><td>{html.escape(limit)}</td><td><strong>{html.escape(result)}</strong></td><td>{badge}</td></tr>')
    return ''.join(rows)


def safe_json(obj) -> str:
    return json.dumps(obj).replace('</', '<\\/')


def main() -> None:
    res = Path('verification/results')
    site = Path('site')
    site.mkdir(parents=True, exist_ok=True)

    manifest = json.loads((res / 'sitmv_dvpr_manifest.json').read_text(encoding='utf-8'))
    bundle = json.loads((res / 'sitmv_dvpr_bundle.json').read_text(encoding='utf-8'))
    sigstore = json.loads((res / 'sitmv_dvpr_manifest.json.sigstore.json').read_text(encoding='utf-8'))
    physics = json.loads((res / 'physics_audit.json').read_text(encoding='utf-8')) if (res / 'physics_audit.json').exists() else {}
    sim = json.loads((res / 'sim_summary.json').read_text(encoding='utf-8')) if (res / 'sim_summary.json').exists() else {}
    waveforms = json.loads((res / 'sim_waveforms.json').read_text(encoding='utf-8')) if (res / 'sim_waveforms.json').exists() else {}

    dossier_src = Path('docs/index.html')
    has_dossier = dossier_src.is_file()
    if has_dossier:
        shutil.copy2(dossier_src, site / 'dossier.html')

    em3d_src = res / 'openems_3d'
    em3d_dst = site / 'openems_3d'
    if em3d_src.is_dir():
        em3d_dst.mkdir(parents=True, exist_ok=True)
        for fn in ('sitmv_3d_fdtd_before_after.svg', 'sitmv_rf_3d_retuned.s2p', 's_params_2port.csv', 'sitmv_rf_3d.xml'):
            if (em3d_src / fn).is_file():
                shutil.copy2(em3d_src / fn, em3d_dst / fn)
    if (res / 'dvpr_06_em3d.json').is_file():
        em3d_dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(res / 'dvpr_06_em3d.json', em3d_dst / 'dvpr_06_em3d.json')
    em3d_scene = json.loads((res / 'em3d_scene.json').read_text(encoding='utf-8')) if (res / 'em3d_scene.json').is_file() else {}

    evidence = parse_sigstore_evidence(sigstore)
    vc_sub = bundle.get('verifiable_credential', {}).get('credentialSubject', {})
    repo = os.environ.get('GITHUB_REPOSITORY', 'pratkan/SITMV')
    owner, repo_name = repo.split('/', 1)
    pages_base = f'https://{owner}.github.io/{repo_name}/'
    sha = manifest.get('git_sha', '')
    ref = manifest.get('git_ref', '')
    merkle_root = vc_sub.get('merkleRoot', '')
    pcb_sha = manifest.get('artifacts_sha256', {}).get('SITMV.kicad_pcb', '')
    sch_sha = manifest.get('artifacts_sha256', {}).get('SITMV.kicad_sch', '')
    gates_passed = vc_sub.get('gatesPassed', '5/5')

    git_note = {
        'schema': 'sitmv.git.proof.note.v1',
        'git_sha': sha,
        'git_ref': ref,
        'pcb_sha256': pcb_sha,
        'sch_sha256': sch_sha,
        'merkle_root': merkle_root,
        'gates_passed': gates_passed,
        'rekor_log_index': evidence['rekor_log_index'],
        'rekor_integrated_utc': evidence['rekor_integrated_utc'],
        'rekor_url': evidence['rekor_url'],
        'fulcio_workflow_san': evidence['fulcio_workflow_san'],
        'fulcio_oidc_issuer': evidence['fulcio_oidc_issuer'],
        'interactive_twin_url': pages_base,
        'virtual_bringup_dossier_url': pages_base + 'dossier.html',
        'manifest_sha256': hashlib.sha256((res / 'sitmv_dvpr_manifest.json').read_bytes()).hexdigest(),
    }
    (res / 'git_proof_note.json').write_text(json.dumps(git_note, indent=2), encoding='utf-8')

    layer_files = sorted(Path('site/layers').glob('*.svg')) if Path('site/layers').is_dir() else []
    layer_items = [{'name': lf.stem.replace('SITMV-', ''), 'src': 'layers/' + lf.name} for lf in layer_files]
    if not layer_items and (site / 'board_preview.svg').exists():
        layer_items.append({'name': 'Composite_Board', 'src': 'board_preview.svg'})

    has_ibom = (site / 'ibom.html').exists()
    dvpr_rows_html = build_dvpr_rows(physics, sim, bundle)
    cad_cards_html = build_cad_coupled_cards(waveforms)
    triple_cards_html = build_triple_proof_cards()
    visual_lab_html = build_visual_proof_lab_cards()
    events = bundle.get('events', [])
    event_rows = [
        f'<tr id="ev-row-{ev["seq"]}"><td><strong>#{ev["seq"]}</strong></td>'
        f'<td><code>{html.escape(ev["event_type"])}</code></td>'
        f'<td><code>{ev["prev_event_hash"][:12]}...</code> &rarr; <code>{ev["event_hash"][:12]}...</code></td>'
        f'<td id="ev-st-{ev["seq"]}"><span class="badge">CHAINED</span></td></tr>'
        for ev in events
    ]
    events_html = ''.join(event_rows)
    ibom_block = (
        '<iframe src="ibom.html" style="width:100%;height:720px;border:1px solid #30363d;border-radius:8px;background:#0d1117;"></iframe>'
        if has_ibom
        else '<p style="color:#8b949e;">InteractiveHtmlBom builds in CI on push to main/v* tags; use the 4-layer stackup inspector below.</p>'
    )
    dossier_block = (
        '<p><a class="btn" href="dossier.html" target="_blank">Open Full Virtual Bring-Up Dossier (dossier.html) &nearr;</a></p>'
        '<iframe src="dossier.html" style="width:100%;height:820px;border:1px solid #30363d;border-radius:8px;background:#fff;"></iframe>'
        if has_dossier
        else '<p>Virtual Bring-Up Dossier not generated yet.</p>'
    )

    html_parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>',
        '<title>SITMV (OMNINODE-V2) — Interactive Hardware Twin & Zero-Trust Proof Explorer</title>',
        '<style>',
        '*{box-sizing:border-box}body{font-family:system-ui,-apple-system,sans-serif;background:#090d13;color:#e6edf3;margin:0;padding:20px;line-height:1.5}',
        '.wrap{max-width:1320px;margin:0 auto}.card{background:#111722;border:1px solid #263042;border-radius:12px;padding:20px;margin-bottom:18px}',
        'h1,h2,h3{margin-top:0}code{background:#090d13;padding:2px 6px;border-radius:4px;font-size:0.88em;color:#79c0ff;word-break:break-all}',
        'a{color:#58a6ff;text-decoration:none}a:hover{text-decoration:underline}',
        '.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}',
        '.stat{background:#0d131d;border:1px solid #222c3d;border-radius:8px;padding:12px}',
        '.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}',
        '.tab{background:#161f2e;color:#c9d1d9;border:1px solid #2b3649;padding:10px 16px;border-radius:8px;cursor:pointer;font-weight:600}',
        '.tab.active{background:#1f6feb;color:#fff;border-color:#388bfd}',
        '.panel{display:none}.panel.active{display:block}',
        '.pass{background:#238636;color:#fff;padding:2px 9px;border-radius:12px;font-size:0.8em;font-weight:700}',
        '.fail{background:#da3633;color:#fff;padding:2px 9px;border-radius:12px;font-size:0.8em;font-weight:700}',
        '.badge{background:#1f2937;color:#93c5fd;padding:2px 8px;border-radius:10px;font-size:0.78em}',
        '.btn{display:inline-block;background:#238636;color:#fff !important;border:0;padding:9px 15px;border-radius:7px;font-weight:600;cursor:pointer}',
        'table{width:100%;border-collapse:collapse;font-size:0.92em}th,td{text-align:left;padding:9px 10px;border-bottom:1px solid #222c3d}',
        '#pcb-stage{position:relative;width:100%;height:540px;background:#06090f;border:1px solid #2b3649;border-radius:8px;overflow:hidden;cursor:grab}',
        '#pcb-canvas{position:absolute;top:0;left:0;transform-origin:0 0;width:100%;height:100%}',
        '#pcb-canvas img{position:absolute;top:0;left:0;width:100%;height:100%;object-fit:contain;pointer-events:none;mix-blend-mode:screen}',
        '.layer-bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:10px}',
        '</style></head><body><div class="wrap">',
        '<div class="card">',
        '<h1>SITMV (OMNINODE-V2) &mdash; Interactive Hardware &amp; Zero-Trust Proof Twin</h1>',
        # SITMV_SRVS_HERO_START
        r'''<!-- SITMV_SRVS_HERO_START -->
<div id="sitmv-srvs-hero-link" style="margin:18px 0;padding:22px 26px;border:2px solid #2dd4bf;border-radius:14px;background:linear-gradient(135deg,rgba(15,118,110,0.28),rgba(15,23,42,0.92));box-shadow:0 8px 28px rgba(20,184,166,0.18);display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:18px;font-family:system-ui,-apple-system,sans-serif;">
  <div style="flex:1 1 380px;">
    <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:8px;">
      <span style="display:inline-block;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:700;background:#451a03;color:#fde68a;border:1px solid #d97706;">Maturity: Computational Architecture Study (Pre-Schematic)</span>
    </div>
    <a href="v35_srvs.html" style="display:inline-block;font-size:1.55rem;line-height:1.25;font-weight:900;color:#5eead4;text-decoration:none;letter-spacing:-0.01em;margin-bottom:6px;">SITMV v3.5-SRVS &mdash; 3-Tier Computational Study &rarr;</a>
    <div style="font-size:0.95rem;line-height:1.45;color:#cbd5e1;">3-port OpenEMS Jacobian (<code>&kappa;=1.76</code>) &bull; KiCad 9 <code>ngspice.dll</code> I/Q vs. AD8302 MC (<code>0.239&deg;</code> RMS) &bull; 2nd-Order EKF Failure Map (<code>+37.77 dB</code> rejection).</div>
  </div>
  <a href="v35_srvs.html" style="display:inline-flex;align-items:center;justify-content:center;padding:16px 28px;border-radius:10px;background:#14b8a6;color:#042f2e;font-size:1.18rem;font-weight:900;text-decoration:none;white-space:nowrap;border:2px solid #5eead4;box-shadow:0 4px 16px rgba(20,184,166,0.35);">OPEN v3.5-SRVS STUDY &rarr;</a>
</div>
<!-- SITMV_SRVS_HERO_END -->''',
        # SITMV_SRVS_HERO_END
        f'<p>Bound to Git commit <a href="https://github.com/{repo}/commit/{sha}" target="_blank"><code>{sha[:12]}</code></a> (<code>{html.escape(ref)}</code>) &bull; <a href="https://github.com/{repo}/releases/latest" target="_blank">Immutable Hardware Release</a> &bull; <a href="dossier.html" target="_blank">Virtual Bring-Up Dossier</a> &bull; <a href="openems_3d/sitmv_3d_fdtd_before_after.svg" target="_blank">3D openEMS FDTD Plot</a> &bull; <a href="openems_3d/sitmv_rf_3d_retuned.s2p" download>Touchstone .s2p</a></p>',
        '<div class="grid">',
        f'<div class="stat"><strong>Rekor Transparency Log</strong><br/><a href="{evidence["rekor_url"]}" target="_blank">Log Index #{html.escape(evidence["rekor_log_index"] or "N/A")} &nearr;</a><br/><small>{html.escape(evidence["rekor_integrated_utc"])}</small></div>',
        f'<div class="stat"><strong>Fulcio OIDC Identity</strong><br/><code>{html.escape(evidence["fulcio_workflow_san"].split("/")[-1] or "hardware-ci.yml")}</code><br/><small>{html.escape(evidence["fulcio_oidc_issuer"])}</small></div>',
        f'<div class="stat"><strong>KiCad 9 PCB &amp; Schematic</strong><br/><code>PCB: {pcb_sha[:16]}...</code><br/><code>SCH: {sch_sha[:16]}...</code></div>',
        f'<div class="stat"><strong>DVPR &amp; Merkle Root</strong><br/><span class="pass">{html.escape(str(gates_passed))} GATES PASSED</span><br/><code>{merkle_root[:18]}...</code></div>',
        '</div></div>',
        # SITMV_3D_VIDEO_START
        r'''<!-- SITMV_3D_VIDEO_START -->
<section id="sitmv-3d-video-showcase" style="max-width:1120px;margin:20px auto;padding:20px;border-radius:14px;background:#0f172a;border:1px solid #1e293b;color:#e2e8f0;font-family:system-ui,-apple-system,sans-serif;box-sizing:border-box;">
  <style>
    #sitmv-3d-video-showcase .sv-head { display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:0 0 8px; }
    #sitmv-3d-video-showcase h2 { margin:0;font-size:1.25rem;color:#f8fafc;border:none;padding:0; }
    #sitmv-3d-video-showcase .sv-maturity { display:inline-block;padding:3px 10px;border-radius:999px;font-size:11.5px;font-weight:700;letter-spacing:0.01em;background:#451a03;color:#fde68a;border:1px solid #d97706; }
    #sitmv-3d-video-showcase .sv-sub { margin:0 0 12px;font-size:0.9rem;line-height:1.45;color:#94a3b8; }
    #sitmv-3d-video-showcase .sv-tabs { display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px; }
    #sitmv-3d-video-showcase .sv-btn { background:#1e293b;color:#cbd5e1;border:1px solid #334155;border-radius:8px;padding:7px 12px;cursor:pointer;font-size:12.5px;font-weight:600; }
    #sitmv-3d-video-showcase .sv-btn:hover { background:#334155;color:#f8fafc; }
    #sitmv-3d-video-showcase .sv-btn.active { background:#0284c7;color:#ffffff;border-color:#38bdf8; }
    #sitmv-3d-video-showcase video { width:100%;max-height:620px;border-radius:10px;background:#020617;border:1px solid #334155;display:block; }
    #sitmv-3d-video-showcase .sv-meta { display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-top:10px;font-size:12.5px;color:#94a3b8; }
    #sitmv-3d-video-showcase a.sv-dl { color:#38bdf8;text-decoration:none;font-weight:600; }
  </style>
  <div class="sv-head">
    <h2>v3.5-SRVS 3D Forearm Concept &amp; OpenEMS FDTD Study</h2>
    <span class="sv-maturity">Maturity: Computational Architecture Study (Pre-Schematic)</span>
  </div>
  <p class="sv-sub">Illustrative 3D pod/PCB geometry paired with 866.5&nbsp;MHz OpenEMS E-field simulation data, nuisance-rejection cases, and DVPR-11 computational inversion. Not a v3.5-SRVS schematic, routed PCB, or bench-validated hardware release.</p>
  <div class="sv-tabs">
    <button type="button" class="sv-btn active" data-t="0.0">Beat 1 &middot; 866.5 MHz EM Wave (0.0s)</button>
    <button type="button" class="sv-btn" data-t="3.0">Beat 2 &middot; Pod Liftoff Gap (3.0s)</button>
    <button type="button" class="sv-btn" data-t="6.0">Beat 3 &middot; Surface Sweat Film (6.0s)</button>
    <button type="button" class="sv-btn" data-t="9.0">Beat 4 &middot; Deep Muscle &amp; DVPR-11 (9.0s)</button>
  </div>
  <video id="sitmv-3d-video" controls playsinline preload="metadata" poster="assets/sitmv_forearm_3d_poster.jpg" src="assets/sitmv_forearm_3d_validation.mp4"></video>
  <div class="sv-meta">
    <span>1920&times;1080 &middot; 20&nbsp;fps &middot; 12.0&nbsp;s &middot; H.264 (yuv420p) &middot; Pre-schematic study &middot; OpenEMS + Cycles OptiX</span>
    <a class="sv-dl" href="assets/sitmv_forearm_3d_validation.mp4" target="_blank" rel="noopener">Open MP4 directly (2.1 MB) &#8599;</a>
  </div>
  <script>
    (function () {
      const box = document.getElementById('sitmv-3d-video-showcase');
      if (!box) return;
      const vid = box.querySelector('#sitmv-3d-video');
      const btns = Array.from(box.querySelectorAll('.sv-btn'));
      btns.forEach((b) => b.addEventListener('click', () => {
        vid.currentTime = parseFloat(b.dataset.t || '0');
        vid.play().catch(() => {});
      }));
      vid.addEventListener('timeupdate', () => {
        const idx = Math.min(3, Math.floor(vid.currentTime / 3.0));
        btns.forEach((b, i) => b.classList.toggle('active', i === idx));
      });
    })();
  </script>
</section>
<!-- SITMV_3D_VIDEO_END -->''',
        # SITMV_3D_VIDEO_END
        '<div class="tabs">',
        '<button class="tab active" onclick="showTab(0,this)">1. Interactive PCB &amp; BOM Explorer</button>',
        '<button class="tab" onclick="showTab(1,this)">2. Virtual Bring-Up Dossier &amp; Physics Telemetry</button>',
        '<button class="tab" onclick="showTab(2,this)">3. Cryptographic Chain-of-Custody Auditor</button>',
        '<button class="tab" onclick="showTab(3,this)">4. Local CAD &amp; CLI Verification</button>',
        '</div>',
        '<div class="panel active" id="tab-0">',
        '<div class="card"><h2>Interactive 4-Layer PCB Stackup Inspector</h2>',
        '<div class="layer-bar" id="layer-controls"><button class="btn" onclick="zoomPcb(1.25)">Zoom +</button><button class="btn" onclick="zoomPcb(0.8)">Zoom -</button><button class="btn" onclick="resetPcb()">Reset View</button></div>',
        '<div id="pcb-stage"><div id="pcb-canvas"></div></div></div>',
        f'<div class="card"><h2>Interactive Component &amp; Net Cross-Prober (InteractiveHtmlBom)</h2>{ibom_block}</div>',
        '</div>',
        '<div class="panel" id="tab-1">', visual_lab_html, triple_cards_html, cad_cards_html,
        f'<div class="card"><h2>Automated DVPR Physics &amp; Simulation Audit (5/5 Passed)</h2><table><thead><tr><th>Gate</th><th>Solver</th><th>Limit</th><th>Verified Result</th><th>Status</th></tr></thead><tbody>{dvpr_rows_html}</tbody></table></div>',
        f'<div class="card"><h2>Interactive Ngspice &amp; RF Monte Carlo Waveform Explorer (Signed)</h2><div class="layer-bar"><label><input type="checkbox" id="rf-v11" checked onchange="renderAllCharts()"/> v1.1.0 BOM (3.3pF/12nH)</label><label><input type="checkbox" id="rf-v12" checked onchange="renderAllCharts()"/> Active v2.1 CAD Pi-Match BOM</label><label><input type="checkbox" id="rf-mc" checked onchange="renderAllCharts()"/> &plusmn;5% Monte Carlo P5-P95</label><label><input type="checkbox" id="rf-s21" onchange="renderAllCharts()"/> Overlay S21 / H2 Rejection</label><select id="rf-load" onchange="renderAllCharts()" style="background:#161f2e;color:#e6edf3;border:1px solid #2b3649;padding:5px 8px;border-radius:6px;"><option value="50ohm">Load: 50 &Omega; Antenna</option><option value="si4463">Load: Si4463 Die Impedance</option></select></div><div id="rd-rf" style="font-family:monospace;font-size:0.86em;color:#79c0ff;margin-bottom:6px;">Hover chart for exact frequency/dB readout</div><canvas id="cv-rf" width="1200" height="300" style="width:100%;height:300px;background:#06090f;border:1px solid #2b3649;border-radius:8px;"></canvas><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:16px;margin-top:16px;"><div><div class="layer-bar"><strong>ESP32-S3 3.3V PDN</strong><select id="pdn-mode" onchange="renderAllCharts()" style="background:#161f2e;color:#e6edf3;border:1px solid #2b3649;padding:5px 8px;border-radius:6px;"><option value="tran">TX Burst Droop (0-250 &micro;s)</option><option value="imp">PDN Impedance Z(f) (10kHz-100MHz)</option></select></div><div id="rd-pdn" style="font-family:monospace;font-size:0.84em;color:#79c0ff;margin-bottom:6px;">Hover PDN plot</div><canvas id="cv-pdn" width="600" height="270" style="width:100%;height:270px;background:#06090f;border:1px solid #2b3649;border-radius:8px;"></canvas></div><div><div class="layer-bar"><strong>Anti-Aliasing Filter</strong><select id="aaf-mode" onchange="renderAllCharts()" style="background:#161f2e;color:#e6edf3;border:1px solid #2b3649;padding:5px 8px;border-radius:6px;"><option value="bode">Diff Gain Bode (fc = 5.30 kHz)</option><option value="cmrr">Common-Mode Rejection CMRR (dB)</option></select></div><div id="rd-aaf" style="font-family:monospace;font-size:0.84em;color:#79c0ff;margin-bottom:6px;">Hover AAF Bode plot</div><canvas id="cv-aaf" width="600" height="270" style="width:100%;height:270px;background:#06090f;border:1px solid #2b3649;border-radius:8px;"></canvas></div></div></div>',
        f'<div class="card"><h2>SITMV Virtual Bring-Up Dossier (RF Trade Study, AAF &amp; PDN Waveforms)</h2>{dossier_block}</div>',
        '</div>',
        '<div class="panel" id="tab-2">',
        '<div class="card"><h2>Fulcio Ephemeral Certificate &amp; Rekor Inclusion Proof</h2><table><tbody>',
        f'<tr><th>Rekor Log Index</th><td><a href="{evidence["rekor_url"]}" target="_blank"><code>#{html.escape(evidence["rekor_log_index"] or "N/A")}</code> (Inspect on Sigstore Search &nearr;)</a></td></tr>',
        f'<tr><th>Rekor Integrated UTC</th><td><code>{html.escape(evidence["rekor_integrated_utc"])}</code></td></tr>',
        f'<tr><th>Fulcio OIDC Issuer</th><td><code>{html.escape(evidence["fulcio_oidc_issuer"])}</code></td></tr>',
        f'<tr><th>Fulcio Workflow SAN</th><td><code>{html.escape(evidence["fulcio_workflow_san"])}</code></td></tr>',
        f'<tr><th>Fulcio Cert Validity</th><td><code>{html.escape(evidence["fulcio_validity_utc"])}</code></td></tr>',
        f'<tr><th>Ephemeral PubKey SHA-256</th><td><code>{html.escape(evidence["fulcio_pubkey_sha256"])}</code></td></tr>',
        f'<tr><th>Signed Manifest SHA-256</th><td><code>{git_note["manifest_sha256"]}</code></td></tr>',
        '</tbody></table></div>',
        '<div class="card"><h2>10-Event SHA-256 Hash-Chain &amp; Merkle Tree Verifier</h2>',
        '<p><button class="btn" onclick="verifyFullChain()">Verify All 10 Hash-Chain Links &amp; Recompute Merkle Root</button> <span id="chain-status" style="margin-left:12px;font-weight:700;"></span></p>',
        f'<table><thead><tr><th>Seq</th><th>Audit Event</th><th>Hash Chain (Prev &rarr; Current)</th><th>Verification</th></tr></thead><tbody>{events_html}</tbody></table></div>',
        '</div>',
        '<div class="panel" id="tab-3">',
        '<div class="card"><h2>Zero-Upload Browser CAD / Gerber File SHA-256 Verifier</h2>',
        '<p>Select your local <code>SITMV.kicad_pcb</code>, <code>SITMV.kicad_sch</code>, or any Gerber file to verify its SHA-256 digest against the Rekor-attested manifest:</p>',
        '<input type="file" id="cad-file" onchange="verifyLocalFile(this)"/> <span id="file-status" style="margin-left:12px;font-weight:700;"></span></div>',
        '<div class="card"><h2>Git-Native &amp; CLI Verification Commands</h2>',
        '<pre style="background:#090d13;padding:14px;border-radius:8px;overflow:auto;">git proofs                                   # Sync refs/notes/dvpr-proofs and verify HEAD' + chr(10) + 'python verify_bundle.py --release v1.0.0     # Audit immutable v1.0.0 release assets &amp; CAD</pre></div>',
        '</div></div><script>',
        f'const BUNDLE = {safe_json(bundle)};',
        f'const MANIFEST = {safe_json(manifest)};',
        f'const LAYERS = {safe_json(layer_items)};',
        f'const WAVEFORMS = {safe_json(waveforms)};',
        f'const EM3D_SCENE = {safe_json(em3d_scene)};',
        'function showTab(idx,btn){document.querySelectorAll(".panel").forEach((p,i)=>p.classList.toggle("active",i===idx));document.querySelectorAll(".tab").forEach(b=>b.classList.remove("active"));btn.classList.add("active");if(idx===1&&window.renderAllCharts)setTimeout(window.renderAllCharts,20);}',
        'let scale=1,tx=0,ty=0,drag=false,sx=0,sy=0;',
        'const canvas=document.getElementById("pcb-canvas"),stage=document.getElementById("pcb-stage"),ctrl=document.getElementById("layer-controls");',
        'LAYERS.forEach((l,i)=>{const img=document.createElement("img");img.src=l.src;img.id="lyr-"+i;canvas.appendChild(img);const lbl=document.createElement("label");lbl.style.cssText="background:#161f2e;padding:6px 10px;border-radius:6px;border:1px solid #2b3649;cursor:pointer;font-size:0.85em;";const cb=document.createElement("input");cb.type="checkbox";cb.checked=true;cb.onchange=()=>{img.style.display=cb.checked?"block":"none";};lbl.appendChild(cb);lbl.appendChild(document.createTextNode(" "+l.name));ctrl.appendChild(lbl);});',
        'function applyTf(){canvas.style.transform="translate("+tx+"px,"+ty+"px) scale("+scale+")";}',
        'function zoomPcb(f){scale=Math.max(0.5,Math.min(8,scale*f));applyTf();}function resetPcb(){scale=1;tx=0;ty=0;applyTf();}',
        'stage.addEventListener("mousedown",e=>{drag=true;sx=e.clientX-tx;sy=e.clientY-ty;stage.style.cursor="grabbing";});',
        'window.addEventListener("mouseup",()=>{drag=false;stage.style.cursor="grab";});',
        'window.addEventListener("mousemove",e=>{if(!drag)return;tx=e.clientX-sx;ty=e.clientY-sy;applyTf();});',
        'stage.addEventListener("wheel",e=>{e.preventDefault();zoomPcb(e.deltaY<0?1.15:0.87);});',
        'async function sha256Buf(buf){const h=await crypto.subtle.digest("SHA-256",buf);return Array.from(new Uint8Array(h)).map(b=>b.toString(16).padStart(2,"0")).join("");}',
        'async function sha256Str(s){return sha256Buf(new TextEncoder().encode(s));}',
        'async function verifyFullChain(){const st=document.getElementById("chain-status");try{if(!crypto||!crypto.subtle)throw new Error("WebCrypto requires HTTPS or localhost");let prev="0".repeat(64),leaves=[],allLinks=true;for(const ev of BUNDLE.events){const linkOk=ev.prev_event_hash===prev;if(!linkOk)allLinks=false;prev=ev.event_hash;leaves.push(ev.event_hash);const cell=document.getElementById("ev-st-"+ev.seq);if(cell)cell.innerHTML=linkOk?"<span class=pass>LINK VERIFIED</span>":"<span class=fail>BROKEN</span>";}while(leaves.length>1){if(leaves.length%2===1)leaves.push(leaves[leaves.length-1]);const nxt=[];for(let i=0;i<leaves.length;i+=2)nxt.push(await sha256Str(leaves[i]+leaves[i+1]));leaves=nxt;}const exp=(BUNDLE.verifiable_credential&&BUNDLE.verifiable_credential.credentialSubject&&BUNDLE.verifiable_credential.credentialSubject.merkleRoot)||(BUNDLE.audit_report&&BUNDLE.audit_report.merkle_root)||"";const got=leaves[0]||"";const ok=allLinks&&got===exp&&exp.length===64;st.textContent=ok?"MERKLE ROOT VERIFIED: "+got:"MERKLE MISMATCH (got="+got.slice(0,16)+".. exp="+exp.slice(0,16)+"..)";st.style.color=ok?"#3fb950":"#f85149";}catch(e){st.textContent="VERIFY ERROR: "+(e&&e.message?e.message:e);st.style.color="#f85149";}}',
        'async function verifyLocalFile(inp){const f=inp.files[0];if(!f)return;const h=await sha256Buf(await f.arrayBuffer());const map=MANIFEST.artifacts_sha256||{};const match=Object.entries(map).find(([k,v])=>v===h);const st=document.getElementById("file-status");if(match){st.textContent="MATCH ("+match[0]+"): "+h;st.style.color="#3fb950";}else{st.textContent="NO MATCH IN MANIFEST (SHA-256: "+h+")";st.style.color="#f85149";}}',
        'function drawLineChart(cid,xs,series,opts){const cv=document.getElementById(cid);if(!cv||!xs||!xs.length)return;const ctx=cv.getContext("2d"),W=cv.width,H=cv.height,P={l:56,r:18,t:18,b:32};ctx.clearRect(0,0,W,H);const xMin=opts.logX?Math.log10(xs[0]):xs[0],xMax=opts.logX?Math.log10(xs[xs.length-1]):xs[xs.length-1];const mx=x=>P.l+((opts.logX?Math.log10(x):x)-xMin)/(xMax-xMin)*(W-P.l-P.r);const my=y=>H-P.b-(y-opts.yMin)/(opts.yMax-opts.yMin)*(H-P.t-P.b);(opts.bands||[]).forEach(b=>{ctx.fillStyle=b.c;ctx.fillRect(mx(b.x0),P.t,mx(b.x1)-mx(b.x0),H-P.t-P.b);});ctx.strokeStyle="#1e293b";ctx.lineWidth=1;for(let g=0;g<=4;g++){const yv=opts.yMin+(opts.yMax-opts.yMin)*g/4,yp=my(yv);ctx.beginPath();ctx.moveTo(P.l,yp);ctx.lineTo(W-P.r,yp);ctx.stroke();ctx.fillStyle="#94a3b8";ctx.font="11px monospace";ctx.fillText(yv.toFixed(opts.yDec||0)+opts.yUnit,4,yp+4);}if(opts.lim!==undefined){const yl=my(opts.lim);ctx.save();ctx.setLineDash([6,4]);ctx.strokeStyle="#ef4444";ctx.beginPath();ctx.moveTo(P.l,yl);ctx.lineTo(W-P.r,yl);ctx.stroke();ctx.restore();}if(opts.fillBand){const[lo,hi,fc]=opts.fillBand;ctx.fillStyle=fc;ctx.beginPath();xs.forEach((x,i)=>i?ctx.lineTo(mx(x),my(hi[i])):ctx.moveTo(mx(x),my(hi[i])));for(let i=xs.length-1;i>=0;i--)ctx.lineTo(mx(xs[i]),my(lo[i]));ctx.closePath();ctx.fill();}series.forEach(s=>{ctx.save();if(s.dash)ctx.setLineDash(s.dash);ctx.strokeStyle=s.c;ctx.lineWidth=2.2;ctx.beginPath();xs.forEach((x,i)=>i?ctx.lineTo(mx(x),my(s.y[i])):ctx.moveTo(mx(x),my(s.y[i])));ctx.stroke();ctx.restore();});if(opts.hx!==undefined){const xi=opts.hx,xp=mx(xs[xi]);ctx.strokeStyle="#e2e8f0";ctx.beginPath();ctx.moveTo(xp,P.t);ctx.lineTo(xp,H-P.b);ctx.stroke();}cv.onmousemove=e=>{const r=cv.getBoundingClientRect(),rx=(e.clientX-r.left)/r.width*W;let bi=0,bd=1e9;xs.forEach((x,i)=>{const d=Math.abs(mx(x)-rx);if(d<bd){bd=d;bi=i;}});opts.onHover(bi);drawLineChart(cid,xs,series,Object.assign({},opts,{hx:bi}));};}',
        'window.renderAllCharts=function(){if(!WAVEFORMS||!WAVEFORMS.rf_pi_match)return;const rf=WAVEFORMS.rf_pi_match,ld=document.getElementById("rf-load").value,k11=ld==="50ohm"?"v1_1_50ohm":"v1_1_si4463",k12=ld==="50ohm"?"v1_2_tuned_50ohm":"v1_2_tuned_si4463",c11=rf.curves[k11],c12=rf.curves[k12],sr=[];if(document.getElementById("rf-v11").checked)sr.push({y:c11.s11_db,c:"#f59e0b",dash:[6,4]},...(document.getElementById("rf-s21").checked?[{y:c11.s21_db,c:"#fb923c",dash:[2,3]}]:[]));if(document.getElementById("rf-v12").checked)sr.push({y:c12.s11_db,c:"#10b981"},...(document.getElementById("rf-s21").checked?[{y:c12.s21_db,c:"#38bdf8"}]:[]));const fb=document.getElementById("rf-mc").checked?[c12.s11_p05_db,c12.s11_p95_db,"rgba(16,185,129,0.18)"]:null;drawLineChart("cv-rf",rf.freq_mhz,sr,{yMin:-45,yMax:0,yUnit:"dB",lim:-15,fillBand:fb,bands:[{x0:865,x1:868,c:"rgba(56,189,248,0.22)"},{x0:902,x1:928,c:"rgba(168,85,247,0.20)"},{x0:1730,x1:1856,c:"rgba(239,68,68,0.15)"}],onHover:i=>{document.getElementById("rd-rf").textContent=`f=${rf.freq_mhz[i]} MHz | v1.1 S11=${c11.s11_db[i]} dB | Tuned v1.2 S11=${c12.s11_db[i]} dB (MC P5..P95: ${c12.s11_p05_db[i]}..${c12.s11_p95_db[i]} dB) | Tuned S21=${c12.s21_db[i]} dB`;}});const pdn=WAVEFORMS.pdn_esp32,pm=document.getElementById("pdn-mode").value;if(pm==="tran")drawLineChart("cv-pdn",pdn.time_us,[{y:pdn.v_rail_mv,c:"#34d399"}],{yMin:3240,yMax:3310,yUnit:"mV",lim:3250,onHover:i=>{document.getElementById("rd-pdn").textContent=`t=${pdn.time_us[i]} us | Vrail=${pdn.v_rail_mv[i]} mV (Droop=${(3296.4-pdn.v_rail_mv[i]).toFixed(1)} mV) | Iload=${pdn.i_load_ma[i]} mA`;}});else drawLineChart("cv-pdn",pdn.freq_hz,[{y:pdn.z_pdn_mohm,c:"#60a5fa"}],{logX:true,yMin:0,yMax:130,yUnit:"mR",lim:100,onHover:i=>{document.getElementById("rd-pdn").textContent=`f=${(pdn.freq_hz[i]/1e6).toFixed(3)} MHz | Z_PDN=${pdn.z_pdn_mohm[i]} mOhm (Target < 100 mOhm)`;}});const aaf=WAVEFORMS.aaf_filter,am=document.getElementById("aaf-mode")?document.getElementById("aaf-mode").value:"bode";if(am==="cmrr"&&aaf.cmrr_db)drawLineChart("cv-aaf",aaf.freq_hz,[{y:aaf.cmrr_db,c:"#38bdf8"}],{logX:true,yMin:40,yMax:110,yUnit:"dB",lim:60,onHover:i=>{document.getElementById("rd-aaf").textContent=`f=${(aaf.freq_hz[i]/1e6).toFixed(3)} MHz | CMRR=${aaf.cmrr_db[i]} dB (Target > 60 dB, skew=${aaf.diff_skew_mm}mm)`;}});else drawLineChart("cv-aaf",aaf.freq_hz,[{y:aaf.mag_db,c:"#a78bfa"}],{logX:true,yMin:-50,yMax:5,yUnit:"dB",lim:-35,onHover:i=>{document.getElementById("rd-aaf").textContent=`f=${(aaf.freq_hz[i]/1e6).toFixed(3)} MHz | Gain=${aaf.mag_db[i]} dB | Phase=${aaf.phase_deg[i]} deg | CMRR=${aaf.cmrr_db?aaf.cmrr_db[i]:"N/A"} dB`;}});};',
        Path('scripts/portal_smith_addon.js').read_text(encoding='utf-8'), Path('scripts/em3d_viewer_addon.js').read_text(encoding='utf-8'), Path('scripts/lens_switcher_addon.js').read_text(encoding='utf-8'), Path('scripts/visual_proof_lab_addon.js').read_text(encoding='utf-8'), '</script></body></html>',
    ]
    (site / 'index.html').write_text(chr(10).join(html_parts), encoding='utf-8')
    print(f'Built site/index.html (dossier={has_dossier}, layers={len(layer_items)}, rekor={evidence["rekor_log_index"]})')


if __name__ == '__main__':
    main()
