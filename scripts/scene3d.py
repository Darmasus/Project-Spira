"""3D scene capture tools: loads bridge scene dumps (PGS_DUMP_SCENE) and lifts the GS primitives
of a frame back into camera space.

    from scene3d import load_scene
    sc = load_scene('recomp/scene-woods/scene_002')
    sc.prims        numpy structured array (one row per primitive, as the GS received it)
"""
import re
import sys

import numpy as np

VERT = np.dtype([('x', '<i4'), ('y', '<i4'), ('z', '<u4'), ('s', '<f4'), ('t', '<f4'), ('q', '<f4'),
                 ('rgba', '<u4'), ('u', '<u2'), ('v', '<u2')])
PRIM = np.dtype([('prim', '<u8'), ('tex0', '<u8'), ('tex1', '<u8'), ('clamp', '<u8'), ('test', '<u8'),
                 ('frame', '<u8'), ('zbuf', '<u8'), ('alpha', '<u8'), ('n', '<u4'), ('clut_loads', '<u4'),
                 ('v', VERT, (3,)), ('key_texels', '<u8'), ('key_palette', '<u8'), ('key_psm', '<u4'),
                 ('key_size', '<u4'), ('ofx', '<i4'), ('ofy', '<i4')])


class Scene:
    pass


def bits(x, lo, n):
    return (x >> np.uint64(lo)) & np.uint64((1 << n) - 1)


def load_scene(base):
    sc = Scene()
    raw = open(base + '.prims', 'rb').read()
    magic, version, size, count = np.frombuffer(raw[:16], '<u4')
    assert magic == 0x53584646 and size == PRIM.itemsize, (hex(magic), size, PRIM.itemsize)
    sc.prims = np.frombuffer(raw[16:16 + count * size], PRIM)
    sc.vram = np.frombuffer(open(base + '.vram', 'rb').read(), np.uint8)
    sc.regs = dict(line.split('=', 1) for line in open(base + '.txt').read().splitlines() if '=' in line)
    p = sc.prims
    sc.type = bits(p['prim'], 0, 3).astype(int)       # 3 tri, 4 strip, 5 fan, 6 sprite
    sc.tme = bits(p['prim'], 4, 1).astype(bool)
    sc.abe = bits(p['prim'], 6, 1).astype(bool)
    sc.fst = bits(p['prim'], 8, 1).astype(bool)       # True: UV, False: STQ
    sc.fbp = bits(p['frame'], 0, 9).astype(int)
    sc.zte = bits(p['test'], 16, 1).astype(bool)
    sc.ztst = bits(p['test'], 17, 2).astype(int)
    sc.zmsk = bits(p['zbuf'], 32, 1).astype(bool)
    sc.tbp = bits(p['tex0'], 0, 14).astype(int)
    return sc


def summary(sc):
    p = sc.prims
    print('primitives', len(p))
    for name, mask in (('triangles', sc.type >= 3), ('sprites', sc.type == 6)):
        print(f'  {name}: {int(mask.sum())}')
    tri = (sc.type >= 3) & (sc.type <= 5)
    print('  triangles textured STQ', int((tri & sc.tme & ~sc.fst).sum()), 'UV', int((tri & sc.tme & sc.fst).sum()),
          'untextured', int((tri & ~sc.tme).sum()))
    print('  depth tested', int((sc.zte & (sc.ztst >= 2)).sum()), 'depth written', int((~sc.zmsk).sum()))
    fbps, counts = np.unique(sc.fbp, return_counts=True)
    print('  frame buffers', dict(zip(fbps.tolist(), counts.tolist())))



class Camera:
    pass


def camera(sc):
    """The game's camera at the swap (PS2X_FLIP_EE=3112e0,32): view matrix (row vectors,
    view = world @ m) and projection constants (FUN_0026e020)."""
    ee = np.array([float(v) for v in sc.regs['ee'].split(',')], np.float64)
    cam = Camera()
    cam.view = ee[0:16].reshape(4, 4)
    cam.f = ee[27]
    cam.sx, cam.sy = ee[24], ee[25]
    cam.fx, cam.fy = cam.f * cam.sx, cam.f * cam.sy
    cam.cx, cam.cy = ee[28], ee[29]
    cam.zscale, cam.zoff = ee[26], ee[30]
    return cam


def unproject(sc, cam, ofx=(2048 - 256) * 16, ofy=(2048 - 224) * 16, ysign=1.0):
    """Camera-space and world-space positions of every vertex (N x 3 x 3 each) and which
    primitives could be lifted (depth-tested triangles)."""
    p = sc.prims
    v = p['v']
    X = (v['x'].astype(np.float64) + ofx) / 16.0
    Y = (v['y'].astype(np.float64) + ofy) / 16.0
    q = v['q'].astype(np.float64)
    z = v['z'].astype(np.float64)
    stq = (sc.tme & ~sc.fst)[:, None] & (q > 0)
    w = np.where(stq, 1.0 / np.where(q > 0, q, 1.0), cam.zscale / np.maximum(z - cam.zoff, 1.0))
    xv = (X - cam.cx) * w / cam.fx
    yv = ysign * (Y - cam.cy) * w / cam.fy
    view = np.stack([xv, yv, w], axis=-1)
    inv = np.linalg.inv(cam.view)
    hom = np.concatenate([view, np.ones(view.shape[:-1] + (1,))], axis=-1)
    world = (hom @ inv)[..., :3]
    ok = (sc.type >= 3) & (sc.type <= 5) & sc.zte & (sc.ztst >= 2)
    return view, world, ok


if __name__ == '__main__':
    summary(load_scene(sys.argv[1]))
