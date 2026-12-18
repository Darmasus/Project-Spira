"""Height maps for the upscaled replacement textures: the game draws surfaces with a height map
with real depth (parallax occlusion mapping), merging the height into the replacement's alpha
when it loads it.

usage: tools/texenv/Scripts/python.exe scripts/tex-heights.py <height model> <replace dir> <dump dir> <out dir>
           [--force] [--only <name part>] [--sheet <png>] [--limit N]

Writes <out dir>/<same name>.png (8-bit grey, white = high, the upscale's size) for every upscale
in <replace dir> (not its sub-folders) whose texture the game draws on 3D geometry (the dump's
index.csv) and is fully opaque (its alpha is needed otherwise: leaves, grass, glass). Heights come
from a 1x height model (PBRify Height) on the upscale, lightly smoothed (painted speckles are not
bumps), stretched to the full range, painted dark lines (joints, grooves, cracks) cut in a little,
and scaled by --amount so plain surfaces are not exaggerated. Soft surfaces the model sees little
relief in (sand, dirt) get proportionally less and smoother relief, or they look crumpled; smooth
pictures (skies, glows, gradients), mostly black ones (effects) and plain ones (logo screens) stay
flat. Then refine(): narrow grooves keep their depth, broad soft relief is scaled down (it read as
lumps: bulging deck planks, rails like crumpled clay), brown wood grain flattest with shallow grain
grooves. --refine-existing applies only that to maps made before it (in place, tagged, no model).
Previous maps: textures/heights-before-delump; previous script: scripts/tex-heights.before-delump.py.
"""
import argparse
import importlib.util
import os
import sys
import time

import numpy as np
import torch
from PIL import Image
from spandrel import ModelLoader

_here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('texup', os.path.join(_here, 'tex-upscale.py'))
texup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(texup)


def wrap_blur(arr, radius):
    h, w = arr.shape
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.fftfreq(w)[None, :]
    g = np.exp(-2.0 * np.pi ** 2 * radius ** 2 * (fx ** 2 + fy ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(arr.astype(np.float64)) * g))


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


# The height model's own range (2nd..98th percentile, 0..1) on stone, joints, roots and carvings
# is 0.25..0.42; on sand and dirt 0.05..0.18. Below this, relief is scaled down and smoothed.
STRUCTURED_RANGE = 0.25


def structure(raw):
    """0..1: how much relief the height model sees (1 = stone, joints; less = sand, dirt)."""
    h = wrap_blur(raw, raw.shape[1] * 0.003)
    return min(1.0, float(np.percentile(h, 98) - np.percentile(h, 2)) / STRUCTURED_RANGE)


def flat_reason(orig_rgb):
    """Why a texture stays flat whatever the model says, or None: smooth pictures (skies, glows,
    gradients: little texel-scale detail for their large-scale variation) and mostly black ones
    (additive effects, logo screens)."""
    lum = orig_rgb @ np.array([0.3, 0.59, 0.11])
    if (lum < 0.06).mean() > 0.5:
        return 'dark'
    if (np.abs(lum - np.median(lum)) < 0.015).mean() > 0.6:
        return 'plain'
    fine = (lum - wrap_blur(lum, 1.0)).std()
    coarse = (wrap_blur(lum, 6.0) - lum.mean()).std()
    if fine < 0.2 * coarse or lum.std() < 0.01:
        return 'smooth'
    return None


def shape_height(raw, rgb, amount, joint_cut):
    """raw: model height 0..1; rgb: the upscale 0..1. Returns 0..1 (1 = top surface)."""
    s = raw.shape[1]
    k = structure(raw)
    amount *= k * k
    h = wrap_blur(raw, s * (0.003 + 0.009 * (1.0 - k)))
    lo, hi = np.percentile(h, 2), np.percentile(h, 98)
    h = np.clip((h - lo) / max(hi - lo, 1e-4), 0, 1)
    lum = rgb @ np.array([0.3, 0.59, 0.11])
    darker = wrap_blur(lum, s * 0.008) - lum
    lines = smoothstep(0.4, 0.6, wrap_blur(smoothstep(0.02, 0.09, darker), s * 0.003))
    h = h * (1.0 - joint_cut * lines)
    # Top-anchored: the bulk of the surface (75th percentile and up) is the top, only grooves,
    # gaps and cracks go down. Otherwise the whole surface sinks below the geometry and the
    # image slides off narrow pieces (planks look shrunk).
    h = np.clip(h / max(float(np.percentile(h, 75)), 1e-3), 0, 1)
    return 1.0 - amount * (1.0 - h)


# --- Refinement (2026-11-10): the model's broad soft relief reads as lumps under parallax (ship
# deck planks bulging, painted rails like crumpled clay). Depth below the top is split into narrow
# grooves (joints, seams, cracks, carving lines, chips: kept) and broad relief (scaled down);
# brown wood grain gets less broad relief still and shallow grain grooves. Radii are in upscale
# pixels (4 per original texel). Height PNGs made this way carry the text chunk HEIGHTS_TAG.
# v3 (2026-11-11, the ship's stone rail still crumpled): refine_v3() on top of v2 fills specks
# (small round pits from dark flecks in the paint; cracks and seams are long and stay) and keeps a
# further KEEP_BROAD_V3 of the broad relief (stone about 14% of the model's, wood 7%), and sharpens
# grooves (GROOVE_POWER).
HEIGHTS_TAG = ('ffx-heights', 'refined-v3')
V2_TAG = 'refined-v2'
NARROW_RADIUS = 6       # grooves narrower than ~13 px (3 original texels) stay at full depth
KEEP_BROAD = 0.4        # share of the broad relief kept
KEEP_BROAD_WOOD = 0.2
GRAIN_DEPTH = 0.25      # grain grooves, as a share of --amount
SPECK_SIZE = 12         # pits at most this many px across (3 original texels) and roundish: filled
KEEP_BROAD_V3 = 0.35
GROOVE_POWER = 2.0       # v3 depth curve (see refine_v3)


def dir_blur(arr, r_along, r_across, theta):
    """Gaussian blur (wrapping) with different radii along and across the direction theta."""
    h, w = arr.shape
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.fftfreq(w)[None, :]
    c, s = np.cos(theta), np.sin(theta)
    f_along = fx * c + fy * s
    f_across = -fx * s + fy * c
    g = np.exp(-2.0 * np.pi ** 2 * (r_along ** 2 * f_along ** 2 + r_across ** 2 * f_across ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(arr.astype(np.float64)) * g))


def _sliding(a, r, axis, fn):
    """Running max/min over 2r+1 samples along axis (wrapping), by doubling."""
    out, covered, step = a.copy(), 0, 1
    while covered < r:
        s = min(step, r - covered)
        out = fn(out, fn(np.roll(out, s, axis), np.roll(out, -s, axis)))
        covered += s
        step *= 2
    return out


def grey_opening(a, r):
    e = _sliding(_sliding(a, r, 0, np.minimum), r, 1, np.minimum)
    return _sliding(_sliding(e, r, 0, np.maximum), r, 1, np.maximum)


def wood_grain(orig_rgb):
    """(True if brown with one strong grain direction, grain direction in radians)."""
    lum = orig_rgb @ np.array([0.3, 0.59, 0.11])
    gy, gx = np.gradient(wrap_blur(lum, 0.7))
    jxx, jyy, jxy = (gx * gx).mean(), (gy * gy).mean(), (gx * gy).mean()
    coherence = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2) / max(jxx + jyy, 1e-12)
    theta = 0.5 * np.arctan2(2 * jxy, jxx - jyy) + np.pi / 2
    r, g, b = orig_rgb.reshape(-1, 3).mean(0)
    brown = r > g > b and r - b > 0.08 and lum.mean() > 0.12
    return bool(coherence >= 0.5 and brown), float(theta)


def refine(height, up_rgb, orig_rgb, amount=0.75):
    """height 0..1 (1 = top) from shape_height; up_rgb the upscale, orig_rgb the original (0..1,
    or None when the dump is missing). Returns (refined height, 'wood' or 'soft')."""
    d = 1.0 - height
    broad = grey_opening(d, NARROW_RADIUS)
    broad = np.minimum(wrap_blur(broad, NARROW_RADIUS * 0.5), d)
    narrow = d - broad
    wood, theta = wood_grain(orig_rgb) if orig_rgb is not None else (False, 0.0)
    if not wood:
        return np.clip(1.0 - narrow - KEEP_BROAD * broad, 0, 1), 'soft'
    d = narrow + KEEP_BROAD_WOOD * broad
    if narrow.mean() < 0.3 * max(float((narrow + broad).mean()), 1e-6):
        # Plain grain (no seams or carving to speak of): streaks darker than their neighbours
        # across the grain become shallow grooves, continuous along it.
        lum = up_rgb @ np.array([0.3, 0.59, 0.11])
        darker = np.clip(dir_blur(lum, 2.0, 5.0, theta) - dir_blur(lum, 3.0, 0.7, theta), 0, None)
        grooves = np.clip(darker / max(float(np.percentile(darker, 99)), 1e-4), 0, 1)
        d = np.maximum(d, amount * GRAIN_DEPTH * grooves)
    return np.clip(1.0 - d, 0, 1), 'wood'


def line_opening(a, r, angle):
    """Grey opening (wrapping) with a line 2r+1 px long at angle: what fits a line segment there."""
    steps = {(int(round(k * np.sin(angle))), int(round(k * np.cos(angle)))) for k in range(-r, r + 1)}
    ero = None
    for dy, dx in steps:
        v = np.roll(a, (dy, dx), (0, 1))
        ero = v if ero is None else np.minimum(ero, v)
    out = None
    for dy, dx in steps:
        v = np.roll(ero, (-dy, -dx), (0, 1))
        out = v if out is None else np.maximum(out, v)
    return out


def despeckle(height):
    """Fills small round pits (dark flecks the model read as holes): of the narrow relief only what
    a line SPECK_SIZE px long fits into in some direction (cracks, seams, grooves) stays."""
    d = 1.0 - height
    narrow = d - np.minimum(wrap_blur(grey_opening(d, 4), 2.0), d)
    kept = np.zeros_like(narrow)
    for i in range(8):
        kept = np.maximum(kept, line_opening(narrow, SPECK_SIZE // 2, np.pi * i / 8))
    return np.clip(1.0 - (d - narrow + np.minimum(kept, narrow)), 0, 1)


def refine_v3(height):
    """v2 height -> v3: specks filled, broad relief cut further, grooves made crisp: depth squared
    (relative to the map's deepest), so the soft shoulders the model gives every groove (which make
    the stones or planks between them read as pillows) flatten while groove floors keep their depth."""
    d = 1.0 - despeckle(height)
    broad = grey_opening(d, NARROW_RADIUS)
    broad = np.minimum(wrap_blur(broad, NARROW_RADIUS * 0.5), d)
    d = (d - broad) + KEEP_BROAD_V3 * broad
    deepest = max(float(np.percentile(d, 99.5)), 1e-3)
    d = np.minimum(d, deepest) ** GROOVE_POWER / deepest ** (GROOVE_POWER - 1)
    return np.clip(1.0 - d, 0, 1)


def save_height(path, height):
    from PIL import PngImagePlugin
    info = PngImagePlugin.PngInfo()
    info.add_text(*HEIGHTS_TAG)
    tmp = path + '.tmp'
    Image.fromarray(np.clip(height * 255 + 0.5, 0, 255).astype(np.uint8), 'L').save(tmp, format='PNG', pnginfo=info)
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # the game is reading it right now
            time.sleep(0.25)
    os.remove(tmp)
    raise PermissionError(path)


def refined_tag(path):
    try:
        with Image.open(path) as im:
            return im.text.get(HEIGHTS_TAG[0], '')
    except Exception:
        return ''


def is_refined(path):
    return refined_tag(path) == HEIGHTS_TAG[1]


def refine_file(job):
    """--refine-existing worker: (height path, upscale path, dump path) -> kind or skip reason."""
    path, up_path, orig_path = job
    tag = refined_tag(path)
    if tag == HEIGHTS_TAG[1]:
        return 'already'
    height = np.array(Image.open(path).convert('L')).astype(np.float64) / 255.0
    if tag == V2_TAG:
        save_height(path, refine_v3(height))
        return 'v2 -> v3'
    if not os.path.exists(up_path):
        return 'no upscale'
    up = np.array(Image.open(up_path).convert('RGB')).astype(np.float64) / 255.0
    if up.shape[:2] != height.shape:
        up = np.array(Image.fromarray((up * 255).astype(np.uint8)).resize(height.shape[::-1], Image.BILINEAR)
                      ).astype(np.float64) / 255.0
    orig = (np.array(Image.open(orig_path).convert('RGB')).astype(np.float64) / 255.0
            if os.path.exists(orig_path) else None)
    new, kind = refine(height, up, orig)
    save_height(path, refine_v3(new))
    return kind


def refine_existing(args):
    """Refines height maps made before the refinement in place (no model run)."""
    from multiprocessing import Pool
    names = sorted(n for n in os.listdir(args.out) if n.lower().endswith('.png') and args.only in n)
    jobs = [(os.path.join(args.out, n), os.path.join(args.replace, n), os.path.join(args.dump, n)) for n in names]
    counts, t0 = {}, time.time()
    with Pool(args.jobs) as pool:
        for i, kind in enumerate(pool.imap_unordered(refine_file, jobs, chunksize=8)):
            counts[kind] = counts.get(kind, 0) + 1
            if (i + 1) % 500 == 0:
                print(f'{i + 1}/{len(jobs)} {counts} {time.time() - t0:.0f} s', flush=True)
    print(f'refined {len(jobs)} height maps in {time.time() - t0:.0f} s: {counts}', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('model')
    ap.add_argument('replace')
    ap.add_argument('dump')
    ap.add_argument('out')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--only', default='')
    ap.add_argument('--names', default='', help='file listing the texture names to do (one per line)')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--amount', type=float, default=0.75)
    ap.add_argument('--joint-cut', type=float, default=0.3)
    ap.add_argument('--min', type=int, default=32, help='skip textures smaller than this (original pixels)')
    ap.add_argument('--tile', type=int, default=256)
    ap.add_argument('--sheet', default='', help='also write a contact sheet (upscale | height) of what was made')
    ap.add_argument('--exclude', default='', help='file listing texture names that stay flat (one per line)')
    ap.add_argument('--refine-existing', action='store_true',
                    help='only refine the height maps already in <out dir> (made before the refinement), no model run')
    ap.add_argument('--jobs', type=int, default=4, help='worker processes for --refine-existing')
    args = ap.parse_args()
    if args.refine_existing:
        return refine_existing(args)
    excluded = set()
    if args.exclude and os.path.exists(args.exclude):
        excluded = set(line.strip() for line in open(args.exclude) if line.strip() and not line.startswith('#'))
    texup.PRECISION = 'bf16'

    use = {}
    index = os.path.join(args.dump, 'index.csv')
    if os.path.exists(index):
        for line in open(index, encoding='ascii', errors='replace'):
            parts = line.strip().split(',')
            if len(parts) >= 2:
                use.setdefault(parts[0] + '.png', parts[1])

    names = sorted(n for n in os.listdir(args.replace)
                   if n.lower().endswith('.png') and os.path.isfile(os.path.join(args.replace, n)) and args.only in n)
    if args.names:
        wanted = set(line.strip() for line in open(args.names) if line.strip())
        names = [n for n in names if n in wanted]
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    model = ModelLoader().load_from_file(args.model).eval().to(device)
    os.makedirs(args.out, exist_ok=True)
    made, skipped = [], {'2d': 0, 'alpha': 0, 'small': 0, 'no dump': 0, 'exists': 0, 'water/sky': 0, 'excluded': 0,
                         'dark': 0, 'plain': 0, 'smooth': 0}
    t0 = time.time()
    for name in names:
        dst = os.path.join(args.out, name)

        def flat(reason):
            skipped[reason] += 1
            if os.path.exists(dst):
                os.remove(dst)

        if name in excluded:
            flat('excluded')
            continue
        if use.get(name, '3d') != '3d':
            skipped['2d'] += 1
            continue
        orig_path = os.path.join(args.dump, name)
        if not os.path.exists(orig_path):
            skipped['no dump'] += 1
            continue
        orig = np.array(Image.open(orig_path).convert('RGBA'))
        if orig.shape[0] < args.min and orig.shape[1] < args.min:
            skipped['small'] += 1
            continue
        if orig[..., 3].min() < 250:
            skipped['alpha'] += 1
            continue
        up = np.array(Image.open(os.path.join(args.replace, name)).convert('RGB')).astype(np.float32) / 255.0
        # Water and sky (blue/teal) stay flat: animated or scrolling, relief makes them wobble.
        r, g, b = up.reshape(-1, 3).mean(0)
        if b > r + 0.06 and g > r + 0.02:
            flat('water/sky')
            continue
        reason = flat_reason(orig[..., :3].astype(np.float64) / 255.0)
        if reason:
            flat(reason)
            continue
        if not args.force and os.path.exists(dst):
            skipped['exists'] += 1
            continue
        mode = 'wrap' if texup.is_seamless((up * 255).astype(np.uint8)) else 'reflect'
        pad = min(texup.PAD, up.shape[0] - 1, up.shape[1] - 1) if mode == 'reflect' else texup.PAD
        padded = np.pad(up, ((pad, pad), (pad, pad), (0, 0)), mode=mode)
        raw = texup.run_model(model, padded, args.tile, device)[pad:pad + up.shape[0], pad:pad + up.shape[1]].mean(axis=2)
        height = shape_height(raw, up.astype(np.float64), args.amount, args.joint_cut)
        height, _ = refine(height, up.astype(np.float64), orig[..., :3].astype(np.float64) / 255.0, args.amount)
        height = refine_v3(height)
        save_height(dst, height)
        made.append(name)
        if len(made) % 50 == 0:
            print(f'{len(made)} height maps, {time.time() - t0:.0f} s', flush=True)
        if args.limit and len(made) >= args.limit:
            break
    print(f'made {len(made)} height maps in {time.time() - t0:.0f} s; skipped {skipped}', flush=True)

    if args.sheet and made:
        cols, cell = 4, 240
        rows = (len(made) + cols - 1) // cols
        sheet = Image.new('RGB', (cols * (2 * cell + 12), rows * (cell + 8)), (30, 30, 30))
        for i, name in enumerate(made):
            x, y = (i % cols) * (2 * cell + 12), (i // cols) * (cell + 8)
            sheet.paste(Image.open(os.path.join(args.replace, name)).convert('RGB').resize((cell, cell)), (x, y))
            sheet.paste(Image.open(os.path.join(args.out, name)).convert('RGB').resize((cell, cell)), (x + cell, y))
        sheet.save(args.sheet)


if __name__ == '__main__':
    sys.exit(main())
