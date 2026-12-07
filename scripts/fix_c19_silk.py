#!/usr/bin/env python3
"""Relocate C19 (and pull C21 closer) F.SilkS Reference text clear of all pads, vias, and silkscreen."""
import math
import pcbnew

PCB_PATH = "SITMV.kicad_pcb"
TARGETS = ["C19", "C21"]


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


def set_text_angle(txt, deg: float):
    if hasattr(txt, "SetTextAngleDegrees"):
        txt.SetTextAngleDegrees(float(deg))
    else:
        txt.SetTextAngle(pcbnew.EDA_ANGLE(float(deg), pcbnew.DEGREES_T))


def get_text_angle(txt) -> float:
    if hasattr(txt, "GetTextAngleDegrees"):
        return float(txt.GetTextAngleDegrees())
    return float(txt.GetTextAngle().AsDegrees())


def place_ref_cleanly(board: pcbnew.BOARD, fps: dict, target_ref: str):
    fp = fps[target_ref]
    ref_txt = fp.Reference()
    center = fp.GetPosition()
    orig_pos = ref_txt.GetPosition()
    orig_deg = get_text_angle(ref_txt)

    # Measure text bounding box relative to its anchor at 0 deg and 90 deg
    angle_rels = {}
    for deg in (0.0, 90.0):
        set_text_angle(ref_txt, deg)
        ref_txt.SetPosition(center)
        tb = box_tuple(ref_txt.GetBoundingBox())
        angle_rels[deg] = (tb[0] - center.x, tb[1] - center.y, tb[2] - center.x, tb[3] - center.y)
    set_text_angle(ref_txt, orig_deg)
    ref_txt.SetPosition(orig_pos)

    edge_bb = box_tuple(board.GetBoardEdgesBoundingBox())
    em = nm(0.80)
    safe_edge = (edge_bb[0] + em, edge_bb[1] + em, edge_bb[2] - em, edge_bb[3] - em)

    pad_boxes, silk_boxes, via_circles = [], [], []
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

    for item in board.GetTracks():
        if isinstance(item, pcbnew.PCB_VIA) and pt_dist_mm(item.GetPosition(), center) <= 12.0:
            via_circles.append((item.GetPosition(), get_width_nm(item) * 0.5))

    best = None
    for ix in range(-32, 33):
        for iy in range(-32, 33):
            cand = pcbnew.VECTOR2I(center.x + nm(ix * 0.25), center.y + nm(iy * 0.25))
            dist_mm = math.hypot(ix * 0.25, iy * 0.25)
            for deg, rel in angle_rels.items():
                cbox = (cand.x + rel[0], cand.y + rel[1], cand.x + rel[2], cand.y + rel[3])
                if cbox[0] < safe_edge[0] or cbox[1] < safe_edge[1] or cbox[2] > safe_edge[2] or cbox[3] > safe_edge[3]:
                    continue

                min_pad = min((box_box_dist_nm(cbox, pb) for pb in pad_boxes), default=1e12)
                if min_pad < nm(0.45):
                    continue

                min_via = min((box_pt_dist_nm(cbox, vp.x, vp.y) - vr for vp, vr in via_circles), default=1e12)
                if min_via < nm(0.35):
                    continue

                min_silk = min((box_box_dist_nm(cbox, sb) for sb in silk_boxes), default=1e12)
                if min_silk < nm(0.35):
                    continue

                min_clr_mm = mm(int(min(min_pad, min_via, min_silk)))
                score = (dist_mm + (0.15 if deg != 0.0 else 0.0), -min_clr_mm)
                if best is None or score < best[0]:
                    best = (score, cand, deg, dist_mm, min_clr_mm)

    if best is None:
        raise RuntimeError(f"No clear silkscreen spot found for {target_ref}.")

    _, cand, deg, dist_mm, min_clr_mm = best
    set_text_angle(ref_txt, deg)
    ref_txt.SetPosition(cand)
    print(
        f"[OK] Moved {target_ref} Reference -> ({mm(cand.x):.2f}, {mm(cand.y):.2f}) "
        f"@ {deg:.0f} deg (dist_from_part = {dist_mm:.2f} mm, min_clr = {min_clr_mm:.2f} mm)"
    )


def main():
    board = pcbnew.LoadBoard(PCB_PATH)
    fps = {fp.GetReference().strip(): fp for fp in board.GetFootprints()}

    for ref in TARGETS:
        place_ref_cleanly(board, fps, ref)

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"[DONE] Saved {PCB_PATH}")


if __name__ == "__main__":
    main()