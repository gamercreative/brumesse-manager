"""The window keeps to the design in docs/DESIGN.md: its tones, their contrast, its sizes and its signs."""
import os
import re
import struct
import unittest

import tests  # noqa: F401  (a temporary HOME, before hm is imported)
from tests.node_page import NODE, REPO, NodePageTest

LOOKS = ("night", "day")


def read(*path):
    with open(os.path.join(REPO, *path), encoding="utf-8") as f:
        return f.read()


CSS = re.sub(r"/\*.*?\*/", "", read("ui", "style.css"), flags=re.S)
RULES = [(" ".join(names.split()), body) for names, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)]


def tones():
    """{"night": {"--ink": "#f2f2f2", …}, "day": …} from the top of the stylesheet. The first :root is the day."""
    roots = [dict(re.findall(r"(--[a-z]+):\s*([^;]+);", body)) for names, body in RULES if names == ":root"]
    return {"day": roots[0], "night": roots[1]}


def rgba(text):
    if text.startswith("#"):
        return [int(text[i:i + 2], 16) for i in (1, 3, 5)] + [1.0]
    return [float(n) for n in re.findall(r"[\d.]+", text)]


def on(top, ground):
    """The colour you see where `top` lies on `ground`."""
    *front, alpha = rgba(top)
    return [f * alpha + g * (1 - alpha) for f, g in zip(front, ground)]


def contrast(a, b):
    """As WCAG 2 counts it: from 1 (the same) to 21 (black on white)."""
    def light(c):
        parts = [v / 255 / 12.92 if v / 255 <= .04045 else ((v / 255 + .055) / 1.055) ** 2.4 for v in c]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + .05) / (low + .05)


class TonesTest(unittest.TestCase):
    def test_the_page_about_the_design_is_right(self):
        rows = re.findall(r"^\| `(--[a-z]+)` \| `([^`]+)` \| `([^`]+)` \|", read("docs", "DESIGN.md"), flags=re.M)
        self.assertEqual(len(rows), 8)
        for i, look in enumerate(LOOKS, 1):
            self.assertEqual({row[0]: row[i] for row in rows}, {k: tones()[look].get(k) for k, *_ in rows}, look)

    def test_no_tone_stands_anywhere_else(self):
        # A mask draws no tone: it says which part of a line you see.
        rest = "\n".join(body for names, body in RULES if names != ":root" and "--kind: repeating" not in body)
        self.assertEqual(re.findall(r"#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|oklch|lab)\([^)]*\)|\b(?:white|black)\b(?!-)", rest, flags=re.I), [])
        files = [os.path.join(d, f) for d, _, names in os.walk(os.path.join(REPO, "ui", "js")) for f in names]
        for path in files + [os.path.join(REPO, "ui", "index.html")]:
            found = re.findall(r"(?:color|background|fill|stroke|border)[a-z-]*\s*[:=]\s*[\"'`]?\s*#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(", read(path), flags=re.I)
            self.assertEqual(found, [], path)

    def test_what_the_computer_draws_has_our_tones_too(self):
        # Left alone, a Mac draws ticks and sliders in blue, a scroll bar nearly as bright as the words, and the lines
        # of a collapsed table twice.
        self.assertEqual(set(re.findall(r"accent-color:\s*([^;]+)", CSS)), {"var(--soft)"})
        self.assertEqual([body.strip() for names, body in RULES if "scrollbar-color" in body], ["scrollbar-color: var(--line) transparent;"])
        self.assertNotRegex(CSS, r"border-collapse:\s*collapse")

    def test_nothing_glows_and_nothing_is_shaded(self):
        self.assertEqual(re.findall(r"text-shadow|drop-shadow|backdrop-filter|blur\(", CSS), [])
        for names, body in RULES:
            for shadow in re.findall(r"box-shadow:\s*([^;]+)", body):
                self.assertTrue(shadow.startswith("0 0 0 "), f"{names}: a shadow is only a ring, without blur: {shadow}")
            if "--kind: repeating" not in body:
                self.assertNotIn("gradient(", body, names)

    def test_everything_can_be_read(self):
        for look in LOOKS:
            tone = tones()[look]
            room, plate = (rgba(tone[k])[:3] for k in ("--room", "--plate"))
            grounds = {"room": room, "plate": plate, "fill on room": on(tone["--fill"], room), "fill on plate": on(tone["--fill"], plate)}
            for where, ground in grounds.items():
                for words in ("--ink", "--soft"):
                    self.assertGreaterEqual(contrast(on(tone[words], ground), ground), 4.5, (look, words, where))
                self.assertGreaterEqual(contrast(on(tone["--halo"], ground), ground), 3, (look, "a mark", where))
            for ground in (room, plate):  # what lies outside an edge
                self.assertGreaterEqual(contrast(on(tone["--line"], ground), ground), 3, (look, "an edge", ground))
            self.assertGreaterEqual(contrast(plate, rgba(tone["--ink"])[:3]), 4.5, (look, "words on something lit"))

    def test_the_mac_window_has_the_same_greys(self):
        app = read("app", "main.swift")
        night, day = re.search(r"\.darkAqua \? 0x([0-9a-f]{2}) : 0x([0-9a-f]{2})", app).groups()
        self.assertEqual({"night": f"#{night * 3}", "day": f"#{day * 3}"}, {look: tones()[look]["--room"] for look in LOOKS})
        self.assertEqual(re.findall(r"color: (#[0-9a-f]{6})", app), [tones()[look]["--soft"] for look in ("day", "night")])


class SizesTest(unittest.TestCase):
    def test_nothing_is_too_small_or_too_heavy(self):
        css = "\n".join(body for names, body in RULES if names != "@font-face")
        text = css + "".join(read("ui", "js", "pages", f) for f in os.listdir(os.path.join(REPO, "ui", "js", "pages")))
        text += "".join(read("ui", "js", "panels", f) for f in os.listdir(os.path.join(REPO, "ui", "js", "panels")))
        sizes = {float(n) for n in re.findall(r"font(?:-size)?:[^;}\"]*?\b([\d.]+)px", text)} - {0}
        self.assertEqual((min(sizes), max(sizes)), (13, 28))
        weights = {int(n) for n in re.findall(r"font(?:-weight)?:\s*(\d{3})\b", text)}
        self.assertLessEqual(max(weights), 500)
        self.assertNotIn("bold", text)

    def test_the_thin_typeface_is_only_for_names(self):
        for names, body in RULES:
            for size in re.findall(r"font:[^;]*?([\d.]+)px[^;]*var\(--title\)", body):
                self.assertGreaterEqual(float(size), 28, names)

    def test_what_you_chose_is_not_lit(self):
        chosen = [(names, body) for names, body in RULES if re.search(r"\.sel\b|\.pick\.on|:checked", names)]
        self.assertGreaterEqual(len(chosen), 6)
        for names, body in chosen:
            self.assertNotRegex(body, r"background:\s*var\(--ink\)", names)


class PicturesTest(unittest.TestCase):
    def test_the_menu_bar_has_both_shapes(self):
        used = set(re.findall(r'"(MenuIcon\w*)"', read("app", "main.swift")))
        self.assertEqual(used, {"MenuIcon", "MenuIconFull"})
        for name in used:
            for end, side in ((".png", 18), ("@2x.png", 36)):
                with open(os.path.join(REPO, "app", name + end), "rb") as f:
                    self.assertEqual(struct.unpack(">II", f.read(24)[16:]), (side, side), name + end)

    def test_every_typeface_has_its_licence(self):
        here = os.listdir(os.path.join(REPO, "ui", "fonts"))
        self.assertEqual(sorted(re.findall(r"url\(fonts/([\w.-]+)\)", CSS)), sorted(f for f in here if f.endswith(".woff2")))
        for name in ("Italiana", "Hanken-Grotesk"):
            self.assertIn("SIL Open Font License, Version 1.1", read("ui", "fonts", f"LICENSE-{name}.txt"))


@unittest.skipUnless(NODE, "node is not installed")
class SignsTest(NodePageTest):
    script = "cards_panel.mjs"
    module = "panels/cards.js"

    def test_the_four_signs(self):
        self.scenario("the_four_signs")
