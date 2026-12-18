#!/usr/bin/env python3
"""First automated map of FFX's main program (SLUS_203.12).

Reads the Ghidra decompile dump (recomp/decomp/main.c, "== NAME @ ADDR" + callers per
function), the function list (recomp/functions.csv) and the recompiler config
(recomp/config.toml), plus what the port already knows (addresses named in the runtime's
FFX code and in map/names.csv, the curated list this map grows from). Per function:
size, callers, callees, globals, hardware blocks, syscalls, known name/notes. Groups the
functions into clusters: address-contiguous runs tied together by calls, which roughly
follow the original source files.

Writes map/functions.csv, map/clusters.csv and map/MAP.md. Rerun after adding names.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import os
import re
import sys

ROOT = _FFX_ROOT + r""
DUMP = f"{ROOT}/recomp/decomp/main.c"
FUNCS = f"{ROOT}/recomp/functions.csv"
CONFIG = f"{ROOT}/recomp/config.toml"
RUNTIME = f"{ROOT}/tools/PS2Recomp/ps2xRuntime/src"
OUT = f"{ROOT}/map"
NAMES = f"{OUT}/names.csv"
SYSTEMS = f"{OUT}/systems.csv"  # scripts/map-systems.py
SOURCES = f"{OUT}/sources.csv"  # scripts/map-sources.py (file~ = between two functions of that file)
STRINGS = f"{OUT}/strings.csv"  # scripts/map-sources.py

# EE hardware blocks by address (EE User's Manual memory map).
HW_BLOCKS = [
    (0x10000000, 0x10002000, "timer"),
    (0x10002000, 0x10003000, "ipu"),
    (0x10003000, 0x10003800, "gif"),
    (0x10003800, 0x10004000, "vif"),
    (0x10004000, 0x10008000, "fifo"),
    (0x10008000, 0x1000F000, "dma"),
    (0x1000F000, 0x1000F200, "intc"),
    (0x1000F200, 0x1000F300, "sif"),
    (0x1000F300, 0x10010000, "dma"),
    (0x11000000, 0x11010000, "vu"),
    (0x12000000, 0x12002000, "gs"),
]


def hw_block(addr):
    for lo, hi, name in HW_BLOCKS:
        if lo <= addr < hi:
            return name
    return None


def parse_dump():
    funcs = collections.OrderedDict()
    head = re.compile(r"^== (\S+) @ ([0-9a-fA-F]+)\s*$")
    cur = None
    body = []
    with open(DUMP, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = head.match(line)
            if m:
                if cur:
                    cur["body"] = "".join(body)
                cur = {"name": m.group(1), "addr": int(m.group(2), 16), "callers": []}
                funcs[cur["addr"]] = cur
                body = []
                continue
            if cur is not None and not body and line.startswith("   callers:"):
                cur["callers"] = [int(a, 16) for a in line.split(":", 1)[1].split()]
                continue
            body.append(line)
    if cur:
        cur["body"] = "".join(body)
    return funcs


def parse_sizes():
    sizes = {}
    with open(FUNCS, newline="") as f:
        for row in csv.DictReader(f):
            sizes[int(row["Start"], 16)] = int(row["Size"])
    return sizes


def parse_stubs():
    stubs = {}
    text = open(CONFIG, encoding="utf-8").read()
    for name, addr in re.findall(r'"([A-Za-z_]\w*)@0x([0-9A-Fa-f]+)"', text):
        stubs[int(addr, 16)] = name
    return stubs


def runtime_mentions(valid):
    """Addresses the port's FFX code mentions (FUN_xxxxxxxx or 0x00xxxxxx in a comment),
    with the comment text: what has been worked out so far, as notes."""
    notes = collections.defaultdict(list)
    files = [f"{RUNTIME}/runner/ffx_overrides.cpp"]
    # The port's working notes (Claude's project memory): every FUN_ named there, with the
    # sentence around it.
    memo = os.path.expanduser("~/.claude/projects/C--Projects-FFX/memory/ffx-native-port.md")
    if os.path.exists(memo):
        text = open(memo, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r"FUN_(00[0-9a-fA-F]{6})", text):
            addr = int(m.group(1), 16)
            if addr in valid:
                newline = chr(10)
                lo = max(text.rfind(". ", 0, m.start()), text.rfind(newline, 0, m.start()), text.rfind("; ", 0, m.start())) + 1
                hi = min([x for x in (text.find(". ", m.end()), text.find(newline, m.end()), text.find("; ", m.end())) if x != -1] or [len(text)])
                notes[addr].append("notes: " + text[lo:hi].strip()[:220])
    for d in (f"{RUNTIME}/lib",):
        for base, _, names in os.walk(d):
            files += [os.path.join(base, n) for n in names if n.endswith((".cpp", ".h"))]
    pat = re.compile(r"(?:FUN_|0x)(00[0-9a-fA-F]{6})\b")
    for path in files:
        try:
            lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
        except OSError:
            continue
        rel = os.path.relpath(path, RUNTIME).replace("\\", "/")
        for i, line in enumerate(lines):
            if "//" not in line:
                continue
            comment = line.split("//", 1)[1].strip()
            for hexaddr in pat.findall(comment):
                addr = int(hexaddr, 16)
                if addr in valid:
                    notes[addr].append(f"{rel}:{i + 1}: {comment[:200]}")
    return notes


def load_names():
    names = {}
    if os.path.exists(NAMES):
        with open(NAMES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    names[int(row["address"], 16)] = row
                except (KeyError, ValueError):
                    pass
    return names


def main():
    os.makedirs(OUT, exist_ok=True)
    funcs = parse_dump()
    sizes = parse_sizes()
    stubs = parse_stubs()
    curated = load_names()
    derived = {}
    if os.path.exists(SYSTEMS):
        with open(SYSTEMS, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                derived[int(row["address"], 16)] = row
    sources = {}
    if os.path.exists(SOURCES):
        with open(SOURCES, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sources[int(row["address"], 16)] = row["file"] + ("" if row["how"] == "string" else "~")
    first_string = {}
    if os.path.exists(STRINGS):
        with open(STRINGS, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                first_string.setdefault(int(row["address"], 16), row["string"][:80])
    by_name = {f["name"]: a for a, f in funcs.items()}
    call_pat = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
    hw_pat = re.compile(r"0x1[012]00[0-9a-fA-F]{4}\b")
    sys_pat = re.compile(r"\bsyscall\(")
    dat_pat = re.compile(r"\b(?:DAT|PTR_\w*?)_?(00[0-9a-f]{6})\b")
    str_pat = re.compile(r"\bs_\w+_(00[0-9a-f]{6})\b")

    for addr, f in funcs.items():
        body = f["body"]
        callees = set()
        for name in call_pat.findall(body):
            target = by_name.get(name)
            if target is not None and target != addr:
                callees.add(target)
        f["callees"] = sorted(callees)
        f["hw"] = sorted({b for b in (hw_block(int(h, 16)) for h in hw_pat.findall(body)) if b})
        f["syscalls"] = len(sys_pat.findall(body))
        f["globals"] = sorted({int(a, 16) for a in dat_pat.findall(body)})
        f["strings"] = len(set(str_pat.findall(body)))
        f["size"] = sizes.get(addr, 0)
        f["lines"] = body.count("\n")
    # Callers from the dump plus the reverse of callees (calls through tables add none).
    for addr, f in funcs.items():
        f["callers"] = set(c for c in f["callers"] if c in funcs)
    for addr, f in funcs.items():
        for c in f["callees"]:
            funcs[c]["callers"].add(addr)

    notes = runtime_mentions(set(funcs))

    # Coverage (map/coverage/<run>-<phase>.txt from PS2X_COVERAGE runs): each hit is a
    # recompiled function's start, a function or a piece of one; credit the function that
    # contains it. Phases are merged across runs.
    import bisect
    import glob
    starts = sorted(funcs)
    phases_of = collections.defaultdict(set)
    phase_names = set()
    for path in glob.glob(f"{OUT}/coverage/*-*.txt"):
        base = os.path.basename(path)[:-4]
        if base.endswith("-slots"):
            continue
        phase = base.split("-", 1)[1]
        if phase in ("start", "end"):
            continue
        phase_names.add(phase)
        for line in open(path):
            line = line.strip()
            if not line:
                continue
            a = int(line, 16)
            i = bisect.bisect_right(starts, a) - 1
            if i < 0:
                continue
            owner = starts[i]
            if a < owner + max(funcs[owner]["size"], 4):
                phases_of[owner].add(phase)

    # Clusters: walk in address order; a function joins the current cluster when it calls
    # or is called by one of the cluster's last 24 functions, or uses global data within
    # 1 KB of data the cluster's last 8 functions use (a source file's functions share its
    # static data, laid out together), else it starts a new one.
    order = sorted(funcs)
    clusters = []
    cur = []
    near = 0x400
    for addr in order:
        f = funcs[addr]
        linked = set(f["callees"]) | f["callers"]
        joined = bool(cur) and bool(linked.intersection(cur[-24:]))
        if cur and not joined and f["globals"]:
            recent = sorted({g for a in cur[-8:] for g in funcs[a]["globals"]})
            if recent:
                import bisect
                for g in f["globals"]:
                    i = bisect.bisect_left(recent, g - near)
                    if i < len(recent) and recent[i] <= g + near:
                        joined = True
                        break
        if joined:
            cur.append(addr)
        else:
            if cur:
                clusters.append(cur)
            cur = [addr]
    if cur:
        clusters.append(cur)
    # A lone function between two parts of nothing (no calls at all) stays alone; merge
    # runs of singletons that sit between two clusters joined by calls across them.
    merged = []
    for c in clusters:
        if merged and len(c) <= 2:
            prev = merged[-1]
            linked = set()
            for a in c:
                linked |= set(funcs[a]["callees"]) | funcs[a]["callers"]
            if linked.intersection(prev):
                prev.extend(c)
                continue
        merged.append(c)
    clusters = merged
    cluster_of = {}
    for i, c in enumerate(clusters):
        for a in c:
            cluster_of[a] = i

    # Functions CSV.
    with open(f"{OUT}/functions.csv", "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["address", "ghidra_name", "name", "system", "cluster", "bytes", "decomp_lines", "callers", "callees",
                    "hw", "syscalls", "globals", "strings", "phases", "known_from", "notes", "source"])
        for addr in order:
            f = funcs[addr]
            name, known = "", []
            if addr in curated and curated[addr].get("name"):
                name = curated[addr]["name"]
                known.append("names.csv")
            elif addr in stubs:
                name = stubs[addr]
                known.append("sdk-stub")
            if addr in notes:
                known.append("runtime")
            note = " | ".join(([curated[addr].get("note", "")] if addr in curated else []) + notes.get(addr, [])[:3])
            if not note and addr in first_string:
                note = "string: " + first_string[addr]
            system = curated[addr].get("system", "") if addr in curated else ""
            if not system and addr in derived:
                # map-systems.py: only called from code of this system (owner = the one named caller tree)
                system = "~" + derived[addr]["system"]
                if derived[addr].get("via") == "neighbors":
                    known.append("neighbors:" + derived[addr]["system"])
                else:
                    known.append("callers:" + (derived[addr]["owner"] or derived[addr]["system"]))
            w.writerow([f"0x{addr:08x}", f["name"], name, system, cluster_of[addr], f["size"], f["lines"],
                        len(f["callers"]), len(f["callees"]), "+".join(f["hw"]), f["syscalls"],
                        len(f["globals"]), f["strings"], "+".join(sorted(phases_of.get(addr, ()))), "+".join(known), note,
                        sources.get(addr, "")])

    # Clusters CSV + summary rows.
    rows = []
    for i, c in enumerate(clusters):
        members = set(c)
        external_callers = set()
        api = collections.Counter()
        hw = collections.Counter()
        known = 0
        for a in c:
            f = funcs[a]
            for caller in f["callers"]:
                if caller not in members:
                    external_callers.add(caller)
                    api[a] += 1
            hw.update(f["hw"])
            if a in stubs or a in notes or (a in curated and curated[a].get("name")):
                known += 1
        rows.append({
            "cluster": i,
            "start": c[0],
            "end": c[-1] + max(funcs[c[-1]]["size"], 4),
            "functions": len(c),
            "bytes": sum(funcs[a]["size"] for a in c),
            "known": known,
            "external_callers": len(external_callers),
            "hw": "+".join(sorted(hw)),
            "api": " ".join(f"{funcs[a]['name']}({n})" for a, n in api.most_common(4)),
        })
    with open(f"{OUT}/clusters.csv", "w", newline="", encoding="utf-8") as out:
        w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            r2 = dict(r)
            r2["start"] = f"0x{r['start']:08x}"
            r2["end"] = f"0x{r['end']:08x}"
            w.writerow(r2)

    # Summary.
    total = len(funcs)
    total_bytes = sum(f["size"] for f in funcs.values())
    named = sum(1 for a in funcs if a in stubs or (a in curated and curated[a].get("name")))
    noted = sum(1 for a in funcs if a in notes)
    leaves = sum(1 for f in funcs.values() if not f["callees"])
    uncalled = sum(1 for f in funcs.values() if not f["callers"])
    hw_funcs = collections.Counter()
    for f in funcs.values():
        hw_funcs.update(f["hw"])
    big = sorted(rows, key=lambda r: -r["bytes"])
    size_hist = collections.Counter()
    for r in rows:
        size_hist["1" if r["functions"] == 1 else "2-5" if r["functions"] <= 5 else
                  "6-20" if r["functions"] <= 20 else "21-100" if r["functions"] <= 100 else ">100"] += 1
    with open(f"{OUT}/MAP.md", "w", encoding="utf-8") as out:
        p = lambda s="": out.write(s + "\n")
        p("# FFX main program map (SLUS_203.12)")
        p()
        p("Generated by `scripts/map-inventory.py` from the Ghidra decompile dump. Curated names go in")
        p("`map/names.csv` (address,name,note,source,confidence); rerun the script to fold them in.")
        p()
        p("## Coverage")
        p()
        p(f"- Functions: {total} ({total_bytes / 1024:.0f} KB of code); the other ~31,700 recompiled files are")
        p("  mid-function entry points and switch cases of these.")
        p(f"- Named: {named} ({100 * named / total:.1f}%) - Sony kernel stubs plus curated names.")
        try:
            confs = collections.Counter(r["confidence"] or "none" for r in csv.DictReader(open(f"{OUT}/names.csv", encoding="utf-8")))
            p("- Name confidence (map/names.csv): " + ", ".join(f"{k} {v}" for k, v in sorted(confs.items(), key=lambda kv: -kv[1])) + ".")
        except Exception:
            pass
        attributed = [a for a in funcs if a in derived and a not in stubs and not (a in curated and curated[a].get("name"))]
        # library code identified by address range only (map/names.csv rows with a system, no name)
        libonly = [a for a in funcs if a not in stubs and a not in derived and a in curated
                   and not curated[a].get("name") and curated[a].get("system")]
        vias = collections.Counter(derived[a].get("via") for a in attributed)
        dead = vias["unreferenced"] + vias["dead-callers"]
        p(f"- Unnamed but attributed to a system (`map/systems.csv`, system shown as `~system`): {len(attributed)}"
          f" - {vias['callers']} by their callers, {vias['neighbors']} by their neighbours in the same source file area,"
          f" {vias['modules']} called only from the scene modules (`~scene:api`), {dead} dead code (`~unused`: nothing"
          f" in the program or the modules reaches them, or only other dead code does; `map/refs.csv`).")
        p(f"- SDK/libc code known by its library's address range but not named one by one: {len(libonly)}.")
        known = named + len(attributed) + len(libonly)
        p(f"- Known: {known} of {total} ({100 * known / total:.1f}%); unknown: {total - known}.")
        p(f"- With notes from the port's own code: {noted}.")
        p(f"- Leaf functions (call nothing): {leaves}; never called directly (entry points, callbacks,")
        p(f"  function-pointer tables): {uncalled}.")
        p(f"- Touching hardware directly: " + ", ".join(f"{k} {v}" for k, v in hw_funcs.most_common()))
        if phase_names:
            ran = sum(1 for a in funcs if phases_of.get(a))
            p(f"- Seen running (coverage runs): {ran} ({100 * ran / total:.1f}%); per phase: " +
              ", ".join(f"{ph} {sum(1 for a in funcs if ph in phases_of.get(a, ()))}" for ph in sorted(phase_names)))
        p(f"- Clusters (approximate source files): {len(rows)}; by size " +
          ", ".join(f"{k}: {size_hist[k]}" for k in ("1", "2-5", "6-20", "21-100", ">100")))
        p()
        p("Linked SDK libraries (version strings in the program): libgraph, libdma, libpad, libmc,")
        p("libcdvd, libipu, libkernl (SDK 2.3.x). The scene modules (579 on disc, linked at")
        p("0x1B00000) and the IOP sound driver are separate programs, not in this map yet.")
        p()
        p("## Largest clusters")
        p()
        p("| # | range | functions | KB | known | called from outside | hardware | most-called from outside |")
        p("|---|---|---|---|---|---|---|---|")
        for r in big[:80]:
            p(f"| {r['cluster']} | 0x{r['start']:06x}-0x{r['end']:06x} | {r['functions']} | {r['bytes'] / 1024:.1f} | "
              f"{r['known']} | {r['external_callers']} | {r['hw']} | {r['api']} |")
    print(f"{total} functions, {len(rows)} clusters, named {named}, noted {noted}")


if __name__ == "__main__":
    sys.exit(main())
