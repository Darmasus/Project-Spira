"""Upscales dumped FFX textures with an ESRGAN-family model (any model spandrel loads).

usage: tools/texenv/Scripts/python.exe scripts/tex-upscale.py <model.pth|.safetensors> <dump dir> <out dir>
           [--min 8] [--limit N] [--force] [--tile 512] [--only <name substring>]

Writes <out dir>/<same name>.png for every dumped texture not upscaled yet (the runtime finds
replacements by file name, in any sub-folder of PS2X_TEX_REPLACE).

- Textures whose opposite edges match (seamless tiles: walls, roads, water) are padded by
  wrapping before upscaling so the result tiles without seams; others are padded by reflection.
- Alpha is upscaled separately (the model on the alpha channel as grey); cut-out alpha
  (only fully transparent / opaque texels) stays binary.
- Only textures the game draws on 3D geometry are upscaled (index.csv in the dump folder
  says how each was first used); menus, fonts and other 2D images keep their PS2 pixels
  unless --all is given (AI upscaling garbles text).
"""
import argparse
import os
import sys
import time

import numpy as np
import torch
from PIL import Image
from spandrel import ModelLoader

PAD = 8


def is_seamless(rgb: np.ndarray) -> bool:
    """Opposite edges about as similar as neighbouring rows/columns inside the image."""
    if rgb.shape[0] < 8 or rgb.shape[1] < 8:
        return True
    a = rgb.astype(np.float32)
    inner = (np.abs(a[1:, :] - a[:-1, :]).mean() + np.abs(a[:, 1:] - a[:, :-1]).mean()) / 2 + 1.0
    edge_v = np.abs(a[0, :] - a[-1, :]).mean()
    edge_h = np.abs(a[:, 0] - a[:, -1]).mean()
    return edge_v < 2.0 * inner and edge_h < 2.0 * inner


PRECISION = 'fp16'


def run_model(model, img: np.ndarray, tile: int, device) -> np.ndarray:
    """img: HxWx3 float32 0..1 -> (H*s)x(W*s)x3, processed in tiles to bound memory."""
    scale = model.scale
    h, w = img.shape[:2]
    out = np.zeros((h * scale, w * scale, 3), np.float32)
    overlap = 16
    step = max(tile - 2 * overlap, 32)
    for y0 in range(0, h, step):
        for x0 in range(0, w, step):
            ys, xs = max(0, y0 - overlap), max(0, x0 - overlap)
            ye, xe = min(h, y0 + step + overlap), min(w, x0 + step + overlap)
            patch = torch.from_numpy(img[ys:ye, xs:xe].transpose(2, 0, 1)).unsqueeze(0).to(device)
            with torch.inference_mode():
                if device.type == 'cuda' and PRECISION != 'fp32':
                    dtype = torch.bfloat16 if PRECISION == 'bf16' else torch.float16
                    with torch.autocast('cuda', dtype=dtype):
                        res = model(patch)
                else:
                    res = model(patch)
            res = res.float().clamp(0, 1)[0].cpu().numpy().transpose(1, 2, 0)
            cy, cx = (y0 - ys) * scale, (x0 - xs) * scale
            hh, ww = min(step, h - y0) * scale, min(step, w - x0) * scale
            out[y0 * scale:y0 * scale + hh, x0 * scale:x0 * scale + ww] = res[cy:cy + hh, cx:cx + ww]
    return out


def upscale(model, rgba: np.ndarray, tile: int, device) -> np.ndarray:
    scale = model.scale
    h, w = rgba.shape[:2]
    rgb = rgba[..., :3].astype(np.float32) / 255.0
    alpha = rgba[..., 3]
    mode = 'wrap' if is_seamless(rgba[..., :3]) else 'reflect'
    pad = min(PAD, h - 1, w - 1) if mode == 'reflect' else PAD

    def padded(x):
        return np.pad(x, ((pad, pad), (pad, pad), (0, 0)), mode=mode)

    def crop(x):
        return x[pad * scale:(pad + h) * scale, pad * scale:(pad + w) * scale]

    up_rgb = crop(run_model(model, padded(rgb), tile, device))

    if alpha.min() == 255:
        up_a = np.full((h * scale, w * scale), 255, np.float32)
    else:
        a = np.repeat((alpha.astype(np.float32) / 255.0)[..., None], 3, axis=2)
        up_a = crop(run_model(model, padded(a), tile, device)).mean(axis=2) * 255.0
        if np.isin(alpha, (0, 255)).all():
            up_a = np.where(up_a >= 128.0, 255.0, 0.0)

    out = np.concatenate([up_rgb * 255.0, up_a[..., None]], axis=2)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('model')
    ap.add_argument('dump')
    ap.add_argument('out')
    ap.add_argument('--min', type=int, default=8, help='skip textures smaller than this in both directions')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--tile', type=int, default=512)
    ap.add_argument('--only', default='')
    ap.add_argument('--all', action='store_true', help='also 2D textures (menus, fonts, logos)')
    ap.add_argument('--precision', choices=('fp16', 'bf16', 'fp32'), default='fp16',
                    help='fp16 overflows in some architectures (DAT): use fp32 or bf16 there')
    args = ap.parse_args()
    global PRECISION
    PRECISION = args.precision

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    model = ModelLoader().load_from_file(args.model).eval().to(device)
    print(f'model {model.architecture.name} x{model.scale} on {device}', flush=True)

    os.makedirs(args.out, exist_ok=True)
    names = sorted(n for n in os.listdir(args.dump) if n.lower().endswith('.png') and args.only in n)
    use = {}
    index = os.path.join(args.dump, 'index.csv')
    if os.path.exists(index):
        for line in open(index, encoding='ascii', errors='replace'):
            parts = line.strip().split(',')
            if len(parts) >= 2:
                use.setdefault(parts[0] + '.png', parts[1])
    if not args.all:
        # Unknown use (dumped before index.csv existed) counts as 3D.
        names = [n for n in names if use.get(n, '3d') == '3d']
    done = 0
    t0 = time.time()
    for name in names:
        dst = os.path.join(args.out, name)
        if not args.force and os.path.exists(dst):
            continue
        rgba = np.array(Image.open(os.path.join(args.dump, name)).convert('RGBA'))
        h, w = rgba.shape[:2]
        if h < args.min and w < args.min:
            continue
        out = upscale(model, rgba, args.tile, device)
        Image.fromarray(out, 'RGBA').save(dst, optimize=False, compress_level=3)
        done += 1
        if done % 25 == 0:
            print(f'{done} textures, {time.time() - t0:.0f} s', flush=True)
        if args.limit and done >= args.limit:
            break
    print(f'upscaled {done} textures in {time.time() - t0:.0f} s', flush=True)


if __name__ == '__main__':
    sys.exit(main())
