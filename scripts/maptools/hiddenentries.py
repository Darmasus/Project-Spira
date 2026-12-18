from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# hiddenentries.py: main-program call targets of the scene modules that are not Ghidra function
# starts (small functions Ghidra merged into the one before). Prints address, modules, calls,
# containing function and the first instructions.
import csv, collections, struct, sys, bisect
ROOT = _FFX_ROOT + ""
sys.path.insert(0, ROOT + "/scripts")
from ffx_files import FileTable, decompress, is_compressed
# every Ghidra function (map/functions.csv), with our names where they exist
rows = list(csv.DictReader(open(ROOT + "/map/functions.csv", encoding="utf-8")))
nm = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(ROOT + "/map/names.csv", encoding="utf-8"))}
for r in rows: r["name"] = nm.get(int(r["address"], 16), "")
starts = sorted(int(r["address"], 16) for r in rows); by = {int(r["address"], 16): r for r in rows}
d = open(ROOT + "/extracted/SLUS_203.12", "rb").read()
phoff = struct.unpack_from("<I", d, 28)[0]; segs = [struct.unpack_from("<8I", d, phoff + 32 * i) for i in range(struct.unpack_from("<H", d, 44)[0])]
def word(a):
    for t, off, va, pa, fs, ms, fl, al in segs:
        if va <= a < va + fs: return struct.unpack_from("<I", d, off + a - va)[0]
R = "zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra".split()
OPS = {0x23: "lw", 0x21: "lh", 0x25: "lhu", 0x20: "lb", 0x24: "lbu", 0x31: "lwc1", 0x2b: "sw", 0x29: "sh", 0x28: "sb", 0x39: "swc1", 0x09: "addiu", 0x37: "ld", 0x3f: "sd", 0x0f: "lui", 0x0d: "ori", 0x1e: "lq", 0x1f: "sq", 0x0c: "andi", 0x0a: "slti"}
def dis(w):
    op = w >> 26; rs = (w >> 21) & 31; rt = (w >> 16) & 31; imm = w & 0xffff; s = imm - 0x10000 if imm & 0x8000 else imm
    if w == 0x03e00008: return "jr ra"
    if w == 0: return "nop"
    if op in OPS: return "%s %s,%#x(%s)" % (OPS[op], ("f%d" % rt) if op in (0x31, 0x39) else R[rt], s, R[rs]) if op not in (0x09, 0x0f, 0x0d, 0x0c, 0x0a) else "%s %s,%s,%#x" % (OPS[op], R[rt], R[rs], s)
    if op == 3: n = (w & 0x3ffffff) << 2; return "jal %s" % (by[n]["name"] or hex(n) if n in by else hex(n))
    if op == 2: n = (w & 0x3ffffff) << 2; return "j %s" % (by[n]["name"] or hex(n) if n in by else hex(n))
    if op == 0 and w & 63 == 0x2d: return "move %s,%s" % (R[(w >> 11) & 31], R[rs])
    return "%08x" % w
mods = list(csv.DictReader(open(ROOT + "/map/modules/modules.csv", encoding="utf-8")))
ft = FileTable.from_iso(ROOT + "/Final Fantasy X (USA).iso")
first = ft.folder_start(0x11)
tgt = collections.Counter(); modsby = collections.defaultdict(set)
for m in mods:
    n = int(m["module"]); raw = ft.read(first + n); img = decompress(raw) if is_compressed(raw) else raw
    lo, hi = int(m["code_lo"], 16) - 0x1b00000, min(int(m["code_hi"], 16) - 0x1b00000, len(img))
    for i in range(lo // 4, hi // 4):
        w = struct.unpack_from("<I", img, 4 * i)[0]
        if w >> 26 in (2, 3):
            t = (w & 0x3ffffff) << 2
            if 0x100000 <= t < 0x2d7000: tgt[t] += 1; modsby[t].add(n)
sset = set(starts)
for t in sorted(x for x in tgt if x not in sset):
    c = starts[bisect.bisect_right(starts, t) - 1]
    print("%x %3d mods %4d calls in %x %s+%#x | %s" % (t, len(modsby[t]), tgt[t], c, by[c]["name"], t - c, " ; ".join(dis(word(t + 4 * i)) for i in range(7))))
