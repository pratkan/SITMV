import glob
import math
import os
import re
import pcbnew


def resolve_step_path(raw_path, board_dir=""):
    """Resolve KiCad 3D model path variables and prefer .step over .wrl for geometry parsing."""
    model_roots = [
        os.environ.get("KICAD9_3DMODEL_DIR", ""),
        os.environ.get("KICAD8_3DMODEL_DIR", ""),
        os.environ.get("KICAD7_3DMODEL_DIR", ""),
        r"C:\Program Files\KiCad\9.0\share\kicad\3dmodels",
        r"C:\Program Files\KiCad\8.0\share\kicad\3dmodels",
        "/usr/share/kicad/3dmodels",
        "/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels",
    ]
    model_root = next((d for d in model_roots if d and os.path.isdir(d)), "")

    p = raw_path
    for var in ("${KICAD9_3DMODEL_DIR}", "${KICAD8_3DMODEL_DIR}", "${KICAD7_3DMODEL_DIR}", "${KISYS3DMOD}"):
        if var in p and model_root:
            p = p.replace(var, model_root)
    if "${KIPRJMOD}" in p and board_dir:
        p = p.replace("${KIPRJMOD}", board_dir)
    p = os.path.expandvars(p)
    if not os.path.isabs(p) and board_dir:
        p = os.path.join(board_dir, p)

    # If footprint references a .wrl file, inspect the matching .step file if present
    base, ext = os.path.splitext(p)
    if ext.lower() == ".wrl":
        for cand in (base + ".step", base + ".stp", base + ".STEP"):
            if os.path.isfile(cand):
                return cand
    return p


def inspect_sma_step(step_path):
    """Extract leg direction, leg length, width, shoulder X, and PCB Z-slot from STEP vertices."""
    defaults = {
        "leg_dir": -1,
        "leg_len": 3.18,
        "flange_w": 6.35,
        "mid_y": 0.0,
        "shoulder_x": 0.0,
        "slot_z": 1.65,
        "slot_mid_z": 0.0,
        "from_step": False,
    }
    if not os.path.isfile(step_path) or not step_path.lower().endswith((".step", ".stp")):
        return defaults

    pts = []
    pattern = re.compile(
        r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*"
        r"([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)\s*\)"
    )
    with open(step_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = pattern.search(line)
            if m:
                pts.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))

    if not pts:
        return defaults

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)

    # Determine which side of X=0 holds the shorter PCB solder legs vs longer threaded barrel
    if abs(min_x) <= abs(max_x) and min_x < -0.5:
        leg_dir = -1
        leg_len = abs(min_x)
        leg_pts = [p for p in pts if p[0] < -0.3]
        shoulder_x = max(p[0] for p in leg_pts) if leg_pts else 0.0
    elif max_x > 0.5:
        leg_dir = 1
        leg_len = abs(max_x)
        leg_pts = [p for p in pts if p[0] > 0.3]
        shoulder_x = min(p[0] for p in leg_pts) if leg_pts else 0.0
    else:
        return defaults

    # Measure flange/outer-leg span in Y
    flange_w = max(ys) - min(ys)
    mid_y = (max(ys) + min(ys)) / 2.0

    # Measure vertical PCB slot gap between upper and lower solder legs
    upper_z = [p[2] for p in leg_pts if 0.15 < p[2] < 1.8]
    lower_z = [p[2] for p in leg_pts if -1.8 < p[2] < -0.15]
    if upper_z and lower_z:
        z_top_inner = min(upper_z)
        z_bot_inner = max(lower_z)
        slot_z = z_top_inner - z_bot_inner
        slot_mid_z = (z_top_inner + z_bot_inner) / 2.0
    else:
        slot_z = defaults["slot_z"]
        slot_mid_z = 0.0

    if slot_z < 0.4 or slot_z > 3.5:
        slot_z = defaults["slot_z"]
        slot_mid_z = 0.0

    return {
        "leg_dir": leg_dir,
        "leg_len": leg_len,
        "flange_w": flange_w,
        "mid_y": mid_y,
        "shoulder_x": shoulder_x,
        "slot_z": slot_z,
        "slot_mid_z": slot_mid_z,
        "from_step": True,
    }


def add_bcu_gnd_anchor_pads(fp, edge):
    """Create B.Cu SMD anchor pads matching the two outer F.Cu GND pads (keep center RF pin F.Cu-only)."""
    fcu_pads = [p for p in fp.Pads() if p.GetLayerSet().Contains(pcbnew.F_Cu)]
    if len(fcu_pads) < 3:
        return 0

    # Sort along the axis parallel to the PCB edge so [0] and [-1] are the outer GND legs
    if edge in ("LEFT", "RIGHT"):
        fcu_pads.sort(key=lambda p: p.GetPosition().y)
    else:
        fcu_pads.sort(key=lambda p: p.GetPosition().x)

    outer_gnd_pads = [fcu_pads[0], fcu_pads[-1]]
    existing_bcu = [p for p in fp.Pads() if p.GetLayerSet().Contains(pcbnew.B_Cu)]

    bcu_layers = pcbnew.LSET()
    bcu_layers.AddLayer(pcbnew.B_Cu)
    bcu_layers.AddLayer(pcbnew.B_Mask)
    bcu_layers.AddLayer(pcbnew.B_Paste)

    added = 0
    for gpad in outer_gnd_pads:
        pos = gpad.GetPosition()
        already_exists = any(
            abs(bp.GetPosition().x - pos.x) < pcbnew.FromMM(0.2)
            and abs(bp.GetPosition().y - pos.y) < pcbnew.FromMM(0.2)
            for bp in existing_bcu
        )
        if already_exists:
            continue

        bpad = pcbnew.PAD(fp)
        bpad.SetShape(gpad.GetShape())
        bpad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        bpad.SetPosition(pos)
        bpad.SetSize(gpad.GetSize())
        bpad.SetOrientation(gpad.GetOrientation())
        bpad.SetNumber(gpad.GetNumber())
        bpad.SetNet(gpad.GetNet())
        bpad.SetLayerSet(bcu_layers)
        try:
            if gpad.GetShape() == pcbnew.PAD_SHAPE_ROUNDRECT:
                bpad.SetRoundRectCornerRadius(gpad.GetRoundRectCornerRadius())
        except Exception:
            pass
        fp.Add(bpad)
        added += 1

    return added


def fix_sma_connectors(target_refs=("J1", "J3")):
    board = pcbnew.GetBoard()
    loaded_from_disk = False
    pcb_path = None

    if board is None:
        candidates = glob.glob("*.kicad_pcb") or glob.glob("**/*.kicad_pcb", recursive=True)
        if not candidates:
            raise FileNotFoundError(
                "No live PCB open and no .kicad_pcb found in current folder. "
                "Open SITMV.kicad_pcb in the PCB Editor and launch Tools -> Scripting Console there."
            )
        preferred = [c for c in candidates if os.path.basename(c).lower() == "sitmv.kicad_pcb"]
        pcb_path = os.path.abspath(preferred[0] if preferred else candidates[0])
        board = pcbnew.LoadBoard(pcb_path)
        loaded_from_disk = True
        print(f"[INFO] Loaded board from disk: {pcb_path}")
    else:
        pcb_path = board.GetFileName()

    board_dir = os.path.dirname(pcb_path) if pcb_path else os.getcwd()
    bbox = board.GetBoardEdgesBoundingBox()
    edge_coords = {
        "LEFT": bbox.GetX(),
        "RIGHT": bbox.GetRight(),
        "TOP": bbox.GetY(),
        "BOTTOM": bbox.GetBottom(),
    }
    board_thick_mm = pcbnew.ToMM(board.GetDesignSettings().GetBoardThickness())
    if board_thick_mm <= 0.1:
        board_thick_mm = 1.60

    fixed_count = 0
    for fp in board.GetFootprints():
        ref = fp.GetReference().strip()
        fp_name = str(fp.GetFPID().GetLibItemName()).upper()
        is_target = ref in target_refs or ("SMA" in fp_name and "EDGE" in fp_name)
        if not is_target:
            continue

        pads = list(fp.Pads())
        if not pads:
            print(f"[SKIP] {ref}: no pads found")
            continue

        # Bounding box of all pads in PCB coordinates (nm)
        pad_min_x = min(p.GetBoundingBox().GetX() for p in pads)
        pad_max_x = max(p.GetBoundingBox().GetRight() for p in pads)
        pad_min_y = min(p.GetBoundingBox().GetY() for p in pads)
        pad_max_y = max(p.GetBoundingBox().GetBottom() for p in pads)
        pad_mid_x = (pad_min_x + pad_max_x) / 2.0
        pad_mid_y = (pad_min_y + pad_max_y) / 2.0

        # Auto-detect closest Edge.Cuts border
        dists = {
            "LEFT": abs(pad_mid_x - edge_coords["LEFT"]),
            "RIGHT": abs(edge_coords["RIGHT"] - pad_mid_x),
            "TOP": abs(pad_mid_y - edge_coords["TOP"]),
            "BOTTOM": abs(edge_coords["BOTTOM"] - pad_mid_y),
        }
        edge = min(dists, key=dists.get)

        # 1. Ensure B.Cu mechanical GND anchor pads exist
        added_pads = add_bcu_gnd_anchor_pads(fp, edge)

        # 2. Align & scale 3D model flush to Edge.Cuts, F.Cu, and B.Cu
        models = fp.Models()
        if len(models) == 0:
            print(f"[WARN] {ref} ({edge}): added {added_pads} B.Cu pads, but no 3D model attached")
            continue

        m = models[0]
        step_file = resolve_step_path(m.m_Filename, board_dir)
        geom = inspect_sma_step(step_file)

        if edge == "LEFT":
            target_x, target_y = edge_coords["LEFT"], pad_mid_y
            designated_l = pcbnew.ToMM(pad_max_x - edge_coords["LEFT"])
            designated_w = pcbnew.ToMM(pad_max_y - pad_min_y)
            inward_world_deg = 0.0      # +X into board
        elif edge == "RIGHT":
            target_x, target_y = edge_coords["RIGHT"], pad_mid_y
            designated_l = pcbnew.ToMM(edge_coords["RIGHT"] - pad_min_x)
            designated_w = pcbnew.ToMM(pad_max_y - pad_min_y)
            inward_world_deg = 180.0    # -X into board
        elif edge == "TOP":
            target_x, target_y = pad_mid_x, edge_coords["TOP"]
            designated_l = pcbnew.ToMM(pad_max_y - edge_coords["TOP"])
            designated_w = pcbnew.ToMM(pad_max_x - pad_min_x)
            inward_world_deg = 270.0    # -Y in 3D (+Y in PCB) into board
        else:  # BOTTOM
            target_x, target_y = pad_mid_x, edge_coords["BOTTOM"]
            designated_l = pcbnew.ToMM(edge_coords["BOTTOM"] - pad_min_y)
            designated_w = pcbnew.ToMM(pad_max_x - pad_min_x)
            inward_world_deg = 90.0     # +Y in 3D (-Y in PCB) into board

        # Compute Z rotation so STEP legs point inward toward pads
        base_rot = 180.0 if geom["leg_dir"] == -1 else 0.0
        desired_world_rot = (inward_world_deg + base_rot) % 360.0
        fp_rot_deg = fp.GetOrientationDegrees()
        rot_z = round((desired_world_rot - fp_rot_deg) % 360.0, 2)

        # Compute exact scale: fit 96% of pad width, >=94% of pad length, clamp Z slot flush onto copper
        s_w = (designated_w * 0.96) / geom["flange_w"]
        s_l = max(s_w, (designated_l * 0.94) / geom["leg_len"])
        sx = round(max(0.5, min(2.0, s_l)), 3)
        sy = round(max(0.5, min(2.0, s_w)), 3)
        sz = round((board_thick_mm - 0.04) / geom["slot_z"], 3)

        # Transform PCB delta (target - fp_pos) into footprint-local 3D coordinates (+Y is UP in 3D)
        fp_pos = fp.GetPosition()
        dx_3d = pcbnew.ToMM(target_x - fp_pos.x)
        dy_3d = -pcbnew.ToMM(target_y - fp_pos.y)
        fp_rad = math.radians(fp_rot_deg)
        local_x = dx_3d * math.cos(fp_rad) + dy_3d * math.sin(fp_rad)
        local_y = -dx_3d * math.sin(fp_rad) + dy_3d * math.cos(fp_rad)

        # Compensate for any non-zero STEP shoulder/centerline offset after scaling & Z rotation
        rot_rad = math.radians(rot_z)
        sh_x = geom["shoulder_x"] * sx
        sh_y = geom["mid_y"] * sy
        rot_sh_x = sh_x * math.cos(rot_rad) - sh_y * math.sin(rot_rad)
        rot_sh_y = sh_x * math.sin(rot_rad) + sh_y * math.cos(rot_rad)

        ox = round(local_x - rot_sh_x, 3)
        oy = round(local_y - rot_sh_y, 3)
        oz = round(-(board_thick_mm / 2.0) - (geom["slot_mid_z"] * sz), 3)

        m.m_Scale = pcbnew.VECTOR3D(float(sx), float(sy), float(sz))
        m.m_Rotation = pcbnew.VECTOR3D(0.0, 0.0, float(rot_z))
        m.m_Offset = pcbnew.VECTOR3D(float(ox), float(oy), float(oz))

        src = "STEP" if geom["from_step"] else "FALLBACK"
        print(
            f"[OK] {ref} ({edge}, {src}): +{added_pads} B.Cu GND pads | "
            f"rotZ={rot_z} deg | scale=({sx}, {sy}, {sz}) | offset=({ox}, {oy}, {oz}) mm"
        )
        fixed_count += 1

    if hasattr(board, "BuildConnectivity"):
        board.BuildConnectivity()

    if loaded_from_disk:
        pcbnew.SaveBoard(pcb_path, board)
        print(f"\nUpdated {fixed_count} SMA connector(s) and saved to {pcb_path}. Reopen the board in PCB Editor.")
    else:
        pcbnew.Refresh()
        print(f"\nUpdated {fixed_count} SMA connector(s). Press Ctrl+S in PCB Editor, run DRC, then F5 in 3D Viewer.")


fix_sma_connectors()