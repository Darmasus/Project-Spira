# Exit 0 if the screenshot shows FFX's title menu (blue banner band), else 1.
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert('RGB')
w, h = im.size
box = im.crop((int(w * 0.3), int(h * 0.32), int(w * 0.7), int(h * 0.42))).resize((40, 10))
px = [box.getpixel((x, y)) for y in range(10) for x in range(40)]
r, g, b = (sum(p[i] for p in px) / len(px) for i in range(3))
sys.exit(0 if b > 95 and b > r + 50 else 1)
