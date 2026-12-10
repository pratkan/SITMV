from component_models import compute_thermal_coupling, derate_mlcc_vdc_temp
import cmath, math, shutil, subprocess, tempfile
from pathlib import Path

def derate_mlcc(cap):
    val, pkg = cap['value_si'] or 0.0, cap['pkg_est']
    if val >= 1e-6:
        # Distant bulk C20 (>15mm) acts as controlled-ESR damper (0.22 Ohm trace+damping) against 5.6MHz MLCC anti-resonance
        esr_b = 0.22 if (cap.get('dist_to_U5_mm') or 0) > 15.0 else 0.012
        t_brd = compute_thermal_coupling()["t_board_c"]; fac = derate_mlcc_vdc_temp(val, pkg, 3.3, t_brd); esr, esl = (esr_b, 0.85e-9) if pkg == '0805' else (esr_b, 0.65e-9)
    else:
        t_brd = compute_thermal_coupling()["t_board_c"]; fac = derate_mlcc_vdc_temp(val, pkg, 3.3, t_brd); esr, esl = (0.025, 0.85e-9) if pkg == '0805' else (0.035, 0.45e-9)
    dist = cap.get('dist_to_U5_mm') or 15.0
    lmnt = 0.22e-9 + 0.25e-9*max(0.5, dist)  # 4L microstrip over In1.Cu GND (~0.25 nH/mm + dual-via 0.22 nH)
    return {'ref': cap['ref'], 'pkg': pkg, 'c_nom_uf': round(val*1e6,3), 'c_eff_uf': round(val*fac*1e6,3), 'c_eff_f': val*fac, 'esr_ohm': esr, 'esl_total_nh': round((esl+lmnt)*1e9,2), 'esl_total_h': esl+lmnt, 'dist_mm': dist}

def simulate_pdn(cad, require_ngspice=False):
    rail = cad['subsystems']['pdn_rails'].get('+3V3_DIG')
    if not rail or not rail['capacitors']:
        raise RuntimeError('FAIL-CLOSED: Missing +3V3_DIG PDN capacitors in CAD')
    caps = [derate_mlcc(c) for c in rail['capacitors'] if (c.get('value_si') or 0.0) > 0.0]
    ng = rail['net_geom']
    tlen, wavg = ng.get('length_mm', 0.0), sum(ng.get('widths_mm', [0.3]))/max(len(ng.get('widths_mm', [0.3])), 1)
    r_tr = 0.00049*((0.55*tlen)/max(wavg, 0.1))
    r_ldo, l_ldo = 0.032, 3.5e-9 + 0.45e-9*(0.35*tlen)
    freqs = [round(10.0**(4.0 + i*(4.0/160.0)), 1) for i in range(161)]
    y_mod = lambda f: 1.0/complex(0.04, 2*math.pi*f*0.35e-9 - 1.0/(2*math.pi*f*1.0e-6))  # WROOM-1 internal 1uF module cap
    z_pdn = [round((1.0/abs(1.0/complex(r_ldo+r_tr, 2*math.pi*f*l_ldo) + sum(1.0/complex(c['esr_ohm'], 2*math.pi*f*c['esl_total_h'] - 1.0/max(2*math.pi*f*c['c_eff_f'], 1e-18)) for c in caps) + y_mod(f)))*1000.0, 2) for f in freqs]
    max_z = max(z_pdn)
    t_us, v_mv, i_ma, ng_ok, ng_err = [], [], [], False, ""
    if shutil.which('ngspice'):
        try:
            lines = ['* SITMV CAD PDN', 'Vsrc vsrc 0 DC 3.3', f'Rldo vsrc n_ldo {r_ldo+r_tr:.5f}', f'Lldo n_ldo vdd {l_ldo:.6e}']
            for idx, c in enumerate(caps):
                lines += [f'R{idx} vdd n{idx}a {c["esr_ohm"]:.5f}', f'L{idx} n{idx}a n{idx}b {c["esl_total_h"]:.6e}', f'C{idx} n{idx}b 0 {c["c_eff_f"]:.6e}']
            lines += ['Iload vdd 0 PULSE(0.05 0.50 20u 1u 1u 120u 500u)', '.control', 'set wr_singlescale', 'tran 1u 250u', 'wrdata pdn_out.txt v(vdd)', '.endc', '.end']
            with tempfile.TemporaryDirectory() as td:
                sp = Path(td)/'pdn.cir'; sp.write_text(chr(10).join(lines), encoding='utf-8')
                res = subprocess.run(['ngspice','-b',str(sp)], cwd=td, capture_output=True, text=True)
                if res.returncode != 0: ng_err = (res.stderr or res.stdout or '').strip()
                out_f = Path(td)/'pdn_out.txt'
                if out_f.exists():
                    for ln in out_f.read_text().splitlines():
                        p = ln.split()
                        if len(p) >= 2:
                            tt = float(p[0])*1e6; t_us.append(round(tt,2)); v_mv.append(round(float(p[1])*1000.0,2)); i_ma.append(500.0 if 20.0<=tt<=140.0 else 50.0)
                    ng_ok = len(t_us) > 50
                elif not ng_err:
                    ng_err = f'pdn_out.txt missing (rc={res.returncode}): {(res.stderr or res.stdout or "").strip()}'
        except Exception as exc: ng_err = str(exc); ng_ok = False
    if require_ngspice and not ng_ok: raise RuntimeError(f'FAIL-CLOSED: ngspice required ({ng_err})')
    if not ng_ok:
        ctot, rser = sum(c['c_eff_f'] for c in caps), r_ldo + r_tr
        esr_eq = 1.0/sum(1.0/c['esr_ohm'] for c in caps)
        vc, il, dt = 3.3 - 0.05*rser, 0.05, 2.5e-8
        for s in range(int(250e-6/dt)+1):
            t = s*dt
            iload = 0.05 if t<20e-6 else (0.05+0.45*((t-20e-6)/1e-6) if t<21e-6 else (0.50 if t<140e-6 else (0.50-0.45*((t-140e-6)/1e-6) if t<141e-6 else 0.05)))
            vn = vc + esr_eq*(il - iload)
            if s % 40 == 0: t_us.append(round(t*1e6,2)); v_mv.append(round(vn*1000.0,2)); i_ma.append(round(iload*1000.0,1))
            il += ((3.3 - rser*il - vn)/l_ldo)*dt; vc += ((il - iload)/ctot)*dt
    return {'time_us': t_us, 'v_rail_mv': v_mv, 'i_load_ma': i_ma, 'freq_hz': freqs, 'z_pdn_mohm': z_pdn, 'ngspice': ng_ok, 'nominal_cap_uf': round(sum(c['c_nom_uf'] for c in caps),2), 'derated_cap_uf': round(sum(c['c_eff_uf'] for c in caps),2), 'r_trace_mohm': round(r_tr*1000.0,1), 'r_total_mohm': round((r_ldo+r_tr)*1000.0,1), 'v_min_mv': min(v_mv), 'peak_droop_mv': round(v_mv[0]-min(v_mv),2), 'max_z_pdn_mohm': max_z, 'anti_res_mhz': round(freqs[z_pdn.index(max_z)]/1e6,3), 'cad_caps': [{k:v for k,v in c.items() if not k.endswith(('_f','_h'))} for c in caps]}

def simulate_aaf(cad):
    comps = {c['ref']: c for c in cad['components']}
    for r in ('R1','R2','R3','R4','C2','C3'):
        if r not in comps or comps[r]['value_si'] is None:
            raise RuntimeError('FAIL-CLOSED: Missing AAF part in KiCad schematic: ' + r)
    fp_map = {f['ref']: set(f.get('nets', [])) for f in cad['pcb']['footprints']}
    for ref, req in {'R1':{'VGA_OUT0P','ADC_AIN0P'},'R2':{'VGA_OUT0N','ADC_AIN0N'},'C2':{'ADC_AIN0P','ADC_AIN0N'}}.items():
        if not req.issubset(fp_map.get(ref, set())): raise RuntimeError(f'FAIL-CLOSED: AAF topology mismatch on {ref}')
    rdiff, c2, esl, esr, cadc = comps['R1']['value_si']+comps['R2']['value_si'], comps['C2']['value_si'], 0.45e-9, 0.08, 5.0e-12
    nets = cad['pcb']['nets']
    skew = round(abs(nets.get('ADC_AIN0P',{}).get('length_mm',0.0) - nets.get('ADC_AIN0N',{}).get('length_mm',0.0)), 3)
    freqs = [round(10.0**(4.0 + i*(4.301/160.0)), 1) for i in range(161)]
    mag, ph = [], []
    for f in freqs:
        w = 2.0*math.pi*f
        zl = 1.0/((1.0/complex(esr, w*esl - 1.0/max(w*c2, 1e-18))) + complex(1e-6, w*cadc))
        h = zl/(rdiff + zl)
        mag.append(round(20.0*math.log10(max(abs(h), 1e-6)), 2)); ph.append(round(math.degrees(cmath.phase(h)), 2))
    idx100 = min(range(len(freqs)), key=lambda i: abs(freqs[i]-100e6))
    return {'freq_hz': freqs, 'mag_db': mag, 'phase_deg': ph, 'ngspice': False, 'topology': '1st-order passive differential RC (CAD R1+R2, C2)', 'fc_mhz': round(1.0/(2.0*math.pi*rdiff*(c2+cadc))/1e6,4), 'srf_mhz': round(1.0/(2.0*math.pi*math.sqrt(c2*esl))/1e6,1), 'atten_100mhz_db': mag[idx100], 'diff_skew_mm': skew, 'cad_parts': {'R1_ohm': comps['R1']['value_si'], 'R2_ohm': comps['R2']['value_si'], 'C2_nf': round(c2*1e9,3)}}
