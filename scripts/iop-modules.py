"""Lays out FFX's IOP modules as they sit in IOP RAM, from the disc's IRX files, for
scripts/iop-aot.py (the sound driver and pad/memory card modules compiled ahead of time).
No running game needed: each IRX is loaded at the address the IOP loader gives it
(recomp/iop-dump/modules.txt, name and base) and relocated (R_MIPS_32/26/HI16/LO16).

    python scripts/iop-modules.py <folder with the disc's IRX files> <out dump dir>

Writes <out>/modules.txt, irx_<base>.elf (the IRX) and irx_<base>.ram (the relocated image).
"""
import shutil
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sections(elf):
    shoff, = struct.unpack_from("<I", elf, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", elf, 0x2E)
    return [struct.unpack_from("<10I", elf, shoff + i * shentsize) for i in range(shnum)]


def relocate(elf, base):
    secs = sections(elf)
    # PROGBITS (1) and NOBITS (8) sections are the module's memory (IRX flags are not reliable)
    end = max((s[3] + s[5] for s in secs if s[1] in (1, 8)), default=0)
    image = bytearray(end)
    for name, typ, flags, addr, off, size, *_ in secs:
        if typ == 1:
            image[addr:addr + size] = elf[off:off + size]
    for name, typ, flags, addr, off, size, link, info, align, entsz in secs:
        if typ != 9:  # SHT_REL
            continue
        # IRX relocation offsets are from the start of the module image, not of their section
        rels = [struct.unpack_from("<II", elf, off + 8 * i) for i in range(size // 8)]
        pending_hi = []
        for r_off, r_info in rels:
            kind = r_info & 0xFF
            at = r_off
            word, = struct.unpack_from("<I", image, at)
            if kind == 2:  # R_MIPS_32
                word = (word + base) & 0xFFFFFFFF
            elif kind == 4:  # R_MIPS_26
                word = (word & 0xFC000000) | (((word & 0x3FFFFFF) + (base >> 2)) & 0x3FFFFFF)
            elif kind == 5:  # R_MIPS_HI16: resolved with the next LO16
                pending_hi.append(at)
                continue
            elif kind == 6:  # R_MIPS_LO16
                lo = word & 0xFFFF
                lo_s = lo - 0x10000 if lo & 0x8000 else lo
                for hi_at in pending_hi:
                    hi_word, = struct.unpack_from("<I", image, hi_at)
                    value = ((hi_word & 0xFFFF) << 16) + lo_s + base
                    hi_word = (hi_word & 0xFFFF0000) | (((value + 0x8000) >> 16) & 0xFFFF)
                    struct.pack_into("<I", image, hi_at, hi_word)
                pending_hi = []
                word = (word & 0xFFFF0000) | ((lo + base) & 0xFFFF)
            elif kind == 0:
                continue
            else:
                raise SystemExit(f"relocation type {kind} not handled")
            struct.pack_into("<I", image, at, word)
    return bytes(image)


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    listing = ROOT / "recomp/iop-dump/modules.txt"
    lines = listing.read_text().splitlines()
    for line in lines:
        p = line.split()
        if len(p) < 2:
            continue
        name, base = p[0].split(";")[0], int(p[1], 16)
        elf = (src / name).read_bytes()
        (out / f"irx_{base:06x}.elf").write_bytes(elf)
        (out / f"irx_{base:06x}.ram").write_bytes(relocate(elf, base))
        print(f"{name} at {base:#x}")
    if listing.resolve() != (out / "modules.txt").resolve():
        shutil.copyfile(listing, out / "modules.txt")


if __name__ == "__main__":
    main()
