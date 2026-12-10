import math
from pathlib import Path
try:
    import skrf
    HAS_SKRF = True
except ImportError:
    HAS_SKRF = False
S2P_DIR = Path("models/s2p")
S2P_MAP = {("C", 4.7e-12): S2P_DIR / "GRM1555C1H4R7CA01.s2p", ("C", 5.6e-12): S2P_DIR / "GRM1555C1H5R6CA01.s2p", ("L", 7.5e-9): S2P_DIR / "LQW15AN7N5G80.s2p"}
_CACHE = {}
def load_s2p(p):
    if p in _CACHE: return _CACHE[p]
    zo, rows = 50.0, []
    for ln in p.read_text("utf-8").splitlines():
        s = ln.strip()
        if not s or s.startswith(("!","//")): continue
        if s.startswith("#"):
            t = s.upper().split()
            if "R" in t: zo = float(t[t.index("R")+1])
            continue
        v = [float(x) for x in s.split()]
        if len(v) >= 9: rows.append((v[0]*1e6, complex(v[1],v[2]), complex(v[3],v[4]), complex(v[5],v[6]), complex(v[7],v[8])))
    _CACHE[p] = (zo, rows); return zo, rows
def get_s2p_abcd(kind, nom_val, f_hz):
    p = S2P_MAP.get((kind, round(nom_val, 15)))
    if not p or not p.exists(): return None
    zo, rows = load_s2p(p)
    idx = min(range(len(rows)-1), key=lambda i: abs(rows[i][0]-f_hz))
    f0, s11a, s21a, s12a, s22a = rows[idx]
    f1, s11b, s21b, s12b, s22b = rows[idx+1]
    t = max(0.0, min(1.0, (f_hz-f0)/max(f1-f0, 1.0)))
    s11, s21, s12, s22 = s11a+t*(s11b-s11a), s21a+t*(s21b-s21a), s12a+t*(s12b-s12a), s22a+t*(s22b-s22a)
    den = 2.0 * s21
    if abs(den) < 1e-12: return [[1+0j,0j],[0j,1+0j]]
    return [[((1+s11)*(1-s22)+s12*s21)/den, zo*((1+s11)*(1+s22)-s12*s21)/den], [((1-s11)*(1-s22)-s12*s21)/(zo*den), ((1-s11)*(1+s22)+s12*s21)/den]]
def compute_thermal_coupling(t_amb_c=35.0, p_tx_w=0.58, duty=0.35):
    p_avg = 0.22 + p_tx_w * duty
    t_brd = t_amb_c + p_avg * 28.5
    return {"t_amb_c": t_amb_c, "p_avg_w": round(p_avg, 3), "t_board_c": round(t_brd, 2), "skin_limit_pass": t_brd <= 41.0}
def derate_mlcc_vdc_temp(c_nom, pkg, v_dc=3.3, t_c=47.0):
    if c_nom >= 1e-6:
        v0 = 2.6 if pkg == "0805" else 1.9
        fb = 1.0 / (1.0 + ((v_dc / v0) ** 1.65) * 0.58)
        ft = 1.0 - 0.0018 * max(0.0, t_c - 25.0)
        return max(0.25, fb * ft)
    v0 = 6.2 if pkg == "0805" else 4.8
    fb = 1.0 / (1.0 + ((v_dc / v0) ** 1.4) * 0.22)
    ft = 1.0 - 0.0010 * max(0.0, t_c - 25.0)
    return max(0.50, fb * ft)
