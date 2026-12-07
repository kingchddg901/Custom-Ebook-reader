"""Cut the phone app's launcher icon from the quill artwork.

  python tools/make_app_icon.py              rebuild every size
  python tools/make_app_icon.py --preview    just show what it will look like

WHY A TOOL AND NOT A ONE-OFF. The same reason make_thumbnails.py is one: the art
can change, and when it does nobody should be left reconstructing five densities
and two mask shapes from memory. The crop is written down here, so the icon is
reproducible from the source picture.

WHICH CROP, AND WHY. The picture is a quill on a stand with an inkwell beside it,
and an icon is judged at 48px -- the size on a home screen -- not at 1448. At 48px
the feather is a dark diagonal smear; the inkwell still has a silhouette, because
the gold cap and the eagle hold their shape. Chris picked it off a sheet of all
three rendered at 192, 96 and 48.

ADAPTIVE ICONS. Android 8+ draws a 108dp square and lets the launcher mask it to
whatever shape it likes, so only the middle survives: a circle mask keeps about the
central two thirds. A photograph does not want to be a small picture floating on a
flat colour, so the photo is the BACKGROUND layer, full bleed, and the foreground
is transparent. Whatever shape the launcher cuts, it cuts it out of the picture.
"""
import argparse
import os
import sys

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(os.path.expanduser("~"), "Documents", "ChatGPT", "Covers",
                   "Book Surfaces", "App icon", "reader-icon-source.png")
RES = os.path.join(ROOT, "android", "app", "src", "main", "res")

# The inkwell, in source pixels. Left-anchored because the inkwell sits against the
# left edge of the picture and there is no room to centre it with a full safe-zone
# margin; the mask takes a little off its left shoulder and nothing that matters.
CROP = (0, 75, 660, 735)

# The launcher icon at each density, in pixels. 48dp.
LEGACY = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
# An adaptive layer is 108dp, of which the launcher may keep as little as the
# middle 72dp. Same densities, bigger canvas.
ADAPTIVE = {k: round(v * 108 / 48) for k, v in LEGACY.items()}


def squircle(size, radius_frac=0.22):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1],
                                        radius=int(size * radius_frac), fill=255)
    return m


def circle(size):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).ellipse([0, 0, size - 1, size - 1], fill=255)
    return m


def cut():
    src = Image.open(SRC).convert("RGB")
    return src.crop(CROP)


def preview(art, path):
    """What the launcher will actually show, at the size it will show it."""
    shapes = [("square", None), ("rounded", squircle), ("circle", circle)]
    sizes = [192, 96, 48]
    pad, gap = 22, 24
    w = pad * 2 + len(shapes) * (192 + 60)
    h = pad * 2 + sum(s + gap for s in sizes)
    sheet = Image.new("RGB", (w, h), "#17130e")
    d = ImageDraw.Draw(sheet)
    for i, (name, mk) in enumerate(shapes):
        x = pad + i * (192 + 60)
        d.text((x, 4), name, fill="#e8dcc8")
        y = pad + 14
        for s in sizes:
            im = art.resize((s, s), Image.LANCZOS)
            sheet.paste(im, (x, y), mk(s) if mk else None)
            d.text((x + s + 8, y + s // 2 - 7), "%dpx" % s, fill="#9a8870")
            y += s + gap
    sheet.save(path)
    return path


def write_icons(art):
    made = []
    for density, px in LEGACY.items():
        folder = os.path.join(RES, "mipmap-" + density)
        os.makedirs(folder, exist_ok=True)
        im = art.resize((px, px), Image.LANCZOS)
        p = os.path.join(folder, "ic_launcher.png")
        im.save(p); made.append(p)
        # The round variant is used by launchers that ask for one rather than
        # masking; without it they fall back to the square and draw a white plate
        # behind it, which looks like a mistake.
        r = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        r.paste(im, (0, 0), circle(px))
        p = os.path.join(folder, "ic_launcher_round.png")
        r.save(p); made.append(p)

    for density, px in ADAPTIVE.items():
        folder = os.path.join(RES, "mipmap-" + density)
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, "ic_launcher_background.png")
        art.resize((px, px), Image.LANCZOS).save(p)
        made.append(p)
        # Transparent: the picture is the background and the launcher's mask is
        # the only shaping it needs.
        p = os.path.join(folder, "ic_launcher_foreground.png")
        Image.new("RGBA", (px, px), (0, 0, 0, 0)).save(p)
        made.append(p)

    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
           '    <background android:drawable="@mipmap/ic_launcher_background" />\n'
           '    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
           '</adaptive-icon>\n')
    folder = os.path.join(RES, "mipmap-anydpi-v26")
    os.makedirs(folder, exist_ok=True)
    for name in ("ic_launcher.xml", "ic_launcher_round.xml"):
        p = os.path.join(folder, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(xml)
        made.append(p)
    return made


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true",
                    help="write a sheet of what it will look like and stop")
    ap.add_argument("--out", default=None, help="where to put the preview sheet")
    a = ap.parse_args(argv)

    if not os.path.isfile(SRC):
        sys.exit("no source artwork at %s" % SRC)
    art = cut()
    print("cut %dx%d from %s" % (art.width, art.height, os.path.basename(SRC)))

    if a.preview:
        p = a.out or os.path.join(ROOT, "icon-preview.png")
        print("preview -> %s" % preview(art, p))
        return 0

    made = write_icons(art)
    print("%d files written under android/app/src/main/res" % len(made))
    for p in made:
        if p.endswith(".xml") or "mdpi" in os.path.basename(os.path.dirname(p)):
            print("   %s" % os.path.relpath(p, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
