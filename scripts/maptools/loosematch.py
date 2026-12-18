from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# loosematch.py: module function shapes that are copies of main-program functions. Both sides are
# hashed with every jal/j target and every lui + following immediate masked (addresses differ
# between the copies); prints matches and writes map/modules/main-copies.csv (group, main address,
# main name).
import csv, struct, hashlib, sys, collections
ROOT = _FFX_ROOT + ""
sys.path.insert(0, ROOT + "/scripts")
from ffx_files import FileTable, decompress, is_compressed
IMM_OPS = {0x09, 0x0D, 0x23, 0x2B, 0x20, 0x24, 0x21, 0x25, 0x28, 0x29, 0x31, 0x39, 0x37, 0x3F, 0x1E, 0x1F}
def loose(words):
    out, pend = [], set()
    for w in words:
        op = w >> 26
        if op in (2, 3): w &= 0xFC000000
        elif op == 0x0F: pend.add((w >> 16) & 31); w &= 0xFFFF0000
        elif op in IMM_OPS and ((w >> 21) & 31) in pend:
            pend.discard((w >> 21) & 31); w &= 0xFFFF0000
        elif op in IMM_OPS and ((w >> 21) & 31) == 28: w &= 0xFFFF0000   # gp-relative
        out.append(w)
    while out and out[-1] == 0: out.pop()
    return hashlib.sha1(struct.pack("<%dI" % len(out), *out)).hexdigest()[:12] if len(out) >= 6 else None
# main program
d = open(ROOT + "/extracted/SLUS_203.12", "rb").read()
phoff = struct.unpack_from("<I", d, 28)[0]
segs = [struct.unpack_from("<8I", d, phoff + 32 * i) for i in range(struct.unpack_from("<H", d, 44)[0])]
def words(a, n):
    for t, off, va, pa, fs, ms, fl, al in segs:
        if va <= a and a + 4 * n <= va + fs: return struct.unpack_from("<%dI" % n, d, off + a - va)
    return None
names = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(ROOT + "/map/names.csv", encoding="utf-8"))}
fs = sorted(int(r["address"], 16) for r in csv.DictReader(open(ROOT + "/map/functions.csv", encoding="utf-8")))
mainh = collections.defaultdict(list)
for k, a in enumerate(fs):
    e = fs[k + 1] if k + 1 < len(fs) else a + 4
    if e - a > 0x4000: continue
    w = words(a, (e - a) // 4)
    if w:
        h = loose(w)
        if h: mainh[h].append(a)
# modules: one member per group
F = list(csv.DictReader(open(ROOT + "/map/modules/functions.csv", encoding="utf-8")))
G = {g["group"]: g for g in csv.DictReader(open(ROOT + "/map/modules/groups.csv", encoding="utf-8"))}
rep = {}
for r in F:
    rep.setdefault(r["group"], (int(r["module"]), int(r["address"], 16), int(r["size"])))
ft = FileTable.from_iso(ROOT + "/Final Fantasy X (USA).iso")
first = ft.folder_start(0x11); imgs = {}
out = []
for g, (n, a, size) in rep.items():
    if n not in imgs:
        raw = ft.read(first + n); imgs[n] = decompress(raw) if is_compressed(raw) else raw
    img = imgs[n]; o = a - 0x1B00000
    w = struct.unpack_from("<%dI" % (size // 4), img, o)
    h = loose(w)
    if h and h in mainh:
        m = mainh[h][0]
        out.append((int(G[g]["modules"]), g, m, names.get(m, ""), len(mainh[h])))
out.sort(reverse=True)
with open(ROOT + "/map/modules/main-copies.csv", "w", newline="", encoding="utf-8") as f:
    wr = csv.writer(f); wr.writerow(["group", "modules", "main_address", "main_name", "main_matches"])
    for mods, g, m, nm, k in out: wr.writerow([g, mods, "0x%08x" % m, nm, k])
print(len(out), "shape groups match a main-program function; covering", sum(x[0] for x in out), "module functions")
for x in out[:40]: print(x)
