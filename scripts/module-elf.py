#!/usr/bin/env python3
"""Extracts a scene (effect) code module from the disc and wraps it as an ELF for Ghidra.

The game's run-time code modules sit in disc folder 0x11; ModuleLoad (0x1cd490) reads the module
of event N (file N of the folder) to 0x1B00000 and calls the entries of its leading table. This
writes <out dir>/mod_<N>.bin (the decompressed image) and <out dir>/MOD_<N>.elf (one RWX segment
at 0x1B00000, entry = the table's first word), the same ELF layout make-overlay-elf.py makes from
a RAM dump.

  python -I scripts/module-elf.py <module number> <out dir> [ram dump] [iso]
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import os
import struct
import sys

ROOT = _FFX_ROOT + r""
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402

RAM = f"{ROOT}/recomp/overlay/ram_at_missing.bin"
ISO = f"{ROOT}/Final Fantasy X (USA).iso"
BOOT_ELF = f"{ROOT}/extracted/SLUS_203.12"
MODULE_FOLDER, BASE = 0x11, 0x1B00000


def module_image(number, ram=RAM, iso=ISO):
    ft = FileTable.from_iso(iso)
    raw = ft.read(ft.folder_start(MODULE_FOLDER) + number)
    if raw is None:
        raise SystemExit(f"module {number}: no such file")
    image = decompress(raw) if is_compressed(raw) else raw
    head = struct.unpack_from("<I", image, 0)[0]
    if not BASE <= head < BASE + len(image):
        raise SystemExit(f"module {number}: not a code module (first word {head:#x})")
    return image


def write_elf(image, out_path, entry):
    size = (len(image) + 15) & ~15
    image = image + bytes(size - len(image))
    e_flags = struct.unpack_from("<I", open(BOOT_ELF, "rb").read(52), 36)[0]
    shstrtab = b"\0.text\0.shstrtab\0"
    ehsize, phentsize, shentsize = 52, 32, 40
    data_off = 0x1000
    shstr_off = data_off + size
    sh_off = (shstr_off + len(shstrtab) + 3) & ~3
    out = bytearray(b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8))
    out += struct.pack("<HHIIIIIHHHHHH", 2, 8, 1, entry, ehsize, sh_off, e_flags,
                       ehsize, phentsize, 1, shentsize, 3, 2)
    out += struct.pack("<IIIIIIII", 1, data_off, BASE, BASE, size, size, 7, 0x10)
    out += bytes(data_off - len(out))
    out += image
    out += shstrtab
    out += bytes(sh_off - len(out))
    out += bytes(shentsize)
    out += struct.pack("<IIIIIIIIII", 1, 1, 6, BASE, data_off, size, 0, 0, 16, 0)
    out += struct.pack("<IIIIIIIIII", 7, 3, 0, 0, shstr_off, len(shstrtab), 0, 0, 1, 0)
    open(out_path, "wb").write(out)


def main():
    number, out_dir = int(sys.argv[1], 0), sys.argv[2]
    ram = sys.argv[3] if len(sys.argv) > 3 else RAM
    iso = sys.argv[4] if len(sys.argv) > 4 else ISO
    os.makedirs(out_dir, exist_ok=True)
    image = module_image(number, ram, iso)
    open(os.path.join(out_dir, f"mod_{number}.bin"), "wb").write(image)
    entry = struct.unpack_from("<I", image, 0)[0]
    elf = os.path.join(out_dir, f"MOD_{number}.elf")
    write_elf(image, elf, entry)
    print(f"module {number}: {len(image)} bytes at {BASE:#x}, entry {entry:#x} -> {elf}")


if __name__ == "__main__":
    main()
