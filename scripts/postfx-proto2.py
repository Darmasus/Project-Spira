"""Offline prototype of a lighting/post-processing pass on high-resolution FFX frames.

usage: tools/texenv/Scripts/python.exe scripts/postfx-proto2.py <flip base> <out.png> [key=value ...]

Input: a flip capture with the super-sampled scanout (PGS_DUMP_FLIPS, interpolation off).
Depth-based terms (ambient occlusion, haze, where light shafts come from) are computed from the
native depth buffer and upsampled along depth edges; light is added to the high-resolution image.
The grade is neutral: no saturation/contrast change, only a soft shoulder for highlights that
bloom/shafts push over white, so mid-tones stay as the game made them.
"""
import math
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from flipframe_hi import load_flip_hi  # noqa: E402

P = dict(
    vfov=50.0, aspect=16 / 9, zscale=1.0e6,
    ao_radius=1.4, ao_strength=1.0, ao_samples=24, ao_min=0.35,
    haze=0.015, haze_max=0.18,
    rays=0.35, ray_far=0.92, ray_threshold=0.3,
    bloom=0.18, bloom_threshold=0.85, expand=0.3,
    shoulder=0.8,       # highlights above this are compressed instead of clipped
    saturation=1.0, warmth=0.0, vignette=0.0,
    side=1,
)

LUMA = (0.2126, 0.7152, 0.0722)


def gaussian_blur(x, sigma):
    r = max(1, int(sigma * 3))
    k = torch.arange(-r, r + 1, device=x.device, dtype=x.dtype)
    k = torch.exp(-(k * k) / (2 * sigma * sigma))
    k = k / k.sum()
    c = x.shape[1]
    x = F.conv2d(F.pad(x, (r, r, 0, 0), mode='replicate'), k.view(1, 1, 1, -1).repeat(c, 1, 1, 1), groups=c)
    x = F.conv2d(F.pad(x, (0, 0, r, r), mode='replicate'), k.view(1, 1, -1, 1).repeat(c, 1, 1, 1), groups=c)
    return x


def sample(img, u, v):
    h, w = img.shape[2:]
    grid = torch.stack([(u + 0.5) / w * 2 - 1, (v + 0.5) / h * 2 - 1], dim=-1).unsqueeze(0)
    return F.grid_sample(img, grid, mode='bilinear', padding_mode='border', align_corners=False)


def luma(x):
    return (x * torch.tensor(LUMA, device=x.device).view(1, 3, 1, 1)).sum(1, keepdim=True)


def native_terms(z_raw, p, dev):
    """AO, haze factor and 'far' mask at native resolution."""
    h, w = z_raw.shape
    z = torch.from_numpy(z_raw.astype(np.float32)).to(dev)
    depth = p['zscale'] / z.clamp(min=1.0)
    ty = math.tan(math.radians(p['vfov']) / 2)
    tx = ty * p['aspect']
    ys, xs = torch.meshgrid(torch.arange(h, device=dev, dtype=torch.float32),
                            torch.arange(w, device=dev, dtype=torch.float32), indexing='ij')
    pos = torch.stack([((xs + 0.5) / w * 2 - 1) * tx * depth, -((ys + 0.5) / h * 2 - 1) * ty * depth,
                       -depth]).unsqueeze(0)

    def diff(dim):
        f = torch.roll(pos, -1, dims=dim) - pos
        b = pos - torch.roll(pos, 1, dims=dim)
        return torch.where(f.abs().sum(1, keepdim=True) < b.abs().sum(1, keepdim=True), f, b)
    n = torch.cross(diff(2), diff(3), dim=1)
    n = n / n.norm(dim=1, keepdim=True).clamp(min=1e-6)

    focal = (h / 2) / ty
    r_px = (p['ao_radius'] * focal / depth).clamp(2.0, 60.0)
    occ = torch.zeros_like(depth)
    ns = int(p['ao_samples'])
    rnd = torch.rand(h, w, device=dev) * 2 * math.pi
    for k in range(ns):
        a = (k + 0.5) / ns
        ang = a * 7 * 2 * math.pi + rnd
        rad = r_px * math.sqrt(a)
        v = sample(pos, xs + torch.cos(ang) * rad, ys + torch.sin(ang) * rad) - pos
        vv = (v * v).sum(1)[0]
        vn = (v * n).sum(1)[0]
        fall = (1 - vv / (p['ao_radius'] ** 2 * 4)).clamp(min=0)
        occ += (vn - 0.02 * depth).clamp(min=0) / (vv.sqrt() + 1e-3) * fall
    ao = (1 - p['ao_strength'] * occ / ns * 2).clamp(p['ao_min'], 1.0).view(1, 1, h, w)
    d4 = depth.view(1, 1, h, w)
    for _ in range(2):
        acc = torch.zeros_like(ao)
        wsum = torch.zeros_like(ao)
        for dy in (-2, -1, 0, 1, 2):
            for dx in (-2, -1, 0, 1, 2):
                sd = torch.roll(d4, (dy, dx), (2, 3))
                wgt = torch.exp(-((sd - d4) / (0.05 * d4)) ** 2) * math.exp(-(dx * dx + dy * dy) / 4.5)
                acc += torch.roll(ao, (dy, dx), (2, 3)) * wgt
                wsum += wgt
        ao = acc / wsum

    start = torch.quantile(depth.flatten(), 0.8)
    fog = (1 - torch.exp(-(d4 / start - 1).clamp(min=0) * p['haze'] * 40)).clamp(0, p['haze_max'])
    far = (d4 > torch.quantile(depth.flatten(), p['ray_far'])).float()
    return ao, fog, far, d4


def upsample_edge_aware(x, d4, sx, sy):
    """Native map -> scanout resolution, weighting the 2x2 neighbours by depth similarity to
    the nearest native pixel (keeps AO from bleeding across silhouettes)."""
    h, w = x.shape[2:]
    H, W = h * sy, w * sx
    ys = (torch.arange(H, device=x.device, dtype=torch.float32) + 0.5) / sy - 0.5
    xs = (torch.arange(W, device=x.device, dtype=torch.float32) + 0.5) / sx - 0.5
    yy, xx = torch.meshgrid(ys, xs, indexing='ij')
    y0 = yy.floor().clamp(0, h - 1).long()
    x0 = xx.floor().clamp(0, w - 1).long()
    y1 = (y0 + 1).clamp(max=h - 1)
    x1 = (x0 + 1).clamp(max=w - 1)
    fy = (yy - y0.float()).clamp(0, 1)
    fx = (xx - x0.float()).clamp(0, 1)
    ny = yy.round().clamp(0, h - 1).long()
    nx = xx.round().clamp(0, w - 1).long()
    dref = d4[0, 0][ny, nx]
    acc = torch.zeros(H, W, device=x.device)
    wsum = torch.zeros(H, W, device=x.device)
    for (yi, xi, wb) in ((y0, x0, (1 - fy) * (1 - fx)), (y0, x1, (1 - fy) * fx),
                         (y1, x0, fy * (1 - fx)), (y1, x1, fy * fx)):
        wd = torch.exp(-((d4[0, 0][yi, xi] - dref) / (0.03 * dref)) ** 2)
        wgt = wb * wd + 1e-5
        acc += x[0, 0][yi, xi] * wgt
        wsum += wgt
    return (acc / wsum).view(1, 1, H, W)


def process(hi_u8, z_raw, mapping, p, dev):
    sx, sy, ox, oy = mapping
    h, w = z_raw.shape
    ao, fog, far, d4 = native_terms(z_raw, p, dev)

    full = torch.from_numpy(hi_u8).to(dev).float().permute(2, 0, 1).unsqueeze(0) / 255.0
    region = full[:, :, oy:oy + h * sy, ox:ox + w * sx]
    H, W = region.shape[2:]
    ao_hi = upsample_edge_aware(ao, d4, sx, sy)
    fog_hi = F.interpolate(fog, size=(H, W), mode='bilinear', align_corners=False)
    far_hi = F.interpolate(far, size=(H, W), mode='nearest')

    lin = region.clamp(0, 1) ** 2.2
    lin = lin * ao_hi
    lum = luma(lin)
    hdr = lin * (1 + p['expand'] * (lum / 0.6).clamp(0, 1) ** 3 * 3)

    far_px = far_hi[0, 0] > 0.5
    haze_col = (hdr[0][:, far_px].mean(1) if far_px.any() else torch.full((3,), 0.3, device=dev)).view(1, 3, 1, 1)
    hdr = hdr * (1 - fog_hi) + haze_col * fog_hi

    # Light shafts from bright far pixels (computed at half the scanout resolution).
    src = (luma(hdr) * far_hi - p['ray_threshold']).clamp(min=0)
    src_s = F.avg_pool2d(src, 2)
    hs, ws = src_s.shape[2:]
    ys, xs = torch.meshgrid(torch.arange(hs, device=dev, dtype=torch.float32),
                            torch.arange(ws, device=dev, dtype=torch.float32), indexing='ij')
    wsum = src_s.sum().clamp(min=1e-6)
    lx = float((src_s[0, 0] * xs).sum() / wsum)
    ly = float((src_s[0, 0] * ys).sum() / wsum) - 0.35 * hs
    shafts = torch.zeros_like(src_s)
    steps, decay = 64, 1.0
    for s in range(steps):
        t = s / steps * 0.85
        shafts += sample(src_s, xs + (lx - xs) * t, ys + (ly - ys) * t) * decay
        decay *= 0.97
    shafts = F.interpolate(shafts / steps, size=(H, W), mode='bilinear', align_corners=False)
    sun = torch.tensor([1.0, 0.95, 0.85], device=dev).view(1, 3, 1, 1)
    hdr = hdr + shafts * p['rays'] * 6 * sun

    bright = (hdr - p['bloom_threshold']).clamp(min=0)
    bloom = gaussian_blur(bright, 4) * 0.5 + gaussian_blur(bright, 14) * 0.35 + gaussian_blur(bright, 40) * 0.25
    hdr = hdr + bloom * p['bloom']

    # Neutral: identity below the shoulder, smooth roll-off above (no added contrast).
    k = p['shoulder']
    over = (hdr - k).clamp(min=0)
    x = torch.where(hdr > k, k + (1 - k) * (1 - torch.exp(-over / (1 - k))), hdr)
    if p['saturation'] != 1.0:
        l2 = luma(x)
        x = l2 + (x - l2) * p['saturation']
    x = x.clamp(0, 1) ** (1 / 2.2)
    if p['warmth']:
        x = x * torch.tensor([1 + p['warmth'], 1.0, 1 - p['warmth']], device=dev).view(1, 3, 1, 1)
    if p['vignette']:
        yy, xx = torch.meshgrid(torch.linspace(-0.5, 0.5, H, device=dev), torch.linspace(-0.5, 0.5, W, device=dev),
                                indexing='ij')
        x = x * (1 - p['vignette'] * ((xx * xx + yy * yy) * 2).clamp(0, 1)).view(1, 1, H, W)

    out = full.clone()
    out[:, :, oy:oy + H, ox:ox + W] = x.clamp(0, 1)
    return (out[0].permute(1, 2, 0).cpu().numpy() * 255 + 0.5).astype(np.uint8)


def main():
    base, out = sys.argv[1], sys.argv[2]
    p = dict(P)
    for kv in sys.argv[3:]:
        key, v = kv.split('=')
        p[key] = float(v)
    dev = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    torch.manual_seed(1)
    hi, z, mapping, _ = load_flip_hi(base)
    res = process(hi, z, mapping, p, dev)
    if p['side']:
        h, w = hi.shape[:2]
        img = Image.new('RGB', (w * 2 + 8, h), (0, 0, 0))
        img.paste(Image.fromarray(hi), (0, 0))
        img.paste(Image.fromarray(res), (w + 8, 0))
    else:
        img = Image.fromarray(res)
    img.save(out)


if __name__ == '__main__':
    main()
