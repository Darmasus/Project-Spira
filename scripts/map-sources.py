#!/usr/bin/env python3
"""Debug strings and original source files of the main program's functions.

The decompile passes string constants as raw addresses (FUN_00120108(0x558420, ...)), so the
inventory's string count misses them. This reads, for every function, the strings it passes to
any call (only text-like data in the ELF: format strings, messages, file names), and writes
  map/strings.csv  address,string            (every such string per function)
  map/sources.csv  address,file,how          (original source file)

Source files come from file names in those strings (assert / "Error in %s, line %d" messages
name the .c file they are in). The linker keeps a file's functions together, so a function
between two functions of the same file, with no other file's function in between, is given
that file too ("between"); a file seen once only marks its own function ("string").

  python scripts/map-sources.py        (before map-inventory.py)
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import re
import struct

ROOT = _FFX_ROOT + r""
ELF = f"{ROOT}/extracted/SLUS_203.12"
DUMP = f"{ROOT}/recomp/decomp/main.c"
OUT = f"{ROOT}/map"
FILE_RE = re.compile(r"(?:^|[\s/:'\"])((?:[\w.-]+/)*[A-Za-z_][\w-]*\.(?:c|ac|cpp|cc))\b")


def load_elf():
    elf = open(ELF, "rb").read()
    phoff, = struct.unpack_from("<I", elf, 0x1c)
    phnum, = struct.unpack_from("<H", elf, 0x2c)
    segs = []
    for i in range(phnum):
        t, off, va, pa, fs, ms = struct.unpack_from("<6I", elf, phoff + i * 32)
        if t == 1:
            segs.append((va, off, fs))

    def text_at(a):
        for va, off, fs in segs:
            if va <= a < va + fs:
                raw = elf[off + a - va: off + a - va + 240].split(b"\0")[0]
                if len(raw) < 3:
                    return None
                printable = sum(32 <= c < 127 or c in (9, 10, 13) for c in raw)
                if printable < len(raw) * 0.9:
                    return None
                return raw.decode("latin1")
        return None
    return text_at


def main():
    text_at = load_elf()
    call = re.compile(rb"\b(?:FUN_[0-9a-f]{8}|printf|sprintf|thunk_FUN_[0-9a-f]{8})\(([^;]*?)\)")
    const = re.compile(rb"0x(5[0-9a-f]{5}|3[0-9a-f]{5})\b")
    strings = collections.defaultdict(list)
    cur = None
    with open(DUMP, "rb") as f:
        for line in f:
            if line.startswith(b"== "):
                cur = int(line.split()[3], 16)
                continue
            if cur is None:
                continue
            for m in call.finditer(line):
                for c in const.finditer(m.group(1)):
                    t = text_at(int(c.group(1), 16))
                    if t and t not in strings[cur] and (len(t) > 5 or "%" in t or "\n" in t):
                        strings[cur].append(t)
    with open(f"{OUT}/strings.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["address", "string"])
        for a in sorted(strings):
            for t in strings[a]:
                w.writerow([f"0x{a:08x}", t.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")])

    # Source files named in a function's strings (a function naming two files keeps the first).
    funcs = []
    with open(f"{OUT}/functions.csv", encoding="utf-8") as f:
        funcs = sorted(int(r["address"], 16) for r in csv.DictReader(f))
    named = {}
    for a, ts in strings.items():
        for t in ts:
            m = FILE_RE.search(t)
            if m and not m.group(1).startswith(("host", "pfs", "hdd")):
                named[a] = m.group(1).split("/")[-1] if m.group(1).startswith("/ffx/") else m.group(1)
                break
    source = {a: (fname, "string") for a, fname in named.items()}
    order = [a for a in funcs if a in named]
    for prev, nxt in zip(order, order[1:]):
        if named[prev] != named[nxt]:
            continue
        for a in funcs:
            if prev < a < nxt and a not in source:
                source[a] = (named[prev], "between")
    with open(f"{OUT}/sources.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["address", "file", "how"])
        for a in sorted(source):
            w.writerow([f"0x{a:08x}", *source[a]])
    per = collections.Counter(v[0] for v in source.values())
    print(f"{sum(len(v) for v in strings.values())} strings in {len(strings)} functions -> map/strings.csv")
    print(f"{len(source)} functions in {len(per)} source files -> map/sources.csv")
    for name, n in sorted(per.items(), key=lambda kv: min(a for a, v in source.items() if v[0] == kv[0])):
        lo = min(a for a, v in source.items() if v[0] == name)
        hi = max(a for a, v in source.items() if v[0] == name)
        print(f"  {name:24s} {n:4d}  0x{lo:06x}-0x{hi:06x}")


if __name__ == "__main__":
    main()
