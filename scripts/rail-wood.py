"""rail-wood.py: the ship rail's painted planks (2026-11-11). Texture t4-256x128-08b8e06e764d595b-15101e8fd8aae384 is
one image with white painted plank strips (rows 0-60 and 446-511 of its 1024x512 upscale) above and below a carved
swirl panel. The strips get real wood grain (ambientCG Planks023A, CC0) under the original's white paint, and their
height map is made flat (the peeling paint had become lumps); the carved panel keeps its colour and relief.

usage: python scripts/rail-wood.py <upscale.png> <height.png> <out colour.png> <out height.png>"""
import sys
import numpy as np
from PIL import Image, ImageFilter

ROOT = __import__('pathlib').Path(__file__).resolve().parent.parent
WOOD = ROOT / 'textures/materials/Planks023A/Planks023A_2K-PNG_Color.png'
STRIPS = [(0, 61), (446, 512)]  # rows of the 512-row upscale
EDGE = 4                          # rows at each strip's inner edge kept as painted (the bevel highlight)
GRAIN = 0.9                       # how strongly the wood's grain shows through the paint
WEATHER = 0.15                    # how much of the original peeling-paint pattern stays


def main():
    up_path, h_path, out_c, out_h = sys.argv[1:5]
    up = np.asarray(Image.open(up_path).convert('RGBA')).astype(np.float32)
    hgt = np.asarray(Image.open(h_path).convert('L')).astype(np.float32)
    H, W = up.shape[:2]
    wood = Image.open(WOOD).convert('L').resize((W, W), Image.LANCZOS)  # tiles across the width
    wl = np.asarray(wood).astype(np.float32)
    wd = wl / np.maximum(np.asarray(wood.filter(ImageFilter.GaussianBlur(24))).astype(np.float32), 1.0)
    # Board middles: rows far from the dark gaps between boards.
    prof = wl.mean(1)
    smooth = np.convolve(prof, np.ones(9) / 9, mode='same')
    gaps = [y for y in range(8, W - 8) if smooth[y] == smooth[y - 8:y + 9].min() and smooth[y] < np.percentile(smooth, 20)]
    starts = []
    for a, b in zip(gaps, gaps[1:]):
        if b - a > 90:
            starts.append((a + b) // 2)
    lum = up[..., :3].mean(2)
    orig_detail = lum / np.maximum(np.asarray(Image.fromarray(lum.astype(np.uint8)).filter(ImageFilter.GaussianBlur(12))).astype(np.float32), 1.0)
    out = up.copy()
    hout = hgt.copy()
    for k, (r0, r1) in enumerate(STRIPS):
        rows = r1 - r0
        mid = starts[(2 * k + 1) % len(starts)] if starts else W // 2
        s0 = int(np.clip(mid - rows // 2, 0, W - rows))
        grain = wd[s0:s0 + rows]
        if grain.shape[0] < rows:
            grain = np.resize(grain, (rows, W))
        paint = up[r0:r1, :, :3].reshape(-1, 3).mean(0)
        shade = (1.0 + GRAIN * (grain - 1.0)) * orig_detail[r0:r1] ** WEATHER
        new = np.clip(paint[None, None, :] * shade[..., None], 0, 255)
        # Keep the painted bevel at the strip's edge towards the panel, blending into the wood.
        w = np.ones(rows, np.float32)
        inner = r1 - 1 if r0 == 0 else r0
        for i in range(rows):
            y = r0 + i
            d = abs(y - inner)
            w[i] = np.clip((d - EDGE) / 4.0, 0.0, 1.0)
        out[r0:r1, :, :3] = up[r0:r1, :, :3] * (1 - w[:, None, None]) + new * w[:, None, None]
        # Flat planks: the strip's top level, eased into the panel's relief at the edge.
        flat = float(np.percentile(hgt[r0:r1], 90))
        hout[r0:r1] = hgt[r0:r1] * (1 - w[:, None]) + flat * w[:, None]
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), 'RGBA').save(out_c)
    # Height maps carry a tag (tex-heights.py): copy the original's text chunks so it stays 'refined'.
    src = Image.open(h_path)
    from PIL import PngImagePlugin
    info = PngImagePlugin.PngInfo()
    for key, val in getattr(src, 'text', {}).items():
        info.add_text(key, val)
    Image.fromarray(np.clip(hout, 0, 255).astype(np.uint8), 'L').save(out_h, pnginfo=info)
    print('boards found at rows', starts, '-> strips baked:', STRIPS)


if __name__ == '__main__':
    main()
