"""Offline prototype of a modern lighting/post-processing stack on real FFX frames.

usage: tools/texenv/Scripts/python.exe scripts/postfx-proto.py <flip base> <out.png> [key=value ...]

Input is a bridge flip snapshot (PGS_DUMP_FLIPS): the displayed colour and the depth buffer
of the same frame. Output: the processed frame (2x, bicubic), optionally side by side with
the original (side=1). Every effect works from colour + depth only, so it can run as GPU
passes after the GS frame:
  ambient occlusion (SAO-style, normals from depth), depth haze, light shafts (radial blur
  of bright far pixels), HDR expansion + bloom, filmic tone curve, colour grade, vignette.
"""
import math
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from flipframe import load_flip  # noqa: E402

P = dict(
    vfov=50.0,          # vertical field of view (degrees), guess
    aspect=16 / 9,      # display aspect (widescreen)
    zscale=1.0e6,       # view depth = zscale / gs_z (GS Z grows towards the camera)
    ao_radius=1.4,      # world units (about metres at this zscale)
    ao_strength=1.3,
    ao_samples=24,
    haze=0.02,          # aerial perspective density (per unit beyond haze_start)
    haze_start=12.0,
    haze_max=0.3,
    rays=0.55,          # light shaft strength
    ray_far=0.92,       # depth quantile above which pixels emit shafts
    ray_threshold=0.3,
    sun_x=-1, sun_y=-0.15,  # light shaft origin (fraction of the screen; sun_x < 0: automatic)
    expand=0.55,        # HDR expansion of bright LDR colours
    bloom=0.35,
    bloom_threshold=0.75,
    exposure=1.05,
    saturation=1.12,
    contrast=1.08,
    warmth=0.04,
    vignette=0.22,
    side=1,
)


def gaussian_blur(x, sigma):
    """x: 1xCxHxW."""
    r = max(1, int(sigma * 3))
    k = torch.arange(-r, r + 1, device=x.device, dtype=x.dtype)
    k = torch.exp(-(k * k) / (2 * sigma * sigma))
    k = k / k.sum()
    c = x.shape[1]
    x = F.conv2d(F.pad(x, (r, r, 0, 0), mode='replicate'), k.view(1, 1, 1, -1).repeat(c, 1, 1, 1), groups=c)
    x = F.conv2d(F.pad(x, (0, 0, r, r), mode='replicate'), k.view(1, 1, -1, 1).repeat(c, 1, 1, 1), groups=c)
    return x


def sample(img, u, v):
    """img 1xCxHxW, u/v pixel coordinates HxW -> 1xCxHxW (bilinear, clamped)."""
    h, w = img.shape[2:]
    grid = torch.stack([(u + 0.5) / w * 2 - 1, (v + 0.5) / h * 2 - 1], dim=-1).unsqueeze(0)
    return F.grid_sample(img, grid, mode='bilinear', padding_mode='border', align_corners=False)


def process(color_u8, z_raw, p, dev):
    h, w = z_raw.shape
    col = torch.from_numpy(color_u8).to(dev).float().permute(2, 0, 1).unsqueeze(0) / 255.0
    z = torch.from_numpy(z_raw.astype(np.float32)).to(dev)
    depth = p['zscale'] / z.clamp(min=1.0)  # HxW view depth

    # View-space positions (wide pixels in widescreen: x scaled by the display aspect).
    ty = math.tan(math.radians(p['vfov']) / 2)
    tx = ty * p['aspect']
    ys, xs = torch.meshgrid(torch.arange(h, device=dev, dtype=torch.float32),
                            torch.arange(w, device=dev, dtype=torch.float32), indexing='ij')
    vx = ((xs + 0.5) / w * 2 - 1) * tx * depth
    vy = -((ys + 0.5) / h * 2 - 1) * ty * depth
    pos = torch.stack([vx, vy, -depth]).unsqueeze(0)  # 1x3xHxW, camera looks down -z

    # Normals from depth: the smaller of the forward/backward differences (avoids edges).
    def diff(dim):
        f = torch.roll(pos, -1, dims=dim) - pos
        b = pos - torch.roll(pos, 1, dims=dim)
        return torch.where(f.abs().sum(1, keepdim=True) < b.abs().sum(1, keepdim=True), f, b)
    n = torch.cross(diff(2), diff(3), dim=1)  # towards the camera
    n = n / n.norm(dim=1, keepdim=True).clamp(min=1e-6)

    # --- Ambient occlusion (SAO-like): spiral samples in a world-sized disc.
    focal = (h / 2) / ty
    r_px = (p['ao_radius'] * focal / depth).clamp(2.0, 60.0)
    occ = torch.zeros_like(depth)
    ns = int(p['ao_samples'])
    rnd = torch.rand(h, w, device=dev) * 2 * math.pi  # per-pixel rotation (blurred out below)
    for k in range(ns):
        a = (k + 0.5) / ns
        ang = a * 7 * 2 * math.pi + rnd
        rad = r_px * math.sqrt(a)
        sp = sample(pos, xs + torch.cos(ang) * rad, ys + torch.sin(ang) * rad)
        v = sp - pos
        vv = (v * v).sum(1)[0]
        vn = (v * n).sum(1)[0]
        fall = (1 - vv / (p['ao_radius'] ** 2 * 4)).clamp(min=0)
        occ += (vn - 0.02 * depth).clamp(min=0) / (vv.sqrt() + 1e-3) * fall
    ao = (1 - p['ao_strength'] * occ / ns * 2).clamp(0.15, 1.0)
    # Depth-aware blur of the noisy AO.
    ao4 = ao.view(1, 1, h, w)
    for _ in range(2):
        acc = torch.zeros_like(ao4)
        wsum = torch.zeros_like(ao4)
        for dy in (-2, -1, 0, 1, 2):
            for dx in (-2, -1, 0, 1, 2):
                sa = torch.roll(ao4, (dy, dx), (2, 3))
                sd = torch.roll(depth.view(1, 1, h, w), (dy, dx), (2, 3))
                wgt = torch.exp(-((sd - depth) / (0.05 * depth)) ** 2) * math.exp(-(dx * dx + dy * dy) / 4.5)
                acc += sa * wgt
                wsum += wgt
        ao4 = acc / wsum
    ao = ao4[0, 0]

    # --- Linear-ish working space.
    lin = col.clamp(0, 1) ** 2.2
    lin = lin * ao.view(1, 1, h, w)

    # --- HDR expansion: bright LDR pixels (sun patches, sky gaps) become brighter than white.
    lum = (lin * torch.tensor([0.2126, 0.7152, 0.0722], device=dev).view(1, 3, 1, 1)).sum(1, keepdim=True)
    hdr = lin * (1 + p['expand'] * (lum / 0.6).clamp(0, 1) ** 3 * 3)

    # --- Aerial perspective: distant geometry fades towards the scene's own far colour.
    far = depth > torch.quantile(depth.flatten(), 0.85)
    haze_col = (hdr[0][:, far].mean(1) if far.any() else torch.full((3,), 0.3, device=dev)).view(1, 3, 1, 1)
    # Scene-relative until the game's projection is known: haze starts at the 80th depth percentile.
    start = torch.quantile(depth.flatten(), 0.8)
    fog = (1 - torch.exp(-(depth / start - 1).clamp(min=0) * p['haze'] * 40)).clamp(0, p['haze_max']).view(1, 1, h, w)
    hdr = hdr * (1 - fog) + haze_col * fog

    # --- Light shafts: radial blur of bright, far pixels towards a light position.
    # Only the farthest pixels (sky, canopy gaps) let light through.
    src = (lum * (depth.view(1, 1, h, w) > torch.quantile(depth.flatten(), p['ray_far'])).float())
    src = (src - p['ray_threshold']).clamp(min=0)
    if p['sun_x'] < 0:
        # Automatic: above the brightest light-emitting area.
        wsum = src.sum().clamp(min=1e-6)
        lx = float((src[0, 0] * xs).sum() / wsum)
        ly = float((src[0, 0] * ys).sum() / wsum) - 0.35 * h
    else:
        lx, ly = p['sun_x'] * w, p['sun_y'] * h
    shafts = torch.zeros_like(src)
    steps = 48
    decay = 1.0
    for s in range(steps):
        t = s / steps * 0.85
        shafts += sample(src, xs + (lx - xs) * t, ys + (ly - ys) * t) * decay
        decay *= 0.965
    shafts = shafts / steps
    sun = torch.tensor([1.0, 0.92, 0.75], device=dev).view(1, 3, 1, 1)
    hdr = hdr + shafts * p['rays'] * 6 * sun

    # --- Bloom.
    bright = (hdr - p['bloom_threshold']).clamp(min=0)
    bloom = gaussian_blur(bright, 3) * 0.5 + gaussian_blur(bright, 9) * 0.35 + gaussian_blur(bright, 24) * 0.25
    hdr = hdr + bloom * p['bloom']

    # --- Filmic tone curve (ACES fit) and grade.
    x = hdr * p['exposure']
    x = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)
    x = x.clamp(0, 1)
    l2 = (x * torch.tensor([0.2126, 0.7152, 0.0722], device=dev).view(1, 3, 1, 1)).sum(1, keepdim=True)
    x = l2 + (x - l2) * p['saturation']
    x = x.clamp(0, 1) ** (1 / 2.2)
    x = (x - 0.5) * p['contrast'] + 0.5
    warm = torch.tensor([1 + p['warmth'], 1.0, 1 - p['warmth']], device=dev).view(1, 3, 1, 1)
    x = x * (1 + (warm - 1) * x)  # warm highlights, neutral shadows
    vig = 1 - p['vignette'] * (((xs / w - 0.5) ** 2 + (ys / h - 0.5) ** 2) * 2).clamp(0, 1)
    x = x * vig.view(1, 1, h, w)
    return (x.clamp(0, 1)[0].permute(1, 2, 0).cpu().numpy() * 255 + 0.5).astype(np.uint8), ao


def main():
    base, out = sys.argv[1], sys.argv[2]
    p = dict(P)
    for kv in sys.argv[3:]:
        k, v = kv.split('=')
        p[k] = float(v)
    dev = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    torch.manual_seed(1)
    color, z = load_flip(base)
    res, ao = process(color, z, p, dev)
    h, w = z.shape
    big = (w * 2, h * 2)
    a = Image.fromarray(color).resize(big, Image.BICUBIC)
    b = Image.fromarray(res).resize(big, Image.BICUBIC)
    if p['side']:
        img = Image.new('RGB', (big[0] * 2 + 8, big[1]), (0, 0, 0))
        img.paste(a, (0, 0))
        img.paste(b, (big[0] + 8, 0))
    else:
        img = b
    img.save(out)
    Image.fromarray((ao.cpu().numpy() * 255).astype(np.uint8)).save(out.replace('.png', '-ao.png'))


if __name__ == '__main__':
    main()
