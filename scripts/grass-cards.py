"""Grass cards (cut-out textures of grass clumps and grass fringes) redrawn as real, crisp blades:
the originals' 1-bit alpha at 32-64 px height upscales to blocky stair-steps. Each blade is a thin
tapered curve rooted on the card's root line, reaching up to the original's silhouette, coloured
from the original where it grows (darker at the base, a lighter midrib), back blades darker than
front ones. The original's solid interior (the dense mass of a fringe) is kept under the blades.

usage: tools/texenv/Scripts/python.exe scripts/grass-cards.py <config.json> [--only <name part>] [--preview <png>]

config.json: { "out": "textures/replace/materials", "scale": 4,
               "sources": ["textures/replace", "textures/dump"],
               "cards": [ { "name": "t4-256x64-....png", "grow": "up" | "down", "density": 1.0,
                            "width": 1.0, "lean": 12, "keep_interior": 6 }, ... ] }

grow: "up" = blades grow from the bottom edge upwards, "down" = they hang from the top edge.
density: blades per original-pixel of silhouette width (x1.0 = about one blade per 1.5 original
pixels). width: blade width scale. lean: random lean, degrees. keep_interior: original pixels the
solid interior is eroded by before it is kept under the blades (0 = blades only).
"""
import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent


def find(dirs, name, skip_replace=False):
    for d in dirs:
        if skip_replace and d.startswith('textures/replace'):
            continue
        p = ROOT / d / name
        if p.exists():
            return p
    return None


def column_profile(alpha, thresh=0.5):
    """Per column: top-most row with alpha >= thresh (rows grow downwards; -1 = none)."""
    h, w = alpha.shape
    on = alpha >= thresh
    top = np.where(on.any(0), on.argmax(0), -1)
    bottom = np.where(on.any(0), h - 1 - on[::-1].argmax(0), -1)
    return top, bottom


def smooth1d(x, r):
    if r <= 0:
        return x
    k = np.exp(-0.5 * (np.arange(-3 * r, 3 * r + 1) / r) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(x, 3 * r, mode='edge'), k, mode='valid')


def make_card(entry, up_rgba, orig_rgba, scale, rng):
    """up_rgba: upscale (H x W x 4, 0..1, H = scale x orig height); orig_rgba: original."""
    grow_down = entry.get('grow', 'up') == 'down'
    if grow_down:
        up_rgba = up_rgba[::-1]
        orig_rgba = orig_rgba[::-1]
    oh, ow = orig_rgba.shape[:2]
    H, W = up_rgba.shape[:2]
    s = H / oh
    oa = orig_rgba[..., 3]
    top, bottom = column_profile(oa)
    has = top >= 0
    if not has.any():
        return None
    # Silhouette top per output column (smoothed a little, in output pixels) and root line.
    xs = np.arange(ow)
    top_f = np.interp(xs, xs[has], top[has]).astype(np.float64)
    bot_f = np.interp(xs, xs[has], bottom[has]).astype(np.float64)
    cover = np.zeros(ow)
    cover[has] = 1.0
    cover = smooth1d(cover, 1)

    rgb = up_rgba[..., :3]
    ss = 2  # supersampling for antialiased blades
    canvas = Image.new('RGBA', (W * ss, H * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    density = float(entry.get('density', 1.0))
    n = int(density * cover.sum() / 1.5)
    width_k = float(entry.get('width', 1.0))
    lean_sd = math.radians(float(entry.get('lean', 12)))
    # Back to front: depth 0 (back, darker, shorter) .. 1 (front).
    depth = np.sort(rng.random(n))
    # Blades grow in clumps: clump centres where the card has grass (weighted by coverage), each
    # blade rooted near one and leaning away from its centre (a fan).
    p = cover / cover.sum()
    clump_w = float(entry.get('clump', 3.0))                    # clump root spread, original px
    n_clumps = max(1, int(cover.sum() / max(clump_w * 2.0, 1.0)))
    centres = rng.choice(ow, size=n_clumps, p=p) + rng.random(n_clumps)
    which = rng.integers(0, n_clumps, n)
    spread = rng.normal(0, clump_w * 0.5, n)
    root_x = np.clip(centres[which] + spread, 0, ow - 1e-3)
    fan = spread / max(clump_w, 1e-3) * math.radians(float(entry.get('fan', 18)))
    blur_rgb = np.asarray(Image.fromarray((rgb * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(s * 0.6))).astype(np.float64) / 255.0
    alpha_up = up_rgba[..., 3]
    for i in range(n):
        x0o = root_x[i]
        xi = min(int(x0o), ow - 1)
        root_y = bot_f[xi] + 1.0 - rng.random() * 1.5          # original pixels
        tip_reach = top_f[xi]
        lmin, lmax = (float(v) for v in entry.get('length', [0.45, 1.0]))
        length = (root_y - tip_reach) * (lmin + (lmax - lmin) * rng.random()) * (0.85 + 0.2 * depth[i])
        if length < 1.0:
            continue
        lean = rng.normal(0, lean_sd) + fan[i]
        bend = rng.normal(0, 0.35) * length                    # sideways bend of the tip
        L = length * s
        x0, y0 = x0o * s, root_y * s
        base_w = s * width_k * (0.55 + 0.55 * rng.random()) * (0.7 + 0.3 * min(1.0, length / 12.0))
        # Spine: quadratic curve root -> tip, bending sideways.
        tip = np.array([x0 + math.sin(lean) * L + bend * s * 0.3, y0 - math.cos(lean) * L])
        ctrl = np.array([x0 + math.sin(lean) * L * 0.5, y0 - math.cos(lean) * L * 0.55])
        t = np.linspace(0, 1, 14)[:, None]
        pts = (1 - t) ** 2 * np.array([x0, y0]) + 2 * (1 - t) * t * ctrl + t ** 2 * tip
        d = np.gradient(pts, axis=0)
        nrm = np.stack([-d[:, 1], d[:, 0]], 1)
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-6)
        wid = base_w * (1 - t[:, 0]) ** 0.8 + 0.15
        left = pts + nrm * wid[:, None] / 2
        right = pts - nrm * wid[:, None] / 2
        # Colour from the original where the blade grows (mid-blade), else near its root.
        cy = int(np.clip((y0 - L * 0.5) , 0, H - 1))
        cx = int(np.clip(pts[7, 0], 0, W - 1))
        if alpha_up[cy, cx] < 0.3:
            cy = int(np.clip(y0 - L * 0.15, 0, H - 1))
            cx = int(np.clip(x0, 0, W - 1))
        c = blur_rgb[cy, cx] * (0.82 + 0.3 * depth[i]) * (0.92 + 0.16 * rng.random())
        # Two halves: the lit side and the shaded side of the blade (a midrib between them).
        lit = np.clip(c * 1.12, 0, 1)
        shade = np.clip(c * 0.78, 0, 1)
        base = np.clip(c * 0.6, 0, 1)
        segs = len(pts) - 1
        for k in range(segs):
            f = k / segs
            mix = 0.35 + 0.65 * min(1.0, f * 2.5)              # darker towards the root
            cl = tuple(int(255 * (base[j] * (1 - mix) + lit[j] * mix)) for j in range(3)) + (255,)
            cs = tuple(int(255 * (base[j] * (1 - mix) + shade[j] * mix)) for j in range(3)) + (255,)
            quad_l = [tuple(left[k] * ss), tuple(left[k + 1] * ss), tuple(pts[k + 1] * ss), tuple(pts[k] * ss)]
            quad_r = [tuple(pts[k] * ss), tuple(pts[k + 1] * ss), tuple(right[k + 1] * ss), tuple(right[k] * ss)]
            draw.polygon(quad_l, fill=cl)
            draw.polygon(quad_r, fill=cs)
    blades = np.asarray(canvas.resize((W, H), Image.LANCZOS)).astype(np.float64) / 255.0
    ba = blades[..., 3:4]
    brgb = blades[..., :3] / np.maximum(ba, 1e-4)

    # The original's solid interior (eroded) under the blades: dense masses stay as painted.
    keep = float(entry.get('keep_interior', 6))
    if keep > 0:
        er = Image.fromarray((oa >= 0.5).astype(np.uint8) * 255).filter(ImageFilter.MinFilter(int(2 * keep) + 1 if keep >= 1 else 1))
        inner = np.asarray(er.resize((W, H), Image.BILINEAR).filter(ImageFilter.GaussianBlur(s * 0.8))).astype(np.float64) / 255.0
    else:
        inner = np.zeros((H, W))
    inner = inner[..., None]
    out_rgb = brgb * ba + rgb * inner * (1 - ba)
    out_a = ba + inner * (1 - ba)
    out_rgb = out_rgb / np.maximum(out_a, 1e-4)
    out = np.concatenate([out_rgb, out_a], -1)
    # Unpremultiplied colour bleeds out under transparent pixels (no dark fringes when filtered).
    bleed = np.asarray(Image.fromarray((np.clip(out_rgb, 0, 1) * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(3))).astype(np.float64) / 255.0
    wa = np.asarray(Image.fromarray((out_a[..., 0] * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(3))).astype(np.float64)[..., None] / 255.0
    fill = bleed / np.maximum(wa, 1e-3)
    out[..., :3] = np.where(out_a > 0.02, out[..., :3], np.clip(fill, 0, 1))
    if grow_down:
        out = out[::-1]
    return np.clip(out, 0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('config')
    ap.add_argument('--only', default='')
    ap.add_argument('--preview', default='')
    args = ap.parse_args()
    cfg = json.load(open(args.config))
    scale = int(cfg.get('scale', 4))
    previews = []
    for entry in cfg['cards']:
        name = entry['name']
        if args.only not in name:
            continue
        orig_p = find(cfg['sources'], name, skip_replace=True)
        up_p = find(cfg['sources'], name)
        if orig_p is None or up_p is None:
            print('  missing source for', name)
            continue
        orig = np.asarray(Image.open(orig_p).convert('RGBA')).astype(np.float64) / 255.0
        size = (orig.shape[1] * scale, orig.shape[0] * scale)
        up = np.asarray(Image.open(up_p).convert('RGBA').resize(size, Image.BICUBIC)).astype(np.float64) / 255.0
        out = make_card(entry, up, orig, scale, np.random.default_rng(int(entry.get('seed', 7))))
        if out is None:
            print('  no grass in', name)
            continue
        dst = ROOT / cfg['out'] / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray((out * 255 + 0.5).astype(np.uint8), 'RGBA').save(dst)
        print('  %s <- %s blades' % (name, entry.get('grow', 'up')))
        previews.append((up, out))
    if args.preview and previews:
        W = 1000
        rows = []
        for up, out in previews:
            for img in (up, out):
                im = Image.fromarray((img * 255).astype(np.uint8), 'RGBA')
                im = im.resize((W, max(1, int(im.height * W / im.width))), Image.LANCZOS)
                bg = Image.new('RGBA', im.size, (120, 90, 160, 255))
                rows.append(Image.alpha_composite(bg, im).convert('RGB'))
        sheet = Image.new('RGB', (W, sum(r.height + 6 for r in rows)), (20, 20, 20))
        y = 0
        for r in rows:
            sheet.paste(r, (0, y))
            y += r.height + 6
        sheet.save(args.preview)


if __name__ == '__main__':
    sys.exit(main())
