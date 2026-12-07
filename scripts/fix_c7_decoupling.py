#!/usr/bin/env python3
"""Relocate C7 within <= 3.2 mm of U2.7 (+5V_ANA), prune old stubs, route, and clear silkscreen."""
import math
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
MAX_LOOP_MM = 3.20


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


def set_orientation_deg(fp, deg: float):
    if hasattr(fp, "SetOrientationDegrees"):
        fp.SetOrientationDegrees(float(deg))
    else:
        fp.SetOrientation(pcbnew.EDA_ANGLE(float(deg), pcbnew.DEGREES_T))


def get_orientation_deg(fp) -> float:
    if hasattr(fp, "GetOrientationDegrees"):
        return float(fp.GetOrientationDegrees())
    return float(fp.GetOrientation().AsDegrees())


def set_pad_zone_full(pad):
    full_val = getattr(pcbnew, "ZONE_CONNECTION_FULL", 2)
    for fn_name in ("SetLocalZoneConnection", "SetZoneConnection"):
        fn = getattr(pad, fn_name, None)
        if fn is None:
            continue
        for args in ((pcbnew.F_Cu, full_val), (full_val,)):
            try:
                fn(*args)
                return
            except TypeError:
                continue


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
    for k in range(1, 11):
        t = k / 11.0
        best = min(best, box_pt_dist_nm(box, ax + t * (bx - ax), ay + t * (by - ay)))
    return best


def find_dead_end_stubs(board: pcbnew.BOARD, fps: dict, seed_pts_by_net: dict, ignore_fp_ref: str):
    """Collect F.Cu tracks that become dead-end stubs once ignore_fp_ref is moved."""
    fcu_tracks = [
        t for t in board.GetTracks()
        if not isinstance(t, pcbnew.PCB_VIA) and t.GetLayer() == pcbnew.F_Cu
    ]
    vias = [v for v in board.GetTracks() if isinstance(v, pcbnew.PCB_VIA)]
    other_pads = [
        p for r, fp in fps.items() if r != ignore_fp_ref for p in fp.Pads() if p.IsOnLayer(pcbnew.F_Cu)
    ]

    removed = set()
    frontier = [(net, pt) for net, pts in seed_pts_by_net.items() for pt in pts]

    while frontier:
        net, pt = frontier.pop()
        if any(p.GetNetname() == net and pt_dist_mm(p.GetPosition(), pt) < 0.30 for p in other_pads):
            continue
        if any(v.GetNetname() == net and pt_dist_mm(v.GetPosition(), pt) < 0.30 for v in vias):
            continue

        touching = []
        for t in fcu_tracks:
            if id(t) in removed or t.GetNetname() != net:
                continue
            if pt_dist_mm(t.GetStart(), pt) < 0.25:
                touching.append((t, t.GetEnd()))
            elif pt_dist_mm(t.GetEnd(), pt) < 0.25:
                touching.append((t, t.GetStart()))

        # Only prune if this endpoint is a true dead-end (degree 1)
        if len(touching) == 1:
            trk, other_end = touching[0]
            removed.add(id(trk))
            frontier.append((net, other_end))

    return [t for t in fcu_tracks if id(t) in removed]


def route_on_fcu(src, dst, net_name, width_nm, foreign_pads, foreign_vias, foreign_tracks, min_clr_mm=0.22):
    hw_nm = width_nm * 0.5

    def seg_clr_mm(p1, p2) -> float:
        d = 1e12
        for pb in foreign_pads:
            d = min(d, box_seg_dist_nm(pb, p1.x, p1.y, p2.x, p2.y) - hw_nm)
        for vpos, vrad in foreign_vias:
            d = min(d, pt_seg_dist_nm(vpos.x, vpos.y, p1.x, p1.y, p2.x, p2.y) - vrad - hw_nm)
        for ts, te, thw in foreign_tracks:
            d = min(d, seg_seg_dist_nm(p1.x, p1.y, p2.x, p2.y, ts.x, ts.y, te.x, te.y) - thw - hw_nm)
        return mm(int(d))

    clr = seg_clr_mm(src, dst)
    if clr >= min_clr_mm:
        return [src, dst], clr

    # Try 2-segment dogleg via L-corners and fine local grid
    best = None
    knees = [
        pcbnew.VECTOR2I(src.x, dst.y),
        pcbnew.VECTOR2I(dst.x, src.y),
    ]
    x0 = min(mm(src.x), mm(dst.x)) - 1.2
    x1 = max(mm(src.x), mm(dst.x)) + 1.2
    y0 = min(mm(src.y), mm(dst.y)) - 1.2
    y1 = max(mm(src.y), mm(dst.y)) + 1.2
    for ix in range(int((x1 - x0) / 0.30) + 1):
        for iy in range(int((y1 - y0) / 0.30) + 1):
            knees.append(pcbnew.VECTOR2I(nm(x0 + ix * 0.30), nm(y0 + iy * 0.30)))

    for k in knees:
        c1 = seg_clr_mm(src, k)
        if c1 < min_clr_mm:
            continue
        c2 = seg_clr_mm(k, dst)
        if c2 < min_clr_mm:
            continue
        length = pt_dist_mm(src, k) + pt_dist_mm(k, dst)
        score = (length, -min(c1, c2))
        if best is None or score < best[0]:
            best = (score, [src, k, dst], min(c1, c2))

    return (best[1], best[2]) if best else (None, -1.0)


def place_ref_cleanly(board: pcbnew.BOARD, fps: dict, target_ref: str):
    fp = fps[target_ref]
    ref_txt = fp.Reference()
    cur_pos = ref_txt.GetPosition()
    cur_box = box_tuple(ref_txt.GetBoundingBox())
    rel = (cur_box[0] - cur_pos.x, cur_box[1] - cur_pos.y, cur_box[2] - cur_pos.x, cur_box[3] - cur_pos.y)

    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    m = nm(0.80)
    safe_edge = (edge_bb[0] + m, edge_bb[1] + m, edge_bb[2] - m, edge_bb[3] - m)

    center = fp.GetPosition()
    pad_boxes, silk_boxes = [], []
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

    best = None
    for ix in range(-28, 29):
        for iy in range(-28, 29):
            cand = pcbnew.VECTOR2I(center.x + nm(ix * 0.25), center.y + nm(iy * 0.25))
            cbox = (cand.x + rel[0], cand.y + rel[1], cand.x + rel[2], cand.y + rel[3])
            if cbox[0] < safe_edge[0] or cbox[1] < safe_edge[1] or cbox[2] > safe_edge[2] or cbox[3] > safe_edge[3]:
                continue
            min_pad = min((box_box_dist_nm(cbox, pb) for pb in pad_boxes), default=1e12)
            if min_pad < nm(0.45):
                continue
            min_silk = min((box_box_dist_nm(cbox, sb) for sb in silk_boxes), default=1e12)
            if min_silk < nm(0.35):
                continue
            score = (math.hypot(ix * 0.25, iy * 0.25), -mm(int(min(min_pad, min_silk))))
            if best is None or score < best[0]:
                best = (score, cand)

    if best is None:
        raise RuntimeError(f"No clear silkscreen spot found for {target_ref}.")
    ref_txt.SetPosition(best[1])
    print(f"[OK] Moved {target_ref} Reference -> ({mm(best[1].x):.2f}, {mm(best[1].y):.2f})")


def main():
    board = pcbnew.LoadBoard(PCB_PATH)
    fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}

    c7 = fps["C7"]
    u2 = fps["U2"]
    u2_p7 = next(p for p in u2.Pads() if p.GetNumber().strip() == "7")
    u2_p8 = next(p for p in u2.Pads() if p.GetNumber().strip() == "8")
    c7_p1 = next(p for p in c7.Pads() if p.GetNetname() == "+5V_ANA")
    c7_p2 = next(p for p in c7.Pads() if p.GetNetname() == "GND")

    old_p1 = c7_p1.GetPosition()
    old_p2 = c7_p2.GetPosition()
    stubs = find_dead_end_stubs(board, fps, {"+5V_ANA": [old_p1], "GND": [old_p2]}, "C7")
    stub_ids = {id(t) for t in stubs}

    # Measure C7 geometry relative to its origin across all 4 orientations
    orig_pos = c7.GetPosition()
    orig_deg = get_orientation_deg(c7)
    orient_geom = {}
    for deg in (0, 90, 180, 270):
        set_orientation_deg(c7, deg)
        pos = c7.GetPosition()
        p1_off = (c7_p1.GetPosition().x - pos.x, c7_p1.GetPosition().y - pos.y)
        p2_off = (c7_p2.GetPosition().x - pos.x, c7_p2.GetPosition().y - pos.y)
        p1_rel = box_tuple(c7_p1.GetBoundingBox(), -pos.x, -pos.y)
        p2_rel = box_tuple(c7_p2.GetBoundingBox(), -pos.x, -pos.y)
        silk_rels = [
            box_tuple(g.GetBoundingBox(), -pos.x, -pos.y)
            for g in c7.GraphicalItems()
            if g.GetLayer() == pcbnew.F_SilkS
        ]
        orient_geom[deg] = (p1_off, p2_off, p1_rel, p2_rel, silk_rels)
    set_orientation_deg(c7, orig_deg)
    c7.SetPosition(orig_pos)

    # Gather nearby obstacles around U2.7
    anchor = u2_p7.GetPosition()
    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    em = nm(0.80)
    safe_edge = (edge_bb[0] + em, edge_bb[1] + em, edge_bb[2] - em, edge_bb[3] - em)

    other_pads = []
    for r, fp in fps.items():
        if r == "C7" or pt_dist_mm(fp.GetPosition(), anchor) > 15.0:
            continue
        for p in fp.Pads():
            if p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask):
                other_pads.append((p.GetNetname(), box_tuple(p.GetBoundingBox())))

    vias, tracks_fcu = [], []
    for item in board.GetTracks():
        if id(item) in stub_ids:
            continue
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), anchor) <= 10.0:
                vias.append((item.GetNetname(), item.GetPosition(), get_width_nm(item) * 0.5))
        elif item.GetLayer() == pcbnew.F_Cu:
            if min(pt_dist_mm(item.GetStart(), anchor), pt_dist_mm(item.GetEnd(), anchor)) <= 10.0:
                tracks_fcu.append((item.GetNetname(), item.GetStart(), item.GetEnd(), get_width_nm(item) * 0.5))

    # Determine U2.7 breakout point (-X past the TSSOP-24 pad edge)
    u2_p7_box = box_tuple(u2_p7.GetBoundingBox())
    breakout_x = u2_p7_box[0] - nm(0.45)
    u2_p7_out = pcbnew.VECTOR2I(breakout_x, u2_p7.GetPosition().y)
    u2_p8_out = pcbnew.VECTOR2I(breakout_x, u2_p8.GetPosition().y)
    trace_w_nm = nm(0.20)

    # 1. Rank collision-free C7 candidate placements within MAX_LOOP_MM of U2.7
    candidates = []
    for ix in range(-22, 23):
        cx = anchor.x + nm(ix * 0.20)
        for iy in range(-22, 23):
            cy = anchor.y + nm(iy * 0.20)
            for deg, (p1_off, p2_off, p1_rel, p2_rel, silk_rels) in orient_geom.items():
                p1_pt = pcbnew.VECTOR2I(cx + p1_off[0], cy + p1_off[1])
                loop_mm = pt_dist_mm(p1_pt, anchor)
                if loop_mm > MAX_LOOP_MM:
                    continue

                b1 = (cx + p1_rel[0], cy + p1_rel[1], cx + p1_rel[2], cy + p1_rel[3])
                b2 = (cx + p2_rel[0], cy + p2_rel[1], cx + p2_rel[2], cy + p2_rel[3])

                if (
                    min(b1[0], b2[0]) < safe_edge[0]
                    or min(b1[1], b2[1]) < safe_edge[1]
                    or max(b1[2], b2[2]) > safe_edge[2]
                    or max(b1[3], b2[3]) > safe_edge[3]
                ):
                    continue

                min_foreign = 1e12
                min_any_pad = 1e12
                for pnet, pbox in (("+5V_ANA", b1), ("GND", b2)):
                    for onet, obox in other_pads:
                        d = box_box_dist_nm(pbox, obox)
                        min_any_pad = min(min_any_pad, d)
                        if onet != pnet:
                            min_foreign = min(min_foreign, d)
                    for vnet, vpos, vrad in vias:
                        d = box_pt_dist_nm(pbox, vpos.x, vpos.y) - vrad
                        if vnet != pnet:
                            min_foreign = min(min_foreign, d)
                        else:
                            min_any_pad = min(min_any_pad, d)
                    for tnet, ts, te, thw in tracks_fcu:
                        if tnet != pnet:
                            min_foreign = min(min_foreign, box_seg_dist_nm(pbox, ts.x, ts.y, te.x, te.y) - thw)

                if min_any_pad < nm(0.40) or min_foreign < nm(0.45):
                    continue

                # Keep C7 silkscreen outline off all F.Cu / F.Mask pads
                silk_ok = True
                for srel in silk_rels:
                    sbox = (cx + srel[0], cy + srel[1], cx + srel[2], cy + srel[3])
                    if any(box_box_dist_nm(sbox, obox) < nm(0.25) for _, obox in other_pads):
                        silk_ok = False
                        break
                if not silk_ok:
                    continue

                p2_pt = pcbnew.VECTOR2I(cx + p2_off[0], cy + p2_off[1])
                gnd_dist = pt_dist_mm(p2_pt, u2_p8.GetPosition())
                candidates.append((loop_mm + 0.25 * gnd_dist, loop_mm, mm(int(min_foreign)), cx, cy, deg, p1_pt, p2_pt, b1, b2))

    if not candidates:
        raise RuntimeError("No collision-free placement found for C7 within 3.2 mm of U2.7.")

    candidates.sort(key=lambda x: x[0])

    # 2. Pick the highest-ranked placement that also has a collision-free +5V_ANA route
    chosen = None
    for cand in candidates[:60]:
        _, loop_mm, clr_mm, cx, cy, deg, p1_pt, p2_pt, b1, b2 = cand
        fpads_5v = [obox for onet, obox in other_pads if onet != "+5V_ANA"] + [b2]
        fvias_5v = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != "+5V_ANA"]
        ftrks_5v = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != "+5V_ANA"]

        route_5v, rclr_5v = route_on_fcu(u2_p7_out, p1_pt, "+5V_ANA", trace_w_nm, fpads_5v, fvias_5v, ftrks_5v, 0.22)
        if route_5v is None:
            continue

        # Also attempt optional direct GND route C7.2 -> U2.8 for tightest return loop
        fpads_gnd = [obox for onet, obox in other_pads if onet != "GND"] + [b1]
        fvias_gnd = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != "GND"]
        ftrks_gnd = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != "GND"]
        # Add newly planned +5V_ANA segments as obstacles for GND route
        for a, b in zip([u2_p7.GetPosition()] + route_5v[:-1], route_5v):
            ftrks_gnd.append((a, b, trace_w_nm * 0.5))

        route_gnd, _ = route_on_fcu(u2_p8_out, p2_pt, "GND", trace_w_nm, fpads_gnd, fvias_gnd, ftrks_gnd, 0.22)
        chosen = (cand, route_5v, rclr_5v, route_gnd)
        if route_gnd is not None:
            break

    if chosen is None:
        raise RuntimeError("Found C7 spots, but none had a clear F.Cu route from U2.7.")

    (_, loop_mm, clr_mm, cx, cy, deg, p1_pt, p2_pt, _, _), route_5v, rclr_5v, route_gnd = chosen

    # 3. Apply changes: prune old stubs, move C7, route +5V_ANA (and GND if clear), solid GND zone on C7.2
    for trk in stubs:
        board.Remove(trk)
    print(f"[OK] Pruned {len(stubs)} dead-end stub track(s) from old C7 position")

    set_orientation_deg(c7, deg)
    c7.SetPosition(pcbnew.VECTOR2I(cx, cy))
    set_pad_zone_full(c7_p2)
    print(
        f"[OK] Moved C7 -> ({mm(cx):.2f}, {mm(cy):.2f}) @ {deg} deg: "
        f"U2.7->C7.1 = {loop_mm:.2f} mm, pad clr = {clr_mm:.2f} mm"
    )

    pts_5v = [u2_p7.GetPosition()] + route_5v
    for a, b in zip(pts_5v[:-1], pts_5v[1:]):
        t = pcbnew.PCB_TRACK(board)
        t.SetLayer(pcbnew.F_Cu)
        t.SetNetCode(c7_p1.GetNetCode())
        t.SetWidth(trace_w_nm)
        t.SetStart(a)
        t.SetEnd(b)
        board.Add(t)
    print(f"[OK] Routed +5V_ANA U2.7 -> C7.1 in {len(pts_5v)-1} segment(s) (min_clr = {rclr_5v:.2f} mm)")

    if route_gnd is not None:
        pts_gnd = [u2_p8.GetPosition()] + route_gnd
        for a, b in zip(pts_gnd[:-1], pts_gnd[1:]):
            t = pcbnew.PCB_TRACK(board)
            t.SetLayer(pcbnew.F_Cu)
            t.SetNetCode(c7_p2.GetNetCode())
            t.SetWidth(trace_w_nm)
            t.SetStart(a)
            t.SetEnd(b)
            board.Add(t)
        print(f"[OK] Routed direct GND return U2.8 -> C7.2 in {len(pts_gnd)-1} segment(s)")
    else:
        print("[INFO] C7.2 will connect to GND via solid F.Cu copper zone fill")

    place_ref_cleanly(board, fps, "C7")

    print("[INFO] Refilling all copper zones...")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()