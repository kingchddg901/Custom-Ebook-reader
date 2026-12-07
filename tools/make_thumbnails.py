"""Build shelf-sized thumbnails. Without these the shelf is unusable from cold.

  python tools/make_thumbnails.py            build what is missing
  python tools/make_thumbnails.py --rebuild  build everything again

THE PROBLEM THIS SOLVES. The shelf draws 706 covers at 150px wide (104 on a phone), and
was being sent the full-size image for every one -- 400 to 540 KB of lossless PNG each,
about 115 MB in total. Measured from a cold cache: 689 of 706 images were still in flight
after eight seconds. They eventually time out, and the shelf's own error handler then
quietly replaces each one with a drawn tile, so entire series that had cover art appear
to have lost it.

A 320px JPEG is about 25 KB. The whole shelf becomes roughly 18 MB, and nothing times
out. The full-size image is still served for the book detail panel, where it is one
request rather than 706.

Pillow is used here, not in the server: thumbnails are built once, offline, and the
server only ever serves a file that already exists.
"""
import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

from reader import config, covers, db as dbmod, epub, library  # noqa: E402

WIDTH = 320          # 2x the 150px shelf tile, and still over 2x the 104px phone tile
QUALITY = 82


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--width", type=int, default=WIDTH)
    ap.add_argument("--quality", type=int, default=QUALITY)
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    out = os.path.join(cfg["_paths"]["state"], "thumbs")
    os.makedirs(out, exist_ok=True)
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        want = [b for b in idx["books"] if b["cover"] in ("override", "embedded")]
        print(f"{len(want)} books have a cover; thumbnails at {a.width}px -> {out}\n")

        made = skipped = failed = stale = 0
        src_bytes = out_bytes = 0
        for b in want:
            dest = covers.thumb_path(cfg, b["id"])
            full = os.path.join(cfg["library"], b["rel"])
            if os.path.isfile(dest) and not a.rebuild:
                # Freshness, not presence. A thumbnail is a cache keyed only on book id,
                # so replacing a cover used to leave the old thumbnail in place for ever
                # and the shelf went on serving it -- seven replaced Apprentice Adept
                # covers were invisible for that reason, and --rebuild (all 815 of them)
                # was the only cure. covers.fresh_thumb is the same rule the server now
                # applies when it decides whether a thumbnail is fit to serve.
                if covers.fresh_thumb(cfg, b, full):
                    skipped += 1
                    out_bytes += os.path.getsize(dest)
                    continue
                stale += 1
            try:
                blob, _ = covers.read(cfg, db, b, full)
                if not blob:
                    continue
                src_bytes += len(blob)
                im = Image.open(io.BytesIO(blob))
                im.load()
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    flat = Image.new("RGB", im.size, (255, 255, 255))
                    flat.paste(im, mask=im.split()[-1])
                    im = flat
                else:
                    im = im.convert("RGB")
                w, h = im.size
                if w > a.width:
                    im = im.resize((a.width, max(1, round(h * a.width / w))),
                                   Image.Resampling.LANCZOS)
                tmp = dest + ".part"
                im.save(tmp, "JPEG", quality=a.quality, optimize=True, progressive=True)
                os.replace(tmp, dest)
                out_bytes += os.path.getsize(dest)
                made += 1
                if made % 100 == 0:
                    print(f"  {made} built...")
            except Exception as ex:
                failed += 1
                print(f"  ! {b['title'][:46]}: {type(ex).__name__}: {ex}")

        print(f"\nbuilt {made} · already there {skipped} · failed {failed}")
        if stale:
            print(f"{stale} of those replaced a thumbnail of art that had changed")
        if src_bytes:
            print(f"the ones built: {human(src_bytes)} of source -> thumbnails")
        total = sum(os.path.getsize(os.path.join(out, f)) for f in os.listdir(out)
                    if f.endswith(".jpg"))
        print(f"whole shelf now {human(total)} across {len(os.listdir(out))} thumbnails")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
