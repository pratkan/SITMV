import os, pcbnew

board = pcbnew.GetBoard()
pretty_dir = os.path.join(os.path.dirname(board.GetFileName()), "SITMV_Local.pretty")
os.makedirs(pretty_dir, exist_ok=True)

io = pcbnew.PCB_IO_KICAD_SEXPR()
for fp in board.GetFootprints():
    name = str(fp.GetFPID().GetLibItemName())
    io.FootprintSave(pretty_dir, fp)
    print(f"Saved {name}.kicad_mod")

print(f"\nDone! {len(board.GetFootprints())} footprints saved to {pretty_dir}")