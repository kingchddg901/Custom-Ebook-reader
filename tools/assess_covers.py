"""Score every embedded cover for how plain it looks, so the suspect ones can be reviewed.

  python tools/assess_covers.py

A generated placeholder -- a flat background with the title typed on it -- can be
1200x1600 and perfectly sharp, so neither size nor sharpness can see it. What it does
have is a flat background: a large share of the picture in very few colours.

NOTHING IS DECIDED HERE. No threshold is applied and no cover is rejected. The score only
sets the order in which covers are offered for review, because no single number separates
these cleanly: the three placeholders that prompted this work score 55-67% flat while 171
genuine covers score flatter still. The scoring picks what to show; the eye decides.

Pillow is used here and not in the server, which stays stdlib-only.
"""
import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image, ImageFilter, ImageStat
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

from reader import config, db as dbmod, epub, library  # noqa: E402


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def score(blob):
    """-> (w, h, top1, top5, edge).

    top1/top5: share of the picture held by the one / five commonest colours after
    quantising to 5 bits per channel, so the steps of a gradient count together rather
    than reading as thousands of distinct colours.
    """
    im = Image.open(io.BytesIO(blob))
    w, h = im.size
    small = im.convert("RGB").resize((120, 180), Image.Resampling.BILINEAR)
    q = small.point(lambda v: (v >> 3) << 3)
    cols = sorted((c for c, _ in (q.getcolors(120 * 180) or [(120 * 180, 0)])),
                  reverse=True)
    total = 120 * 180
    top1 = cols[0] / total
    top5 = sum(cols[:5]) / total
    edge = ImageStat.Stat(small.convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
    return w, h, top1, top5, edge


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rescore", action="store_true",
                    help="re-measure covers already scored")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        books = [b for b in idx["books"] if b["cover"] == "embedded"]
        print(f"{len(books)} books with an embedded cover")

        done = {r["book_id"]: r["file_hash"]
                for r in db.q("SELECT book_id, file_hash FROM cover_quality")}
        scored = skipped = failed = 0
        for b in books:
            fh = db.one("SELECT file_hash FROM books WHERE id=?", (b["id"],))
            fhash = fh["file_hash"] if fh else ""
            if not a.rescore and done.get(b["id"]) == fhash:
                skipped += 1
                continue
            try:
                c = epub.open_epub(os.path.join(cfg["library"], b["rel"])).cover()
                if not c:
                    continue
                w, h, t1, t5, e = score(c["bytes"])
                db.run("INSERT OR REPLACE INTO cover_quality"
                       "(book_id,file_hash,w,h,top1,top5,edge,checked)"
                       " VALUES(?,?,?,?,?,?,?,datetime('now'))",
                       (b["id"], fhash, w, h, t1, t5, e))
                scored += 1
            except Exception as ex:
                failed += 1
                print(f"  ! {b['title'][:46]}: {type(ex).__name__}: {ex}")
        print(f"scored {scored} · already current {skipped} · failed {failed}")

        rows = db.q("SELECT q.*, b.rel_path FROM cover_quality q "
                    "JOIN books b ON b.id=q.book_id ORDER BY q.top5 DESC")
        print(f"\nflattest 15 (the ones most likely to be a generated placeholder):")
        for r in rows[:15]:
            name = os.path.basename(r["rel_path"])[:52]
            print(f"  top5 {r['top5']:5.1%}  {r['w']:>5}x{r['h']:<5}  {name}")

        sizes = {}
        for r in rows:
            if r["top5"] >= 0.5:
                sizes[f"{r['w']}x{r['h']}"] = sizes.get(f"{r['w']}x{r['h']}", 0) + 1
        print("\nrepeated sizes among the flat ones (one tool made a batch):")
        for d, c in sorted(sizes.items(), key=lambda x: -x[1])[:6]:
            print(f"  {c:>3}  {d}")
        print("\nReview them at http://127.0.0.1:8787/covers -> Suspect")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
