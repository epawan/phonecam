"""Draw packaging/windows/phonecam.ico (mirrors assets/phonecam.svg).  Needs Pillow."""
import sys
from PIL import Image, ImageDraw

S = 512
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
k = S / 108
d.rounded_rectangle([4 * k, 4 * k, 104 * k, 104 * k], radius=24 * k, fill=(0x1B, 0x6E, 0xF3, 255))
d.rounded_rectangle([37 * k, 28 * k, 71 * k, 80 * k], radius=5 * k, outline="white", width=int(3.2 * k))
d.line([49 * k, 34 * k, 59 * k, 34 * k], fill="white", width=int(3 * k))
d.ellipse([45.5 * k, 47.5 * k, 62.5 * k, 64.5 * k], outline="white", width=int(3.2 * k))
d.ellipse([51.5 * k, 53.5 * k, 56.5 * k, 58.5 * k], fill="white")
d.ellipse([63 * k, 31.5 * k, 71 * k, 39.5 * k], fill=(0x34, 0xC7, 0x59, 255), outline=(0x1B, 0x6E, 0xF3, 255), width=int(1.5 * k))
im.save(sys.argv[1], sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
