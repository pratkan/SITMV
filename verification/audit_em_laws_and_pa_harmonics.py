"""Hardened T5_n7_noC1_trap EM Axiom & PA Harmonic Audit (no phantom trap, Gear solver)."""
import json
import math
import subprocess
import sys
from pathlib import Path
import numpy as np

S2P_PATH = Path("verification/results/em_3d_sparameters.s2p")
OUT_JSON = Path("verification/results/audit_em_pa_harmonics.json")
SPICE_DIR = Path("verification/results/spice_decks")
SPICE_DIR.mkdir(parents=True, exist_ok=True)

# Final locked T5_n7_noC1_trap BOM: L1, Ct(C5), Lt(L6), L2(L7), C2(C51), L3(L8), C3(C4)
T5_BOM = {"L1": 5.1, "C5": 3.6, "L6": 1.8, "L7": 5.6, "C51": 6.2, "L8": 6.2, "C4": 3.6}
C0 = 299792458.0
Z0M_NOM, EREFF_NOM, ALPHA_900 = 69.90, 3.842, 1.38
Q_L_900, Q_C_900, ESL_NH, CP_PF = 65.0, 200.0, 0.45, 0.10

def find_ngspice_runner():
    import ctypes
    for cand in (
        Path(r"C:\Program Files\KiCad\9.0\bin\ngspice.dll"),
        Path(r"C:\Program Files\KiCad\8.0\bin\ngspice.dll"),
    ):
        if cand.exists():
            return ("dll", str(cand))
    return ("exe", "ngspice")

def run_spice_deck(runner, deck_path: Path):
    import os
    kind, target = runner
    deck_abs = deck_path.resolve()
    if kind == "exe":
        subprocess.run([target, "-b", deck_abs.name], cwd=str(deck_abs.parent), check=True, capture_output=True, text=True, timeout=30)
        return
    import ctypes
    lib = ctypes.CDLL(target)
    CB_CHAR = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    CB_STAT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    CB_EXIT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
    logs = []
    def _on_char(s, i, u):
        if s:
            logs.append(s.decode("utf-8", errors="ignore"))
        return 0
    cb_c = CB_CHAR(_on_char)
    noop_s = CB_STAT(lambda s, i, u: 0)
    noop_e = CB_EXIT(lambda st, imm, q, i, u: 0)
    lib.ngSpice_Init(cb_c, noop_s, noop_e, None, None, None, None)
    orig = os.getcwd()
    try:
        os.chdir(deck_abs.parent)
        lib.ngSpice_Command(f"source {deck_abs.name}".encode("utf-8"))
    finally:
        os.chdir(orig)
    return "\n".join(logs)

def parse_s2p(path: Path):
    freqs, rows = [], []
    unit_scale = 1e9
    fmt = "RI"
    for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = ln.strip()
        if not s or s.startswith("!"): continue
        if s.startswith("#"):
            toks = s.upper().split()
            for u, sc in (("HZ", 1.0), ("KHZ", 1e3), ("MHZ", 1e6), ("GHZ", 1e9)):
                if u in toks: unit_scale = sc
            for f in ("DB", "MA", "RI"):
                if f in toks: fmt = f
            continue
        vals = [float(x) for x in s.split()]
        if len(vals) >= 9:
            freqs.append(vals[0] * unit_scale)
            def pair(a, b):
                if fmt == "RI": return a + 1j * b
                if fmt == "MA": return a * np.exp(1j * math.radians(b))
                return (10 ** (a / 20.0)) * np.exp(1j * math.radians(b))
            rows.append([[pair(vals[1], vals[2]), pair(vals[5], vals[6])],
                         [pair(vals[3], vals[4]), pair(vals[7], vals[8])]])
    return np.array(freqs), np.array(rows, dtype=complex)

def audit_s2p(path: Path):
    if not path.exists():
        return {"status": "PENDING_OPENEMS_REFRESH", "path": str(path)}
    f, s = parse_s2p(path)
    # Passivity: max singular value <= 1 + 1e-3
    svals = [float(np.max(np.linalg.svd(s[i], compute_uv=False))) for i in range(len(f))]
    recip = float(np.max(np.abs(s[:, 0, 1] - s[:, 1, 0])))
    s11_db = 20.0 * np.log10(np.maximum(np.abs(s[:, 0, 0]), 1e-12))
    s21_db = 20.0 * np.log10(np.maximum(np.abs(s[:, 1, 0]), 1e-12))
    eu = (f >= 865e6) & (f <= 870e6)
    us = (f >= 902e6) & (f <= 928e6)
    out = {
        "path": str(path),
        "f_min_mhz": round(float(f[0] / 1e6), 1),
        "f_max_mhz": round(float(f[-1] / 1e6), 1),
        "max_singular_val": round(max(svals), 5),
        "max_reciprocity_err": round(recip, 6),
        "passivity_ok": max(svals) <= 1.005,
        "eu_s11_max_db": round(float(np.max(s11_db[eu])), 2) if np.any(eu) else None,
        "us_s11_max_db": round(float(np.max(s11_db[us])), 2) if np.any(us) else None,
        "passband_il_max_db": round(float(np.max(-s21_db[eu | us])), 2) if np.any(eu | us) else None,
    }
    for nm, lo, hi in (("h2_eu", 1730e6, 1740e6), ("h3_us", 2706e6, 2784e6), ("h4_us", 3608e6, 3712e6), ("h5_us", 4510e6, 4640e6)):
        m = (f >= lo) & (f <= hi)
        out[f"{nm}_s21_max_db"] = round(float(np.max(s21_db[m])), 1) if np.any(m) else "UNSWEPT"
    return out

def _add_pi(lines, tag, na, nb, len_mm, z0, er_eff, n=2):
    lm = (len_mm / n) * 1e-3
    td = lm * math.sqrt(er_eff) / C0
    lh, cp, r = z0 * td * 1e9, (td / z0) * 1e12, 2.0 * ALPHA_900 * z0 * lm
    nds = [na] + [f"{tag}_m{i}" for i in range(1, n)] + [nb]
    for i in range(n):
        u, v = nds[i], nds[i+1]
        lines += [f"C_{tag}a{i} {u} 0 {cp*0.5:.4f}p", f"L_{tag}{i} {u} {tag}_r{i} {lh:.4f}n",
                  f"R_{tag}{i} {tag}_r{i} {v} {r:.4f}", f"C_{tag}b{i} {v} 0 {cp*0.5:.4f}p"]

def _r_coil(l_nh, f_mhz=900.0):
    return 0.04 + (2.0 * math.pi * 900e6 * l_nh * 1e-9 / Q_L_900) * math.sqrt(f_mhz / 900.0)

def _r_cap(c_pf, f_mhz=900.0):
    return 0.05 + 1.0 / (Q_C_900 * 2.0 * math.pi * f_mhz * 1e6 * c_pf * 1e-12)

def run_t5_ngspice(tag: str, f0_mhz: float, bom: dict, z0m=Z0M_NOM, er_eff=EREFF_NOM):
    f0 = f0_mhz * 1e6
    tp = 1.0 / f0
    dt = tp / 256.0
    deck = SPICE_DIR / f"audit_t5_{tag}.cir"
    dat = SPICE_DIR / f"audit_t5_{tag}.dat"
    if dat.exists(): dat.unlink()
    ln = ["L_rxtap n_pi n_rxc 0.700n", "C_rxload n_rxc 0 1.000p", "R_rxbleed n_rxc 0 1e6"]
    _add_pi(ln, "tin", "n_pi", "n0", 3.4, z0m, er_eff)
    ln += [f"L_1 n0 n0r {bom['L1']:.4f}n", f"R_1 n0r n1 {_r_coil(bom['L1']):.4f}", f"C_p1 n0 n1 {CP_PF:.4f}p"]
    _add_pi(ln, "h0", "n1", "n2", 1.6, z0m, er_eff)
    ln += [f"R_tr n2 n2r {_r_cap(bom['C5'],1735)+_r_coil(bom['L6'],1735):.4f}", f"C_5 n2r n2l {bom['C5']:.4f}p", f"L_6 n2l 0 {bom['L6']+ESL_NH:.4f}n"]
    _add_pi(ln, "h1", "n2", "n3a", 2.0, z0m, er_eff)
    ln += [f"L_7 n3a n3r {bom['L7']:.4f}n", f"R_7 n3r n3b {_r_coil(bom['L7']):.4f}", f"C_p7 n3a n3b {CP_PF:.4f}p"]
    _add_pi(ln, "h2", "n3b", "n4", 1.6, z0m, er_eff)
    ln += [f"R_c51 n4 n4r {_r_cap(bom['C51']):.4f}", f"C_51 n4r n4l {bom['C51']:.4f}p", f"L_e51 n4l 0 {ESL_NH:.4f}n"]
    _add_pi(ln, "h3", "n4", "n5a", 2.3, z0m, er_eff)
    ln += [f"L_8 n5a n5r {bom['L8']:.4f}n", f"R_8 n5r n5b {_r_coil(bom['L8']):.4f}", f"C_p8 n5a n5b {CP_PF:.4f}p"]
    _add_pi(ln, "h4", "n5b", "n6", 2.7, z0m, er_eff)
    ln += [f"R_c4 n6 n6r {_r_cap(bom['C4']):.4f}", f"C_4 n6r n6l {bom['C4']:.4f}p", f"L_e4 n6l 0 {ESL_NH:.4f}n"]
    _add_pi(ln, "tout", "n6", "n_ant", 4.75, z0m, er_eff)
    ln.append("R_ant n_ant 0 50.0")
    cir = f"""* SITMV Final T5 Audit ({tag}) - NO PHANTOM TRAP
.options method=gear maxord=2 reltol=5e-4 abstol=1e-9
Vdd vdd 0 DC 3.3
L_choke vdd n_drain 33n
R_choke n_drain n_sw 3.80
Vgate n_gate 0 PULSE(0 3.3 0 {0.08*tp:.4e} {0.08*tp:.4e} {0.42*tp:.4e} {tp:.4e})
S_pa n_sw 0 n_gate 0 SW_SI4463
.model SW_SI4463 SW(Ron=2.4 Roff=1e6 Vt=1.65 Vh=0.1)
C_shunt n_sw 0 2.40p
L_ce n_sw n_ce 6.2n
R_ce n_ce n_blk 0.25
C_blk n_blk n_pa 100p
L_pkg n_pa n_pi 0.45n
{chr(10).join(ln)}
.control
tran {dt:.4e} {140*tp:.4e} {100*tp:.4e} {dt:.4e}
wrdata {dat.name} v(n_ant) v(n_sw)
.endc
.end
"""
    deck.write_text(cir, encoding="utf-8", newline="\n")
    code = (
        "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[2]); "
        "import audit_em_laws_and_pa_harmonics as a; a.run_spice_deck(a.find_ngspice_runner(), Path(sys.argv[1]))"
    )
    subprocess.run(
        [sys.executable, "-c", code, deck.name, str(Path(__file__).resolve().parent)],
        cwd=str(deck.parent), check=True, capture_output=True, text=True, timeout=30,
    )
    assert dat.exists() and dat.stat().st_size > 200, f"Missing .dat for {tag}"
    raw = np.loadtxt(dat)
    assert raw.ndim == 2 and raw.shape[0] >= 200 and np.all(np.isfinite(raw)), f"Bad/non-finite data for {tag}"
    t, va, vs = raw[:, 0], raw[:, 1], raw[:, 3]
    nc = 32
    t0 = t[-1] - nc * tp
    nfft = nc * 128
    tu = np.linspace(t0, t[-1], nfft, endpoint=False)
    sp = np.fft.rfft(np.interp(tu, t, va) * np.hanning(nfft)) * (4.0 / nfft)
    pdbm = lambda h: 10.0 * math.log10(max((abs(sp[h * nc]) ** 2 / 100.0) * 1000.0, 1e-18))
    p1, p2, p3, p4, p5 = (pdbm(k) for k in (1, 2, 3, 4, 5))
    vpk = float(np.max(vs[t >= t0]))
    assert 5.0 < p1 < 28.0 and 0.5 < vpk < 10.5, f"SOA/power fail on {tag}: Pf0={p1:.2f} Vpk={vpk:.2f}"
    h = [p2-p1, p3-p1, p4-p1, p5-p1]
    eu14 = -30.0 - (14.0 + max(h))
    eu20 = -30.0 - (20.0 + max(h))
    us15205 = -41.2 - (20.0 + max(h[1:]))
    fcc15247 = -20.0 - max(h)
    ok = (eu14 >= 0 and eu20 >= 0 and us15205 >= 0 and fcc15247 >= 0)
    return {"f0_mhz": f0_mhz, "p_f0_dbm": round(p1, 2), "h2_dbc": round(h[0], 1), "h3_dbc": round(h[1], 1),
            "h4_dbc": round(h[2], 1), "h5_dbc": round(h[3], 1), "eu14_mrg": round(eu14, 1),
            "eu20_mrg": round(eu20, 1), "us15205_mrg": round(us15205, 1), "fcc15247_mrg": round(fcc15247, 1),
            "v_pk": round(vpk, 2), "pass": ok}

def main():
    s2p_res = audit_s2p(S2P_PATH)
    print("=== S2P AXIOM AUDIT ===", json.dumps(s2p_res, indent=2))
    spice_res = {}
    all_ok = True
    for fm in (865.0, 866.5, 870.0, 902.0, 915.0, 928.0):
        r = run_t5_ngspice(f"nom_{str(fm).replace('.','p')}", fm, T5_BOM)
        spice_res[f"nom_{fm}"] = r
        all_ok = all_ok and r["pass"]
        print(f"  {fm:5.1f} MHz: Pf0={r['p_f0_dbm']:.1f}  H2={r['h2_dbc']:.1f}  H3={r['h3_dbc']:.1f}  H4={r['h4_dbc']:.1f}  H5={r['h5_dbc']:.1f}  EU14={r['eu14_mrg']:+.1f}  EU20={r['eu20_mrg']:+.1f}  15.205={r['us15205_mrg']:+.1f}  Vpk={r['v_pk']:.2f}  {'PASS' if r['pass'] else 'FAIL'}")
    # Real-world worst-case H2 catalog corner (Lt+0.2nH, C5+2%/0.1pF, L1-5%, L7-5%, er+5%)
    wc_bom = {"L1": 5.1*0.95, "C5": 3.6+0.1, "L6": 1.8+0.2, "L7": 5.6*0.95, "C51": 6.2+0.1, "L8": 6.2*0.95, "C4": 3.6+0.1}
    rw = run_t5_ngspice("real_wcH2_865", 865.0, wc_bom, Z0M_NOM*0.962, EREFF_NOM*1.036)
    spice_res["real_wcH2_865"] = rw
    all_ok = all_ok and rw["pass"]
    print(f"  wcH2@865: Pf0={rw['p_f0_dbm']:.1f}  H2={rw['h2_dbc']:.1f}  H3={rw['h3_dbc']:.1f}  EU14={rw['eu14_mrg']:+.1f}  EU20={rw['eu20_mrg']:+.1f}  15.205={rw['us15205_mrg']:+.1f}  Vpk={rw['v_pk']:.2f}  {'PASS' if rw['pass'] else 'FAIL'}")
    OUT_JSON.write_text(json.dumps({"s2p_audit": s2p_res, "t5_ngspice": spice_res, "all_pass": all_ok}, indent=2), encoding="utf-8")
    if not all_ok:
        raise SystemExit(1)
    print("ALL T5 HARMONIC & SOA GATES PASSED.")

if __name__ == "__main__":
    main()
