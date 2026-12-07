"""Install a folder full of cover images, matched to books by filename.

  python tools/install_from_folder.py "D:\\covers"
  python tools/install_from_folder.py <folder> --yes        install without confirming

Save covers from wherever you find them, under any filename that contains the book's
title -- what a browser's "Save image as" offers is usually close enough. This matches
each file to a book, shows you what it worked out, and installs the lot.

Matching is deliberately cautious. A file is only installed when one book clearly wins:
a close title match with no near-rival. Anything ambiguous is listed and skipped rather
than guessed at, because a cover silently attached to the wrong book is worse than a
blank tile -- you would not notice for months.

By default it only considers books that currently show a tile. Pass --any-book to
replace a cover a book already has.
"""
import argparse
import difflib
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import candidates, config, db as dbmod, imgsize, library  # noqa: E402

# Whatever a browser offered to save. The server itself only stores JPEG, PNG, WebP and
# GIF, so anything else is converted on the way in rather than refused -- sites serve
# AVIF now, and "Save image as" hands you the format they sent.
EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp", ".tif", ".tiff")
SERVER_TAKES = ("jpeg", "png", "webp", "gif")
NOISE = re.compile(
    r"\b(cover|front|back|scan|large|small|medium|hi ?res|full|image|img|photo|book|"
    r"ebook|paperback|hardcover|edition|ed|vol|thriftbooks|amazon|goodreads|\d{3,4}x\d{3,4})\b",
    re.I)


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def clean(name, strip_noise=True):
    """A filename reduced to the words that might be a title.

    strip_noise=False keeps words like "book" and "edition". NOISE earns its place on
    files called "wizards-first-rule-cover-large", but four books here are titled
    Sandry's Book, Tris's Book, Daja's Book and Briar's Book, and stripping the word
    left "02 triss" to match "Tris's Book" -- refused at 0.56, correctly. The caller
    scores both ways and keeps the better, so a legitimate title word is no longer
    deleted on suspicion.
    """
    stem = os.path.splitext(name)[0]
    stem = re.sub(r"[_\-+.]+", " ", stem)
    if strip_noise:
        stem = NOISE.sub(" ", stem)
    # Apostrophes are DROPPED, not turned into spaces, and the same is done to the
    # title below: a file saved as "hells-foundations-quiver" must still match
    # "Hell's Foundations Quiver".
    stem = stem.replace("'", "").replace(chr(8217), "")
    stem = re.sub(r"[^A-Za-z0-9 ]+", " ", stem)
    return re.sub(r"\s+", " ", stem).strip().lower()


def norm(s):
    s = (s or "").lower().replace("'", "").replace(chr(8217), "")
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def series_hint(folder, books):
    """-> the shelf series this folder is named after, or None.

    Covers arrive sorted one folder per series, which is information the title match
    throws away. Only an unambiguous hit counts: the folder name, with separators
    flattened, has to appear inside exactly one series name, or contain it.
    """
    f = re.sub(r"[^a-z0-9 ]+", " ", folder.lower())
    f = re.sub(r"\s+", " ", f).strip()
    if len(f) < 4:
        return None
    hits = set()
    for b in books:
        ser = b.get("series") or ""
        n = re.sub(r"[^a-z0-9 ]+", " ", ser.lower())
        n = re.sub(r"\s+", " ", n).strip()
        if n and (f in n or n in f):
            hits.add(ser)
    return hits.pop() if len(hits) == 1 else None


def match(stem, books):
    """-> (book, score, runner_up_score). The runner-up matters: a clear win is the
    only thing worth acting on."""
    file_nums = set(re.findall(r"[0-9]+", stem))
    scored = []
    for b in books:
        t = norm(b["title"])
        r = difflib.SequenceMatcher(None, stem, t).ratio()
        if t and t in stem:
            r = max(r, 0.92)          # the filename contains the whole title
        # Numbers in a title IDENTIFY it; they are not another word to blur over.
        # "Vol 1 Num 3" and "Vol 1 Num 4" differ by one character, so a similarity
        # score puts them within 0.04 of each other and no margin can separate them.
        # Only compared when BOTH sides carry numbers: a file named "apoca lips
        # xanth 47" must still match a title that has no number at all.
        title_nums = set(re.findall(r"[0-9]+", t))
        if file_nums and title_nums and file_nums != title_nums:
            r *= 0.4
        scored.append((r, b))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return None, 0, 0
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0
    return best[1], best[0], second


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--yes", action="store_true", help="install without confirming")
    ap.add_argument("--any-book", action="store_true",
                    help="also match books that already have a cover")
    ap.add_argument("--min-score", type=float, default=0.62)
    ap.add_argument("--margin", type=float, default=0.08,
                    help="how far ahead the winner must be (default 0.08)")
    a = ap.parse_args(argv)
    _utf8()

    if not os.path.isdir(a.folder):
        sys.exit(f"no such folder: {a.folder}")
    files = sorted(f for f in os.listdir(a.folder) if f.lower().endswith(EXTS))
    if not files:
        sys.exit(f"no images in {a.folder}")

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        pool = idx["books"] if a.any_book else [b for b in idx["books"] if b["cover"] == "tile"]
        hint = series_hint(os.path.basename(os.path.normpath(a.folder)),
                           idx["books"])
        if hint:
            print("folder reads as the series %r; it will only be used to "
                  "break an otherwise-refused tie" % hint)
        print(f"{len(files)} images, matching against {len(pool)} "
              f"{'books' if a.any_book else 'books without a cover'}\n")

        plan, skipped = [], []
        for f in files:
            # Score the name both with and without noise-stripping, and keep the
            # better. See clean(): stripping "book" made Tris's Book unmatchable.
            best = None
            for st in (clean(f), clean(f, strip_noise=False)):
                cand = match(st, pool)
                if best is None or cand[1] > best[1][1]:
                    best = (st, cand)
            stem, (b, score, second) = best
            # The folder is named after a series: let that break a tie the titles
            # cannot. Dragon's Blood vs Dragonsblood scored 0.92 to 0.86 and was
            # refused, with the answer sitting in the folder name all along.
            rescued = False
            if (b and hint and b.get("series") == hint
                    and score >= a.min_score and (score - second) < a.margin):
                runner = next((x for x in sorted(
                    ((match(stem, [o])[1], o) for o in pool if o is not b),
                    key=lambda t: -t[0])), None)
                if runner and (runner[1].get("series") or "") != hint:
                    rescued = True
            if not b or score < a.min_score or ((score - second) < a.margin
                                                and not rescued):
                skipped.append((f, stem, b, score, second))
                continue
            plan.append((f, b, score))

        if plan:
            print(f"{'file':<36} {'book it matches':<40} {'series':<26} score")
            print("-" * 112)
            for f, b, s in plan:
                print(f"{f[:36]:<36} {b['title'][:40]:<40} {b['series'][:26]:<26} {s:.2f}")
        if skipped:
            print(f"\nSKIPPED {len(skipped)} \u2014 no clear winner, so not guessed at:")
            for f, stem, b, s, s2 in skipped:
                near = f"closest {b['title'][:30]!r} {s:.2f}, runner-up {s2:.2f}" if b else "nothing close"
                print(f"  {f[:40]:<40} read as {stem[:26]!r:<28} {near}")

        if not plan:
            print("\nnothing to install.")
            return 0
        if not a.yes:
            print(f"\n{len(plan)} would be installed. Re-run with --yes to do it.")
            return 0

        ok = fail = 0
        for f, b, s in plan:
            with open(os.path.join(a.folder, f), "rb") as fh:
                blob = fh.read()
            if imgsize.dims(blob)[2] not in SERVER_TAKES:
                try:
                    from PIL import Image
                    im = Image.open(io.BytesIO(blob))
                    im.load()
                    if im.mode in ("RGBA", "LA", "P"):
                        im = im.convert("RGBA")
                        flat = Image.new("RGB", im.size, (255, 255, 255))
                        flat.paste(im, mask=im.split()[-1])
                        im = flat
                    else:
                        im = im.convert("RGB")
                    buf = io.BytesIO()
                    im.save(buf, "PNG", optimize=True)
                    blob = buf.getvalue()
                    print(f"  converted {f} to PNG ({im.size[0]}x{im.size[1]})")
                except Exception as ex:
                    print(f"  FAILED    {f}: cannot read that format ({ex})")
                    fail += 1
                    continue
            good, info = candidates.install_upload(cfg, b["id"], blob)
            if good:
                ok += 1
                w, h = info["w"], info["h"]
                note = f"  ({info['note']})" if info.get("note") else ""
                print(f"  installed {b['title'][:40]:<40} {w}x{h}{note}")
            else:
                fail += 1
                print(f"  FAILED    {b['title'][:40]:<40} {info}")
        print(f"\ninstalled {ok}, failed {fail}")
        print("Next: tools/normalise_covers.py to bring them to PNG at 400px,")
        print("then tools/make_thumbnails.py, which is what the shelf actually serves.")
        print("Until the thumbnails are rebuilt the full-size art is sent instead:")
        print("correct, but heavier -- the shelf never shows the cover you replaced.")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
