"""FFX map files (folder 0x13 of the disc file table, "MAP1"): geometry batches.

Each batch is a VIF1 packet for the map VU1 program: a 10-qword header at VU address 0, then
n vertex colours (V4-8 unsigned) at 10, n texture coordinates (V2-16, masked) at 10 + n and n
positions (V3-32, masked) at 10 + 2n, ended by MSCAL/MSCNT.

    from ffxmap import load_batches
    batches = load_batches(data)   # list of dict(pos, piece, n, rgba (n x 4 u8), uv (n x 2 i16), xyz (n x 3 f4), header)
"""
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from vifwalk import walk  # noqa: E402


def load_batches(data):
    w = np.frombuffer(data[:len(data) // 4 * 4], '<u4')
    cmd = (w >> 24) & 0x7F
    # Pieces: each piece's VIF stream starts with a DIRECT A+D write to (non-existent) GS register
    # 0x4F; a batch belongs to the last piece started before it.
    q = w[:len(w) // 4 * 4].reshape(-1, 4)
    piece_starts = np.nonzero((q[:, 2] == 0x4F) & (q[:, 3] == 0))[0] * 16
    # Batch headers: UNPACK V4-32 to VU address 0 with TOPS.
    starts = np.nonzero((cmd == 0x6C) & ((w & 0xFFFF) == 0x8000) & (((w >> 16) & 0xFF) > 0))[0]
    batches = []
    for s in starts:
        b = dict(pos=int(s) * 4)
        for op in walk(data, int(s) * 4, min(len(data), int(s) * 4 + 0x4000)):
            name = op['name']
            if name in ('MSCAL', 'MSCNT', 'MSCALF'):
                break
            if name != 'UNPACK':
                if name.startswith('?'):
                    break
                continue
            if op['addr'] == 0 and op['fmt'] == 'V4-32':
                b['header'] = np.frombuffer(op['data'], '<u4').reshape(-1, 4)
            elif op['fmt'] == 'V4-8' and op['addr'] == 10:
                b['n'] = op['elems']
                b['rgba'] = np.frombuffer(op['data'][:4 * op['elems']], np.uint8).reshape(-1, 4)
            elif op['fmt'] == 'V2-16' and 'n' in b and op['addr'] == 10 + b['n']:
                b['uv'] = np.frombuffer(op['data'][:4 * op['elems']], '<i2').reshape(-1, 2)
            elif op['fmt'] == 'V3-32' and 'n' in b and op['addr'] == 10 + 2 * b['n']:
                b['xyz'] = np.frombuffer(op['data'][:12 * op['elems']], '<f4').reshape(-1, 3)
        if all(k in b for k in ('rgba', 'uv', 'xyz', 'header')):
            b['piece'] = int(np.searchsorted(piece_starts, b['pos'])) - 1
            batches.append(b)
    return batches


if __name__ == '__main__':
    data = open(sys.argv[1], 'rb').read()
    bs = load_batches(data)
    n = sum(b['n'] for b in bs)
    print('batches', len(bs), 'vertices', n)
    uv = np.concatenate([b['uv'] for b in bs])
    xyz = np.concatenate([b['xyz'] for b in bs])
    print('uv range', uv.min(0), uv.max(0), 'xyz range', xyz.min(0), xyz.max(0))
    for b in bs[:3]:
        print(hex(b['pos']), b['n'], b['header'][:4].tolist(), b['uv'][:4].tolist())
