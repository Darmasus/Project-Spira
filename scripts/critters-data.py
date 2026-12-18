"""Where a map's critters live: firefly home points above its ground and perches on its tree
trunks for flying insects, in FFX world units (map coordinates x 10, y pointing down), for the
bridge's critters pass (PS2X_CRITTERS=<file>).

usage: tools/texenv/Scripts/python.exe scripts/critters-data.py <map geometry .bin> <trunk recipe .json>
                                                               <out .txt> --trigger <texel hash> [...]

The recipe is mesh-replace.py's (its "pieces" are the trunks). trigger: texel hashes (the first
hash of a texture name) of textures that only this map draws; the critters show while one of
them is on screen. --ground <textures.json> <name part> ...: fireflies only over the batches of
those textures (textures.json: [{"name": ..., "batches": [batch indices]}], the map's texture
inventory), e.g. the paths and the forest floor beside them.

Output lines:  trigger <hex>  |  firefly x y z  |  perch x y z nx ny nz (outward normal)
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ffxmap import load_batches  # noqa: E402

SCALE = 10.0


def triangles(batches, pieces=None, only=None):
    P, piece = [], []
    for i, b in enumerate(batches):
        if pieces is not None and b['piece'] not in pieces:
            continue
        if only is not None and i not in only:
            continue
        n = b['n'] // 3 * 3
        P.append(b['xyz'][:n].astype(np.float64) * SCALE)
        piece += [b['piece']] * (n // 3)
    P = np.concatenate(P).reshape(-1, 3, 3)
    return P, np.array(piece)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('map')
    ap.add_argument('recipe')
    ap.add_argument('out')
    ap.add_argument('--trigger', nargs='+', required=True)
    ap.add_argument('--ground', nargs='+', default=None)
    ap.add_argument('--perch-map', default='',
                    help='map with the trunks as drawn (mesh-replace.py --map-out) for the perches')
    ap.add_argument('--fireflies', type=int, default=260)
    ap.add_argument('--perches', type=int, default=500)
    ap.add_argument('--seed', type=int, default=11)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    batches = load_batches(open(args.map, 'rb').read())

    # Firefly homes: above surfaces facing up (y down), by area, 4..18 units (0.3..1.5 m) up.
    only = None
    if args.ground:
        inv = json.load(open(args.ground[0]))
        only = {b for r in inv if any(part in r['name'] for part in args.ground[1:]) for b in r['batches']}
    T, _ = triangles(batches, only=only)
    cross = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    area = np.linalg.norm(cross, axis=1) / 2
    ny = np.abs(cross[:, 1]) / np.maximum(2 * area, 1e-9)
    ground = (ny > 0.7) & (area > 0.2)
    w = area * ground
    pick = rng.choice(len(T), size=args.fireflies, p=w / w.sum())
    a, b = rng.random((2, args.fireflies))
    flip = a + b > 1
    a[flip], b[flip] = 1 - a[flip], 1 - b[flip]
    pts = T[pick, 0] + a[:, None] * (T[pick, 1] - T[pick, 0]) + b[:, None] * (T[pick, 2] - T[pick, 0])
    pts[:, 1] -= rng.uniform(4, 18, args.fireflies)

    # Perches: on the trunks' near-vertical faces, outward (the drawn side is the negative cross
    # product), a little off the bark.
    pieces = set(json.load(open(args.recipe))['pieces'])
    trunk_batches = load_batches(open(args.perch_map, 'rb').read()) if args.perch_map else batches
    U, _ = triangles(trunk_batches, pieces)
    c = -np.cross(U[:, 1] - U[:, 0], U[:, 2] - U[:, 0])
    ua = np.linalg.norm(c, axis=1) / 2
    n = c / np.maximum(2 * ua[:, None], 1e-9)
    side = (np.abs(n[:, 1]) < 0.45) & (ua > 0.2)
    w = ua * side
    pick = rng.choice(len(U), size=args.perches, p=w / w.sum())
    a, b = rng.random((2, args.perches))
    flip = a + b > 1
    a[flip], b[flip] = 1 - a[flip], 1 - b[flip]
    per = U[pick, 0] + a[:, None] * (U[pick, 1] - U[pick, 0]) + b[:, None] * (U[pick, 2] - U[pick, 0])
    nn = n[pick]
    per += nn * 1.2

    with open(args.out, 'w') as f:
        f.write('# critters for %s (scripts/critters-data.py)\n' % Path(args.map).name)
        for t in args.trigger:
            f.write('trigger %s\n' % t.lower())
        for p in pts:
            f.write('firefly %.2f %.2f %.2f\n' % tuple(p))
        for p, q in zip(per, nn):
            f.write('perch %.2f %.2f %.2f %.3f %.3f %.3f\n' % (tuple(p) + tuple(q)))
    print('%d firefly homes, %d perches -> %s' % (len(pts), len(per), args.out))


if __name__ == '__main__':
    sys.exit(main())
