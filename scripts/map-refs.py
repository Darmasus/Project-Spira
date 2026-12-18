#!/usr/bin/env python3
"""Code map: every reference to each main-program function, from the main program and from the
579 scene modules -> map/refs.csv.

The decompile's "callers:" lines only see direct calls inside the main program. This scan also
finds the other ways a function is reached:
  jal      calls (jal) from main code
  j        jumps (j) from outside the function (tail calls; or the function is part of another)
  br       branches from outside the function: the "function" is a label inside another one
           (Ghidra split it off)
  taken    its address built in code (lui + addiu/ori pair): stored as a callback
  data     its address as a word in the program's data (pointer tables, switch tables)
  fall     1 when the code before it does not end in a jump or return, so execution runs into it
  mjal, mtaken, mdata, modules: the same from the scene modules (disc folder 0x11, run at
           0x1B00000; decompressed from the ISO), and how many modules reference it at all
  mfiles   up to 6 module file numbers (index in folder 0x11) that reference it
Also writes map/edges.csv (from, to, kind): every main-program jal/j/br/taken edge by calling
function, which map-systems.py adds to the decompile's call graph (the decompile misses calls
in code Ghidra cut short).

A function with nothing in any column is never reached by the program as shipped (dead code),
unless it is reached through an address computed some other way (none seen so far).

  python -I scripts/map-refs.py [ram dump] [iso]     (after the Ghidra dump; before map-systems.py)
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, is_compressed, decompress  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
ELF = f"{ROOT}/extracted/SLUS_203.12"
FUNCS = f"{ROOT}/map/functions.csv"
OUT = f"{ROOT}/map/refs.csv"
EDGES = f"{ROOT}/map/edges.csv"
TEXT_BEGIN, TEXT_END = 0x100000, 0x2FD55C
MODULE_FOLDER, MODULE_BASE = 0x11, 0x1B00000
COLS = ["jal", "j", "br", "taken", "data", "fall", "mjal", "mtaken", "mdata", "modules", "mfiles"]


def sext16(v):
    return v - 0x10000 if v & 0x8000 else v


def is_branch(w):
    op = w >> 26
    if op in (4, 5, 6, 7, 0x14, 0x15, 0x16, 0x17):
        return True
    if op == 1 and ((w >> 16) & 0x1F) in (0, 1, 2, 3, 0x10, 0x11, 0x12, 0x13):
        return True
    return op in (0x11, 0x12) and ((w >> 21) & 0x1F) == 8  # bc1x / bc2x


def scan_code(words, base, starts, owner, count, side, edges=None):
    """jal/j/branch targets and lui+addiu/ori pairs in a run of code words at address base;
    main-program edges (calling function, target, kind) go to edges when given."""
    lui = {}  # register -> (high part, index)

    def edge(pc, t, kind):
        if edges is not None:
            edges.add((owner(pc), t, kind))
    for i, w in enumerate(words):
        pc = base + 4 * i
        op = w >> 26
        if op in (2, 3):
            t = ((pc + 4) & 0xF0000000) | ((w & 0x3FFFFFF) << 2)
            if t in starts and (side == "m" or op == 3 or owner(pc) != t):
                count[t][("m" if side == "m" else "") + ("jal" if op == 3 else "j")] += 1
                edge(pc, t, "jal" if op == 3 else "j")
        elif side == "" and is_branch(w):
            t = pc + 4 + 4 * sext16(w & 0xFFFF)
            if t in starts and owner(pc) != t:
                count[t]["br"] += 1
                edge(pc, t, "br")
        if op == 0x0F:
            lui[(w >> 16) & 0x1F] = (w & 0xFFFF, i)
        elif op in (9, 0x0D):
            rs = (w >> 21) & 0x1F
            if rs in lui and i - lui[rs][1] <= 24:
                lo = sext16(w & 0xFFFF) if op == 9 else (w & 0xFFFF)
                t = ((lui[rs][0] << 16) + lo) & 0xFFFFFFFF
                if t in starts:
                    count[t]["mtaken" if side == "m" else "taken"] += 1
                    edge(pc, t, "taken")
        if op in (2, 3) or (op == 0 and (w & 0x3F) in (8, 9)):
            lui = {k: v for k, v in lui.items() if i - v[1] <= 2}


def scan_data(words, count, starts, key):
    hits = set()
    for w in words:
        if w in starts:
            count[w][key] += 1
            hits.add(w)
    return hits


def main():
    ram = sys.argv[1] if len(sys.argv) > 1 else RAM
    iso = sys.argv[2] if len(sys.argv) > 2 else ISO
    rows = list(csv.DictReader(open(FUNCS, encoding="utf-8")))
    starts = sorted(int(r["address"], 16) for r in rows)
    start_set = set(starts)
    import bisect

    def owner(pc):
        i = bisect.bisect_right(starts, pc) - 1
        return starts[i] if i >= 0 else None

    count = collections.defaultdict(collections.Counter)
    edges = set()
    elf = open(ELF, "rb").read()
    phoff, phnum = struct.unpack_from("<I", elf, 0x1C)[0], struct.unpack_from("<H", elf, 0x2C)[0]
    text = {}
    for i in range(phnum):
        p_type, off, va, _, fs, _, _, _ = struct.unpack_from("<8I", elf, phoff + 32 * i)
        if p_type != 1:
            continue
        seg = elf[off:off + fs]
        lo, hi = max(va, TEXT_BEGIN), min(va + fs, TEXT_END)
        if hi > lo:
            n = (hi - lo) // 4
            words = struct.unpack_from(f"<{n}I", seg, lo - va)
            text = dict(zip(range(lo, hi, 4), words))
            scan_code(words, lo, start_set, owner, count, "", edges)
        # data: everything of the segment outside the code range
        for a, b in ((va, min(va + fs, TEXT_BEGIN)), (max(va, TEXT_END), va + fs)):
            if b > a:
                scan_data(struct.unpack_from(f"<{(b - a) // 4}I", seg, a - va), count, start_set, "data")

    # does the code before each function run into it?
    def ends(w):
        return (w >> 26) == 2 or ((w >> 26) == 0 and (w & 0x3F) in (8, 0xD, 0xC)) or w == 0x42000018
    for a in starts:
        p = a - 4
        while p in text and text[p] == 0 and a - p <= 16:
            p -= 4
        if p not in text:
            continue
        w1, w0 = text[p], text.get(p - 4, 0)
        if not (ends(w1) or ends(w0)):
            count[a]["fall"] = 1

    files = FileTable.from_iso(iso)
    first = files.folder_start(MODULE_FOLDER)
    mods = collections.defaultdict(set)
    nmods = 0
    for index in range(1024):
        raw = files.read(first + index)
        if raw is None:
            continue
        image = decompress(raw) if is_compressed(raw) else raw
        if len(image) < 0x20:
            continue
        head = struct.unpack_from("<I", image, 0)[0]
        if not MODULE_BASE <= head < MODULE_BASE + len(image):
            continue
        nmods += 1
        data_ptr = struct.unpack_from("<I", image, 0x1C)[0]
        limit = data_ptr - MODULE_BASE if MODULE_BASE < data_ptr < MODULE_BASE + len(image) else len(image)
        limit &= ~3
        code = struct.unpack_from(f"<{limit // 4}I", image, 0)
        before = {a: (c["mjal"], c["mtaken"]) for a, c in count.items()}
        scan_code(code, MODULE_BASE, start_set, owner, count, "m")
        for a, c in count.items():
            if (c["mjal"], c["mtaken"]) != before.get(a, (0, 0)):
                mods[a].add(index)
        rest = len(image) - limit
        for a in scan_data(struct.unpack_from(f"<{rest // 4}I", image, limit), count, start_set, "mdata"):
            mods[a].add(index)

    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["address"] + COLS)
        for a in starts:
            c = count.get(a, {})
            ms = sorted(mods.get(a, ()))
            w.writerow([f"0x{a:08x}"] + [c.get(k, 0) for k in COLS[:-2]] + [len(ms), " ".join(f"{m:x}" for m in ms[:6])])
    with open(EDGES, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["from", "to", "kind"])
        for a, t, kind in sorted(edges):
            w.writerow([f"0x{a:08x}", f"0x{t:08x}", kind])
    game = [a for a in starts if TEXT_BEGIN <= a < 0x2D6950]
    none = [a for a in game if not any(count.get(a, {}).get(k) for k in COLS[:-2])]
    print(f"{nmods} modules scanned; {sum(1 for a in starts if mods.get(a))} functions used by modules;"
          f" {len(none)} game functions with no reference at all -> {OUT}")


if __name__ == "__main__":
    main()
