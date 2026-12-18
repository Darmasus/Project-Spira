"""Lists boot-ELF instructions that access the given hardware register range
through a lui/offset pair, grouped by containing function.

Usage: python find-mmio-refs.py <elf> <functions.csv> <lo hex> <hi hex>
"""
import bisect
import csv
import struct
import sys


def main():
    elf, functions_csv = sys.argv[1], sys.argv[2]
    lo, hi = int(sys.argv[3], 16), int(sys.argv[4], 16)
    data = open(elf, "rb").read()
    phoff = struct.unpack_from("<I", data, 28)[0]
    phnum = struct.unpack_from("<H", data, 44)[0]
    rows = sorted((int(r["Start"], 16), int(r["End"], 16), r["Name"]) for r in csv.DictReader(open(functions_csv)))
    starts = [r[0] for r in rows]
    hits = {}
    for p in range(phnum):
        ptype, off, vaddr, _, filesz, _, flags, _ = struct.unpack_from("<IIIIIIII", data, phoff + 32 * p)
        if ptype != 1 or not flags & 1:
            continue
        lui = {}
        for i in range(0, filesz - 3, 4):
            pc = vaddr + i
            w = struct.unpack_from("<I", data, off + i)[0]
            op, rs, rt, imm = w >> 26, (w >> 21) & 31, (w >> 16) & 31, w & 0xFFFF
            simm = imm - 0x10000 if imm & 0x8000 else imm
            if op == 0x0F:
                lui[rt] = (imm << 16, pc)
                continue
            target = None
            if rs in lui and pc - lui[rs][1] < 0x100:
                if op in (0x09, 0x08):  # addiu/addi
                    target = (lui[rs][0] + simm) & 0xFFFFFFFF
                elif op == 0x0D:  # ori
                    target = lui[rs][0] | imm
                elif op in (0x20, 0x21, 0x23, 0x24, 0x25, 0x27, 0x28, 0x29, 0x2B, 0x37, 0x3F, 0x1E, 0x1F, 0x31, 0x39):
                    target = (lui[rs][0] + simm) & 0xFFFFFFFF
            if target is not None and lo <= target <= hi:
                k = bisect.bisect_right(starts, pc) - 1
                name = rows[k][2] if k >= 0 and rows[k][0] <= pc < rows[k][1] else "?"
                hits.setdefault(name, []).append((pc, target, op))
            if op not in (0x0F,) and rt in lui and op in (0x09, 0x08, 0x0D, 0x23, 0x20, 0x21, 0x24, 0x25, 0x27):
                if not (op in (0x09, 0x08, 0x0D) and rs == rt):
                    lui.pop(rt, None)
    for name, refs in sorted(hits.items(), key=lambda kv: kv[1][0][0]):
        print(name, " ".join(f"{pc:x}->{t:x}" for pc, t, _ in refs[:12]), "..." if len(refs) > 12 else "")


if __name__ == "__main__":
    main()
