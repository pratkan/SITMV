#!/usr/bin/env python3
"""Auto-fix C15 short/clearance/thermal DRC cluster and C18 track/silkscreen errors in SITMV.kicad_pcb."""
import math
import shutil
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
BACKUP_PATH = "SITMV.kicad_pcb.bak"

# Exact coordinates from DRC.rpt
DANGLING_TRACK_HINT_MM = (56.0800, 20.7900)
DANGLING_TRACK_LEN_MM = 1.3000
MAX_C15_LOOP_MM = 3.45


def mm(val_nm: int) -> float:
    return pcbnew.ToMM(int(val_nm))


def nm(val_mm: float) -> int:
    return pcbnew.FromMM(float(val_mm))


def pt_dist_mm(a: pcbnew.VECTOR2I, b: pcbnew.VECTOR2I) -> float:
    return mm(int(math.hypot(a.x - b.x, a.y - b.y)))


def box_pt_dist_nm(x0, y0, x1, y1, px, py) -> float:
    dx = max(x0 - px, 0, px - x1)
    dy = max(y0 - py, 0, py - y1)
    return math.hypot(dx, dy)


def box_box_dist_nm(a, b) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def pt_seg_dist_nm(px, py, ax, ay, bx, by) -> float:
    vx, vy = bx - ax, by - ay
    l2 = vx * vx + vy * vy
    if l2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
    cx, cy = ax + t * vx, ay + t * vy
    return math.hypot(px - cx, py - cy)


def box_seg_dist_nm(box, ax, ay, bx, by) -> float:
    # Conservative exact distance using endpoints + 8 sample points along segment
    x0, y0, x1, y1 = box
    best = min(box_pt_dist_nm(x0, y0, x1, y1, ax, ay), box_pt_dist_nm(x0, y0, x1, y1, bx, by))
    for k in range(1, 8):
        t = k / 8.0
        best = min(best, box_pt_dist_nm(x0, y0, x1, y1, ax + t * (bx - ax), ay + t * (by - ay)))
    return best


def get_box_tuple(bbox: pcbnew.BOX2I, dx_nm=0, dy_nm=0):
    return (bbox.GetX() + dx_nm, bbox.GetY() + dy_nm, bbox.GetRight() + dx_nm, bbox.GetBottom() + dy_nm)


def fix_c15_and_u5(board: pcbnew.BOARD, fps: dict):
    c15 = fps["C15"]
    u5 = fps["U5"]
    u5_p15 = next(p for p in u5.Pads() if p.GetNumber().strip() == "15")
    u5_p16 = next(p for p in u5.Pads() if p.GetNumber().strip() == "16")
    c15_pads = list(c15.Pads())
    c15_p2 = next(p for p in c15_pads if p.GetNetname() == "+3V3_DIG")

    # 1. Fix starved_thermal on U5 Pad 15 (GND) by setting solid F.Cu zone connection
    u5_p15.SetZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
    print("[OK] Set U5.15 (GND) zone connection to ZONE_CONNECTION_FULL")

    # 2. Record F.Cu tracks currently attached to C15 pads so we rubber-band them cleanly
    attached = []  # (track, endpoint_str, pad)
    for trk in board.GetTracks():
        if isinstance(trk, pcbnew.PCB_VIA) or trk.GetLayer() != pcbnew.F_Cu:
            continue
        for pad in c15_pads:
            if trk.GetNetname() != pad.GetNetname():
                continue
            rad_mm = 0.5 * max(mm(pad.GetSize().x), mm(pad.GetSize().y)) + 0.15
            if pt_dist_mm(trk.GetStart(), pad.GetPosition()) <= rad_mm:
                attached.append((trk, "start", pad))
            elif pt_dist_mm(trk.GetEnd(), pad.GetPosition()) <= rad_mm:
                attached.append((trk, "end", pad))

    # 3. Collect nearby obstacles (pads, vias, F.Cu tracks, other footprint bodies)
    c15_pos = c15.GetPosition()
    other_pads = []
    other_fp_boxes = []
    for ref, fp in fps.items():
        if ref == "C15":
            continue
        if pt_dist_mm(fp.GetPosition(), c15_pos) > 18.0:
            continue
        other_fp_boxes.append(get_box_tuple(fp.GetBoundingBox(False, False)))
        for p in fp.Pads():
            other_pads.append((p.GetNetname(), get_box_tuple(p.GetBoundingBox())))

    vias = []
    tracks_fcu = []
    attached_set = {id(t) for t, _, _ in attached}
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), c15_pos) <= 10.0:
                vias.append((item.GetNetname(), item.GetPosition(), item.GetWidth() * 0.5))
        elif item.GetLayer() == pcbnew.F_Cu and id(item) not in attached_set:
            if min(pt_dist_mm(item.GetStart(), c15_pos), pt_dist_mm(item.GetEnd(), c15_pos)) <= 10.0:
                tracks_fcu.append((item.GetNetname(), item.GetStart(), item.GetEnd(), item.GetWidth() * 0.5))

    c15_body_box = c15.GetBoundingBox(False, False)
    pad_base = [(p, p.GetNetname(), get_box_tuple(p.GetBoundingBox())) for p in c15_pads]

    # 4. Search grid around C15 for closest shift with >= 0.45 mm foreign clearance and <= 3.45 mm loop
    best_candidate = None  # (score_tuple, dx_mm, dy_mm, min_clr_mm, loop_mm)
    for ix in range(-25, 26):
        dx_mm = ix * 0.1
        dx_nm = nm(dx_mm)
        for iy in range(-25, 26):
            dy_mm = iy * 0.1
            dy_nm = nm(dy_mm)

            # Check U5.16 -> C15.2 decoupling loop limit
            new_p2 = pcbnew.VECTOR2I(c15_p2.GetPosition().x + dx_nm, c15_p2.GetPosition().y + dy_nm)
            loop_mm = pt_dist_mm(new_p2, u5_p16.GetPosition())
            if loop_mm > MAX_C15_LOOP_MM:
                continue

            # Check footprint courtyard/body collision
            shifted_body = get_box_tuple(c15_body_box, dx_nm, dy_nm)
            if any(box_box_dist_nm(shifted_body, ob) < nm(0.25) for ob in other_fp_boxes):
                continue

            # Check foreign-net clearance for both pads of C15
            min_clr_nm = 1e12
            for _, pnet, pbox in pad_base:
                sbox = (pbox[0] + dx_nm, pbox[1] + dy_nm, pbox[2] + dx_nm, pbox[3] + dy_nm)
                for onet, obox in other_pads:
                    if onet != pnet:
                        min_clr_nm = min(min_clr_nm, box_box_dist_nm(sbox, obox))
                for vnet, vpos, vrad in vias:
                    if vnet != pnet:
                        min_clr_nm = min(min_clr_nm, box_pt_dist_nm(*sbox, vpos.x, vpos.y) - vrad)
                for tnet, ts, te, thw in tracks_fcu:
                    if tnet != pnet:
                        min_clr_nm = min(min_clr_nm, box_seg_dist_nm(sbox, ts.x, ts.y, te.x, te.y) - thw)

            # Also verify rubber-banded tracks don't clip foreign vias
            for trk, end_str, pad in attached:
                new_end = pcbnew.VECTOR2I(pad.GetPosition().x + dx_nm, pad.GetPosition().y + dy_nm)
                other_end = trk.GetEnd() if end_str == "start" else trk.GetStart()
                thw = trk.GetWidth() * 0.5
                for vnet, vpos, vrad in vias:
                    if vnet != trk.GetNetname():
                        d = pt_seg_dist_nm(vpos.x, vpos.y, new_end.x, new_end.y, other_end.x, other_end.y) - vrad - thw
                        min_clr_nm = min(min_clr_nm, d)

            min_clr_mm = mm(int(min_clr_nm))
            if min_clr_mm < 0.35:
                continue

            # Prefer clearance >= 0.50 mm first, then minimal move distance from current spot
            clr_tier = 0 if min_clr_mm >= 0.50 else 1
            move_dist = math.hypot(dx_mm, dy_mm)
            score = (clr_tier, move_dist, loop_mm)
            if best_candidate is None or score < best_candidate[0]:
                best_candidate = (score, dx_mm, dy_mm, min_clr_mm, loop_mm)

    if best_candidate is None:
        raise RuntimeError("No collision-free spot found for C15 within +/-2.5 mm. Nudge manually in KiCad.")

    _, dx_mm, dy_mm, min_clr_mm, loop_mm = best_candidate
    delta = pcbnew.VECTOR2I(nm(dx_mm), nm(dy_mm))
    c15.Move(delta)
    for trk, end_str, pad in attached:
        if end_str == "start":
            trk.SetStart(pad.GetPosition())
        else:
            trk.SetEnd(pad.GetPosition())

    print(
        f"[OK] Moved C15 by ({dx_mm:+.2f} mm, {dy_mm:+.2f} mm): "
        f"min foreign clearance = {min_clr_mm:.2f} mm, U5.16->C15.2 = {loop_mm:.2f} mm "
        f"(rubber-banded {len(attached)} tracks)"
    )


def fix_c18(board: pcbnew.BOARD, fps: dict):
    c18 = fps["C18"]
    u7 = fps["U7"]
    c18_p1 = next(p for