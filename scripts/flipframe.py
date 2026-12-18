"""Decodes a flip snapshot (bridge PGS_DUMP_FLIPS) into the displayed colour and its depth.

    from flipframe import load_flip
    color, depth = load_flip('recomp/flips-woods/flip_010')   # HxWx3 uint8, HxW uint32 (raw GS Z)
"""
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
_dec = __import__('gs-decode')


def _addr32_grid(block, width, w, h, z=False):
    ys, xs = np.mgrid[0:h, 0:w]
    blk32 = np.array(_dec.BLOCK32)
    col32 = np.array(_dec.COLUMN32)
    page = (block >> 5) + (ys >> 5) * max(width, 1) + (xs >> 6)
    bid = (block & 0x1F) + blk32[((ys >> 3) & 3) * 8 + ((xs >> 3) & 7)]
    if z:
        bid = bid ^ 0x18
    return (page << 13) + ((bid >> 5) << 13) + (bid & 0x1F) * 256 + col32[(ys & 7) * 8 + (xs & 7)] * 4


def load_flip(base):
    base = str(base)
    vram = np.frombuffer(open(base + '.bin', 'rb').read(), dtype=np.uint8)
    regs = dict(re.findall(r'(\w+)=([0-9a-fA-F.]+)', open(base + '.txt').read()))
    dispfb = int(regs['dispfb2'], 16)
    display = int(regs['display2'], 16)
    fbp = dispfb & 0x1FF
    fbw = (dispfb >> 9) & 0x3F
    magh = ((display >> 23) & 0xF) + 1
    dw = ((display >> 32) & 0xFFF) + 1
    dh = ((display >> 44) & 0x7FF) + 1
    w, h = dw // magh, dh
    zbuf = int(regs['zbuf0'], 16)
    zbp = zbuf & 0x1FF
    zpsm = (zbuf >> 24) & 0xF

    words = vram.view(np.uint32)
    a = _addr32_grid(fbp * 32, fbw, w, h) & (len(vram) - 1)
    c = words[a >> 2]
    color = np.stack([(c >> 0) & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF], axis=2).astype(np.uint8)
    az = _addr32_grid(zbp * 32, fbw, w, h, z=True) & (len(vram) - 1)
    zv = words[az >> 2]
    if zpsm == 1:  # Z24
        zv = zv & 0xFFFFFF
    return color, zv.astype(np.uint32)


if __name__ == '__main__':
    from PIL import Image
    col, dep = load_flip(sys.argv[1])
    Image.fromarray(col).save(sys.argv[2])
    d = dep.astype(np.float64)
    nz = d[d > 0]
    print('depth min/max', d.min(), d.max(), 'percentiles', np.percentile(nz, [1, 50, 99]) if nz.size else None)
    lo, hi = np.percentile(nz, [1, 99]) if nz.size else (0, 1)
    Image.fromarray((np.clip((d - lo) / max(hi - lo, 1), 0, 1) * 255).astype(np.uint8)).save(sys.argv[3])
