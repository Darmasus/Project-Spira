"""Rebuilds the VU1 microcode images (recomp/vu1progs/img_<hash>.bin) from the boot ELF, so the
native VU1 programs (scripts/vu1rec) can be generated without capturing them from a running game.

FFX uploads its VU1 microcode from VIF packet streams in SLUS_203.12: NOP or FLUSH codes and MPG (cmd 0x4a: count
in bits 16-23, 0 = 256 instructions; destination in 8-byte units in bits 0-15), each followed by its
code. Replaying a stream into an empty 16 KB micro memory gives the image the game runs.
recomp/vu1progs/sources.txt lists each image: hash, the ELF offsets of the streams that build it, in
upload order and comma-separated (the first code byte of each; a later upload overwrites part of an
earlier one), image size, sha1 (checked).

    python scripts/vu1-images.py [boot ELF] [out folder]
"""
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def replay(elf, code_start, size, base=None):
    """Image from the VIF stream whose first MPG payload starts at code_start. The stream is VIF
    codes: NOP / FLUSHE / FLUSH / FLUSHA (stepped over) and MPG (its code follows); anything else
    ends it."""
    image = bytearray(base) if base is not None else bytearray(size)
    p = code_start - 8  # the padding code + MPG before the first code byte
    while p + 4 <= len(elf):
        code = struct.unpack_from("<I", elf, p)[0]
        cmd = code >> 24
        if cmd in (0x00, 0x10, 0x11, 0x13):
            p += 4
            continue
        if cmd != 0x4A:
            break
        count = (code >> 16) & 0xFF or 256
        dest = (code & 0xFFFF) * 8
        p += 4
        payload = elf[p:p + count * 8]
        if dest + len(payload) > size:
            break
        image[dest:dest + len(payload)] = payload
        p += count * 8
    return bytes(image)


def main():
    elf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "extracted/SLUS_203.12"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "recomp/vu1progs"
    elf = elf_path.read_bytes()
    ok = True
    for line in (out / "sources.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        h, offsets, size, sha1 = line.split()
        image = bytearray(int(size))
        for offset in offsets.split(","):
            image = replay(elf, int(offset), int(size), image)
        image = bytes(image)
        good = hashlib.sha1(image).hexdigest() == sha1
        ok &= good
        if good:
            (out / f"img_{h}.bin").write_bytes(image)
        print(f"img_{h}.bin: {'ok' if good else 'MISMATCH (not the US disc?)'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
