#!/usr/bin/env python3
"""KiCad 9 auto-fix for C15 short/clearance/thermal errors and C18 track/silkscreen errors."""
import math
import shutil
from pathlib import Path
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
BACKUP_PATH = "SITMV.kicad_pcb.before_drc_fix.bak"

DANGLING_TRACK_HINT_MM = (56.0800, 20.7900)
DANGLING_TRACK_LEN_MM = 1.3000
MAX_C15_LOOP_MM = 3.45


def mm(val_nm: int) -> float:
    return pcbnew.ToMM(int(val_nm))


def nm(val_mm: float) -> int:
    return pcbnew.FromMM(float(val_mm))


def pt_dist_mm(a: pcbnew.VECTOR2I, b: pcbnew.VECTOR2I) -> float:
    return mm(int(math.hypot(a.x - b.x, a.y - b.y)))


def get_width_nm(item) -> int:
    if isinstance(item, pcbnew.PCB_VIA):
        try:
            return int(item.GetWidth(pcbnew.F_Cu))
        except TypeError:
            return int(item.GetWidth())
    return int(item.GetWidth())


def set_pad_zone_full(pad) -> str:
    full_val = getattr(pcbnew, "ZONE_CONNECTION_FULL", 2)
    for fn_name in ("SetLocalZoneConnection", "SetZoneConnection"):
        fn = getattr(pad, fn_name, None)
        if fn is None:
            continue
        for args in ((pcbnew.F_Cu, full_val), (full_val,)):
            try:
                fn(*args)
                return f"{fn_name}{args}"
            except TypeError:
                continue
    raise RuntimeError("Could not set solid zone connection on U5.15 with this KiCad build.")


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
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def box_seg_dist_nm(box, ax, ay, bx, by) -> float:
    x0, y0, x1, y1 = box
    best = min(box_pt_dist_nm(x0, y0, x1, y1, ax, ay), box_pt_dist_nm(x0, y0, x1, y1, bx, by))
    for k in range(1, 9):
        t = k / 9.0
        best = min(best, box_pt_dist_nm(x0, y0, x1, y1, ax + t * (bx - ax), ay + t * (by - ay)))
    return best


def box_tuple(bbox: pcbnew.BOX2I, dx_nm=0, dy_nm=0):
    return (bbox.GetX() + dx_nm, bbox.GetY() + dy_nm, bbox.GetRight() + dx_nm, bbox.GetBottom() + dy_nm)


def fix_c15_and_u5(board: pcbnew.BOARD, fps: dict):
    c15 = fps["C15"]
    u5 = fps["U5"]
    u5_p15 = next(p for p in u5.Pads() if p.GetNumber().strip() == "15")
    u5_p16 = next(p for p in u5.Pads() if p.GetNumber().strip() == "16")
    c15_pads = list(c15.Pads())
    c15_p2 = next(p for p in c15_pads if p.GetNetname() == "+3V3_DIG")

    # 1. Fix starved_thermal on U5 Pad 15 (GND)
    method_used = set_pad_zone_full(u5_p15)
    print(f"[OK] U5.15 solid GND zone connection applied via {method_used}")

    # 2. Find F.Cu tracks currently attached to C15 pads so they rubber-band with the move
    attached = []  # (track, "start"|"end", pad)
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA) or item.GetLayer() != pcbnew.F_Cu:
            continue
        for pad in c15_pads:
            if item.GetNetname() != pad.GetNetname():
                continue
            rad_mm = 0.5 * max(mm(pad.GetSize().x), mm(pad.GetSize().y)) + 0.20
            if pt_dist_mm(item.GetStart(), pad.GetPosition()) <= rad_mm:
                attached.append((item, "start", pad))
            elif pt_dist_mm(item.GetEnd(), pad.GetPosition()) <= rad_mm:
                attached.append((item, "end", pad))

    # 3. Collect nearby obstacles on F.Cu
    c15_pos = c15.GetPosition()
    other_pads = []
    for ref, fp in fps.items():
        if ref == "C15" or pt_dist_mm(fp.GetPosition(), c15_pos) > 18.0:
            continue
        for p in fp.Pads():
            other_pads.append((p.GetNetname(), box_tuple(p.GetBoundingBox())))

    vias = []
    tracks_fcu = []
    attached_ids = {id(t) for t, _, _ in attached}
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), c15_pos) <= 10.0:
                vias.append((item.GetNetname(), item.GetPosition(), get_width_nm(item) * 0.5))
        elif item.GetLayer() == pcbnew.F_Cu and id(item) not in attached_ids:
            if min(pt_dist_mm(item.GetStart(), c15_pos), pt_dist_mm(item.GetEnd(), c15_pos)) <= 10.0:
                tracks_fcu.append((item.GetNetname(), item.GetStart(), item.GetEnd(), get_width_nm(item) * 0.5))

    pad_base = [(p, p.GetNetname(), box_tuple(p.GetBoundingBox())) for p in c15_pads]

    # 4. Grid-search closest valid shift for C15
    best = None  # (score, dx_mm, dy_mm, min_clr_mm, loop_mm)
    for ix in range(-30, 31):
        dx_mm = ix * 0.1
        dx_nm = nm(dx_mm)
        for iy in range(-30, 31):
            dy_mm = iy * 0.1
            dy_nm = nm(dy_mm)

            new_p2 = pcbnew.VECTOR2I(c15_p2.GetPosition().x + dx_nm, c15_p2.GetPosition().y + dy_nm)
            loop_mm = pt_dist_mm(new_p2, u5_p16.GetPosition())
            if loop_mm > MAX_C15_LOOP_MM:
                continue

            min_clr_nm = 1e12
            min_any_pad_nm = 1e12
            for _, pnet, pbox in pad_base:
                sbox = (pbox[0] + dx_nm, pbox[1] + dy_nm, pbox[2] + dx_nm, pbox[3] + dy_nm)
                for onet, obox in other_pads:
                    d = box_box_dist_nm(sbox, obox)
                    min_any_pad_nm = min(min_any_pad_nm, d)
                    if onet != pnet:
                        min_clr_nm = min(min_clr_nm, d)
                for vnet, vpos, vrad in vias:
                    if vnet != pnet:
                        min_clr_nm = min(min_clr_nm, box_pt_dist_nm(*sbox, vpos.x, vpos.y) - vrad)
                for tnet, ts, te, thw in tracks_fcu:
                    if tnet != pnet:
                        min_clr_nm = min(min_clr_nm, box_seg_dist_nm(sbox, ts.x, ts.y, te.x, te.y) - thw)

            # Ensure rubber-banded tracks stay clear of foreign vias/pads
            for trk, end_str, pad in attached:
                new_end = pcbnew.VECTOR2I(pad.GetPosition().x + dx_nm, pad.GetPosition().y + dy_nm)
                other_end = trk.GetEnd() if end_str == "start" else trk.GetStart()
                thw = get_width_nm(trk) * 0.5
                for vnet, vpos, vrad in vias:
                    if vnet != trk.GetNetname():
                        d = pt_seg_dist_nm(vpos.x, vpos.y, new_end.x, new_end.y, other_end.x, other_end.y) - vrad - thw
                        min_clr_nm = min(min_clr_nm, d)

            min_clr_mm = mm(int(min_clr_nm))
            if min_any_pad_nm < nm(0.30) or min_clr_mm < 0.40:
                continue

            clr_tier = 0 if min_clr_mm >= 0.55 else 1
            score = (clr_tier, math.hypot(dx_mm, dy_mm), loop_mm)
            if best is None or score < best[0]:
                best = (score, dx_mm, dy_mm, min_clr_mm, loop_mm)

    if best is None:
        raise RuntimeError("No collision-free position found for C15 within +/-3.0 mm.")

    _, dx_mm, dy_mm, min_clr_mm, loop_mm = best
    c15.Move(pcbnew.VECTOR2I(nm(dx_mm), nm(dy_mm)))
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
    c18_p1 = next(p for p in c18.Pads() if p.GetNumber().strip() == "1")
    hint_pt = pcbnew.VECTOR2I(nm(DANGLING_TRACK_HINT_MM[0]), nm(DANGLING_TRACK_HINT_MM[1]))

    # 1. Locate dangling +3V3_ANA track near (56.08, 20.79)
    candidates = []
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            continue
        if item.GetLayer() != pcbnew.F_Cu or item.GetNetname() != "+3V3_ANA":
            continue
        d_hint = min(pt_dist_mm(item.GetStart(), hint_pt), pt_dist_mm(item.GetEnd(), hint_pt))
        t_len = pt_dist_mm(item.GetStart(), item.GetEnd())
        candidates.append((d_hint + abs(t_len - DANGLING_TRACK_LEN_MM), item))

    if not candidates:
        raise RuntimeError("Could not find +3V3_ANA F.Cu track near C18.")
    candidates.sort(key=lambda x: x[0])
    dangling_trk = candidates[0][1]

    def is_connected(pt, ignore_trk):
        for fp in fps.values():
            for p in fp.Pads():
                if p.GetNetname() == "+3V3_ANA" and pt_dist_mm(p.GetPosition(), pt) < 0.25:
                    return True
        for item in board.GetTracks():
            if item is ignore_trk or item.GetNetname() != "+3V3_ANA":
                continue
            if isinstance(item, pcbnew.PCB_VIA):
                if pt_dist_mm(item.GetPosition(), pt) < 0.25:
                    return True
            elif item.GetLayer() == pcbnew.F_Cu:
                if pt_dist_mm(item.GetStart(), pt) < 0.10 or pt_dist_mm(item.GetEnd(), pt) < 0.10:
                    return True
        return False

    s_conn = is_connected(dangling_trk.GetStart(), dangling_trk)
    e_conn = is_connected(dangling_trk.GetEnd(), dangling_trk)
    if s_conn and not e_conn:
        free_pt = dangling_trk.GetEnd()
    elif e_conn and not s_conn:
        free_pt = dangling_trk.GetStart()
    else:
        free_pt = (
            dangling_trk.GetStart()
            if pt_dist_mm(dangling_trk.GetStart(), c18_p1.GetPosition())
            <= pt_dist_mm(dangling_trk.GetEnd(), c18_p1.GetPosition())
            else dangling_trk.GetEnd()
        )

    bridge = pcbnew.PCB_TRACK(board)
    bridge.SetLayer(pcbnew.F_Cu)
    bridge.SetNetCode(c18_p1.GetNetCode())
    bridge.SetWidth(get_width_nm(dangling_trk))
    bridge.SetStart(free_pt)
    bridge.SetEnd(c18_p1.GetPosition())
    board.Add(bridge)
    print(
        f"[OK] Bridged dangling +3V3_ANA end ({mm(free_pt.x):.2f}, {mm(free_pt.y):.2f}) "
        f"-> C18.1 ({mm(c18_p1.GetPosition().x):.2f}, {mm(c18_p1.GetPosition().y):.2f})"
    )

    # 2. Move C18 reference silkscreen to the clearest spot around C18 (away from U7 and all nearby refs)
    ref_txt = c18.Reference()
    c18_pos = c18.GetPosition()
    other_refs = [
        fp.Reference().GetPosition()
        for r, fp in fps.items()
        if r != "C18" and pt_dist_mm(fp.Reference().GetPosition(), c18_pos) < 12.0
    ]
    best_ref = None
    for dx_mm, dy_mm in (
        (-2.5, 0.0),
        (0.0, -2.2),
        (0.0, 2.2),
        (-2.2, -1.8),
        (-2.2, 1.8),
        (-3.5, 0.0),
        (0.0, -3.0),
        (0.0, 3.0),
    ):
        cand = pcbnew.VECTOR2I(c18_pos.x + nm(dx_mm), c18_pos.y + nm(dy_mm))
        min_ref_dist = min((pt_dist_mm(cand, p) for p in other_refs), default=99.0)
        if best_ref is None or min_ref_dist > best_ref[0]:
            best_ref = (min_ref_dist, cand)

    ref_txt.SetPosition(best_ref[1])
    print(
        f"[OK] Moved C18 Reference silkscreen -> ({mm(best_ref[1].x):.2f}, {mm(best_ref[1].y):.2f}), "
        f"min distance to nearest ref = {best_ref[0]:.2f} mm"
    )


def main():
    if not Path(BACKUP_PATH).exists():
        shutil.copy2(PCB_PATH, BACKUP_PATH)
        print(f"[INFO] Backup saved to {BACKUP_PATH}")

    board = pcbnew.LoadBoard(PCB_PATH)
    fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}

    fix_c15_and_u5(board, fps)
    fix_c18(board, fps)

    print("[INFO] Refilling all copper zones...")
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()