#!/usr/bin/env python3
"""Code map: overview of the scene (effect) code modules -> map/modules/modules.csv.

The game's run-time code modules are disc folder 0x11; ModuleLoad (0x1cd490) loads the module of
event N (file N) to 0x1B00000 and calls its leading entry table (init, tick, close, ...). Most of
each module is effect data (models, textures, particle programs); the code is a small part.

Columns: module (= event number), bytes, entries (non-zero words of the 16-word entry table),
first_entry, code_lo/code_hi (the 4 KB pages of the code area: the run of pages holding returns
around the entry table's targets), main_calls (distinct main-program functions its code calls),
top_calls (the most-called main-program functions, by our names), scenes (debug strings ending in
_init/_close or starting with scene_, when the module kept them), named (1 when
map/modules/mod_<N>.csv exists), used_by (battle commands whose effect number at record
+0x10/+0x12 is this module: command, item, monmagic1, monmagic2 kernel tables, ids in brackets;
"event <id> wWWeEE" for field scripts that start it (event id = event file / 18), from event-starts.csv).

Effect number = module file: the kernel magic_list (folder 0xd file 0x1c) maps each number to
itself, and the battle effect loader (0x1cbbf0) and ModuleLoad both read the file it gives.

  python -I scripts/map-modules.py [ram dump] [iso]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import importlib.util
import os
import re
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
OUT = f"{ROOT}/map/modules/modules.csv"
BASE, FOLDER = 0x1B00000, 0x11


def main():
    ram = sys.argv[1] if len(sys.argv) > 1 else RAM
    iso = sys.argv[2] if len(sys.argv) > 2 else ISO
    names = {int(r["address"], 16): r["name"] for r in csv.DictReader(open(f"{ROOT}/map/names.csv", encoding="utf-8"))
             if r["name"]}
    starts = {int(r["address"], 16) for r in csv.DictReader(open(f"{ROOT}/map/functions.csv", encoding="utf-8"))}
    ft = FileTable.from_iso(iso)
    first = ft.folder_start(FOLDER)
    used = collections.defaultdict(list)
    spec = importlib.util.spec_from_file_location("cmdeffects", f"{ROOT}/scripts/maptools/cmdeffects.py")
    ce = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ce)
    for group, fno, _ in ce.TABLES:
        d = ce.kfile(fno)
        for cid, rec, tb in ce.records(d, group):
            name = ce.text(d, tb + struct.unpack_from("<H", rec, 0)[0])
            for e in sorted(set(struct.unpack_from("<HH", rec, 0x10))):
                if e:
                    used[e].append(f"{name} [{cid:04x}]")
    PLACES = {}
    pe = f"{ROOT}/map/events/events.csv"
    if os.path.exists(pe):
        for r in csv.DictReader(open(pe, encoding="utf-8")):
            PLACES[int(r["event"])] = r.get("place", "").split(";")[0].strip()
    p = f"{ROOT}/map/modules/event-starts.csv"
    if os.path.exists(p):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            ev = int(r['event_file']) // 18
            place = PLACES.get(ev, "")
            used[int(r["module"])].append(f"event {ev}{' (' + place + ')' if place else ''} w{int(r['worker'], 16):02x}e{int(r['entry'], 16):02x}")
    rows = []
    for n in range(0, 1200):
        raw = ft.read(first + n)
        if raw is None:
            continue
        img = decompress(raw) if is_compressed(raw) else raw
        if len(img) < 0x40 or not BASE <= struct.unpack_from("<I", img, 0)[0] < BASE + len(img):
            continue
        table = [w for w in struct.unpack_from("<16I", img, 0) if BASE <= w < BASE + len(img)]
        words = struct.unpack_from(f"<{len(img) // 4}I", img, 0)
        # code area: the run of 4 KB pages holding returns (jr ra) around the entry table's
        # targets (gaps of one page allowed); the rest of the module is effect data
        ret_pages = {i * 4 // 0x1000 for i, w in enumerate(words) if w == 0x03E00008}
        lo = hi = (min(table) - BASE) // 0x1000
        while lo - 1 in ret_pages or lo - 2 in ret_pages:
            lo -= 1
        while hi + 1 in ret_pages or hi + 2 in ret_pages:
            hi += 1
        code = range(lo * 0x400, min((hi + 1) * 0x400, len(words)))
        calls = collections.Counter()
        for i in code:
            w = words[i]
            if w >> 26 == 3 and (w & 0x3FFFFFF) << 2 in starts:
                calls[(w & 0x3FFFFFF) << 2] += 1
        scenes = sorted({s.decode() for s in re.findall(rb"(?:scene_|[a-z0-9]+_)[a-z0-9_]*(?:init|close)\b", img)})
        rows.append({
            "module": n, "bytes": len(img), "entries": len(table), "first_entry": f"0x{table[0]:08x}",
            "code_lo": f"0x{BASE + lo * 0x1000:08x}", "code_hi": f"0x{BASE + (hi + 1) * 0x1000:08x}",
            "main_calls": len(calls),
            "top_calls": " ".join(names.get(a, f"FUN_{a:x}") for a, _ in calls.most_common(6)),
            "scenes": " ".join(scenes[:8]),
            "named": int(os.path.exists(f"{ROOT}/map/modules/mod_{n}.csv")),
            "used_by": "; ".join(used.get(n, [])[:12]) + (f"; +{len(used[n]) - 12} more" if len(used.get(n, [])) > 12 else ""),
        })
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{sum(1 for r in rows if r['used_by'])} modules have a known user; "
          f"{len(rows)} modules ({sum(r['bytes'] for r in rows) / 1e6:.0f} MB), "
          f"{sum(1 for r in rows if r['scenes'])} with scene names, {sum(r['named'] for r in rows)} named -> {OUT}")


if __name__ == "__main__":
    main()
