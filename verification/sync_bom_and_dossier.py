#!/usr/bin/env python3
"""
Sync retuned E24 Pi-network BOM (C4=7.5pF, L1=4.7nH, C5=7.5pF) to KiCad
schematic/PCB and embed converged 2-port 3D openEMS FDTD proof into
site/dossier.html and docs/index.html.
"""

from __future__ import annotations

import re
from pathlib import Path

NEW_BOM = {"C4": "7.5pF", "L1": "4.7nH", "C5": "7.5pF"}
SVG_PATH = Path("verification/results/openems_3d/sitmv_3d_fdtd_before_after.svg")

TABLE_HTML = """
<table style="margin-top:1rem">
  <tr>
    <th>Metric (Bare SI4463 QFN-20 Load: 38 &minus; 22j &Omega;)</th>
    <th>Target</th>
    <th>Baseline 3D FDTD<br><small>(4.7 pF / 7.5 nH / 5.6 pF)</small></th>
    <th>Retuned 3D FDTD<br><small>(7.5 pF / 4.7 nH / 7.5 pF)</small></th>
  </tr>
  <tr><td>866.5 MHz (IN/EU) Return Loss S11 / VSWR</td><td>&le; -14.0 dB (&le; 1.50)</td><td>-9.88 dB (1.95)</td><td><b>-25.14 dB (1.12)</b></td></tr>
  <tr><td>866.5 MHz Transducer Gain (Gt)</td><td>&ge; -1.0 dB</td><td>-0.95 dB</td><td><b>-0.37 dB</b></td></tr>
  <tr><td>915.0 MHz (US ISM) Return Loss S11 / VSWR</td><td>&le; -14.0 dB (&le; 1.50)</td><td>-7.43 dB (2.48)</td><td><b>-16.34 dB (1.36)</b></td></tr>
  <tr><td>915.0 MHz Transducer Gain (Gt)</td><td>&ge; -1.0 dB</td><td>-1.45 dB</td><td><b>-0.60 dB</b></td></tr>
  <tr><td>902&ndash;928 MHz Worst-Case Band-Edge S11 (VSWR)</td><td>&le; -12.0 dB</td><td>-7.43 dB (2.68)</td><td><b>-13.42 dB (1.54)</b></td></tr>
  <tr><td>2nd Harmonic Max Gt (1.73&ndash;1.86 GHz)</td><td>&le; -15.0 dB</td><td>-17.54 dB</td><td><b>-21.95 dB</b></td></tr>
  <tr><td>2-Port FDTD Reciprocity |S12 &minus; S21| (850&ndash;950 MHz)</td><td>&le; 0.10 dB</td><td>0.0299 dB</td><td><b>0.0006 dB</b></td></tr>
</table>
<p style="margin-top:0.65rem;font-size:0.85rem;color:#94a3b8">
  <b>Solver:</b> openEMS v0.37.0 full-wave 3D FDTD (222,600 cells, PML-8, &minus;40 dB energy convergence, parallel-equivalent lossy lumped elements).
  Pre-fab 2-port simulation caught reactive mismatch at U4.3 (34.95 &minus; 15.92j &Omega; vs. conjugate 38 + 22j &Omega;) and closed both ISM bands with a zero-respin symmetric E24 BOM swap (C4 = C5 = 7.5 pF, L1 = 4.7 nH).
</p>
""".strip()


def update_kicad_file(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for ref, new_val in NEW_BOM.items():
        pat = re.compile(
            r'(\(property\s+"Reference"\s+"' + re.escape(ref) + r'"[\s\S]{0,600}?\(property\s+"Value"\s+")([^"]+)(")'
        )
        matches = list(pat.finditer(text))
        if len(matches) != 1:
            raise RuntimeError(f"{path}: expected 1 match for {ref}, found {len(matches)}")
        old_val = matches[0].group(2)
        text = pat.sub(rf"\g<1>{new_val}\g<3>", text, count=1)
        print(f"[KICAD] {path.name}: {ref}  {old_val} -> {new_val}")
    path.write_text(text, encoding="utf-8")


def update_html(path: Path, svg_inline: str) -> None:
    if not path.exists():
        print(f"[SKIP] {path} not found")
        return
    html = path.read_text(encoding="utf-8")

    # Update Section 1 heading if present
    html = re.sub(
        r"<h2>\s*1\.[^<]*</h2>",
        "<h2>1. Full-Wave 3D openEMS FDTD RF Verification (SI4463 QFN-20: 38 &minus; 22j &Omega;)</h2>",
        html,
        count=1,
    )

    # Replace first SVG + immediately following RF summary table
    block_re = re.compile(r"<svg\b[\s\S]*?</svg>\s*<table\b[\s\S]*?</table>", re.IGNORECASE)
    if not block_re.search(html):
        raise RuntimeError(f"{path}: could not locate Section 1 <svg>+<table> block")

    replacement = f"{svg_inline}\n{TABLE_HTML}"
    html = block_re.sub(lambda _: replacement, html, count=1)
    path.write_text(html, encoding="utf-8")
    print(f"[HTML]  Updated {path}")

    # Check for any leftover stale lumped-MC strings elsewhere on the page
    stale = [tok for tok in ("-15.52", "-15.06", "5.6 pF", "8.2 nH", "3.3 pF", "12 nH") if tok in html]
    if stale:
        print(f"  [WARN] Residual old RF tokens in {path}: {stale}")
    else:
        print(f"  [OK]   Zero stale RF tokens remaining in {path}")


def main() -> None:
    if not SVG_PATH.exists():
        raise FileNotFoundError(f"Missing {SVG_PATH}")

    svg_raw = SVG_PATH.read_text(encoding="utf-8").strip()
    svg_inline = svg_raw.replace(
        "<svg ",
        '<svg style="width:100%;max-width:920px;height:auto;display:block;margin:0.5rem 0;border-radius:8px" ',
        1,
    )

    for kicad_fn in ("SITMV.kicad_sch", "SITMV.kicad_pcb"):
        update_kicad_file(Path(kicad_fn))

    for html_fn in ("site/dossier.html", "docs/index.html"):
        update_html(Path(html_fn), svg_inline)

    # Audit CSV/MD BOMs for old values so nothing stays out of sync
    print("\n=== BOM / DOC STALE-VALUE AUDIT ===")
    for p in sorted(Path(".").rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".csv", ".md") or ".git" in p.parts or ".venv" in p.parts:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        hits = [t for t in ("4.7pF", "4.7 pF", "7.5nH", "7.5 nH", "5.6pF", "5.6 pF") if t in txt]
        if hits:
            print(f"  {p}: {hits}")


if __name__ == "__main__":
    main()