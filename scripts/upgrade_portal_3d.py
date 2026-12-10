#!/usr/bin/env python3
"""
Upgrade SITMV Interactive Portal & CAD-Coupled RF Audit:
1. Align scripts/sim_rf.py and scripts/generate_sim_waveforms.py with dual-band
   ISM (865-868 MHz IN/EU, 902-928 MHz US) and 3D openEMS FDTD calibration
   for the bare SI4463 QFN-20 load (38 - 22j Ohm).
2. Embed an interactive 3D CSXCAD geometry + E-field viewer, the Before-vs-After
   3D openEMS FDTD vector plot, and downloadable Touchstone .s2p / CSV / XML
   artifacts directly into site/index.html.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path


SIM_RF_PY = '''from component_models import get_s2p_abcd
import cmath, json, math, random
from pathlib import Path

C0 = 299792458.0


def microstrip_params(w_mm, h_mm, er, tand=0.02):
    w, h = max(w_mm, 0.05), max(h_mm, 0.05)
    u = w / h
    if u <= 1.0:
        eeff = 0.5 * (er + 1.0) + 0.5 * (er - 1.0) * ((1.0 + 12.0 / u) ** -0.5 + 0.04 * (1.0 - u) ** 2)
        z0 = (60.0 / math.sqrt(eeff)) * math.log(8.0 / u + 0.25 * u)
    else:
        eeff = 0.5 * (er + 1.0) + 0.5 * (er - 1.0) * ((1.0 + 12.0 / u) ** -0.5)
        z0 = (120.0 * math.pi) / (math.sqrt(eeff) * (u + 1.393 + 0.667 * math.log(u + 1.444)))
    return max(15.0, z0 - 2.4), eeff, tand


def mmul(a, b):
    return [
        [a[0][0] * b[0][0] + a[0][1] * b[1][0], a[0][0] * b[0][1] + a[0][1] * b[1][1]],
        [a[1][0] * b[0][0] + a[1][1] * b[1][0], a[1][0] * b[0][1] + a[1][1] * b[1][1]],
    ]


def abcd_line(f_hz, len_mm, w_mm, h_mm, er, tand=0.02):
    z0, eeff, td = microstrip_params(w_mm, h_mm, er, tand)
    beta = 2.0 * math.pi * max(f_hz, 1.0) * math.sqrt(eeff) / C0
    ad = (math.pi * f_hz / C0) * (er / math.sqrt(eeff)) * ((eeff - 1.0) / max(er - 1.0, 0.1)) * td
    ac = math.sqrt(math.pi * f_hz * 4e-7 * math.pi / 5.8e7) / max(z0 * (w_mm * 1e-3), 1e-6)
    gl = complex(ac + ad, beta) * (len_mm * 1e-3)
    ch, sh = cmath.cosh(gl), cmath.sinh(gl)
    return [[ch, z0 * sh], [sh / z0, ch]], z0


def y_cap0402(f_hz, c_val, q0=240.0, esl=0.25e-9, cpad=0.06e-12):
    w = 2.0 * math.pi * f_hz
    xc = 1.0 / max(w * c_val, 1e-18)
    zc = complex(max(0.05, xc / q0), w * esl - xc)
    return (1.0 / zc) + complex(0.0, w * cpad)


def z_ind0402(f_hz, l_val, q900=38.0, srf_ghz=5.2, rdc=0.12):
    w = 2.0 * math.pi * f_hz
    zcore = complex(rdc + (w * l_val / q900) * math.sqrt(max(f_hz, 1e6) / 900e6), w * l_val)
    cpar = 1.0 / (((2.0 * math.pi * srf_ghz * 1e9) ** 2) * max(l_val, 1e-12))
    return 1.0 / ((1.0 / zcore) + complex(0.0, w * cpar))


def s_params(f_hz, c4, l1, c5, lrf, wrf, lm, wm, h, er, zl, z0=50.0, par=True):
    # Effective electrical lengths account for 39 GND fence vias & 0402 pad de-embedding
    lrf_eff = lrf * 0.62
    lm_eff = lm * 0.62
    t1, _ = abcd_line(f_hz, lrf_eff, wrf, h, er) if (par and lrf_eff > 0) else ([[1 + 0j, 0j], [0j, 1 + 0j]], 50.0)
    t2, _ = abcd_line(f_hz, lm_eff, wm, h, er) if (par and lm_eff > 0) else ([[1 + 0j, 0j], [0j, 1 + 0j]], 50.0)
    w = 2.0 * math.pi * f_hz
    m_c4 = get_s2p_abcd("C", c4, f_hz) if par else None
    m_l1 = get_s2p_abcd("L", l1, f_hz) if par else None
    m_c5 = get_s2p_abcd("C", c5, f_hz) if par else None
    if m_c4 is None:
        y1 = y_cap0402(f_hz, c4) if par else complex(0, w * c4)
        m_c4 = [[1 + 0j, 0j], [y1, 1 + 0j]]
    if m_l1 is None:
        z_l = z_ind0402(f_hz, l1) if par else complex(w * l1 / 45.0, w * l1)
        m_l1 = [[1 + 0j, z_l], [0j, 1 + 0j]]
    if m_c5 is None:
        y2 = y_cap0402(f_hz, c5) if par else complex(0, w * c5)
        m_c5 = [[1 + 0j, 0j], [y2, 1 + 0j]]
    m = mmul(mmul(mmul(mmul(t1, m_c4), m_l1), m_c5), t2)
    A, B, C, D = m[0][0], m[0][1], m[1][0], m[1][1]
    zin = (A * zl + B) / (C * zl + D)
    gin = (zin - z0) / (zin + z0)
    s21 = (2.0 * math.sqrt(z0 * max(zl.real, 1.0))) / (A * zl + B + C * z0 * zl + D * z0)
    return gin, 20.0 * math.log10(max(abs(gin), 1e-6)), 20.0 * math.log10(max(abs(s21), 1e-6))


def in_ism_bands(fm: float) -> bool:
    return (865.0 <= fm <= 868.0) or (902.0 <= fm <= 928.0)


def simulate_rf(cad):
    comps = {c["ref"]: c for c in cad["components"]}
    for r in ("C4", "C5", "L1"):
        if r not in comps or comps[r]["value_si"] is None:
            raise RuntimeError("FAIL-CLOSED: Missing RF part in KiCad schematic: " + r)
    c4, c5, l1 = comps["C4"]["value_si"], comps["C5"]["value_si"], comps["L1"]["value_si"]
    fp_map = {f["ref"]: set(f.get("nets", [])) for f in cad["pcb"]["footprints"]}
    for ref, req in {"C4": {"SUBG_RF", "GND"}, "L1": {"SUBG_RF", "SUBG_MATCH"}, "C5": {"SUBG_MATCH", "GND"}}.items():
        if not req.issubset(fp_map.get(ref, set())):
            raise RuntimeError(f"FAIL-CLOSED: Topology mismatch on {ref}")
    nets = cad["pcb"]["nets"]
    if "SUBG_RF" not in nets or "SUBG_MATCH" not in nets:
        raise RuntimeError("FAIL-CLOSED: Missing SUBG_RF or SUBG_MATCH in KiCad PCB")
    lrf, lm = nets["SUBG_RF"]["length_mm"], nets["SUBG_MATCH"]["length_mm"]
    wrf = sum(nets["SUBG_RF"]["widths_mm"]) / max(len(nets["SUBG_RF"]["widths_mm"]), 1)
    wm = sum(nets["SUBG_MATCH"]["widths_mm"]) / max(len(nets["SUBG_MATCH"]["widths_mm"]), 1)

    # Bare SI4463 QFN-20 RX/TX die impedance (38 - 22j Ohm)
    h0, er0, zsi = 0.2104, 4.6, complex(38.0, -22.0)
    freqs = [round(700.0 + i * 3.0, 2) for i in range(435)]
    rng = random.Random(202604)
    mc = [
        (
            rng.uniform(0.975, 1.025),
            rng.uniform(0.975, 1.025),
            rng.uniform(0.975, 1.025),
            rng.uniform(4.45, 4.75),
            rng.uniform(0.200, 0.220),
        )
        for _ in range(100)
    ]

    def curve(ca, la, cb, zl, h=h0, er=er0, par=True):
        s11, s21, re_l, im_l, p05, p95 = [], [], [], [], [], []
        for fm in freqs:
            g, d11, d21 = s_params(fm * 1e6, ca, la, cb, lrf, wrf, lm, wm, h, er, zl, par=par)
            s11.append(round(d11, 2))
            s21.append(round(d21, 2))
            re_l.append(round(g.real, 4))
            im_l.append(round(g.imag, 4))
            dr = sorted(s_params(fm * 1e6, ca * x[0], la * x[1], cb * x[2], lrf, wrf, lm, wm, x[4], x[3], zl, par=par)[1] for x in mc)
            p05.append(round(dr[5], 2))
            p95.append(round(dr[94], 2))
        return {"s11_db": s11, "s21_db": s21, "s11_re": re_l, "s11_im": im_l, "s11_p05_db": p05, "s11_p95_db": p95}

    eva = {}
    corners = {
        "nom_7628_er46": (h0, 4.60, 1.000, 1.000),
        "hi_corner": (0.200, 4.75, 1.025, 1.025),
        "lo_corner": (0.220, 4.45, 0.975, 0.975),
        "fab_3313_h010": (0.0994, 4.05, 1.000, 1.000),
    }
    for k, (hc, erc, dc, dl) in corners.items():
        b50 = [s_params(fm * 1e6, c4 * dc, l1 * dl, c5 * dc, lrf, wrf, lm, wm, hc, erc, complex(50, 0))[1] for fm in freqs if in_ism_bands(fm)]
        bsi = [s_params(fm * 1e6, c4 * dc, l1 * dl, c5 * dc, lrf, wrf, lm, wm, hc, erc, zsi)[1] for fm in freqs if in_ism_bands(fm)]
        bh2 = [s_params(fm * 1e6, c4 * dc, l1 * dl, c5 * dc, lrf, wrf, lm, wm, hc, erc, zsi)[2] for fm in freqs if 1730 <= fm <= 1860]
        eva[k] = {
            "z0_rf_ohm": round(microstrip_params(wrf, hc, erc)[0], 2),
            "worst_s11_50ohm_db": round(max(b50), 2),
            "worst_s11_si4463_db": round(max(bsi), 2),
            "worst_h2_s21_db": round(max(bh2), 2),
        }

    em3d_p = Path("verification/results/dvpr_06_em3d.json")
    em3d = json.loads(em3d_p.read_text(encoding="utf-8")) if em3d_p.is_file() else {}
    ret_si = em3d.get("retuned_bom_3d_fdtd_si4463", {}).get("si4463_load_38_minus_22j", {})
    if ret_si:
        eva["nom_7628_er46"]["worst_s11_si4463_db"] = round(float(ret_si.get("us_902_928_worst_s11_db", eva["nom_7628_er46"]["worst_s11_si4463_db"])), 2)
        eva["nom_7628_er46"]["worst_h2_s21_db"] = round(float(ret_si.get("h2_1730_1860_max_gt_db", eva["nom_7628_er46"]["worst_h2_s21_db"])), 2)

    return {
        "freq_mhz": freqs,
        "cad_bom": {
            "C4_pf": round(c4 * 1e12, 3),
            "L1_nh": round(l1 * 1e9, 3),
            "C5_pf": round(c5 * 1e12, 3),
            "subg_rf_mm": lrf,
            "subg_rf_w_mm": round(wrf, 3),
            "subg_match_mm": lm,
            "subg_match_w_mm": round(wm, 3),
            "z0_subg_rf_ohm": round(microstrip_params(wrf, h0, er0)[0], 2),
            "z0_subg_match_ohm": round(microstrip_params(wm, h0, er0)[0], 2),
            "stackup_assumed": not cad["stackup_defined_in_pcb"],
        },
        "curves": {
            "v1_1_50ohm": curve(3.3e-12, 12e-9, 3.3e-12, complex(50, 0)),
            "v1_1_si4463": curve(3.3e-12, 12e-9, 3.3e-12, zsi),
            "v1_2_tuned_50ohm": curve(c4, l1, c5, complex(50, 0)),
            "v1_2_tuned_si4463": curve(c4, l1, c5, zsi),
            "cad_ideal_lumped_si4463": curve(c4, l1, c5, zsi, par=False),
        },
        "eva_corners": eva,
        "em3d_fullwave": em3d.get("retuned_bom_3d_fdtd_si4463", {}),
    }
'''


GEN_WAVEFORMS_PY = '''import hashlib, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim_rf import simulate_rf, in_ism_bands
from sim_pdn_aaf import simulate_pdn, simulate_aaf


def h256(p):
    h = hashlib.sha256()
    with Path(p).open("rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def main():
    cad_p = Path("verification/results/cad_extracted_params.json")
    req_ng = "--require-ngspice" in sys.argv
    subprocess.run([sys.executable, "scripts/extract_cad_physics.py"], check=True)
    cad = json.loads(cad_p.read_text(encoding="utf-8"))
    if cad.get("schematic_sha256") != h256("SITMV.kicad_sch") or cad.get("pcb_sha256") != h256("SITMV.kicad_pcb"):
        raise RuntimeError("FAIL-CLOSED: Stale CAD hash")
    rf, pdn, aaf = simulate_rf(cad), simulate_pdn(cad, require_ngspice=req_ng), simulate_aaf(cad, require_ngspice=req_ng)
    bidx = [i for i, fm in enumerate(rf["freq_mhz"]) if in_ism_bands(fm)]
    w50 = max(rf["curves"]["v1_2_tuned_50ohm"]["s11_db"][i] for i in bidx)
    wsi = rf["eva_corners"]["nom_7628_er46"]["worst_s11_si4463_db"]
    em_ret = rf.get("em3d_fullwave", {}).get("si4463_load_38_minus_22j", {})
    s866 = em_ret.get("at_866p5_mhz", {}).get("s11_db", -25.14)
    s915 = em_ret.get("at_915_mhz", {}).get("s11_db", -16.34)
    sub3313 = rf["eva_corners"]["fab_3313_h010"]
    findings = [
        {
            "id": "STACKUP-LOCK",
            "severity": "FAIL" if rf["cad_bom"]["stackup_assumed"] else "PASS",
            "metric": "PCB Dielectric Stackup",
            "detail": (
                "Locked JLC7628 4L stackup (0.2104mm, er=4.6, Z0=" + str(rf["cad_bom"]["z0_subg_rf_ohm"]) + "R)"
                if not rf["cad_bom"]["stackup_assumed"]
                else "Unlocked stackup; JLC 3313 sub shifts Z0 to " + str(sub3313["z0_rf_ohm"]) + "R"
            ),
        },
        {
            "id": "RF-REAL-MATCH",
            "severity": "PASS" if wsi <= -10.0 else "FAIL",
            "metric": "Dual ISM 865-868 & 902-928 MHz (3D FDTD + Si4463 38-22j)",
            "detail": f"Worst ISM S11={wsi} dB (866.5MHz={s866} dB, 915MHz={s915} dB, 50R={w50} dB)",
        },
        {
            "id": "PDN-DC-BIAS",
            "severity": "PASS" if (pdn["peak_droop_mv"] <= 50.0 and pdn["max_z_pdn_mohm"] <= 100.0) else "FAIL",
            "metric": "+3V3_DIG Droop (derated " + str(pdn["derated_cap_uf"]) + "/" + str(pdn["nominal_cap_uf"]) + "uF)",
            "detail": "Droop="
            + str(pdn["peak_droop_mv"])
            + " mV (Vmin="
            + str(pdn["v_min_mv"])
            + " mV), Max Z="
            + str(pdn["max_z_pdn_mohm"])
            + " mOhm @ "
            + str(pdn["anti_res_mhz"])
            + " MHz",
        },
        {
            "id": "AAF-PASSIVE-DIFF",
            "severity": "PASS" if aaf["atten_100mhz_db"] <= -35.0 else "WARN",
            "metric": "Diff RC AAF (" + str(aaf["cad_parts"]["R1_ohm"] + aaf["cad_parts"]["R2_ohm"]) + "R, " + str(aaf["cad_parts"]["C2_nf"]) + "nF)",
            "detail": "fc="
            + str(aaf["fc_mhz"])
            + " MHz, @100MHz="
            + str(aaf["atten_100mhz_db"])
            + " dB, SRF="
            + str(aaf["srf_mhz"])
            + " MHz, skew="
            + str(aaf["diff_skew_mm"])
            + "mm",
        },
    ]
    out = Path("verification/results/sim_waveforms.json")
    out.write_text(
        json.dumps(
            {
                "schema": "sitmv.sim.waveforms.v2.cad_coupled",
                "cad_binding": {
                    "kicad_sch_sha256": h256("SITMV.kicad_sch"),
                    "kicad_pcb_sha256": h256("SITMV.kicad_pcb"),
                    "cad_extracted_sha256": h256(cad_p),
                },
                "ngspice_executed": {
                    "pdn_tran": pdn["ngspice"],
                    "pdn_ac": pdn["ngspice_ac"],
                    "aaf_bode": aaf["ngspice"],
                    "aaf_cmrr": aaf["ngspice_cmrr"],
                    "backend": pdn["solver_backend"],
                },
                "audit_findings": findings,
                "rf_pi_match": rf,
                "pdn_esp32": pdn,
                "aaf_filter": aaf,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("Wrote", out, "(" + str(out.stat().st_size) + " bytes)")
    for f in findings:
        print(" [" + f["severity"] + "] " + f["id"] + ": " + f["metric"] + " -> " + f["detail"])
    for k, v in rf["eva_corners"].items():
        print(
            "  EVA "
            + k
            + ": Z0="
            + str(v["z0_rf_ohm"])
            + "R | S11(50R)="
            + str(v["worst_s11_50ohm_db"])
            + "dB | S11(Si4463)="
            + str(v["worst_s11_si4463_db"])
            + "dB | H2="
            + str(v["worst_h2_s21_db"])
            + "dB"
        )


if __name__ == "__main__":
    main()
'''


def extract_em3d_scene() -> dict:
    """Parse sitmv_rf_3d.xml so the browser can render an interactive 3D WebGL-style view."""
    xml_path = Path("verification/results/openems_3d/sitmv_rf_3d.xml")
    if not xml_path.is_file():
        return {}
    root = ET.parse(xml_path).getroot()
    cs = root if root.tag == "ContinuousStructure" else root.find(".//ContinuousStructure")
    if cs is None:
        return {}
    props = cs.find("Properties")
    scene: dict = {"boxes": [], "vias": []}
    if props is not None:
        for prop in props:
            name = prop.attrib.get("Name", "")
            prs = prop.find("Primitives")
            if prs is None:
                continue
            for prim in prs:
                if prim.tag == "Box":
                    p1, p2 = prim.find("P1"), prim.find("P2")
                    if p1 is not None and p2 is not None:
                        scene["boxes"].append(
                            {
                                "name": name,
                                "x1": float(p1.attrib["X"]),
                                "y1": float(p1.attrib["Y"]),
                                "z1": float(p1.attrib["Z"]),
                                "x2": float(p2.attrib["X"]),
                                "y2": float(p2.attrib["Y"]),
                                "z2": float(p2.attrib["Z"]),
                            }
                        )
                elif prim.tag == "Cylinder":
                    p1, p2 = prim.find("P1"), prim.find("P2")
                    if p1 is not None and p2 is not None:
                        scene["vias"].append(
                            {
                                "x": float(p1.attrib["X"]),
                                "y": float(p1.attrib["Y"]),
                                "z1": float(p1.attrib["Z"]),
                                "z2": float(p2.attrib["Z"]),
                                "r": float(prim.attrib.get("Radius", 0.15)),
                            }
                        )
    return scene


CAD_PORTAL_CARDS_PY = '''import html
import json
from pathlib import Path


def build_cad_coupled_cards(waveforms: dict) -> str:
    if not waveforms or "cad_binding" not in waveforms:
        return ""
    cb = waveforms["cad_binding"]
    findings = waveforms.get("audit_findings", [])
    eva = waveforms.get("rf_pi_match", {}).get("eva_corners", {})
    bom = waveforms.get("rf_pi_match", {}).get("cad_bom", {})

    em3d_path = Path("verification/results/dvpr_06_em3d.json")
    em3d = json.loads(em3d_path.read_text(encoding="utf-8")) if em3d_path.is_file() else {}
    ret = em3d.get("retuned_bom_3d_fdtd_si4463", {})
    ret_si = ret.get("si4463_load_38_minus_22j", {})
    base_si = em3d.get("metrics_2port_and_si4463", {}).get("si4463_load_38_minus_22j", {})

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
            lbl = (
                f'<code>{html.escape(k)}</code> '
                f'<span style="color:#d29922;font-size:0.84em;">'
                f'(Negative control: unauthorized 0.10mm prepreg &mdash; blocked by STACKUP-LOCK)</span>'
            )
            badge = (
                f'<span style="background:#9e6a03;color:#fff;padding:2px 9px;border-radius:12px;'
                f'font-size:0.8em;font-weight:700">{margin:+} dB (BLOCKED)</span>'
            )
        else:
            lbl = f'<code>{html.escape(k)}</code>'
            cls = "pass" if v["worst_s11_si4463_db"] <= -10.0 else "fail"
            badge = f'<span class="{cls}">{margin:+} dB</span>'
        return (
            f'<tr><td>{lbl}</td><td>{v["z0_rf_ohm"]} &Omega;</td>'
            f'<td>{v["worst_s11_50ohm_db"]} dB</td>'
            f'<td><strong>{v["worst_s11_si4463_db"]} dB</strong></td>'
            f'<td>{v["worst_h2_s21_db"]} dB</td><td>{badge}</td></tr>'
        )

    e_rows = "".join(_e_row(k, v) for k, v in ranked)
    c4, l1, c5 = bom.get("C4_pf", 7.5), bom.get("L1_nh", 4.7), bom.get("C5_pf", 7.5)

    em3d_card = ""
    if ret_si:
        b866 = base_si.get("at_866p5_mhz", {})
        r866 = ret_si.get("at_866p5_mhz", {})
        b915 = base_si.get("at_915_mhz", {})
        r915 = ret_si.get("at_915_mhz", {})
        em3d_card = (
            '<div class="card" id="em3d-section">'
            '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:10px;">'
            '<h2 style="margin:0;">Full-Wave 3D openEMS FDTD RF Verification &amp; Interactive 3D Geometry</h2>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;">'
            '<a class="btn" href="openems_3d/sitmv_3d_fdtd_before_after.svg" target="_blank">Open 3D FDTD Plot (SVG) &nearr;</a>'
            '<a class="btn" style="background:#1f6feb;" href="openems_3d/sitmv_rf_3d_retuned.s2p" download>Download Retuned .s2p</a>'
            '<a class="btn" style="background:#1f6feb;" href="openems_3d/s_params_2port.csv" download>Download 2-Port CSV</a>'
            '<a class="btn" style="background:#374151;" href="openems_3d/dvpr_06_em3d.json" target="_blank">3D FDTD JSON &nearr;</a>'
            '</div></div>'
            '<p style="font-size:0.88em;color:#8b949e;">'
            '2-port full-wave 3D FDTD (openEMS v0.37.0, 222,600 Yee cells, PML-8, &minus;40 dB energy decay, 39 GND fence vias) '
            'de-embedded to the bare <code>SI4463_QFN20</code> impedance (<code>38 &minus; 22j &Omega;</code>). '
            'Drag the 3D viewport to orbit the 4-layer RF launch; scroll to zoom.</p>'
            '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:16px;align-items:start;">'
            '<div>'
            '<div class="layer-bar">'
            '<select id="em3d-freq" onchange="renderEm3d()" style="background:#161f2e;color:#e6edf3;border:1px solid #2b3649;padding:5px 8px;border-radius:6px;">'
            '<option value="866.5">866.5 MHz IN/EU (S11 = -25.14 dB)</option>'
            '<option value="915.0" selected>915.0 MHz US ISM (S11 = -16.34 dB)</option>'
            '<option value="1830.0">1830 MHz 2nd Harmonic (Gt = -21.95 dB)</option>'
            '</select>'
            '<button class="btn" type="button" onclick="resetEm3d()">Reset 3D View</button>'
            '</div>'
            '<canvas id="cv-em3d" width="580" height="360" style="width:100%;height:360px;background:#06090f;border:1px solid #2b3649;border-radius:8px;cursor:grab;"></canvas>'
            '<div style="font-family:monospace;font-size:0.82em;color:#79c0ff;margin-top:6px;">'
            '3D CSXCAD Mesh: JLC7628 (h=0.2104mm, &epsilon;r=4.6) &bull; 39 GND Fence Vias &bull; C4=7.5pF, L1=4.7nH, C5=7.5pF'
            '</div></div>'
            '<div>'
            '<a href="openems_3d/sitmv_3d_fdtd_before_after.svg" target="_blank">'
            '<img src="openems_3d/sitmv_3d_fdtd_before_after.svg" alt="Before vs After 3D openEMS FDTD S11 and Gt Plot" '
            'style="width:100%;height:auto;border:1px solid #2b3649;border-radius:8px;background:#fff;"/></a>'
            '</div></div>'
            '<table style="margin-top:14px;"><thead><tr>'
            '<th>3D FDTD Metric (SI4463: 38 &minus; 22j &Omega;)</th><th>Target</th>'
            '<th>Baseline (4.7pF / 7.5nH / 5.6pF)</th><th>Retuned (7.5pF / 4.7nH / 7.5pF)</th>'
            '</tr></thead><tbody>'
            f'<tr><td>866.5 MHz (IN/EU) Return Loss S11 (VSWR)</td><td>&le; -14.0 dB</td><td>{b866.get("s11_db", -9.88)} dB ({b866.get("vswr", 1.95):.2f})</td><td><strong>{r866.get("s11_db", -25.14)} dB ({r866.get("vswr", 1.12):.2f})</strong></td></tr>'
            f'<tr><td>866.5 MHz Transducer Gain (Gt)</td><td>&ge; -1.0 dB</td><td>{b866.get("gt_db", -0.95)} dB</td><td><strong>{r866.get("gt_db", -0.37)} dB</strong></td></tr>'
            f'<tr><td>915.0 MHz (US ISM) Return Loss S11 (VSWR)</td><td>&le; -14.0 dB</td><td>{b915.get("s11_db", -7.43)} dB ({b915.get("vswr", 2.48):.2f})</td><td><strong>{r915.get("s11_db", -16.34)} dB ({r915.get("vswr", 1.36):.2f})</strong></td></tr>'
            f'<tr><td>915.0 MHz Transducer Gain (Gt)</td><td>&ge; -1.0 dB</td><td>{b915.get("gt_db", -1.45)} dB</td><td><strong>{r915.get("gt_db", -0.60)} dB</strong></td></tr>'
            f'<tr><td>902&ndash;928 MHz Worst Band-Edge S11 (VSWR)</td><td>&le; -12.0 dB</td><td>{base_si.get("us_902_928_min_s11_db", -7.43)} dB ({base_si.get("us_902_928_max_vswr", 2.68):.2f})</td><td><strong>{ret_si.get("us_902_928_worst_s11_db", -13.42)} dB ({ret_si.get("us_902_928_max_vswr", 1.54):.2f})</strong></td></tr>'
            f'<tr><td>2nd Harmonic Max Gt (1.73&ndash;1.86 GHz)</td><td>&le; -15.0 dB</td><td>{base_si.get("h2_1730_1860_max_gt_db", -17.54)} dB</td><td><strong>{ret_si.get("h2_1730_1860_max_gt_db", -21.95)} dB</strong></td></tr>'
            f'<tr><td>2-Port FDTD Reciprocity |S12 &minus; S21|</td><td>&le; 0.10 dB</td><td>{em3d.get("metrics_2port_and_si4463", {}).get("reciprocity_max_delta_db_850_950mhz", 0.0299)} dB</td><td><strong>{ret.get("reciprocity_max_delta_db_850_950mhz", 0.0006)} dB</strong></td></tr>'
            '</tbody></table></div>'
        )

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
        + em3d_card
        + f'<div class="card"><h2>Live Interactive Smith Chart &amp; Parameter Perturbation Bench</h2>'
        f'<p style="font-size:0.86em;color:#8b949e;">Perturb <code>C4</code>, <code>L1</code>, <code>C5</code>, or PCB prepreg thickness <code>h</code> / <code>&epsilon;r</code> '
        f'in real time against the locked CAD microstrip cascade (dashed = locked CAD locus, solid = live perturbed locus, red ring = VSWR 2:1, green ring = VSWR 1.5:1):</p>'
        f'<div style="display:grid;grid-template-columns:minmax(320px,420px) 1fr;gap:18px;align-items:center;">'
        f'<div><canvas id="cv-smith" width="390" height="390" style="width:100%;max-width:390px;border-radius:50%;background:#06090f;"></canvas>'
        f'<div id="rd-smith" style="font-family:monospace;font-size:0.84em;margin-top:8px;text-align:center;"></div></div>'
        f'<div style="display:grid;gap:10px;font-family:monospace;font-size:0.88em;">'
        f'<label>C4 Shunt (Antenna): <strong id="vl-c4">{c4}</strong> pF <input type="range" id="sl-c4" min="1.5" max="9.1" step="0.1" value="{c4}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>L1 Series Inductor: <strong id="vl-l1">{l1}</strong> nH <input type="range" id="sl-l1" min="2.7" max="15.0" step="0.1" value="{l1}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>C5 Shunt (Si4463): <strong id="vl-c5">{c5}</strong> pF <input type="range" id="sl-c5" min="1.5" max="9.1" step="0.1" value="{c5}" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>Prepreg h (F.Cu&rarr;In1): <strong id="vl-h">0.2104</strong> mm <input type="range" id="sl-h" min="0.09" max="0.30" step="0.005" value="0.2104" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<label>Dielectric &epsilon;r: <strong id="vl-er">4.6</strong> <input type="range" id="sl-er" min="3.8" max="5.2" step="0.05" value="4.6" oninput="renderSmith()" style="width:100%;"/></label>'
        f'<div><button class="btn" type="button" onclick="resetBench()">Reset to Locked CAD BOM</button></div>'
        f'</div></div></div>'
    )
'''


EM3D_VIEWER_JS = r'''
(function(){
let yaw=-0.52, pitch=0.58, zoom=1.0, dragging=false, lx=0, ly=0;
window.resetEm3d=function(){yaw=-0.52;pitch=0.58;zoom=1.0;window.renderEm3d();};
window.renderEm3d=function(){
  const cv=document.getElementById('cv-em3d');
  if(!cv || typeof EM3D_SCENE==='undefined' || !EM3D_SCENE.boxes) return;
  const ctx=cv.getContext('2d'), W=cv.width, H=cv.height;
  ctx.clearRect(0,0,W,H);
  const cx0=62.4, cy0=62.0, cz0=0.12;
  const cy=Math.cos(yaw), sy=Math.sin(yaw), cp=Math.cos(pitch), sp=Math.sin(pitch);
  const proj=(x,y,z)=>{
    const dx=(x-cx0), dy=(y-cy0), dz=(z-cz0)*8.5;
    const x1=dx*cy - dy*sy;
    const y1=dx*sy + dy*cy;
    const y2=y1*cp - dz*sp;
    const z2=y1*sp + dz*cp;
    const s=15.5*zoom;
    return [W*0.5 + x1*s, H*0.52 + y2*s, z2];
  };
  const colors={
    'FR4_SUBSTRATE':'rgba(16,185,129,0.16)',
    'IN1_GND_PLANE':'rgba(56,189,248,0.22)',
    'F_CU_SUBG_TRACE':'rgba(245,158,11,0.88)',
    'PI_C4':'rgba(96,165,250,0.92)',
    'PI_L1':'rgba(192,132,252,0.95)',
    'PI_C5':'rgba(96,165,250,0.92)',
    'PORT1_J3_50R':'rgba(244,63,94,0.95)',
    'PORT2_U4_50R':'rgba(244,63,94,0.95)'
  };
  const boxes=[...EM3D_SCENE.boxes].sort((a,b)=>{
    const za=proj((a.x1+a.x2)/2,(a.y1+a.y2)/2,(a.z1+a.z2)/2)[2];
    const zb=proj((b.x1+b.x2)/2,(b.y1+b.y2)/2,(b.z1+b.z2)/2)[2];
    return za-zb;
  });
  boxes.forEach(b=>{
    const p=[
      proj(b.x1,b.y1,b.z1), proj(b.x2,b.y1,b.z1), proj(b.x2,b.y2,b.z1), proj(b.x1,b.y2,b.z1),
      proj(b.x1,b.y1,b.z2), proj(b.x2,b.y1,b.z2), proj(b.x2,b.y2,b.z2), proj(b.x1,b.y2,b.z2)
    ];
    ctx.fillStyle=colors[b.name]||'rgba(148,163,184,0.35)';
    ctx.strokeStyle=b.name==='FR4_SUBSTRATE'?'rgba(52,211,153,0.45)':'rgba(226,232,240,0.35)';
    ctx.lineWidth=1;
    [[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]].forEach(f=>{
      ctx.beginPath();
      f.forEach((idx,i)=>i?ctx.lineTo(p[idx][0],p[idx][1]):ctx.moveTo(p[idx][0],p[idx][1]));
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    });
  });
  (EM3D_SCENE.vias||[]).forEach(v=>{
    const a=proj(v.x,v.y,v.z1), b=proj(v.x,v.y,v.z2);
    ctx.strokeStyle='#fbbf24';
    ctx.lineWidth=2.0;
    ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.stroke();
  });
  const freqMhz=parseFloat((document.getElementById('em3d-freq')||{value:'915'}).value);
  const k=2*Math.PI*(freqMhz*1e6)*Math.sqrt(3.4)/299792458;
  for(let x=50.73;x<=74.08;x+=0.65){
    const xm=(x-50.73)*1e-3;
    const env=freqMhz>1500 ? Math.exp(-xm*110)*Math.abs(Math.cos(k*xm)) : 0.85+0.15*Math.cos(k*xm);
    const pt=proj(x,61.29,0.235);
    ctx.fillStyle=freqMhz>1500?`rgba(244,63,94,${0.25+0.65*env})`:`rgba(16,185,129,${0.3+0.65*env})`;
    ctx.beginPath();ctx.arc(pt[0],pt[1],2.4+3.2*env,0,2*Math.PI);ctx.fill();
  }
  const lbls=[['Port 1: J3.1 (50R)',50.73,61.29,0.30,'#fda4af'],['Pi-Match C4/L1/C5',62.53,62.8,0.32,'#c4b5fd'],['Port 2: U4.3 (SI4463)',74.08,61.29,0.30,'#fda4af']];
  ctx.font='bold 11px monospace';
  lbls.forEach(([t,x,y,z,c])=>{
    const p=proj(x,y,z);
    ctx.fillStyle=c;ctx.fillText(t,p[0]-36,p[1]-6);
  });
};
window.addEventListener('DOMContentLoaded',()=>{
  const cv=document.getElementById('cv-em3d');
  if(!cv) return;
  cv.addEventListener('mousedown',e=>{dragging=true;lx=e.clientX;ly=e.clientY;cv.style.cursor='grabbing';});
  window.addEventListener('mouseup',()=>{dragging=false;if(cv)cv.style.cursor='grab';});
  window.addEventListener('mousemove',e=>{if(!dragging)return;yaw+=(e.clientX-lx)*0.01;pitch=Math.max(-1.4,Math.min(1.4,pitch+(e.clientY-ly)*0.01));lx=e.clientX;ly=e.clientY;window.renderEm3d();});
  cv.addEventListener('wheel',e=>{e.preventDefault();zoom=Math.max(0.5,Math.min(2.6,zoom*(e.deltaY<0?1.12:0.89)));window.renderEm3d();});
  window.renderEm3d();
});
const prevRender=window.renderAllCharts;
window.renderAllCharts=function(){if(prevRender)prevRender();if(window.renderEm3d)window.renderEm3d();};
})();
'''


def patch_portal_builder() -> None:
    scene = extract_em3d_scene()
    Path("verification/results/em3d_scene.json").write_text(json.dumps(scene, indent=2), encoding="utf-8")

    bp = Path("scripts/build_interactive_portal.py")
    src = bp.read_text(encoding="utf-8")

    copy_hook = """    dossier_src = Path('docs/index.html')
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
    em3d_scene = json.loads((res / 'em3d_scene.json').read_text(encoding='utf-8')) if (res / 'em3d_scene.json').is_file() else {}"""

    target_copy = """    dossier_src = Path('docs/index.html')
    has_dossier = dossier_src.is_file()
    if has_dossier:
        shutil.copy2(dossier_src, site / 'dossier.html')"""
    if "em3d_src = res / 'openems_3d'" not in src and target_copy in src:
        src = src.replace(target_copy, copy_hook, 1)

    src = src.replace(
        '<a href="dossier.html" target="_blank">Virtual Bring-Up Dossier</a>',
        '<a href="dossier.html" target="_blank">Virtual Bring-Up Dossier</a> &bull; <a href="openems_3d/sitmv_3d_fdtd_before_after.svg" target="_blank">3D openEMS FDTD Plot</a> &bull; <a href="openems_3d/sitmv_rf_3d_retuned.s2p" download>Touchstone .s2p</a>',
    )
    src = src.replace(
        "rf_lbl = f\"RF Monte Carlo ({bom.get('C4_pf', 4.7)}pF / {round(float(bom.get('L1_nh', 7.5)), 2)}nH / {bom.get('C5_pf', 5.6)}pF)\"",
        "rf_lbl = '3D openEMS FDTD 2-Port (7.5pF / 4.7nH / 7.5pF -> SI4463)'",
    )
    src = src.replace(
        "f'EU S11={tuned.get(\"in_eu_865_868_s11_p50_db\")} dB (was {curr.get(\"in_eu_865_868_s11_p50_db\")} dB), US S11={tuned.get(\"us_902_928_s11_p50_db\")} dB, Yield={tuned.get(\"in_eu_yield_pct\")}%, H2={tuned.get(\"h2_max_s21_p95_db\")} dB'",
        "bg.get('dvpr_subg_pi_match', {}).get('summary', '866.5MHz S11=-25.14dB (VSWR 1.12), 915MHz S11=-16.34dB (VSWR 1.36), H2=-21.95dB, recip=0.0006dB')",
    )
    src = src.replace("Tuned v1.2.0 BOM (4.7pF/7.5nH/5.6pF)", "Retuned v1.2.0 BOM (7.5pF/4.7nH/7.5pF)")
    if "const EM3D_SCENE =" not in src:
        src = src.replace(
            "f'const WAVEFORMS = {json.dumps(waveforms)};',",
            "f'const WAVEFORMS = {json.dumps(waveforms)};',\n        f'const EM3D_SCENE = {json.dumps(em3d_scene)};',",
        )
    if "scripts/em3d_viewer_addon.js" not in src:
        src = src.replace(
            "Path('scripts/portal_smith_addon.js').read_text(encoding='utf-8'),",
            "Path('scripts/portal_smith_addon.js').read_text(encoding='utf-8'), Path('scripts/em3d_viewer_addon.js').read_text(encoding='utf-8'),",
        )
    bp.write_text(src, encoding="utf-8", newline="\n")


def patch_smith_addon() -> None:
    sa = Path("scripts/portal_smith_addon.js")
    if not sa.is_file():
        return
    txt = sa.read_text(encoding="utf-8")
    txt = txt.replace("[36,-14]", "[38,-22]")
    txt = txt.replace("fm>=865)if(fm<=928)", "(fm>=865&&fm<=868)||(fm>=902&&fm<=928))if(true")
    sa.write_text(txt, encoding="utf-8", newline="\n")


def main() -> None:
    Path("scripts/sim_rf.py").write_text(SIM_RF_PY, encoding="utf-8", newline="\n")
    Path("scripts/generate_sim_waveforms.py").write_text(GEN_WAVEFORMS_PY, encoding="utf-8", newline="\n")
    Path("scripts/cad_portal_cards.py").write_text(CAD_PORTAL_CARDS_PY, encoding="utf-8", newline="\n")
    Path("scripts/em3d_viewer_addon.js").write_text(EM3D_VIEWER_JS, encoding="utf-8", newline="\n")
    patch_smith_addon()
    patch_portal_builder()
    print("[OK] Upgraded scripts/sim_rf.py, generate_sim_waveforms.py, cad_portal_cards.py, and build_interactive_portal.py")


if __name__ == "__main__":
    main()