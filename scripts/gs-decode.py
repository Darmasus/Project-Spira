"""Decodes a texture or framebuffer region from a GS VRAM dump to PNG.

Usage:
  python gs-decode.py <vram.bin> <out.png> <tbp hex> <tbw> <psm hex> <w> <h>
                      [<cbp hex> <cpsm hex>]

<tbp>/<cbp> are in 256-byte block units (TEX0.TBP0/CBP), <tbw> in 64-pixel
units, <psm> the GS pixel storage mode (0 CT32, 1 CT24, 2 CT16, 0xa CT16S,
0x13 T8, 0x14 T4, 0x1b T8H, 0x24 T4HL, 0x2c T4HH). Indexed formats need the
CLUT arguments (CSM1 layout, read from VRAM, so a CLUT that was loaded and
then overwritten decodes wrongly). Swizzle tables are read from PS2Recomp's
headers so this decoder and the runtime cannot drift apart.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HEADERS = Path(_FFX_ROOT + "/tools/PS2Recomp/ps2xRuntime/include/runtime/gs")


def table(header, name):
    text = (HEADERS / header).read_text(encoding="utf-8")
    m = re.search(name + r"\s*\[[^\]]*\](?:\s*\[[^\]]*\])?\s*=\s*\{(.*?)\};", text, re.S)
    return [int(v) for v in re.findall(r"\d+", m.group(1))]


BLOCK32 = table("ps2_gs_psmct32.h", "blockTable32")
COLUMN32 = table("ps2_gs_psmct32.h", "columnTable32")
BLOCK16 = table("ps2_gs_psmct16.h", "blockTable16")
BLOCK16S = table("ps2_gs_psmct16.h", "blockTable16S")
COLUMN16 = table("ps2_gs_psmct16.h", "columnTable16")
BLOCK8 = table("ps2_gs_psmt8.h", "blockTable8")
COLUMN8 = table("ps2_gs_psmt8.h", "columnTable8")
BLOCK4 = table("ps2_gs_psmt4.h", "blockTable4")
COLUMN4 = table("ps2_gs_psmt4.h", "columnTable4")


def addr32(block, width, x, y):
    page = (block >> 5) + (y >> 5) * max(width, 1) + (x >> 6)
    bid = (block & 0x1F) + BLOCK32[((y >> 3) & 3) * 8 + ((x >> 3) & 7)]
    return (page << 13) + ((bid >> 5) << 13) + (bid & 0x1F) * 256 + COLUMN32[(y & 7) * 8 + (x & 7)] * 4


def addr16(block, width, x, y, blocks):
    page = (block >> 5) + (y >> 6) * max(width, 1) + (x >> 6)
    bid = (block & 0x1F) + blocks[((y >> 3) & 7) * 4 + ((x >> 4) & 3)]
    return (page << 13) + ((bid >> 5) << 13) + (bid & 0x1F) * 256 + COLUMN16[(y & 1) * 16 + (x & 15)] * 2


def addr8(block, width, x, y):
    page = (block >> 5) + (y >> 6) * max(width >> 1, 1) + (x >> 7)
    bid = (block & 0x1F) + BLOCK8[((y >> 4) & 3) * 8 + ((x >> 4) & 7)]
    return (page << 13) + ((bid >> 5) << 13) + (bid & 0x1F) * 256 + COLUMN8[(y & 15) * 16 + (x & 15)]


def addr4(block, width, x, y):  # nibble address
    page = (block >> 5) + (y >> 7) * max(width >> 1, 1) + (x >> 7)
    bid = (block & 0x1F) + BLOCK4[((y >> 4) & 7) * 4 + ((x >> 5) & 3)]
    return (page << 14) + ((bid >> 5) << 14) + (bid & 0x1F) * 512 + COLUMN4[(y & 15) * 32 + (x & 31)]


def rgba5551(v):
    return ((v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3, 0x80 if v & 0x8000 else 0)


def read_pixel(vram, psm, bp, bw, x, y):
    mem = len(vram)
    if psm in (0x00, 0x01, 0x30, 0x31):
        a = addr32(bp, bw, x, y) % mem
        v = int.from_bytes(vram[a:a + 4], "little")
        return v if psm in (0x00, 0x30) else (v & 0xFFFFFF) | 0x80000000
    if psm in (0x02, 0x0A):
        a = addr16(bp, bw, x, y, BLOCK16 if psm == 0x02 else BLOCK16S) % mem
        return int.from_bytes(vram[a:a + 2], "little")
    if psm == 0x13:
        return vram[addr8(bp, bw, x, y) % mem]
    if psm == 0x1B:
        return vram[(addr32(bp, bw, x, y) + 3) % mem]
    if psm == 0x14:
        n = addr4(bp, bw, x, y)
        return (vram[(n >> 1) % mem] >> ((n & 1) * 4)) & 15
    if psm == 0x24:
        return vram[(addr32(bp, bw, x, y) + 3) % mem] & 15
    if psm == 0x2C:
        return vram[(addr32(bp, bw, x, y) + 3) % mem] >> 4
    raise SystemExit(f"unsupported psm 0x{psm:x}")


def clut_entries(vram, cbp, cpsm, count):
    """CSM1 CLUT read straight from VRAM at CBP: 256 colours are a 16x16
    rectangle with index bits 3 and 4 swapped, 16 colours an 8x2 rectangle."""
    out = []
    for i in range(count):
        if count == 256:
            j = (i & 0xE7) | ((i & 0x08) << 1) | ((i & 0x10) >> 1)
            x, y = j % 16, j // 16
        else:
            x, y = i % 8, i // 8
        if cpsm in (0x00, 0x01):
            v = read_pixel(vram, 0x00, cbp, 1, x, y)
            out.append((v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >> 24) & 255))
        else:
            out.append(rgba5551(read_pixel(vram, cpsm, cbp, 1, x, y)))
    return out


def main():
    vram = Path(sys.argv[1]).read_bytes()
    out = sys.argv[2]
    tbp, tbw, psm, w, h = int(sys.argv[3], 16), int(sys.argv[4]), int(sys.argv[5], 16), int(sys.argv[6]), int(sys.argv[7])
    img = np.zeros((h, w, 4), dtype=np.uint8)
    clut = None
    if psm in (0x13, 0x1B, 0x14, 0x24, 0x2C):
        cbp, cpsm = int(sys.argv[8], 16), int(sys.argv[9], 16)
        clut = clut_entries(vram, cbp, cpsm, 256 if psm in (0x13, 0x1B) else 16)
    for y in range(h):
        for x in range(w):
            v = read_pixel(vram, psm, tbp, tbw, x, y)
            if clut is not None:
                img[y, x] = clut[v]
            elif psm in (0x02, 0x0A):
                img[y, x] = rgba5551(v)
            else:
                img[y, x] = (v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >> 24) & 255)
    # PS2 alpha 0x80 = opaque; show RGB only.
    Image.fromarray(img[:, :, :3], "RGB").save(out)
    print(f"wrote {out} ({w}x{h})")


if __name__ == "__main__":
    main()
