"""Forest litter: twigs, fallen sticks, dead leaves and pebbles scattered over a ground texture,
with height. The base is a baked ground (RGBA, alpha = height, as material-bake.py writes to
textures/replace/materials/depth); the ground is lowered under the litter's tops, each piece is
drawn with its own relief (round twigs, curled leaves, domed pebbles) and a soft contact shadow,
in drifts (a smooth density field), wrapping at the edges so the texture still tiles. Colours are
taken relative to the ground's own, so the litter sits in the painted look.

usage: tools/texenv/Scripts/python.exe scripts/forest-litter.py <config.json> [--only <name part>] [--preview <png>]

config.json: { "out": "textures/replace/materials/depth", "keep": "textures/materials/baked/<dir>",
               "items": [ { "name": "t4-....png", "base": "textures/replace/materials/depth",
                            "seed": 3, "twigs": 90, "sticks": 5, "leaves": 220, "pebbles": 160,
                            "ground_top": 0.62, "height_boost": 2.0, "drift": 0.6 }, ... ] }

Sizes are fractions of the texture tile (a woods ground tile is about 4 m): twig_len [0.03, 0.11],
twig_width [0.0012, 0.004], stick_len [0.12, 0.22], stick_width [0.007, 0.012], leaf_size
[0.008, 0.02], pebble_size [0.002, 0.007]. height_boost exaggerates the pieces' real thickness
(the full height range is PGS_POM_DEPTH of a tile, about 7 cm here). drift: 0 = even, 1 = litter
only in drifts. keep: the base is copied there first (once), to switch back.
"""
import argparse
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent


def tile_blur(a, sigma):
    """Gaussian blur of a tiling 2D array (wraps at the edges)."""
    if sigma <= 0:
        return a
    h, w = a.shape
    f = np.fft.rfft2(a)
    ky = np.fft.fftfreq(h)[:, None]
    kx = np.fft.rfftfreq(w)[None, :]
    return np.fft.irfft2(f * np.exp(-2 * (math.pi * sigma) ** 2 * (kx ** 2 + ky ** 2)), s=a.shape)


class Canvas:
    """The texture being built: colour (H x W x 3, 0..1) and height (0..1), wrapping."""

    def __init__(self, rgb, height):
        self.rgb = rgb
        self.h = height
        self.size = rgb.shape[0]

    def region(self, x0, y0, x1, y1):
        rows = np.arange(int(math.floor(y0)), int(math.ceil(y1)) + 1)
        cols = np.arange(int(math.floor(x0)), int(math.ceil(x1)) + 1)
        return rows, cols

    def put(self, rows, cols, cover, color, lift, shadow=0.0, shadow_r=2.0, light=(-0.5, -0.6)):
        """cover/lift (len(rows) x len(cols)), color (... x 3). A contact shadow (cover blurred,
        moved away from the light) darkens what is under the piece first."""
        if not cover.any():
            return
        ix = np.ix_(rows % self.size, cols % self.size)
        if shadow > 0:
            pad = int(shadow_r * 3) + 2
            big = np.zeros((cover.shape[0] + 2 * pad, cover.shape[1] + 2 * pad))
            big[pad:-pad, pad:-pad] = cover
            sh = np.asarray(Image.fromarray((big * 255).astype(np.uint8)).filter(
                ImageFilter.GaussianBlur(shadow_r))).astype(np.float64) / 255
            dx, dy = int(round(-light[0] * shadow_r)), int(round(-light[1] * shadow_r))
            sh = np.roll(np.roll(sh, dy, 0), dx, 1)
            r2 = np.arange(rows[0] - pad, rows[-1] + pad + 1)
            c2 = np.arange(cols[0] - pad, cols[-1] + pad + 1)
            ix2 = np.ix_(r2 % self.size, c2 % self.size)
            self.rgb[ix2] *= (1 - shadow * np.clip(sh, 0, 1))[..., None]
        c = cover[..., None]
        self.rgb[ix] = self.rgb[ix] * (1 - c) + color * c
        self.h[ix] = np.minimum(1.0, self.h[ix] + lift * cover)


def polyline(rng, p0, angle, length, segments, wobble_deg):
    pts = [np.array(p0, float)]
    a = angle
    for _ in range(segments):
        a += math.radians(rng.normal(0, wobble_deg))
        pts.append(pts[-1] + length / segments * np.array([math.cos(a), math.sin(a)]))
    return np.array(pts)


def draw_twig(cv, rng, pts, r0, r1, color, height_px_to_h, shadow):
    """A round stick along the polyline pts, radius r0 at the start to r1 at the end."""
    m = r0 + 3
    x0, y0 = pts[:, 0].min() - m, pts[:, 1].min() - m
    x1, y1 = pts[:, 0].max() + m, pts[:, 1].max() + m
    rows, cols = cv.region(x0, y0, x1, y1)
    Y, X = np.meshgrid(rows + 0.5, cols + 0.5, indexing='ij')
    best = np.full(X.shape, 1e9)
    across = np.zeros(X.shape)
    radius = np.full(X.shape, r0)
    along = np.zeros(X.shape)
    total = np.sum(np.linalg.norm(np.diff(pts, axis=0), axis=1))
    done = 0.0
    for a, b in zip(pts[:-1], pts[1:]):
        d = b - a
        L = max(np.linalg.norm(d), 1e-6)
        u = d / L
        t = np.clip(((X - a[0]) * u[0] + (Y - a[1]) * u[1]) / L, 0, 1)
        px, py = a[0] + t * d[0], a[1] + t * d[1]
        dist = np.hypot(X - px, Y - py)
        f = (done + t * L) / total
        r = r0 + (r1 - r0) * f
        sd = dist - r
        take = sd < best
        best = np.where(take, sd, best)
        side = np.sign((X - px) * -u[1] + (Y - py) * u[0])
        across = np.where(take, side * dist, across)
        radius = np.where(take, r, radius)
        along = np.where(take, done + t * L, along)
        done += L
    cover = np.clip(0.5 - best, 0, 1)
    nx = np.clip(across / np.maximum(radius, 0.3), -1, 1)
    nz = np.sqrt(np.clip(1 - nx * nx, 0, 1))
    # Round: lit along the top, darker to the sides (a little more on one side), bark streaks.
    streak = 1 + 0.10 * np.sin(nx * 7.0 + along * 0.05) + 0.05 * np.sin(along * 0.9 + nx * 3)
    shade = (0.48 + 0.55 * nz + 0.10 * nx) * streak
    col = np.clip(color[None, None, :] * shade[..., None], 0, 1)
    lift = height_px_to_h * 2 * radius * nz
    cv.put(rows, cols, cover, col, lift, shadow=shadow, shadow_r=max(1.5, r0 * 1.4))


def draw_leaf(cv, rng, c, angle, length, width, color, height_px_to_h, shadow):
    m = length / 2 + 3
    rows, cols = cv.region(c[0] - m, c[1] - m, c[0] + m, c[1] + m)
    Y, X = np.meshgrid(rows + 0.5, cols + 0.5, indexing='ij')
    ca, sa = math.cos(angle), math.sin(angle)
    lu = ((X - c[0]) * ca + (Y - c[1]) * sa) / (length / 2)       # -1 .. 1 along the leaf
    lv = (-(X - c[0]) * sa + (Y - c[1]) * ca) / (width / 2)        # across
    tipness = rng.uniform(0.6, 1.1)
    half = np.clip(1 - lu * lu, 0, 1) ** 0.75 * (1 - 0.25 * np.clip(lu, 0, 1) ** tipness)
    sd = (np.abs(lv) - half) * (width / 2)
    stem = (np.abs(lv) * width / 2 < 0.6) & (lu < -0.95) & (lu > -1.25)
    cover = np.clip(0.5 - sd, 0, 1) * (np.abs(lu) <= 1.02)
    cover = np.maximum(cover, stem.astype(float))
    curl = rng.uniform(0.0, 0.9)
    rel = np.clip(np.abs(lv) / np.maximum(half, 1e-3), 0, 1)
    vein = 1 - 0.22 * np.exp(-(lv * width / 2) ** 2 / 0.5) - 0.06 * (np.abs(np.sin((lu * 5 + np.abs(lv) * 2.5) * math.pi)) < 0.12)
    fold = 1 + 0.12 * np.sign(lv) * rng.choice([-1, 1])
    shade = (0.85 + 0.25 * rel * curl * np.sign(rng.normal())) * vein * fold
    mottle = 1 + 0.10 * np.sin(lu * rng.uniform(4, 9) + lv * rng.uniform(2, 5))
    col = np.clip(color[None, None, :] * (shade * mottle)[..., None], 0, 1)
    lift = height_px_to_h * (1.2 + curl * 3.0 * rel * rel) * cover
    cv.put(rows, cols, cover, col, lift, shadow=shadow, shadow_r=max(1.2, width * 0.12))


def draw_pebble(cv, rng, c, r1, r2, angle, color, height_px_to_h, shadow):
    m = max(r1, r2) + 3
    rows, cols = cv.region(c[0] - m, c[1] - m, c[0] + m, c[1] + m)
    Y, X = np.meshgrid(rows + 0.5, cols + 0.5, indexing='ij')
    ca, sa = math.cos(angle), math.sin(angle)
    u = ((X - c[0]) * ca + (Y - c[1]) * sa) / r1
    v = (-(X - c[0]) * sa + (Y - c[1]) * ca) / r2
    q = u * u + v * v
    rr = np.sqrt(q)
    cover = np.clip((1 - rr) * min(r1, r2) + 0.5, 0, 1)
    dome = np.sqrt(np.clip(1 - q, 0, 1))
    speck = 1 + 0.08 * np.sin(u * 9 + v * 7) * np.sin(v * 11 - u * 5)
    shade = (0.55 + 0.5 * dome - 0.12 * (u * 0.5 + v * 0.6)) * speck
    col = np.clip(color[None, None, :] * shade[..., None], 0, 1)
    lift = height_px_to_h * 1.6 * min(r1, r2) * dome
    cv.put(rows, cols, cover, col, lift, shadow=shadow, shadow_r=max(1.2, min(r1, r2) * 0.8))


def sample_points(rng, density, n):
    """n positions (x, y in pixels) drawn from a density map (tiles)."""
    h, w = density.shape
    p = density.ravel() / density.sum()
    idx = rng.choice(h * w, size=n, p=p)
    return np.stack([idx % w + rng.random(n), idx // w + rng.random(n)], 1)


def make_litter(entry, base_rgba, rng):
    S = base_rgba.shape[0]
    rgb = base_rgba[..., :3].copy()
    a = base_rgba[..., 3]
    lo = np.percentile(a, 2)
    an = np.clip((a - lo) / max(1 - lo, 1e-3), 0, 1)
    # Top-anchored: most of the ground sits near the top (a surface sunk deep slides at grazing
    # views); ground_relief = how far its dips go below ground_top.
    top = float(entry.get('ground_top', 0.86))
    height = top - float(entry.get('ground_relief', 0.2)) * (1 - an)
    cv = Canvas(rgb, height)
    boost = float(entry.get('height_boost', 2.0))
    # Full height range = PGS_POM_DEPTH (0.018) of the tile, in pixels of this texture.
    range_px = float(entry.get('range_tile', 0.018)) * S
    px_to_h = boost / range_px
    shadow = float(entry.get('shadow', 0.45))

    ground = rgb.reshape(-1, 3).mean(0)
    glum = float(ground @ [0.3, 0.59, 0.11])

    def tone(target, k=0.65):
        """A colour between the ground's and a natural target, at the ground's brightness."""
        t = np.array(target, float)
        c = (1 - k) * ground + k * t
        lum = float(c @ [0.3, 0.59, 0.11])
        return c * (glum / max(lum, 1e-3)) ** 0.5

    bark = [tone((0.36, 0.27, 0.19)) * 0.75, tone((0.45, 0.35, 0.25)) * 0.9, tone((0.62, 0.58, 0.50), 0.8) * 1.15,
            tone((0.28, 0.22, 0.17)) * 0.6]
    leaves = [tone((0.66, 0.50, 0.30), 0.75) * 1.15, tone((0.48, 0.32, 0.19), 0.75), tone((0.30, 0.21, 0.13), 0.7) * 0.8,
              tone((0.58, 0.32, 0.18), 0.75), tone((0.46, 0.45, 0.24), 0.6)]
    stones = [tone((0.50, 0.47, 0.42), 0.5) * 0.95, tone((0.42, 0.37, 0.31), 0.5) * 0.85, tone((0.56, 0.53, 0.48), 0.55)]

    # Drifts: smooth tiling noise; litter gathers where it is high.
    n = rng.random((S // 8, S // 8))
    field = tile_blur(n, S / 8 * float(entry.get('drift_scale', 0.06)))
    field = (field - field.min()) / max(np.ptp(field), 1e-6)
    field = np.asarray(Image.fromarray((field * 255).astype(np.uint8)).resize((S, S), Image.BICUBIC)).astype(np.float64) / 255
    drift = float(entry.get('drift', 0.6))
    density = (1 - drift) + drift * field ** 2 * 3
    density = np.maximum(density, 1e-3)

    def rng_range(key, default):
        lo_, hi_ = entry.get(key, default)
        return lambda: rng.uniform(lo_, hi_) * S

    # Pebbles first (under everything), then leaves, sticks, twigs, a few leaves on top.
    psize = rng_range('pebble_size', [0.002, 0.007])
    for p in sample_points(rng, density, int(entry.get('pebbles', 160))):
        r = psize()
        draw_pebble(cv, rng, p, r, r * rng.uniform(0.6, 1.0), rng.uniform(0, math.pi),
                    stones[rng.integers(len(stones))] * rng.uniform(0.85, 1.15), px_to_h, shadow)
    lsize = rng_range('leaf_size', [0.008, 0.02])
    leaf_pts = sample_points(rng, density, int(entry.get('leaves', 220)))
    split = int(len(leaf_pts) * 0.8)

    def leaf(p):
        L = lsize()
        draw_leaf(cv, rng, p, rng.uniform(0, 2 * math.pi), L, L * rng.uniform(0.35, 0.6),
                  leaves[rng.integers(len(leaves))] * rng.uniform(0.85, 1.15), px_to_h, shadow * 0.8)

    for p in leaf_pts[:split]:
        leaf(p)
    slen, swid = rng_range('stick_len', [0.12, 0.22]), rng_range('stick_width', [0.007, 0.012])
    for p in sample_points(rng, density, int(entry.get('sticks', 5))):
        L, w = slen(), swid()
        pts = polyline(rng, p, rng.uniform(0, 2 * math.pi), L, 6, 6)
        col = bark[rng.integers(len(bark))] * rng.uniform(0.85, 1.1)
        draw_twig(cv, rng, pts, w / 2, w / 2 * 0.75, col, px_to_h, shadow)
        for _ in range(rng.integers(0, 3)):
            k = rng.integers(1, len(pts) - 1)
            ang = math.atan2(*(pts[k + 1] - pts[k])[::-1]) + math.radians(rng.choice([-1, 1]) * rng.uniform(25, 50))
            br = polyline(rng, pts[k], ang, L * rng.uniform(0.15, 0.35), 3, 10)
            draw_twig(cv, rng, br, w / 2 * 0.55, w / 2 * 0.3, col * 0.95, px_to_h, shadow)
    tlen, twid = rng_range('twig_len', [0.03, 0.11]), rng_range('twig_width', [0.0012, 0.004])
    for p in sample_points(rng, density, int(entry.get('twigs', 90))):
        L, w = tlen(), twid()
        pts = polyline(rng, p, rng.uniform(0, 2 * math.pi), L, int(rng.integers(3, 7)), 12)
        col = bark[rng.integers(len(bark))] * rng.uniform(0.85, 1.15)
        draw_twig(cv, rng, pts, w / 2, w / 2 * 0.6, col, px_to_h, shadow)
        if rng.random() < 0.5:
            k = rng.integers(1, len(pts) - 1)
            ang = math.atan2(*(pts[k + 1] - pts[k])[::-1]) + math.radians(rng.choice([-1, 1]) * rng.uniform(25, 50))
            br = polyline(rng, pts[k], ang, L * rng.uniform(0.25, 0.5), 2, 15)
            draw_twig(cv, rng, br, w / 2 * 0.6, w / 2 * 0.35, col, px_to_h, shadow)
    for p in leaf_pts[split:]:
        leaf(p)
    # Soft height edges (hard steps smear in the parallax march).
    h = tile_blur(cv.h, float(entry.get('height_blur', 1.2)))
    return np.concatenate([np.clip(cv.rgb, 0, 1), np.clip(h, 0, 1)[..., None]], -1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('config')
    ap.add_argument('--only', default='')
    ap.add_argument('--preview', default='')
    args = ap.parse_args()
    cfg = json.load(open(args.config))
    previews = []
    for entry in cfg['items']:
        name = entry['name']
        if args.only not in name:
            continue
        base_dir = ROOT / entry.get('base', cfg['out'])
        keep_dir = ROOT / cfg['keep'] if cfg.get('keep') else None
        src = base_dir / name
        if keep_dir:
            keep_dir.mkdir(parents=True, exist_ok=True)
            if not (keep_dir / name).exists():
                shutil.copy2(src, keep_dir / name)
            src = keep_dir / name
        base = np.asarray(Image.open(src).convert('RGBA')).astype(np.float64) / 255.0
        out = make_litter(entry, base, np.random.default_rng(int(entry.get('seed', 3))))
        dst = ROOT / cfg['out'] / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray((out * 255 + 0.5).astype(np.uint8), 'RGBA').save(dst)
        print('  %s <- litter' % name)
        previews.append((base, out))
    if args.preview and previews:
        rows = []
        for base, out in previews:
            ims = [Image.fromarray((x[..., :3] * 255).astype(np.uint8)) for x in (base, out)]
            ims.append(Image.fromarray((out[..., 3] * 255).astype(np.uint8)).convert('RGB'))
            row = Image.new('RGB', (3 * 1024, 1024))
            for k, im in enumerate(ims):
                row.paste(im.resize((1024, 1024), Image.LANCZOS), (k * 1024, 0))
            rows.append(row)
        sheet = Image.new('RGB', (3 * 1024, 1024 * len(rows)))
        for k, r in enumerate(rows):
            sheet.paste(r, (0, k * 1024))
        sheet.save(args.preview)


if __name__ == '__main__':
    sys.exit(main())
