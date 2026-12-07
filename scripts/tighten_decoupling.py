#!/usr/bin/env python3
"""Safely pull existing decoupling caps within <= 2.6 mm of their target IC power pins."""
import math
import pcbnew

TARGETS = [
    ("U2", "7", "C7"),
    ("U4", "19", "C12"),
    ("U5", "16", "C15"),
    ("U6", "1", "C17"),
    ("U7", "1", "C18"),
]

board = pcbnew.LoadBoard("SITMV.kicad_pcb")
fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}


def min_clearance_mm(target_fp, all_fps) -> float:
    tb = target_fp.GetBoundingBox(False, False)
    best = 999.0
    for other in all_fps:
        if other is target_fp:
            continue
        ob = other.GetBoundingBox(False, False)
        dx = max(0, max(tb.GetX() - ob.GetRight(), ob.GetX() - tb.GetRight()))
        dy = max(0, max(tb.GetY() - ob.GetBottom(), ob.GetY() - tb.GetBottom()))
        best = min(best, pcbnew.ToMM(int(math.hypot(dx, dy))))
    return best


for ic_ref, pin_num, cap_ref in TARGETS:
    ic, cap = fps.get(ic_ref), fps.get(cap_ref)
    if not ic or not cap:
        continue
    ic_pad = next((p for p in ic.Pads() if p.GetNumber().strip() == pin_num), None)
    if not ic_pad:
        continue
    net_name = ic_pad.GetNetname()
    cap_pad = next((p for p in cap.Pads() if p.GetNetname() == net_name), None)
    if not cap_pad:
        continue

    start_d = pcbnew.ToMM(int(math.hypot(
        ic_pad.GetPosition().x - cap_pad.GetPosition().x,
        ic_pad.GetPosition().y - cap_pad.GetPosition().y,
    )))

    # Step 0.25 mm toward IC power pin while keeping >= 0.35 mm clearance to neighbors
    for _ in range(20):
        px, py = ic_pad.GetPosition().x, ic_pad.GetPosition().y
        cx, cy = cap_pad.GetPosition().x, cap_pad.GetPosition().y
        dist_mm = pcbnew.ToMM(int(math.hypot(px - cx, py - cy)))
        if dist_mm <= 2.60:
            break
        ux, uy = (px - cx) / max(1.0, math.hypot(px - cx, py - cy)), (py - cy) / max(1.0, math.hypot(px - cx, py - cy))
        step = pcbnew.VECTOR2I(pcbnew.FromMM(0.25 * ux), pcbnew.FromMM(0.25 * uy))
        cap.Move(step)
        if min_clearance_mm(cap, fps.values()) < 0.35:
            cap.Move(pcbnew.VECTOR2I(-step.x, -step.y))
            break

    end_d = pcbnew.ToMM(int(math.hypot(
        ic_pad.GetPosition().x - cap_pad.GetPosition().x,
        ic_pad.GetPosition().y - cap_pad.GetPosition().y,
    )))
    print(f"[OK] {cap_ref} -> {ic_ref}.{pin_num} ({net_name}): {start_d:.2f} mm -> {end_d:.2f} mm")

pcbnew.SaveBoard("SITMV.kicad_pcb", board)
print("Saved SITMV.kicad_pcb. Open in KiCad, reconnect stretched traces, and run DRC.")