// Builds a 1024px macOS-style icon from a picture: crops a region and places it on a rounded tile
// filled with the picture's own background color, with soft edges so the crop doesn't show a seam.
// Usage: swift make-icon-from-image.swift in.webp out.png x y w h [margin] [feather]
//   x y w h  crop in source pixels, top-left origin
//   margin   empty space around the crop as a share of the tile (default 0 = fill the tile)
//   feather  soft-edge width in output pixels (default 0)
import Cocoa

let a = CommandLine.arguments
let src = NSImage(contentsOfFile: a[1])!
var r = NSRect(origin: .zero, size: src.size)
let cg = src.cgImage(forProposedRect: &r, context: nil, hints: nil)!
let crop = CGRect(x: Double(a[3])!, y: Double(a[4])!, width: Double(a[5])!, height: Double(a[6])!)
let margin = a.count > 7 ? Double(a[7])! : 0
let feather = a.count > 8 ? Double(a[8])! : 0

// Average color of a plain-background patch (top-left corner of the picture).
func averageColor(_ rect: CGRect) -> CGColor {
    var px = [UInt8](repeating: 0, count: 4)
    let ctx = CGContext(data: &px, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4,
                        space: CGColorSpace(name: CGColorSpace.sRGB)!,
                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.interpolationQuality = .medium
    ctx.draw(cg.cropping(to: rect)!, in: CGRect(x: 0, y: 0, width: 1, height: 1))
    return CGColor(srgbRed: CGFloat(px[0]) / 255, green: CGFloat(px[1]) / 255, blue: CGFloat(px[2]) / 255, alpha: 1)
}
// Sample the plain band just above the crop so the tile matches the crop's own edges.
let bg = averageColor(CGRect(x: crop.minX + crop.width * 0.15, y: max(0, crop.minY - 70),
                             width: crop.width * 0.7, height: 60))

let S = 1024
let ctx = CGContext(data: nil, width: S, height: S, bitsPerComponent: 8, bytesPerRow: 0,
                    space: CGColorSpace(name: CGColorSpace.sRGB)!,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.interpolationQuality = .high
ctx.clear(CGRect(x: 0, y: 0, width: S, height: S))  // transparent outside the tile
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let tilePath = CGPath(roundedRect: tile, cornerWidth: 185, cornerHeight: 185, transform: nil)

// Tile with drop shadow.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: CGColor(gray: 0, alpha: 0.35))
ctx.addPath(tilePath); ctx.setFillColor(bg); ctx.fillPath()
ctx.restoreGState()

ctx.saveGState()
ctx.addPath(tilePath); ctx.clip()

// Where the crop goes: fit inside the tile minus margin, centered.
let inner = tile.insetBy(dx: tile.width * margin, dy: tile.height * margin)
let scale = min(inner.width / crop.width, inner.height / crop.height)
let dw = crop.width * scale, dh = crop.height * scale
let dest = margin == 0 && crop.width == crop.height ? tile
    : CGRect(x: inner.midX - dw / 2, y: inner.midY - dh / 2, width: dw, height: dh)

if feather > 0 {
    // Grayscale mask: white inside, fading to black over `feather` px at every edge.
    let mw = Int(dest.width), mh = Int(dest.height)
    let m = CGContext(data: nil, width: mw, height: mh, bitsPerComponent: 8, bytesPerRow: 0,
                      space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)!
    m.setFillColor(gray: 0, alpha: 1); m.fill(CGRect(x: 0, y: 0, width: mw, height: mh))
    let steps = Int(feather)
    // Outer rings first (dark), each next ring 1px further in and brighter.
    for i in 0..<steps {
        let t = Double(i + 1) / Double(steps)
        m.setFillColor(gray: t * t * (3 - 2 * t), alpha: 1)  // smoothstep
        let inset = Double(i)
        m.fill(CGRect(x: inset, y: inset, width: Double(mw) - 2 * inset, height: Double(mh) - 2 * inset))
    }
    ctx.clip(to: dest, mask: m.makeImage()!)
}
ctx.draw(cg.cropping(to: crop)!, in: dest)
ctx.restoreGState()

// Thin inner highlight on the tile edge for depth.
ctx.addPath(tilePath); ctx.setStrokeColor(CGColor(gray: 1, alpha: 0.12)); ctx.setLineWidth(3); ctx.strokePath()

let out = NSBitmapImageRep(cgImage: ctx.makeImage()!)
try! out.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: a[2]))
