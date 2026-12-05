"""Draw the app icon (a TV showing a gray ramp with a meter on it) → build/Nitpick.icns."""
import subprocess
import sys
from pathlib import Path

import AppKit

S = 1024
out = Path(sys.argv[1] if len(sys.argv) > 1 else "build")
iconset = out / "Nitpick.iconset"
iconset.mkdir(parents=True, exist_ok=True)


def rgb(r, g, b, a=1.0):
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def rrect(x, y, w, h, rad):
    return AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x, y), (w, h)), rad, rad)


img = AppKit.NSImage.alloc().initWithSize_((S, S))
img.lockFocus()
# background squircle (Apple grid: 824 px body, 100 px margin)
body = rrect(100, 100, 824, 824, 185)
AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(rgb(.16, .19, .30), rgb(.05, .06, .10)).drawInBezierPath_angle_(body, -90)
# TV screen with a gray ramp and RGB primaries
sx, sy, sw, sh = 190, 330, 644, 400
rgb(.02, .02, .03).setFill()
rrect(sx - 16, sy - 16, sw + 32, sh + 32, 34).fill()
AppKit.NSGraphicsContext.saveGraphicsState()
rrect(sx, sy, sw, sh, 20).addClip()
steps = 8
for i in range(steps):
    v = i / (steps - 1)
    rgb(v, v, v).setFill()
    AppKit.NSBezierPath.fillRect_(((sx + i * sw / steps, sy + sh * .42), (sw / steps + 1, sh * .58)))
for i, c in enumerate([rgb(.93, .17, .2), rgb(.15, .78, .32), rgb(.2, .42, .98)]):
    c.setFill()
    AppKit.NSBezierPath.fillRect_(((sx + i * sw / 3, sy), (sw / 3 + 1, sh * .42)))
AppKit.NSGraphicsContext.restoreGraphicsState()
# stand
rgb(.55, .60, .72).setFill()
rrect(440, 255, 144, 40, 12).fill()
rrect(360, 225, 304, 34, 17).fill()
# meter puck on the screen
rgb(0, 0, 0, .35).setFill()
AppKit.NSBezierPath.bezierPathWithOvalInRect_(((566, 470), (196, 196))).fill()
rgb(.93, .94, .97).setFill()
AppKit.NSBezierPath.bezierPathWithOvalInRect_(((556, 486), (196, 196))).fill()
rgb(.18, .36, .92).setFill()
AppKit.NSBezierPath.bezierPathWithOvalInRect_(((604, 534), (100, 100))).fill()
rgb(.93, .94, .97).setStroke()
cable = AppKit.NSBezierPath.bezierPath()
cable.moveToPoint_((654, 682))
cable.curveToPoint_controlPoint1_controlPoint2_((800, 860), (650, 800), (760, 820))
cable.setLineWidth_(18)
cable.setLineCapStyle_(AppKit.NSLineCapStyleRound)
cable.stroke()
img.unlockFocus()

rep = AppKit.NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
master = iconset / "icon_512x512@2x.png"
rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(master), True)
for size in (16, 32, 128, 256, 512):
    for scale in (1, 2):
        px = size * scale
        name = iconset / (f"icon_{size}x{size}" + ("@2x" if scale == 2 else "") + ".png")
        if name != master:
            subprocess.run(["sips", "-z", str(px), str(px), str(master), "--out", str(name)], check=True, capture_output=True)
subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out / "Nitpick.icns")], check=True)
print(out / "Nitpick.icns")
