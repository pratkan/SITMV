#!/usr/bin/env python3
"""Clone two local decoupling caps for U8.8 and U9.8 (+5V_IN), place clear of all bodies, and route."""
import math
import re
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
TEMPLATE_CAP_REF = "C7"
TARGETS = [
    ("U8", "8", "+5V_IN"),
    ("U9", "8", "+5V_IN"),
]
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


def set_via_width_nm(via: pcbnew.PCB_VIA, width_nm: int):
    try:
        via.SetWidth(pcbnew.F_Cu, int(width_nm))
    except TypeError:
        via.SetWidth(int(width_nm))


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
    dx = -fp.GetPosition().x if rel_to_origin else 0
    dy = -fp.GetPosition().y if rel_to_origin else 0
    boxes = [box_tuple(p.GetBoundingBox(), dx, dy) for p in fp.Pads()]
    body_layers = {pcbnew.F_CrtYd, pcbnew.F_Fab, pcbnew.F_SilkS}
    for g in fp.GraphicalItems():
        if g.GetLayer() in body_layers:
            boxes.append(box_tuple(g.GetBoundingBox(), dx, dy))
    return union_boxes(boxes) if boxes else box_tuple(fp.GetBoundingBox(False, False), dx, dy)


def next_cap_ref(board: pcbnew.BOARD) -> str:
    max_num = 0
    for fp in board.GetFootprints():
        m = re.match(r"^C(\d+)$", fp.GetReference().strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"C{max_num + 1}"


def has_existing_decoupling(board: pcbnew.BOARD, anchor: pcbnew.VECTOR2I, pwr_net: str) -> tuple:
    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        if not ref.startswith("C"):
            continue
        nets = {p.GetNetname() for p in fp.Pads()}
        if pwr_net in nets and "GND" in nets:
            for p in fp.Pads():
                if p.GetNetname() == pwr_net:
                    d = pt_dist_mm(p.GetPosition(), anchor)
                    if d <= MAX_LOOP_MM:
                        return ref, d
    return None, None


def clone_capacitor(board: pcbnew.BOARD, template_fp, new_ref: str, pwr_net_name: str):
    dup = template_fp.Duplicate()
    if hasattr(pcbnew, "Cast_to_FOOTPRINT"):
        dup = pcbnew.Cast_to_FOOTPRINT(dup)
    try:
        dup.SetPath(pcbnew.KIID_PATH())
    except Exception:
        pass
    dup.SetReference(new_ref)

    pwr_net = board.FindNet(pwr_net_name)
    gnd_net = board.FindNet("GND")
    if pwr_net is None or gnd_net is None:
        raise RuntimeError(f"Net not found: {pwr_net_name} or GND")

    # Map template GND pad -> GND, other pad -> pwr_net_name
    tmpl_gnd_num = next(p.GetNumber().strip() for p in template_fp.Pads() if p.GetNetname() == "GND")
    pwr_pad, gnd_pad = None, None
    for p in dup.Pads():
        if p.GetNumber().strip() == tmpl_gnd_num:
            p.SetNet(gnd_net)
            gnd_pad = p
        else:
            p.SetNet(pwr_net)
            pwr_pad = p

    board.Add(dup)
    return dup, pwr_pad, gnd_pad


def get_pin_breakouts(ic_body, pad):
    """Return candidate breakout points ordered with the IC's outward edge first."""
    pb = box_tuple(pad.GetBoundingBox())
    pos = pad.GetPosition()
    off = nm(0.45)
    edges = [
        (abs(pb[0] - ic_body[0]), pcbnew.VECTOR2I(pb[0] - off, pos.y)),  # left
        (abs(ic_body[2] - pb[2]), pcbnew.VECTOR2I(pb[2] + off, pos.y)),  # right
        (abs(pb[1] - ic_body[1]), pcbnew.VECTOR2I(pos.x, pb[1] - off)),  # top
        (abs(ic_body[3] - pb[3]), pcbnew.VECTOR2I(pos.x, pb[3] + off)),  # bottom
    ]
    edges.sort(key=lambda x: x[0])
    return [pt for _, pt in edges] + [pos]


def seg_clr_mm(p1, p2, hw_nm, foreign_pads, foreign_vias, foreign_tracks) -> float:
    d = 1e12
    for pb in foreign_pads:
        d = min(d, box_seg_dist_nm(pb, p1.x, p1.y, p2.x, p2.y) - hw_nm)
    for vpos, vrad in foreign_vias:
        d = min(d, pt_seg_dist_nm(vpos.x, vpos.y, p1.x, p1.y, p2.x, p2.y) - vrad - hw_nm)
    for ts, te, thw in foreign_tracks:
        d = min(d, seg_seg_dist_nm(p1.x, p1.y, p2.x, p2.y, ts.x, ts.y, te.x, te.y) - thw - hw_nm)
    return mm(int(d))


def route_on_fcu(src, dst, width_nm, foreign_pads, foreign_vias, foreign_tracks, min_clr_mm=0.22):
    hw_nm = width_nm * 0.5
    clr = seg_clr_mm(src, dst, hw_nm, foreign_pads, foreign_vias, foreign_tracks)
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
        c1 = seg_clr_mm(src, k, hw_nm, foreign_pads, foreign_vias, foreign_tracks)
        if c1 < min_clr_mm:
            continue
        c2 = seg_clr_mm(k, dst, hw_nm, foreign_pads, foreign_vias, foreign_tracks)
        if c2 < min_clr_mm:
            continue
        length = pt_dist_mm(src, k) + pt_dist_mm(k, dst)
        score = (length, -min(c1, c2))
        if best is None or score < best[0]:
            best = (score, [src, k, dst], min(c1, c2))

    return (best[1], best[2]) if best else (None, -1.0)


def route_from_pin(pin_pos, breakouts, dst, width_nm, foreign_pads, foreign_vias, foreign_tracks, min_clr_mm=0.22):
    hw_nm = width_nm * 0.5
    best = None
    for bo in breakouts:
        if bo != pin_pos:
            c0 = seg_clr_mm(pin_pos, bo, hw_nm, foreign_pads, foreign_vias, foreign_tracks)
            if c0 < min_clr_mm:
                continue
        else:
            c0 = 1e9
        pts, clr = route_on_fcu(bo, dst, width_nm, foreign_pads, foreign_vias, foreign_tracks, min_clr_mm)
        if pts is None:
            continue
        full_pts = ([pin_pos] + pts) if bo != pin_pos else pts
        length = sum(pt_dist_mm(a, b) for a, b in zip(full_pts[:-1], full_pts[1:]))
        eff_clr = min(c0, clr)
        score = (length, -eff_clr)
        if best is None or score < best[0]:
            best = (score, full_pts, eff_clr)
    return (best[1], best[2]) if best else (None, -1.0)


def has_non_fcu_gnd_zone(board: pcbnew.BOARD) -> bool:
    for z in board.Zones():
        if z.GetNetname() != "GND":
            continue
        for lyr in (pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu):
            if z.IsOnLayer(lyr):
                return True
    return False


def get_gnd_via_specs(board: pcbnew.BOARD):
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA) and item.GetNetname() == "GND":
            return get_width_nm(item), int(item.GetDrillValue())
    return nm(0.60), nm(0.30)


def place_gnd_via_near_pad(board: pcbnew.BOARD, fps: dict, cap_ref: str, gnd_pad, trace_w_nm: int, extra_fcu_tracks):
    """Find a multi-layer-clear spot near gnd_pad for a dedicated GND via and route it."""
    if not has_non_fcu_gnd_zone(board):
        return None, None

    via_w, via_drill = get_gnd_via_specs(board)
    via_r = via_w * 0.5
    center = gnd_pad.GetPosition()
    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    em = nm(0.80)
    safe_edge = (edge_bb[0] + em, edge_bb[1] + em, edge_bb[2] - em, edge_bb[3] - em)

    all_pads = []
    fcu_foreign_pads = []
    for r, fp in fps.items():
        if pt_dist_mm(fp.GetPosition(), center) > 10.0:
            continue
        for p in fp.Pads():
            pb = box_tuple(p.GetBoundingBox())
            all_pads.append((p.GetNetname(), pb))
            if (p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask)) and p.GetNetname() != "GND":
                fcu_foreign_pads.append(pb)

    all_vias = []
    fcu_foreign_vias = []
    all_tracks = []
    fcu_foreign_tracks = list(extra_fcu_tracks)
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            if pt_dist_mm(item.GetPosition(), center) <= 10.0:
                vr = get_width_nm(item) * 0.5
                all_vias.append((item.GetNetname(), item.GetPosition(), vr))
                if item.GetNetname() != "GND":
                    fcu_foreign_vias.append((item.GetPosition(), vr))
        else:
            if min(pt_dist_mm(item.GetStart(), center), pt_dist_mm(item.GetEnd(), center)) <= 10.0:
                thw = get_width_nm(item) * 0.5
                all_tracks.append((item.GetNetname(), item.GetStart(), item.GetEnd(), thw))
                if item.GetLayer() == pcbnew.F_Cu and item.GetNetname() != "GND":
                    fcu_foreign_tracks.append((item.GetStart(), item.GetEnd(), thw))

    best = None
    for ix in range(-10, 11):
        for iy in range(-10, 11):
            vx = center.x + nm(ix * 0.20)
            vy = center.y + nm(iy * 0.20)
            vpt = pcbnew.VECTOR2I(vx, vy)
            dist_mm = pt_dist_mm(center, vpt)
            if dist_mm < 0.65 or dist_mm > 2.00:
                continue
            if vx - via_r < safe_edge[0] or vy - via_r < safe_edge[1] or vx + via_r > safe_edge[2] or vy + via_r > safe_edge[3]:
                continue

            ok = True
            min_clr = 1e12
            for pnet, pb in all_pads:
                d = box_pt_dist_nm(pb, vx, vy) - via_r
                req = nm(0.32) if pnet != "GND" else nm(0.28)
                if d < req:
                    ok = False
                    break
                min_clr = min(min_clr, d)
            if not ok:
                continue

            for vnet, vp, vr in all_vias:
                d = math.hypot(vx - vp.x, vy - vp.y) - via_r - vr
                if d < nm(0.35):
                    ok = False
                    break
                min_clr = min(min_clr, d)
            if not ok:
                continue

            for tnet, ts, te, thw in all_tracks:
                if tnet != "GND":
                    d = pt_seg_dist_nm(vx, vy, ts.x, ts.y, te.x, te.y) - via_r - thw
                    if d < nm(0.30):
                        ok = False
                        break
                    min_clr = min(min_clr, d)
            if not ok:
                continue

            rpts, rclr = route_on_fcu(center, vpt, trace_w_nm, fcu_foreign_pads, fcu_foreign_vias, fcu_foreign_tracks, 0.22)
            if rpts is None:
                continue
            score = (dist_mm, -min(mm(int(min_clr)), rclr))
            if best is None or score < best[0]:
                best = (score, vpt, rpts, via_w, via_drill)

    if best is None:
        return None, None

    _, vpt, rpts, via_w, via_drill = best
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(vpt)
    set_via_width_nm(via, via_w)
    via.SetDrill(via_drill)
    via.SetViaType(pcbnew.VIATYPE_THROUGH)
    via.SetNetCode(gnd_pad.GetNetCode())
    board.Add(via)
    return vpt, rpts


def place_ref_cleanly(board: pcbnew.BOARD, fps: dict, target_ref: str):
    fp = fps[target_ref]
    ref_txt = fp.Reference()
    ref_txt.SetPosition(fp.GetPosition())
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
    for ix in range(-32, 33):
        for iy in range(-32, 33):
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
    print(f"[OK] Placed {target_ref} Reference -> ({mm(best[1].x):.2f}, {mm(best[1].y):.2f})")


def add_tracks(board: pcbnew.BOARD, pts, net_code: int, width_nm: int):
    segs = 0
    for a, b in zip(pts[:-1], pts[1:]):
        if a == b:
            continue
        t = pcbnew.PCB_TRACK(board)
        t.SetLayer(pcbnew.F_Cu)
        t.SetNetCode(net_code)
        t.SetWidth(width_nm)
        t.SetStart(a)
        t.SetEnd(b)
        board.Add(t)
        segs += 1
    return segs


def add_decoupling_for_ic(board: pcbnew.BOARD, ic_ref: str, pin_num: str, pwr_net: str):
    fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}
    ic = fps[ic_ref]
    if ic.GetLayer() != pcbnew.F_Cu:
        raise RuntimeError(f"{ic_ref} is not on F.Cu; update script for B.Cu placement.")

    ic_pwr_pad = next(p for p in ic.Pads() if p.GetNumber().strip() == pin_num)
    if ic_pwr_pad.GetNetname() != pwr_net:
        raise RuntimeError(f"{ic_ref}.{pin_num} net is {ic_pwr_pad.GetNetname()}, expected {pwr_net}")
    anchor = ic_pwr_pad.GetPosition()

    existing_ref, existing_dist = has_existing_decoupling(board, anchor, pwr_net)
    if existing_ref is not None:
        print(f"[SKIP] {ic_ref}.{pin_num} already has {existing_ref} at {existing_dist:.2f} mm")
        return

    template_fp = fps[TEMPLATE_CAP_REF]
    new_ref = next_cap_ref(board)
    cap, cap_pwr, cap_gnd = clone_capacitor(board, template_fp, new_ref, pwr_net)
    fps[new_ref] = cap

    # Measure pad + body geometry across 4 rotations
    orig_pos = cap.GetPosition()
    orig_deg = get_orientation_deg(cap)
    orient_geom = {}
    for deg in (0, 90, 180, 270):
        set_orientation_deg(cap, deg)
        pos = cap.GetPosition()
        p1_off = (cap_pwr.GetPosition().x - pos.x, cap_pwr.GetPosition().y - pos.y)
        p2_off = (cap_gnd.GetPosition().x - pos.x, cap_gnd.GetPosition().y - pos.y)
        p1_rel = box_tuple(cap_pwr.GetBoundingBox(), -pos.x, -pos.y)
        p2_rel = box_tuple(cap_gnd.GetBoundingBox(), -pos.x, -pos.y)
        body_rel = footprint_body_box(cap, rel_to_origin=True)
        orient_geom[deg] = (p1_off, p2_off, p1_rel, p2_rel, body_rel)
    set_orientation_deg(cap, orig_deg)
    cap.SetPosition(orig_pos)

    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    em = nm(0.80)
    safe_edge = (edge_bb[0] + em, edge_bb[1] + em, edge_bb[2] - em, edge_bb[3] - em)

    other_pads, other_bodies = [], []
    ic_body = footprint_body_box(ic, rel_to_origin=False)
    ic_gnd_pads = [p for p in ic.Pads() if p.GetNetname() == "GND"]

    for r, fp in fps.items():
        if r == new_ref or pt_dist_mm(fp.GetPosition(), anchor) > 18.0:
            continue
        if fp.GetLayer() == pcbnew.F_Cu:
            other_bodies.append((r, footprint_body_box(fp, rel_to_origin=False)))
        for p in fp.Pads():
            if p.IsOnLayer(pcbnew.F_Cu) or p.IsOnLayer(pcbnew.F_Mask):
                other_pads.append((p.GetNetname(), box_tuple(p.GetBoundingBox())))

    vias, tracks_fcu = [], []
    gnd_vias_nearby = []
    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA):
            d = pt_dist_mm(item.GetPosition(), anchor)
            if d <= 12.0:
                vr = get_width_nm(item) * 0.5
                vias.append((item.GetNetname(), item.GetPosition(), vr))
                if item.GetNetname() == "GND" and d <= 6.0:
                    gnd_vias_nearby.append(item.GetPosition())
        elif item.GetLayer() == pcbnew.F_Cu:
            if min(pt_dist_mm(item.GetStart(), anchor), pt_dist_mm(item.GetEnd(), anchor)) <= 12.0:
                tracks_fcu.append((item.GetNetname(), item.GetStart(), item.GetEnd(), get_width_nm(item) * 0.5))

    # Search full 360-degree grid around anchor
    candidates = []
    for ix in range(-22, 23):
        cx = anchor.x + nm(ix * 0.20)
        for iy in range(-22, 23):
            cy = anchor.y + nm(iy * 0.20)
            for deg, (p1_off, p2_off, p1_rel, p2_rel, body_rel) in orient_geom.items():
                p1_pt = pcbnew.VECTOR2I(cx + p1_off[0], cy + p1_off[1])
                loop_mm = pt_dist_mm(p1_pt, anchor)
                if loop_mm > MAX_LOOP_MM:
                    continue

                c_body = (cx + body_rel[0], cy + body_rel[1], cx + body_rel[2], cy + body_rel[3])
                if c_body[0] < safe_edge[0] or c_body[1] < safe_edge[1] or c_body[2] > safe_edge[2] or c_body[3] > safe_edge[3]:
                    continue

                min_body = min((box_box_dist_nm(c_body, ob) for _, ob in other_bodies), default=1e12)
                if min_body < nm(0.40):
                    continue

                b1 = (cx + p1_rel[0], cy + p1_rel[1], cx + p1_rel[2], cy + p1_rel[3])
                b2 = (cx + p2_rel[0], cy + p2_rel[1], cx + p2_rel[2], cy + p2_rel[3])

                min_foreign = 1e12
                for pnet, pbox in ((pwr_net, b1), ("GND", b2)):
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
                gnd_ref_dist = min(
                    [pt_dist_mm(p2_pt, gp.GetPosition()) for gp in ic_gnd_pads]
                    + [pt_dist_mm(p2_pt, gv) for gv in gnd_vias_nearby]
                    + [3.0]
                )
                candidates.append(
                    (loop_mm + 0.15 * gnd_ref_dist, loop_mm, mm(int(min_body)), mm(int(min_foreign)), cx, cy, deg, p1_pt, p2_pt, b1, b2, c_body)
                )

    if not candidates:
        board.Remove(cap)
        raise RuntimeError(f"No body-clear placement found for {new_ref} within {MAX_LOOP_MM} mm of {ic_ref}.{pin_num}.")

    candidates.sort(key=lambda x: x[0])
    breakouts = get_pin_breakouts(ic_body, ic_pwr_pad)
    trace_w_nm = nm(0.20)

    chosen = None
    for cand in candidates[:120]:
        _, loop_mm, body_clr, pad_clr, cx, cy, deg, p1_pt, p2_pt, b1, b2, c_body = cand
        fpads_pwr = [obox for onet, obox in other_pads if onet != pwr_net] + [b2]
        fvias_pwr = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != pwr_net]
        ftrks_pwr = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != pwr_net]

        route_pwr, rclr_pwr = route_from_pin(anchor, breakouts, p1_pt, trace_w_nm, fpads_pwr, fvias_pwr, ftrks_pwr, 0.22)
        if route_pwr is None:
            continue
        chosen = (cand, route_pwr, rclr_pwr)
        break

    if chosen is None:
        board.Remove(cap)
        raise RuntimeError(f"Found body-clear spots for {new_ref} near {ic_ref}.{pin_num}, but none had a clear F.Cu route.")

    (_, loop_mm, body_clr, pad_clr, cx, cy, deg, p1_pt, p2_pt, b1, b2, c_body), route_pwr, rclr_pwr = chosen

    # Commit placement + power trace
    set_orientation_deg(cap, deg)
    cap.SetPosition(pcbnew.VECTOR2I(cx, cy))
    set_pad_zone_full(cap_gnd)
    segs_pwr = add_tracks(board, route_pwr, cap_pwr.GetNetCode(), trace_w_nm)

    print(
        f"[OK] Added {new_ref} ({cap.GetValue()}) for {ic_ref}.{pin_num} -> ({mm(cx):.2f}, {mm(cy):.2f}) @ {deg} deg: "
        f"loop = {loop_mm:.2f} mm, body_clr = {body_clr:.2f} mm, foreign_clr = {pad_clr:.2f} mm"
    )
    print(f"     Routed {pwr_net} {ic_ref}.{pin_num} -> {new_ref}.{cap_pwr.GetNumber()} in {segs_pwr} seg(s) (min_clr = {rclr_pwr:.2f} mm)")

    # Route GND: try IC GND pad -> nearest existing GND via -> dedicated new GND via -> F.Cu zone fill
    fpads_gnd = [obox for onet, obox in other_pads if onet != "GND"] + [b1]
    fvias_gnd = [(vpos, vrad) for vnet, vpos, vrad in vias if vnet != "GND"]
    ftrks_gnd = [(ts, te, thw) for tnet, ts, te, thw in tracks_fcu if tnet != "GND"]
    pwr_segs_as_obs = [(a, b, trace_w_nm * 0.5) for a, b in zip(route_pwr[:-1], route_pwr[1:])]
    ftrks_gnd.extend(pwr_segs_as_obs)

    gnd_done = False
    for gp in sorted(ic_gnd_pads, key=lambda p: pt_dist_mm(p.GetPosition(), p2_pt)):
        g_bo = get_pin_breakouts(ic_body, gp)
        rpts, _ = route_from_pin(gp.GetPosition(), g_bo, p2_pt, trace_w_nm, fpads_gnd, fvias_gnd, ftrks_gnd, 0.22)
        if rpts is not None:
            segs = add_tracks(board, rpts, cap_gnd.GetNetCode(), trace_w_nm)
            print(f"     Routed direct GND {ic_ref}.{gp.GetNumber()} -> {new_ref}.{cap_gnd.GetNumber()} in {segs} seg(s)")
            gnd_done = True
            break

    if not gnd_done:
        for gv in sorted(gnd_vias_nearby, key=lambda v: pt_dist_mm(v, p2_pt)):
            if pt_dist_mm(gv, p2_pt) > 3.5:
                continue
            rpts, _ = route_on_fcu(p2_pt, gv, trace_w_nm, fpads_gnd, fvias_gnd, ftrks_gnd, 0.22)
            if rpts is not None:
                segs = add_tracks(board, rpts, cap_gnd.GetNetCode(), trace_w_nm)
                print(f"     Routed GND {new_ref}.{cap_gnd.GetNumber()} -> existing GND via ({mm(gv.x):.2f}, {mm(gv.y):.2f}) in {segs} seg(s)")
                gnd_done = True
                break

    if not gnd_done:
        vpt, rpts = place_gnd_via_near_pad(board, fps, new_ref, cap_gnd, trace_w_nm, pwr_segs_as_obs)
        if vpt is not None:
            segs = add_tracks(board, rpts, cap_gnd.GetNetCode(), trace_w_nm)
            print(f"     Placed local GND via at ({mm(vpt.x):.2f}, {mm(vpt.y):.2f}) and routed in {segs} seg(s)")
            gnd_done = True

    if not gnd_done:
        print(f"     [INFO] {new_ref}.{cap_gnd.GetNumber()} relies on solid F.Cu GND copper zone fill")

    place_ref_cleanly(board, fps, new_ref)


def main():
    board = pcbnew.LoadBoard(PCB_PATH)
    for ic_ref, pin_num, pwr_net in TARGETS:
        add_decoupling_for_ic(board, ic_ref, pin_num, pwr_net)

    print("[INFO] Refilling all copper zones...")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()