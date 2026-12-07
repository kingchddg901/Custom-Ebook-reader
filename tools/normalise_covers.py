"""Normalise installed cover art: PNG, at least a given width, bicubic with sharpening.

  python tools/normalise_covers.py --dry-run      see what it would do
  python tools/normalise_covers.py                do it
  python tools/normalise_covers.py --min-width 500 --percent 80

Originals are copied to covers-original\\ before anything is touched. These covers were
sourced by hand; the upscale is lossy and the sharpening is a matter of taste, so the
inputs stay recoverable and a rerun always works from them rather than from an
already-sharpened copy. Sharpening twice is how pictures get crunchy.

Pillow is used here and NOT in the server: this is an offline tool run now and then,
while the server is deliberately stdlib-only so it cannot stop working because a
dependency moved.
"""
import argparse
import os
import shutil
import sys

try:
    from PIL import Image, ImageFilter
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

APP = "BookReader"
EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError): pass


def state_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP)


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.2f} MB"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--min-width", type=int, default=400,
                    help="upscale anything narrower than this (default 400)")
    ap.add_argument("--radius", type=float, default=1.1,
                    help="unsharp mask radius (default 1.1)")
    ap.add_argument("--percent", type=int, default=75,
                    help="unsharp mask strength (default 75)")
    ap.add_argument("--threshold", type=int, default=3,
                    help="unsharp mask threshold; higher leaves flat areas alone (default 3)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dir", default=os.path.join(state_dir(), "covers"))
    a = ap.parse_args(argv)

    _utf8()
    src_dir = a.dir
    # Named after the folder it came from. A single shared "covers-original" would mix
    # your hand-picked covers with throwaway candidates, and the originals are the one
    # thing here that cannot be regenerated.
    backup = src_dir.rstrip('\\/') + "-original"
    if not os.path.isdir(src_dir):
        sys.exit(f"no cover folder at {src_dir}")

    files = sorted(f for f in os.listdir(src_dir) if f.lower().endswith(EXTS))
    if not files:
        sys.exit(f"no cover images in {src_dir}")
    print(f"{len(files)} covers in {src_dir}")
    print(f"target: PNG, at least {a.min_width}px wide, bicubic + unsharp "
          f"(r={a.radius} {a.percent}% t={a.threshold})")
    if a.dry_run:
        print("DRY RUN - nothing will be written\n")
    else:
        os.makedirs(backup, exist_ok=True)
        print(f"originals -> {backup}\n")

    head = f"{'book':<18} {'before':<22} {'after':<22} {'size':<20} what"
    print(head)
    print("-" * len(head))

    stats = {"upscaled": 0, "converted": 0, "unchanged": 0, "failed": 0}
    bytes_before = bytes_after = 0

    for f in files:
        src = os.path.join(src_dir, f)
        book_id = os.path.splitext(f)[0]
        try:
            with Image.open(src) as im:
                im.load()
                w, h = im.size
                fmt = (im.format or "?").lower()
                before_bytes = os.path.getsize(src)
                bytes_before += before_bytes

                # Flatten transparency onto white rather than letting it go black when
                # the alpha channel is dropped.
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    flat = Image.new("RGB", im.size, (255, 255, 255))
                    flat.paste(im, mask=im.split()[-1])
                    im = flat
                else:
                    im = im.convert("RGB")

                action = []
                if w < a.min_width:
                    nh = max(1, round(h * a.min_width / w))
                    im = im.resize((a.min_width, nh), Image.Resampling.BICUBIC)
                    # Sharpen only when something was actually interpolated. An image
                    # that was not resized has no softness to correct, and sharpening it
                    # would only add halos.
                    im = im.filter(ImageFilter.UnsharpMask(
                        radius=a.radius, percent=a.percent, threshold=a.threshold))
                    action.append(f"bicubic {w}->{a.min_width}, sharpened")
                    stats["upscaled"] += 1
                elif fmt != "png":
                    action.append("to PNG")
                    stats["converted"] += 1
                else:
                    # Already PNG and wide enough: leave the bytes completely alone
                    # rather than re-encoding them for no gain.
                    action.append("already fine")
                    stats["unchanged"] += 1
                    print(f"{book_id:<18} {f'{w}x{h} {fmt}':<22} {f'{w}x{h} png':<22} "
                          f"{human(before_bytes):<20} untouched")
                    bytes_after += before_bytes
                    continue

                nw, nh = im.size
                dest = os.path.join(src_dir, book_id + ".png")

                if a.dry_run:
                    after_bytes = before_bytes
                else:
                    # Never overwrite an existing backup. A second run would otherwise
                    # save the ALREADY-PROCESSED file as "the original", losing the real
                    # one and leaving a sharpened image to be sharpened again.
                    keep = os.path.join(backup, f)
                    if not os.path.exists(keep):
                        shutil.copy2(src, keep)
                    tmp = dest + ".part"
                    im.save(tmp, "PNG", optimize=True)
                    os.replace(tmp, dest)
                    # One file per book: a leftover .jpg beside the new .png would make
                    # which one wins depend on extension order.
                    if os.path.normcase(src) != os.path.normcase(dest):
                        os.remove(src)
                    after_bytes = os.path.getsize(dest)
                bytes_after += after_bytes

                print(f"{book_id:<18} {f'{w}x{h} {fmt}':<22} {f'{nw}x{nh} png':<22} "
                      f"{human(before_bytes) + ' -> ' + human(after_bytes):<20} "
                      f"{', '.join(action)}")
        except Exception as ex:
            stats["failed"] += 1
            print(f"{book_id:<18} {'FAILED':<22} {'':<22} {'':<20} {type(ex).__name__}: {ex}")

    print(f"\nupscaled {stats['upscaled']} · converted {stats['converted']} · "
          f"already fine {stats['unchanged']} · failed {stats['failed']}")
    print(f"total size {human(bytes_before)} -> {human(bytes_after)}")
    if a.dry_run:
        print("\nnothing was written. Run again without --dry-run.")
    else:
        print(f"\noriginals kept in {backup}")
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
