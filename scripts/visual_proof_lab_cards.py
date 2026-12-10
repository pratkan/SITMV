#!/usr/bin/env python3
"""Render 6 Interactive First-Principles Visual Simulation & Proof Cards for SITMV Portal."""

from __future__ import annotations

import cmath
import json
import math
from pathlib import Path


def _load_s2p_samples(s2p_path: Path, stride: int = 5) -> list[list[float]]:
    if not s2p_path.is_file():
        return []
    scale = 1e9
    fmt = "RI"
    tokens: list[float] = []
    for raw in s2p_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("!")[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            for t in line[1:].upper().split():
                if t in ("HZ", "KHZ", "MHZ", "GHZ"):
                    scale = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}[t]
                elif t in ("RI", "MA", "DB"):
                    fmt = t
            continue
        tokens.extend(float(x) for x in line.split())

    def cplx(a: float, b: float) -> complex:
        if fmt == "RI":
            return complex(a, b)
        if fmt == "MA":
            return cmath.rect(a, math.radians(b))
        return cmath.rect(10.0 ** (a / 20.0), math.radians(b))

    rows: list[list[float]] = []
    for idx, i in enumerate(range(0, len(tokens), 9)):
        if idx % stride != 0 and i + 9 < len(tokens):
            continue
        f_mhz = round((tokens[i] * scale) / 1e6, 2)
        s11 = cplx(tokens[i + 1], tokens[i + 2])
        s21 = cplx(tokens[i + 3], tokens[i + 4])
        s11_db = round(20.0 * math.log10(max(abs(s11), 1e-9)), 3)
        s21_db = round(20.0 * math.log10(max(abs(s21), 1e-9)), 3)
        rows.append([f_mhz, round(s11.real, 5), round(s11.imag, 5), s11_db, s21_db])
    return rows


def build_visual_proof_lab_cards() -> str:
    res = Path("verification/results")
    em_pa_p = res / "audit_em_pa_harmonics.json"
    xd_dfm_p = res / "audit_cross_domain_dfm.json"
    mut_p = res / "mutation_kill_matrix.json"
    if not (em_pa_p.is_file() and xd_dfm_p.is_file() and mut_p.is_file()):
        return ""

    em_pa = json.loads(em_pa_p.read_text(encoding="utf-8"))
    xd_dfm = json.loads(xd_dfm_p.read_text(encoding="utf-8"))
    mut = json.loads(mut_p.read_text(encoding="utf-8"))
    s2p_rows = _load_s2p_samples(res / "openems_3d/sitmv_rf_3d_retuned.s2p", stride=5)

    payload = {
        "s2p": s2p_rows,
        "em_pa": em_pa,
        "xd_dfm": xd_dfm,
        "mutants": mut.get("mutants", []),
    }
    payload_json = json.dumps(payload, separators=(",", ":"))

    mutant_btns = "".join(
        f"<button class='btn vpl-mut-btn' type='button' data-mid='{m['mutant_id']}' "
        f"onclick=\"vplSelectMutant('{m['mutant_id']}')\">{m['mutant_id'].split('_')[0]}</button>"
        for m in mut.get("mutants", [])
    )

    return "".join(
        [
            f"<script id='vpl-data' type='application/json'>{payload_json}</script>",
            "<div class='card lens-card' data-lens='rf ms dfm' style='border-color:#22d3ee;background:linear-gradient(180deg,#0f172a 0%,#0b1220 100%);'>",
            "<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>",
            "<h2 style='margin:0;color:#22d3ee;'>First-Principles Interactive Visual Proof Laboratory (6 Live Physics Engines)</h2>",
            "<span class='pass'>REAL SOLVER TELEMETRY + COUNTERFACTUAL CONTROLS</span></div>",
            "<p style='color:#94a3b8;font-size:0.9em;margin:6px 0 0 0;'>",
            "Every canvas below is driven directly by SITMV&rsquo;s 3D openEMS FDTD Touchstone matrix, KiCad 9.0 PCB polygons, and ngspice nonlinear decks. ",
            "Manipulate physical sliders and fault switches to verify both <strong>symmetric invariant stability</strong> and <strong>asymmetric defect falsification</strong> in real time.</p></div>",

            # 1. Kramers-Kronig Causality & TDR Impulse Canvas
            "<div class='card lens-card' data-lens='rf' style='border-color:#10b981;'>",
            "<h2>Visual Proof 1 — Kramers-Kronig Causality &amp; Time-Domain Impulse Reflectometry (TDR)</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "Inverse Fourier Transform $h(t) = \\mathcal{F}^{-1}\\{S_{11}(\\omega)\\}$ across 400&ndash;1900 MHz (left) and Hilbert/KK causal fit vs. unitary passivity circle (right). ",
            "Drag the slider to inject a <strong>&minus;1.5 ns acausal pre-echo &amp; +0.45 dB active gain spoof</strong>:</p>",
            "<div style='display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px;'>",
            "<label style='color:#e2e8f0;font-size:0.88em;'><strong>Acausal Spoof Injection:</strong> "
            "<input id='vpl-kk-slider' type='range' min='0' max='100' value='0' oninput='vplRenderAll()' style='vertical-align:middle;width:220px;'/> "
            "<span id='vpl-kk-val' style='color:#10b981;font-weight:bold;'>0% (Attested 3D FDTD Nominal)</span></label>",
            "<button class='btn' type='button' onclick=\"document.getElementById('vpl-kk-slider').value=0;vplRenderAll();\">Reset Nominal</button>",
            "<button class='btn' type='button' onclick=\"document.getElementById('vpl-kk-slider').value=100;vplRenderAll();\">Inject Mutant M07 Spoof</button></div>",
            "<canvas id='vpl-canvas-kk' width='960' height='270' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-kk-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",

            # 2. Class-E PA Drain ZVS & FCC Harmonic Spectrum
            "<div class='card lens-card' data-lens='rf' style='border-color:#34d399;'>",
            "<h2>Visual Proof 2 — +20 dBm Class-E PA Drain ZVS Waveform &amp; FCC/ETSI Harmonic Spectrum</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "Time-domain switch drain voltage $V_{\\text{drain}}(t)$ against the 10.5 V Safe Operating Area ceiling (left) and conducted $f_0, 2f_0, 3f_0$ spectrum against regulatory limits (right):</p>",
            "<div style='display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;'>",
            "<button class='btn' type='button' onclick=\"vplSetPaMode('us915')\">US ISM 915.0 MHz (+20 dBm Pi-Trap)</button>",
            "<button class='btn' type='button' onclick=\"vplSetPaMode('eu866')\">EU ISM 866.5 MHz (+14 dBm Pi-Trap)</button>",
            "<button class='btn' type='button' onclick=\"vplSetPaMode('mutant')\">Mutant M08: Unfiltered Series-L Only</button></div>",
            "<canvas id='vpl-canvas-pa' width='960' height='270' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-pa-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",

            # 3. Cross-Domain RF -> AAF ESD Diode Rectification
            "<div class='card lens-card' data-lens='ms rf' style='border-color:#a78bfa;'>",
            "<h2>Visual Proof 3 — Cross-Domain +20 dBm RF &rarr; Differential AAF ESD Rectification Physics</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "ADI MT-096 second-order ESD clamp rectification $I_{\\text{rect}} \\propto (g''_{\\text{hi}} - g''_{\\text{lo}})V_{\\text{RF}}^2$. ",
            "Adjust PCB separation, differential pair skew, guard-via fence, or mid-rail $V_{\\text{CM}}$ symmetry:</p>",
            "<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin-bottom:10px;font-size:0.85em;'>",
            "<label>RF&ndash;AAF Sep: <strong id='vpl-rfi-sep-lbl'>11.14 mm</strong><br/><input id='vpl-rfi-sep' type='range' min='85' max='1200' value='1114' oninput='vplRenderAll()' style='width:100%;'/></label>",
            "<label>Diff Pair Skew: <strong id='vpl-rfi-skew-lbl'>0.172 mm</strong><br/><input id='vpl-rfi-skew' type='range' min='0' max='250' value='17' oninput='vplRenderAll()' style='width:100%;'/></label>",
            "<label>Mid-Rail VCM: <strong id='vpl-rfi-vcm-lbl'>1.650 V</strong><br/><input id='vpl-rfi-vcm' type='range' min='1350' max='1950' value='1650' oninput='vplRenderAll()' style='width:100%;'/></label>",
            "<div style='display:flex;gap:6px;align-items:center;flex-wrap:wrap;'>",
            "<label><input id='vpl-rfi-fence' type='checkbox' checked onchange='vplRenderAll()'/> 48-Via Guard Fence</label>",
            "<button class='btn' type='button' onclick='vplPresetRfi(false)'>Nominal</button>",
            "<button class='btn' type='button' onclick='vplPresetRfi(true)'>Mutant M09</button></div></div>",
            "<canvas id='vpl-canvas-rfi' width='960' height='260' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-rfi-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",

            # 4. Rogue-Wave PDN & MLCC DC-Bias Collapse
            "<div class='card lens-card' data-lens='ms' style='border-color:#60a5fa;'>",
            "<h2>Visual Proof 4 — Rogue-Wave Coherent PDN Anti-Resonance &amp; MLCC DC-Bias Collapse</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "+3V3_DIG impedance profile $|Z_{\\text{PDN}}(f)|$ (left) and transient rail collapse $V_{\\text{DD}}(t)$ during coherent 100.0 MHz anti-resonance + ESP32-S3 DMA + +20 dBm TX burst (right):</p>",
            "<div style='display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;'>",
            "<button class='btn' type='button' onclick=\"vplSetPdnMode('derated')\">Attested DC-Biased Bank (36.15 &mu;F)</button>",
            "<button class='btn' type='button' onclick=\"vplSetPdnMode('naive')\">Naive Un-Derated BOM (69.6 &mu;F Control)</button>",
            "<button class='btn' type='button' onclick=\"vplSetPdnMode('mutant')\">Mutant M05: Omitted 22 &mu;F Bulk MLCC</button></div>",
            "<canvas id='vpl-canvas-pdn' width='960' height='260' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-pdn-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",

            # 5. 0402 Reflow Meniscus Torque & 4L Copper Symmetry
            "<div class='card lens-card' data-lens='dfm' style='border-color:#f472b6;'>",
            "<h2>Visual Proof 5 — 0402 Solder Reflow Meniscus Torque Balance &amp; 4L Copper Symmetry</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "245 &deg;C liquidus reflow wetting torque equilibrium on 0402 RF inductor <code>L1</code> (left) and KiCad 9.0 Shoelace polygon copper area balance across all 4 stackup layers (right):</p>",
            "<div style='display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px;'>",
            "<label style='color:#e2e8f0;font-size:0.88em;'><strong>Pad-2 Copper Pour Asymmetry:</strong> "
            "<input id='vpl-dfm-slider' type='range' min='0' max='133' value='0' oninput='vplRenderAll()' style='vertical-align:middle;width:220px;'/> "
            "<span id='vpl-dfm-val' style='color:#10b981;font-weight:bold;'>0.0% (Symmetric 0.62&times;0.56 mm Pads)</span></label>",
            "<button class='btn' type='button' onclick=\"document.getElementById('vpl-dfm-slider').value=0;vplRenderAll();\">Reset Symmetric</button>",
            "<button class='btn' type='button' onclick=\"document.getElementById('vpl-dfm-slider').value=132;vplRenderAll();\">Inject Mutant M10 Tombstone</button></div>",
            "<canvas id='vpl-canvas-dfm' width='960' height='250' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-dfm-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",

            # 6. Interactive 12-Mutant Fault-Injection Console
            "<div class='card lens-card' data-lens='rf ms dfm' style='border-color:#f59e0b;'>",
            "<h2>Visual Proof 6 — Interactive 12-Mutant Adversarial Fault-Injection Console (10-Gate Stress Map)</h2>",
            "<p style='color:#94a3b8;font-size:0.88em;margin-top:0;'>",
            "Click any adversarial defect (<code>M01</code>&ndash;<code>M12</code>) or run an automated cascade sweep to inspect how each physical defect breaches its normalized gate limit (&gt; 1.00&times; red threshold):</p>",
            "<div style='display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;'>",
            "<button class='btn' type='button' onclick=\"vplSelectMutant('NOMINAL')\">NOMINAL BASELINE</button>",
            f"{mutant_btns}",
            "<button class='btn' type='button' style='border-color:#f59e0b;color:#fbbf24;' onclick='vplSweepMutants()'>Auto-Sweep All 12 Mutants</button></div>",
            "<canvas id='vpl-canvas-mut' width='960' height='280' style='width:100%;height:auto;border:1px solid #1e293b;border-radius:8px;background:#070d19;'></canvas>",
            "<div id='vpl-mut-readout' style='margin-top:8px;font-family:monospace;font-size:0.86em;color:#38bdf8;'></div></div>",
        ]
    )
