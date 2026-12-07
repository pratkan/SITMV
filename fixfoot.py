#!/usr/bin/env python3
"""
fixfoot.py — Assign clean Library:Footprint IDs to inline KiCad footprints,
export them to SITMV_Local.pretty, and register the library in fp-lib-table.

Works both:
  1. Standalone (KiCad Command Prompt):  python fixfoot.py SITMV.kicad_pcb
  2. Inside KiCad PCB Scripting Console: exec(open(r"path\to\fixfoot.py").read())
"""

import os
import re
import shutil
import sys
from datetime import datetime

import pcbnew

LIB_NAME = "SITMV_Local"


def sanitize_name(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "PART").strip()).strip("_")
    return cleaned or "PART"


def ensure_fp_lib_table(project_dir: str, lib_name: str) -> None:
    table_path = os.path.join(project_dir, "fp-lib-table")
    uri = f"${{KIPRJMOD}}/{lib_name}.pretty"
    entry = f'  (lib (name "{lib_name}")(type "KiCad")(uri "{uri}")(options "")(descr "Local exported footprints"))\n'

    if os.path.exists(table_path):
        with open(table_path, "r", encoding="utf-8") as f:
            content = f.read()
        if f'(name "{lib_name}")' in content:
            print(f"[OK] fp-lib-table already contains '{lib_name}'.")
            return
        idx = content.rfind(")")
        if idx != -1:
            new_content = content[:idx] + entry + content[idx:]
            with open(table_path, "w", encoding="utf-8") as f:
                f.write(new_content)
            print(f"[OK] Added '{lib_name}' to existing fp-lib-table.")
            return

    with open(table_path, "w", encoding="utf-8") as f:
        f.write("(fp_lib_table\n  (version 7)\n" + entry + ")\n")
    print(f"[OK] Created fp-lib-table with '{lib_name}'.")


def fix_footprints(pcb_path: str | None = None) -> None:
    in_gui = False
    board = None

    if pcb_path:
        pcb_path = os.path.abspath(pcb_path)
        if not os.path.isfile(pcb_path):
            raise FileNotFoundError(f"PCB file not found: {pcb_path}")
        board = pcbnew.LoadBoard(pcb_path)
    else:
        board = pcbnew.GetBoard()
        if board is None:
            raise RuntimeError(
                "No board loaded. Run from KiCad PCB Scripting Console or pass a .kicad_pcb path."
            )
        pcb_path = board.GetFileName()
        in_gui = True

    project_dir = os.path.dirname(os.path.abspath(pcb_path))
    pretty_dir = os.path.join(project_dir, f"{LIB_NAME}.pretty")
    os.makedirs(pretty_dir, exist_ok=True)

    # 1. Timestamped backup before touching anything
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{pcb_path}.bak_{stamp}"
    shutil.copy2(pcb_path, backup_path)
    print(f"[OK] Backup saved: {backup_path}")

    # 2. Prepare KiCad footprint exporter
    plugin = None
    try:
        plugin = pcbnew.IO_MGR.PluginFind(pcbnew.IO_MGR.KICAD_SEXP)
    except Exception as exc:
        print(f"[WARN] Could not initialize footprint exporter ({exc}); FPIDs will still be assigned.")

    # 3. Assign unique FPIDs and export .kicad_mod files
    used_names: set[str] = set()
    updated = 0
    exported = 0

    for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
        ref = fp.GetReference().strip() or f"FP{updated + 1}"
        val = fp.GetValue().strip() or "PART"
        base_name = f"{sanitize_name(ref)}_{sanitize_name(val)}"

        fp_name = base_name
        suffix = 2
        while fp_name in used_names:
            fp_name = f"{base_name}_{suffix}"
            suffix += 1
        used_names.add(fp_name)

        fp.SetFPID(pcbnew.LIB_ID(LIB_NAME, fp_name))
        updated += 1
        print(f"  {ref:8s} -> {LIB_NAME}:{fp_name}")

        if plugin is not None:
            try:
                plugin.FootprintSave(pretty_dir, fp)
                exported += 1
            except Exception as exc:
                print(f"  [WARN] Failed to export {fp_name}.kicad_mod: {exc}")

    # 4. Register SITMV_Local.pretty in fp-lib-table
    ensure_fp_lib_table(project_dir, LIB_NAME)

    # 5. Save or refresh
    if in_gui:
        pcbnew.Refresh()
        print(
            f"\n[DONE] Updated {updated} footprints ({exported} exported to {LIB_NAME}.pretty).\n"
            "Press Ctrl+S in the PCB Editor, then run Tools -> Update Schematic from PCB (Footprints only)."
        )
    else:
        pcbnew.SaveBoard(pcb_path, board)
        print(
            f"\n[DONE] Saved {pcb_path} with {updated} footprints ({exported} exported to {LIB_NAME}.pretty).\n"
            "Reopen the project in KiCad, then run Tools -> Update Schematic from PCB (Footprints only)."
        )


if __name__ == "__main__":
    arg_path = sys.argv[1] if len(sys.argv) > 1 else None
    fix_footprints(arg_path)