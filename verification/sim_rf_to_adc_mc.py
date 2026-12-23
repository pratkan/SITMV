#!/usr/bin/env python3
"""1,000-trial RF-to-ADC Monte Carlo co-simulation with temperature drift for SITMV v2.1.2-eco.

Modes:
  1) Default (actual v2.1.2-eco BOM + PCB T5 em_3d_sparameters.s2p):
     python verification/sim_rf_to_adc_mc.py
  2) A/B test zero-PCB-edit balanced FDA BOM (R9=R11=R12=6.04k):
     python verification/sim_rf_to_adc_mc.py --balanced-bom-test
  3) Swap in tissue-antenna .s2p later (no code edits):
     python verification/sim_rf_to_adc_mc.py --tissue-s2p path/to/tissue_antenna.s2p
"""

from __future__ import annotations

import argparse
import cmath
import csv
import json
import math
import random
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAD_JSON = ROOT / "verification" / "results" / "cad_extracted_params.json"
DEFAULT_S2P = ROOT / "verification" / "results" / "em_3d_sparameters.s2p"
OUT_DIR = ROOT / "verification" / "results"

# Configurable typical datasheet parameters — verify against exact vendor PDF revisions before formal sign-off.
IC_DEFAULTS = {
    # +3V3_ANA LDO (LP5907MFX-3.3) -> drives U2 internal mid-supply VOCM = VDD/2
    "vdd_ana_v": 3.300,
    "vdd_ana_tol_pct": 2.0,
    "vdd_ana_tempco_max_ppm_c": 80.0,
    # U3: SKY13575-639LF SPDT switch
    "u3_il_db": 0.45,
    "u3_il_tol_db": 0.15,
    "u3_il_tempco_max_db_c": 0.0020,
    "u3_phase_tempco_max_deg_c": 0.015,
    # U10: QPL9547TR7 LNA
    "u10_gain_db": 19.5,
    "u10_gain_tol_db": 1.0,
    "u10_gain_tempco_typ_db_c": -0.012,
    "u10_gain_tempco_tol_db_c": 0.004,
    "u10_phase_tempco_max_deg_c": 0.040,
    # U11: AD8302ARUZ gain/phase detector (10 mV/deg, 30 mV/dB, VREF = 1.8 V)
    "u11_vref_v": 1.800,
    "u11_vref_tol_pct": 1.0,
    "u11_vref_tempco_max_ppm_c": 50.0,
    "u11_vphs_mid_v": 0.900,
    "u11_vphs_slope_v_deg": 0.010,
    "u11_vphs_slope_tol_pct": 2.5,
    "u11_vphs_slope_tempco_max_ppm_c": 120.0,
    "u11_vphs_offset_deg": 0.0,
    "u11_vphs_offset_tol_deg": 1.5,
    "u11_vphs_offset_tempco_max_deg_c": 0.025,
    "u11_vmag_slope_v_db": 0.030,
    "u11_vmag_slope_tol_pct": 2.5,
    "u11_vmag_tempco_max_db_c": 0.020,
    "u11_rin_ohm": 3000.0,
    "u11_cin_pf": 1.0,
    "u11_rf_noise_deg_rms": 0.03,
    # U2: THS4521ID FDA (powered from +3V3_ANA, VOCM pin bypassed via C36 -> VDD/2)
    "u2_vos_mv": 0.0,
    "u2_vos_tol_mv": 2.0,
    "u2_vos_tempco_max_uv_c": 8.0,
    "u2_vocm_os_tol_mv": 10.0,
    "u2_vocm_tempco_max_uv_c": 50.0,
    "u2_noise_vrms": 4.0e-6,
    # U1: ADS131M02IPWR 24-bit delta-sigma ADC
    "u1_vref_v": 1.200,
    "u1_vref_tol_pct": 0.2,
    "u1_vref_tempco_max_ppm_c": 15.0,
    "u1_gain_err_pct": 0.15,
    "u1_gain_tempco_max_ppm_c": 10.0,
    "u1_offset_tol_mv": 0.05,
    "u1_offset_tempco_max_uv_c": 1.0,
    "u1_bits": 24,
    "u1_pga_gain": 1.0,
    "u1_in_noise_vrms": 5.0e-6,
    "u1_rin_diff_ohm": 330000.0,
}

PASSIVE_SPECS = {
    "t5_cap_tol_pct": 2.0,
    "t5_cap_ppm_c": 30.0,
    "t5_ind_tol_pct": 2.0,
    "t5_ind_ppm_c": 50.0,
    "res_1pct_tol_pct": 1.0,
    "res_1pct_ppm_c": 100.0,
    "aaf_np0_tol_pct": 5.0,
    "aaf_np0_ppm_c": 30.0,
    "rf_ac_cap_tol_pct": 5.0,
    "rf_ac_cap_ppm_c": 200.0,
}

# ── Touchstone v1.0 parser & 2-port wave-matrix cascade ──────────────────────

FREQ_SCALE = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}


def _to_complex(a: float, b: float, fmt: str) -> complex:
    if fmt == "RI":
        return complex(a, b)
    if fmt == "MA":
        return cmath.rect(a, math.radians(b))
    if fmt == "DB":
        return cmath.rect(10.0 ** (a / 20.0), math.radians(b))
    raise ValueError(f"Unsupported Touchstone format: {fmt}")


def load_s2p(path: Path) -> tuple[float, list[tuple[float, list[list[complex]]]]]:
    f_scale, fmt, z0, header_seen = 1e9, "MA", 50.0, False
    nums: list[float] = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("!", 1)[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            toks = line[1:].upper().split()
            i = 0
            while i < len(toks):
                t = toks[i]
                if t in FREQ_SCALE:
                    f_scale = FREQ_SCALE[t]
                elif t in ("RI", "MA", "DB"):
                    fmt = t
                elif t == "R" and i + 1 < len(toks):
                    z0 = float(toks[i + 1])
                    i += 1
                i += 1
            header_seen = True
            continue
        if header_seen:
            nums.extend(float(tok) for tok in line.split())
    if len(nums) < 9:
        raise ValueError(f"Insufficient .s2p data in {path}")
    pts = []
    for idx in range(len(nums) // 9):
        off = idx * 9
        pts.append((
            nums[off] * f_scale,
            [
                [_to_complex(nums[off + 1], nums[off + 2], fmt), _to_complex(nums[off + 5], nums[off + 6], fmt)],
                [_to_complex(nums[off + 3], nums[off + 4], fmt), _to_complex(nums[off + 7], nums[off + 8], fmt)],
            ],
        ))
    pts.sort(key=lambda x: x[0])
    return z0, pts


def interp_s2p(pts: list[tuple[float, list[list[complex]]]], f_hz: float) -> list[list[complex]]:
    if f_hz <= pts[0][0]:
        return pts[0][1]
    if f_hz >= pts[-1][0]:
        return pts[-1][1]
    lo, hi = 0, len(pts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if pts[mid][0] <= f_hz:
            lo = mid
        else:
            hi = mid
    f0, s0 = pts[lo]
    f1, s1 = pts[hi]
    a = (f_hz - f0) / max(f1 - f0, 1e-9)
    return [[s0[r][c] + a * (s1[r][c] - s0[r][c]) for c in range(2)] for r in range(2)]


def _safe_div(a: complex, b: complex) -> complex:
    return a / b if abs(b) > 1e-18 else complex(1e12, 0.0)


def s_to_t(s: list[list[complex]]) -> list[list[complex]]:
    det_s = s[0][0] * s[1][1] - s[0][1] * s[1][0]
    return [[_safe_div(-det_s, s[1][0]), _safe_div(s[0][0], s[1][0])], [_safe_div(-s[1][1], s[1][0]), _safe_div(1.0 + 0j, s[1][0])]]


def t_to_s(t: list[list[complex]]) -> list[list[complex]]:
    det_t = t[0][0] * t[1][1] - t[0][1] * t[1][0]
    return [[_safe_div(t[0][1], t[1][1]), _safe_div(det_t, t[1][1])], [_safe_div(1.0 + 0j, t[1][1]), _safe_div(-t[1][0], t[1][1])]]


def mmul2(a: list[list[complex]], b: list[list[complex]]) -> list[list[complex]]:
    return [
        [a[0][0] * b[0][0] + a[0][1] * b[1][0], a[0][0] * b[0][1] + a[0][1] * b[1][1]],
        [a[1][0] * b[0][0] + a[1][1] * b[1][0], a[1][0] * b[0][1] + a[1][1] * b[1][1]],
    ]


def cascade_s(s_a: list[list[complex]], s_b: list[list[complex]]) -> list[list[complex]]:
    return t_to_s(mmul2(s_to_t(s_a), s_to_t(s_b)))


def abcd_to_s(m: list[list[complex]], z0: float = 50.0) -> list[list[complex]]:
    a, b, c, d = m[0][0], m[0][1], m[1][0], m[1][1]
    den = a + b / z0 + c * z0 + d
    det = a * d - b * c
    return [[(a + b / z0 - c * z0 - d) / den, 2.0 * det / den], [2.0 / den, (-a + b / z0 - c * z0 + d) / den]]


def loaded_v_transfer(s: list[list[complex]], z_s: complex, z_l: complex, z0: float = 50.0) -> complex:
    gs = (z_s - z0) / (z_s + z0)
    gl = (z_l - z0) / (z_l + z0)
    det_s = s[0][0] * s[1][1] - s[0][1] * s[1][0]
    den = 1.0 - s[0][0] * gs - s[1][1] * gl + det_s * gs * gl
    return _safe_div(s[1][0], den) * (1.0 + gl)


# ── T5 7-element delta-ABCD model ────────────────────────────────────────────

def y_cap0402(f_hz: float, c_val: float, q0: float = 240.0, esl: float = 0.25e-9, cpad: float = 0.06e-12) -> complex:
    w = 2.0 * math.pi * f_hz
    xc = 1.0 / max(w * c_val, 1e-18)
    zc = complex(max(0.05, xc / q0), w * esl - xc)
    return (1.0 / zc) + complex(0.0, w * cpad)


def z_ind0402(f_hz: float, l_val: float, q900: float = 38.0, srf_ghz: float = 5.2, rdc: float = 0.12) -> complex:
    w = 2.0 * math.pi * f_hz
    zcore = complex(rdc + (w * l_val / q900) * math.sqrt(max(f_hz, 1e6) / 900e6), w * l_val)
    cpar = 1.0 / (((2.0 * math.pi * srf_ghz * 1e9) ** 2) * max(l_val, 1e-12))
    return 1.0 / ((1.0 / zcore) + complex(0.0, w * cpar))


def t5_abcd(f_hz: float, c4: float, l8: float, c51: float, l7: float, c5: float, l6: float, l1: float) -> list[list[complex]]:
    z_trap = (1.0 / y_cap0402(f_hz, c5)) + z_ind0402(f_hz, l6)
    y_trap = 1.0 / z_trap if abs(z_trap) > 1e-12 else complex(1e12, 0.0)
    m = [[1 + 0j, 0j], [0j, 1 + 0j]]
    for st in (
        [[1 + 0j, 0j], [y_cap0402(f_hz, c4), 1 + 0j]],
        [[1 + 0j, z_ind0402(f_hz, l8)], [0j, 1 + 0j]],
        [[1 + 0j, 0j], [y_cap0402(f_hz, c51), 1 + 0j]],
        [[1 + 0j, z_ind0402(f_hz, l7)], [0j, 1 + 0j]],
        [[1 + 0j, 0j], [y_trap, 1 + 0j]],
        [[1 + 0j, z_ind0402(f_hz, l1)], [0j, 1 + 0j]],
    ):
        m = mmul2(m, st)
    return m


# ── Exact THS4521 + unbuffered R22/R23 divider KCL solver ───────────────────

def solve_fda_kcl(
    v_phs: float, u11_vref: float, v_ocm: float, vos: float,
    r9: float, r10: float, r11: float, r12: float, r22: float, r23: float,
) -> tuple[float, float, float]:
    """Exact DC KCL for U2 (THS4521ID) with R9/R10 inputs, R11/R12 feedback, and R22/R23 divider on FDA_REF_0V9."""
    r_th = (r22 * r23) / (r22 + r23)
    v_th = u11_vref * r23 / (r22 + r23)
    r10_eff = r10 + r_th
    a11, a12 = r9 + r12, 0.5 * r9
    b1 = r12 * v_phs + r9 * v_ocm - (r9 + r12) * vos
    a21, a22 = r10_eff + r11, -0.5 * r10_eff
    b2 = r11 * v_th + r10_eff * v_ocm
    det = a11 * a22 - a12 * a21
    v_inn = (b1 * a22 - a12 * b2) / det
    v_diff = (a11 * b2 - a21 * b1) / det
    v_ref09_loaded = v_th + (v_inn - v_th) * (r_th / r10_eff)
    g_eff = ((r10_eff + r11) * r12) / (-det)
    return v_diff, v_ref09_loaded, g_eff


# ── CAD loader ───────────────────────────────────────────────────────────────

def load_cad_params(balanced_bom_test: bool = False) -> tuple[dict[str, float], dict[str, str]]:
    defaults = {
        "C4": 3.6e-12, "L8": 6.2e-9, "C51": 6.2e-12, "L7": 5.6e-9,
        "C5": 3.6e-12, "L6": 1.8e-9, "L1": 5.1e-9,
        "C45": 1.0e-9, "C46": 1.0e-9, "R20": 52.3, "R21": 52.3,
        "R22": 10000.0, "R23": 10000.0,
        "R9": 1000.0, "R10": 1000.0, "R11": 1000.0, "R12": 1000.0,
        "R1": 1000.0, "R2": 1000.0, "C2": 15.0e-9,
    }
    vals = dict(defaults)
    sources = {k: "DEFAULT" for k in defaults}
    if CAD_JSON.is_file():
        cad = json.loads(CAD_JSON.read_text(encoding="utf-8"))
        comps = {c["ref"]: c for c in cad.get("components", []) if c.get("value_si") is not None}
        for ref in list(defaults.keys()):
            if ref in comps and comps[ref]["value_si"] > 0:
                vals[ref] = float(comps[ref]["value_si"])
                sources[ref] = f"CAD({comps[ref]['value']})"
        for fp in cad.get("pcb", {}).get("footprints", []):
            ref, nets = fp.get("ref", ""), set(fp.get("nets", []))
            if ref.startswith("R") and ref != "R22" and {"FDA_REF_0V9", "GND"}.issubset(nets):
                if ref in comps and comps[ref]["value_si"] > 0:
                    vals["R23"] = float(comps[ref]["value_si"])
                    sources["R23"] = f"CAD({ref}={comps[ref]['value']})"
                    break
    if balanced_bom_test:
        for ref in ("R9", "R11", "R12"):
            vals[ref] = 6040.0
            sources[ref] = "OVERRIDE(6.04k_balanced)"
    return vals, sources


# ── Sampling, stats, correlation, physical ngspice corner deck ───────────────

def draw_abs(rng: random.Random, half_span: float, dist: str) -> float:
    if half_span <= 0.0:
        return 0.0
    if dist == "normal":
        return max(-half_span, min(half_span, rng.gauss(0.0, half_span / 3.0)))
    return rng.uniform(-half_span, half_span)


def draw_frac(rng: random.Random, tol_pct: float, dist: str) -> float:
    return draw_abs(rng, tol_pct / 100.0, dist)


def percentile(xs_sorted: list[float], p: float) -> float:
    pos = (p / 100.0) * (len(xs_sorted) - 1)
    lo = int(math.floor(pos))
    hi = min(len(xs_sorted) - 1, lo + 1)
    return xs_sorted[lo] + (pos - lo) * (xs_sorted[hi] - xs_sorted[lo])


def stats_block(vals: list[float]) -> dict[str, float]:
    s = sorted(vals)
    mean = sum(s) / len(s)
    sd = math.sqrt(sum((x - mean) ** 2 for x in s) / max(len(s) - 1, 1))
    return {
        "mean": round(mean, 5), "std": round(sd, 5), "median": round(percentile(s, 50.0), 5),
        "p01": round(percentile(s, 1.0), 5), "p05": round(percentile(s, 5.0), 5),
        "p95": round(percentile(s, 95.0), 5), "p99": round(percentile(s, 99.0), 5),
        "min": round(s[0], 5), "max": round(s[-1], 5),
        "minus_3sigma": round(mean - 3.0 * sd, 5), "plus_3sigma": round(mean + 3.0 * sd, 5),
    }


def pearson_r(xs: list[float], ys: list[float]) -> float:
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx > 1e-18 and dy > 1e-18 else 0.0


def phase_fold_deg(phi_deg: float) -> float:
    return abs(((phi_deg + 180.0) % 360.0) - 180.0)


def _run_ngspice_dll(net_lines: list[str], cmds: list[str]) -> tuple[bool, str, str]:
    import ctypes
    dll = next((q for q in [Path("C:/Program Files/KiCad/9.0/bin/ngspice.dll"), *sorted(Path("C:/Program Files/KiCad").glob("*/bin/ngspice.dll"), reverse=True)] if q.is_file()), None)
    if not dll:
        return False, "ngspice.dll not found", "none"
    logs: list[str] = []
    lib = ctypes.CDLL(str(dll))
    SC = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    SS = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
    EX = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
    BG = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
    cb_sc = SC(lambda msg, i, ptr: (logs.append(msg.decode("utf-8", "replace")) if msg else None) or 0)
    cb_ss, cb_ex, cb_bg = SS(lambda msg, i, ptr: 0), EX(lambda st, im, qu, i, ptr: 0), BG(lambda r, i, ptr: 0)
    lib.ngSpice_Init.argtypes = [SC, SS, EX, ctypes.c_void_p, ctypes.c_void_p, BG, ctypes.c_void_p]
    lib.ngSpice_Init.restype = ctypes.c_int
    lib.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
    lib.ngSpice_Circ.restype = ctypes.c_int
    lib.ngSpice_Command.argtypes = [ctypes.c_char_p]
    lib.ngSpice_Command.restype = ctypes.c_int
    if lib.ngSpice_Init(cb_sc, cb_ss, cb_ex, None, None, cb_bg, None) != 0:
        return False, "ngSpice_Init failed", str(dll)
    arr = (ctypes.c_char_p * (len(net_lines) + 1))(*[ln.encode("utf-8") for ln in net_lines], None)
    if lib.ngSpice_Circ(arr) != 0:
        return False, "\n".join(logs[-10:]), str(dll)
    for cmd in cmds:
        lib.ngSpice_Command(cmd.encode("utf-8"))
    return True, "\n".join(logs), str(dll)


def write_and_run_ngspice_corners(corners: list[dict], cir_path: Path) -> dict:
    net = ["* SITMV v2.1.2-eco Physical Baseband Corner Cross-Check (R22/R23/R9/R10/R11/R12/R1/R2/C2)"]
    for idx, c in enumerate(corners):
        net.extend([
            f"* --- Corner: {c['name']} ---",
            f"VPHS_{idx} vphs_{idx} 0 DC {c['v_phs_v']:.8f} AC 1",
            f"VREF_{idx} vref_{idx} 0 DC {c['u11_vref_v']:.8f}",
            f"R22_{idx} vref_{idx} ref09_{idx} {c['R22']:.6f}",
            f"R23_{idx} ref09_{idx} 0 {c['R23']:.6f}",
            f"R9_{idx} vphs_{idx} inp_{idx} {c['R9']:.6f}",
            f"R10_{idx} ref09_{idx} inn_{idx} {c['R10']:.6f}",
            f"R11_{idx} inn_{idx} fdap_{idx} {c['R11']:.6f}",
            f"R12_{idx} inp_{idx} fdan_{idx} {c['R12']:.6f}",
            f"VOS_{idx} inp_{idx} inpo_{idx} DC {c['vos_v']:.8f}",
            f"Bfdap_{idx} fdap_{idx} 0 V={c['v_ocm_v']:.8f} + 5e5*(v(inpo_{idx})-v(inn_{idx}))",
            f"Bfdan_{idx} fdan_{idx} 0 V={c['v_ocm_v']:.8f} - 5e5*(v(inpo_{idx})-v(inn_{idx}))",
            f"R1_{idx} fdap_{idx} adcp_{idx} {c['R1']:.6f}",
            f"R2_{idx} fdan_{idx} adcn_{idx} {c['R2']:.6f}",
            f"C2_{idx} adcp_{idx} adcn_{idx} {c['C2']:.12e}",
            f"Radc_{idx} adcp_{idx} adcn_{idx} {c.get('R_adc', 330000.0):.1f}",
            f"Eout_{idx} out_{idx} 0 adcp_{idx} adcn_{idx} 1.0",
            f"Rout_{idx} out_{idx} 0 1MEG",
        ])
    cmds = ["op", *[f"print v(out_{i})" for i in range(len(corners))], "ac dec 20 1 200MEG", "meas ac h_100m_0 find vdb(out_0) at=100MEG"]
    cli_deck = [*net, ".control", "set filetype=ascii", *cmds, "quit", ".endc", ".end"]
    cir_path.write_text("\n".join(cli_deck) + "\n", encoding="utf-8", newline="\n")
    ng = shutil.which("ngspice") or shutil.which("ngspice_con")
    if ng:
        proc = subprocess.run([ng, "-b", str(cir_path)], capture_output=True, text=True, timeout=30)
        ok, out, backend = (proc.returncode == 0), proc.stdout + "\n" + proc.stderr, ng
    else:
        ok, out, backend = _run_ngspice_dll([*net, ".end"], cmds)
    max_err_mv, checks = 0.0, []
    for idx, c in enumerate(corners):
        m = re.search(rf"v\(out_{idx}\)\s*=\s*([+\-0-9.eE]+)", out)
        if m:
            ng_v = float(m.group(1))
            err_mv = abs(ng_v - c["py_v_diff_v"]) * 1e3
            max_err_mv = max(max_err_mv, err_mv)
            checks.append({"corner": c["name"], "py_mv": round(c["py_v_diff_v"] * 1e3, 4), "ng_mv": round(ng_v * 1e3, 4), "abs_err_mv": round(err_mv, 5)})
    m_ac = re.search(r"h_100m_0\s*=\s*([+\-0-9.eE]+)", out)
    return {
        "ran": bool(ok) and len(checks) == len(corners),
        "backend": backend,
        "cir_path": str(cir_path),
        "max_abs_err_mv": round(max_err_mv, 5),
        "aaf_100mhz_db_ngspice": round(float(m_ac.group(1)), 3) if m_ac else None,
        "checks": checks,
    }


def eval_chain(
    f_hz: float,
    s_em_nom: list[list[complex]],
    s_tissue: list[list[complex]] | None,
    t5_nom_s: list[list[complex]],
    vals: dict[str, float],
    ic: dict[str, float],
    phi_test_deg: float,
    z_si: complex,
    f_bb_hz: float,
    dt_c: float,
    d: dict[str, float],
    tc: dict[str, float],
    nom_v_diff: float,
    g_eff_nom: float,
    z0: float = 50.0,
) -> dict[str, float]:
    def pval(name: str) -> float:
        return vals[name] * (1.0 + d[name]) * (1.0 + tc[name] * 1e-6 * dt_c)

    t5_mc_s = abcd_to_s(t5_abcd(f_hz, pval("C4"), pval("L8"), pval("C51"), pval("L7"), pval("C5"), pval("L6"), pval("L1")), z0=z0)
    if s_tissue is not None:
        s_t5_eff = [
            [s_em_nom[0][0], s_em_nom[0][1] * _safe_div(t5_mc_s[0][1], t5_nom_s[0][1])],
            [s_em_nom[1][0] * _safe_div(t5_mc_s[1][0], t5_nom_s[1][0]), s_em_nom[1][1]],
        ]
        s_rf = cascade_s(s_t5_eff, s_tissue)
        z_in_rf = z0
    else:
        ratio = _safe_div(t5_mc_s[1][0], t5_nom_s[1][0])
        s21_p = s_em_nom[1][0] * ratio
        if abs(s21_p) > 0.9995:
            s21_p = cmath.rect(0.9995, cmath.phase(s21_p))
        s_rf = [[s_em_nom[0][0], s_em_nom[0][1] * ratio], [s21_p, s_em_nom[1][1]]]
        z_in_rf = z_si

    # AD8302 INPA/INPB AC-coupling & shunt termination
    w_rf = 2.0 * math.pi * f_hz
    c45, c46, r20, r21 = pval("C45"), pval("C46"), pval("R20"), pval("R21")
    z_u11 = 1.0 / ((1.0 / ic["u11_rin_ohm"]) + complex(0.0, w_rf * ic["u11_cin_pf"] * 1e-12))
    z_sh_a = 1.0 / ((1.0 / r20) + (1.0 / z_u11))
    z_sh_b = 1.0 / ((1.0 / r21) + (1.0 / z_u11))
    z_inpa = z_sh_a + complex(0.0, -1.0 / (w_rf * c45))
    z_inpb = z_sh_b + complex(0.0, -1.0 / (w_rf * c46))
    h_det_ratio = _safe_div(z_sh_a / z_inpa, z_sh_b / z_inpb)

    v_rf_tx = loaded_v_transfer(s_rf, z_in_rf, z_inpa if s_tissue is not None else complex(z0, 0.0), z0=z0)
    rf_il_db = 20.0 * math.log10(max(abs(v_rf_tx), 1e-9))
    rf_phase_deg = math.degrees(cmath.phase(v_rf_tx))

    # Active RF front-end: U3 (SKY13575) + U10 (QPL9547)
    u3_il_db = ic["u3_il_db"] + d["u3_il"] + tc["u3_il_db_c"] * dt_c
    u10_gain_db = ic["u10_gain_db"] + d["u10_gain"] + tc["u10_gain_db_c"] * dt_c
    fe_phase_drift_deg = (tc["u3_phi_deg_c"] + tc["u10_phi_deg_c"]) * dt_c
    total_rf_gain_db = rf_il_db - u3_il_db + u10_gain_db + 20.0 * math.log10(max(abs(h_det_ratio), 1e-9))

    # U11 AD8302 phase & magnitude outputs (VREF tracks internal scaling constants per ADI Rev B)
    u11_vref = ic["u11_vref_v"] * (1.0 + d["u11_vref"]) * (1.0 + tc["u11_vref_ppm"] * 1e-6 * dt_c)
    vref_scale = (u11_vref / ic["u11_vref_v"]) if ic.get("u11_vref_ratiometric", True) else 1.0
    vphs_mid = ic["u11_vphs_mid_v"] * vref_scale
    k_phi = ic["u11_vphs_slope_v_deg"] * vref_scale * (1.0 + d["u11_phi_slope"]) * (1.0 + tc["u11_phi_slope_ppm"] * 1e-6 * dt_c)
    phi_os = ic["u11_vphs_offset_deg"] + d["u11_phi_os"] + tc["u11_phi_os_deg_c"] * dt_c
    phi_eff = phase_fold_deg(phi_test_deg + math.degrees(cmath.phase(h_det_ratio)) + fe_phase_drift_deg + phi_os + d["rf_phase_shift_deg"])
    v_phs = max(0.0, min(u11_vref, vphs_mid + (phi_eff - 90.0) * k_phi))
    mag_drift_db = tc["u11_vmag_db_c"] * dt_c

    # U2 THS4521ID exact KCL with unbuffered R22/R23 divider and +3V3_ANA -> VOCM coupling
    vdd_ana = ic["vdd_ana_v"] * (1.0 + d["vdd_ana"]) * (1.0 + tc["vdd_ana_ppm"] * 1e-6 * dt_c)
    v_ocm = 0.5 * vdd_ana + d["u2_vocm_os_v"] + tc["u2_vocm_uv_c"] * 1e-6 * dt_c
    vos_fda = ic["u2_vos_mv"] * 1e-3 + d["u2_vos_v"] + tc["u2_vos_uv_c"] * 1e-6 * dt_c
    r9, r10, r11, r12, r22, r23 = pval("R9"), pval("R10"), pval("R11"), pval("R12"), pval("R22"), pval("R23")
    v_fda_diff, v_ref09_loaded, g_fda_eff = solve_fda_kcl(v_phs, u11_vref, v_ocm, vos_fda, r9, r10, r11, r12, r22, r23)

    # Differential RC AAF (R1, R2, C2) loaded by ADS131M02 diff Rin (330 kOhm @ Gain=1)
    r1, r2, c2 = pval("R1"), pval("R2"), pval("C2")
    r_adc = float(ic.get("u1_rin_diff_ohm", 330000.0))
    r_aaf = r1 + r2
    k_adc_dc = r_adc / (r_adc + r_aaf)
    r_aaf_eq = (r_aaf * r_adc) / (r_aaf + r_adc)
    w_bb = 2.0 * math.pi * f_bb_hz
    h_aaf_bb = k_adc_dc / abs(complex(1.0, w_bb * r_aaf_eq * c2))
    h_aaf_rf = k_adc_dc / abs(complex(1.0, w_rf * r_aaf_eq * c2))
    v_adc_dc = v_fda_diff * k_adc_dc
    v_adc_in = v_fda_diff * h_aaf_bb

    # U1 ADS131M02 24-bit ADC
    u1_vref = ic["u1_vref_v"] * (1.0 + d["u1_vref"]) * (1.0 + tc["u1_vref_ppm"] * 1e-6 * dt_c)
    fs_v = u1_vref / ic["u1_pga_gain"]
    adc_gain = 1.0 + d["u1_gain"] + tc["u1_gain_ppm"] * 1e-6 * dt_c
    adc_os = d["u1_os_v"] + tc["u1_os_uv_c"] * 1e-6 * dt_c
    v_meas = max(-fs_v, min(fs_v, v_adc_in * adc_gain + adc_os))
    lsb_v = (2.0 * fs_v) / (2 ** int(ic["u1_bits"]))
    v_meas_q = round(v_meas / lsb_v) * lsb_v

    # Phase inferred using exact nominal schematic transfer (offset & gain removed)
    phi_meas_deg = 90.0 + (v_meas_q - nom_v_diff) / max(g_eff_nom * ic["u11_vphs_slope_v_deg"], 1e-9)
    phase_err_deg = phi_meas_deg - phi_test_deg
    gain_err_db = total_rf_gain_db - d["nom_rf_gain_db"] + mag_drift_db
    v_noise_rms = math.sqrt((ic["u2_noise_vrms"] * h_aaf_bb) ** 2 + ic["u1_in_noise_vrms"] ** 2 + (lsb_v ** 2) / 12.0 + (ic["u11_rf_noise_deg_rms"] * ic["u11_vphs_slope_v_deg"] * g_eff_nom) ** 2)

    return {
        "rf_il_db": rf_il_db, "rf_phase_deg": rf_phase_deg, "total_rf_gain_db": total_rf_gain_db, "gain_err_db": gain_err_db,
        "v_phs_v": v_phs, "v_ref09_loaded_v": v_ref09_loaded, "g_fda_eff": g_fda_eff,
        "v_adc_diff_v": v_meas_q, "v_diff_raw_v": v_adc_dc, "phase_err_deg": phase_err_deg,
        "aaf_fc_hz": 1.0 / (2.0 * math.pi * r_aaf_eq * c2), "aaf_rf_atten_db": 20.0 * math.log10(max(h_aaf_rf, 1e-12)),
        "headroom_ok": 1.0 if abs(v_adc_in) < 0.95 * fs_v else 0.0, "noise_rms_v": v_noise_rms,
        "R1": r1, "R2": r2, "C2": c2, "R_adc": r_adc, "R9": r9, "R10": r10, "R11": r11, "R12": r12, "R22": r22, "R23": r23,
        "u11_vref_v": u11_vref, "v_ocm_v": v_ocm, "vos_v": vos_fda,
    }


def run_freq_mc(
    freq_mhz: float, args: argparse.Namespace, vals: dict[str, float], ic: dict[str, float],
    s_em_pts: list[tuple[float, list[list[complex]]]], s_tissue_pts: list[tuple[float, list[list[complex]]]] | None, z0: float,
) -> tuple[dict, list[dict], list[dict]]:
    f_hz = freq_mhz * 1e6
    z_si = complex(38.0, -22.0)
    s_em_nom = interp_s2p(s_em_pts, f_hz)
    s_tissue = interp_s2p(s_tissue_pts, f_hz) if s_tissue_pts else None
    t5_nom_s = abcd_to_s(t5_abcd(f_hz, vals["C4"], vals["L8"], vals["C51"], vals["L7"], vals["C5"], vals["L6"], vals["L1"]), z0=z0)

    # Exact nominal FDA transfer & full-swing headroom (V_PHS = 0.0 V and 1.8 V)
    nom_vd, nom_vref09, g_eff_nom = solve_fda_kcl(
        ic["u11_vphs_mid_v"], ic["u11_vref_v"], 0.5 * ic["vdd_ana_v"], ic["u2_vos_mv"] * 1e-3,
        vals["R9"], vals["R10"], vals["R11"], vals["R12"], vals["R22"], vals["R23"],
    )
    vd_0v, _, _ = solve_fda_kcl(0.0, ic["u11_vref_v"], 0.5 * ic["vdd_ana_v"], 0.0, vals["R9"], vals["R10"], vals["R11"], vals["R12"], vals["R22"], vals["R23"])
    vd_18v, _, _ = solve_fda_kcl(ic["u11_vref_v"], ic["u11_vref_v"], 0.5 * ic["vdd_ana_v"], 0.0, vals["R9"], vals["R10"], vals["R11"], vals["R12"], vals["R22"], vals["R23"])
    ic = {**ic, "u11_vref_ratiometric": (getattr(args, "vref_mode", "ratiometric") == "ratiometric")}
    r_adc_nom = float(ic.get("u1_rin_diff_ohm", 330000.0))
    k_adc_nom = r_adc_nom / (r_adc_nom + vals["R1"] + vals["R2"])
    nom_vd *= k_adc_nom
    g_eff_nom *= k_adc_nom
    vd_0v *= k_adc_nom
    vd_18v *= k_adc_nom

    all_p = ("C4", "L8", "C51", "L7", "C5", "L6", "L1", "C45", "C46", "R20", "R21", "R22", "R23", "R9", "R10", "R11", "R12", "R1", "R2", "C2")
    zero_d = {k: 0.0 for k in (*all_p, "vdd_ana", "u3_il", "u10_gain", "u11_vref", "u11_phi_slope", "u11_phi_os", "u2_vos_v", "u2_vocm_os_v", "u1_vref", "u1_gain", "u1_os_v", "rf_phase_shift_deg", "nom_rf_gain_db")}
    zero_tc = {k: 0.0 for k in (*all_p, "vdd_ana_ppm", "u3_il_db_c", "u3_phi_deg_c", "u10_gain_db_c", "u10_phi_deg_c", "u11_vref_ppm", "u11_phi_slope_ppm", "u11_phi_os_deg_c", "u11_vmag_db_c", "u2_vos_uv_c", "u2_vocm_uv_c", "u1_vref_ppm", "u1_gain_ppm", "u1_os_uv_c")}
    nom0 = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, 0.0, zero_d, zero_tc, nom_vd, g_eff_nom, z0=z0)
    zero_d["nom_rf_gain_db"] = nom0["total_rf_gain_db"]
    nom = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, 0.0, zero_d, zero_tc, nom_vd, g_eff_nom, z0=z0)
    nom_rf_phase = nom["rf_phase_deg"]

    rng = random.Random(args.seed + int(round(freq_mhz * 10)))
    raw_phase_err, cal_phase_err, raw_gain_err, cal_gain_err = [], [], [], []
    raw_vdiff_mv, cal_vdiff_mv, rf_il_list, aaf_fc_list = [], [], [], []
    headroom_fails = 0
    drivers: dict[str, list[float]] = {}
    csv_rows: list[dict] = []
    worst_lo: dict | None = None
    worst_hi: dict | None = None

    tol_map = {
        **{k: ("t5_cap_tol_pct", "t5_cap_ppm_c") for k in ("C4", "C5", "C51")},
        **{k: ("t5_ind_tol_pct", "t5_ind_ppm_c") for k in ("L1", "L6", "L7", "L8")},
        **{k: ("rf_ac_cap_tol_pct", "rf_ac_cap_ppm_c") for k in ("C45", "C46")},
        **{k: ("res_1pct_tol_pct", "res_1pct_ppm_c") for k in ("R1", "R2", "R9", "R10", "R11", "R12", "R20", "R21", "R22", "R23")},
        "C2": ("aaf_np0_tol_pct", "aaf_np0_ppm_c"),
    }

    for run_i in range(args.runs):
        temp_c = rng.uniform(args.temp_min, args.temp_max)
        dt_c = temp_c - args.t_ref
        d = {k: draw_frac(rng, PASSIVE_SPECS[tk], args.dist) for k, (tk, _) in tol_map.items()}
        tc = {k: draw_abs(rng, PASSIVE_SPECS[pk], args.dist) for k, (_, pk) in tol_map.items()}

        d.update({
            "vdd_ana": draw_frac(rng, ic["vdd_ana_tol_pct"], args.dist),
            "u3_il": draw_abs(rng, ic["u3_il_tol_db"], args.dist),
            "u10_gain": draw_abs(rng, ic["u10_gain_tol_db"], args.dist),
            "u11_vref": draw_frac(rng, ic["u11_vref_tol_pct"], args.dist),
            "u11_phi_slope": draw_frac(rng, ic["u11_vphs_slope_tol_pct"], args.dist),
            "u11_phi_os": draw_abs(rng, ic["u11_vphs_offset_tol_deg"], args.dist),
            "u2_vos_v": draw_abs(rng, ic["u2_vos_tol_mv"] * 1e-3, args.dist),
            "u2_vocm_os_v": draw_abs(rng, ic["u2_vocm_os_tol_mv"] * 1e-3, args.dist),
            "u1_vref": draw_frac(rng, ic["u1_vref_tol_pct"], args.dist),
            "u1_gain": draw_frac(rng, ic["u1_gain_err_pct"], args.dist),
            "u1_os_v": draw_abs(rng, ic["u1_offset_tol_mv"] * 1e-3, args.dist),
            "rf_phase_shift_deg": 0.0,
            "nom_rf_gain_db": nom["total_rf_gain_db"],
        })
        # Independent per-unit IC tempcos (no artificial cancellation)
        tc.update({
            "vdd_ana_ppm": draw_abs(rng, ic["vdd_ana_tempco_max_ppm_c"], args.dist),
            "u3_il_db_c": draw_abs(rng, ic["u3_il_tempco_max_db_c"], args.dist),
            "u3_phi_deg_c": draw_abs(rng, ic["u3_phase_tempco_max_deg_c"], args.dist),
            "u10_gain_db_c": ic["u10_gain_tempco_typ_db_c"] + draw_abs(rng, ic["u10_gain_tempco_tol_db_c"], args.dist),
            "u10_phi_deg_c": draw_abs(rng, ic["u10_phase_tempco_max_deg_c"], args.dist),
            "u11_vref_ppm": draw_abs(rng, ic["u11_vref_tempco_max_ppm_c"], args.dist),
            "u11_phi_slope_ppm": draw_abs(rng, ic["u11_vphs_slope_tempco_max_ppm_c"], args.dist),
            "u11_phi_os_deg_c": draw_abs(rng, ic["u11_vphs_offset_tempco_max_deg_c"], args.dist),
            "u11_vmag_db_c": draw_abs(rng, ic["u11_vmag_tempco_max_db_c"], args.dist),
            "u2_vos_uv_c": draw_abs(rng, ic["u2_vos_tempco_max_uv_c"], args.dist),
            "u2_vocm_uv_c": draw_abs(rng, ic["u2_vocm_tempco_max_uv_c"], args.dist),
            "u1_vref_ppm": draw_abs(rng, ic["u1_vref_tempco_max_ppm_c"], args.dist),
            "u1_gain_ppm": draw_abs(rng, ic["u1_gain_tempco_max_ppm_c"], args.dist),
            "u1_os_uv_c": draw_abs(rng, ic["u1_offset_tempco_max_uv_c"], args.dist),
        })

        res_t = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, dt_c, d, tc, nom_vd, g_eff_nom, z0=z0)
        d["rf_phase_shift_deg"] = res_t["rf_phase_deg"] - nom_rf_phase
        res_t = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, dt_c, d, tc, nom_vd, g_eff_nom, z0=z0)

        d_ref = dict(d)
        res_ref = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, 0.0, d_ref, tc, nom_vd, g_eff_nom, z0=z0)
        d_ref["rf_phase_shift_deg"] = res_ref["rf_phase_deg"] - nom_rf_phase
        res_ref = eval_chain(f_hz, s_em_nom, s_tissue, t5_nom_s, vals, ic, args.phase_deg, z_si, args.f_bb_hz, 0.0, d_ref, tc, nom_vd, g_eff_nom, z0=z0)

        raw_phase_err.append(res_t["phase_err_deg"])
        cal_phase_err.append(res_t["phase_err_deg"] - res_ref["phase_err_deg"])
        raw_gain_err.append(res_t["gain_err_db"])
        cal_gain_err.append(res_t["gain_err_db"] - res_ref["gain_err_db"])
        raw_vdiff_mv.append((res_t["v_adc_diff_v"] - nom["v_adc_diff_v"]) * 1e3)
        cal_vdiff_mv.append((res_t["v_adc_diff_v"] - res_ref["v_adc_diff_v"]) * 1e3)
        rf_il_list.append(res_t["rf_il_db"])
        aaf_fc_list.append(res_t["aaf_fc_hz"])
        if res_t["headroom_ok"] < 0.5:
            headroom_fails += 1

        drivers.setdefault("dt_c*u10_phi_tc", []).append(dt_c * tc["u10_phi_deg_c"])
        drivers.setdefault("dt_c*u11_phi_tc", []).append(dt_c * tc["u11_phi_os_deg_c"])
        drivers.setdefault("dt_c*u3_phi_tc", []).append(dt_c * tc["u3_phi_deg_c"])
        drivers.setdefault("dt_c*vdd_ana_tc", []).append(dt_c * tc["vdd_ana_ppm"])
        drivers.setdefault("dt_c*u2_vocm_tc", []).append(dt_c * tc["u2_vocm_uv_c"])
        for key in ("vdd_ana", "u2_vocm_os_v", "u2_vos_v", "u11_vref", "u11_phi_os", "C4", "L8", "C51", "L7", "C5", "L6", "L1", "R9", "R10", "R11", "R12", "R22", "R23"):
            drivers.setdefault(key, []).append(d[key])

        ck = {
            "name": f"f{int(round(freq_mhz))}_run{run_i}",
            "v_phs_v": res_t["v_phs_v"], "u11_vref_v": res_t["u11_vref_v"], "v_ocm_v": res_t["v_ocm_v"], "vos_v": res_t["vos_v"],
            "R22": res_t["R22"], "R23": res_t["R23"], "R9": res_t["R9"], "R10": res_t["R10"], "R11": res_t["R11"], "R12": res_t["R12"],
            "R1": res_t["R1"], "R2": res_t["R2"], "C2": res_t["C2"], "R_adc": res_t["R_adc"], "py_v_diff_v": res_t["v_diff_raw_v"],
        }
        if worst_lo is None or res_t["v_diff_raw_v"] < worst_lo["py_v_diff_v"]:
            worst_lo = ck
        if worst_hi is None or res_t["v_diff_raw_v"] > worst_hi["py_v_diff_v"]:
            worst_hi = ck

        csv_rows.append({
            "freq_mhz": freq_mhz, "run": run_i, "temp_c": round(temp_c, 2),
            "rf_il_db": round(res_t["rf_il_db"], 4), "rf_phase_deg": round(res_t["rf_phase_deg"], 4),
            "raw_gain_err_db": round(res_t["gain_err_db"], 4), "cal_gain_err_db": round(res_t["gain_err_db"] - res_ref["gain_err_db"], 4),
            "raw_phase_err_deg": round(res_t["phase_err_deg"], 4), "cal_phase_err_deg": round(res_t["phase_err_deg"] - res_ref["phase_err_deg"], 4),
            "adc_diff_mv": round(res_t["v_adc_diff_v"] * 1e3, 4), "aaf_fc_hz": round(res_t["aaf_fc_hz"], 1),
        })

    sens_raw = sorted(((k, round(pearson_r(xs, raw_phase_err), 4)) for k, xs in drivers.items()), key=lambda t: abs(t[1]), reverse=True)
    sens_cal = sorted(((k, round(pearson_r(xs, cal_phase_err), 4)) for k, xs in drivers.items()), key=lambda t: abs(t[1]), reverse=True)
    noise_mdeg_rms = (nom["noise_rms_v"] / max(g_eff_nom * ic["u11_vphs_slope_v_deg"], 1e-9)) * 1e3
    enob_est = math.log2(max((2.0 * ic["u1_vref_v"] / ic["u1_pga_gain"]) / max(nom["noise_rms_v"] * math.sqrt(12.0), 1e-12), 1.0))

    summary = {
        "freq_mhz": freq_mhz,
        "fda_dc_bridge": {
            "v_ref09_unloaded_v": round(ic["u11_vref_v"] * vals["R23"] / (vals["R22"] + vals["R23"]), 4),
            "v_ref09_loaded_v": round(nom_vref09, 4),
            "g_fda_eff_vv": round(g_eff_nom, 4),
            "v_diff_at_90deg_mv": round(nom_vd * 1e3, 2),
            "v_diff_at_vphs_0v_mv": round(vd_0v * 1e3, 2),
            "v_diff_at_vphs_1v8_mv": round(vd_18v * 1e3, 2),
            "adc_rin_diff_ohm": round(r_adc_nom, 1),
            "adc_load_scale_dc": round(k_adc_nom, 6),
        },
        "nominal": {
            "rf_il_db": round(nom["rf_il_db"], 4), "rf_phase_deg": round(nom["rf_phase_deg"], 3),
            "total_rf_gain_db": round(nom["total_rf_gain_db"], 3), "aaf_fc_hz": round(nom["aaf_fc_hz"], 1),
            "aaf_rf_atten_db": round(nom["aaf_rf_atten_db"], 2), "noise_floor_uv_rms": round(nom["noise_rms_v"] * 1e6, 2),
            "phase_resolution_mdeg_rms": round(noise_mdeg_rms, 3), "effective_enob_bits_est": round(enob_est, 2),
        },
        "raw_uncalibrated": {
            "phase_err_deg": stats_block(raw_phase_err), "gain_err_db": stats_block(raw_gain_err),
            "adc_offset_err_mv": stats_block(raw_vdiff_mv), "rf_il_db": stats_block(rf_il_list), "aaf_fc_hz": stats_block(aaf_fc_list),
        },
        "room_temp_calibrated_drift_only": {
            "phase_err_deg": stats_block(cal_phase_err), "gain_err_db": stats_block(cal_gain_err), "adc_offset_err_mv": stats_block(cal_vdiff_mv),
        },
        "adc_headroom_fail_count": headroom_fails,
        "top_phase_sensitivity_raw": sens_raw[:8],
        "top_phase_sensitivity_cal": sens_cal[:8],
    }

    nom_ck = {
        "name": f"f{int(round(freq_mhz))}_nom",
        "v_phs_v": nom["v_phs_v"], "u11_vref_v": nom["u11_vref_v"], "v_ocm_v": nom["v_ocm_v"], "vos_v": nom["vos_v"],
        "R22": nom["R22"], "R23": nom["R23"], "R9": nom["R9"], "R10": nom["R10"], "R11": nom["R11"], "R12": nom["R12"],
        "R1": nom["R1"], "R2": nom["R2"], "C2": nom["C2"], "R_adc": nom["R_adc"], "py_v_diff_v": nom["v_diff_raw_v"],
    }
    return summary, csv_rows, [nom_ck, worst_lo, worst_hi]


def main() -> None:
    ap = argparse.ArgumentParser(description="SITMV 1,000-trial RF-to-ADC co-sim with temperature drift")
    ap.add_argument("--s2p", type=Path, default=DEFAULT_S2P)
    ap.add_argument("--tissue-s2p", type=Path, default=None)
    ap.add_argument("--freqs-mhz", type=float, nargs="+", default=[866.5, 915.0])
    ap.add_argument("--runs", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=20261223)
    ap.add_argument("--temp-min", type=float, default=15.0)
    ap.add_argument("--temp-max", type=float, default=45.0)
    ap.add_argument("--t-ref", type=float, default=25.0)
    ap.add_argument("--dist", choices=["uniform", "normal"], default="uniform")
    ap.add_argument("--phase-deg", type=float, default=90.0)
    ap.add_argument("--f-bb-hz", type=float, default=10.0)
    ap.add_argument("--ic-cfg", type=Path, default=None)
    ap.add_argument("--balanced-bom-test", action="store_true", help="Override R9=R11=R12=6.04k to test balanced bridge")
    ap.add_argument("--vref-mode", choices=("ratiometric", "non_ratiometric"), default="ratiometric", help="AD8302 VPHS/VREF tracking model (ADI Rev B: ratiometric)")
    args = ap.parse_args()

    vals, sources = load_cad_params(balanced_bom_test=args.balanced_bom_test)
    ic = dict(IC_DEFAULTS)
    if args.ic_cfg and args.ic_cfg.is_file():
        ic.update(json.loads(args.ic_cfg.read_text(encoding="utf-8")))

    z0, s_em_pts = load_s2p(args.s2p)
    s_tissue_pts = load_s2p(args.tissue_s2p)[1] if args.tissue_s2p else None

    print("=== SITMV RF-to-ADC 1,000-Trial MC Co-Simulation (Exact U2 KCL + Uncorrelated Tempco) ===")
    print(f"Mode     : {'T5 + TISSUE-ANTENNA CASCADE' if s_tissue_pts else 'PCB T5 MATCH (em_3d_sparameters.s2p)'}{' [BALANCED 6.04k TEST]' if args.balanced_bom_test else ''}")
    print(f"Temp     : {args.temp_min:.1f} C .. {args.temp_max:.1f} C (ref {args.t_ref:.1f} C) | dist={args.dist} | runs={args.runs}")
    print("Passives :", ", ".join(f"{k}={sources[k]}" for k in sorted(sources)))

    results, all_csv, corners = {}, [], []
    for fm in args.freqs_mhz:
        summ, rows, cks = run_freq_mc(fm, args, vals, ic, s_em_pts, s_tissue_pts, z0)
        results[f"{fm:.1f}MHz"] = summ
        all_csv.extend(rows)
        corners.extend(cks)
        fb = summ["fda_dc_bridge"]
        rp = summ["raw_uncalibrated"]["phase_err_deg"]
        cp = summ["room_temp_calibrated_drift_only"]["phase_err_deg"]
        rg = summ["raw_uncalibrated"]["gain_err_db"]
        cg = summ["room_temp_calibrated_drift_only"]["gain_err_db"]
        print(f"  [{fm:.1f} MHz] FDA bridge: G_eff={fb['g_fda_eff_vv']:.4f} V/V | Vref09_loaded={fb['v_ref09_loaded_v']:.3f} V | Vd@90deg={fb['v_diff_at_90deg_mv']:+.1f} mV (0V..1.8V -> [{fb['v_diff_at_vphs_0v_mv']:+.1f}, {fb['v_diff_at_vphs_1v8_mv']:+.1f}] mV)")
        print(f"    RAW phase=[{rp['min']:+.2f}, {rp['max']:+.2f}] deg (p01/p99={rp['p01']:+.2f}/{rp['p99']:+.2f}) | CAL drift=[{cp['min']:+.2f}, {cp['max']:+.2f}] deg (p01/p99={cp['p01']:+.2f}/{cp['p99']:+.2f})")
        print(f"    RAW gain =[{rg['min']:+.2f}, {rg['max']:+.2f}] dB  | CAL gain =[{cg['min']:+.2f}, {cg['max']:+.2f}] dB  | ADC clip={summ['adc_headroom_fail_count']}/{args.runs}")
        print(f"    Top raw drivers: {summ['top_phase_sensitivity_raw'][:4]}")
        print(f"    Top cal drivers: {summ['top_phase_sensitivity_cal'][:4]}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ng_check = write_and_run_ngspice_corners(corners, OUT_DIR / ("rf_to_adc_corner_balanced_test.cir" if args.balanced_bom_test else "rf_to_adc_corner.cir"))

    csv_path = OUT_DIR / ("rf_to_adc_mc_1000_balanced_test.csv" if args.balanced_bom_test else "rf_to_adc_mc_1000.csv")
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(all_csv[0].keys()))
        wr.writeheader()
        wr.writerows(all_csv)

    report = {
        "gate": "dvpr_08_rf_to_adc_mc",
        "mode": "t5_plus_tissue_antenna" if s_tissue_pts else "t5_pcb_match_only",
        "vref_mode": args.vref_mode,
        "adc_rin_diff_ohm": float(ic.get("u1_rin_diff_ohm", 330000.0)),
        "balanced_bom_test": args.balanced_bom_test,
        "s2p_path": str(args.s2p),
        "tissue_s2p_path": str(args.tissue_s2p) if args.tissue_s2p else None,
        "runs_per_freq": args.runs,
        "dist": args.dist,
        "temp_range_c": [args.temp_min, args.temp_max],
        "t_ref_c": args.t_ref,
        "passive_sources": sources,
        "passive_specs": PASSIVE_SPECS,
        "ic_assumptions_flag": "user_override" if args.ic_cfg else "ASSUMED_TYP_VERIFY_DATASHEETS",
        "ic_params_used": ic,
        "results": results,
        "ngspice_cross_check": ng_check,
        "csv_path": str(csv_path),
    }
    json_path = OUT_DIR / ("dvpr_08_rf_to_adc_mc_balanced_test.json" if args.balanced_bom_test else "dvpr_08_rf_to_adc_mc.json")
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    print(f"ngspice cross-check: {ng_check}")
    print(f"Wrote {json_path} and {csv_path}")


if __name__ == "__main__":
    main()