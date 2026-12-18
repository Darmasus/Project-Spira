"""Generates the FFX record headers from map/structs/<kind>.csv.

    python scripts/struct-gen.py            writes port/ffx_structs.h and scripts/ffx_structs.py

map/structs/<kind>.csv (hand-curated): offset,type,name,meaning,evidence,confidence
  type: u8 s8 u16 s16 u32 s32 u64 s64 f32 ptr (32-bit guest address), T[N], or another
  record's name (PlyData) / array of it (PlyData[18]).
Offsets the code uses (map/structs/fields-<kind>.csv, scripts/struct-fields.py) that no named
field covers become unk_<offset> fields of the size the code reads, with the functions that use
them in the comment. Fields that overlap (a u16 inside a u64 flag word) become a union.
Every named field gets a static_assert on its offset, every record one on its size.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import re
from pathlib import Path

ROOT = Path(_FFX_ROOT + "")
SD = ROOT / "map/structs"

# kind: (C++ name, size, description, how to reach it)
RECORDS = {
    "plydata": ("PlyData", 0x94, "character record in save RAM (ply_data): 18 records, 0 Tidus .. 6 Rikku, then aeons",
                "PlyData(chr) 0x1bd950 = 0x31b8ac + chr*0x94"),
    "saveram": ("SaveRam", 0x64B8, "save-game state block (everything a memory card save holds)",
                "SaveRam() 0x124820 = 0x3162e0"),
    "actor": ("Actor", 0x840, "3D character / object record (field NPCs, party, battle models)",
              "table *0x2fd6e4, count *0x2fd6e8; ev_WorkerActor(worker) = worker +0x9c"),
    "btlchr": ("BtlChr", 0xC40, "battle character record (party 0..0x13, monsters 0x14..0x1e)",
               "BtlObj(id) 0x1b3778 = *0x646360 + id*0xc40; BtlMonster(i) = *0x646364 + i*0xc40"),
}
BASE = {"u8": ("uint8_t", 1), "s8": ("int8_t", 1), "u16": ("uint16_t", 2), "s16": ("int16_t", 2),
        "u32": ("uint32_t", 4), "s32": ("int32_t", 4), "u64": ("uint64_t", 8), "s64": ("int64_t", 8),
        "f32": ("float", 4), "ptr": ("uint32_t", 4)}
UNK = {1: "uint8_t", 2: "uint16_t", 4: "uint32_t", 8: "uint64_t", 16: "uint8_t[16]"}
PYFMT = {"uint8_t": "B", "int8_t": "b", "uint16_t": "H", "int16_t": "h", "uint32_t": "I", "int32_t": "i",
         "uint64_t": "Q", "int64_t": "q", "float": "f"}


def ctype(t, sizes):
    """(element C type, element size, count or None)"""
    m = re.fullmatch(r"(\w+)(?:\[(\d+|0x[0-9a-f]+)\])?", t.strip())
    if not m:
        raise SystemExit(f"bad type {t}")
    base, n = m.group(1), m.group(2)
    count = int(n, 0) if n else None
    if base in BASE:
        c, s = BASE[base]
    elif base in sizes:
        c, s = base, sizes[base]
    else:
        raise SystemExit(f"unknown type {base}")
    return c, s, count


def load(kind, sizes):
    fields = []
    path = SD / f"{kind}.csv"
    if path.exists():
        for r in csv.DictReader(open(path, encoding="utf-8")):
            c, s, n = ctype(r["type"], sizes)
            fields.append({"off": int(r["offset"], 16), "ctype": c, "esize": s, "count": n,
                           "size": s * (n or 1), "name": r["name"], "named": True, "pytype": r["type"],
                           "comment": f"{r['meaning']} [{r['confidence']}; {r['evidence']}]"})
    named = sorted(fields, key=lambda f: f["off"])
    covered = [(f["off"], f["off"] + f["size"]) for f in named]
    ev = SD / f"fields-{kind}.csv"
    unk = []
    if ev.exists():
        for r in csv.DictReader(open(ev, encoding="utf-8")):
            off = int(r["offset"], 16)
            sizes_seen = [int(x) for x in r["size"].split("/") if x]
            if not sizes_seen:
                continue
            size = max(s for s in sizes_seen if s in UNK) if any(s in UNK for s in sizes_seen) else 1
            if off % size:
                size = 1
            if any(a < off + size and off < b for a, b in covered):
                continue
            if any(u["off"] < off + size and off < u["off"] + u["size"] for u in unk):
                continue
            c = UNK[size]
            n = None
            if c.endswith("]"):
                c, n = "uint8_t", 16
            fns = r["functions"].split()[:4]
            unk.append({"off": off, "ctype": c, "esize": 1 if n else size, "count": n, "size": size,
                        "name": f"unk_{off:x}", "named": False, "pytype": f"u{size * 8}" if not n else "u8[16]",
                        "comment": f"used by {', '.join(fns)}{' ...' if int(r['nfunctions']) > 4 else ''} ({r['types']})"})
    return sorted(named + unk, key=lambda f: (f["off"], -f["size"]))


def decl(f):
    arr = f"[{f['count']}]" if f["count"] else ""
    return f"{f['ctype']} {f['name']}{arr};"


def emit_struct(kind, sizes, out, asserts):
    cname, size, desc, reach = RECORDS[kind]
    fields = load(kind, sizes)
    # group overlapping fields
    groups = []
    for f in fields:
        if groups and f["off"] < groups[-1]["end"]:
            g = groups[-1]
            g["fields"].append(f)
            g["end"] = max(g["end"], f["off"] + f["size"])
        else:
            groups.append({"off": f["off"], "end": f["off"] + f["size"], "fields": [f]})
    out.append(f"// {desc}")
    out.append(f"// reach: {reach}")
    out.append(f"struct {cname} {{")
    pos = 0
    for g in groups:
        if g["off"] > pos:
            out.append(f"    uint8_t _pad_{pos:x}[0x{g['off'] - pos:x}];")
        if g["off"] + (g["end"] - g["off"]) > size:
            raise SystemExit(f"{kind}: field at 0x{g['off']:x} runs past the end (0x{size:x})")
        if len(g["fields"]) == 1:
            f = g["fields"][0]
            out.append(f"    {decl(f):<40} // +0x{f['off']:x} {f['comment']}")
        else:
            out.append("    union {")
            for f in g["fields"]:
                lead = f["off"] - g["off"]
                if lead == 0:
                    out.append(f"        {decl(f):<36} // +0x{f['off']:x} {f['comment']}")
                else:
                    out.append(f"        struct {{ uint8_t _lead_{f['off']:x}[0x{lead:x}]; {decl(f)} }}; // +0x{f['off']:x} {f['comment']}")
            out.append("    };")
        pos = g["end"]
    if pos < size:
        out.append(f"    uint8_t _pad_{pos:x}[0x{size - pos:x}];")
    out.append("};")
    asserts.append(f"static_assert(sizeof({cname}) == 0x{size:x}, \"{cname} size\");")
    for f in fields:
        if f["named"]:
            asserts.append(f"static_assert(offsetof({cname}, {f['name']}) == 0x{f['off']:x}, \"{cname}::{f['name']}\");")
    return fields


def main():
    sizes = {RECORDS[k][0]: RECORDS[k][1] for k in RECORDS}
    out, asserts, py = [], [], {}
    for kind in RECORDS:
        fields = emit_struct(kind, sizes, out, asserts)
        out.append("")
        py[RECORDS[kind][0]] = [(f["name"], f["off"], f["pytype"]) for f in fields]
    counts = {RECORDS[k][0]: sum(1 for f in py[RECORDS[k][0]] if not f[0].startswith("unk_")) for k in RECORDS}
    head = f"""// FFX (SLUS-203.12) records, generated by scripts/struct-gen.py from map/structs/*.csv.
// Do not edit: change the CSV files and rerun the script.
// Guest pointers are 32-bit EE addresses (uint32_t); use ffx::guest<T>(rdram, address).
// Named fields per record: {', '.join(f'{k} {v}' for k, v in counts.items())}; unk_<offset> fields are
// offsets the code uses whose meaning is not known yet.
#pragma once
#include <cstddef>
#include <cstdint>

namespace ffx {{

#ifdef _MSC_VER
#pragma warning(push)
#pragma warning(disable : 4201) // anonymous struct in a union (overlapping fields)
#endif
#pragma pack(push, 1)
"""
    tail = f"""#pragma pack(pop)
#ifdef _MSC_VER
#pragma warning(pop)
#endif

{chr(10).join(asserts)}

constexpr uint32_t kSaveRam = 0x3162e0u;       // SaveRam()
constexpr uint32_t kPlyData = 0x31b8acu;       // PlyData(0)
constexpr uint32_t kActorTablePtr = 0x2fd6e4u; // -> Actor[count]
constexpr uint32_t kActorCountPtr = 0x2fd6e8u;
constexpr uint32_t kBtlChrTablePtr = 0x646360u; // -> BtlChr[0x1f] (party 0..0x13, monsters 0x14..)

#if __has_include("runtime/ps2_memory.h")
}} // namespace ffx
#include "runtime/ps2_memory.h"
namespace ffx {{
constexpr uint32_t kGuestMask = PS2_RAM_MASK;   // the port's EE RAM size
#else
constexpr uint32_t kGuestMask = 0x01ffffffu;    // 32 MB retail RAM
#endif
template <class T> inline T *guest(uint8_t *rdram, uint32_t address) {{ return reinterpret_cast<T *>(rdram + (address & kGuestMask)); }}
inline uint32_t guestWord(uint8_t *rdram, uint32_t address) {{ return *guest<uint32_t>(rdram, address); }}
inline SaveRam *saveRam(uint8_t *rdram) {{ return guest<SaveRam>(rdram, kSaveRam); }}
inline PlyData *plyData(uint8_t *rdram, int chr) {{ return chr >= 0 && chr < 18 ? guest<PlyData>(rdram, kPlyData + chr * 0x94u) : nullptr; }}
inline uint32_t actorCount(uint8_t *rdram) {{ return guestWord(rdram, kActorCountPtr); }}
inline Actor *actor(uint8_t *rdram, uint32_t i) {{ uint32_t t = guestWord(rdram, kActorTablePtr); return t && i < actorCount(rdram) ? guest<Actor>(rdram, t + i * 0x840u) : nullptr; }}
inline BtlChr *btlChr(uint8_t *rdram, uint32_t id) {{ uint32_t t = guestWord(rdram, kBtlChrTablePtr); return t && id < 0x1f ? guest<BtlChr>(rdram, t + id * 0xc40u) : nullptr; }}

}} // namespace ffx
"""
    (ROOT / "port/ffx_structs.h").write_text(head + "\n".join(out) + tail, encoding="utf-8", newline="\n")
    lines = ['"""FFX record layouts (generated by scripts/struct-gen.py from map/structs/*.csv).',
             "read(ram, 'Actor', address) -> dict of named fields; ram = bytes of EE RAM from 0.", '"""',
             "import struct", "", f"SIZES = {repr({RECORDS[k][0]: RECORDS[k][1] for k in RECORDS})}",
             "FIELDS = {"]
    for k, v in py.items():
        lines.append(f"    {k!r}: {v!r},")
    lines += ["}", "", "_FMT = " + repr({"u8": "B", "s8": "b", "u16": "H", "s16": "h", "u32": "I", "s32": "i",
                                          "u64": "Q", "s64": "q", "f32": "f", "ptr": "I"}),
              "", "",
              "def read(ram, record, address, unknown=False):",
              "    out = {}",
              "    for name, off, typ in FIELDS[record]:",
              "        if name.startswith('unk_') and not unknown:",
              "            continue",
              "        base, _, n = typ.partition('[')",
              "        n = int(n[:-1], 0) if n else None",
              "        if base in _FMT:",
              "            fmt = '<' + (str(n) if n else '') + _FMT[base]",
              "            v = struct.unpack_from(fmt, ram, address + off)",
              "            out[name] = list(v) if n else v[0]",
              "        else:",
              "            size = SIZES[base]",
              "            out[name] = [read(ram, base, address + off + i * size, unknown) for i in range(n or 1)]",
              "    return out", ""]
    (ROOT / "scripts/ffx_structs.py").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("port/ffx_structs.h:", counts, "plus unk fields;", len(asserts), "static_asserts")


main()
