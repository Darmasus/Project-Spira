#!/usr/bin/env python3
"""Names functions whose whole body forwards to one named function, and save-RAM field accessors.
Run after scripts/map-curated.py and before scripts/map-inventory.py.

Pure wrappers (source "wrapper", confidence high): the body is only a call of one named
function, optionally returning its result. They get the target's name plus "_w".
Repeats until nothing new is found, so wrappers of wrappers are named too.

Save-RAM accessors (source "saveram", confidence high): the body is `x = SaveRam();` followed by a
single read or write of one field at a known offset (map/saveram.md). They are named
SaveRam_Get<Field> / SaveRam_Set<Field>.

Existing names are never replaced."""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import re

ROOT = _FFX_ROOT + r""
NAMES = f"{ROOT}/map/names.csv"
FIELDS = ["address", "name", "system", "note", "source", "confidence"]
SAVERAM_FIELDS = {0x0: "Event", 0x2: "PrevEvent", 0x4: "Map", 0x6: "PrevMap", 0x8: "MapVariant",
                  0xa: "PrevMapVariant", 0xc: "Entrance", 0xd: "PrevEntrance", 0x11: "FadeKind",
                  0x12: "FadeFrames", 0x2a: "Byte2a", 0x2b: "Byte2b"}

rows = {int(r["address"], 16): r for r in csv.DictReader(open(NAMES, newline="", encoding="utf-8"))}
# Derived names are recomputed every run, so they follow renamed targets.
rows = {a: r for a, r in rows.items() if r.get("source") not in ("wrapper", "saveram")}
src = open(f"{ROOT}/recomp/decomp/main.c", encoding="latin1").read()
parts = re.split(r"^== (\S+) @ ([0-9a-f]{8})", src, flags=re.M)
bodies = {}
for i in range(1, len(parts), 3):
    m = re.search(r"\{(.*)\}", parts[i + 2], re.S)
    if m:
        bodies.setdefault(int(parts[i + 1], 16), m.group(1))

DECL = re.compile(r"^(undefined\d*|u?int|u?long|u?short|u?char|byte|bool|float|double|code)\b[^=();]*$")


def statements(body):
    return [s.strip() for s in body.split(";") if s.strip() and not DECL.match(s.strip())]


CALL = r"FUN_00([0-9a-f]{6})\([^;]*\)"
WRAPPER = [re.compile(rf"^{CALL}$"), re.compile(rf"^return {CALL}$"),
           re.compile(rf"^\w+ = (?:\([^)]*\))?{CALL}$")]

added = 0
changed = True
while changed:
    changed = False
    for a, body in bodies.items():
        if a in rows and rows[a].get("name"):
            continue
        st = statements(body)
        target = None
        m = None
        if len(st) == 1:
            m = WRAPPER[0].match(st[0]) or WRAPPER[1].match(st[0])
        elif len(st) == 2:
            if st[1] == "return":
                m = WRAPPER[0].match(st[0])
            elif WRAPPER[2].match(st[0]) and st[1] == "return " + st[0].split(" =")[0]:
                m = WRAPPER[2].match(st[0])
        if m:
            target = int(m.group(1), 16)
        if target is not None and target != a and target in rows and rows[target].get("name"):
            t = rows[target]
            name = t["name"] + "_w"
            if any(r.get("name") == name for r in rows.values()):
                name += f"_{a:x}"
            rows[a] = {"name": name, "system": t.get("system", ""),
                       "note": f"forwards to 0x{target:08x} {t['name']}", "source": "wrapper", "confidence": "high"}
            added += 1
            changed = True
            continue
        # Save-RAM field accessors.
        if len(st) in (2, 3) and re.match(r"^\w+ = (?:\([^)]*\))?FUN_00124820\(\)$", st[0]):
            var = st[0].split(" =")[0]
            get = re.match(rf"^return \*\((\w+) \*\)\({var} \+ (0x[0-9a-f]+|\d+)\)$", st[1])
            put = re.match(rf"^\*\((\w+) \*\)\({var} \+ (0x[0-9a-f]+|\d+)\) = param_1$", st[1])
            off = None
            if get and len(st) == 2:
                kind, off = "Get", int(get.group(2), 0)
            elif put and len(st) == 3 and re.match(r"^return$", st[2]):
                kind, off = "Set", int(put.group(2), 0)
            if off in SAVERAM_FIELDS:
                rows[a] = {"name": f"SaveRam_{kind}{SAVERAM_FIELDS[off]}", "system": "state:saveram",
                           "note": f"{'reads' if kind == 'Get' else 'writes'} save RAM +0x{off:x}",
                           "source": "saveram", "confidence": "high"}
                if any(r.get("name") == rows[a]["name"] for k, r in rows.items() if k != a):
                    rows[a]["name"] += f"_{a:x}"
                added += 1
                changed = True

with open(NAMES, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for a in sorted(rows):
        r = dict(rows[a]); r["address"] = f"0x{a:08x}"
        w.writerow({k: r.get(k, "") for k in FIELDS})
print(f"{added} wrapper / accessor names added; names.csv has {len(rows)} rows")
