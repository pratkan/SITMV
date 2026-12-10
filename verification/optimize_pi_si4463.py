#!/usr/bin/env python3
"""
Calibrate a parasitic-aware 2-port PCB model directly to converged 3D openEMS FDTD (.s2p)
and sweep standard E24 Pi-network values (C4, L1, C5) for bare SI4463 (38 - 22j Ohm).
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np

Z0 = 50.0
Z_SI4463 = 38.0 - 22.0j
C0 = 299792458.0
F_REF = 915e6

SIM_DIR = Path("verification/results/openems_3d")
SOURCE_XML = SIM_DIR / "sitmv_rf_3d_source.xml"
S2P_FILE = SIM_DIR / "sitmv_rf_3d.s2p"

# Current 3D FDTD baseline BOM
BASE_C4, BASE_L1, BASE_C5 = 4.7e-12, 7.5e-9, 5.6e-12
Q_L_915 = (2.0 * math.pi * F_REF * BASE_L1) / 0.939  # ~45.9 (scales ESR with L1)
ESR_C = 0.08


def read_geometry_spans() -> tuple[float, float, str, str]:
    root = ET.parse(SOURCE_XML).getroot()
    props = root.find(".//Properties")
    ports, lumped = {}, {}
    for el in props:
        nm = el.attrib.get("Name", "")
        boxes = el.findall("./Primitives/Box")
        if not boxes:
            continue
        xs = []
        for b in boxes:
            p1, p2 = b.find("P1"), b.find("P2")
            xs.extend([float(p1.attrib["X"]), float(p2.attrib["X"])])
        xc = 0.5 * (min(xs) + max(xs))
        if el.tag == "LumpedElement":
            if "port_resist_" in nm:
                ports[int(nm.split("_")[-1])] = xc
            elif "PI_" in nm.upper():
                lumped[nm] = (min(xs), xc, max(xs))

    x_p1, x_p2 = ports[1], ports[2]
    caps = sorted([(k, v[1]) for k, v in lumped.items() if "C" in k.upper()], key=lambda t: abs(t[1] - x_p1))
    near_p1_name, x_near_p1 = caps[0]
    near_p2_name, x_near_p2 = caps[1]
    l1_mm = abs(x_near_p1 - x_p1)
    l2_mm = abs(x_p2 - x_near_p2)
    print(f"[GEOM] Port1 X={x_p1:.2f} mm -> {near_p1_name} X={x_near_p1:.2f} mm (l1={l1_mm:.2f} mm)")
    print(f"[GEOM] {near_p2_name} X={x_near_p2:.2f} mm -> Port2 X={x_p2:.2f} mm (l2={l2_mm:.2f} mm)")
    return l1_mm * 1e-3, l2_mm * 1e-3, near_p1_name, near_p2_name


def load_s2p():
    rows = [
        ln.split() for ln in S2P_FILE.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith(("!", "#"))
    ]
    a = np.array(rows, dtype=float)
    f = a[:, 0] * 1e6
    s11 = a[:, 1] + 1j * a[:, 2]
    s21 = a[:, 3] + 1j * a[:, 4]
    s12 = a[:, 5] + 1j * a[:, 6]
    s22 = a[:, 7] + 1j * a[:, 8]
    return f, s11, s21, s12, s22


def tl_abcd(f: np.ndarray, length_m: float, zc: float, eps_eff: float, alpha_915: float):
    gamma = alpha_915 * np.sqrt(f / F_REF) + 1j * (2.0 * np.pi * f * np.sqrt(eps_eff) / C0)
    gl = gamma * length_m
    ch, sh = np.cosh(gl), np.sinh(gl)
    return ch, zc * sh, sh / zc, ch


def mul_abcd(a1, b1, c1, d1, a2, b2, c2, d2):
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
    )


def eval_network(f: np.ndarray, l1_m: float, l2_m: float, params: np.ndarray, c_p1: float, l_ser: float, c_p2: float):
    zc, eps_eff, alpha_915, cp1_pf, cp2_pf, lp_nh = params
    w = 2.0 * np.pi * f

    # Shunt branch near Port 1 (lumped cap + PCB stub/pad parasitic cap)
    y1 = 1j * w * (cp1_pf * 1e-12)
    if c_p1 > 0.0:
        y1 = y1 + 1.0 / (ESR_C + 1.0 / (1j * w * c_p1))

    # Series branch (lumped inductor + PCB trace/pad inductance)
    rs_l = (2.0 * np.pi * F_REF * l_ser) / Q_L_915 if l_ser > 0.0 else 0.05
    z_ser = rs_l + 1j * w * (l_ser + lp_nh * 1e-9)

    # Shunt branch near Port 2
    y2 = 1j * w * (cp2_pf * 1e-12)
    if c_p2 > 0.0:
        y2 = y2 + 1.0 / (ESR_C + 1.0 / (1j * w * c_p2))

    # Cascade: TL1 -> Shunt1 -> Series -> Shunt2 -> TL2
    a, b, c, d = tl_abcd(f, l1_m, zc, eps_eff, alpha_915)
    a, b, c, d = mul_abcd(a, b, c, d, 1.0, 0.0, y1, 1.0)
    a, b, c, d = mul_abcd(a, b, c, d, 1.0, z_ser, 0.0, 1.0)
    a, b, c, d = mul_abcd(a, b, c, d, 1.0, 0.0, y2, 1.0)
    a2, b2, c2, d2 = tl_abcd(f, l2_m, zc, eps_eff, alpha_915)
    a, b, c, d = mul_abcd(a, b, c, d, a2, b2, c2, d2)

    den = a + b / Z0 + c * Z0 + d
    s11 = (a + b / Z0 - c * Z0 - d) / den
    s21 = 2.0 / den
    s12 = 2.0 * (a * d - b * c) / den
    s22 = (-a + b / Z0 - c * Z0 + d) / den
    return s11, s21, s12, s22


def fit_pcb_parasitics(f, s11_ref, s21_ref, s22_ref, l1_m, l2_m, c_near_p1, c_near_p2):
    mask = (f >= 600e6) & (f <= 1900e6)
    fm = f[mask]
    t11, t21, t22 = s11_ref[mask], s21_ref[mask], s22_ref[mask]

    def loss(p):
        if p[0] < 30 or p[0] > 75 or p[1] < 2.0 or p[1] > 5.5 or p[2] < 0 or p[2] > 20:
            return 1e9
        if p[3] < -0.5 or p[3] > 3.5 or p[4] < -0.5 or p[4] > 3.5 or p[5] < -1.0 or p[5] > 6.0:
            return 1e9
        m11, m21, _, m22 = eval_network(fm, l1_m, l2_m, p, c_near_p1, BASE_L1, c_near_p2)
        return float(np.mean(np.abs(m11 - t11) ** 2 + np.abs(m21 - t21) ** 2 + np.abs(m22 - t22) ** 2))

    # Pure-NumPy cyclic coordinate search
    p = np.array([50.0, 3.4, 2.0, 0.5, 0.5, 1.0], dtype=float)
    steps = np.array([4.0, 0.3, 1.0, 0.3, 0.3, 0.5], dtype=float)
    best = loss(p)
    for _ in range(18):
        improved = False
        for k in range(len(p)):
            for sgn in (-1.0, 1.0):
                cand = p.copy()
                cand[k] += sgn * steps[k]
                val = loss(cand)
                if val < best:
                    p, best, improved = cand, val, True
        if not improved:
            steps *= 0.55

    m11, m21, _, m22 = eval_network(fm, l1_m, l2_m, p, c_near_p1, BASE_L1, c_near_p2)
    rms = math.sqrt(best / 3.0)
    print(
        f"[FIT] Zc={p[0]:.2f} Ohm, eps_eff={p[1]:.2f}, alpha={p[2]:.2f} Np/m, "
        f"Cp1={p[3]:.2f} pF, Cp2={p[4]:.2f} pF, Lp={p[5]:.2f} nH | Complex S RMS={rms:.4f}"
    )
    return p


def main() -> None:
    l1_m, l2_m, near_p1, near_p2 = read_geometry_spans()
    f, s11_ref, s21_ref, s12_ref, s22_ref = load_s2p()
    c_near_p1 = BASE_C4 if "C4" in near_p1.upper() else BASE_C5
    c_near_p2 = BASE_C5 if "C5" in near_p2.upper() else BASE_C4
    p = fit_pcb_parasitics(f, s11_ref, s21_ref, s22_ref, l1_m, l2_m, c_near_p1, c_near_p2)

    # Sanity check against measured SI4463 3D FDTD at 866.5 & 915 MHz
    gamma_l = (Z_SI4463 - Z0) / (Z_SI4463 + Z0)
    db = lambda x: 20.0 * np.log10(np.maximum(np.abs(x), 1e-12))
    vswr = lambda g: (1.0 + np.abs(g)) / (1.0 - np.abs(g))

    f_chk = np.array([865e6, 866.5e6, 868e6, 902e6, 915e6, 928e6, 1733e6, 1830e6])
    b11, b21, b12, b22 = eval_network(f_chk, l1_m, l2_m, p, c_near_p1, BASE_L1, c_near_p2)
    bsi = b11 + (b12 * b21 * gamma_l) / (1.0 - b22 * gamma_l)
    print(f"[CHECK] Baseline surrogate SI4463 S11: 866.5 MHz={db(bsi[1]):.2f} dB (FDTD -9.88), 915 MHz={db(bsi[4]):.2f} dB (FDTD -7.43)")

    # Standard E24 0402/0603 BOM candidates (0.0 = DNP)
    caps_pf = [0.0, 0.5, 1.0, 1.2, 1.5, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1, 10.0]
    inds_nh = [2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 7.5, 8.2, 9.1, 10.0, 11.0, 12.0, 13.0, 15.0, 16.0, 18.0, 20.0, 22.0]

    best_dual, best_915, best_866 = [], [], []
    for c1 in caps_pf:
        for l_nh in inds_nh:
            for c2 in caps_pf:
                s11, s21, s12, s22 = eval_network(f_chk, l1_m, l2_m, p, c1 * 1e-12, l_nh * 1e-9, c2 * 1e-12)
                s11_si = s11 + (s12 * s21 * gamma_l) / (1.0 - s22 * gamma_l)
                gt_si = 10.0 * np.log10((1.0 - abs(gamma_l) ** 2) * (np.abs(s21) ** 2) / (np.abs(1.0 - s22 * gamma_l) ** 2))
                rl = db(s11_si)
                h2_max = float(max(gt_si[6], gt_si[7]))
                if h2_max > -15.0:
                    continue
                rec = (c1, l_nh, c2, rl, gt_si, vswr(s11_si), h2_max)
                best_dual.append((float(max(rl[0], rl[1], rl[2], rl[3], rl[4], rl[5])), rec))
                best_915.append((float(max(rl[3], rl[4], rl[5])), rec))
                best_866.append((float(max(rl[0], rl[1], rl[2])), rec))

    def show(title, items):
        print(f"\n=== {title} (H2 <= -15 dB, SI4463 38-22j Ohm) ===")
        for _, (c1, l_nh, c2, rl, gt, vs, h2) in sorted(items, key=lambda x: x[0])[:5]:
            print(
                f"  {near_p1}={c1:4.1f} pF | L1={l_nh:4.1f} nH | {near_p2}={c2:4.1f} pF  =>  "
                f"866.5: S11={rl[1]:6.2f} dB (VSWR {vs[1]:.2f}, Gt={gt[1]:.2f} dB) | "
                f"915: S11={rl[4]:6.2f} dB (VSWR {vs[4]:.2f}, Gt={gt[4]:.2f} dB) | H2={h2:.1f} dB"
            )

    show("TOP 5 DUAL-BAND (865-868 + 902-928 MHz)", best_dual)
    show("TOP 5 US ISM (902-928 MHz, 915 MHz CENTER)", best_915)
    show("TOP 5 IN/EU ISM (865-868 MHz, 866.5 MHz CENTER)", best_866)


if __name__ == "__main__":
    main()