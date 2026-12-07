"""Find covers that carry no cover art, which the flatness check cannot see.

`cover_quality.top1/top5` ask "what share of the image is the commonest colour?". That
catches a flat slab -- a scanned blank book board scores 0.75, and those were correctly
marked bad. It is BLIND to a smooth gradient, because a gradient has thousands of
distinct near-identical colours and no single one dominates. Calibre's generated
placeholder is exactly that: a grey vertical gradient with the title set in the middle.
It scores top1 = 0.069, LOWER (more "varied") than many real covers, so it sails through
every check and never reaches the needs-covers list.

The repeated values are the tell. Eight unrelated books all scoring 0.069 / 0.312 are
not eight coincidences, they are one generated image.

So measure the property these actually share: a cover with no art is uniform ACROSS each
row. A vertical gradient is constant left-to-right and only changes down the page; a flat
slab is constant in both directions; real artwork is neither. Text breaks a few rows,
which is why this is a mean over rows and not a minimum.

Read-only. Writes nothing, decides nothing -- it prints candidates for a human to judge.

    python tools/find_blank_covers.py [--all] [--limit N]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reader import config  # noqa: E402

try:
    from PIL import Image
except ImportError:
    print("This tool needs Pillow (the server does not). pip install Pillow")
    sys.exit(2)

# A row counts as uniform when nearly all of its pixels sit close to the row's own
# median. 10/255 is generous enough to absorb JPEG noise in a gradient and far too tight
# for artwork.
TOLERANCE = 10
SAMPLE_W, SAMPLE_H = 96, 128


def row_uniformity(path):
    """Mean fraction of pixels per row within TOLERANCE of that row's median.

    1.0 is a perfect gradient or a flat slab. Artwork is well below.
    """
    with Image.open(path) as im:
        im = im.convert("L").resize((SAMPLE_W, SAMPLE_H), Image.BILINEAR)
        px = list(im.getdata())
    total = 0.0
    for y in range(SAMPLE_H):
        row = sorted(px[y * SAMPLE_W:(y + 1) * SAMPLE_W])
        med = row[SAMPLE_W // 2]
        near = sum(1 for v in row if abs(v - med) <= TOLERANCE)
        total += near / SAMPLE_W
    return total / SAMPLE_H


def main(argv):
    show_all = "--all" in argv
    limit = 40
    if "--limit" in argv:
        limit = int(argv[argv.index("--limit") + 1])

    p = config.paths()
    thumbs = p["covers"].replace("covers", "thumbs")
    if not os.path.isdir(thumbs):
        print("no thumbnails at", thumbs, "- run tools/make_thumbnails.py first")
        return 2

    import sqlite3
    db = sqlite3.connect(p["db"])
    db.row_factory = sqlite3.Row
    titles = {}
    for r in db.execute("SELECT id, rel_path FROM books"):
        titles[r["id"]] = os.path.basename(r["rel_path"]).replace(".epub", "")

    rows, unreadable = [], 0
    for f in sorted(os.listdir(thumbs)):
        if not f.lower().endswith(".jpg"):
            continue
        bid = f[:-4]
        try:
            u = row_uniformity(os.path.join(thumbs, f))
        except Exception:
            unreadable += 1
            continue
        rows.append((u, bid, titles.get(bid, bid)))

    rows.sort(reverse=True)
    print("covers measured : %d   unreadable: %d" % (len(rows), unreadable))
    print()
    buckets = [(0.95, "1.00-0.95  no art at all"),
               (0.85, "0.95-0.85  almost certainly blank"),
               (0.70, "0.85-0.70  suspect"),
               (0.50, "0.70-0.50  probably real"),
               (0.00, "0.50-0.00  real artwork")]
    lo = 1.01
    for edge, label in buckets:
        n = sum(1 for u, _b, _t in rows if edge <= u < lo)
        print("  %-28s %4d" % (label, n))
        lo = edge
    print()
    shown = rows if show_all else rows[:limit]
    print("%-8s %-18s %s" % ("uniform", "id", "book"))
    print("-" * 78)
    for u, bid, title in shown:
        print("%-8.3f %-18s %s" % (u, bid, title[:50]))
    if not show_all and len(rows) > limit:
        print("... %d more (use --all)" % (len(rows) - limit))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
