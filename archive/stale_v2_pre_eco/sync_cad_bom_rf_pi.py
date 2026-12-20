#!/usr/bin/env python3
"""
Safely sync RF Pi-network BOM values (C4=5.6pF, L1=8.2nH, C5=5.6pF)
in SITMV.kicad_sch and SITMV.kicad_pcb using balanced S-expression scoping.
"""
import difflib
import re
import shutil
from pathlib import Path

ROOT = Path(".")
BACKUP_DIR = ROOT / "verification" / "backups"
TARGETS = {"C4": "5.6pF", "L1": "8.2nH", "C5": "5.6pF"}


def find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    in_str = False
    esc = False
    for i in range(open_idx, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i
    raise ValueError(f"Unbalanced parenthesis starting at offset {open_idx}")


def update_kicad_file(path: Path, block_tag: str) -> None:
    if not path.is_file():
        print(f"SKIP (missing): {path}")
        return

    original = path.read_text(encoding="utf-8")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / f"{path.name}.bak"
    shutil.copy2(path, backup_path)

    token = f"({block_tag}"
    out_chunks = []
    pos = 0
    updated_refs = {}
    extra_props = {}

    while True:
        idx = original.find(token, pos)
        if idx == -1:
            out_chunks.append(original[pos:])
            break

        # Ensure exact keyword boundary (whitespace after tag)
        after = original[idx + len(token) : idx + len(token) + 1]
        if after not in (" ", "\t", "\r", "\n"):
            out_chunks.append(original[pos : idx + len(token)])
            pos = idx + len(token)
            continue

        end_idx = find_matching_paren(original, idx)
        block = original[idx : end_idx + 1]

        ref_m = re.search(
            r'\((?:property\s+"Reference"|fp_text\s+reference)\s+"?(C4|L1|C5)"?(?=[\s)])',
            block,
        )
        if ref_m:
            ref = ref_m.group(1)
            target_val = TARGETS[ref]

            # Record all properties on this component to catch stale MPN/LCSC fields
            props = dict(re.findall(r'\(property\s+"([^"]+)"\s+"([^"]*)"', block))
            extra_props[ref] = props

            # Replace Value property (KiCad 7/8/9) or fp_text value (KiCad 6/7)
            new_block, n = re.subn(
                r'(\(property\s+"Value"\s+")[^"]*(")',
                rf'\g<1>{target_val}\g<2>',
                block,
                count=1,
            )
            if n == 0:
                new_block, n = re.subn(
                    r'(\(fp_text\s+value\s+"?)[^"\s)]+("?)',
                    rf'\g<1>{target_val}\g<2>',
                    block,
                    count=1,
                )
            if n == 0:
                raise RuntimeError(f"Found {ref} in {path.name} but could not locate Value field.")

            updated_refs[ref] = (props.get("Value", "?"), target_val)
            out_chunks.append(original[pos:idx])
            out_chunks.append(new_block)
            pos = end_idx + 1
        else:
            # Advance past just the opening token so nested blocks (e.g. lib_symbols) are still scanned
            out_chunks.append(original[pos : idx + len(token)])
            pos = idx + len(token)

    updated = "".join(out_chunks)
    if updated.count("(") != original.count("(") or updated.count(")") != original.count(")"):
        raise RuntimeError(f"Aborting write to {path.name}: parenthesis count mismatch.")

    path.write_text(updated, encoding="utf-8")
    print(f"\n=== UPDATED {path.name} (backup: {backup_path}) ===")
    for ref in ("C4", "L1", "C5"):
        if ref in updated_refs:
            old_v, new_v = updated_refs[ref]
            print(f"  {ref}: {old_v} -> {new_v}")
            # Flag any MPN/LCSC/Part fields that may still reference old BOM values
            for k, v in extra_props[ref].items():
                if k not in ("Reference", "Value", "Datasheet") and v:
                    print(f"      [{k}] = {v}")
        else:
            print(f"  {ref}: WARNING - not found")

    diff = list(
        difflib.unified_diff(
            original.splitlines(),
            updated.splitlines(),
            fromfile=f"{path.name} (before)",
            tofile=f"{path.name} (after)",
            n=1,
            lineterm="",
        )
    )
    print(f"  Diff lines changed: {sum(1 for l in diff if l.startswith(('+', '-')) and not l.startswith(('+++', '---')))}")
    for line in diff[:30]:
        print("   ", line)


if __name__ == "__main__":
    update_kicad_file(ROOT / "SITMV.kicad_sch", "symbol")
    update_kicad_file(ROOT / "SITMV.kicad_pcb", "footprint")