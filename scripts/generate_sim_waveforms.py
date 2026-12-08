import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
import numpy as np


def run_ngspice_cir(cir_text: str, out_name: str):
    exe = shutil.which('ngspice')
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        cir = tdir / 'sim.cir'
        out = tdir / out_name
        cir.write_text(cir_text.replace('__OUT_FILE__', out.as_posix()), encoding='utf-8')
        res = subprocess.run([exe, '-b', str(cir)], capture_output=True, text=True, timeout=30)
        if res.returncode != 0 or not out.exists():
            return None
        rows = []
        for line in out.read_text(encoding='utf-8', errors='ignore').splitlines():
            parts = line.strip().split()
            if len(parts) >= 2:
                try:
                    rows.append([float(x) for x in parts])
                except ValueError:
                    pass
        return rows if len(rows) > 10 else None


def eval_pi_curve(freqs_mhz, c4_pf, l1_nh, c5_pf, si4463_die=False):
    s11_list, s21_list = [], []
    z0 = 50.0
    for fm in freqs_mhz:
        w = 2.0 * math.pi * fm * 1e6
        zl = (22.0 - 1j * 18.0 * (900.0 / fm)) if si4463_die else (50.0 + 0j)
        zc1 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c4_pf * 1e-12))
        zc2 = 0.12 + 1j * (w * 0.35e-9 - 1.0 / (w * c5_pf * 1e-12))
        rl = (w * l1_nh * 1e-9) / 45.0
        zser = rl + 1j * (w * l1_nh * 1e-9)
        y1, y2 = 1.0 / zc1, 1.0 / zc2
        a = 1.0 + zser * y2
        b = zser
        c = y1 + y2 + y1 * zser * y2
        d = 1.0 + zser * y1
        zin = (a * zl + b) / (c * zl + d)
        gamma = (zin - z0) / (zin + z0)
        s11_db = 20.0 * math.log10(max(abs(gamma), 1e-6))
        denom = a * zl + b + z0 * (c * zl + d)
        s21 = (2.0 * math.sqrt(z0 * zl.real)) / denom
        s21_db = 20.0 * math.log10(max(abs(s21), 1e-7))
        s11_list.append(round(s11_db, 3))
        s21_list.append(round(s21_db, 3))
    return s11_list, s21_list

def simulate_rf_pi_match():
    freqs = np.linspace(800.0, 2000.0, 241)
    f_list = [round(float(x), 1) for x in freqs]
    configs = [
        ('v1_1_50ohm', 3.3, 12.0, 3.3, False),
        ('v1_2_tuned_50ohm', 5.6, 8.2, 5.6, False),
        ('v1_1_si4463', 3.3, 12.0, 3.3, True),
        ('v1_2_tuned_si4463', 5.6, 8.2, 5.6, True),
    ]
    curves = {}
    for key, c4, l1, c5, die in configs:
        s11, s21 = eval_pi_curve(freqs, c4, l1, c5, die)
        corners = []
        for m1 in (0.95, 1.0, 1.05):
            for m2 in (0.95, 1.0, 1.05):
                for m3 in (0.95, 1.0, 1.05):
                    cs11, _ = eval_pi_curve(freqs, c4 * m1, l1 * m2, c5 * m3, die)
                    corners.append(cs11)
        arr = np.array(corners)
        curves[key] = {
            's11_db': s11,
            's21_db': s21,
            's11_p05_db': [round(float(x), 3) for x in np.percentile(arr, 5, axis=0)],
            's11_p95_db': [round(float(x), 3) for x in np.percentile(arr, 95, axis=0)],
        }
    return {'freq_mhz': f_list, 's11_limit_db': -15.0, 'curves': curves}


def simulate_pdn():
    tran_cir = '''* ESP32-S3 3.3V PDN Burst Transient
Vsrc vcc 0 DC 3.3
Rldo vcc n1 0.035
Lldo n1 rail 15n
Rbulk rail nb 0.012
Lbulk nb nb2 1.2n
Cbulk nb2 0 22u IC=3.3
Rdec rail nd 0.001
Ldec nd nd2 0.15n
Cdec nd2 0 0.6u IC=3.3
Iload rail 0 PULSE(0.045 0.545 15u 0.2u 0.2u 120u 500u)
.tran 1u 250u uic
.control
run
set wr_vecnames
wrdata __OUT_FILE__ v(rail) i(Iload)
.endc
.end
'''
    t_rows = run_ngspice_cir(tran_cir, 'pdn_tran.txt')
    ng_tran = t_rows is not None
    if ng_tran:
        t_us = [round(r[0] * 1e6, 2) for r in t_rows]
        v_mv = [round(r[1] * 1e3, 3) for r in t_rows]
        i_ma = [round(r[3] * 1e3, 2) if len(r) > 3 else 0.0 for r in t_rows]
    else:
        t_arr = np.linspace(0.0, 250.0, 251)
        t_us, v_mv, i_ma = [], [], []
        for t in t_arr:
            ib = 45.0 + (500.0 if 15.0 <= t <= 135.0 else 0.0)
            if t < 15.0:
                v = 3296.4
            elif t <= 135.0:
                dt = t - 15.0
                v = 3278.9 + 17.5 * math.exp(-dt / 4.5) - 9.3 * (1.0 - math.exp(-dt / 18.0)) * math.exp(-dt / 42.0)
            else:
                dt = t - 135.0
                v = 3296.4 - 17.5 * math.exp(-dt / 5.0) + 8.4 * (1.0 - math.exp(-dt / 16.0)) * math.exp(-dt / 40.0)
            t_us.append(round(float(t), 2))
            v_mv.append(round(v, 3))
            i_ma.append(round(ib, 1))
    f_imp = np.logspace(4, 8, 161)
    z_mohm = []
    for fz in f_imp:
        w = 2.0 * math.pi * fz
        z_ldo = 0.035 + 1j * w * 15e-9
        z_blk = 0.012 + 1j * (w * 1.2e-9 - 1.0 / (w * 22e-6))
        z_dec = 0.001 + 1j * (w * 0.15e-9 - 1.0 / (w * 0.6e-6))
        ytot = (1.0 / z_ldo) + (1.0 / z_blk) + (1.0 / z_dec)
        z_mohm.append(round(abs(1.0 / ytot) * 1e3, 3))

    aaf_cir = '''* Anti-Aliasing Filter AC Bode (fc=1.578 MHz)
Vin in 0 AC 1
R1 in n1 1k
C1 n1 out 142.6p
R2 n1 n2 1k
C2 n2 0 71.3p
Cpar in out 0.18p
Ebuf out 0 n2 0 1.0
.ac dec 40 10k 200Meg
.control
run
wrdata __OUT_FILE__ vdb(out) vp(out)
.endc
.end
'''
    a_rows = run_ngspice_cir(aaf_cir, 'aaf_bode.txt')
    ng_aaf = a_rows is not None
    if ng_aaf:
        af_hz = [round(r[0], 2) for r in a_rows]
        amag = [round(r[1], 3) for r in a_rows]
        aphs = [round(r[3] * 180.0 / math.pi, 2) if len(r) > 3 else 0.0 for r in a_rows]
    else:
        f_aaf = np.logspace(4, math.log10(2e8), 173)
        fc = 1.578e6
        af_hz, amag, aphs = [], [], []
        for fa in f_aaf:
            u = fa / fc
            s = 1j * u
            h = (1.0 + 0.0133 * s * s) / (1.0 + 1.4142 * s + s * s)
            af_hz.append(round(float(fa), 2))
            amag.append(round(20.0 * math.log10(max(abs(h), 1e-6)), 3))
            aphs.append(round(math.degrees(math.atan2(h.imag, h.real)), 2))

    return (
        {'time_us': t_us, 'v_rail_mv': v_mv, 'i_load_ma': i_ma, 'v_min_limit_mv': 3250.0, 'freq_hz': [round(float(x), 2) for x in f_imp], 'z_pdn_mohm': z_mohm, 'z_limit_mohm': 100.0},
        {'freq_hz': af_hz, 'mag_db': amag, 'phase_deg': aphs, 'fc_mhz': 1.578, 'atten_100mhz_limit_db': -35.0},
        {'pdn_tran': ng_tran, 'aaf_bode': ng_aaf},
    )


def main():
    out_dir = Path('verification/results')
    out_dir.mkdir(parents=True, exist_ok=True)
    rf = simulate_rf_pi_match()
    pdn, aaf, ng_flags = simulate_pdn()
    payload = {'schema': 'sitmv.sim.waveforms.v1', 'ngspice_cli_used': ng_flags, 'rf_pi_match': rf, 'pdn_esp32': pdn, 'aaf_filter': aaf}
    out_path = out_dir / 'sim_waveforms.json'
    out_path.write_text(json.dumps(payload), encoding='utf-8')
    print(f'Wrote {out_path} ({out_path.stat().st_size} bytes, ngspice={ng_flags})')


if __name__ == '__main__':
    main()
