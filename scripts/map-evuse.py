#!/usr/bin/env python3
"""Code map: how often the field event scripts call each native function.

Reads every event file (folder 0xc, 'EV01') from the disc image through the file table in an
EE RAM dump, decodes the script code of each one and counts native calls (opcodes 0xB5 call and
0xD8 call-pop-A, 16-bit id operand). Writes map/native-use.csv: id, calls, files.

Event file layout used here: +4 = offset S of the script block. In the block, +0x30 = start of
the code (from S) and +0 = size of the code (end, counted from the code start; every worker's
entries and jump targets fall inside it). Instructions are one opcode byte; opcodes with
bit 7 set carry a 16-bit operand. The code is decoded straight through; every native id found
must be one of the ids in map/event-native.csv (a check that the decode stays in step).

Battle scripts (monster AI) live in other files and are not counted, so a group 7 native with 0
calls here can still be used in battle.

  python scripts/map-evuse.py [ram dump] [iso]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import collections
import csv
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, is_compressed, decompress  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
EVENT_FOLDER = 0xC
OUT = f"{ROOT}/map/native-use.csv"


def event_files(ft):
    starts = sorted(s for f in range(0x1e3) for s in [ft.folder_start(f)] if s is not None)
    first = ft.folder_start(EVENT_FOLDER)
    for k in range(first, min(x for x in starts if x > first)):
        data = ft.read(k)
        if not data:
            continue
        if is_compressed(data):
            try:
                data = decompress(data)
            except ValueError:
                continue
        if data[:4] == b"EV01":
            yield k - first, data


def main():
    ram = sys.argv[1] if len(sys.argv) > 1 else RAM
    iso = sys.argv[2] if len(sys.argv) > 2 else ISO
    valid = {int(r["id"], 16) for r in csv.DictReader(open(f"{ROOT}/map/event-native.csv"))}
    ft = FileTable.from_iso(iso)
    calls, files, bad, nfiles = collections.Counter(), collections.defaultdict(set), 0, 0
    for index, d in event_files(ft):
        nfiles += 1
        s, = struct.unpack_from("<I", d, 4)
        end, = struct.unpack_from("<I", d, s)
        start, = struct.unpack_from("<I", d, s + 0x30)
        p, e = s + start, s + start + end
        while p < e:
            op = d[p]
            if op & 0x80:
                if op in (0xB5, 0xD8):
                    v, = struct.unpack_from("<H", d, p + 1)
                    if v in valid:
                        calls[v] += 1
                        files[v].add(index)
                    else:
                        bad += 1
                p += 3
            else:
                p += 1
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "calls", "files"])
        for v in sorted(valid):
            w.writerow([f"0x{v:04x}", calls[v], len(files[v])])
    print(f"{nfiles} event files, {sum(calls.values())} native calls, {len(calls)} of {len(valid)} ids used,"
          f" {bad} unknown ids -> {OUT}")


if __name__ == "__main__":
    main()
