#!/usr/bin/env python3
"""Shows functions for mapping: map/functions.csv row (name, phases, notes) and the Ghidra
decompile from recomp/decomp/main.c without declarations and blank lines.

  python scripts/map-show.py 0x1587f0 FUN_00140a00 ...    (-n N: at most N body lines)
  python scripts/map-show.py --native B004 ...            (all functions of native ids)
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import re
import struct
import sys

ROOT = _FFX_ROOT + r""
DUMP = f"{ROOT}/recomp/decomp/main.c"
DECL = re.compile(r"^\s+(undefined\d*|int|uint|long|ulong|short|ushort|char|byte|bool|float|double|code|"
                  r"undefined\d* \*|int \*|uint \*|char \*|byte \*|ushort \*|short \*|float \*|code \*)[\s\*]*"
                  r"[A-Za-z_][A-Za-z0-9_]*( \[\d+\])?;\s*$")


def load_elf():
    elf = open(f"{ROOT}/extracted/SLUS_203.12", "rb").read()
    phoff, = struct.unpack_from("<I", elf, 0x1c)
    phnum, = struct.unpack_from("<H", elf, 0x2c)
    segs = []
    for i in range(phnum):
        t, off, va, pa, fs, ms = struct.unpack_from("<6I", elf, phoff + i * 32)
        if t == 1:
            segs.append((va, off, fs))
    return elf, segs


def elf_string(elf, segs, a):
    """printable string of 4+ chars at guest address a, else None"""
    for va, off, fs in segs:
        if va <= a < va + fs:
            raw = elf[off + a - va:off + a - va + 120].split(b"\0")[0]
            if len(raw) >= 4 and all(32 <= c < 127 or c in (9, 10, 13) for c in raw):
                return raw.decode("latin1").replace("\n", "\\n")
    return None


def annotate(line, names, elf, segs):
    """FUN_ names -> curated names; raw string addresses -> the string"""
    line = re.sub(r"FUN_00([0-9a-f]{6})", lambda m: names.get(int(m.group(1), 16)) or m.group(0), line)

    def lit(m):
        v = int(m.group(0), 16)
        if 0x2f0000 <= v < 0x700000:
            st = elf_string(elf, segs, v)
            if st is not None:
                return f'{m.group(0)}/*"{st[:60]}"*/'
        return m.group(0)
    return re.sub(r"0x[0-9a-f]{5,6}\b", lit, line)


def load_index():
    index = {}
    with open(DUMP, "rb") as f:
        pos = 0
        for line in f:
            if line.startswith(b"== "):
                parts = line.split()
                index[int(parts[3], 16)] = pos
            pos += len(line)
    return index


def body(addr, index, limit):
    out = []
    with open(DUMP, "rb") as f:
        f.seek(index[addr])
        first = True
        for raw in f:
            line = raw.decode("utf-8", errors="replace").rstrip("\n")
            if line.startswith("== ") and not first:
                break
            first = False
            if not line.strip() or "WARNING" in line or DECL.match(line):
                continue
            out.append(line)
            if len(out) >= limit:
                out.append("    ...")
                break
    return out


def main():
    args = sys.argv[1:]
    limit = 400
    if args[:1] == ["-n"]:
        limit = int(args[1])
        args = args[2:]
    rows = {int(r["address"], 16): r for r in csv.DictReader(open(f"{ROOT}/map/functions.csv", encoding="utf-8"))}
    addrs = []
    if args[:1] == ["--native"]:
        want = {a.lower().removeprefix("0x").zfill(4) for a in args[1:]}
        for r in csv.DictReader(open(f"{ROOT}/map/event-native.csv")):
            if r["id"][2:] in want:
                addrs.append((int(r["function"], 16), f"native {r['id']} {r['role']}"))
    else:
        for a in args:
            a = a.removeprefix("FUN_")
            addrs.append((int(a, 16), ""))
    index = load_index()
    names = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(f"{ROOT}/map/names.csv", encoding="utf-8"))
             if r["name"]}
    elf, segs = load_elf()
    for addr, why in addrs:
        r = rows.get(addr, {})
        print(f"##### 0x{addr:06x} {r.get('name', '')} {why} | phases {r.get('phases', '')} | callers {r.get('callers', '')}"
              f" callees {r.get('callees', '')}")
        if addr in index:
            print("\n".join(annotate(l, names, elf, segs) for l in body(addr, index, limit)))


if __name__ == "__main__":
    main()
