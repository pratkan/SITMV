from component_models import compute_thermal_coupling, derate_mlcc_vdc_temp
import cmath, ctypes, math, os, shutil, subprocess, tempfile
from pathlib import Path
_NG_LIB, _NG_CBS, _NG_LOGS = None, None, []
def _find_ngspice_dll():
    for c in [Path(r'C:\Program Files\KiCad\9.0\bin\ngspice.dll'), *sorted(Path('C:/Program Files/KiCad').glob('*/bin/ngspice.dll'), reverse=True)]:
        if c.exists(): return c
    return None
def _run_ngspice_deck(deck_lines, out_filename):
    cli = shutil.which('ngspice')
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sp = td_path / 'deck.cir'
        sp.write_text(chr(10).join(deck_lines) + chr(10), encoding='utf-8')
        if cli:
            res = subprocess.run([cli, '-b', str(sp)], cwd=td, capture_output=True, text=True)
            out_f = td_path / out_filename
            if out_f.exists(): return True, out_f.read_text(encoding='utf-8', errors='replace'), 'ngspice-cli'
            return False, (res.stderr or res.stdout or f'rc={res.returncode}').strip(), 'ngspice-cli'
        dll_path = _find_ngspice_dll()
        if not dll_path: return False, 'Neither ngspice CLI nor KiCad ngspice.dll found', 'none'
        global _NG_LIB, _NG_CBS
        if _NG_LIB is None:
            ng = ctypes.CDLL(str(dll_path))
            SC = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
            SS = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
            EX = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
            BG = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
            cb_sc = SC(lambda m, i, u: (_NG_LOGS.append(m.decode('utf-8', 'replace')) if m else None) or 0)
            cb_ss, cb_ex, cb_bg = SS(lambda m, i, u: 0), EX(lambda s, im, q, i, u: s), BG(lambda r, i, u: 0)
            ng.ngSpice_Init.argtypes = [SC, SS, EX, ctypes.c_void_p, ctypes.c_void_p, BG, ctypes.c_void_p]
            ng.ngSpice_Init.restype = ctypes.c_int
            ng.ngSpice_Command.argtypes = [ctypes.c_char_p]
            ng.ngSpice_Command.restype = ctypes.c_int
            ng.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
            ng.ngSpice_Circ.restype = ctypes.c_int
            rc = ng.ngSpice_Init(cb_sc, cb_ss, cb_ex, None, None, cb_bg, None)
            if rc != 0: return False, f'ngSpice_Init failed: rc={rc}', 'ngspice.dll'
            _NG_LIB, _NG_CBS = ng, (cb_sc, cb_ss, cb_ex, cb_bg)
        old_cwd = os.getcwd()
        try:
            os.chdir(td); _NG_LOGS.clear(); _NG_LIB.ngSpice_Command(b'destroy all'); _NG_LIB.ngSpice_Command(b'remcirc')
            ctrl_lines, net_lines, in_ctrl = [], [], False
            for ln in deck_lines:
                s = ln.strip()
                if not s: continue
                if s.lower() == '.control': in_ctrl = True; continue
                if s.lower() == '.endc': in_ctrl = False; continue
                if in_ctrl: ctrl_lines.append(s)
                else: net_lines.append(s)
            c_arr = (ctypes.c_char_p * (len(net_lines) + 1))(*[x.encode('utf-8') for x in net_lines], None)
            if _NG_LIB.ngSpice_Circ(c_arr) != 0: return False, 'ngSpice_Circ failed: ' + ' / '.join(_NG_LOGS[-5:]), 'ngspice.dll'
            for cmd in ctrl_lines: _NG_LIB.ngSpice_Command(cmd.encode('utf-8'))
            _NG_LIB.ngSpice_Command(b'destroy all'); _NG_LIB.ngSpice_Command(b'remcirc')
            out_f = td_path / out_filename
            if out_f.exists(): return True, out_f.read_text(encoding='utf-8', errors='replace'), 'ngspice.dll'
            return False, f'{out_filename} missing: ' + ' / '.join(_NG_LOGS[-5:]), 'ngspice.dll'
        finally: os.chdir(old_cwd)
def derate_mlcc(cap):
    val, pkg = cap['value_si'] or 0.0, cap['pkg_est']
    t_brd = compute_thermal_coupling()['t_board_c']
    fac = derate_mlcc_vdc_temp(val, pkg, 3.3, t_brd)
    if val >= 1e-6:
        esr_b = 0.22 if (cap.get('dist_to_U5_mm') or 0) > 15.0 else 0.012
        esr, esl = (esr_b, 0.85e-9) if pkg == '0805' else (esr_b, 0.65e-9)
    else:
        esr, esl = (0.025, 0.85e-9) if pkg == '0805' else (0.035, 0.45e-9)
    dist = cap.get('dist_to_U5_mm') or 15.0
    lmnt = 0.22e-9 + 0.25e-9 * max(0.5, dist)
    return {'ref': cap['ref'], 'pkg': pkg, 'c_nom_uf': round(val * 1e6, 3), 'c_eff_uf': round(val * fac * 1e6, 3), 'c_eff_f': val * fac, 'esr_ohm': esr, 'esl_total_nh': round((esl + lmnt) * 1e9, 2), 'esl_total_h': esl + lmnt, 'dist_mm': dist}
def simulate_pdn(cad, require_ngspice=False):
    rail = cad['subsystems']['pdn_rails'].get('+3V3_DIG')
    if not rail or not rail['capacitors']: raise RuntimeError('FAIL-CLOSED: Missing +3V3_DIG PDN capacitors in CAD')
    caps = [derate_mlcc(c) for c in rail['capacitors'] if (c.get('value_si') or 0.0) > 0.0]
    ng = rail['net_geom']
    tlen = ng.get('length_mm', 0.0)
    wavg = sum(ng.get('widths_mm', [0.3])) / max(len(ng.get('widths_mm', [0.3])), 1)
    r_tr = 0.00049 * ((0.55 * tlen) / max(wavg, 0.1))
    r_ldo, l_ldo = 0.032, 3.5e-9 + 0.45e-9 * (0.35 * tlen)
    cap_net = [x for idx, c in enumerate(caps) for x in (f'R{idx} vdd n{idx}a {c["esr_ohm"]:.5f}', f'L{idx} n{idx}a n{idx}b {c["esl_total_h"]:.6e}', f'C{idx} n{idx}b 0 {c["c_eff_f"]:.6e}')]
    tran_lines = ['* PDN Tran', 'Vsrc vsrc 0 DC 3.3', f'Rldo vsrc n_ldo {r_ldo + r_tr:.5f}', f'Lldo n_ldo vdd {l_ldo:.6e}', 'Rmod vdd n_mod 0.04', 'Lmod n_mod n_mod2 0.35e-9', 'Cmod n_mod2 0 1.0e-6', *cap_net, 'Iload vdd 0 PULSE(0.05 0.50 20u 1u 1u 120u 500u)', '.control', 'set wr_singlescale', 'tran 0.5u 250u', 'wrdata pdn_tran.txt v(vdd)', '.endc', '.end']
    ok_tr, raw_tr, backend = _run_ngspice_deck(tran_lines, 'pdn_tran.txt')
    t_us, v_mv, i_ma = [], [], []
    if ok_tr:
        for ln in raw_tr.splitlines():
            p = ln.split()
            if len(p) >= 2:
                tt = float(p[0]) * 1e6; t_us.append(round(tt, 2)); v_mv.append(round(float(p[1]) * 1000.0, 2)); i_ma.append(500.0 if 20.0 <= tt <= 140.0 else 50.0)
        ok_tr = len(t_us) > 50
    ac_lines = ['* PDN AC', f'Rldo 0 n_ldo {r_ldo + r_tr:.5f}', f'Lldo n_ldo vdd {l_ldo:.6e}', 'Rmod vdd n_mod 0.04', 'Lmod n_mod n_mod2 0.35e-9', 'Cmod n_mod2 0 1.0e-6', *cap_net, 'Iac 0 vdd DC 0 AC 1', '.control', 'set wr_singlescale', 'ac dec 40 10k 100meg', 'wrdata pdn_ac.txt vm(vdd)', '.endc', '.end']
    ok_ac, raw_ac, _ = _run_ngspice_deck(ac_lines, 'pdn_ac.txt')
    freqs, z_pdn = [], []
    if ok_ac:
        for ln in raw_ac.splitlines():
            p = ln.split()
            if len(p) >= 2: freqs.append(round(float(p[0]), 1)); z_pdn.append(round(float(p[1]) * 1000.0, 2))
        ok_ac = len(freqs) > 50
    if require_ngspice and not (ok_tr and ok_ac): raise RuntimeError(f'FAIL-CLOSED: ngspice PDN required (tran={ok_tr}, ac={ok_ac}, err={raw_tr if not ok_tr else raw_ac})')
    max_z = max(z_pdn)
    return {'time_us': t_us, 'v_rail_mv': v_mv, 'i_load_ma': i_ma, 'freq_hz': freqs, 'z_pdn_mohm': z_pdn, 'ngspice': bool(ok_tr and ok_ac), 'ngspice_ac': bool(ok_ac), 'solver_backend': backend, 'nominal_cap_uf': round(sum(c['c_nom_uf'] for c in caps), 2), 'derated_cap_uf': round(sum(c['c_eff_uf'] for c in caps), 2), 'r_trace_mohm': round(r_tr * 1000.0, 1), 'r_total_mohm': round((r_ldo + r_tr) * 1000.0, 1), 'v_min_mv': min(v_mv), 'peak_droop_mv': round(v_mv[0] - min(v_mv), 2), 'max_z_pdn_mohm': max_z, 'anti_res_mhz': round(freqs[z_pdn.index(max_z)] / 1e6, 3), 'cad_caps': [{k: v for k, v in c.items() if not k.endswith(('_f', '_h'))} for c in caps]}
def simulate_aaf(cad, require_ngspice=False):
    comps = {c['ref']: c for c in cad['components']}
    for r in ('R1', 'R2', 'R3', 'R4', 'C2', 'C3'):
        if r not in comps or comps[r]['value_si'] is None: raise RuntimeError('FAIL-CLOSED: Missing AAF part: ' + r)
    r1, r2, c2 = comps['R1']['value_si'], comps['R2']['value_si'], comps['C2']['value_si']
    rdiff, esl, esr, cadc = r1 + r2, 0.45e-9, 0.08, 5.0e-12
    nets = cad['pcb']['nets']
    len_p = nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0P', {}).get('length_mm', 0.0)
    len_n = nets.get('ADC_AIN0N', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0N', {}).get('length_mm', 0.0)
    skew = round(abs(nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) - nets.get('ADC_AIN0N', {}).get('length_mm', 0.0)), 3)
    lp, ln_ind = max(0.5, len_p) * 0.32e-9, max(0.5, len_n) * 0.32e-9
    cp_cm, cn_cm = max(0.5, len_p) * 0.07e-12 + 2.0e-12, max(0.5, len_n) * 0.07e-12 + 2.0e-12
    body = [f'Lp midp ainp {lp:.6e}', f'Ln midn ainn {ln_ind:.6e}', f'Cp ainp 0 {cp_cm:.6e}', f'Cn ainn 0 {cn_cm:.6e}', 'Radc ainp ainn 1e6', f'Cadc ainp ainn {cadc:.6e}', f'Rc2 ainp c2a {esr:.4f}', f'Lc2 c2a c2b {esl:.6e}', f'C2 c2b ainn {c2:.6e}']
    diff_lines = ['* AAF Diff', 'Vp inp 0 DC 0 AC 0.5', 'Vn inn 0 DC 0 AC -0.5', f'R1 inp midp {r1:.4f}', f'R2 inn midn {r2:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_diff.txt vdb(ainp,ainn) vp(ainp,ainn)', '.endc', '.end']
    ok_diff, raw_diff, backend = _run_ngspice_deck(diff_lines, 'aaf_diff.txt')
    freqs, mag, ph = [], [], []
    if ok_diff:
        for ln in raw_diff.splitlines():
            p = ln.split()
            if len(p) >= 3: freqs.append(round(float(p[0]), 1)); mag.append(round(float(p[1]), 2)); ph.append(round(math.degrees(float(p[2])), 2))
        ok_diff = len(freqs) > 50
    cm_lines = ['* AAF CMRR', 'Vp inp 0 DC 0 AC 1.0', 'Vn inn 0 DC 0 AC 1.0', f'R1 inp midp {r1 * 1.01:.4f}', f'R2 inn midn {r2 * 0.99:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_cm.txt vdb(ainp,ainn)', '.endc', '.end']
    ok_cm, raw_cm, _ = _run_ngspice_deck(cm_lines, 'aaf_cm.txt')
    cmrr_db = [round(-float(ln.split()[1]), 2) for ln in raw_cm.splitlines() if len(ln.split()) >= 2] if ok_cm else []
    ok_cm = len(cmrr_db) == len(freqs) and len(cmrr_db) > 50
    if require_ngspice and not (ok_diff and ok_cm): raise RuntimeError(f'FAIL-CLOSED: ngspice AAF required (diff={ok_diff}, cmrr={ok_cm})')
    idx1 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 1e6))
    idx100 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 100e6))
    return {'freq_hz': freqs, 'mag_db': mag, 'phase_deg': ph, 'cmrr_db': cmrr_db, 'ngspice': bool(ok_diff and ok_cm), 'ngspice_cmrr': bool(ok_cm), 'solver_backend': backend, 'topology': '1st-order passive differential RC (CAD R1+R2, C2 + skew/CMRR)', 'fc_mhz': round(1.0 / (2.0 * math.pi * rdiff * (c2 + cadc)) / 1e6, 4), 'srf_mhz': round(1.0 / (2.0 * math.pi * math.sqrt(c2 * esl)) / 1e6, 1), 'atten_100mhz_db': mag[idx100], 'cmrr_1mhz_db': cmrr_db[idx1], 'cmrr_100mhz_db': cmrr_db[idx100], 'diff_skew_mm': skew, 'cad_parts': {'R1_ohm': r1, 'R2_ohm': r2, 'C2_nf': round(c2 * 1e9, 3)}}
def simulate_aaf(cad, require_ngspice=False):
    comps = {c['ref']: c for c in cad['components']}
    for r in ('R1', 'R2', 'R3', 'R4', 'C2', 'C3'):
        if r not in comps or comps[r]['value_si'] is None: raise RuntimeError('FAIL-CLOSED: Missing AAF part: ' + r)
    r1, r2, c2 = comps['R1']['value_si'], comps['R2']['value_si'], comps['C2']['value_si']
    rdiff, esl, esr, cadc = r1 + r2, 0.45e-9, 0.08, 5.0e-12
    nets = cad['pcb']['nets']
    len_p = nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0P', {}).get('length_mm', 0.0)
    len_n = nets.get('ADC_AIN0N', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0N', {}).get('length_mm', 0.0)
    skew = round(abs(nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) - nets.get('ADC_AIN0N', {}).get('length_mm', 0.0)), 3)
    lp, ln_ind = max(0.5, len_p) * 0.32e-9, max(0.5, len_n) * 0.32e-9
    cp_cm, cn_cm = max(0.5, len_p) * 0.07e-12 + 2.0e-12, max(0.5, len_n) * 0.07e-12 + 2.0e-12
    body = [f'Lp midp ainp {lp:.6e}', f'Ln midn ainn {ln_ind:.6e}', f'Cp ainp 0 {cp_cm:.6e}', f'Cn ainn 0 {cn_cm:.6e}', 'Radc ainp ainn 1e6', f'Cadc ainp ainn {cadc:.6e}', f'Rc2 ainp c2a {esr:.4f}', f'Lc2 c2a c2b {esl:.6e}', f'C2 c2b ainn {c2:.6e}']
    diff_lines = ['* AAF Diff', 'Vp inp 0 DC 0 AC 0.5', 'Vn inn 0 DC 0 AC -0.5', f'R1 inp midp {r1:.4f}', f'R2 inn midn {r2:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_diff.txt vdb(ainp,ainn) vp(ainp,ainn)', '.endc', '.end']
    ok_diff, raw_diff, backend = _run_ngspice_deck(diff_lines, 'aaf_diff.txt')
    freqs, mag, ph = [], [], []
    if ok_diff:
        for ln in raw_diff.splitlines():
            p = ln.split()
            if len(p) >= 3: freqs.append(round(float(p[0]), 1)); mag.append(round(float(p[1]), 2)); ph.append(round(math.degrees(float(p[2])), 2))
        ok_diff = len(freqs) > 50
    cm_lines = ['* AAF CMRR', 'Vp inp 0 DC 0 AC 1.0', 'Vn inn 0 DC 0 AC 1.0', f'R1 inp midp {r1 * 1.01:.4f}', f'R2 inn midn {r2 * 0.99:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_cm.txt vdb(ainp,ainn)', '.endc', '.end']
    ok_cm, raw_cm, _ = _run_ngspice_deck(cm_lines, 'aaf_cm.txt')
    cmrr_db = [round(-float(ln.split()[1]), 2) for ln in raw_cm.splitlines() if len(ln.split()) >= 2] if ok_cm else []
    ok_cm = len(cmrr_db) == len(freqs) and len(cmrr_db) > 50
    if require_ngspice and not (ok_diff and ok_cm): raise RuntimeError(f'FAIL-CLOSED: ngspice AAF required (diff={ok_diff}, cmrr={ok_cm})')
    idx1 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 1e6))
    idx100 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 100e6))
    return {'freq_hz': freqs, 'mag_db': mag, 'phase_deg': ph, 'cmrr_db': cmrr_db, 'ngspice': bool(ok_diff and ok_cm), 'ngspice_cmrr': bool(ok_cm), 'solver_backend': backend, 'topology': '1st-order passive differential RC (CAD R1+R2, C2 + skew/CMRR)', 'fc_mhz': round(1.0 / (2.0 * math.pi * rdiff * (c2 + cadc)) / 1e6, 4), 'srf_mhz': round(1.0 / (2.0 * math.pi * math.sqrt(c2 * esl)) / 1e6, 1), 'atten_100mhz_db': mag[idx100], 'cmrr_1mhz_db': cmrr_db[idx1], 'cmrr_100mhz_db': cmrr_db[idx100], 'diff_skew_mm': skew, 'cad_parts': {'R1_ohm': r1, 'R2_ohm': r2, 'C2_nf': round(c2 * 1e9, 3)}}
def derate_mlcc(cap):
    val, pkg = cap['value_si'] or 0.0, cap['pkg_est']
    t_brd = compute_thermal_coupling()['t_board_c']
    fac = derate_mlcc_vdc_temp(val, pkg, 3.3, t_brd)
    if val >= 1e-6:
        esr_b = 0.22 if (cap.get('dist_to_U5_mm') or 0) > 15.0 else 0.012
        esr, esl = (esr_b, 0.85e-9) if pkg == '0805' else (esr_b, 0.65e-9)
    else:
        esr, esl = (0.025, 0.85e-9) if pkg == '0805' else (0.035, 0.45e-9)
    dist = cap.get('dist_to_U5_mm') or 15.0
    lmnt = 0.22e-9 + 0.25e-9 * max(0.5, dist)
    return {'ref': cap['ref'], 'pkg': pkg, 'c_nom_uf': round(val * 1e6, 3), 'c_eff_uf': round(val * fac * 1e6, 3), 'c_eff_f': val * fac, 'esr_ohm': esr, 'esl_total_nh': round((esl + lmnt) * 1e9, 2), 'esl_total_h': esl + lmnt, 'dist_mm': dist}
def simulate_pdn(cad, require_ngspice=False):
    rail = cad['subsystems']['pdn_rails'].get('+3V3_DIG')
    if not rail or not rail['capacitors']: raise RuntimeError('FAIL-CLOSED: Missing +3V3_DIG PDN capacitors in CAD')
    caps = [derate_mlcc(c) for c in rail['capacitors'] if (c.get('value_si') or 0.0) > 0.0]
    ng = rail['net_geom']
    tlen = ng.get('length_mm', 0.0)
    wavg = sum(ng.get('widths_mm', [0.3])) / max(len(ng.get('widths_mm', [0.3])), 1)
    r_tr = 0.00049 * ((0.55 * tlen) / max(wavg, 0.1))
    r_ldo, l_ldo = 0.032, 3.5e-9 + 0.45e-9 * (0.35 * tlen)
    cap_net = [x for idx, c in enumerate(caps) for x in (f'R{idx} vdd n{idx}a {c["esr_ohm"]:.5f}', f'L{idx} n{idx}a n{idx}b {c["esl_total_h"]:.6e}', f'C{idx} n{idx}b 0 {c["c_eff_f"]:.6e}')]
    tran_lines = ['* PDN Tran', 'Vsrc vsrc 0 DC 3.3', f'Rldo vsrc n_ldo {r_ldo + r_tr:.5f}', f'Lldo n_ldo vdd {l_ldo:.6e}', 'Rmod vdd n_mod 0.04', 'Lmod n_mod n_mod2 0.35e-9', 'Cmod n_mod2 0 1.0e-6', *cap_net, 'Iload vdd 0 PULSE(0.05 0.50 20u 1u 1u 120u 500u)', '.control', 'set wr_singlescale', 'tran 0.5u 250u', 'wrdata pdn_tran.txt v(vdd)', '.endc', '.end']
    ok_tr, raw_tr, backend = _run_ngspice_deck(tran_lines, 'pdn_tran.txt')
    t_us, v_mv, i_ma = [], [], []
    if ok_tr:
        for ln in raw_tr.splitlines():
            p = ln.split()
            if len(p) >= 2:
                tt = float(p[0]) * 1e6; t_us.append(round(tt, 2)); v_mv.append(round(float(p[1]) * 1000.0, 2)); i_ma.append(500.0 if 20.0 <= tt <= 140.0 else 50.0)
        ok_tr = len(t_us) > 50
    ac_lines = ['* PDN AC', f'Rldo 0 n_ldo {r_ldo + r_tr:.5f}', f'Lldo n_ldo vdd {l_ldo:.6e}', 'Rmod vdd n_mod 0.04', 'Lmod n_mod n_mod2 0.35e-9', 'Cmod n_mod2 0 1.0e-6', *cap_net, 'Iac 0 vdd DC 0 AC 1', '.control', 'set wr_singlescale', 'ac dec 40 10k 100meg', 'wrdata pdn_ac.txt vm(vdd)', '.endc', '.end']
    ok_ac, raw_ac, _ = _run_ngspice_deck(ac_lines, 'pdn_ac.txt')
    freqs, z_pdn = [], []
    if ok_ac:
        for ln in raw_ac.splitlines():
            p = ln.split()
            if len(p) >= 2: freqs.append(round(float(p[0]), 1)); z_pdn.append(round(float(p[1]) * 1000.0, 2))
        ok_ac = len(freqs) > 50
    if require_ngspice and not (ok_tr and ok_ac): raise RuntimeError(f'FAIL-CLOSED: ngspice PDN required (tran={ok_tr}, ac={ok_ac}, err={raw_tr if not ok_tr else raw_ac})')
    max_z = max(z_pdn)
    return {'time_us': t_us, 'v_rail_mv': v_mv, 'i_load_ma': i_ma, 'freq_hz': freqs, 'z_pdn_mohm': z_pdn, 'ngspice': bool(ok_tr and ok_ac), 'ngspice_ac': bool(ok_ac), 'solver_backend': backend, 'nominal_cap_uf': round(sum(c['c_nom_uf'] for c in caps), 2), 'derated_cap_uf': round(sum(c['c_eff_uf'] for c in caps), 2), 'r_trace_mohm': round(r_tr * 1000.0, 1), 'r_total_mohm': round((r_ldo + r_tr) * 1000.0, 1), 'v_min_mv': min(v_mv), 'peak_droop_mv': round(v_mv[0] - min(v_mv), 2), 'max_z_pdn_mohm': max_z, 'anti_res_mhz': round(freqs[z_pdn.index(max_z)] / 1e6, 3), 'cad_caps': [{k: v for k, v in c.items() if not k.endswith(('_f', '_h'))} for c in caps]}
def simulate_aaf(cad, require_ngspice=False):
    comps = {c['ref']: c for c in cad['components']}
    for r in ('R1', 'R2', 'R3', 'R4', 'C2', 'C3'):
        if r not in comps or comps[r]['value_si'] is None: raise RuntimeError('FAIL-CLOSED: Missing AAF part: ' + r)
    r1, r2, c2 = comps['R1']['value_si'], comps['R2']['value_si'], comps['C2']['value_si']
    rdiff, esl, esr, cadc = r1 + r2, 0.45e-9, 0.08, 5.0e-12
    nets = cad['pcb']['nets']
    len_p = nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0P', {}).get('length_mm', 0.0)
    len_n = nets.get('ADC_AIN0N', {}).get('length_mm', 0.0) + nets.get('VGA_OUT0N', {}).get('length_mm', 0.0)
    skew = round(abs(nets.get('ADC_AIN0P', {}).get('length_mm', 0.0) - nets.get('ADC_AIN0N', {}).get('length_mm', 0.0)), 3)
    lp, ln_ind = max(0.5, len_p) * 0.32e-9, max(0.5, len_n) * 0.32e-9
    cp_cm, cn_cm = max(0.5, len_p) * 0.07e-12 + 2.0e-12, max(0.5, len_n) * 0.07e-12 + 2.0e-12
    body = [f'Lp midp ainp {lp:.6e}', f'Ln midn ainn {ln_ind:.6e}', f'Cp ainp 0 {cp_cm:.6e}', f'Cn ainn 0 {cn_cm:.6e}', 'Radc ainp ainn 1e6', f'Cadc ainp ainn {cadc:.6e}', f'Rc2 ainp c2a {esr:.4f}', f'Lc2 c2a c2b {esl:.6e}', f'C2 c2b ainn {c2:.6e}']
    diff_lines = ['* AAF Diff', 'Vp inp 0 DC 0 AC 0.5', 'Vn inn 0 DC 0 AC -0.5', f'R1 inp midp {r1:.4f}', f'R2 inn midn {r2:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_diff.txt vdb(ainp,ainn) vp(ainp,ainn)', '.endc', '.end']
    ok_diff, raw_diff, backend = _run_ngspice_deck(diff_lines, 'aaf_diff.txt')
    freqs, mag, ph = [], [], []
    if ok_diff:
        for ln in raw_diff.splitlines():
            p = ln.split()
            if len(p) >= 3: freqs.append(round(float(p[0]), 1)); mag.append(round(float(p[1]), 2)); ph.append(round(math.degrees(float(p[2])), 2))
        ok_diff = len(freqs) > 50
    cm_lines = ['* AAF CMRR', 'Vp inp 0 DC 0 AC 1.0', 'Vn inn 0 DC 0 AC 1.0', f'R1 inp midp {r1 * 1.01:.4f}', f'R2 inn midn {r2 * 0.99:.4f}', *body, '.control', 'set wr_singlescale', 'ac dec 40 10k 200meg', 'wrdata aaf_cm.txt vdb(ainp,ainn)', '.endc', '.end']
    ok_cm, raw_cm, _ = _run_ngspice_deck(cm_lines, 'aaf_cm.txt')
    cmrr_db = [round(-float(ln.split()[1]), 2) for ln in raw_cm.splitlines() if len(ln.split()) >= 2] if ok_cm else []
    ok_cm = len(cmrr_db) == len(freqs) and len(cmrr_db) > 50
    if require_ngspice and not (ok_diff and ok_cm): raise RuntimeError(f'FAIL-CLOSED: ngspice AAF required (diff={ok_diff}, cmrr={ok_cm})')
    idx1 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 1e6))
    idx100 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 100e6))
    return {'freq_hz': freqs, 'mag_db': mag, 'phase_deg': ph, 'cmrr_db': cmrr_db, 'ngspice': bool(ok_diff and ok_cm), 'ngspice_cmrr': bool(ok_cm), 'solver_backend': backend, 'topology': '1st-order passive differential RC (CAD R1+R2, C2 + skew/CMRR)', 'fc_mhz': round(1.0 / (2.0 * math.pi * rdiff * (c2 + cadc)) / 1e6, 4), 'srf_mhz': round(1.0 / (2.0 * math.pi * math.sqrt(c2 * esl)) / 1e6, 1), 'atten_100mhz_db': mag[idx100], 'cmrr_1mhz_db': cmrr_db[idx1], 'cmrr_100mhz_db': cmrr_db[idx100], 'diff_skew_mm': skew, 'cad_parts': {'R1_ohm': r1, 'R2_ohm': r2, 'C2_nf': round(c2 * 1e9, 3)}}
