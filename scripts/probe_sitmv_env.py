import ctypes
import json
import os
import sys
import pcbnew

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PCB_PATH = os.path.join(PROJECT_DIR, "SITMV.kicad_pcb")
BASELINE_JSON = os.path.join(PROJECT_DIR, "verification", "baseline_extract.json")
NGSPICE_DLL = r"C:\Program Files\KiCad\9.0\bin\ngspice.dll"


def check_packages():
    print("=== 1. PYTHON ENVIRONMENT ===")
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    for pkg in ("numpy", "scipy", "matplotlib", "pandas"):
        try:
            m = __import__(pkg)
            print(f"  [OK] {pkg:12s} {getattr(m, '__version__', '')}")
        except ImportError:
            print(f"  [--] {pkg:12s} NOT INSTALLED")


def probe_ngspice():
    print("\n=== 2. NGSPICE.DLL HEADLESS SOLVER PROBE ===")
    if not os.path.exists(NGSPICE_DLL):
        print(f"  [FAIL] Missing {NGSPICE_DLL}")
        return
    try:
        ng = ctypes.CDLL(NGSPICE_DLL)
        SENDCHAR = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        SENDSTAT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
        EXITCB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
        BGCB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)

        captured = []

        @SENDCHAR
        def on_char(msg, ident, user):
            if msg:
                captured.append(msg.decode("utf-8", errors="replace"))
            return 0

        @SENDSTAT
        def on_stat(msg, ident, user):
            return 0

        @EXITCB
        def on_exit(status, imm, quitexit, ident, user):
            return status

        @BGCB
        def on_bg(running, ident, user):
            return 0

        ng.ngSpice_Init.argtypes = [SENDCHAR, SENDSTAT, EXITCB, ctypes.c_void_p, ctypes.c_void_p, BGCB, ctypes.c_void_p]
        ng.ngSpice_Init.restype = ctypes.c_int
        ng.ngSpice_Command.argtypes = [ctypes.c_char_p]
        ng.ngSpice_Command.restype = ctypes.c_int
        ng.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
        ng.ngSpice_Circ.restype = ctypes.c_int

        rc = ng.ngSpice_Init(on_char, on_stat, on_exit, None, None, on_bg, None)
        if rc != 0:
            print(f"  [FAIL] ngSpice_Init returned {rc}")
            return

        # Sanity voltage divider: 5V -> 1k -> out -> 1k -> GND (expect 2.500V)
        deck = [
            b"SITMV ngspice probe",
            b"V1 in 0 DC 5",
            b"R1 in out 1k",
            b"R2 out 0 1k",
            b".end",
            None,
        ]
        arr = (ctypes.c_char_p * len(deck))(*deck)
        ng.ngSpice_Circ(arr)
        ng.ngSpice_Command(b"op")
        ng.ngSpice_Command(b"print v(out)")
        ng.ngSpice_Command(b"destroy all")

        v_lines = [ln for ln in captured if "v(out)" in ln.lower() or "ngspice" in ln.lower()]
        print("  [OK] ngspice.dll loaded and executed DC operating point:")
        for ln in v_lines[:5]:
            print(f"       {ln.strip()}")
    except Exception as e:
        print(f"  [FAIL] Exception probing ngspice.dll: {e}")


def dump_topology():
    print("\n=== 3. STACKUP & ZONES ===")
    board = pcbnew.LoadBoard(PCB_PATH)
    try:
        ds = board.GetDesignSettings()
        st = ds.GetStackupDescriptor()
        for layer in st.GetList():
            t_mm = pcbnew.ToMM(layer.GetThickness())
            er = layer.GetEpsilonR()
            print(f"  {layer.GetTypeName():18s} | {layer.GetName():14s} | t={t_mm:.4f} mm | Er={er:.2f}")
    except Exception as e:
        print(f"  Stackup readout unavailable ({e})")

    with open(BASELINE_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    print("\n  Copper Zones:")
    for z in data.get("zones", []):
        print(f"    Layer={z['layer']:8s} | Net={z['net']:15s} | Filled={z['is_filled']}")

    print("\n=== 4. ALL NON-IC COMPONENTS (PASSIVES, CONNECTORS, XTALS) ===")
    for c in data["components"]:
        if c["ref"].startswith("U"):
            continue
        pad_str = ", ".join(f"{k}:{v}" for k, v in sorted(c["pads"].items()) if v)
        print(f"  {c['ref']:5s} | {c['value']:16s} | {c['footprint']:32s} | {pad_str}")


if __name__ == "__main__":
    check_packages()
    probe_ngspice()
    dump_topology()