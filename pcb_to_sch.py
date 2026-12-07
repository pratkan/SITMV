import os, re, uuid, pcbnew

def esc(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"')

def nat_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', s)]

board = pcbnew.GetBoard()
pcb_path = board.GetFileName()
proj_dir = os.path.dirname(pcb_path)
proj_name = os.path.splitext(os.path.basename(pcb_path))[0]
sch_path = os.path.join(proj_dir, proj_name + ".kicad_sch")

root_uuid = str(uuid.uuid4())
lib_blocks, inst_blocks, wire_blocks, lbl_blocks, nc_blocks = [], [], [], [], []
sx, sy = 60.96, 30.48
fps = sorted(board.GetFootprints(), key=lambda f: nat_key(f.GetReference()))

for idx, fp in enumerate(fps):
    ref = fp.GetReference().strip() or f"REF{idx+1}"
    val = fp.GetValue().strip() or "~"
    fpid = fp.GetFPIDAsString() if hasattr(fp, "GetFPIDAsString") else fp.GetFPID().GetUniStringLibId()
    sym_name = f"Part_{idx+1}_{re.sub(r'[^A-Za-z0-9_]', '_', ref)}"
    prefix = re.sub(r'[0-9]+$', '', ref) or "U"
    pad_nets = {}
    for pad in fp.Pads():
        pnum = pad.GetNumber().strip()
        if not pnum:
            continue
        net = pad.GetNetname()
        if pnum not in pad_nets or (not pad_nets[pnum] and net):
            pad_nets[pnum] = net
    pins = sorted(pad_nets.items(), key=lambda kv: nat_key(kv[0]))
    n_left = (len(pins) + 1) // 2
    left_pins, right_pins = pins[:n_left], pins[n_left:]
    rows = max(1, n_left)
    bot_y = -rows * 2.54
    pin_defs = []
    for i, (pnum, _) in enumerate(left_pins):
        pin_defs.append(
            f'        (pin passive line (at -10.16 {-i * 2.54:.2f} 0) (length 2.54) '
            f'(name "{esc(pnum)}" (effects (font (size 1.27 1.27)))) '
            f'(number "{esc(pnum)}" (effects (font (size 1.27 1.27)))))'
        )
    for j, (pnum, _) in enumerate(right_pins):
        pin_defs.append(
            f'        (pin passive line (at 10.16 {-j * 2.54:.2f} 180) (length 2.54) '
            f'(name "{esc(pnum)}" (effects (font (size 1.27 1.27)))) '
            f'(number "{esc(pnum)}" (effects (font (size 1.27 1.27)))))'
        )
    lib_blocks.append(f'''    (symbol "Auto:{sym_name}" (in_bom yes) (on_board yes)
      (property "Reference" "{esc(prefix)}" (at 0 3.81 0) (effects (font (size 1.27 1.27))))
      (property "Value" "{esc(sym_name)}" (at 0 {bot_y - 1.27:.2f} 0) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "{sym_name}_0_1"
        (rectangle (start -7.62 2.54) (end 7.62 {bot_y:.2f})
          (stroke (width 0.254) (type default)) (fill (type background))))
      (symbol "{sym_name}_1_1"
{chr(10).join(pin_defs)}
      )
    )''')
    block_h = (rows + 5) * 2.54
    if sy + block_h > 550.0:
        sy = 30.48
        sx += 101.6
    pin_uuids = "\n".join(f'    (pin "{esc(pnum)}" (uuid "{uuid.uuid4()}"))' for pnum, _ in pins)
    inst_blocks.append(f'''  (symbol (lib_id "Auto:{sym_name}") (at {sx:.2f} {sy:.2f} 0) (unit 1)
    (in_bom yes) (on_board yes) (dnp no) (uuid "{uuid.uuid4()}")
    (property "Reference" "{esc(ref)}" (at {sx:.2f} {sy - 3.81:.2f} 0) (effects (font (size 1.27 1.27))))
    (property "Value" "{esc(val)}" (at {sx:.2f} {sy + rows * 2.54 + 2.54:.2f} 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "{esc(fpid)}" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "" (at {sx:.2f} {sy:.2f} 0) (effects (font (size 1.27 1.27)) hide))
{pin_uuids}
    (instances (project "{esc(proj_name)}" (path "/{root_uuid}" (reference "{esc(ref)}") (unit 1))))
  )''')
    def attach(px, py, side, net):
        if not net or net.startswith("unconnected-"):
            nc_blocks.append(f'  (no_connect (at {px:.2f} {py:.2f}) (uuid "{uuid.uuid4()}"))')
            return
        ex = px - 5.08 if side == "L" else px + 5.08
        wire_blocks.append(
            f'  (wire (pts (xy {px:.2f} {py:.2f}) (xy {ex:.2f} {py:.2f})) '
            f'(stroke (width 0) (type default)) (uuid "{uuid.uuid4()}"))'
        )
        just = "right" if side == "L" else "left"
        if net.startswith("/"):
            lbl_blocks.append(
                f'  (label "{esc(net[1:])}" (at {ex:.2f} {py:.2f} 0) '
                f'(effects (font (size 1.27 1.27)) (justify {just} bottom)) (uuid "{uuid.uuid4()}"))'
            )
        else:
            ang = 180 if side == "L" else 0
            lbl_blocks.append(
                f'  (global_label "{esc(net)}" (shape bidirectional) (at {ex:.2f} {py:.2f} {ang}) '
                f'(effects (font (size 1.27 1.27)) (justify {just})) (uuid "{uuid.uuid4()}"))'
            )
    for i, (_, net) in enumerate(left_pins):
        attach(sx - 10.16, sy + i * 2.54, "L", net)
    for j, (_, net) in enumerate(right_pins):
        attach(sx + 10.16, sy + j * 2.54, "R", net)
    sy += block_h

content = f'''(kicad_sch (version 20230121) (generator "pcb_to_sch_auto")
  (uuid "{root_uuid}")
  (paper "A1")
  (lib_symbols
{chr(10).join(lib_blocks)}
  )
{chr(10).join(inst_blocks)}
{chr(10).join(wire_blocks)}
{chr(10).join(lbl_blocks)}
{chr(10).join(nc_blocks)}
  (sheet_instances (path "/" (page "1")))
)
'''
with open(sch_path, "w", encoding="utf-8") as f:
    f.write(content)
print(f"DONE: Wrote {len(fps)} symbols to {sch_path}")