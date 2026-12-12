"""Brumesse app icon from app/icon-photo.jpg. Run: python3 app/make_icon.py app/icon-photo.jpg app/icon.png
(needs numpy and Pillow; also writes MenuIcon.png, MenuIcon@2x.png and brand.png in the current folder)."""
import sys
import numpy as np
from PIL import Image, ImageFilter

SRC = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "icon.png"
N = 1024

def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)

# 1. silhouette alpha (white figure on a dark checkerboard + grid, which stays below ~140)
L = np.asarray(Image.open(SRC).convert("L")).astype(np.float32)
alpha = smoothstep(130, 238, L)
h, w = alpha.shape
s = 1.8                       # hair top near y=265, body bottom below the icon's edge
ox, oy = 512 - 195 * s, 924 - (h - 1) * s + 6
fig = Image.fromarray((alpha * 255).astype(np.uint8)).resize((round(w * s), round(h * s)), Image.LANCZOS)
fig_a = Image.new("L", (N, N), 0)
fig_a.paste(fig, (round(ox), round(oy)))
fa = np.asarray(fig_a).astype(np.float32) / 255

# 2. the macOS icon shape: 824 px rounded square (corner 185 px) on the 1024 grid, antialiased at 4x
S = 4
from PIL import ImageDraw
big = Image.new("L", (N * S, N * S), 0)
ImageDraw.Draw(big).rounded_rectangle((100 * S, 100 * S, 924 * S - 1, 924 * S - 1), radius=185 * S, fill=255)
sq = big.resize((N, N), Image.LANCZOS)
sqa = np.asarray(sq).astype(np.float32) / 255

# 3. background: twilight gradient, halo behind the head, low mist
y, x = np.mgrid[0:N, 0:N].astype(np.float32)
t = (y - 100) / 824
top, bot = np.array([58, 60, 128]), np.array([14, 15, 42])
bg = top[None, None] * (1 - t[..., None]) + bot[None, None] * t[..., None]
diag = ((x - 100) / 824)[..., None]
bg = bg + np.array([18, 4, 30])[None, None] * diag              # a little violet to the right
halo = np.exp(-(((x - 512) / 300) ** 2 + ((y - 400) / 270) ** 2))[..., None]
bg = bg * (1 - .55 * halo) + np.array([196, 188, 255])[None, None] * .55 * halo
mist = Image.new("L", (N, N), 0)
from PIL import ImageDraw
d = ImageDraw.Draw(mist)
for cx, cy, rx, ry, v in ((300, 760, 380, 70, 70), (760, 820, 360, 60, 60), (520, 640, 420, 40, 38)):
    d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=v)
mist = np.asarray(mist.filter(ImageFilter.GaussianBlur(46))).astype(np.float32)[..., None] / 255
bg = bg * (1 - mist) + np.array([220, 218, 255])[None, None] * mist

# 4. figure: soft glow, then the figure in near-white fading to lavender at the bottom
glow = np.asarray(fig_a.filter(ImageFilter.GaussianBlur(22))).astype(np.float32)[..., None] / 255
bg = bg * (1 - .45 * glow) + np.array([235, 232, 255])[None, None] * .45 * glow
ft = np.clip((y - 200) / 724, 0, 1)[..., None]
figc = np.array([252, 251, 255])[None, None] * (1 - ft) + np.array([214, 210, 255])[None, None] * ft
img = bg * (1 - fa[..., None]) + figc * fa[..., None]
# the mist drifts in front of the shoulders too, lightly
img = img * (1 - .5 * mist) + np.array([220, 218, 255])[None, None] * .5 * mist

# 5. glass rim: bright top edge, darker bottom edge
inner = np.asarray(sq.filter(ImageFilter.GaussianBlur(3))).astype(np.float32) / 255
rim = np.clip(sqa - inner, 0, 1) * 3
img = img + (rim * np.clip(1 - (y - 100) / 500, 0, 1) * 140)[..., None]

rgb = np.clip(img, 0, 255).astype(np.uint8)
icon = Image.fromarray(rgb).convert("RGBA")
icon.putalpha(sq)
# 6. drop shadow under the squircle
shadow = Image.new("RGBA", (N, N), (0, 0, 0, 0))
sh = sq.point(lambda v: int(v * .38)).filter(ImageFilter.GaussianBlur(18))
shadow.putalpha(Image.new("L", (N, N), 0))
shadow = Image.composite(Image.new("RGBA", (N, N), (0, 0, 0, 255)), shadow, sh)
shadow = shadow.transform((N, N), Image.AFFINE, (1, 0, 0, 0, 1, -12))
out = Image.alpha_composite(shadow, icon)
out.save(OUT)

# menu-bar template (black + alpha) and a small mark for the window's sidebar
crop = Image.fromarray((alpha * 255).astype(np.uint8)).crop((40, 15, 372, 389))
for size, name in ((18, "MenuIcon.png"), (36, "MenuIcon@2x.png")):
    a2 = crop.resize((round(332 / 374 * size), size), Image.LANCZOS)
    m = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    blk = Image.new("RGBA", a2.size, (0, 0, 0, 255)); blk.putalpha(a2)
    m.paste(blk, ((size - a2.size[0]) // 2, 0), blk)
    m.save(name)
icon.crop((100, 100, 924, 924)).resize((128, 128), Image.LANCZOS).save("brand.png")
print("ok")
