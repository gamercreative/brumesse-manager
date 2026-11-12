// Draws the 1024px Hermes Manager icon: a white "H" with gold wings on an indigo tile.
// Usage: swift make-icon.swift out.png
import Cocoa

let S = 1024.0
func c(_ hex: UInt32, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
            blue: CGFloat(hex & 0xff) / 255, alpha: a)
}

let img = NSImage(size: NSSize(width: S, height: S))
img.lockFocus()
let ctx = NSGraphicsContext.current!.cgContext

// Tile: macOS icon grid (824px tile inside a 1024 canvas) with a soft drop shadow.
let tile = NSRect(x: 100, y: 100, width: 824, height: 824)
let tilePath = NSBezierPath(roundedRect: tile, xRadius: 185, yRadius: 185)
ctx.saveGState()
let sh = NSShadow(); sh.shadowColor = c(0x000000, 0.35); sh.shadowBlurRadius = 28
sh.shadowOffset = NSSize(width: 0, height: -12); sh.set()
c(0x2a2470).setFill(); tilePath.fill()
ctx.restoreGState()
NSGradient(colors: [c(0x6d5cf0), c(0x3b2fb8), c(0x1d1a5c)], atLocations: [0, 0.55, 1],
           colorSpace: .sRGB)!.draw(in: tilePath, angle: -90)
// Soft light from the top.
ctx.saveGState(); tilePath.addClip()
NSGradient(colors: [c(0xffffff, 0.18), c(0xffffff, 0)])!
    .draw(fromCenter: NSPoint(x: 512, y: 900), radius: 0, toCenter: NSPoint(x: 512, y: 900), radius: 520,
          options: [])
ctx.restoreGState()

// One feather: a leaf shape from base, at angle (degrees), with length and width.
func feather(_ base: NSPoint, _ deg: CGFloat, _ len: CGFloat, _ w: CGFloat) -> NSBezierPath {
    let a = deg * .pi / 180
    let d = NSPoint(x: cos(a), y: sin(a)), p = NSPoint(x: -sin(a), y: cos(a))
    func at(_ t: CGFloat, _ o: CGFloat) -> NSPoint {
        NSPoint(x: base.x + d.x * len * t + p.x * o, y: base.y + d.y * len * t + p.y * o)
    }
    let path = NSBezierPath()
    path.move(to: base)
    path.curve(to: at(1, 0), controlPoint1: at(0.35, w * 1.1), controlPoint2: at(0.85, w * 0.55))
    path.curve(to: base, controlPoint1: at(0.8, -w * 0.35), controlPoint2: at(0.3, -w * 0.6))
    path.close()
    return path
}

// Right wing feathers (base x, base y, angle, length, width), drawn bottom to top so the
// long top feather overlaps the rest; mirrored for the left wing.
let feathers: [(CGFloat, CGFloat, CGFloat, CGFloat, CGFloat)] = [
    (660, 612, -4, 150, 46),
    (662, 634, 13, 185, 52),
    (664, 656, 30, 215, 58),
    (664, 678, 47, 238, 62),
]
let gold = NSGradient(colors: [c(0xffe9a3), c(0xf4c34f), c(0xd9951c)])!
ctx.saveGState(); tilePath.addClip()
for mirror in [false, true] {
    for (bx, by, deg, len, w) in feathers {
        let base = NSPoint(x: mirror ? S - bx : bx, y: by)
        let f = feather(base, mirror ? 180 - deg : deg, len, mirror ? -w : w)
        ctx.saveGState()
        let fs = NSShadow(); fs.shadowColor = c(0x120f3a, 0.45); fs.shadowBlurRadius = 10
        fs.shadowOffset = NSSize(width: 0, height: -5); fs.set()
        c(0xf4c34f).setFill(); f.fill()
        ctx.restoreGState()
        gold.draw(in: f, angle: mirror ? 180 - deg - 90 : deg + 90)
    }
}
ctx.restoreGState()

// The H: two stems and a crossbar, white with a faint cool gradient and shadow.
let h = NSBezierPath()
h.append(NSBezierPath(roundedRect: NSRect(x: 352, y: 290, width: 104, height: 450), xRadius: 26, yRadius: 26))
h.append(NSBezierPath(roundedRect: NSRect(x: 568, y: 290, width: 104, height: 450), xRadius: 26, yRadius: 26))
h.append(NSBezierPath(rect: NSRect(x: 430, y: 470, width: 164, height: 86)))
ctx.saveGState()
let hs = NSShadow(); hs.shadowColor = c(0x0d0b2e, 0.5); hs.shadowBlurRadius = 18
hs.shadowOffset = NSSize(width: 0, height: -8); hs.set()
c(0xffffff).setFill(); h.fill()
ctx.restoreGState()
NSGradient(colors: [c(0xffffff), c(0xe4e1ff)])!.draw(in: h, angle: -90)

img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
