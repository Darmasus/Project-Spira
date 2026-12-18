#!/usr/bin/env python3
"""Step 1 of the code map: Sony SDK functions the recompiler already recognised.

PS2Recomp replaces a recognised SDK function's body with a call to the runtime's handler
(ps2_stubs::X / ps2_syscalls::X); such a function is X. Adds them to map/names.csv
(address,name,note,source,confidence) without touching rows a person or a later step
wrote. Rerun scripts/map-inventory.py afterwards.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import glob
import os
import re

ROOT = _FFX_ROOT + r""
RUNNER = f"{ROOT}/tools/PS2Recomp/ps2xRuntime/src/runner"
NAMES = f"{ROOT}/map/names.csv"
FIELDS = ["address", "name", "system", "note", "source", "confidence"]


def load():
    rows = {}
    if os.path.exists(NAMES):
        with open(NAMES, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows[int(r["address"], 16)] = r
    return rows


def save(rows):
    with open(NAMES, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for a in sorted(rows):
            r = dict(rows[a])
            r["address"] = f"0x{a:08x}"
            w.writerow({k: r.get(k, "") for k in FIELDS})


def main():
    rows = load()
    added = 0
    for path in glob.glob(f"{RUNNER}/FUN_*.cpp"):
        text = open(path, encoding="utf-8", errors="replace").read()
        calls = re.findall(r"ps2_(?:stubs|syscalls)::(\w+)\(", text)
        if not calls:
            continue
        body = re.sub(r"#ifdef _DEBUG.*?#endif", "", text.split("{", 1)[1], flags=re.S)
        stmts = [l.strip() for l in body.splitlines() if l.strip() and l.strip() != "}"]
        pure = len(stmts) <= 3 and all(("ps2_stubs::" in l or "ps2_syscalls::" in l or
                                         l.startswith("ctx->pc") or l.startswith("return")) for l in stmts)
        if not pure:
            continue
        addr = int(re.search(r"_0x([0-9a-f]+)\.cpp$", path).group(1), 16)
        existing = rows.get(addr)
        if existing and existing.get("source") not in ("", "recompiler-sdk"):
            continue
        rows[addr] = {"name": calls[0], "note": "Sony SDK (body replaced by the runtime handler)",
                      "source": "recompiler-sdk", "confidence": "high"}
        added += 1
    # Library block: 0x2d6950 (sceGsResetGraph) to the end of .text is Sony's libraries and
    # the C library, linked in order. Every function there gets the library of the range
    # its recognised neighbours mark out (unnamed ones are that library's internals).
    funcs = sorted(int(r["address"], 16) for r in csv.DictReader(open(f"{ROOT}/map/functions.csv")))
    regions = 0
    for addr in funcs:
        lib = library_of(addr)
        if not lib:
            continue
        row = rows.setdefault(addr, {"name": "", "note": "", "source": "sdk-region", "confidence": "medium"})
        if not row.get("system"):
            row["system"] = lib
            regions += 1
    save(rows)
    print(f"{added} SDK functions recorded, {regions} given their library; names.csv has {len(rows)} rows")


# Address ranges of the linked libraries, from the recognised functions' order.
LIBRARY_RANGES = [
    (0x2d6950, 0x2d8780, "sdk:libgraph"),
    (0x2d8780, 0x2d9b80, "sdk:libdma"),
    (0x2d9b80, 0x2dad20, "sdk:libdev+libvu0"),
    (0x2dad20, 0x2dbf98, "sdk:libpad"),
    (0x2dbf98, 0x2dd778, "sdk:libmc"),
    (0x2dd778, 0x2e2488, "sdk:libcdvd"),
    (0x2e2488, 0x2e73d0, "libc:math+libgcc"),
    (0x2e73d0, 0x2f50a0, "libc:newlib"),
    (0x2f50a0, 0x2f58d0, "sdk:libkernl-syscalls"),
    (0x2f58d0, 0x2f6150, "sdk:libkernl-tty+deci2"),
    (0x2f6150, 0x2f7678, "sdk:libkernl-init+printf"),
    (0x2f7678, 0x2f9310, "sdk:libkernl-sif"),
    (0x2f9310, 0x2fc4c0, "sdk:libkernl-fileio"),
    (0x2fc4c0, 0x2fd560, "sdk:libkernl-loadfile"),
]


def library_of(addr):
    for lo, hi, name in LIBRARY_RANGES:
        if lo <= addr < hi:
            return name
    return None


if __name__ == "__main__":
    main()
