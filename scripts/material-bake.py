"""Bakes a real-world PBR material (ambientCG-style folder: *_Color, *_NormalDX, *_Displacement,
*_AmbientOcclusion) into FFX replacement textures, so the game shows real stone/wood/... through
the existing texture replacement (PS2X_TEX_REPLACE; files under a "materials" folder win over
upscales of the same texture).

usage: tools/texenv/Scripts/python.exe scripts/material-bake.py <config.json> [--only <name part>]

config.json:
  { "out": "textures/replace/materials", "size": 2048,
    "materials": { "stone": "textures/materials/PavingStones138", ... },
    "textures": [ { "name": "t8-256x256-1f86...png", "material": "stone", "scale": 1.0,
                    "tint": 0.85, "mask": "height" | "all" | "nongreen", "relief": 0.35 }, ... ],
    "sources": ["textures/replace", "textures/dump", "recomp/scene-woods-tex"],
    "heights": ["recomp/scene-woods-hgt4"] }

Per texture: the original (its upscale when there is one) is the base; where the original is the
material (mask), the material is laid over the texture's own coordinates (scale = material tiles
per texture), tinted towards the original's colours there (tint 0..1), darkened in its crevices
(ambient occlusion) and given a soft top-lit shading from its normals (relief), since the game
draws the texture flat. The original's alpha and painted edges are kept.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def find(dirs, name):
    for d in dirs:
        p = ROOT / d / name
        if p.exists():
            return p
        hits = list((ROOT / d).rglob(name)) if (ROOT / d).is_dir() and d.startswith('textures/replace') else []
        hits = [h for h in hits if 'materials' not in h.parts]
        if hits:
            return hits[0]
    return None


def load_material(folder):
    folder = ROOT / folder

    def f(kind):
        return next(iter(sorted(folder.glob('*_%s.png' % kind))))

    col = np.array(Image.open(f('Color')).convert('RGB')).astype(np.float32) / 255.0
    nrm = np.array(Image.open(f('NormalDX')).convert('RGB')).astype(np.float32) / 255.0 * 2.0 - 1.0
    ao = np.array(Image.open(f('AmbientOcclusion')).convert('L')).astype(np.float32) / 255.0
    disp = np.array(Image.open(f('Displacement'))).astype(np.float32)
    if disp.ndim == 3:
        disp = disp[..., 0]
    # Colour of the material's raised parts (stones, not joints), for tinting.
    top = disp >= np.percentile(disp, 60)
    disp01 = (disp - disp.min()) / max(float(disp.max() - disp.min()), 1e-6)
    return dict(color=col, normal=nrm, ao=ao, disp=disp01, mean=col[top].mean(0))


def tile(img, size, scale):
    """The material repeated `scale` times across a size x size texture."""
    reps = max(scale, 1e-3)
    cell = max(int(round(size / reps)), 8)
    arr = np.asarray(img)
    im = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8)) if arr.dtype != np.uint8 else Image.fromarray(arr)
    small = np.asarray(im.resize((cell, cell), Image.LANCZOS)).astype(np.float32) / 255.0
    n = int(np.ceil(size / cell)) + 1
    big = np.tile(small, (n, n) + (1,) * (small.ndim - 2))
    return big[:size, :size]


def wrap_blur(arr, radius):
    """Gaussian blur that wraps around (FFX tiles its textures): in the frequency domain."""
    h, w = arr.shape
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.fftfreq(w)[None, :]
    g = np.exp(-2.0 * np.pi ** 2 * radius ** 2 * (fx ** 2 + fy ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(arr.astype(np.float64)) * g))


def stone_mask(orig, height, kind):
    """Where the original texture shows the material (0..1, original resolution)."""
    h, w = orig.shape[:2]
    if kind == 'all':
        return np.ones((h, w), np.float32)
    if kind == 'height' and height is not None:
        src = np.asarray(Image.fromarray(height).resize((w, h), Image.BILINEAR)).astype(np.float32)
    else:
        green = orig[..., 1] - (orig[..., 0] + orig[..., 2]) / 2
        src = np.clip(0.5 - green * 4, 0, 1) * 255
    hb = wrap_blur(src, w * 0.04)
    lo, hi = np.percentile(hb, 35), np.percentile(hb, 65)
    m = np.clip((hb - lo) / max(hi - lo, 1.0), 0, 1)
    return m * m * (3 - 2 * m)


def bake(entry, cfg, materials):
    name = entry['name']
    src = find(cfg['sources'], name)
    orig_path = find([d for d in cfg['sources'] if not d.startswith('textures/replace')], name)
    if src is None or orig_path is None:
        print('  missing source for', name)
        return False
    orig = np.array(Image.open(orig_path).convert('RGBA')).astype(np.float32) / 255.0
    base = Image.open(src).convert('RGBA')
    size = int(entry.get('size', cfg.get('size', 2048)))
    base = np.asarray(base.resize((size, size), Image.BICUBIC)).astype(np.float32) / 255.0

    hp = find(cfg.get('heights', []), name)
    height = np.array(Image.open(hp).convert('L')) if hp else None
    mask = stone_mask(orig[..., :3], height, entry.get('mask', 'height'))
    mask = np.asarray(Image.fromarray(mask.astype(np.float32), mode='F').resize((size, size), Image.BILINEAR))[..., None]

    if entry.get('mode') == 'planks':
        out = planks(entry, base, size, materials[entry['material']])
        save(out, dict(cfg, out=cfg['out'] + '/depth'), name)
        print('  %s <- planks %s' % (name, entry['material']))
        return True

    if entry.get('mode') == 'grass':
        out, cover = grass(entry, base, size, materials)
        # Height in alpha only for fully opaque textures (others keep their transparency, flat).
        opaque = float(orig[..., 3].min()) >= 0.98
        if opaque:
            save(out, dict(cfg, out=cfg['out'] + '/depth'), name)
        else:
            out[..., 3] = base[..., 3]
            save(out, cfg, name)
        print('  %s <- grass %s%s, grass area %.0f%%%s' % (name, entry['material'],
              ' + ' + entry['moss'] if entry.get('moss') else '', 100 * cover, '' if opaque else ' (flat: has transparency)'))
        return True

    if entry.get('mode') == 'height':
        # The original (its upscale) as it is, plus depth: a height map from the same texture
        # (PBRify height), smoothed so speckles and moss grain do not become bumps and shaped
        # into flat-topped stones; flat outside the material area.
        if height is None:
            print('  no height map for', name)
            return False
        out = base.copy()
        hi_img = Image.fromarray(height).resize((size, size), Image.BICUBIC)
        h = np.asarray(hi_img).astype(np.float32)
        hs = wrap_blur(h, size * float(entry.get('smooth', 0.006)))
        hd = wrap_blur(h, size * float(entry.get('smooth', 0.006)) * 0.4)
        lo, hi = np.percentile(hs, 30), np.percentile(hs, 75)
        x = np.clip((hs - lo) / max(hi - lo, 1.0), 0, 1)
        plateau = x * x * (3 - 2 * x)
        detail = (hd - hs) / max(hi - lo, 1.0)
        hm = np.clip(0.85 * plateau + 0.15 * (0.5 + detail), 0, 1)
        # The painted joints (dark, green lines) cut in sharply where the height model is soft.
        rgb = base[..., :3]
        lum = rgb @ np.array([0.3, 0.59, 0.11], np.float32)
        darker = wrap_blur(lum, size * 0.008) - lum
        green = rgb[..., 1] - (rgb[..., 0] + rgb[..., 2]) / 2
        joints = smoothstep(0.02, 0.09, darker)
        if entry.get("green_joints"):
            joints = np.maximum(joints, smoothstep(0.02, 0.08, green))
        # Lines survive a small blur, the stones' painted speckles (dots) fade below the cut.
        joints = smoothstep(0.4, 0.6, wrap_blur(joints, size * 0.003))
        hm = hm * (1.0 - float(entry.get('joint_cut', 0.7)) * np.clip(joints, 0, 1))
        out[..., 3] = hm * mask[..., 0] + (1.0 - mask[..., 0])
        save(out, dict(cfg, out=cfg['out'] + '/depth'), name)
        print('  %s <- original + height map, depth area %.0f%%' % (name, 100 * float(mask.mean())))
        return True

    if entry.get('mode') in ('reskin', 'flagstones'):
        fn = reskin if entry['mode'] == 'reskin' else flagstones
        out = fn(entry, base, mask, height, size, materials)
        if entry.get('depth'):
            # Alpha holds height: the game loads files under "depth" that way (opaque surfaces).
            save(out, dict(cfg, out=cfg['out'] + '/depth'), name)
            flat = ROOT / cfg['out'] / name
            if flat.exists():
                flat.unlink()
        else:
            save(out, cfg, name)
        print('  %s <- %s %s + %s, path area %.0f%%' % (name, entry['mode'], entry['stone'], entry['moss'], 100 * float(mask.mean())))
        return True

    mat = materials[entry['material']]
    scale = float(entry.get('scale', 1.0))
    col = tile(mat['color'], size, scale)
    nrm = tile((mat['normal'] + 1) / 2, size, scale) * 2 - 1
    ao = tile(mat['ao'], size, scale)

    # Tint: the material's raised parts towards the colour of the original's (stones, not the
    # moss between them: the highest points inside the material area).
    w = np.asarray(Image.fromarray(mask[..., 0]).resize(orig.shape[1::-1], Image.BILINEAR))
    sel = w > 0.5
    if height is not None:
        hh = np.asarray(Image.fromarray(height).resize(orig.shape[1::-1], Image.BILINEAR)).astype(np.float32)
        sel = sel & (hh >= np.percentile(hh[sel], 60)) if sel.any() else sel
    orig_mean = orig[..., :3][sel].mean(0) if sel.any() else orig[..., :3].reshape(-1, 3).mean(0)
    tint = float(entry.get('tint', 0.85))
    gain = np.clip(1.0 + tint * (orig_mean / np.maximum(mat['mean'], 1e-3) - 1.0), 0.3, 2.5)
    m = col * gain
    m *= 1.0 - 0.7 * (1.0 - ao[..., None])
    # Soft top light from the material's normals (tangent space, DirectX green = down).
    light = np.array([0.25, -0.35, 0.9])
    light /= np.linalg.norm(light)
    relief = float(entry.get('relief', 0.35))
    nl = np.clip((nrm * light).sum(-1, keepdims=True), 0, 1)
    m *= 1.0 + relief * (nl - light[2])

    out = base.copy()
    out[..., :3] = base[..., :3] * (1 - mask) + m * mask
    save(out, cfg, name)
    print('  %s <- %s x%.2f, material area %.0f%%, tint %s' % (name, entry['material'], scale, 100 * float(mask.mean()),
                                                            np.round(gain, 2).tolist()))
    return True


def save(out, cfg, name):
    dst = ROOT / cfg['out'] / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8), 'RGBA').save(dst, compress_level=3)


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def standardize(x):
    return (x - x.mean()) / max(float(x.std()), 1e-6)


def reskin(entry, base, region, height, size, materials):
    """Keeps the original's own stone layout (sizes, positions) and gives every stone a real
    rock surface, the joints real moss.

    Stones vs joints come from the original's height and brightness relative to their
    surroundings (joints are low and dark); joint_width > 0 widens the moss joints. Each stone is
    tinted to the original's colour at that stone (a masked blur), bevelled at its edges and
    shaded by a soft top light; moss fills the joints and creeps onto stone edges in patches."""
    stone_mat, moss_mat = materials[entry['stone']], materials[entry['moss']]
    s = size
    rgb = base[..., :3]
    lum = rgb @ np.array([0.3, 0.59, 0.11], np.float32)
    h = np.asarray(Image.fromarray(height).resize((s, s), Image.BICUBIC)).astype(np.float32) / 255.0 \
        if height is not None else lum

    # Stones vs joints.
    r = s * float(entry.get('joint_scale', 0.012))
    score = standardize(h - wrap_blur(h, r)) + 0.6 * standardize(lum - wrap_blur(lum, r))
    stone = smoothstep(-0.4, 0.4, score)
    widen = float(entry.get('joint_width', 0.15))
    stone = smoothstep(0.5 + widen - 0.12, 0.5 + widen + 0.12, wrap_blur(stone, s * 0.002))

    # Bevel: how deep inside a stone (soft distance from the joints).
    inside = wrap_blur(stone, s * float(entry.get('bevel', 0.005)))
    bevel = smoothstep(0.35, 0.95, inside) * stone

    # Stone surface: rock tinted per stone to the original's colour there.
    rock = tile(stone_mat['color'], s, float(entry.get('stone_scale', 2)))
    rock_disp = tile(stone_mat.get('disp', stone_mat['ao']), s, float(entry.get('stone_scale', 2)))
    weight = wrap_blur(stone, s * 0.015) + 1e-4
    local = np.stack([wrap_blur(rgb[..., c] * stone, s * 0.015) for c in range(3)], -1) / weight[..., None]
    tint = float(entry.get('tint', 0.85))
    stone_rgb = rock * (1.0 + tint * (local / np.maximum(stone_mat['mean'], 1e-3) - 1.0))
    # A little of the original's painted detail (stains, speckles) stays on the stones.
    detail = lum - wrap_blur(lum, s * 0.004)
    stone_rgb *= (1.0 + float(entry.get('keep_detail', 0.6)) * detail)[..., None]

    # Moss: tinted towards the original's joint colour.
    moss = tile(moss_mat['color'], s, float(entry.get('moss_scale', 3)))
    joints = (1.0 - stone) * region[..., 0]
    jw = joints.sum() + 1e-6
    joint_mean = (rgb * joints[..., None]).reshape(-1, 3).sum(0) / jw
    moss_rgb = moss * (1.0 + 0.5 * (joint_mean / np.maximum(moss.reshape(-1, 3).mean(0), 1e-3) - 1.0))
    moss_ao = tile(moss_mat['ao'], s, float(entry.get('moss_scale', 3)))[..., None]
    moss_rgb *= 0.75 + 0.25 * moss_ao
    # Moss creeping onto stone edges in patches.
    patches = smoothstep(0.45, 0.65, wrap_blur(tile(moss_mat['ao'], s, 5), s * 0.01))
    creep = (1.0 - bevel) * patches * float(entry.get('moss_creep', 0.8))
    cover = np.clip((1.0 - stone) + creep * stone, 0.0, 1.0)

    # Baked shading: soft top light on bevel + rock relief, darker crevices.
    hs = 0.7 * bevel + 0.08 * rock_disp
    gx = (np.roll(hs, -1, axis=1) - np.roll(hs, 1, axis=1)) * (s / 64.0)
    gy = (np.roll(hs, -1, axis=0) - np.roll(hs, 1, axis=0)) * (s / 64.0)
    n = np.stack([-gx, -gy, np.ones_like(gx)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    light = np.array([-0.3, -0.45, 0.85], np.float32)
    light /= np.linalg.norm(light)
    shade = 1.0 + float(entry.get('relief', 0.5)) * ((n @ light) - light[2])
    crevice = 0.6 + 0.4 * smoothstep(0.0, 0.6, inside)
    stone_rgb = stone_rgb * shade[..., None] * crevice[..., None]
    moss_rgb = moss_rgb * (0.85 + 0.15 * crevice[..., None])

    path = stone_rgb * (1.0 - cover[..., None]) + moss_rgb * cover[..., None]
    out = base.copy()
    out[..., :3] = rgb * (1 - region) + path * region
    return out


def smooth1d(x, radius):
    """Gaussian smoothing of a periodic 1D signal."""
    f = np.fft.fftfreq(len(x))
    return np.real(np.fft.ifft(np.fft.fft(x.astype(np.float64)) * np.exp(-2.0 * np.pi ** 2 * radius ** 2 * f ** 2)))


def planks_vertical(lum):
    """True when the planks run up/down (brightness changes more across x than along y)."""
    return np.abs(np.diff(lum, axis=1)).mean() >= np.abs(np.diff(lum, axis=0)).mean()


def gap_mask(lum, width):
    """Lines between planks (planks vertical): dark minima of the brightness profile across the
    planks, as a soft mask of the given half width (pixels); periodic."""
    s = lum.shape[1]
    prof = smooth1d(lum.mean(axis=0), s * 0.002)
    d = smooth1d(prof, s * 0.03) - prof
    thr = max(float(d.std()) * 1.2, 0.01)
    sep = int(s * 0.04)
    peaks = [i for i in range(s) if d[i] > thr and d[i] == max(d[(i + k) % s] for k in range(-sep, sep + 1))]
    x = np.arange(s)
    m = np.zeros(s)
    for p in peaks:
        dx = np.minimum(np.abs(x - p), s - np.abs(x - p))
        m = np.maximum(m, np.exp(-(dx / max(width, 1.0)) ** 2))
    return np.broadcast_to(m[None, :], lum.shape).copy(), peaks


def planks(entry, base, size, mat):
    """The original planks as they are (layout, painted gaps, colour, stains, moss) with real wood
    grain from a scanned plank material laid along them (its own gaps removed), and a height map
    that keeps the plank tops flat (only grain and shallow gaps go down) so planks keep their size."""
    s = size
    rgb = base[..., :3].astype(np.float64)
    lum = rgb @ np.array([0.3, 0.59, 0.11])
    vertical = planks_vertical(lum)
    if not vertical:
        rgb, lum = rgb.transpose(1, 0, 2), lum.T
    gm, peaks = gap_mask(lum, s * float(entry.get('gap_width', 0.0025)))

    # Material, rotated so its grain runs the same way, at an integer number of tiles.
    col = tile(mat['color'], s, float(entry.get('scale', 1)))
    disp = tile(mat['disp'], s, float(entry.get('scale', 1)))
    mlum = col @ np.array([0.3, 0.59, 0.11])
    if not planks_vertical(mlum):
        col, disp, mlum = col.transpose(1, 0, 2), disp.T, mlum.T
    mgm, _ = gap_mask(mlum, s * 0.004)
    detail = mlum / np.maximum(wrap_blur(mlum, s * 0.02), 1e-3)
    detail = np.clip(detail * (1 - mgm) + mgm, 0.55, 1.6)

    # The original's colour, gaps left out, and a little of its own painted detail.
    w = 1.0 - gm
    lf_r = s * float(entry.get("color_blur", 0.004))
    wb = wrap_blur(w, lf_r) + 1e-4
    lf = np.stack([wrap_blur(rgb[..., c] * w, lf_r) for c in range(3)], -1) / wb[..., None]
    own = np.clip(lum / np.maximum(wrap_blur(lum, s * 0.006), 1e-3), 0.6, 1.5)
    surface = lf * (detail ** float(entry.get('grain', 1.0)))[..., None] * (own ** float(entry.get('keep_detail', 0.25)))[..., None]
    out_rgb = surface * (1 - gm[..., None]) + rgb * gm[..., None]

    # Height: plank tops flat, gentle grain, shallow gaps.
    lo, hi = np.percentile(disp, 5), np.percentile(disp, 95)
    dn = np.clip((disp - lo) / max(hi - lo, 1e-4), 0, 1)
    dn = dn * (1 - mgm) + mgm
    h = np.clip(1.0 - float(entry.get('grain_depth', 0.12)) * (1 - dn) - float(entry.get('gap_depth', 0.3)) * gm, 0, 1)

    if not vertical:
        out_rgb, h = out_rgb.transpose(1, 0, 2), h.T
    out = base.copy()
    out[..., :3] = out_rgb
    out[..., 3] = h
    print('    planks %s, %d gaps' % ('vertical' if vertical else 'horizontal', len(peaks)))
    return out


def grass(entry, base, size, materials):
    """Real grass blades (a scanned grass material) where the original shows grass, coloured by
    the original's own local grass colour (its light and dark patches stay), moss mixed into its
    darker, damper areas; roots, stones and dirt stay as painted. Height: blade tips at the top,
    the soil between them lower; the rest flat. Returns (RGBA with height in alpha, grass cover)."""
    s = size
    rgb = base[..., :3].astype(np.float64)
    lum = rgb @ np.array([0.3, 0.59, 0.11])
    green = rgb[..., 1] - np.maximum(rgb[..., 0], rgb[..., 2])
    g_mask = smoothstep(float(entry.get('green_lo', 0.01)), float(entry.get('green_hi', 0.06)),
                        wrap_blur(green, s * 0.002))

    scale = float(entry.get('scale', 2))
    mat = materials[entry['material']]
    col = tile(mat['color'], s, scale)
    disp = tile(mat['disp'], s, scale)
    mlum = col @ np.array([0.3, 0.59, 0.11])
    detail = np.clip(mlum / np.maximum(wrap_blur(mlum, s * 0.02), 1e-3), 0.4, 1.8)

    # Local grass colour of the original (grass pixels only).
    wb = wrap_blur(g_mask, s * 0.012) + 1e-4
    local = np.stack([wrap_blur(rgb[..., c] * g_mask, s * 0.012) for c in range(3)], -1) / wb[..., None]
    local = np.clip(local, 1e-3, 1.0)
    # The photographed blades with their own light and shadow, coloured towards the original's
    # local grass colour (tint 1 = its colour exactly, lower keeps more of the photo's).
    mat_mean = col.reshape(-1, 3).mean(0)
    tint = float(entry.get('tint', 0.75))
    blades = col * (local / np.maximum(mat_mean, 1e-3)) ** tint
    if entry.get('grain_only'):
        # Only the photo's fine light and shade over the original as painted (plain soil: the
        # photo's own patches of moss and twigs would change the look).
        ratio = mlum / np.maximum(wrap_blur(mlum, s * 0.03), 1e-3)
        blades = rgb * np.clip(ratio, 0.4, 1.8)[..., None] ** float(entry['grain_only'])

    if entry.get('moss'):
        moss = materials[entry['moss']]
        mcol = tile(moss['color'], s, float(entry.get('moss_scale', 3)))
        moss_rgb = mcol * (local / np.maximum(mcol.reshape(-1, 3).mean(0), 1e-3)) ** tint * 0.85
        damp = smoothstep(0.0, 0.08, wrap_blur(lum, s * 0.02) - lum + 0.02) * float(entry.get('moss_amount', 0.5))
        damp = np.clip(damp * smoothstep(-0.6, 0.8, tileable_noise(s, s * 0.015, np.random.default_rng(3))), 0, 1)
        blades = blades * (1 - damp[..., None]) + moss_rgb * damp[..., None]

    out = base.copy()
    out[..., :3] = rgb * (1 - g_mask[..., None]) + blades * g_mask[..., None]
    lo, hi = np.percentile(disp, 5), np.percentile(disp, 95)
    dn = np.clip((disp - lo) / max(hi - lo, 1e-4), 0, 1)
    dn = np.clip(dn / max(float(np.percentile(dn, 75)), 1e-3), 0, 1)
    h = 1.0 - float(entry.get('blade_depth', 0.45)) * (1.0 - dn)
    out[..., 3] = h * g_mask + (1.0 - g_mask)
    return out, float(g_mask.mean())


def tileable_noise(s, radius, rng):
    """Smooth noise that tiles (white noise blurred in the frequency domain), unit variance."""
    return standardize(wrap_blur(rng.standard_normal((s, s)), radius))


def flagstones(entry, base, region, height, size, materials):
    """A new flagstone layout sized like the original's stones (rows per tile, stone widths as
    fractions of the texture), laid in a running bond that tiles in both directions, with
    irregular edges, real rock per stone (own offset, tilt and brightness), the original's colour
    at each place, and moss in widened joints creeping onto the edges."""
    stone_mat, moss_mat = materials[entry['stone']], materials[entry['moss']]
    s = size
    rng = np.random.default_rng(int(entry.get('seed', 7)))
    rgb = base[..., :3]
    lum = rgb @ np.array([0.3, 0.59, 0.11], np.float32)

    rows = int(entry.get('rows', 11))
    wmin, wmax = entry.get('stone_width', [0.10, 0.22])
    joint = float(entry.get('joint', 0.006)) * s          # half joint width (pixels)
    rough = float(entry.get('roughness', 0.006)) * s      # edge irregularity (pixels)
    bevel_w = float(entry.get('bevel', 0.012)) * s

    # Row bands (heights vary a little) and stones per row (cumulative widths wrap at s).
    hts = rng.uniform(0.85, 1.15, rows)
    edges_y = np.concatenate([[0], np.cumsum(hts / hts.sum() * s)])
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    inside = np.zeros((s, s), np.float32)      # distance from the stone's edge (pixels)
    sid = np.zeros((s, s), np.int32)
    stones = []
    for k in range(rows):
        widths = []
        while sum(widths) < s:
            widths.append(rng.uniform(wmin, wmax) * s)
        widths[-1] -= sum(widths) - s
        if widths[-1] < wmin * s * 0.5 and len(widths) > 1:
            widths[-2] += widths.pop()
        cum = np.concatenate([[0], np.cumsum(widths)])
        off = rng.uniform(0, s)
        y0, y1 = edges_y[k], edges_y[k + 1]
        band = (yy >= y0) & (yy < y1)
        xr = (xx[band] - off) % s
        j = np.clip(np.searchsorted(cum, xr, side='right') - 1, 0, len(widths) - 1)
        x0, x1 = cum[j], cum[j + 1]
        y = yy[band]
        inside[band] = np.minimum(np.minimum(xr - x0, x1 - xr), np.minimum(y - y0, y1 - y))
        sid[band] = len(stones) + j
        for _ in widths:
            stones.append(dict(offset=rng.uniform(0, 1, 2), tilt=rng.normal(0, 1, 2), gain=rng.uniform(0.9, 1.08)))

    inside += tileable_noise(s, s * 0.01, rng) * rough + tileable_noise(s, s * 0.003, rng) * rough * 0.4
    stone = smoothstep(joint - 1.5, joint + 1.5, inside)
    bevel = smoothstep(joint, joint + bevel_w, inside)

    # Rock per stone: each stone samples the rock at its own offset (no visible repeats).
    scale = float(entry.get('stone_scale', 2))
    rock_tile = tile(stone_mat['color'], s, scale)
    disp_tile = tile(stone_mat['disp'], s, scale)
    offs = np.array([st['offset'] for st in stones]) * s
    shift_x = offs[sid, 0].astype(np.int64)
    shift_y = offs[sid, 1].astype(np.int64)
    iy = (yy.astype(np.int64) + shift_y) % s
    ix = (xx.astype(np.int64) + shift_x) % s
    rock = rock_tile[iy, ix]
    rock_disp = disp_tile[iy, ix]
    gains = np.array([st['gain'] for st in stones], np.float32)[sid]

    # Colour: the original's stone colour around each place (light pixels = stones).
    light_px = smoothstep(np.percentile(lum, 50), np.percentile(lum, 80), lum)
    wsum = wrap_blur(light_px, s * 0.03) + 1e-4
    local = np.stack([wrap_blur(rgb[..., c] * light_px, s * 0.03) for c in range(3)], -1) / wsum[..., None]
    tint = float(entry.get('tint', 0.9))
    stone_rgb = rock * (1.0 + tint * (local / np.maximum(stone_mat["mean"], 1e-3) - 1.0)) * gains[..., None] * float(entry.get("brightness", 1.0))

    # Height: bevel, a slight tilt per stone (uneven old paving) and the rock's relief.
    tilts = np.array([st['tilt'] for st in stones], np.float32)[sid]
    tilt_h = (tilts[..., 0] * ((xx % s) / s) + tilts[..., 1] * (yy / s)) * 0.04
    hs = 0.7 * bevel + 0.1 * rock_disp + tilt_h * bevel

    # Moss: in the joints, creeping onto stone edges in patches.
    moss_scale = float(entry.get('moss_scale', 3))
    moss = tile(moss_mat['color'], s, moss_scale)
    moss_ao = tile(moss_mat['ao'], s, moss_scale)
    # Moss colour: the original's own moss (its green pixels on the path), not its dark gaps.
    greenness = rgb[..., 1] - (rgb[..., 0] + rgb[..., 2]) / 2
    moss_px = smoothstep(0.03, 0.10, greenness) * region[..., 0]
    if moss_px.sum() < 100:
        moss_px = smoothstep(0.0, 0.05, greenness)
    moss_target = (rgb * moss_px[..., None]).reshape(-1, 3).sum(0) / (moss_px.sum() + 1e-6)
    moss_target *= float(entry.get('moss_brightness', 1.0))
    moss_rgb = moss * (1.0 + float(entry.get('moss_tint', 1.0)) *
                       (moss_target / np.maximum(moss.reshape(-1, 3).mean(0), 1e-3) - 1.0))
    moss_rgb *= (0.65 + 0.35 * moss_ao)[..., None]
    # Not every joint is green: stretches of dark soil and grit between the moss.
    soil = np.array(entry.get('soil', [0.16, 0.13, 0.09]), np.float32)
    soil_rgb = soil * (0.8 + 0.4 * tile(stone_mat['ao'], s, moss_scale))[..., None]
    soil_mix = smoothstep(-0.2, 0.6, tileable_noise(s, s * 0.02, rng)) * float(entry.get('soil_amount', 0.45))
    moss_rgb = moss_rgb * (1.0 - soil_mix[..., None]) + soil_rgb * soil_mix[..., None]
    # Moss reaches onto stone edges only in small, rare tufts (mostly at corners).
    patches = smoothstep(float(entry.get('creep_threshold', 1.3)), 2.2, tileable_noise(s, s * 0.006, rng))
    creep_w = float(entry.get('moss_creep', 0.5)) * bevel_w
    creep = (1.0 - smoothstep(joint, joint + creep_w, inside)) * patches
    cover = np.clip((1.0 - stone) + creep * stone, 0.0, 1.0)

    # Baked shading: soft top light, darker crevices.
    gx = (np.roll(hs, -1, axis=1) - np.roll(hs, 1, axis=1)) * (s / 64.0)
    gy = (np.roll(hs, -1, axis=0) - np.roll(hs, 1, axis=0)) * (s / 64.0)
    n = np.stack([-gx, -gy, np.ones_like(gx)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    light = np.array([-0.3, -0.45, 0.85], np.float32)
    light /= np.linalg.norm(light)
    shade = 1.0 + float(entry.get('relief', 0.5)) * ((n @ light) - light[2])
    crevice = 0.55 + 0.45 * smoothstep(joint - 2, joint + bevel_w * 0.6, inside)
    stone_rgb = stone_rgb * (shade * crevice)[..., None]
    # Joint fill sits down in the crevice: shadowed.
    moss_rgb = moss_rgb * float(entry.get('joint_shade', 0.7)) * (0.8 + 0.2 * crevice)[..., None]

    path = stone_rgb * (1.0 - cover[..., None]) + moss_rgb * cover[..., None]
    out = base.copy()
    out[..., :3] = rgb * (1 - region) + path * region
    if entry.get('depth'):
        # Height map in alpha for the game's parallax occlusion mapping (white = high): stone
        # tops high, bevelled edges, joints low with a little moss relief; flat outside the path.
        moss_h = tile(moss_mat['disp'], s, moss_scale)
        hn = hs / max(float(np.percentile(hs, 99.5)), 1e-6)
        h = np.clip(hn * (1.0 - cover) + 0.18 * moss_h * cover, 0.0, 1.0)
        out[..., 3] = h * region[..., 0] + (1.0 - region[..., 0])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('config')
    ap.add_argument('--only', default='')
    args = ap.parse_args()
    cfg = json.load(open(args.config, encoding='utf-8'))
    materials = {k: load_material(v) for k, v in cfg['materials'].items()}
    done = 0
    for entry in cfg['textures']:
        if args.only in entry['name']:
            done += bake(entry, cfg, materials)
    print('baked', done, 'textures into', cfg['out'])


if __name__ == '__main__':
    sys.exit(main())
