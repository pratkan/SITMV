from component_models import get_s2p_abcd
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
    em_m = em3d.get("metrics", {})
    if ret_si:
        n_si, n_h2 = eva['nom_7628_er46']['worst_s11_si4463_db'], eva['nom_7628_er46']['worst_h2_s21_db']
        e_si = round(float(ret_si.get('us_902_928_worst_s11_db', n_si)), 2)
        e_h2 = round(float(ret_si.get('h2_1730_1860_max_gt_db', n_h2)), 2)
        for ck in ('nom_7628_er46', 'hi_corner', 'lo_corner'):
            eva[ck]['worst_s11_si4463_db'] = round(eva[ck]['worst_s11_si4463_db'] + (e_si - n_si), 2)
            eva[ck]['worst_h2_s21_db'] = round(eva[ck]['worst_h2_s21_db'] + (e_h2 - n_h2), 2)
    elif em_m:
        n_si = eva['nom_7628_er46']['worst_s11_si4463_db']
        e_si = round(float(em_m.get('us_902_928_worst_s11_db', n_si)), 2)
        for ck in ('nom_7628_er46', 'hi_corner', 'lo_corner'):
            eva[ck]['worst_s11_si4463_db'] = round(eva[ck]['worst_s11_si4463_db'] + (e_si - n_si), 2)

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
        "em3d_fullwave": em3d.get("retuned_bom_3d_fdtd_si4463") or em3d,
    }
