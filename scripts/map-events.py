#!/usr/bin/env python3
"""Code map: every field event script (disc folder 0xc, 'EV01') summarised.

Event ids: the script of event N is file 18*N of the folder (slot 3 of the group holds its
map/texture data); area changes and save data name events by N.

Writes
  map/events/events.csv   one row per event (event id, file index): code bytes, workers, entries, native calls,
                          distinct natives, text messages, effect modules it starts (pushi N +
                          00DB), area changes (constant event/entrance pairs before 0011/00AB/
                          010B/010C), battles (constant battle ids before 7002 LaunchBattle),
                          location name ids it sets (00AC/01BC), native group mix
  map/events/workers.csv  one row per worker: kind, entries, bytes, native calls, role (the native
                          group it uses most, see ROLES), top natives
Uses scripts/ev-disasm.py for the format. Location names come from folder 0x12 file 4 section 5
(the in-game location list) when an id is known.

  python -I scripts/map-events.py [ram dump] [iso]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import importlib.util
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


evd = load("evd", f"{ROOT}/scripts/ev-disasm.py")
evu = load("evu", f"{ROOT}/scripts/map-evuse.py")

# native id groups (id >> 12) -> role words; group 0 natives are split by name below
GROUPS = {0: "common", 1: "math", 4: "sg", 5: "chr", 6: "camera", 7: "battle", 8: "map", 9: "mount",
          0xB: "movie", 0xC: "debug", 0xD: "abilitymap"}
TEXT = {"TextSetMessage", "TextOpen", "TextClose", "TextWaitConfirm", "TextWaitConfirmFirst",
        "TextSetPos", "SetStringVariable", "ResolveStringMacro"}
AREA = {0x0011, 0x00AB, 0x010B, 0x010C}


def dict_text(ft, section):
    """Strings of a section of the text dictionary in folder 0x12 file 4."""
    raw = ft.read(ft.folder_start(0x12) + 4)
    d = decompress(raw) if is_compressed(raw) else raw
    s = struct.unpack_from("<8I", d, 0x18)[section]
    n = struct.unpack_from("<H", d, s)[0] // 4
    out = []
    for i in range(n):
        o = s + struct.unpack_from("<H", d, s + 4 * i)[0]
        t = []
        while o < len(d) and d[o]:
            c = d[o]
            if c < 0x30:
                o += 1 if c in (2, 3) else 2
                continue
            t.append(evd.CHARS.get(c, "?"))
            o += 1
        out.append("".join(t))
    return out


def role_of(counter, names):
    """Role of a worker from its native calls."""
    if not counter:
        return "idle"
    by = collections.Counter()
    for nid, c in counter.items():
        nm = names.get(nid, "")
        if nid >> 12 == 0:
            if nm in TEXT or nm.startswith("Text"):
                by["text"] += c
            elif "Splash" in nm:
                by["hud"] += c
            elif any(k in nm for k in ("Sfx", "Sound", "Voice", "Bgm", "Music")):
                by["sound"] += c
            elif any(k in nm for k in ("Move", "Rotation", "Destination", "Turn", "Position", "Yaw",
                                       "Pitch", "Speed", "Gravity", "Navmesh", "Attached")):
                by["move"] += c
            elif any(k in nm for k in ("Motion", "Anim", "Hokan")):
                by["motion"] += c
            elif any(k in nm for k in ("Model", "Load", "Link", "Gfx", "Hidden", "Shadow", "Light")):
                by["object"] += c
            elif any(k in nm for k in ("Flag", "Var", "Party", "Gil", "Item", "Save", "Story")):
                by["state"] += c
            elif any(k in nm for k in ("Fade", "Screen", "Blur", "Room")):
                by["screen"] += c
            elif nm in ("Wait", "WaitForever", "DisableFieldInteraction"):
                continue
            else:
                by["common"] += c
        else:
            by[GROUPS.get(nid >> 12, f"g{nid >> 12:x}")] += c
    return by.most_common(1)[0][0] if by else "idle"


def main():
    ram = sys.argv[1] if len(sys.argv) > 1 else evu.RAM
    iso = sys.argv[2] if len(sys.argv) > 2 else evu.ISO
    ft = FileTable.from_iso(iso)
    names = evd.native_names()
    places = dict_text(ft, 5)
    ev_rows, wk_rows = [], []
    for idx, d in evu.event_files(ft):
        sc = evd.Script(d)
        total = collections.Counter()
        mods, areas, battles, locs = set(), set(), set(), set()
        for wi in sorted(sc.ranges):
            lo, hi = sc.ranges[wi]
            w = sc.workers[wi]
            nat = collections.Counter()
            imms = []
            for off, op, arg in sc.instructions(lo, hi):
                if op in evd.NATIVES:
                    nat[arg] += 1
                    if arg == 0x00DB and imms:
                        mods.add(imms[-1])
                    elif arg in AREA and len(imms) >= 2:
                        areas.add((imms[-2], imms[-1]))
                    elif arg == 0x7002 and len(imms) >= 2:
                        battles.add(imms[-2])
                    elif arg in (0x00AC, 0x01BC) and imms:
                        locs.add(imms[-1])
                if op == 0x2E:
                    imms = imms[-3:] + [arg - 0x10000 if arg & 0x8000 else arg]
                elif op == 0x2D and arg < len(w["ints"]):
                    imms = imms[-3:] + [w["ints"][arg]]
                else:
                    imms = []
            total.update(nat)
            wk_rows.append({
                "event": idx // 18, "worker": f"0x{wi:02x}", "kind": w["kind"], "entries": len(w["entries"]),
                "bytes": hi - lo, "natives": sum(nat.values()), "role": role_of(nat, names),
                "top_natives": " ".join(f"{names.get(n, f'{n:04x}')}x{c}" for n, c in nat.most_common(5)),
            })
        # place names from the script block's location table (+0x1e = count | 0x8000, +0x28 = offset of
        # u16 ids; LocationNameFromMap 0x148708 picks entry i), or a single id in +0x1e
        sb = sc.s
        v1e = struct.unpack_from("<H", d, sb + 0x1e)[0]
        if v1e & 0x8000:
            toff = struct.unpack_from("<I", d, sb + 0x28)[0]
            maplocs = [struct.unpack_from("<H", d, sb + toff + 2 * i)[0] for i in range(v1e & 0x7FFF)]
        else:
            maplocs = [v1e]
        groups = collections.Counter()
        for nid, c in total.items():
            groups[GROUPS.get(nid >> 12, f"g{nid >> 12:x}")] += c
        ev_rows.append({
            "event": idx // 18, "event_file": idx, "code_bytes": sc.code_end - sc.code, "workers": len(sc.workers),
            "entries": sum(len(w["entries"]) for w in sc.workers), "native_calls": sum(total.values()),
            "distinct_natives": len(total), "text_messages": sc.text_count,
            "modules": " ".join(map(str, sorted(mods))),
            "area_changes": " ".join(f"{e}:{n}" for e, n in sorted(areas)),
            "battles": " ".join(f"{b:#06x}" for b in sorted(battles)),
            "place": "; ".join(dict.fromkeys(f"{places[i] if i < len(places) else '?'}" for i in maplocs if i)),
            "place_ids": " ".join(str(i) for i in maplocs),
            "locations": "; ".join(f"{i} {places[i] if i < len(places) else '?'}" for i in sorted(locs)),
            "groups": " ".join(f"{g}:{c}" for g, c in groups.most_common(6)),
        })
    out = f"{ROOT}/map/events"
    os.makedirs(out, exist_ok=True)
    for fn, rows in (("events.csv", ev_rows), ("workers.csv", wk_rows)):
        with open(f"{out}/{fn}", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with open(f"{out}/locations.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "name"])
        for i, p in enumerate(places):
            w.writerow([i, p])
    roles = collections.Counter(r["role"] for r in wk_rows)
    print(f"{len(ev_rows)} event files, {len(wk_rows)} workers; roles {dict(roles.most_common())}; "
          f"{sum(1 for r in ev_rows if r['modules'])} start modules, "
          f"{sum(1 for r in ev_rows if r['battles'])} launch battles, "
          f"{sum(1 for r in ev_rows if r['area_changes'])} change area -> {out}")


if __name__ == "__main__":
    main()
