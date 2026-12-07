import copy
import glob
import math
import os
import re
import shutil
import uuid
import pcbnew

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PCB_PATH = os.path.join(PROJECT_DIR, "SITMV.kicad_pcb")
TARGETS = ["C21", "C22"]


class Quoted(str):
    """Represents a quoted S-expression string literal verbatim."""
    pass


def quote(s: str) -> Quoted:
    escaped = s.replace("\\", "\\\\").replace('"', '\\"')
    return Quoted(f'"{escaped}"')


def unquote(tok) -> str:
    s = str(tok)
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return s


def tokenize(text: str):
    tokens = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c in "()":
            tokens.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            tokens.append(Quoted(text[i:j]))
            i = j
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def parse_sexpr(text: str):
    tokens = tokenize(text)
    stack = [[]]
    for tok in tokens:
        if tok == "(":
            lst = []
            stack[-1].append(lst)
            stack.append(lst)
        elif tok == ")":
            stack.pop()
        else:
            stack[-1].append(tok)
    return stack[0][0]


def sexpr_to_str(node, indent=1) -> str:
    if not isinstance(node, list):
        return str(node)
    if not node:
        return "()"
    has_sublist = any(isinstance(x, list) for x in node)
    if not has_sublist or len(node) <= 4 and all(
        not isinstance(x, list) or len(x) <= 3 for x in node
    ):
        return "(" + " ".join(sexpr_to_str(x, indent) for x in node) + ")"
    pad = "\t" * indent
    parts = [sexpr_to_str(node[0], indent)]
    for x in node[1:]:
        if isinstance(x, list):
            parts.append("\n" + pad + sexpr_to_str(x, indent + 1))
        else:
            parts.append(" " + sexpr_to_str(x, indent))
    return "(" + "".join(parts) + "\n" + ("\t" * (indent - 1)) + ")"


def top_level_spans(text: str):
    """Return list of (start, end, head_token) for direct children of (kicad_sch ...)."""
    spans = []
    i, n = 0, len(text)
    depth = 0
    start = None
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\" and i + 1 < n:
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == 2:
                start = i
        elif c == ")":
            if depth == 2 and start is not None:
                block = text[start : i + 1]
                m = re.match(r"\(\s*([^\s()]+)", block)
                head = m.group(1) if m else ""
                spans.append((start, i + 1, head))
                start = None
            depth -= 1
        i += 1
    return spans


def get_child(node, key):
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == key:
            return item
    return None


def get_property(sym, prop_name):
    for item in sym[1:]:
        if (
            isinstance(item, list)
            and len(item) >= 3
            and item[0] == "property"
            and unquote(item[1]) == prop_name
        ):
            return item
    return None


def find_pins_in_lib_symbol(lib_syms_node, lib_id: str):
    """Return dict {pin_num: (px, py, pin_name)} from (lib_symbols ...)."""
    by_name = {}
    for item in lib_syms_node[1:]:
        if isinstance(item, list) and len(item) >= 2 and item[0] == "symbol":
            by_name[unquote(item[1])] = item

    def collect(sym_node, pins):
        if sym_node is None:
            return
        ext = get_child(sym_node, "extends")
        if ext and len(ext) >= 2:
            parent_name = unquote(ext[1])
            collect(by_name.get(parent_name), pins)
        for child in sym_node[1:]:
            if not isinstance(child, list) or not child:
                continue
            if child[0] == "symbol":
                collect(child, pins)
            elif child[0] == "pin":
                at = get_child(child, "at")
                num = get_child(child, "number")
                nam = get_child(child, "name")
                if at and num and len(at) >= 3 and len(num) >= 2:
                    px, py = float(at[1]), float(at[2])
                    pnum = unquote(num[1])
                    pname = unquote(nam[1]) if (nam and len(nam) >= 2) else ""
                    pins[pnum] = (px, py, pname)

    pins = {}
    collect(by_name.get(lib_id), pins)
    return pins


def find_power_symbol_for_net(lib_syms_node, net_name: str):
    """Return (lib_id, pin_num, (px, py)) if a (power) symbol in lib_symbols matches net_name."""
    for item in lib_syms_node[1:]:
        if not (isinstance(item, list) and len(item) >= 2 and item[0] == "symbol"):
            continue
        if get_child(item, "power") is None:
            continue
        lid = unquote(item[1])
        pins = find_pins_in_lib_symbol(lib_syms_node, lid)
        for pnum, (px, py, pname) in pins.items():
            if pname == net_name:
                return lid, pnum, (px, py)
    return None


def update_instances_ref(node, new_ref: str):
    if not isinstance(node, list):
        return
    if node and node[0] == "reference" and len(node) >= 2:
        node[1] = quote(new_ref)
        return
    for child in node[1:]:
        if isinstance(child, list):
            update_instances_ref(child, new_ref)


def find_max_pwr_num(project_dir: str) -> int:
    max_n = 900
    for sch in glob.glob(os.path.join(project_dir, "*.kicad_sch")):
        with open(sch, "r", encoding="utf-8") as f:
            for m in re.finditer(r"#PWR(\d+)", f.read()):
                max_n = max(max_n, int(m.group(1)))
    return max_n


def find_clear_origin(sch_text: str, spans):
    xs, ys = [], []
    for s, e, head in spans:
        if head in ("lib_symbols", "title_block", "sheet_instances", "embedded_fonts", "paper"):
            continue
        chunk = sch_text[s:e]
        for m in re.finditer(r"\((?:at|xy)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", chunk):
            xs.append(float(m.group(1)))
            ys.append(float(m.group(2)))
    if not xs:
        return 101.6, 101.6
    min_x = math.ceil((min(xs) + 12.7) / 2.54) * 2.54
    max_y = math.ceil((max(ys) + 17.78) / 2.54) * 2.54
    return min_x, max_y


def build_power_symbol(lib_id: str, net_name: str, pwr_ref: str, pin_num: str,
                       sx: float, sy: float, instances_template):
    inst = copy.deepcopy(instances_template)
    update_instances_ref(inst, pwr_ref)
    sym_uuid = str(uuid.uuid4())
    pin_uuid = str(uuid.uuid4())
    node = [
        "symbol",
        ["lib_id", quote(lib_id)],
        ["at", f"{sx:.2f}", f"{sy:.2f}", "0"],
        ["unit", "1"],
        ["exclude_from_sim", "no"],
        ["in_bom", "yes"],
        ["on_board", "yes"],
        ["dnp", "no"],
        ["uuid", quote(sym_uuid)],
        [
            "property", quote("Reference"), quote(pwr_ref),
            ["at", f"{sx:.2f}", f"{sy + 2.54:.2f}", "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]], ["hide", "yes"]],
        ],
        [
            "property", quote("Value"), quote(net_name),
            ["at", f"{sx:.2f}", f"{sy - 2.54:.2f}", "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]]],
        ],
        [
            "property", quote("Footprint"), quote(""),
            ["at", f"{sx:.2f}", f"{sy:.2f}", "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]], ["hide", "yes"]],
        ],
        [
            "property", quote("Datasheet"), quote(""),
            ["at", f"{sx:.2f}", f"{sy:.2f}", "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]], ["hide", "yes"]],
        ],
        ["pin", quote(pin_num), ["uuid", quote(pin_uuid)]],
        inst,
    ]
    return sexpr_to_str(node, indent=2)


def build_global_label(net_name: str, x: float, y: float):
    node = [
        "global_label",
        quote(net_name),
        ["shape", "input"],
        ["at", f"{x:.2f}", f"{y:.2f}", "0"],
        ["fields_autoplaced", "yes"],
        ["effects", ["font", ["size", "1.27", "1.27"]], ["justify", "left"]],
        ["uuid", quote(str(uuid.uuid4()))],
    ]
    return sexpr_to_str(node, indent=2)


def build_wire(x1: float, y1: float, x2: float, y2: float):
    node = [
        "wire",
        ["pts", ["xy", f"{x1:.2f}", f"{y1:.2f}"], ["xy", f"{x2:.2f}", f"{y2:.2f}"]],
        ["stroke", ["width", "0"], ["type", "default"]],
        ["uuid", quote(str(uuid.uuid4()))],
    ]
    return sexpr_to_str(node, indent=2)


def main():
    board = pcbnew.LoadBoard(PCB_PATH)

    # 1. Inspect target footprints on PCB
    target_fps = {}
    for ref in TARGETS:
        fp = board.FindFootprintByReference(ref)
        if fp is None:
            raise RuntimeError(f"Footprint {ref} not found in {PCB_PATH}")
        pad_nets = {p.GetNumber(): p.GetNetname() for p in fp.Pads()}
        target_fps[ref] = (fp, fp.GetValue(), fp.GetFPIDAsString(), pad_nets)
        print(f"PCB {ref}: Value={fp.GetValue()}, FP={fp.GetFPIDAsString()}, Pads={pad_nets}")

    # 2. Pick a linked template capacitor (prefer C19, C20, else any linked C*)
    tpl_fp = None
    for cand in ["C19", "C20"]:
        fp = board.FindFootprintByReference(cand)
        if fp and fp.GetPath().AsString().strip("/"):
            tpl_fp = fp
            break
    if tpl_fp is None:
        for fp in board.GetFootprints():
            if fp.GetReference().startswith("C") and fp.GetReference() not in TARGETS:
                if fp.GetPath().AsString().strip("/"):
                    tpl_fp = fp
                    break
    if tpl_fp is None:
        raise RuntimeError("Could not find any linked capacitor footprint to use as template.")

    tpl_path = tpl_fp.GetPath().AsString()
    parts = [p for p in tpl_path.split("/") if p]
    tpl_sym_uuid = parts[-1]
    path_prefix = ("/" + "/".join(parts[:-1])) if len(parts) > 1 else ""
    print(f"Using template {tpl_fp.GetReference()} -> path={tpl_path}")

    # 3. Locate the .kicad_sch file containing tpl_sym_uuid
    sch_files = sorted(glob.glob(os.path.join(PROJECT_DIR, "*.kicad_sch")))
    target_sch = None
    sch_text = None
    spans = None
    tpl_sym_node = None
    lib_syms_node = None

    for sf in sch_files:
        with open(sf, "r", encoding="utf-8") as f:
            txt = f.read()
        if tpl_sym_uuid not in txt:
            continue
        sp = top_level_spans(txt)
        for s, e, head in sp:
            if head == "symbol" and tpl_sym_uuid in txt[s:e]:
                node = parse_sexpr(txt[s:e])
                u = get_child(node, "uuid")
                if u and unquote(u[1]) == tpl_sym_uuid:
                    target_sch = sf
                    sch_text = txt
                    spans = sp
                    tpl_sym_node = node
                    break
        if target_sch:
            for s, e, head in sp:
                if head == "lib_symbols":
                    lib_syms_node = parse_sexpr(txt[s:e])
                    break
            break

    if not target_sch or tpl_sym_node is None:
        raise RuntimeError(f"Could not find symbol UUID {tpl_sym_uuid} in any .kicad_sch file.")
    print(f"Target schematic: {target_sch}")

    # Check if C21/C22 already exist in this schematic
    existing_uuids = {}
    for s, e, head in spans:
        if head == "symbol":
            node = parse_sexpr(sch_text[s:e])
            ref_prop = get_property(node, "Reference")
            u = get_child(node, "uuid")
            if ref_prop and u:
                rname = unquote(ref_prop[2])
                if rname in TARGETS:
                    existing_uuids[rname] = unquote(u[1])

    # 4. Read pin geometry from lib_symbols
    lib_id = unquote(get_child(tpl_sym_node, "lib_id")[1])
    pin_map = find_pins_in_lib_symbol(lib_syms_node, lib_id)
    if "1" not in pin_map or "2" not in pin_map:
        pin_map = {"1": (0.0, 3.81, ""), "2": (0.0, -3.81, "")}
    print(f"Template lib_id={lib_id}, pins={pin_map}")

    instances_template = get_child(tpl_sym_node, "instances")
    if instances_template is None:
        raise RuntimeError("Template symbol has no (instances ...) block.")

    base_x, base_y = find_clear_origin(sch_text, spans)
    pwr_counter = find_max_pwr_num(PROJECT_DIR) + 1

    new_blocks = []
    assigned_uuids = {}

    for idx, ref in enumerate(TARGETS):
        if ref in existing_uuids:
            print(f"{ref} already exists in schematic (uuid={existing_uuids[ref]}); linking only.")
            assigned_uuids[ref] = existing_uuids[ref]
            continue

        fp, fp_val, fp_id, pad_nets = target_fps[ref]
        sx = base_x + idx * 50.8
        sy = base_y

        sym = copy.deepcopy(tpl_sym_node)
        new_uuid = str(uuid.uuid4())
        assigned_uuids[ref] = new_uuid

        # Remove any (mirror ...) so orientation is clean angle=0
        sym[:] = [x for x in sym if not (isinstance(x, list) and x and x[0] == "mirror")]

        # Update position, symbol UUID, and pin UUIDs
        for child in sym[1:]:
            if not isinstance(child, list) or not child:
                continue
            if child[0] == "at":
                child[:] = ["at", f"{sx:.2f}", f"{sy:.2f}", "0"]
            elif child[0] == "uuid":
                child[1] = quote(new_uuid)
            elif child[0] == "pin":
                pu = get_child(child, "uuid")
                if pu:
                    pu[1] = quote(str(uuid.uuid4()))

        # Update properties to match PCB exactly
        p_ref = get_property(sym, "Reference")
        if p_ref:
            p_ref[2] = quote(ref)
            at = get_child(p_ref, "at")
            if at:
                at[:] = ["at", f"{sx + 2.54:.2f}", f"{sy - 1.27:.2f}", "0"]

        p_val = get_property(sym, "Value")
        if p_val:
            p_val[2] = quote(fp_val)
            at = get_child(p_val, "at")
            if at:
                at[:] = ["at", f"{sx + 2.54:.2f}", f"{sy + 1.27:.2f}", "0"]

        p_fp = get_property(sym, "Footprint")
        if p_fp:
            p_fp[2] = quote(fp_id)
            at = get_child(p_fp, "at")
            if at:
                at[:] = ["at", f"{sx:.2f}", f"{sy:.2f}", "0"]

        inst = get_child(sym, "instances")
        if inst:
            update_instances_ref(inst, ref)

        new_blocks.append("\t" + sexpr_to_str(sym, indent=2))

        # Wire each pin to its exact PCB net (power symbol if present in lib_symbols, else global_label)
        for pnum in ("1", "2"):
            net_name = pad_nets.get(pnum, "")
            if not net_name:
                continue
            px, py, _ = pin_map[pnum]
            # KiCad lib_symbols Y-up -> schematic sheet Y-down
            pin_x = sx + px
            pin_y = sy - py
            dx, dy = px, -py
            mag = math.hypot(dx, dy) or 1.0
            wx = round((pin_x + (dx / mag) * 2.54) / 0.01) * 0.01
            wy = round((pin_y + (dy / mag) * 2.54) / 0.01) * 0.01

            new_blocks.append("\t" + build_wire(pin_x, pin_y, wx, wy))

            pwr_info = find_power_symbol_for_net(lib_syms_node, net_name)
            if pwr_info:
                pwr_lid, pwr_pnum, (ppx, ppy) = pwr_info
                pwr_ref = f"#PWR{pwr_counter:04d}"
                pwr_counter += 1
                new_blocks.append(
                    "\t"
                    + build_power_symbol(
                        pwr_lid,
                        net_name,
                        pwr_ref,
                        pwr_pnum,
                        wx - ppx,
                        wy + ppy,
                        instances_template,
                    )
                )
                print(f"  {ref} pin {pnum} -> power symbol {pwr_lid} ({net_name}) at ({wx:.2f}, {wy:.2f})")
            else:
                new_blocks.append("\t" + build_global_label(net_name, wx, wy))
                print(f"  {ref} pin {pnum} -> global_label '{net_name}' at ({wx:.2f}, {wy:.2f})")

    # 5. Backup & write updated schematic
    if new_blocks:
        sch_bak = target_sch + ".bak_sync"
        shutil.copy2(target_sch, sch_bak)
        insert_pos = sch_text.rfind(")")
        for s, e, head in spans:
            if head in ("sheet_instances", "embedded_fonts"):
                insert_pos = s
                break
        updated_sch = (
            sch_text[:insert_pos].rstrip()
            + "\n\n"
            + "\n\n".join(new_blocks)
            + "\n\n\t"
            + sch_text[insert_pos:].lstrip()
        )
        with open(target_sch, "w", encoding="utf-8") as f:
            f.write(updated_sch)
        print(f"Saved schematic: {target_sch} (backup: {sch_bak})")

    # 6. Backup & link UUID paths in PCB
    pcb_bak = PCB_PATH + ".bak_sync"
    shutil.copy2(PCB_PATH, pcb_bak)

    for ref in TARGETS:
        fp = target_fps[ref][0]
        new_path = f"{path_prefix}/{assigned_uuids[ref]}"
        fp.SetPath(pcbnew.KIID_PATH(new_path))
        for fname in ("Sheetname", "Sheetfile"):
            try:
                tf = tpl_fp.GetFieldByName(fname)
                ff = fp.GetFieldByName(fname)
                if tf and ff:
                    ff.SetText(tf.GetText())
            except Exception:
                pass
        print(f"Linked PCB {ref} -> {new_path}")

    pcbnew.SaveBoard(PCB_PATH, board)
    print(f"Saved PCB: {PCB_PATH} (backup: {pcb_bak})")


if __name__ == "__main__":
    main()