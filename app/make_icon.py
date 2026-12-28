"""The small pictures of her, made from app/icon.png: python3 app/make_icon.py   (needs numpy and Pillow)

The icon is she by day, 1024 pixels, drawn by the engine of her avatar. This makes from it:

    ui/brand.png                    the icon without its border, for the window
    app/MenuIcon.png, @2x           her head and hair for the menu bar, as an outline: all is well
    app/MenuIconFull.png, @2x       the same, but full: something waits for you
"""
import os

import numpy as np
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
HIGH, SIZE = 16, 18                # she is 16 points high, on a square of 18
EDGE, HAIR = 1.4, 1.0              # how thick her edge is, and the line where her hair begins, in points
LEFT, TOP, RIGHT, BOTTOM = 430, 112, 770, 566          # where her head and hair are in the icon, above her arm
HAIRLINE = ([(478, 236), (545, 236), (590, 300), (578, 412)], [(578, 412), (572, 470), (552, 520), (536, 640)])
ROOM = 40                          # empty dots around her, so that nothing touches the border


def soft(shape, radius):
    """The same shape with rounder corners."""
    return np.asarray(Image.fromarray(shape.astype(np.uint8) * 255).filter(ImageFilter.GaussianBlur(radius))) > 127


def way(shape, points):
    """For every dot of the shape: how far it is to the nearest of these points (y, x)."""
    rows, cols = np.nonzero(shape)
    far = np.full(shape.shape, 1e9, np.float32)
    for y in np.unique(rows):
        xs = cols[rows == y].astype(np.float32)
        far[y, xs.astype(int)] = np.sqrt((points[:, :1] - y) ** 2 + (points[:, 1:] - xs) ** 2).min(0)
    return far


def curve(p, steps=80):
    """A Bézier curve through four points of the icon, as points (y, x) of the cut-out."""
    t = np.linspace(0, 1, steps)[:, None]
    (a, b, c, d) = np.asarray(p, float)
    line = (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
    return line[:, ::-1] - (TOP - ROOM, LEFT - ROOM)


icon = Image.open(os.path.join(HERE, "icon.png")).convert("RGBA")
icon.crop((100, 100, 924, 924)).resize((128, 128), Image.LANCZOS).save(os.path.join(HERE, "..", "ui", "brand.png"))

# She is dark on a bright wall. Close the gaps between her locks, leave out single hairs, and end above her arm.
grey = np.asarray(icon.crop((LEFT, TOP, RIGHT, BOTTOM + 60))).astype(float)[..., :3].mean(2)
dark = Image.fromarray(np.pad((grey < 95).astype(np.uint8) * 255, ROOM))
her = soft(np.asarray(dark.filter(ImageFilter.MaxFilter(25)).filter(ImageFilter.MinFilter(25))) > 127, 9)
her[ROOM + BOTTOM - TOP:] = False
her = soft(her, 14)

rows, cols = np.nonzero(her)
top, left, high, wide = rows.min(), cols.min(), np.ptp(rows) + 1, np.ptp(cols) + 1
point = high / HIGH                                    # one point of the menu bar, in dots of the icon
inner = her[1:-1, :-2] & her[1:-1, 2:] & her[:-2, 1:-1] & her[2:, 1:-1]
to_edge = way(her, np.argwhere(her & ~np.pad(inner, 1)).astype(np.float32))
hairline = way(her, np.vstack([curve(p) for p in HAIRLINE]).astype(np.float32)) < HAIR * point / 2

for name, sign in (("MenuIcon", her & ((to_edge < EDGE * point) | hairline)), ("MenuIconFull", her & ~hairline)):
    for scale, end in ((1, ".png"), (2, "@2x.png")):
        side = round(SIZE * point)
        square = np.zeros((side, side), np.uint8)
        y, x = (side - high) // 2, (side - wide) // 2
        square[y:y + high, x:x + wide] = sign[top:top + high, left:left + wide] * 255
        small = Image.fromarray(square).resize((SIZE * scale, SIZE * scale), Image.LANCZOS)
        picture = Image.new("RGBA", small.size, (0, 0, 0, 0))
        picture.putalpha(small)                        # black, and how much of it: macOS gives it the menu bar's colour
        picture.save(os.path.join(HERE, name + end))
print("ok")
