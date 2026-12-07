#!/usr/bin/env python3
"""Fix final 3 DRC items: connect C15.2 (+3V3_DIG) and clear C18/U5 silkscreen."""
import math
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
TRACK_HINT_MM = (109.9300, 32.7400)
TRACK_LEN_HINT_MM = 2.5705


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


def box_tuple(bbox: pcbnew.BOX2I, dx_nm=0, dy_nm=0):
    return (
        bbox.GetX() + dx_nm,
        bbox.GetY() + dy_nm,
        bbox.GetRight() + dx_nm,
        bbox.GetBottom() + dy_nm,
    )


def box_box_dist_nm(a, b) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def box_pt_dist_nm(box, px, py) -> float:
    dx = max(box[0] - px, 0, px - box[2])
    dy = max(box[1] - py, 0, py - box[3])
    return math.hypot(dx, dy)


def pt_seg_dist_nm(px, py, ax, ay, bx, by) -> float:
    vx, vy = bx - ax, by - ay
    l2 = vx * vx + vy * vy
    if l2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def seg_seg_dist_nm(a1x, a1y, a2x, a2y, b1x, b1y, b2x, b2y) -> float:
    def orient(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    o1 = orient(a1x, a1y, a2x, a2y, b1x, b1y)
    o2 = orient(a1x, a1y, a2x, a2y, b2x, b2y)
    o3 = orient(b1x, b1y, b2x, b2y, a1x, a1y)
    o4 = orient(b1x, b1y, b2x, b2y, a2x, a2y)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return 0.0
    return min(
        pt_seg_dist_nm(a1x, a1y, b1x, b1y, b2x, b2y),
        pt_seg_dist_nm(a2x, a2y, b1x, b1y, b2x, b2y),
        pt_seg_dist_nm(b1x, b1y, a1x, a1y, a2x, a2y),
        pt_seg_dist_nm(b2x, b2y, a1x, a1y, a2x, a2y),
    )


def box_seg_dist_nm(box, ax, ay, bx, by) -> float:
    best = min(box_pt_dist_nm(box, ax, ay), box_pt_dist_nm(box, bx, by))
    for k in range(1, 13):
        t = k / 13.0
        best = min(best, box_pt_dist_nm(box, ax + t * (bx - ax), ay + t * (by - ay)))
    return best


def connect_c15_pad2(board: pcbnew.BOARD, fps: dict):
    c15 = fps["C15"]
    u5 = fps["U5"]
    c15_p2 = next(p for p in c15.Pads() if p.GetNumber().strip() == "2")
    u5_p16 = next(p for p in u5.Pads() if p.GetNumber().strip() == "16")
    dst = c15_p2.GetPosition()

    # Locate the +3V3_DIG F.Cu track reported by DRC
    hint_pt = pcbnew.VECTOR2I(nm(TRACK_HINT_MM[0]), nm(TRACK_HINT_MM[1]))
    trk_cands = []
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            continue
        if item.GetLayer() != pcbnew.F_Cu or item.GetNetname() != "+3V3_DIG":
            continue
        d_hint = min(pt_dist_mm(item.GetStart(), hint_pt), pt_dist_mm(item.GetEnd(), hint_pt))
        t_len = pt_dist_mm(item.GetStart(), item.GetEnd())
        trk_cands.append((d_hint + abs(t_len - TRACK_LEN_HINT_MM), item))

    if not trk_cands:
        raise RuntimeError("Could not find +3V3_DIG F.Cu track near C15.")
    trk_cands.sort(key=lambda x: x[0])
    target_trk = trk_cands[0][1]
    width_nm = min(get_width_nm(target_trk), nm(0.30))
    hw_nm = width_nm * 0.5

    # Gather foreign F.Cu obstacles near C15
    foreign_pads = []
    for fp in fps.values():
        if pt_dist_mm(fp.GetPosition(), dst) > 15.0:
            continue
        for p in fp.Pads():
            if p.GetNetname() != "+3V3_DIG" and p.IsOnLayer(pcbnew.F_Cu):
                foreign_pads.append(box_tuple(p.GetBoundingBox()))

    foreign_vias = []
    foreign_tracks = []
    for item in board.GetTracks():
        if item.GetNetname() == "+3V3_DIG":
            continue
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), dst) <= 10.0:
                foreign_vias.append((item.GetPosition(), get_width_nm(item) * 0.5))
        elif item.GetLayer() == pcbnew.F_Cu:
            if min(pt_dist_mm(item.GetStart(), dst), pt_dist_mm(item.GetEnd(), dst)) <= 10.0:
                foreign_tracks.append((item.GetStart(), item.GetEnd(), get_width_nm(item) * 0.5))

    def seg_clearance_mm(p1: pcbnew.VECTOR2I, p2: pcbnew.VECTOR2I) -> float:
        min_d = 1e12
        for pb in foreign_pads:
            min_d = min(min_d, box_seg_dist_nm(pb, p1.x, p1.y, p2.x, p2.y) - hw_nm)
        for vpos, vrad in foreign_vias:
            min_d = min(min_d, pt_seg_dist_nm(vpos.x, vpos.y, p1.x, p1.y, p2.x, p2.y) - vrad - hw_nm)
        for ts, te, thw in foreign_tracks:
            min_d = min(
                min_d,
                seg_seg_dist_nm(p1.x, p1.y, p2.x, p2.y, ts.x, ts.y, te.x, te.y) - thw - hw_nm,
            )
        return mm(int(min_d))

    # Candidate anchor points on the existing +3V3_DIG network
    anchors = [
        target_trk.GetStart(),
        target_trk.GetEnd(),
        u5_p16.GetPosition(),
    ]
    # Also include intermediate points along target_trk
    ts, te = target_trk.GetStart(), target_trk.GetEnd()
    for k in range(1, 5):
        t = k / 5.0
        anchors.append(pcbnew.VECTOR2I(int(ts.x + t * (te.x - ts.x)), int(ts.y + t * (te.y - ts.y))))

    best_route = None  # (n_segs, total_len_mm, -clr_mm, points)

    # 1. Try direct 1-segment routes
    for src in anchors:
        clr = seg_clearance_mm(src, dst)
        if clr >= 0.30:
            score = (1, pt_dist_mm(src, dst), -clr)
            if best_route is None or score < best_route[:3]:
                best_route = (*score, [src, dst])

    # 2. If no direct route has >= 0.30 mm clearance, search 2-segment doglegs
    if best_route is None:
        cx_min = min(mm(dst.x), mm(ts.x), mm(te.x), mm(u5_p16.GetPosition().x)) - 2.0
        cx_max = max(mm(dst.x), mm(ts.x), mm(te.x), mm(u5_p16.GetPosition().x)) + 2.0
        cy_min = min(mm(dst.y), mm(ts.y), mm(te.y), mm(u5_p16.GetPosition().y)) - 2.0
        cy_max = max(mm(dst.y), mm(ts.y), mm(te.y), mm(u5_p16.GetPosition().y)) + 2.0

        xs = [cx_min + i * 0.25 for i in range(int((cx_max - cx_min) / 0.25) + 1)]
        ys = [cy_min + j * 0.25 for j in range(int((cy_max - cy_min) / 0.25) + 1)]

        for src in anchors[:3]:
            for kx in xs:
                for ky in ys:
                    knee = pcbnew.VECTOR2I(nm(kx), nm(ky))
                    clr1 = seg_clearance_mm(src, knee)
                    if clr1 < 0.28:
                        continue
                    clr2 = seg_clearance_mm(knee, dst)
                    if clr2 < 0.28:
                        continue
                    clr = min(clr1, clr2)
                    length = pt_dist_mm(src, knee) + pt_dist_mm(knee, dst)
                    score = (2, length, -clr)
                    if best_route is None or score < best_route[:3]:
                        best_route = (*score, [src, knee, dst])

    if best_route is None:
        raise RuntimeError("Could not find a collision-free F.Cu route to C15.2.")

    n_segs, length, neg_clr, pts = best_route
    for p1, p2 in zip(pts[:-1], pts[1:]):
        trk = pcbnew.PCB_TRACK(board)
        trk.SetLayer(pcbnew.F_Cu)
        trk.SetNetCode(c15_p2.GetNetCode())
        trk.SetWidth(width_nm)
        trk.SetStart(p1)
        trk.SetEnd(p2)
        board.Add(trk)

    print(
        f"[OK] Routed +3V3_DIG -> C15.2 in {n_segs} segment(s) "
        f"(len={length:.2f} mm, width={mm(width_nm):.2f} mm, min_clr={-neg_clr:.2f} mm)"
    )


def place_ref_cleanly(board: pcbnew.BOARD, fps: dict, target_ref: str):
    fp = fps[target_ref]
    ref_txt = fp.Reference()
    cur_pos = ref_txt.GetPosition()
    cur_box = box_tuple(ref_txt.GetBoundingBox())
    # Relative bbox offsets from text anchor position
    rel = (cur_box[0] - cur_pos.x, cur_box[1] - cur_pos.y, cur_box[2] - cur_pos.x, cur_box[3] - cur_pos.y)

    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    edge_margin_nm = nm(0.80)
    safe_edge = (
        edge_bb[0] + edge_margin_nm,
        edge_bb[1] + edge_margin_nm,
        edge_bb[2] - edge_margin_nm,
        edge_bb[3] - edge_margin_nm,
    )

    center = fp.GetPosition()
    pad_boxes = []
    silk_boxes = []
    for r, other in fps.items():
        if pt_dist_mm(other.GetPosition(), center) > 15.0:
            continue
        for p in other.Pads():
            if p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask):
                pad_boxes.append(box_tuple(p.GetBoundingBox()))
        for txt in (other.Reference(), other.Value()):
            if r == target_ref and txt == ref_txt:
                continue
            if txt.IsVisible() and txt.GetLayer() == pcbnew.F_SilkS:
                silk_boxes.append(box_tuple(txt.GetBoundingBox()))
        for g in other.GraphicalItems():
            if g.GetLayer() == pcbnew.F_SilkS:
                silk_boxes.append(box_tuple(g.GetBoundingBox()))

    best = None  # (dist_from_fp_mm, -min_clr_mm, new_pos)
    for ix in range(-28, 29):
        dx = ix * 0.25
        for iy in range(-28, 29):
            dy = iy * 0.25
            cand = pcbnew.VECTOR2I(center.x + nm(dx), center.y + nm(dy))
            cbox = (cand.x + rel[0], cand.y + rel[1], cand.x + rel[2], cand.y + rel[3])

            # Must stay strictly inside Edge.Cuts with margin
            if cbox[0] < safe_edge[0] or cbox[1] < safe_edge[1] or cbox[2] > safe_edge[2] or cbox[3] > safe_edge[3]:
                continue

            min_pad = min((box_box_dist_nm(cbox, pb) for pb in pad_boxes), default=1e12)
            if min_pad < nm(0.45):
                continue

            min_silk = min((box_box_dist_nm(cbox, sb) for sb in silk_boxes), default=1e12)
            if min_silk < nm(0.35):
                continue

            min_clr_mm = mm(int(min(min_pad, min_silk)))
            score = (math.hypot(dx, dy), -min_clr_mm)
            if best is None or score < best[:2]:
                best = (*score, cand)

    if best is None:
        raise RuntimeError(f"No clear silkscreen spot found for {target_ref} within +/-7 mm.")

    dist_mm, neg_clr, new_pos = best
    ref_txt.SetPosition(new_pos)
    print(
        f"[OK] Moved {target_ref} Reference -> ({mm(new_pos.x):.2f}, {mm(new_pos.y):.2f}), "
        f"dist from part={dist_mm:.2f} mm, min pad/silk clr={-neg_clr:.2f} mm"
    )


def main():
    board = pcbnew.LoadBoard(PCB_PATH)
    fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}

    connect_c15_pad2(board, fps)
    place_ref_cleanly(board, fps, "C18")
    place_ref_cleanly(board, fps, "U5")

    print("[INFO] Refilling all copper zones...")
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()