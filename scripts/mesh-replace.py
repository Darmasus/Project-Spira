"""Rounder geometry for FFX map pieces (folder 0x13 "MAP1", see ffxmap.py): flat tree trunks, vine
ribbons and root strips are subdivided and rounded (their outline seen from the front stays where
they are, the middle bulges out towards the side the game draws), keeping every triangle's own
texture mapping and baked vertex colours (interpolated). The runtime swaps them in while the game
streams the map to VU1 (PS2X_MESH_REPLACE=<dir>): each original batch (header UNPACK .. MSCNT,
byte for byte as in the file) is replaced by the bytes of <dir>/<quick>-<full>.vif (full = FNV-1a 64
of the batch; quick = of its length and the 48 bytes before its last code), which hold one or more
batches in the same format (empty file = batch dropped).

usage: tools/texenv/Scripts/python.exe scripts/mesh-replace.py <map file> <recipe.json> <out dir>
           [--map-out <map file with the replacements spliced in, for scripts/map-render.py>]

recipe.json: { "pieces": [531, 537], "subdiv": 3, "roundness": 0.6, "vertical_only": true }
  subdiv: each triangle is split into subdiv^2 on a curved patch through its corners (PN
  triangles: the facets become round). roundness: trunk and vine cross-sections are deepened until
  depth = roundness x width (flattened tubes and shallow half-shells become round; seen from the
  front the outline stays). vertical_only: floors and slopes stay as they are (trunks only).
"""
import argparse
import heapq
import json
import os
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from ffxmap import load_batches  # noqa: E402
from vifwalk import walk  # noqa: E402

MAX_VERTS = 63          # most vertices the map's VU1 program takes per batch (as in the files)
FNV_OFFSET, FNV_PRIME = 0xcbf29ce484222325, 0x100000001b3


def fnv1a64(data, h=FNV_OFFSET):
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return h


def batch_ops(data, pos):
    """VIF ops of the batch starting at pos (header UNPACK) through its MSCAL/MSCNT."""
    ops = []
    for op in walk(data, pos, min(len(data), pos + 0x4000)):
        ops.append(op)
        if op['name'] in ('MSCAL', 'MSCNT', 'MSCALF'):
            return ops
    return None


def encode_batch(ops, header, rgba, uv, xyz):
    """A batch like the original (same VIF codes, STMASK words, end code), for n new vertices."""
    n = len(xyz)
    out = bytearray()
    hdr = header.copy()
    hdr[0, 0] = n // 3
    hdr[8, 0] = (int(hdr[8, 0]) & ~0x7FFF) | (n // 3)
    addrs = {'V4-32': 0, 'V4-8': 10, 'V2-16': 10 + n, 'V3-32': 10 + 2 * n}
    for op in ops:
        code = op['code']
        if op['name'] == 'UNPACK':
            fmt = op['fmt']
            num = 10 if fmt == 'V4-32' else n
            imm = (op['imm'] & ~0x3FF) | addrs[fmt]
            code = (code & 0xFF000000) | (num << 16) | imm
            out += struct.pack('<I', code)
            if fmt == 'V4-32':
                out += hdr.astype('<u4').tobytes()
            elif fmt == 'V4-8':
                out += rgba.astype(np.uint8).tobytes()
            elif fmt == 'V2-16':
                out += uv.astype('<i2').tobytes()
            elif fmt == 'V3-32':
                out += xyz.astype('<f4').tobytes()
        else:
            out += struct.pack('<I', code)
            if op.get('data') is not None:
                out += op['data']
    return bytes(out)


def subdivide(P, k):
    """Barycentric grid of one triangle: (points (m x 3 weights), triangles (index triples))."""
    pts, idx = [], {}
    for i in range(k + 1):
        for j in range(k + 1 - i):
            idx[(i, j)] = len(pts)
            pts.append((i / k, j / k, (k - i - j) / k))
    tris = []
    for i in range(k):
        for j in range(k - i):
            tris.append((idx[(i, j)], idx[(i + 1, j)], idx[(i, j + 1)]))
            if i + j < k - 1:
                tris.append((idx[(i + 1, j)], idx[(i + 1, j + 1)], idx[(i, j + 1)]))
    return np.array(pts), tris


def pn_point(P, N, w):
    """Point of the PN triangle (curved cubic patch through P[0..2] with normals N[0..2]) at
    barycentric weights w (Vlachos et al. 2001)."""
    P1, P2, P3 = P
    N1, N2, N3 = N

    def b(Pi, Pj, Ni):
        return (2 * Pi + Pj - np.dot(Pj - Pi, Ni) * Ni) / 3

    b210, b120 = b(P1, P2, N1), b(P2, P1, N2)
    b021, b012 = b(P2, P3, N2), b(P3, P2, N3)
    b102, b201 = b(P3, P1, N3), b(P1, P3, N1)
    E = (b210 + b120 + b021 + b012 + b102 + b201) / 6
    b111 = E + (E - (P1 + P2 + P3) / 3) / 2
    u, v, t = w
    return (P1 * u ** 3 + P2 * v ** 3 + P3 * t ** 3 + 3 * b210 * u * u * v + 3 * b120 * u * v * v +
            3 * b201 * u * u * t + 3 * b021 * v * v * t + 3 * b102 * u * t * t + 3 * b012 * v * t * t +
            6 * b111 * u * v * t)


def deepen(pos, comps, roundness, vertical=None):
    """Cross-sections of elongated components (trunks, vines) deepened towards round: per slice
    along the length, the points move along the slice's thinnest direction, away from its
    centre, until depth = roundness x width. Seen from the front the outline stays."""
    out = pos.copy()
    for m in comps:
        p = pos[m]
        if len(p) < 6 or vertical is not None and vertical[m].mean() < 0.6:
            continue
        c0 = p - p.mean(0)
        lam, ev = np.linalg.eigh(c0.T @ c0)
        if lam[2] < 4 * lam[1]:
            continue                                   # not elongated: not a trunk
        axis = ev[:, 2]
        s = c0 @ axis
        length = s.max() - s.min()
        width = 2 * np.sqrt(lam[1] / len(p)) * 2
        nb = int(np.clip(length / max(width, 1e-6), 2, 12))
        edges_s = np.linspace(s.min(), s.max(), nb + 1)
        centres, dirs, factors, mids = [], [], [], []
        for i in range(nb):
            sel = (s >= edges_s[i] - 1e-6) & (s <= edges_s[i + 1] + 1e-6)
            q = p[sel]
            if len(q) < 3:
                continue
            c = q.mean(0)
            r = q - c
            r -= np.outer(r @ axis, axis)              # in the slice plane
            l2, e2 = np.linalg.eigh(r.T @ r)
            major, minor = e2[:, 2], e2[:, 1]
            wid = np.ptp(r @ major)
            dep = np.ptp(r @ minor)
            target = roundness * wid
            f = 1.0 if dep <= 1e-3 * max(wid, 1e-6) else float(np.clip(target / dep, 1.0, 4.0))
            centres.append(c)
            dirs.append(minor)
            factors.append(f)
            mids.append((edges_s[i] + edges_s[i + 1]) / 2)
        if not mids:
            continue
        mids = np.array(mids)
        centres, dirs, factors = np.array(centres), np.array(dirs), np.array(factors)
        # keep the minor directions of neighbouring slices on the same side
        for i in range(1, len(dirs)):
            if dirs[i] @ dirs[i - 1] < 0:
                dirs[i] = -dirs[i]
        for j, idx in enumerate(np.nonzero(m)[0]):
            sj = s[j]
            c = np.array([np.interp(sj, mids, centres[:, a]) for a in range(3)])
            d = np.array([np.interp(sj, mids, dirs[:, a]) for a in range(3)])
            d /= max(np.linalg.norm(d), 1e-9)
            f = np.interp(sj, mids, factors)
            out[idx] = pos[idx] + (f - 1.0) * ((pos[idx] - c) @ d) * d
    return out


def round_piece(tri_xyz, k, roundness, vertical_only):
    """tri_xyz: T x 3 x 3 (file units). Returns (corner weights W, sub-triangles, function giving the
    new position of corner c of triangle t)."""
    T = len(tri_xyz)
    W, sub = subdivide(None, k)
    key = np.round(tri_xyz.reshape(-1, 3) * 100).astype(np.int64)
    uniq, vid = np.unique(key, axis=0, return_inverse=True)
    vid = vid.reshape(T, 3)
    V = len(uniq)
    pos = np.zeros((V, 3))
    pos[vid.ravel()] = tri_xyz.reshape(-1, 3)
    # Components (welded).
    parent = np.arange(V)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b, c in vid:
        for u, v in ((a, b), (b, c)):
            ru, rv = find(u), find(v)
            if ru != rv:
                parent[ru] = rv
    roots = np.array([find(x) for x in range(V)])
    comps = [roots == r for r in np.unique(roots)]
    # The side the game draws: world y points down, so it is the negative cross product.
    fn = -np.cross(pos[vid[:, 1]] - pos[vid[:, 0]], pos[vid[:, 2]] - pos[vid[:, 0]])
    face_n = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-9)
    vn = np.zeros((V, 3))
    for c in range(3):
        np.add.at(vn, vid[:, c], fn)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-9)
    weight = np.ones(V)
    if vertical_only:
        weight = np.clip((0.75 - np.abs(vn[:, 1])) / 0.35, 0, 1)
    deep = deepen(pos, comps, roundness, weight if vertical_only else None)
    deep = pos + (deep - pos) * weight[:, None]
    # Normals of the deepened mesh for the curved patches.
    fn2 = -np.cross(deep[vid[:, 1]] - deep[vid[:, 0]], deep[vid[:, 2]] - deep[vid[:, 0]])
    vn2 = np.zeros((V, 3))
    for c in range(3):
        np.add.at(vn2, vid[:, c], fn2)
    vn2 /= np.maximum(np.linalg.norm(vn2, axis=1, keepdims=True), 1e-9)

    def corner(t, ci):
        w = W[ci]
        P = deep[vid[t]]
        flat = w @ P
        curved = pn_point(P, vn2[vid[t]], w)
        wt = w @ weight[vid[t]]
        return flat + (curved - flat) * wt
    return W, sub, corner


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('map')
    ap.add_argument('recipe')
    ap.add_argument('out')
    ap.add_argument('--map-out', default='')
    args = ap.parse_args()
    data = open(args.map, 'rb').read()
    recipe = json.load(open(args.recipe))
    k = int(recipe.get('subdiv', 3))
    roundness = float(recipe.get('roundness', 0.6))
    bs = load_batches(data)
    os.makedirs(args.out, exist_ok=True)
    splices = []
    total_in = total_out = 0
    for piece in recipe['pieces']:
        pb = [b for b in bs if b['piece'] == piece]
        if not pb:
            print('no piece', piece)
            continue
        tri_xyz = np.concatenate([b['xyz'].astype(np.float64) for b in pb]).reshape(-1, 3, 3)
        W, sub, corner_fn = round_piece(tri_xyz, k, roundness, bool(recipe.get('vertical_only', True)))
        t0 = 0
        for b in pb:
            ops = batch_ops(data, b['pos'])
            end = ops[-1]['pos'] + 4
            orig = data[b['pos']:end]
            nt = b['n'] // 3
            rgba = b['rgba'].astype(np.float64).reshape(nt, 3, 4)
            uv = b['uv'].astype(np.float64).reshape(nt, 3, 2)
            V_rgba, V_uv, V_xyz = [], [], []
            corner_pos = corner_fn
            for t in range(nt):
                for a, bb, c in sub:
                    for corner in (a, bb, c):
                        w = W[corner]
                        V_xyz.append(corner_pos(t0 + t, corner))
                        V_rgba.append(w @ rgba[t])
                        V_uv.append(w @ uv[t])
            t0 += nt
            V_rgba = np.clip(np.round(np.array(V_rgba)), 0, 255)
            V_uv = np.round(np.array(V_uv))
            V_xyz = np.array(V_xyz, np.float32)
            blob = bytearray()
            for s in range(0, len(V_xyz), MAX_VERTS):
                e = min(len(V_xyz), s + MAX_VERTS)
                blob += encode_batch(ops, b['header'], V_rgba[s:e], V_uv[s:e], V_xyz[s:e])
            # NOPs keep the stream's qword alignment after the batch (DIRECT data that follows).
            blob += b'\0' * ((len(orig) - len(blob)) % 16)
            quick = fnv1a64(orig[-52:-4], fnv1a64(struct.pack('<I', len(orig))))
            open(os.path.join(args.out, '%016x-%016x.vif' % (quick, fnv1a64(orig))), 'wb').write(blob)
            splices.append((b['pos'], end, bytes(blob)))
            total_in += nt
            total_out += len(V_xyz) // 3
        print('piece %d: %d triangles -> %d' % (piece, len(tri_xyz), len(tri_xyz) * len(sub)))
    print('%d batches replaced, triangles %d -> %d, files in %s' % (len(splices), total_in, total_out, args.out))
    if args.map_out:
        out, at = bytearray(), 0
        for s, e, blob in sorted(splices):
            out += data[at:s] + blob
            at = e
        out += data[at:]
        open(args.map_out, 'wb').write(out)


if __name__ == '__main__':
    sys.exit(main())
