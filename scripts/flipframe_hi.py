"""High-resolution flip captures: the scanout (PGS_DUMP_FLIPS without interpolation) aligned
with the frame's depth buffer.

    from flipframe_hi import load_flip_hi
    color_hi, depth, (sx, sy, ox, oy) = load_flip_hi('recomp/flips-woods/flip_008')
color_hi: HxWx3 uint8 scanout; depth: native GS Z (h x w); a native pixel (x, y) covers scanout
pixels (ox + x*sx .. , oy + y*sy ..).
"""
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from flipframe import load_flip  # noqa: E402


def load_flip_hi(base):
    base = str(base)
    color, depth = load_flip(base)
    with open(base + '_scanout.raw', 'rb') as f:
        w, h = struct.unpack('II', f.read(8))
        hi = np.frombuffer(f.read(w * h * 4), dtype=np.uint8).reshape(h, w, 4)[..., :3].copy()
    nh, nw = depth.shape
    sx = w // nw
    sy = max(1, round(h / (nh + 32)))  # scanout may carry extra lines
    # Find the vertical offset where the downsampled scanout matches the native frame.
    small = hi.reshape(h // sy, sy, w // sx, sx, 3).mean(axis=(1, 3)) if (h % sy == 0 and w % sx == 0) else None
    best, best_err = 0, None
    if small is not None:
        for oy in range(0, small.shape[0] - nh + 1):
            err = np.abs(small[oy:oy + nh].astype(np.float32) - color.astype(np.float32)).mean()
            if best_err is None or err < best_err:
                best, best_err = oy, err
    return hi, depth, (sx, sy, 0, best * sy), best_err


if __name__ == '__main__':
    hi, d, (sx, sy, ox, oy), err = load_flip_hi(sys.argv[1])
    print(hi.shape, d.shape, 'scale', sx, sy, 'offset', ox, oy, 'match error', err)
