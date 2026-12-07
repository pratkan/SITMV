#!/usr/bin/env python3
"""Extract exact routed track widths, lengths, Z0 estimates, and vias via KiCad pcbnew API."""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
import pcbnew


def hammerstad_z0(w_mm: float, h_mm: float = 0.2104, t_mm: float = 0.035, er: float = 4.4) -> float:
    """Closed-form microstrip characteristic impedance (Hammerstad-Jensen)."""
    if w_mm <= 0 or h_mm <= 0:
        return 0.0
    we = w_mm + (t_mm / math.pi) * math.log(
        4.0 * math.e / math.sqrt((t_mm / h_mm) ** 2 + (t_mm / (w_mm * math.pi + 1.1 * t_mm * math.pi)) ** 2)
    )
    u = we / h_mm
    f_u = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    z0_air = (376.7303 / (2.0 * math.pi)) * math.log(f_u / u + math.sqrt(1.0 + (2.0 / u) ** 2))
    a = 1.0 + (1.0 / 49.0) * math.log((u**4 + (u / 52.0) ** 2) / (u**4 + 0.432)) + (1.0 / 18.7) * math.log(
        1.0 + (u / 18.1) ** 3
    )
    b = 0.564 * ((er - 0.9) / (er + 3.0)) ** 0.053
    er_eff = (er + 1.0) / 2.0 + ((er - 1.0) / 2.0) * ((1.0 + 10.0 / u) ** (-a * b))
    return round(z0_air / math.sqrt(er_eff), 2)


def main():
    pcb_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("SITMV.kicad_pcb")
    if not pcb_path.is_file():
        sys.exit(f"File not found: {pcb_path}")

    board = pcbnew.LoadBoard(str(pcb_path.resolve()))
    track_summary = defaultdict(lambda: {"widths_mm": set(), "length_mm": 0.0, "segments": 0})
    via_summary = defaultdict(int)
    gnd_vias = []

    for item in board.GetTracks():
        net = item.GetNetname() or "UNCONNECTED"
        if isinstance(item, pcbnew.PCB_VIA):
            try:
                sz = round(pcbnew.ToMM(item.GetWidth(pcbnew.F_Cu)), 3)
            except Exception:
                sz = 0.6
            dr = round(pcbnew.ToMM(item.GetDrillValue()), 3)
            via_summary[(net, sz, dr)] += 1
            if net in {"GND", "AGND", "DGND"}:
                pos = item.GetPosition()
                gnd_vias.append({"x": round(pcbnew.ToMM(pos.x), 3), "y": round(pcbnew.ToMM(pos.y), 3)})
        else:
            layer = board.GetLayerName(item.GetLayer())
            w_mm = round(pcbnew.ToMM(item.GetWidth()), 3)
            l_mm = pcbnew.ToMM(item.GetLength())
            entry = track_summary[(net, layer)]
            entry["widths_mm"].add(w_mm)
            entry["length_mm"] += l_mm
            entry["segments"] += 1

    print("--- ROUTED TRACKS (WIDTH, LENGTH, EST. Z0 @ JLC 7628) ---")
    nets_out = {}
    for (net, layer), info in sorted(track_summary.items()):
        widths = sorted(info["widths_mm"])
        length = round(info["length_mm"], 2)
        z0 = hammerstad_z0(widths[0]) if layer in ("F.Cu", "B.Cu") else None
        z0_str = f" | Z0~{z0:.1f} Ohm" if z0 else ""
        print(f"  {net:20s} @ {layer:7s}: w={widths} mm | len={length:6.2f} mm ({info['segments']} segs){z0_str}")
        nets_out[f"{net}@{layer}"] = {
            "net": net,
            "layer": layer,
            "widths_mm": widths,
            "length_mm": length,
            "z0_est_ohm": z0,
        }

    print("\n--- VIAS ---")
    vias_out = []
    for (net, sz, dr), cnt in sorted(via_summary.items()):
        print(f"  {net:20s}: {cnt:3d}x (size={sz:.2f} mm, drill={dr:.2f} mm)")
        vias_out.append({"net": net, "count": cnt, "size_mm": sz, "drill_mm": dr})

    out_dir = Path("verification/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    geom_path = out_dir / "board_geometry.json"
    geom_path.write_text(
        json.dumps({"tracks": nets_out, "vias": vias_out, "gnd_vias": gnd_vias}, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved exact board geometry to {geom_path}")


if __name__ == "__main__":
    main()