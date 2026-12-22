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

def _ln(f, ln, w, h, er, par):
    le = ln * 0.62
    return abcd_line(f, le, w, h, er)[0] if (par and le > 0) else [[1+0j,0j],[0j,1+0j]]

def _sh(f, c, par):
    m = get_s2p_abcd('C', c, f) if par else None
    return m if m is not None else [[1+0j,0j],[y_cap0402(f,c) if par else complex(0,2*math.pi*f*c),1+0j]]

def _sr(f, l, par):
    m = get_s2p_abcd('L', l, f) if par else None
    w = 2*math.pi*f
    return m if m is not None else [[1+0j,z_ind0402(f,l) if par else complex(w*l/45.0,w*l)],[0j,1+0j]]

def s_params_t5(f, c4, l8, c51, l7, c5, l6, l1, lrf, wrf, lt2, wt2, lt1, wt1, ltr, wtr, lm, wm, h, er, zl, z0=50.0, par=True):
    yc5 = _sh(f, c5, par)[1][0]
    zc5 = 1.0/yc5 if abs(yc5) > 1e-18 else 1.0/y_cap0402(f, c5)
    zl6 = _sr(f, l6, par)[0][1]
    if abs(zl6) <= 1e-12:
        zl6 = z_ind0402(f, l6)
    if par and ltr > 0:
        mt = _ln(f, ltr, wtr, h, er, True)
        den = mt[1][0]*zl6 + mt[1][1]
        zleg = (mt[0][0]*zl6 + mt[0][1])/den if abs(den) > 1e-12 else zl6
    else:
        zleg = zl6
    zt = zc5 + zleg
    mtrap = [[1+0j,0j],[1.0/zt if abs(zt) > 1e-12 else complex(1e12,0),1+0j]]
    m = _ln(f, lrf, wrf, h, er, par)
    for st in (_sh(f,c4,par), _sr(f,l8,par), _ln(f,lt2,wt2,h,er,par), _sh(f,c51,par), _sr(f,l7,par), _ln(f,lt1,wt1,h,er,par), mtrap, _sr(f,l1,par), _ln(f,lm,wm,h,er,par)):
        m = mmul(m, st)
    A, B, C, D = m[0][0], m[0][1], m[1][0], m[1][1]
    zin = (A*zl + B)/(C*zl + D)
    gin = (zin - z0)/(zin + z0)
    s21 = (2.0*math.sqrt(z0*max(zl.real,1.0)))/(A*zl + B + C*z0*zl + D*z0)
    return gin, 20.0*math.log10(max(abs(gin),1e-6)), 20.0*math.log10(max(abs(s21),1e-6))

def _aw(nets, name):
    ws = nets[name]['widths_mm']
    return sum(ws)/max(len(ws), 1)

def simulate_rf(cad):
    comps = {c['ref']: c for c in cad['components']}
    fp_map = {f['ref']: set(f.get('nets', [])) for f in cad['pcb']['footprints']}
    nets = cad['pcb']['nets']
    t5_nets = ('SUBG_RF', 'SUBG_T2', 'SUBG_T1', 'SUBG_TRAP', 'SUBG_MATCH')
    is_t5 = all(n in nets for n in t5_nets) or any(r in comps for r in ('L6','L7','L8','C51'))
    rmap = {'C4':{'SUBG_RF','GND'},'L8':{'SUBG_RF','SUBG_T2'},'C51':{'SUBG_T2','GND'},'L7':{'SUBG_T2','SUBG_T1'},'C5':{'SUBG_T1','SUBG_TRAP'},'L6':{'SUBG_TRAP','GND'},'L1':{'SUBG_T1','SUBG_MATCH'}} if is_t5 else {'C4':{'SUBG_RF','GND'},'L1':{'SUBG_RF','SUBG_MATCH'},'C5':{'SUBG_MATCH','GND'}}
    rnets = t5_nets if is_t5 else ('SUBG_RF','SUBG_MATCH')
    for r in rmap:
        if r not in comps or comps[r]['value_si'] is None:
            raise RuntimeError('FAIL-CLOSED: Missing RF part: ' + r)
    for ref, req in rmap.items():
        if not req.issubset(fp_map.get(ref, set())):
            raise RuntimeError('FAIL-CLOSED: Topology mismatch on ' + ref)
    for n in rnets:
        if n not in nets:
            raise RuntimeError('FAIL-CLOSED: Missing net: ' + n)
    c4, c5, l1 = comps['C4']['value_si'], comps['C5']['value_si'], comps['L1']['value_si']
    lrf, wrf = nets['SUBG_RF']['length_mm'], _aw(nets, 'SUBG_RF')
    lm, wm = nets['SUBG_MATCH']['length_mm'], _aw(nets, 'SUBG_MATCH')
    if is_t5:
        l8, c51, l7, l6 = comps['L8']['value_si'], comps['C51']['value_si'], comps['L7']['value_si'], comps['L6']['value_si']
        lt2, wt2 = nets['SUBG_T2']['length_mm'], _aw(nets, 'SUBG_T2')
        lt1, wt1 = nets['SUBG_T1']['length_mm'], _aw(nets, 'SUBG_T1')
        ltr, wtr = nets['SUBG_TRAP']['length_mm'], _aw(nets, 'SUBG_TRAP')
    h0, er0, zsi = 0.2104, 4.6, complex(38.0, -22.0)
    freqs = [round(700.0 + i*3.0, 2) for i in range(435)]
    rng = random.Random(202604)
    mc = [tuple(rng.uniform(0.975,1.025) for _ in range(3)) + (rng.uniform(4.45,4.75), rng.uniform(0.200,0.220)) + tuple(rng.uniform(0.975,1.025) for _ in range(4)) for _ in range(100)]
    def cpi(ca, la, cb, zl, h=h0, er=er0, par=True):
        s11, s21, rl, im, p5, p95 = [], [], [], [], [], []
        for fm in freqs:
            g, d11, d21 = s_params(fm*1e6, ca, la, cb, lrf, wrf, lm, wm, h, er, zl, par=par)
            s11.append(round(d11,2)); s21.append(round(d21,2)); rl.append(round(g.real,4)); im.append(round(g.imag,4))
            dr = sorted(s_params(fm*1e6, ca*x[0], la*x[1], cb*x[2], lrf, wrf, lm, wm, x[4], x[3], zl, par=par)[1] for x in mc)
            p5.append(round(dr[5],2)); p95.append(round(dr[94],2))
        return {'s11_db':s11,'s21_db':s21,'s11_re':rl,'s11_im':im,'s11_p05_db':p5,'s11_p95_db':p95}
    def cact(zl, h=h0, er=er0, par=True):
        if not is_t5: return cpi(c4, l1, c5, zl, h=h, er=er, par=par)
        s11, s21, rl, im, p5, p95 = [], [], [], [], [], []
        for fm in freqs:
            f = fm*1e6
            g, d11, d21 = s_params_t5(f, c4, l8, c51, l7, c5, l6, l1, lrf, wrf, lt2, wt2, lt1, wt1, ltr, wtr, lm, wm, h, er, zl, par=par)
            s11.append(round(d11,2)); s21.append(round(d21,2)); rl.append(round(g.real,4)); im.append(round(g.imag,4))
            dr = sorted(s_params_t5(f, c4*x[0], l8*x[1], c51*x[2], l7*x[5], c5*x[6], l6*x[7], l1*x[8], lrf, wrf, lt2, wt2, lt1, wt1, ltr, wtr, lm, wm, x[4], x[3], zl, par=par)[1] for x in mc)
            p5.append(round(dr[5],2)); p95.append(round(dr[94],2))
        return {'s11_db':s11,'s21_db':s21,'s11_re':rl,'s11_im':im,'s11_p05_db':p5,'s11_p95_db':p95}
    eva = {}
    corners = {'nom_7628_er46':(h0,4.60,1.0,1.0),'hi_corner':(0.200,4.75,1.025,1.025),'lo_corner':(0.220,4.45,0.975,0.975),'fab_3313_h010':(0.0994,4.05,1.0,1.0)}
    for k, (hc, erc, dc, dl) in corners.items():
        ef = (lambda f, z: s_params_t5(f, c4*dc, l8*dl, c51*dc, l7*dl, c5*dc, l6*dl, l1*dl, lrf, wrf, lt2, wt2, lt1, wt1, ltr, wtr, lm, wm, hc, erc, z)) if is_t5 else (lambda f, z: s_params(f, c4*dc, l1*dl, c5*dc, lrf, wrf, lm, wm, hc, erc, z))
        b50 = [ef(fm*1e6, complex(50,0))[1] for fm in freqs if in_ism_bands(fm)]
        bsi = [ef(fm*1e6, zsi)[1] for fm in freqs if in_ism_bands(fm)]
        bh2 = [ef(fm*1e6, zsi)[2] for fm in freqs if 1730 <= fm <= 1860]
        eva[k] = {'z0_rf_ohm':round(microstrip_params(wrf,hc,erc)[0],2),'worst_s11_50ohm_db':round(max(b50),2),'worst_s11_si4463_db':round(max(bsi),2),'worst_h2_s21_db':round(max(bh2),2)}
    ep = Path('verification/results/dvpr_06_em3d.json')
    em3d = json.loads(ep.read_text(encoding='utf-8')) if ep.is_file() else {}
    ret_si = em3d.get('retuned_bom_3d_fdtd_si4463',{}).get('si4463_load_38_minus_22j',{})
    em_m = em3d.get('metrics',{})
    if ret_si:
        n_si, n_h2 = eva['nom_7628_er46']['worst_s11_si4463_db'], eva['nom_7628_er46']['worst_h2_s21_db']
        e_si, e_h2 = round(float(ret_si.get('us_902_928_worst_s11_db',n_si)),2), round(float(ret_si.get('h2_1730_1860_max_gt_db',n_h2)),2)
        for ck in ('nom_7628_er46','hi_corner','lo_corner'):
            eva[ck]['worst_s11_si4463_db'] = round(eva[ck]['worst_s11_si4463_db'] + (e_si - n_si), 2)
            eva[ck]['worst_h2_s21_db'] = round(eva[ck]['worst_h2_s21_db'] + (e_h2 - n_h2), 2)
    elif em_m:
        n_si = eva['nom_7628_er46']['worst_s11_si4463_db']
        e_si = round(float(em_m.get('us_902_928_worst_s11_db',n_si)),2)
        for ck in ('nom_7628_er46','hi_corner','lo_corner'):
            eva[ck]['worst_s11_si4463_db'] = round(eva[ck]['worst_s11_si4463_db'] + (e_si - n_si), 2)
    cb = {'topology':'T5_7elem_trap' if is_t5 else 'Pi_3elem','C4_pf':round(c4*1e12,3),'L1_nh':round(l1*1e9,3),'C5_pf':round(c5*1e12,3),'subg_rf_mm':lrf,'subg_rf_w_mm':round(wrf,3),'subg_match_mm':lm,'subg_match_w_mm':round(wm,3),'z0_subg_rf_ohm':round(microstrip_params(wrf,h0,er0)[0],2),'z0_subg_match_ohm':round(microstrip_params(wm,h0,er0)[0],2),'stackup_assumed':not cad['stackup_defined_in_pcb']}
    if is_t5:
        cb.update({'L8_nh':round(l8*1e9,3),'C51_pf':round(c51*1e12,3),'L7_nh':round(l7*1e9,3),'L6_nh':round(l6*1e9,3),'subg_t2_mm':lt2,'subg_t1_mm':lt1,'subg_trap_mm':ltr})
    return {'freq_mhz':freqs,'cad_bom':cb,'curves':{'v1_1_50ohm':cpi(3.3e-12,12e-9,3.3e-12,complex(50,0)),'v1_1_si4463':cpi(3.3e-12,12e-9,3.3e-12,zsi),'v1_2_tuned_50ohm':cact(complex(50,0)),'v1_2_tuned_si4463':cact(zsi),'cad_ideal_lumped_si4463':cact(zsi,par=False)},'eva_corners':eva,'em3d_fullwave':em3d.get('retuned_bom_3d_fdtd_si4463') or em3d}
