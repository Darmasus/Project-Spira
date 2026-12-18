#!/usr/bin/env python3
"""Event script disassembler (field event files, disc folder 0xc, 'EV01').

  python -I scripts/ev-disasm.py <event file index> [options]
    --list            write the full listing (default: recomp/events/ev_<N>.txt, or --out)
    --worker W        only worker W (listing and summary)
    --out PATH        listing path
    --summary         per worker and entry: size, natives called, workers called/requested
                      (default when --list is not given)

File layout (read from the VM, see map/event-vm.md): EV01 header +4 = block S. Block (offsets from
S): +0x00 code size (end, counted from the code start), +0x30 code start, +0x34 u16 worker count, +0x38 u32 offsets of the worker
records. Worker record (0x34 bytes): +0 u16 kind, +2 u16 variables, +4 u16 int constants, +6 u16
float constants, +8 u16 entries, +0xa u16 jump targets, +0x14 variable table (8 bytes each:
descriptor, array length; descriptor >> 28 == 6 for floats), +0x18 int constants, +0x1c float
constants, +0x20 entry table, +0x24 jump table (u32 offsets from the code start).
Instructions are one opcode byte; bit 7 set means a 16-bit operand follows and the VM sees opcode
& 0x7f. Jumps (0x30-0x32, 0x55-0x57) take a jump-table index of the current worker; 0x33 calls
worker <operand>'s entry 0; natives (0x35 call, 0x58 call and keep the result) take the native id.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import argparse
import collections
import csv
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
EVENT_FOLDER = 0xC

OPS = {
    0x00: "nop", 0x01: "lor", 0x02: "land", 0x03: "or", 0x04: "xor", 0x05: "and", 0x06: "eq",
    0x07: "ne", 0x08: "gtu", 0x09: "geu", 0x0a: "gt", 0x0b: "ge", 0x0c: "ltu", 0x0d: "leu",
    0x0e: "lt", 0x0f: "le", 0x10: "btst", 0x11: "btstn", 0x12: "shl", 0x13: "sar", 0x14: "add",
    0x15: "sub", 0x16: "mul", 0x17: "div", 0x18: "mod", 0x19: "not", 0x1a: "fneg", 0x1c: "bnot",
    0x1d: "nop1d", 0x1e: "nop1e", 0x1f: "pushv", 0x20: "setv", 0x21: "setv2", 0x22: "pushvi",
    0x23: "setvi", 0x24: "setvi2", 0x25: "popf", 0x26: "pushf", 0x27: "pushva", 0x28: "pushA",
    0x29: "pushB", 0x2a: "popA", 0x2b: "dup", 0x2c: "popB", 0x2d: "pushic", 0x2e: "pushi",
    0x2f: "pushfc", 0x30: "jmp", 0x31: "jnzA", 0x32: "jzA", 0x33: "call", 0x34: "ret",
    0x35: "natr", 0x36: "req", 0x37: "reqws", 0x38: "reqwe", 0x39: "req39", 0x3a: "req3a",
    0x3b: "req3b", 0x3c: "end", 0x3d: "end3d", 0x3e: "end3e", 0x3f: "end3f", 0x40: "evslot",
    0x45: "req45", 0x46: "req46", 0x47: "req47", 0x48: "req48", 0x49: "req49",
    0x4a: "reqws4a", 0x4b: "reqws4b", 0x4c: "reqws4c", 0x4d: "reqws4d", 0x4e: "reqws4e",
    0x4f: "reqwe4f", 0x50: "reqwe50", 0x51: "reqwe51", 0x52: "reqwe52", 0x53: "reqwe53",
    0x54: "end54", 0x55: "popjmp", 0x56: "popjnz", 0x57: "popjz", 0x58: "nat",
    0x75: "pushsys", 0x76: "nop76", 0x77: "wait77", 0x78: "wait78", 0x79: "op79", 0x7a: "op7a",
}
for i in range(4):
    OPS[0x59 + i] = f"popI{i}"
    OPS[0x67 + i] = f"pushI{i}"
for i in range(10):
    OPS[0x5d + i] = f"popF{i}"
    OPS[0x6b + i] = f"pushF{i}"
JUMPS = {0x30, 0x31, 0x32, 0x55, 0x56, 0x57}
# game text: 30-39 digits, 3a-4f ASCII ' '..'/' and ':'..'?', 50-69 A-Z, 70-89 a-z; 01-2f are control
# codes (02/03 line breaks, the others take one parameter byte)
CHARS = {0x30 + i: c for i, c in enumerate("0123456789 !\"#$%&'()*+,-./:;<=>?")}
CHARS.update({0x50 + i: chr(65 + i) for i in range(26)})
CHARS.update({0x70 + i: chr(97 + i) for i in range(26)})
TEXT_NATIVES = {0x0064}  # TextSetMessage(window, message)
NATIVES = {0x35, 0x58}


def read_event(index, ram=RAM, iso=ISO):
    ft = FileTable.from_iso(iso)
    raw = ft.read(ft.folder_start(EVENT_FOLDER) + index)
    if not raw:
        raise SystemExit(f"event file {index}: empty")
    data = decompress(raw) if is_compressed(raw) else raw
    if data[:4] != b"EV01":
        raise SystemExit(f"event file {index}: not EV01")
    return data


class Script:
    def __init__(self, d):
        self.d = d
        self.s = s = struct.unpack_from("<I", d, 4)[0]
        self.code = s + struct.unpack_from("<I", d, s + 0x30)[0]
        self.code_end = self.code + struct.unpack_from("<I", d, s)[0]
        n = struct.unpack_from("<H", d, s + 0x34)[0]
        self.workers = []
        for i in range(n):
            o = s + struct.unpack_from("<I", d, s + 0x38 + 4 * i)[0]
            kind, nvar, nint, nflt, nent, njmp = struct.unpack_from("<6H", d, o)
            var_t, int_t, flt_t, ent_t, jmp_t = struct.unpack_from("<5I", d, o + 0x14)
            self.workers.append({
                "kind": kind, "vars": [struct.unpack_from("<II", d, s + var_t + 8 * k) for k in range(nvar)],
                "ints": [struct.unpack_from("<i", d, s + int_t + 4 * k)[0] for k in range(nint)],
                "floats": [struct.unpack_from("<f", d, s + flt_t + 4 * k)[0] for k in range(nflt)],
                "entries": [struct.unpack_from("<I", d, s + ent_t + 4 * k)[0] for k in range(nent)],
                "jumps": [struct.unpack_from("<I", d, s + jmp_t + 4 * k)[0] for k in range(njmp)],
            })
        # code range of each worker: from its lowest entry to the next worker's lowest entry
        starts = sorted((min(w["entries"]), i) for i, w in enumerate(self.workers) if w["entries"])
        self.ranges = {}
        for k, (lo, i) in enumerate(starts):
            hi = starts[k + 1][0] if k + 1 < len(starts) else self.code_end - self.code
            self.ranges[i] = (lo, hi)
        # text table (EV01 header +8): 8-byte records, u16 offset of each string from the table
        self.text_at = struct.unpack_from("<I", d, 8)[0]
        first = struct.unpack_from("<H", d, self.text_at)[0] if 0 < self.text_at < len(d) - 8 else 0
        self.text_count = first // 8 if first % 8 == 0 else 0

    def text(self, i, limit=70):
        """Message i of the event's text table, control codes dropped (03 -> ' / ', 12 -> '<v>')."""
        if not 0 <= i < self.text_count:
            return None
        d, p = self.d, self.text_at + struct.unpack_from("<H", self.d, self.text_at + 8 * i)[0]
        out = []
        while p < len(d) and d[p] and len("".join(out)) < limit:
            c = d[p]
            if c in (2, 3):
                out.append(" / ")
            elif c < 0x30:
                if c == 0x12:
                    out.append("<v>")
                p += 1  # one parameter byte
            else:
                out.append(CHARS.get(c, "?"))
            p += 1
        return "".join(out).strip(" /")

    def instructions(self, lo, hi):
        """(offset from code start, opcode & 0x7f, operand or None) for the code range [lo, hi)."""
        d, p, e = self.d, self.code + lo, self.code + hi
        while p < e:
            op = d[p]
            if op & 0x80:
                yield p - self.code, op & 0x7F, struct.unpack_from("<H", d, p + 1)[0]
                p += 3
            else:
                yield p - self.code, op, None
                p += 1


def native_names():
    names = {}
    for r in csv.DictReader(open(f"{ROOT}/map/native-names.csv", encoding="utf-8")):
        names[int(r["id"], 16)] = r["name"].removeprefix("ev_")
    return names


def operand_text(w, op, arg, nat, labels):
    if arg is None:
        return ""
    if op in NATIVES:
        return f"{arg:04x} {nat.get(arg, '?')}"
    if op in JUMPS:
        t = w["jumps"][arg] if arg < len(w["jumps"]) else None
        return labels.get(t, f"j{arg}") if t is not None else f"j{arg} (out of range)"
    if op == 0x2d:
        return f"{w['ints'][arg]}" if arg < len(w["ints"]) else f"ic{arg}?"
    if op == 0x2f:
        return f"{w['floats'][arg]:g}" if arg < len(w["floats"]) else f"fc{arg}?"
    if op == 0x2e:
        return str(arg - 0x10000 if arg & 0x8000 else arg)
    if op in (0x1f, 0x20, 0x21, 0x22, 0x23, 0x24, 0x27):
        if arg < len(w["vars"]):
            desc, n = w["vars"][arg]
            return f"v{arg:03x}" + ("f" if desc >> 28 == 6 else "") + (f"[{n}]" if n > 1 else "") + f" ({desc:08x})"
        return f"v{arg:03x}?"
    if op == 0x33:
        return f"w{arg:02x}"
    return f"{arg:#x}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("index", type=int)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--worker", type=int)
    ap.add_argument("--out")
    a = ap.parse_args()
    sc = Script(read_event(a.index))
    nat = native_names()
    workers = [a.worker] if a.worker is not None else sorted(sc.ranges)
    print(f"event file {a.index}: {len(sc.d)} bytes, code {sc.code_end - sc.code} bytes, "
          f"{len(sc.workers)} workers")
    if a.list:
        out = a.out or f"{ROOT}/recomp/events/ev_{a.index}.txt"
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            for wi in workers:
                w, (lo, hi) = sc.workers[wi], sc.ranges[wi]
                labels = {t: f"w{wi:02x}j{k}" for k, t in enumerate(w["jumps"])}
                entries = collections.defaultdict(list)
                for k, t in enumerate(w["entries"]):
                    entries[t].append(f"w{wi:02x}e{k:02x}")
                f.write(f"\n==== worker {wi:02x} kind {w['kind']} entries {len(w['entries'])} "
                        f"jumps {len(w['jumps'])} code {lo:#x}-{hi:#x}\n")
                last_imm = None
                for off, op, arg in sc.instructions(lo, hi):
                    note = ""
                    if op in NATIVES and arg in TEXT_NATIVES and last_imm is not None:
                        t = sc.text(last_imm)
                        note = f'  ; "{t}"' if t is not None else ""
                    last_imm = arg if op == 0x2e else None
                    if off in entries:
                        f.write(f"\n{' '.join(entries[off])}:\n")
                    if off in labels and off not in entries:
                        f.write(f"{labels[off]}:\n")
                    f.write(f"  {off:07x}  {OPS.get(op, f'op{op:02x}'):8} {operand_text(w, op, arg, nat, labels)}{note}\n")
        print(f"listing -> {out}")
    if a.summary or not a.list:
        for wi in workers:
            w, (lo, hi) = sc.workers[wi], sc.ranges[wi]
            ents = sorted(set(w["entries"])) + [hi]
            print(f"\nworker {wi:02x} kind {w['kind']}: {hi - lo} bytes, {len(w['entries'])} entries, "
                  f"{len(w['jumps'])} jumps")
            for k, t in enumerate(w["entries"]):
                nxt = min(x for x in ents if x > t)
                natc, calls, reqs, prev = collections.Counter(), collections.Counter(), collections.Counter(), []
                msgs = []
                for off, op, arg in sc.instructions(t, nxt):
                    if op in NATIVES:
                        natc[nat.get(arg, f"{arg:04x}")] += 1
                        if arg in TEXT_NATIVES and prev and prev[-1][0] == 0x2e and prev[-1][1] not in msgs:
                            msgs.append(prev[-1][1])
                    elif op == 0x33:
                        calls[f"w{arg:02x}"] += 1
                    elif op in (0x36, 0x37, 0x38) or 0x45 <= op <= 0x53:
                        # request: worker and entry are pushed before the op (immediates when constant)
                        imm = [x for o, x in prev[-3:] if o == 0x2e]
                        if len(imm) >= 2:
                            reqs[f"w{imm[-2]:02x}e{imm[-1]:02x}"] += 1
                        else:
                            reqs["?"] += 1
                    prev.append((op, arg))
                top = ", ".join(f"{n}x{c}" for n, c in natc.most_common(8))
                extra = (f" | calls {dict(calls)}" if calls else "") + (f" | req {dict(reqs)}" if reqs else "")
                if msgs:
                    extra += " | text " + "; ".join(f"{i}:{(sc.text(i, 40) or '?')}" for i in msgs[:4])
                print(f"  e{k:02x} @{t:#08x} {nxt - t:7d}B: {top}{extra}")


if __name__ == "__main__":
    main()
