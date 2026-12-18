#!/usr/bin/env python3
"""Splits every scene (effect) code module into functions and groups identical ones across modules.

Function starts in a module's code area (map/modules/modules.csv: code_lo..code_hi) are:
the entry-table words, jal targets inside the module, words anywhere in the module that point at
an "addiu sp, sp, -N" in the code area (function tables), and the first non-padding word after a
"jr ra" or "j" (tail call) and its delay slot when an "addiu sp, sp, -N" follows within 4 words. (Checked on module
505 against Ghidra: it also finds the empty "jr ra" stubs Ghidra leaves out.) A function ends at the next start. Each function gets a shape hash: its
words with module-relative parts masked (jal targets inside the module, lui of a module address
and the 16-bit immediate of the instruction that uses that register next), so the same library
function linked into two modules hashes the same. Calls into the main program stay in the hash.

Output:
  map/modules/functions.csv  module, address, size, group (shape hash id), calls (main-program
                             calls, our names)
  map/modules/groups.csv     group, size, modules (count), first (module:address), name, note
                             (name/note from map/modules/library.csv, else from a member's
                             map/modules/mod_<N>.csv)
  map/modules/names.csv      module, address, name, source: every module function named by
                             mod_<N>.csv (curated), library.csv (shape name), the entry table
                             (mod<N>_entry<k>), else g_<shape> for a shared shape or
                             mod<N>_<address> for code only that module has

  python -I scripts/module-funcs.py [ram dump] [iso]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import hashlib
import re
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
BASE, FOLDER = 0x1B00000, 0x11
JR_RA, NOP = 0x03E00008, 0


# loads/stores (immediate offset from rs); loads and addiu/ori write rt
MEM_OPS = {0x20, 0x21, 0x23, 0x24, 0x25, 0x27, 0x28, 0x29, 0x2B, 0x31, 0x39, 0x37, 0x3F, 0x1E, 0x1F, 0x1A, 0x1B, 0x2C, 0x2D}
WRITES_RT = {0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x18, 0x19, 0x20, 0x21, 0x23, 0x24, 0x25, 0x27, 0x37, 0x1E, 0x1A, 0x1B}


# module entry table words (ModuleLoaderStep, ModuleHooksRun, the battle effect code 0x1cbd98):
# 0 Start(completion id), 1 Release (at the end, before op_ovl_effect_free), 3 Tick, 4 Draw;
# word 7 is a flag the battle code reads (not code)
ENTRY_ROLES = {0: "Start", 1: "Release", 3: "Tick", 4: "Draw"}


def is_prologue(w):
    # addiu sp, sp, -N
    return w >> 16 == 0x27BD and w & 0x8000


def split(img, lo, hi):
    """Function starts (absolute addresses) in [lo, hi) of a module image at BASE."""
    words = struct.unpack_from(f"<{len(img) // 4}I", img, 0)
    a0, a1 = (lo - BASE) // 4, min((hi - BASE) // 4, len(words))
    starts = set()
    for w in struct.unpack_from("<16I", img, 0):
        if lo <= w < hi and w & 3 == 0:
            starts.add(w)
    for i in range(a0, a1):
        w = words[i]
        if w >> 26 == 3:
            t = (w & 0x3FFFFFF) << 2
            if lo <= t < hi:
                starts.add(t)
    for i, w in enumerate(words):
        if lo <= w < hi and w & 3 == 0 and is_prologue(words[(w - BASE) // 4]):
            starts.add(w)
    for i in range(a0, a1 - 2):
        if words[i] == JR_RA or words[i] >> 26 == 2:  # return or tail jump, then its delay slot
            j = i + 2
            while j < a1 and words[j] == NOP:
                j += 1
            # the stack adjust can be scheduled a few words into the function (after a lui)
            if j < a1 and any(is_prologue(w) for w in words[j:min(j + 4, a1)]):
                starts.add(BASE + 4 * j)
    return words, sorted(starts)


def shape(words, i0, i1, lo, hi):
    """Hash of words[i0:i1] with module-relative parts masked: jal/j targets inside the module,
    lui of a module address, and the immediates of loads/stores/addiu based on a register that
    holds such an address (until the register is overwritten)."""
    out, held = [], set()
    for i in range(i0, i1):
        w = words[i]
        op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
        if op in (2, 3) and BASE <= (w & 0x3FFFFFF) << 2 < BASE + 0x400000:
            w &= 0xFC000000
        elif op == 0x0F:  # lui
            if BASE >> 16 <= (w & 0xFFFF) < (BASE >> 16) + 0x40:
                held.add(rt)
                w &= 0xFFFF0000
            else:
                held.discard(rt)
        elif op in MEM_OPS or op in (0x09, 0x0D):
            if rs in held:
                w &= 0xFFFF0000
                if op in (0x09, 0x0D):  # addiu/ori: rt now holds a module address too
                    held.add(rt)
                    out.append(w)
                    continue
            if op in WRITES_RT:
                held.discard(rt)
        elif op == 0:
            held.discard((w >> 11) & 31)
        elif op in WRITES_RT:
            held.discard(rt)
        out.append(w)
    return hashlib.sha1(struct.pack(f"<{len(out)}I", *out)).hexdigest()[:12]


def main():
    ram = sys.argv[1] if len(sys.argv) > 1 else RAM
    iso = sys.argv[2] if len(sys.argv) > 2 else ISO
    names = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(f"{ROOT}/map/names.csv", encoding="utf-8"))
             if r["name"]}
    mods = list(csv.DictReader(open(f"{ROOT}/map/modules/modules.csv", encoding="utf-8")))
    ft = FileTable.from_iso(iso)
    first = ft.folder_start(FOLDER)
    rows, members = [], collections.defaultdict(list)
    for m in mods:
        n = int(m["module"])
        raw = ft.read(first + n)
        img = decompress(raw) if is_compressed(raw) else raw
        lo, hi = int(m["code_lo"], 16), min(int(m["code_hi"], 16), BASE + len(img))
        words, starts = split(img, lo, hi)
        for k, s in enumerate(starts):
            e = starts[k + 1] if k + 1 < len(starts) else hi
            i0, i1 = (s - BASE) // 4, (e - BASE) // 4
            while i1 > i0 + 1 and words[i1 - 1] == NOP:
                i1 -= 1
            g = shape(words, i0, i1, lo, hi)
            calls = sorted({(w & 0x3FFFFFF) << 2 for w in words[i0:i1] if w >> 26 == 3
                            and 0x100000 <= (w & 0x3FFFFFF) << 2 < 0x300000})
            rows.append({"module": n, "address": f"0x{s:08x}", "size": 4 * (i1 - i0), "group": g,
                         "calls": " ".join(names.get(c, f"FUN_{c:x}") for c in calls)})
            members[g].append((n, s, 4 * (i1 - i0)))
    named, namedconf = {}, {}
    for fn in os.listdir(f"{ROOT}/map/modules"):
        if fn.startswith("mod_") and fn.endswith(".csv"):
            n = int(fn[4:-4])
            for r in csv.DictReader(open(f"{ROOT}/map/modules/{fn}", encoding="utf-8")):
                named[(n, int(r["address"], 16))] = (r["name"], r["note"])
                namedconf[(n, int(r["address"], 16))] = r.get("confidence") or "medium"
    libconf = {r["group"]: r.get("confidence") or "low" for r in csv.DictReader(open(f"{ROOT}/map/modules/library.csv", encoding="utf-8"))} \
        if os.path.exists(f"{ROOT}/map/modules/library.csv") else {}
    lib = {r["group"]: (r["name"], r["note"]) for r in csv.DictReader(open(f"{ROOT}/map/modules/library.csv", encoding="utf-8"))} \
        if os.path.exists(f"{ROOT}/map/modules/library.csv") else {}
    groups = []
    for g, mem in members.items():
        nm = lib.get(g) or next((named[(n, s)] for n, s, _ in mem if (n, s) in named), ("", ""))
        groups.append({"group": g, "size": mem[0][2], "modules": len({n for n, _, _ in mem}),
                       "first": f"{mem[0][0]}:0x{mem[0][1]:08x}", "name": nm[0], "note": nm[1]})
    groups.sort(key=lambda r: (-r["modules"], -r["size"]))
    out = f"{ROOT}/map/modules"
    with open(f"{out}/functions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(f"{out}/groups.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(groups[0]))
        w.writeheader()
        w.writerows(groups)
    gmods = {g["group"]: g["modules"] for g in groups}
    tables = {}
    for m in mods:
        tables[int(m["module"])] = m
    label = {}
    for m in mods:
        first_user = (m.get("used_by") or "").split(";")[0].strip()
        word = re.sub(r"\[.*?\]", "", first_user)
        word = re.sub(r"[^A-Za-z0-9]", "", word.title()) if not first_user.startswith("event") \
            else "Ev" + re.sub(r"[^0-9]", "", first_user.split()[1])
        label[int(m["module"])] = f"m{m['module']}_{word}" if word else f"mod{m['module']}"
    out_names, by_source = [], collections.Counter()
    entry_words = {}
    for r in rows:
        n, a, g = r["module"], int(r["address"], 16), r["group"]
        if n not in entry_words:
            raw = ft.read(first + n)
            img = decompress(raw) if is_compressed(raw) else raw
            entry_words[n] = list(struct.unpack_from("<16I", img, 0))
        if (n, a) in named:
            name, src, conf = named[(n, a)][0], "curated", namedconf[(n, a)]
        elif g in lib:
            name, src, conf = lib[g][0], "library", libconf.get(g, "low")
        elif a in entry_words[n]:
            k = entry_words[n].index(a)
            name, src = f"{label[n]}_{ENTRY_ROLES.get(k, f'Entry{k}')}", "entry"
            conf = "high" if k in ENTRY_ROLES else "medium"   # Entry<k>: the address held in entry word k
        elif gmods[g] > 1:
            # shared but unnamed: labelled with the first member module (its family)
            fam = min(n2 for n2, _, _ in members[g])
            name, src, conf = f"{label[fam]}_s{g[:6]}", "shape", "low"
        else:
            name, src, conf = f"{label[n]}_{a:07x}", "module", "low"
        by_source[src] += 1
        out_names.append({"module": n, "address": r["address"], "name": name, "source": src, "confidence": conf})
    with open(f"{out}/names.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_names[0]))
        w.writeheader()
        w.writerows(out_names)
    print("names.csv sources:", dict(by_source))
    shared = [g for g in groups if g["modules"] > 1]
    print(f"{len(rows)} functions in {len(mods)} modules, {len(groups)} distinct shapes; "
          f"{len(shared)} shapes in 2+ modules cover "
          f"{sum(len(members[g['group']]) for g in shared)} functions; "
          f"{sum(1 for g in groups if g['modules'] == 1)} module-only shapes")


if __name__ == "__main__":
    main()
