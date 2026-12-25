"""Generate assets/jarvis.ico + assets/jarvis.png. Dev-only: pip install pillow."""
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent
S = 1024
CYAN, CYAN_D, GOLD, WHITE = (34, 211, 238), (8, 145, 178), (232, 182, 76), (236, 254, 255)


def lerp(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# gradient tile, masked to a rounded square
grad = Image.new("RGBA", (S, S))
gd = ImageDraw.Draw(grad)
for y in range(S):
    gd.line([(0, y), (S, y)], fill=(*lerp((13, 27, 43), (4, 8, 14), y / S), 255))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([6, 6, S - 7, S - 7], radius=210, fill=255)
img.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(img)
c = S // 2

# glow underlay (blurred copy of the rings/core)
glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
g = ImageDraw.Draw(glow)
for a0, a1 in [(15, 75), (105, 165), (195, 255), (285, 345)]:
    g.arc([c - 350, c - 350, c + 350, c + 350], a0, a1, fill=(*CYAN, 150), width=64)
for r, col in [(150, (14, 116, 144, 170)), (112, (*CYAN, 170))]:
    g.ellipse([c - r, c - r, c + r, c + r], fill=col)
img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(28)))

# outer segmented ring + ticks
for a0, a1 in [(15, 75), (105, 165), (195, 255), (285, 345)]:
    d.arc([c - 350, c - 350, c + 350, c + 350], a0, a1, fill=(*CYAN, 255), width=34)
for deg in range(0, 360, 30):
    rad = math.radians(deg)
    x1, y1 = c + 398 * math.cos(rad), c + 398 * math.sin(rad)
    x2, y2 = c + 444 * math.cos(rad), c + 444 * math.sin(rad)
    d.line([x1, y1, x2, y2], fill=(*CYAN_D, 220), width=11)
# gold ring + inner segmented ring
d.ellipse([c - 262, c - 262, c + 262, c + 262], outline=(*GOLD, 255), width=12)
for a0, a1 in [(0, 38), (60, 98), (120, 158), (180, 218), (240, 278), (300, 338)]:
    d.arc([c - 215, c - 215, c + 215, c + 215], a0, a1, fill=(*CYAN_D, 255), width=20)
# reactor core
for r, col in [(150, (22, 78, 99)), (112, CYAN), (72, (103, 232, 249)), (36, WHITE)]:
    d.ellipse([c - r, c - r, c + r, c + r], fill=(*col, 255))
# soft top highlight
hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(hl).ellipse([c - 330, 60, c + 330, 430], fill=(255, 255, 255, 26))
img.alpha_composite(hl.filter(ImageFilter.GaussianBlur(60)))
img = img.resize((256, 256), Image.LANCZOS)

img.save(OUT / "jarvis.png")
img.save(OUT / "jarvis.ico", format="ICO",
         sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", OUT / "jarvis.ico", (OUT / "jarvis.ico").stat().st_size, "bytes")
