"""Collects the fields of FFX's main records from the Ghidra decompile.

Kinds: actor (0x840 bytes, table *0x2fd6e4), btlchr (battle chr record, 0xc40 bytes,
*0x646360 / *0x646364) and saveram (0x3162e0, fixed address).

How a pointer is known to be a record: it comes from a getter (BtlObj, BtlMonster, the actor
table base, ev_WorkerActor, ...), from stepping through a table, or it is a parameter that
callers pass a known record to (propagated over the call graph until nothing changes).
Every *(T *)(p + off), p[i] and &p->off use on such a pointer is a field use; save RAM uses
are the DAT_ globals inside 0x3162e0..+0x64b8.

Writes map/structs/fields-<kind>.csv: offset,size,types,reads,writes,functions,example
Usage: struct-fields.py [--verbose]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import re
import sys
from pathlib import Path

ROOT = Path(_FFX_ROOT + "")
OUT = ROOT / "map/structs"
VERBOSE = "--verbose" in sys.argv

KINDS = {"actor": 0x840, "btlchr": 0xC40, "saveram": 0x64B8, "plydata": 0x94}
SAVERAM = 0x3162E0

names = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(ROOT / "map/names.csv", encoding="utf-8"))}
by_name = {v: k for k, v in names.items()}

# getters: function -> kind of the pointer it returns
RET = {
    by_name["BtlObj"]: "btlchr",        # ids < 0x1f; weapon records (0x50) above: see WEAPON_SAFE
    by_name["BtlMonster"]: "btlchr",
    by_name["ev_WorkerActor"]: "actor",
    by_name["ChrOrWorkerActor"]: "actor",
    by_name["PlyData"]: "plydata",
}
SAVERAM_FN = by_name.get("SaveRam")
if SAVERAM_FN:
    RET[SAVERAM_FN] = "saveram"

TABLE_BASE = {"DAT_002fd6e4": ("actor", 0x840), "DAT_00646360": ("btlchr", 0xC40), "DAT_00646364": ("btlchr", 0xC40)}

SIZES = {"char": 1, "byte": 1, "undefined1": 1, "bool": 1, "uchar": 1, "sbyte": 1,
         "short": 2, "ushort": 2, "undefined2": 2, "word": 2,
         "int": 4, "uint": 4, "undefined4": 4, "float": 4, "dword": 4, "undefined3": 3,
         "long": 8, "ulong": 8, "undefined8": 8, "longlong": 8, "ulonglong": 8, "double": 8, "qword": 8,
         "undefined16": 16, "longlong16": 16}


def tsize(t):
    t = t.strip()
    if t.endswith("*"):
        return 4
    return SIZES.get(t.replace("unsigned ", "u").replace("signed ", ""), 0)


# ---- parse the dump
funcs = {}
text = open(ROOT / "recomp/decomp/main.c", encoding="utf-8", errors="replace").read()
for part in re.split(r"(?m)^== ", text)[1:]:
    head, _, rest = part.partition("\n")
    m = re.match(r"(\S+) @ ([0-9a-f]+)", head)
    if not m:
        continue
    addr = int(m.group(2), 16)
    sig = re.search(r"(?m)^(\S.*?)\b(FUN_[0-9a-f]+|entry|thunk_FUN_[0-9a-f]+|\w+)\((.*?)\)\s*$", rest)
    params = []
    if sig:
        for p in sig.group(3).split(","):
            p = p.strip()
            pm = re.match(r"(.*?)(\w+)$", p)
            if pm and pm.group(2) != "void":
                params.append((pm.group(1).strip(), pm.group(2)))
    body_at = rest.find("{")
    body = rest[body_at:] if body_at >= 0 else ""
    decl = {}
    for dm in re.finditer(r"(?m)^  ([A-Za-z_][\w ]*?\s*\*?)\s*(\w+)(?:\s*\[\d+\])?;", body[:4000]):
        decl[dm.group(2)] = dm.group(1).strip()
    for t, n in params:
        decl[n] = t
    funcs[addr] = {"params": params, "body": body, "decl": decl}

CALL = re.compile(r"\b(?:FUN_|func_0x)([0-9a-f]{8})\(")


def call_args(body, start):
    """Arguments of the call whose '(' is at start (top-level commas)."""
    depth, args, cur, i = 0, [], "", start
    while i < len(body):
        c = body[i]
        if c == "(":
            depth += 1
            if depth == 1:
                i += 1
                continue
        elif c == ")":
            depth -= 1
            if depth == 0:
                args.append(cur.strip())
                return args, i
        elif c == "," and depth == 1:
            args.append(cur.strip())
            cur = ""
            i += 1
            continue
        cur += c
        i += 1
    return args, i


CAST = re.compile(r"^\((?:[\w ]+\s*\*?)\)\s*")


def bare(expr):
    e = expr.strip()
    while True:
        m = CAST.match(e)
        if not m:
            break
        e = e[m.end():].strip()
    return e


param_kind = {}      # (addr, index) -> kind
ret_kind = dict(RET)
conflicts = collections.Counter()


def typed_vars(addr):
    f = funcs[addr]
    tv = {}
    for i, (_, n) in enumerate(f["params"]):
        k = param_kind.get((addr, i))
        if k:
            tv[n] = k
    body = f["body"]
    # assignments in source order, a few passes for chains
    for _ in range(3):
        for m in re.finditer(r"(?m)^\s*(\w+) = (.+?);\s*$", body):
            v, rhs = m.group(1), m.group(2)
            r = bare(rhs)
            cm = re.match(r"(?:FUN_|func_0x)([0-9a-f]{8})\(", r)
            if cm and int(cm.group(1), 16) in ret_kind:
                tv[v] = ret_kind[int(cm.group(1), 16)]
                continue
            for base, (kind, stride) in TABLE_BASE.items():
                if re.fullmatch(rf"{base}(?: \+ .*\* 0x{stride:x})?|.*\* 0x{stride:x} \+ {base}", r):
                    tv[v] = kind
            sm = re.fullmatch(r"(\w+)(?: \+ (0x[0-9a-f]+))?", r)
            if sm and sm.group(1) in tv and v != sm.group(1):
                step = int(sm.group(2), 16) if sm.group(2) else 0
                if step in (0, KINDS[tv[sm.group(1)]]):
                    tv[v] = tv[sm.group(1)]
    return tv


def propagate():
    changed = False
    for addr, f in funcs.items():
        tv = typed_vars(addr)
        if not tv:
            continue
        body = f["body"]
        for m in CALL.finditer(body):
            callee = int(m.group(1), 16)
            if callee not in funcs:
                continue
            args, _ = call_args(body, m.end() - 1)
            for i, a in enumerate(args):
                b = bare(a)
                if b in tv:
                    old = param_kind.get((callee, i))
                    if old is None:
                        param_kind[(callee, i)] = tv[b]
                        changed = True
                    elif old != tv[b]:
                        conflicts[(callee, i)] += 1
        rm = re.findall(r"return ([^;]+);", body)
        if rm and all(bare(x) in tv for x in rm):
            k = {tv[bare(x)] for x in rm}
            if len(k) == 1 and addr not in ret_kind:
                ret_kind[addr] = k.pop()
                changed = True
    return changed


for it in range(12):
    if not propagate():
        break
# drop parameters that got two kinds
for key in list(param_kind):
    if conflicts[key]:
        del param_kind[key]

uses = {k: collections.defaultdict(lambda: {"types": collections.Counter(), "r": 0, "w": 0, "fn": collections.Counter(), "ex": ""}) for k in KINDS}


def add(kind, off, typ, write, addr, line):
    if not (0 <= off < KINDS[kind]):
        return
    u = uses[kind][off]
    u["types"][typ] += 1
    u["w" if write else "r"] += 1
    u["fn"][names.get(addr, f"0x{addr:x}")] += 1
    if not u["ex"]:
        u["ex"] = line.strip()[:120]


def num(s):
    return int(s, 16) if s.startswith("0x") else int(s)


for addr, f in funcs.items():
    tv = typed_vars(addr)
    body = f["body"]
    for line in body.splitlines():
        for v, kind in tv.items():
            if v not in line:
                continue
            vt = f["decl"].get(v, "")
            scale = tsize(vt[:-1]) if vt.endswith("*") and vt[:-1].strip() not in ("undefined", "void") else 1
            for m in re.finditer(rf"\*\((\w[\w ]*?\s*\*?) \*\)\((\([\w ]+\s*\*?\))?{v} \+ (0x[0-9a-f]+|\d+)\)", line):
                write = re.match(r"\s*=[^=]", line[m.end():]) is not None
                cast = m.group(2) or ""
                # p + n on a typed pointer counts elements; (int)p + n counts bytes
                k = 1 if (cast and "*" not in cast) else (tsize(cast.strip("() ")[:-1]) if cast else scale) or 1
                add(kind, num(m.group(3)) * k, m.group(1), write, addr, line)
            for m in re.finditer(rf"\*\((\w[\w ]*?\s*\*?) \*\){v}\b(?! \+)", line):
                write = re.match(r"\s*=[^=]", line[m.end():]) is not None
                add(kind, 0, m.group(1), write, addr, line)
            t = f["decl"].get(v, "")
            if t.endswith("*"):
                el = tsize(t[:-1])
                if el:
                    for m in re.finditer(rf"\b{v}\[(0x[0-9a-f]+|\d+)\]", line):
                        write = re.match(r"\s*=[^=]", line[m.end():]) is not None
                        add(kind, num(m.group(1)) * el, t[:-1].strip(), write, addr, line)
    # save RAM globals
    for line in body.splitlines():
        for m in re.finditer(r"(\*\((\w[\w ]*?\s*\*?) \*\))?&?_?DAT_(00316[0-9a-f]{3}|0031[7-9a-c][0-9a-f]{3})\b", line):
            a = int(m.group(3), 16)
            if SAVERAM <= a < SAVERAM + KINDS["saveram"]:
                write = re.match(r"\s*=[^=]", line[m.end():]) is not None
                add("saveram", a - SAVERAM, m.group(2) or "?", write, addr, line)

OUT.mkdir(parents=True, exist_ok=True)
for kind, fields in uses.items():
    rows = []
    for off in sorted(fields):
        u = fields[off]
        sizes = sorted({tsize(t) for t in u["types"] if tsize(t)})
        rows.append({"offset": f"0x{off:x}", "size": "/".join(map(str, sizes)),
                     "types": " ".join(f"{t}:{c}" for t, c in u["types"].most_common(3)),
                     "reads": u["r"], "writes": u["w"],
                     "functions": " ".join(n for n, _ in u["fn"].most_common(6)),
                     "nfunctions": len(u["fn"]), "example": u["ex"]})
    with open(OUT / f"fields-{kind}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["offset", "size", "types", "reads", "writes", "nfunctions", "functions", "example"])
        w.writeheader()
        w.writerows(rows)
    print(f"{kind}: {len(rows)} offsets used")
kinds_n = collections.Counter(param_kind.values())
print("typed parameters:", dict(kinds_n), "getters:", collections.Counter(ret_kind.values()), "conflicting params dropped:", len([k for k in conflicts]))
