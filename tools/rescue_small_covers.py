"""Rescue books whose cover is the real artwork, merely too small to use.

  python tools/rescue_small_covers.py --dry-run
  python tools/rescue_small_covers.py

Some books show a drawn tile not because their cover is wrong but because it is 160px
wide. That picture is the right picture. Upscaling it bicubically and sharpening it gives
a usable cover with nothing to source and no risk of fetching the wrong edition.

It deliberately SKIPS any book whose cover you marked as not the real artwork. Those are
generated placeholders -- a flat background with the title typed on it -- and a bigger,
sharper placeholder is still a placeholder.

The result is installed as an override, so the library itself is never touched and you
can remove any of them from the cover review page.
"""
import argparse
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image, ImageFilter
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

from reader import candidates, config, db as dbmod, epub, library  # noqa: E402


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-width", type=int, default=400)
    ap.add_argument("--floor", type=int, default=140,
                    help="below this the source is too small to rescue (default 140)")
    ap.add_argument("--radius", type=float, default=1.1)
    ap.add_argument("--percent", type=int, default=75)
    ap.add_argument("--threshold", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        bad = {r["book_id"] for r in
               db.q("SELECT book_id FROM cover_verdict WHERE verdict='bad'")}
        tiles = [b for b in idx["books"] if b["cover"] == "tile"]
        print(f"{len(tiles)} books are showing a tile")
        print(f"  of those, {sum(1 for b in tiles if b['id'] in bad)} you marked as not "
              f"the real artwork — skipping, a sharper placeholder is still a placeholder")

        work = []
        for b in tiles:
            if b["id"] in bad:
                continue
            try:
                c = epub.open_epub(os.path.join(cfg["library"], b["rel"])).cover()
            except Exception:
                c = None
            if not c or not c["w"]:
                continue
            if c["w"] >= a.min_width or c["w"] < a.floor:
                continue
            work.append((b, c))
        print(f"  rescuable (a real cover between {a.floor} and {a.min_width}px): {len(work)}")
        if not work:
            print("\nnothing to do.")
            return 0

        if a.dry_run:
            print("\nDRY RUN — nothing will be written\n")
        head = f"{'title':<44} {'from':<12} {'to':<12} size"
        print("\n" + head)
        print("-" * len(head))

        done = failed = 0
        for b, c in work:
            try:
                im = Image.open(io.BytesIO(c["bytes"]))
                im.load()
                w, h = im.size
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    flat = Image.new("RGB", im.size, (255, 255, 255))
                    flat.paste(im, mask=im.split()[-1])
                    im = flat
                else:
                    im = im.convert("RGB")
                nh = max(1, round(h * a.min_width / w))
                im = im.resize((a.min_width, nh), Image.Resampling.BICUBIC)
                im = im.filter(ImageFilter.UnsharpMask(
                    radius=a.radius, percent=a.percent, threshold=a.threshold))
                buf = io.BytesIO()
                im.save(buf, "PNG", optimize=True)
                blob = buf.getvalue()
                if not a.dry_run:
                    ok, info = candidates.install_upload(cfg, b["id"], blob)
                    if not ok:
                        raise RuntimeError(info)
                done += 1
                print(f"{b['title'][:44]:<44} {f'{w}x{h}':<12} "
                      f"{f'{a.min_width}x{nh}':<12} {len(blob)//1024} KB")
            except Exception as ex:
                failed += 1
                print(f"{b['title'][:44]:<44} FAILED  {type(ex).__name__}: {ex}")

        print(f"\nrescued {done} · failed {failed}")
        if a.dry_run:
            print("nothing was written. Run again without --dry-run.")
        else:
            print("installed as overrides; the library itself is untouched.")
            print("Remove any you dislike at http://127.0.0.1:8787/covers → Settled")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
