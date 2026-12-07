#!/usr/bin/env python3
"""Move C7 outside U2's package body within <=3.2 mm of U2.7 and remove dangling +5V_ANA via."""
import math
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
MAX_LOOP_MM = 3.20
DANGLING_VIA_MM = (65.5300, 36.0900)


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


def union_boxes(boxes):
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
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
    if ((o1 > 0 and o2 < 0) or (o1 < 0 and o2 > 0)) and ((o3 > 0 and o4 < 0) or (o3 < 0 and o4 > 0)):
        return 0.0
    return min(
        pt_seg_dist_nm(a1x, a1y, b1x, b1y, b2x, b2y),
        pt_seg_dist_nm(a2x, a2y, b1x, b1y, b2x, b2y),
        pt_seg_dist_nm(b1x, b1y, a1x, a1y, a2x, a2y),
        pt_seg_dist_nm(b2x, b2y, a1x, a1y, a2x, a2y),
    )


def box_seg_dist_nm(box, ax, ay, bx, by) -> float:
    x0, y0, x1, y1 = box
    if (x0 <= ax <= x1 and y0 <= ay <= y1) or (x0 <= bx <= x1 and y0 <= by <= y1):
        return 0.0
    return min(
        seg_seg_dist_nm(ax, ay, bx, by, x0, y0, x1, y0),
        seg_seg_dist_nm(ax, ay, bx, by, x1, y0, x1, y1),
        seg_seg_dist_nm(ax, ay, bx, by, x1, y1, x0, y1),
        seg_seg_dist_nm(ax, ay, bx, by, x0, y1, x0, y0),
    )


def footprint_body_box(fp, rel_to_origin=False):
    """Build full package exclusion box from all pads + F.CrtYd/F.Fab/F.SilkS graphics."""
    dx = -fp.GetPosition().x if rel_to_origin else 0
    dy = -fp.GetPosition().y if rel_to_origin else 0
    boxes = [box_tuple(p.GetBoundingBox(), dx, dy) for p in fp.Pads()]
    body_layers = {pcbnew.F_CrtYd, pcbnew.F_Fab, pcbnew.F_SilkS}
    for g in fp.GraphicalItems():
        if g.GetLayer() in body_layers:
            boxes.append(box_tuple(g.GetBoundingBox(), dx, dy))
    return union_boxes(boxes) if boxes else box_tuple(fp.GetBoundingBox(False, False), dx, dy)


def find_dead_end_stubs(board, fps, seeds, ignore_fp_refs=(), ignore_via_ids=()):
    """Collect dead-end tracks on any layer starting from seeds = [(layer_or_None, net, pt)]."""
    all_tracks = [t for t in board.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)]
    vias = [v for v in board.GetTracks() if isinstance(v, pcbnew.PCB_VIA) and id(v) not in ignore_via_ids]
    other_pads = [p for r, fp in fps.items() if r not in ignore_fp_refs for p in fp.Pads()]

    layers_present = sorted({t.GetLayer() for t in all_tracks})
    removed = set()
    frontier = []
    for layer, net, pt in seeds:
        if layer is None:
            for lyr in layers_present:
                frontier.append((lyr, net, pt))
        else:
            frontier.append((layer, net, pt))

    while frontier:
        lyr, net, pt = frontier.pop()
        if any(p.GetNetname() == net and p.IsOnLayer(lyr) and pt_dist_mm(p.GetPosition(), pt) < 0.28 for p in other_pads):
            continue
        if any(v.GetNetname() == net and v.IsOnLayer(lyr) and pt_dist_mm(v.GetPosition(), pt) < 0.28 for v in vias):
            continue

        touching = []
        for t in all_tracks:
            if id(t) in removed or t.GetLayer() != lyr or t.GetNetname() != net:
                continue
            if pt_dist_mm(t.GetStart(), pt) < 0.25:
                touching.append((t, t.GetEnd()))
            elif pt_dist_mm(t.GetEnd(), pt) < 0.25:
                touching.append((t, t.GetStart()))

        if len(touching) == 1:
            trk, other_end = touching[0]
            removed.add(id(trk))
            frontier.append((lyr, net, other_end))

    return [t for t in all_tracks if id(t) in removed]


def route_on_fcu(src, dst, width_nm, foreign_pads, foreign_vias, foreign_tracks, min_clr_mm=0.22):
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

    best = None
    knees = [pcbnew.VECTOR2I(src.x, dst.y), pcbnew.VECTOR2I(dst.x, src.y)]
    x0 = min(mm(src.x), mm(dst.x)) - 1.5
    x1 = max(mm(src.x), mm(dst.x)) + 1.5
    y0 = min(mm(src.y), mm(dst.y)) - 1.5
    y1 = max(mm(src.y), mm(dst.y)) + 1.5
    for ix in range(int((x1 - x0) / 0.25) + 1):
        for iy in range(int((y1 - y0) / 0.25) + 1):
            knees.append(pcbnew.VECTOR2I(nm(x0 + ix * 0.25), nm(y0 + iy * 0.25)))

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
    pad_boxes, silk_boxes, body_boxes = [], [], []
    for r, other in fps.items():
        if pt_dist_mm(other.GetPosition(), center) > 15.0:
            continue
        if other.GetLayer() == pcbnew.F_Cu:
            body_boxes.append(footprint_body_box(other, rel_to_origin=False))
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
            if any(box_box_dist_nm(cbox, bb) < nm(0.25) for bb in body_boxes):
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

    # 1. Locate the dangling +5V_ANA via from DRC
    via_target = pcbnew.VECTOR2I(nm(DANGLING_VIA_MM[0]), nm(DANGLING_VIA_MM[1]))
    dangling_via = None
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA) and item.GetNetname() == "+5V_ANA":
            if pt_dist_mm(item.GetPosition(), via_target) < 0.25:
                dangling_via = item
                break

    removed_via_ids = {id(dangling_via)} if dangling_via is not None else set()

    # 2. Identify dead-end tracks from C7's current under-U2 position AND from the dangling via
    seeds = [
        (pcbnew.F_Cu, "+5V_ANA", c7_p1.GetPosition()),
        (pcbnew.F_Cu, "GND", c7_p2.GetPosition()),
    ]
    if dangling_via is not None:
        seeds.append((None, "+5V_ANA", dangling_via.GetPosition()))

    stubs = find_dead_end_stubs(board, fps, seeds, ignore_fp_refs=("C7",), ignore_via_ids=removed_via_ids)
    stub_ids = {id(t) for t in stubs}

    # 3. Measure C7 pad + body geometry across all 4 rotations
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
        body_rel = footprint_body_box(c7, rel_to_origin=True)
        orient_geom[deg] = (p1_off, p2_off, p1_rel, p2_rel, body_rel)
    set_orientation_deg(c7, orig_deg)
    c7.SetPosition(orig_pos)

    # 4. Collect obstacles including FULL package body boxes on F.Cu
    anchor = u2_p7.GetPosition()
    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    em = nm(0.80)
    safe_edge = (edge_bb[0] + em, edge_bb[1] + em, edge_bb[2] - em, edge_bb[3] - em)

    other_pads = []
    other_bodies = []
    u2_body = footprint_body_box(u2, rel_to_origin=False)
    for r, fp in fps.items():
        if r == "C7" or pt_dist_mm(fp.GetPosition(), anchor) > 18.0:
            continue
        if fp.GetLayer() == pcbnew.F_Cu:
            other_bodies.append((r, footprint_body_box(fp, rel_to_origin=False)))
        for p in fp.Pads():
            if p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask):
                other_pads.append((p.GetNetname(), box_tuple(p.GetBoundingBox())))

    vias, tracks_fcu = [], []
    for item in board.GetTracks():
        if id(item) in stub_ids or id(item) in removed_via_ids:
            continue
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), anchor) <= 12.0:
                vias.append((item.GetNetname(), item.GetPosition(), get_width_nm(item) * 0.5))
        elif item.GetLayer() == pcbnew.F_Cu:
            if min(pt_dist_mm(item.GetStart(), anchor), pt_dist_mm(item.GetEnd(), anchor)) <= 12.0:
                tracks_fcu.append((item.GetNetname(), item.GetStart(), item.GetEnd(), get_width_nm(item) * 0.5))

    u2_p7_box = box_tuple(u2_p7.GetBoundingBox())
    breakout_x = u2_p7_box[0] - nm(0.45)
    u2_p7_out = pcbnew.VECTOR2I(breakout_x, u2_p7.GetPosition().y)
    u2_p8_out = pcbnew.VECTOR2I(breakout_x, u2_p8.GetPosition().y)
    trace_w_nm = nm(0.20)

    # 5. Search valid placements strictly OUTSIDE every F.Cu footprint body
    candidates = []
    for ix in range(-24, 10):
        cx = anchor.x + nm(ix * 0.20)
        for iy in range(-22, 23):
            cy = anchor.y + nm(iy * 0.20)
            for deg, (p1_off, p2_off, p1_rel, p2_rel, body_rel) in orient_geom.items():
                p1_pt = pcbnew.VECTOR2I(cx + p1_off[0], cy + p1_off[1])
                loop_mm = pt_dist_mm(p1_pt, anchor)
                if loop_mm > MAX_LOOP_MM:
                    continue

                c7_body = (cx + body_rel[0], cy + body_rel[1], cx + body_rel[2], cy + body_rel[3])
                if (
                    c7_body[0] < safe_edge[0]
                    or c7_body[1] < safe_edge[1]
                    or c7_body[2] > safe_edge[2]
                    or c7_body[3] > safe_edge[3]
                ):
                    continue

                # Hard package-body clearance (>= 0.40 mm to all other F.Cu bodies, including U2)
                min_body = min((box_box_dist_nm(c7_body, ob) for _, ob in other_bodies), default=1e12)
                if min_body < nm(0.40):
                    continue

                b1 = (cx + p1_rel[0], cy + p1_rel[1], cx + p1_rel[2], cy + p1_rel[3])
                b2 = (cx + p2_rel[0], cy + p2_rel[1], cx + p2_rel[2], cy + p2_rel[3])

                min_foreign = 1e12
                for pnet, pbox in (("+5V_ANA", b1), ("GND", b2)):
                    for onet, obox in other_pads:
                        if onet != pnet:
                            min_foreign = min(min_foreign, box_box_dist_nm(pbox, obox))
                    for vnet, vpos, vrad in vias:
                        d = box_pt_dist_nm(pbox, vpos.x, vpos.y) - vrad
                        if vnet != pnet:
                            min_foreign = min(min_foreign, d)
                        elif d < nm(0.35):
                            min_foreign = -1e9
                    for tnet, ts, te, thw in tracks_fcu:
                        if tnet != pnet:
                            min_foreign = min(min_foreign, box_seg_dist_nm(pbox, ts.x, ts.y, te.x, te.y) - thw)

                if min_foreign < nm(0.45):
                    continue

                p2_pt = pcbnew.VECTOR2I(cx + p2_off[0], cy + p2_off[1])
                gnd_dist = pt_dist_mm(p2_pt, u2_p8.GetPosition())
                candidates.append(
                    (loop_mm + 0.25 * gnd_dist, loop_mm, mm(int(min_body)), mm(int(min_foreign)), cx, cy, deg, p1_pt, p2_pt, b1, b2, c7_body)
                )

    if not candidates:
        raise RuntimeError("No body-clear placement found for C7 within 3.2 mm of U2.7.")

    candidates.sort(key=lambda x: x[0])

    # 6. Pick highest-ranked spot with collision-free +5V_ANA route
    chosen = None
    for cand in candidates[:80]:
        _, loop_mm, body_clr, pad_clr, cx, cy, deg, p1_pt, p2_pt, b1, b2, c7_body = cand
        fpads_5v = [obox for onet, obox in other_pads if onet != "+5V_ANA"] + [b2]
        fvias_5v = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != "+5V_ANA"]
        ftrks_5v = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != "+5V_ANA"]

        route_5v, rclr_5v = route_on_fcu(u2_p7_out, p1_pt, trace_w_nm, fpads_5v, fvias_5v, ftrks_5v, 0.22)
        if route_5v is None:
            continue

        fpads_gnd = [obox for onet, obox in other_pads if onet != "GND"] + [b1]
        fvias_gnd = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != "GND"]
        ftrks_gnd = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != "GND"]
        for a, b in zip([u2_p7.GetPosition()] + route_5v[:-1], route_5v):
            ftrks_gnd.append((a, b, trace_w_nm * 0.5))

        route_gnd, _ = route_on_fcu(u2_p8_out, p2_pt, trace_w_nm, fpads_gnd, fvias_gnd, ftrks_gnd, 0.22)
        chosen = (cand, route_5v, rclr_5v, route_gnd)
        if route_gnd is not None:
            break

    if chosen is None:
        raise RuntimeError("Found body-clear C7 spots, but none had a clear F.Cu route from U2.7.")

    (_, loop_mm, body_clr, pad_clr, cx, cy, deg, p1_pt, p2_pt, _, _, c7_body), route_5v, rclr_5v, route_gnd = chosen

    # 7. Commit deletions, move C7, route traces, fix reference, refill zones
    for trk in stubs:
        board.Remove(trk)
    print(f"[OK] Removed {len(stubs)} dead-end stub track(s)")

    if dangling_via is not None:
        board.Remove(dangling_via)
        print(f"[OK] Removed dangling +5V_ANA via at ({DANGLING_VIA_MM[0]:.2f}, {DANGLING_VIA_MM[1]:.2f})")
    else:
        print("[WARN] Dangling via not found at expected coordinates")

    set_orientation_deg(c7, deg)
    c7.SetPosition(pcbnew.VECTOR2I(cx, cy))
    set_pad_zone_full(c7_p2)
    print(
        f"[OK] Moved C7 -> ({mm(cx):.2f}, {mm(cy):.2f}) @ {deg} deg: "
        f"U2.7->C7.1 = {loop_mm:.2f} mm, body_clr = {body_clr:.2f} mm, foreign_clr = {pad_clr:.2f} mm"
    )
    print(
        f"     C7 body X=[{mm(c7_body[0]):.2f}..{mm(c7_body[2]):.2f}] vs "
        f"U2 body X=[{mm(u2_body[0]):.2f}..{mm(u2_body[2]):.2f}]"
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
        print("[INFO] C7.2 connects to GND via solid F.Cu copper zone fill")

    place_ref_cleanly(board, fps, "C7")

    print("[INFO] Refilling all copper zones...")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()