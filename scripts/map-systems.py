#!/usr/bin/env python3
"""Attributes unnamed functions to systems by who calls them -> map/systems.csv.

A function that is only ever called from code of one system belongs to that system. Starting
from the named functions in map/names.csv (their system column), every unnamed function whose
callers all carry the same system gets it too, repeated until nothing changes. The owner column
names the single named function it is reached from when there is exactly one (for example
SphereGrid_Update for the Sphere Grid's private helpers).

Not propagated from: SDK/libc code and generic helpers (they call nothing of the game), and
the group-0 ("Common") script natives, tagged "event:native" (that group mixes field, text,
sound and save natives, so their helpers stay unattributed until named). Natives of the other
groups carry their group's tag (event:battle, event:camera, event:map, ...) and do pass it on. Functions only reached through pointer tables have no callers in the
decompile; when their address is taken in another function's body (callbacks stored in a
struct, as the menu panels do) that function counts as the caller. Functions reached only
through data tables stay unattributed unless named.

Second source, neighbours: the linker keeps each source file's functions together, so a run of
at most NEIGHBOR_RUN unknown functions between two known functions of the same system (within
NEIGHBOR_SPAN bytes) gets that system (column via = "neighbors"). Hiding each named function
and predicting it this way gives the right system 96% of the time (98% for the part before
the colon). Wrappers and generic accessors are skipped over; a named function without a
system ends a run. Caller propagation runs again afterwards.

Third source, references (map/refs.csv from map-refs.py, which also adds the raw call edges the
decompile missed): a function nothing reaches - no call, jump, branch, address taken, data word
or scene module reference - is dead code and gets system "unused" (via "unreferenced"), as does
one whose callers are all dead (via "dead-callers"). One that only the scene modules call gets
"scene:api" (via "modules"); that tag is not passed on.

  python scripts/map-systems.py      (run after map-wrappers.py and map-refs.py, before map-inventory.py)
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import os
import re

ROOT = _FFX_ROOT + r""
DUMP = f"{ROOT}/recomp/decomp/main.c"
NAMES = f"{ROOT}/map/names.csv"
OUT = f"{ROOT}/map/systems.csv"
REFS = f"{ROOT}/map/refs.csv"
EDGES = f"{ROOT}/map/edges.csv"
REFS_ROWS = ({int(r["address"], 16): r for r in csv.DictReader(open(REFS, encoding="utf-8"))}
             if os.path.exists(REFS) else {})
MAIN_REFS = ("jal", "j", "br", "taken", "data", "fall")
MODULE_REFS = ("mjal", "mtaken", "mdata")
UNUSED = "unused"
FRAGMENTS = set()  # functions whose decompile shows they are a piece of another one (unaff_s* registers, code_r0x labels)
SCENE_API = "scene:api"
# Dispatch tables in the program's data (function pointers, zeros allowed): every function in
# one is a root of that system. Start address, system, label.
TABLES = [
    (0x003533E0, "effect:ppp", "particle program table 0x3533e0 (field particles, FUN_00265cb0)"),
    (0x00354B40, "effect:ppp", "particle program table 0x354b40"),
    (0x00323FA0, "effect:ppp", "particle program table 0x323fa0"),
    (0x003572E8, "effect:op", "effect op table 0x3572e8"),
    (0x00357894, "effect:op", "effect part kind table 0x357890 (+4 = kind 1; dispatched by 0x2a9828)"),
    (0x003578F8, "effect:op", "effect part program opcode table 0x3578f8 (interpreter 0x2aac58)"),
    (0x00553D60, "ui:menu", "icon pair draw table 0x553d60"),
    (0x00553D80, "ui:menu", "icon pair draw table 0x553d80"),
    (0x00553DA0, "ui:menu", "icon pair draw table 0x553da0"),
    (0x00553DC0, "ui:menu", "icon pair draw table 0x553dc0"),
    (0x00553DF0, "ui:menu", "icon pair draw table 0x553df0"),
    (0x00320520, "ui:text", "window open/close animation styles 0x320520 (6 callbacks each, picked by 0x206960)"),
    (0x0030B128, "ui:menu", "help menu value function table 0x30b128 (installed by 0x16b810)"),
]
ELF = f"{ROOT}/extracted/SLUS_203.12"
SKIP_SYSTEMS = ("sdk:", "libc:", "event:native", "engine:accessor", "engine:util", "state:saveram", SCENE_API)
MANY = 4  # owner sets larger than this are not tracked
NEIGHBOR_RUN = 10
NEIGHBOR_SPAN = 0x4000
GENERIC = ("engine:accessor", "engine:util")


def call_graph():
    """callers from the decompile's "callers:" lines, plus address-taken edges: a function whose
    address appears as a value in another function's body (callback stored in a struct, passed
    as an argument) counts as called by that function."""
    callers = {}
    taken = re.compile(rb"\bFUN_00([0-9a-f]{6})\b(?!\s*\()")
    cur = None
    with open(DUMP, "rb") as f:
        for line in f:
            if line.startswith(b"== "):
                cur = int(line.split()[3], 16)
                callers.setdefault(cur, set())
            elif cur is not None and (b"unaff_s" in line or b"code_r0x" in line):
                FRAGMENTS.add(cur)
            elif cur is not None and line.startswith(b"   callers:"):
                callers[cur] |= {int(x, 16) for x in line.split()[1:]}
            elif cur is not None:
                for m in taken.finditer(line):
                    target = int(m.group(1), 16)
                    if target != cur and not line.lstrip().startswith(b"== "):
                        callers.setdefault(target, set()).add(cur)
    # raw edges from the program's code (map-refs.py): calls the decompile missed, branches into
    # split-off labels, and the function before one that execution falls into
    if os.path.exists(EDGES):
        for r in csv.DictReader(open(EDGES, encoding="utf-8")):
            a, t = int(r["from"], 16), int(r["to"], 16)
            if a != t and t in callers:
                callers[t].add(a)
    if os.path.exists(REFS):
        starts = sorted(callers)
        for i, a in enumerate(starts):
            if i and REFS_ROWS.get(a, {}).get("fall") == "1":
                callers[a].add(starts[i - 1])
    return callers


def table_members(functions):
    """function addresses in each TABLES run (stops at the first word that is neither 0 nor a
    function start, or after 64 zeros in a row)"""
    import struct
    elf = open(ELF, "rb").read()
    phoff, = struct.unpack_from("<I", elf, 0x1c)
    phnum, = struct.unpack_from("<H", elf, 0x2c)
    segs = []
    for i in range(phnum):
        t, off, va, pa, fs, ms = struct.unpack_from("<6I", elf, phoff + i * 32)
        if t == 1:
            segs.append((va, off, fs))
    out = {}
    for start, system, label in TABLES:
        for va, off, fs in segs:
            if va <= start < va + fs:
                a, zeros = start, 0
                while a + 4 <= va + fs and zeros < 64:
                    w, = struct.unpack_from("<I", elf, off + a - va)
                    if w == 0:
                        zeros += 1
                    elif w in functions:
                        zeros = 0
                        out.setdefault(w, (system, label))
                    else:
                        break
                    a += 4
    return out


def propagate(callers, label, blocked, unnamed):
    """caller propagation until nothing changes; returns the number of rounds"""
    changed = True
    rounds = 0
    while changed:
        changed = False
        rounds += 1
        for a in unnamed:
            cs = callers.get(a, set()) - {a}
            if not cs or cs & blocked:
                continue
            systems, owners = set(), set()
            ok = True
            for c in cs:
                lab = label.get(c)
                if lab is None:
                    ok = False
                    break
                systems.add(lab[0])
                if owners is not None:
                    owners = None if lab[1] is None else owners | lab[1]
                    if owners is not None and len(owners) > MANY:
                        owners = None
            if not ok or len(systems) != 1:
                continue
            new = (systems.pop(), frozenset(owners) if owners is not None else None)
            if label.get(a) != new:
                label[a] = new
                changed = True
    return rounds


def neighbors(callers, named, wrappers, label):
    """labels runs of unknown functions between two same-system anchors; returns them"""
    def kind(a):
        if a in named:
            name, system = named[a]
            if a in wrappers or system.startswith(GENERIC):
                return "skip", None
            return ("anchor", system) if system else ("break", None)
        if a in label:
            return "anchor", label[a][0]
        return "unknown", None
    filled = []
    last, pending = None, []
    for a in sorted(callers):
        k, system = kind(a)
        if k == "skip":
            continue
        if k == "unknown":
            pending.append(a)
            continue
        if k == "break":
            last, pending = None, []
            continue
        if (last is not None and last[1] == system and 0 < len(pending) <= NEIGHBOR_RUN
                and a - last[0] <= NEIGHBOR_SPAN):
            for u in pending:
                label[u] = (system, None)
                filled.append(u)
        last, pending = (a, system), []
    return filled


def main():
    callers = call_graph()
    named = {}
    wrappers = set()
    for r in csv.DictReader(open(NAMES, encoding="utf-8")):
        a = int(r["address"], 16)
        if r["name"]:
            named[a] = (r["name"], r["system"])
            if r["source"] == "wrapper":
                wrappers.add(a)
    # label = (system or None, frozenset of owner names or None when too many)
    label = {}
    for a, (name, system) in named.items():
        if system and not system.startswith(SKIP_SYSTEMS):
            label[a] = (system, frozenset([name]))
    for a, (system, tlabel) in table_members(set(callers)).items():
        if a not in named:
            label[a] = (system, frozenset([tlabel]))
    blocked = {a for a, (name, system) in named.items() if a not in label}
    unnamed = [a for a in callers if a not in named]
    rounds = propagate(callers, label, blocked, unnamed)
    via = {a: "callers" for a in label if a not in named}
    filled = neighbors(callers, named, wrappers, label)
    for a in filled:
        via[a] = "neighbors"
    # neighbour-filled SDK/native/save-RAM helpers do not pass their tag on (same rule as above)
    blocked |= {a for a in filled if label[a][0].startswith(SKIP_SYSTEMS)}
    rounds += propagate(callers, label, blocked, unnamed)
    for a in label:
        via.setdefault(a, "callers")
    # third source, references (map/refs.csv): functions nothing in the program or the scene
    # modules reaches are dead code (system "unused"), and so is a function whose every caller is
    # dead; functions only the scene modules call get "scene:api"
    def refcount(a, keys):
        r = REFS_ROWS.get(a)
        return sum(int(r[k]) for k in keys) if r else 1
    dead = {a for a in callers if not callers[a] and not refcount(a, MAIN_REFS + MODULE_REFS)}
    grew = True
    while grew:
        grew = False
        for a in callers:
            if a not in dead and callers[a] and callers[a] - {a} <= dead and not refcount(a, ("data",) + MODULE_REFS):
                dead.add(a)
                grew = True
    roots = {a for a in dead if not callers[a]}
    for a in sorted(dead):
        if a not in named and a not in label:
            label[a] = (UNUSED, None)
            via[a] = "unreferenced" if a in roots else "dead-callers"
    for a in callers:
        if a not in named and a not in label and not callers[a] and refcount(a, MODULE_REFS):
            label[a] = (SCENE_API, None)
            via[a] = "modules"
    # fourth source, fragments: a piece Ghidra split off a function (reached by a switch table or
    # fall-through, it uses the parent's registers) belongs to the nearest function before it
    import bisect
    starts = sorted(callers)
    for a in sorted(FRAGMENTS):
        if a in named or a in label:
            continue
        i = bisect.bisect_left(starts, a) - 1
        while i >= 0 and a - starts[i] <= 0x2000:
            p = starts[i]
            sysname = named[p][1] if p in named else (label[p][0] if p in label else None)
            if p not in FRAGMENTS or sysname:
                if sysname and not sysname.startswith(("sdk:", "libc:")):
                    label[a] = (sysname, None)
                    via[a] = "fragment"
                break
            i -= 1
    rows = []
    for a in sorted(label):
        if a in named:
            continue
        system, owners = label[a]
        owner = next(iter(owners)) if owners is not None and len(owners) == 1 else ""
        rows.append((a, system, owner, len(callers.get(a, ())), via[a]))
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["address", "system", "owner", "callers", "via"])
        for a, system, owner, n, how in rows:
            w.writerow([f"0x{a:08x}", system, owner, n, how])
    per = collections.Counter(r[1] for r in rows)
    hows = collections.Counter(r[4] for r in rows)
    print(f"{len(rows)} unnamed functions attributed ({hows['callers']} by callers, {hows['neighbors']} by"
          f" neighbours, {hows['fragment']} fragments, {hows['modules']} module-only, {hows['unreferenced'] + hows['dead-callers']} dead)"
          f" in {rounds} rounds -> {OUT}")
    for system, n in per.most_common(20):
        print(f"  {n:5d} {system}")


if __name__ == "__main__":
    main()
