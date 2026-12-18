# Exit 0 if the screenshot shows FFX's memory-card slot screen (blue-to-yellow gradient).
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert('RGB')
w, h = im.size
left = im.getpixel((int(w * 0.12), int(h * 0.75)))
right = im.getpixel((int(w * 0.88), int(h * 0.75)))
sys.exit(0 if left[2] > 160 and left[0] < 140 and right[0] > 150 and right[2] < 160 else 1)
