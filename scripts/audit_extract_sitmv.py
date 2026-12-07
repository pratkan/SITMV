import collections
import datetime
import hashlib
import json
import math
import os
import pcbnew

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PCB_PATH = os.path.join(PROJECT_DIR, "SITMV.kicad_pcb")
SCH_PATH = os.path.join(PROJECT_DIR, "SITMV.kicad_sch")
OUT_DIR = os.path.join(PROJECT_DIR, "verification")
OUT_JSON = os.path.join(OUT_DIR, "baseline_extract.json")

# Physical constants (1 oz copper baseline = 35 um)
CU_THICKNESS_M = 35e-6
RHO_CU_20C = 1.68e-8        # Ohm*m at 20 C
ALPHA_CU = 0.00393          # 1/K
RHO_CU_75C = RHO_CU_20C * (1.0 + ALPHA_CU * (75.0 - 20.0))


def sha256_file(path: str) -> str:
    if not os.path.exists(path):
        return "MISSING"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def dist_mm(p1, p2) -> float:
    return math.hypot(pcbnew.ToMM(p1.x - p2.x), pcbnew.ToMM(p1.y - p2.y))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    board = pcbnew.LoadBoard(PCB_PATH)
    if board is None:
        raise RuntimeError(f"Failed to load {PCB_PATH}")

    bb = board.GetBoardEdgesBoundingBox()
    cu_layers = [board.GetLayerName(i) for i in board.GetEnabledLayers().CuStack()]

    # 1. Footprints & net connectivity
    components = []
    ics = []
    caps = []
    net_pins = collections.defaultdict(list)

    for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
        ref = fp.GetReference()
        val = fp.GetValue()
        fpid = fp.GetFPIDAsString()
        pos = fp.GetPosition()
        layer = board.GetLayerName(fp.GetLayer())
        pads = {}
        for p in fp.Pads():
            pnum = p.GetNumber()
            net = p.GetNetname()
            pads[pnum] = net
            if net:
                net_pins[net].append(f"{ref}.{pnum}")

        rec = {
            "ref": ref,
            "value": val,
            "footprint": fpid,
            "layer": layer,
            "x_mm": round(pcbnew.ToMM(pos.x), 3),
            "y_mm": round(pcbnew.ToMM(pos.y), 3),
            "pad_count": len(pads),
            "pads": pads,
        }
        components.append(rec)
        if ref.startswith("U"):
            ics.append((fp, rec))
        elif ref.startswith("C"):
            caps.append((fp, rec))

    # 2. Track & via parasitic extraction per net
    net_stats = collections.defaultdict(lambda: {
        "total_length_mm": 0.0,
        "min_width_mm": float("inf"),
        "max_width_mm": 0.0,
        "segment_count": 0,
        "via_count": 0,
        "layers": set(),
        "r_dc_20c_ohm": 0.0,
        "r_dc_75c_ohm": 0.0,
    })

    for t in board.GetTracks():
        net = t.GetNetname() or "<NO_NET>"
        st = net_stats[net]
        if t.Type() == pcbnew.PCB_VIA_T:
            st["via_count"] += 1
        elif hasattr(t, "GetLength"):
            l_mm = pcbnew.ToMM(t.GetLength())
            w_mm = pcbnew.ToMM(t.GetWidth())
            if l_mm <= 0 or w_mm <= 0:
                continue
            st["total_length_mm"] += l_mm
            st["min_width_mm"] = min(st["min_width_mm"], w_mm)
            st["max_width_mm"] = max(st["max_width_mm"], w_mm)
            st["segment_count"] += 1
            st["layers"].add(board.GetLayerName(t.GetLayer()))
            # Segment DC resistance: R = rho * L / (W * t)
            area_m2 = (w_mm * 1e-3) * CU_THICKNESS_M
            l_m = l_mm * 1e-3
            st["r_dc_20c_ohm"] += RHO_CU_20C * l_m / area_m2
            st["r_dc_75c_ohm"] += RHO_CU_75C * l_m / area_m2

    # Finalize serializable net summary
    nets_out = {}
    for net, st in sorted(net_stats.items(), key=lambda kv: -kv[1]["total_length_mm"]):
        min_w = 0.0 if st["min_width_mm"] == float("inf") else st["min_width_mm"]
        nets_out[net] = {
            "pin_count": len(net_pins.get(net, [])),
            "total_length_mm": round(st["total_length_mm"], 3),
            "min_width_mm": round(min_w, 3),
            "max_width_mm": round(st["max_width_mm"], 3),
            "segment_count": st["segment_count"],
            "via_count": st["via_count"],
            "layers": sorted(st["layers"]),
            "r_dc_20c_ohm": round(st["r_dc_20c_ohm"], 5),
            "r_dc_75c_ohm": round(st["r_dc_75c_ohm"], 5),
        }

    # 3. Decoupling proximity audit (distance from each cap to nearest IC on same power net)
    decoupling_audit = []
    for c_fp, c_rec in caps:
        c_nets = {n for n in c_rec["pads"].values() if n}
        pwr_nets = [n for n in c_nets if "GND" not in n.upper()]
        if not any("GND" in n.upper() for n in c_nets) or not pwr_nets:
            continue
        pnet = pwr_nets[0]
        best_ic, best_d = None, float("inf")
        for u_fp, u_rec in ics:
            if pnet in u_rec["pads"].values():
                for up in u_fp.Pads():
                    if up.GetNetname() == pnet:
                        for cp in c_fp.Pads():
                            if cp.GetNetname() == pnet:
                                d = dist_mm(up.GetPosition(), cp.GetPosition())
                                if d < best_d:
                                    best_d = d
                                    best_ic = f"{u_rec['ref']}.{up.GetNumber()}"
        if best_ic:
            # First-order trace loop inductance estimate (~0.7 nH/mm microstrip)
            est_l_nh = round(best_d * 0.7, 2)
            decoupling_audit.append({
                "cap": c_rec["ref"],
                "value": c_rec["value"],
                "power_net": pnet,
                "nearest_ic_pin": best_ic,
                "pad_to_pad_mm": round(best_d, 2),
                "est_trace_loop_nH": est_l_nh,
            })

    # 4. Zones
    zones = []
    for z in board.Zones():
        zones.append({
            "net": z.GetNetname(),
            "layer": board.GetLayerName(z.GetLayer()),
            "is_filled": z.IsFilled(),
        })

    report = {
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "provenance": {
            "pcb_file": os.path.basename(PCB_PATH),
            "pcb_sha256": sha256_file(PCB_PATH),
            "sch_file": os.path.basename(SCH_PATH),
            "sch_sha256": sha256_file(SCH_PATH),
        },
        "board": {
            "width_mm": round(pcbnew.ToMM(bb.GetWidth()), 2),
            "height_mm": round(pcbnew.ToMM(bb.GetHeight()), 2),
            "copper_layers": cu_layers,
            "component_count": len(components),
            "ic_count": len(ics),
            "net_count": len(net_pins),
            "zone_count": len(zones),
        },
        "ics": [r for _, r in ics],
        "zones": zones,
        "decoupling_audit": sorted(decoupling_audit, key=lambda x: -x["pad_to_pad_mm"]),
        "nets": nets_out,
        "components": components,
    }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    # Compact console digest
    print("=== SITMV VERIFICATION BASELINE ===")
    print(f"Board: {report['board']['width_mm']} x {report['board']['height_mm']} mm | Layers: {cu_layers} | Parts: {len(components)} | Nets: {len(net_pins)}")
    print(f"PCB SHA-256: {report['provenance']['pcb_sha256'][:16]}...")
    print("\n--- ICs (U*) ---")
    for r in report["ics"]:
        nets_str = ", ".join(sorted({n for n in r["pads"].values() if n}))
        print(f"  {r['ref']:4s} | {r['value']:20s} | {r['pad_count']:2d} pads | {r['footprint']} | Nets: {nets_str}")
    print("\n--- Top 15 Nets by Routed Length (1oz Cu R_DC @ 75C) ---")
    for net, st in list(nets_out.items())[:15]:
        print(f"  {net:22s} | L={st['total_length_mm']:6.1f}mm | Wmin={st['min_width_mm']:.2f}mm | Vias={st['via_count']:2d} | R75C={st['r_dc_75c_ohm']:.3f} Ohm | Pins={st['pin_count']}")
    print("\n--- Decoupling Proximity (Worst First) ---")
    for d in report["decoupling_audit"][:10]:
        print(f"  {d['cap']:4s} ({d['value']:6s}) on {d['power_net']:10s} -> {d['nearest_ic_pin']:7s} | dist={d['pad_to_pad_mm']:5.2f}mm | ~{d['est_trace_loop_nH']} nH")
    print(f"\nSaved full baseline JSON -> {OUT_JSON}")


if __name__ == "__main__":
    main()