"""Symbol names for the recompiler from the code map.

Writes recomp/symbol-names.tsv: one line per entry of recomp/functions.csv,
    address <TAB> base name <TAB> comment
The recompiler (ps2xRecomp, [general] symbol_names) uses the base name for the C++ symbol
(base + "_0x<address>") and prints the comment above the function. It does NOT change which
functions are stubbed: that still goes by the Ghidra name, so a map name that equals a runtime
handler name (sceGsSyncV, memclr, ...) keeps the game's own code.

Names:
  - function starts: the map name (map/names.csv)
  - hidden entries named in map/modules/main-entries.csv: that name
  - other entries inside a function: <function>_mid, switch cases <function>_caseN /
    <function>_default (Ghidra's label kinds)
Rerun after renaming in the map; then regenerate (scripts/regen-and-build.sh).
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import bisect
import csv
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else _FFX_ROOT + "")


def ident(s):
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    return s if s and not s[0].isdigit() else "f_" + s


def one_line(s):
    return re.sub(r"\s+", " ", s or "").strip()


names = {int(r["address"], 16): r for r in csv.DictReader(open(ROOT / "map/names.csv", encoding="utf-8"))}
hidden = {int(r["address"], 16): r for r in csv.DictReader(open(ROOT / "map/modules/main-entries.csv", encoding="utf-8"))}
funcs = []
for r in csv.DictReader(open(ROOT / "map/functions.csv", encoding="utf-8")):
    a = int(r["address"], 16)
    funcs.append((a, a + int(r["bytes"] or 0)))
funcs.sort()
starts = [a for a, _ in funcs]


def container(a):
    """(owner start, inside): the function holding a, else the nearest one before it
    (Ghidra sometimes ends a function's decompile before code that still belongs to it)."""
    i = bisect.bisect_right(starts, a) - 1
    if i < 0:
        return None, False
    return funcs[i][0], a < max(funcs[i][1], funcs[i][0] + 4)


out, kinds = [], {"function": 0, "hidden": 0, "mid": 0, "case": 0, "default": 0, "unnamed": 0}
seen = set()
for r in csv.DictReader(open(ROOT / "recomp/functions.csv", encoding="utf-8")):
    a = int(r["Start"], 16)
    if a in seen:
        continue
    seen.add(a)
    label = r["Name"]
    if a in names and names[a]["name"]:
        n = names[a]
        conf = n.get("confidence") or ""
        comment = f"{n['name']} [{n.get('system') or '?'}{', ' + conf if conf else ''}]"
        if n.get("note"):
            comment += " " + one_line(n["note"])
        out.append((a, ident(n["name"]), comment))
        kinds["function"] += 1
        continue
    if a in hidden:
        h = hidden[a]
        comment = f"{h['name']} [entry inside {h['container']}, {h['confidence']}] {one_line(h['note'])}"
        out.append((a, ident(h["name"]), comment))
        kinds["hidden"] += 1
        continue
    c, inside = container(a)
    if c is None or c not in names or not names[c]["name"]:
        kinds["unnamed"] += 1
        continue
    owner = ident(names[c]["name"])
    if label.startswith("caseD_"):
        base, kind = f"{owner}_case{label[6:]}", "case"
    elif label.startswith("default"):
        base, kind = f"{owner}_default", "default"
    else:
        base, kind = f"{owner}_mid", "mid"
    kinds[kind] += 1
    where = "" if inside else ", past the decompiled end"
    out.append((a, base, f"{names[c]['name']} +0x{a - c:x} ({label}{where})"))
# hidden entries (not Ghidra starts; the recompiler may still discover them)
for a, h in hidden.items():
    if a not in seen:
        out.append((a, ident(h["name"]), f"{h['name']} [entry inside {h['container']}, {h['confidence']}] {one_line(h['note'])}"))
        kinds["hidden"] += 1
out.sort()

dest = ROOT / "recomp/symbol-names.tsv"
with open(dest, "w", encoding="utf-8", newline="\n") as f:
    for a, base, comment in out:
        f.write(f"{a:08x}\t{base}\t{comment.replace(chr(9), ' ')}\n")
print(f"{dest}: {len(out)} names", kinds)
