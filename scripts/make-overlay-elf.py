"""Wraps a code module dumped from EE RAM in a minimal ELF so Ghidra and
PS2Recomp can process it like the boot executable.

Usage: python make-overlay-elf.py <ram dump> <base hex> <size hex> <out.elf> [entry hex]

The module is one PT_LOAD segment at its run address with a single
executable .text section; e_flags are copied from the boot ELF.
"""
import struct
import sys

BOOT_ELF = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "extracted" / "SLUS_203.12")


def write_elf(image, base, entry, out_path):
    """Writes image (the module as it sits in RAM from base) as a minimal ELF."""
    size = len(image)
    boot = open(BOOT_ELF, "rb").read(52)
    e_flags = struct.unpack_from("<I", boot, 36)[0]
    shstrtab = b"\0.text\0.shstrtab\0"
    ehsize, phentsize, shentsize = 52, 32, 40
    ph_off = ehsize
    data_off = 0x1000
    shstr_off = data_off + size
    sh_off = (shstr_off + len(shstrtab) + 3) & ~3

    out = bytearray()
    out += b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)  # ELF32, LE, version 1
    out += struct.pack("<HHIIIIIHHHHHH", 2, 8, 1, entry, ph_off, sh_off, e_flags,
                       ehsize, phentsize, 1, shentsize, 3, 2)
    # PT_LOAD, RWX
    out += struct.pack("<IIIIIIII", 1, data_off, base, base, size, size, 7, 0x10)
    out += bytes(data_off - len(out))
    out += image
    out += shstrtab
    out += bytes(sh_off - len(out))
    out += bytes(shentsize)  # null section
    # .text: PROGBITS, ALLOC|EXECINSTR
    out += struct.pack("<IIIIIIIIII", 1, 1, 6, base, data_off, size, 0, 0, 16, 0)
    # .shstrtab
    out += struct.pack("<IIIIIIIIII", 7, 3, 0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    open(out_path, "wb").write(out)
    print(f"{out_path}: base 0x{base:x} size 0x{size:x} entry 0x{entry:x} flags 0x{e_flags:x}")


def main():
    ram_path, base, size, out_path = sys.argv[1], int(sys.argv[2], 16), int(sys.argv[3], 16), sys.argv[4]
    entry = int(sys.argv[5], 16) if len(sys.argv) > 5 else base
    ram = open(ram_path, "rb").read()
    image = ram[base:base + size]
    if len(image) != size:
        sys.exit("dump too small for the requested range")
    write_elf(image, base, entry, out_path)


if __name__ == "__main__":
    main()
