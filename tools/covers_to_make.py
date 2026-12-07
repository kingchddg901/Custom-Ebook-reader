"""Write the covers-to-make list the art handoff reads, derived rather than typed.

  python tools/covers_to_make.py                 what would change, nothing written
  python tools/covers_to_make.py --write         replace the file
  python tools/covers_to_make.py --out other.md  somewhere else

WHAT THIS EXISTS TO CATCH. The list used to be typed by hand from a snapshot of the
catalogue, and its first line is a COUNT of books and shelves. A count goes stale the
moment art lands, and nothing says so: a list claiming 76 books reads exactly like a
correct one. Measured on 2026-12-04, the file on disk claimed 76 books across 23 shelves
nineteen hours after it was written, when the true answer was 59 across 20 -- four whole
shelves had been finished in between, and three of its five placeholder tiles were gone.
Appending a newly imported shelf by hand would have left every one of those books on the
list as work still to do.

So the body is derived from the library on every run. The header count cannot disagree
with the rows beneath it, because it is len() of them.

THE INSTRUMENT IS THE SAME ONE THE SHELF USES. `cover` comes out of `library.scan`, so
"tile" in this file means a tile is on screen right now -- not that a cover looks small
to this tool. That matters for one case nothing else sees: a generated cover you have
marked as not the real artwork resolves to a tile while `CATALOGUE.csv` still records it
as `generated`, and such a book belongs on the list.

NOTHING IS TAKEN OFF THE LIST ON THE STRENGTH OF A COLUMN. `cover_source` is a column;
art is a file. Every book this run would DROP relative to the file on disk is named from
the set difference and resolved through `covers.override_path`, and a drop with no
override file behind it stops the run. Naming the drops from the set difference rather
than from what you expect to have changed is the point: a first pass at this check by
hand examined three titles that had never left the list.

Star Wars is held back. Its books are a separate job with their own frame spec, and at
268 they would swamp everything else.
"""
import argparse
import collections
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, covers, db as dbmod, imgsize, library  # noqa: E402

# Where the cover agent reads it from. Outside the repository and outside the library:
# this tool writes one markdown file and touches nothing else.
OUT = os.path.join(os.path.expanduser("~"), "Downloads", "Genned Covers",
                   "COVERS-TO-MAKE.md")

# The two cover verdicts that mean "no art has been made for this book yet". `override`
# is the third, and is the only one that means art exists -- it resolves to a file in the
# covers directory, which is what makes it safe to leave a book out.
WANTED = ("embedded", "tile")

# Held back from the list, not from the library.
EXCLUDE = "Star Wars"


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def select(books, exclude=EXCLUDE):
    """-> the books still showing the cover their file arrived with, Star Wars aside.

    Sorted the way the file reads: shelf, then reading order, with standalones last
    inside their shelf because an empty order sorts after "01".."99" by the "~".
    """
    want = [b for b in books
            if b.get("cover") in WANTED
            and not (exclude and b["series"].startswith(exclude))]
    return sorted(want, key=lambda b: (b["series"], b["order"] or "~", b["title"]))


def cross_read(books, cat):
    """-> [problem, ...]. Does the index agree with the catalogue, book by book?

    Two records of the same fact, so either can be quoted only while they agree. Checked
    per book rather than as a tally: two tallies can match while two books disagree in
    opposite directions, and that is exactly the case where a book with no art is quietly
    left off the list.

    A disagreement is reported, never resolved. Which record is right is not something
    this tool can know.

    BOTH values that mean an override, and both directions. The first version of this
    compared against `generated` alone, which was true of all 1067 overrides the day
    it was written and had a hole in it: `supplied` means art exists just as much, so
    a supplied cover that had gone missing was invisible.

    The same rule is already enforced elsewhere, by
    `CatalogueColumns.test_a_row_claiming_an_override_names_a_book_that_has_one`, and
    that is the reason this is an equivalence rather than the one-way implication it
    briefly became. An hour after `rescue_small_covers` upscaled The Outsiders' own
    cover into an override, this check called it a disagreement; relaxing it looked
    reasonable and would have left two checks in the repository disagreeing about the
    same invariant. The column's answer is what the shelf is drawing FROM, not where
    the artwork originated -- so a rescued cover is `supplied`, and the right fix was
    the row.
    """
    problems = []
    MADE = ("generated", "supplied")
    for b in books:
        key = os.path.normcase((b.get("rel") or "").replace("/", "\\"))
        row = cat.get(key)
        if row is None:
            problems.append("%s: on the shelf, no catalogue row" % b["rel"])
            continue
        src = (row.get("cover_source") or "").strip()
        if (src in MADE) != (b.get("cover") == "override"):
            problems.append(
                "%s: catalogue says cover_source=%r, the shelf is drawing %r"
                % (b["rel"], src, b.get("cover")))
    seen = {os.path.normcase((b.get("rel") or "").replace("/", "\\")) for b in books}
    for key, row in cat.items():
        if key not in seen:
            problems.append("%s: catalogue row with no book on the shelf"
                            % row.get("path"))
    return problems


def named_in(md):
    """-> {(shelf, title)} read out of the markdown's own tables.

    Parsed back rather than remembered, so "what changed" is measured against the file
    that is actually on disk and not against what the last run meant to write.
    """
    out, shelf = set(), None
    for line in md.split("\n"):
        m = re.match(r"^### (.+)$", line)
        if m:
            shelf = m.group(1)
            continue
        m = re.match(r"^\| (?:\d+|&ndash;) \| ([^|]+?) \|", line)
        if m and shelf:
            out.add((shelf, m.group(1).strip()))
    return out


def size(b):
    """The size column. A tile says so, because that is the one a reader notices."""
    if b.get("cover") == "tile":
        return "tile (%dx%d)" % (b["cover_w"], b["cover_h"])
    return "%dx%d" % (b["cover_w"], b["cover_h"])


def render(chosen, min_cover_width, excluded=0):
    """-> the whole markdown document, ending in one newline.

    Every number in the prose is computed from `chosen`. There is deliberately no way to
    state a count here by hand.
    """
    byshelf = collections.OrderedDict()
    for b in chosen:
        byshelf.setdefault(b["series"], []).append(b)
    tiles = [b for b in chosen if b.get("cover") == "tile"]

    L = ["# Covers to make", ""]
    L.append("%d books across %d shelves. **%s is excluded** -- its %d books are a "
             "separate job with their own frame spec."
             % (len(chosen), len(byshelf), EXCLUDE, excluded))
    L.append("")
    L.append("Every book here is still showing the cover its file arrived with, or a "
             "plain tile where that cover was too small to use. `Tile` in the size "
             "column means the shelf is drawing a placeholder right now, so those are "
             "the ones a reader notices first.")
    L.append("")
    L.append("## Drawing a placeholder today (%d)" % len(tiles))
    L.append("")
    for b in tiles:
        L.append("- **%s** &mdash; %s *(%s)* &middot; current cover %dx%d, below the "
                 "%dpx floor"
                 % (b["title"], b["author"], b["series"], b["cover_w"], b["cover_h"],
                    min_cover_width))
    L.append("")
    L.append("## By shelf")
    for series, bs in byshelf.items():
        L.append("")
        L.append("### %s" % series)
        L.append("")
        L.append("*%d book%s &middot; %s*"
                 % (len(bs), "" if len(bs) == 1 else "s", bs[0].get("genre") or "?"))
        L.append("")
        L.append("| # | Title | Author | Current cover |")
        L.append("| ---: | --- | --- | --- |")
        for b in bs:
            L.append("| %s | %s | %s | %s |"
                     % (b["order"] or "&ndash;", b["title"], b["author"], size(b)))
    return "\n".join(L) + "\n"


def drops_without_art(cfg, dropped, books):
    """-> [(shelf, title, why), ...] for books leaving the list with no art behind them.

    The check that makes a drop safe. `override_path` returns a path only when the file
    is there, and the bytes are read back through `imgsize` so a truncated or empty
    placeholder cannot pass as a cover.
    """
    bad = []
    for shelf, title in sorted(dropped):
        b = next((x for x in books
                  if x["series"] == shelf and x["title"] == title), None)
        if b is None:
            bad.append((shelf, title, "no such book on the shelf"))
            continue
        ov = covers.override_path(cfg, b["id"])
        if not ov:
            bad.append((shelf, title, "no override file (cover=%r)" % b.get("cover")))
            continue
        with io.open(ov, "rb") as fh:
            w, h, _fmt = imgsize.dims(fh.read(65536))
        if not w or not h:
            bad.append((shelf, title, "override file has no readable size"))
    return bad


def main(argv=None):
    _utf8()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=OUT, help="where to write it (default: %s)" % OUT)
    ap.add_argument("--write", action="store_true",
                    help="replace the file; without this nothing is written")
    ap.add_argument("--force", action="store_true",
                    help="write even when a dropped book has no art behind it")
    args = ap.parse_args(argv)

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    books = idx["books"]
    cat, err = library.load_catalogue(cfg["library"])
    if err:
        sys.exit(err)

    problems = cross_read(books, cat)
    if problems:
        print("the shelf and the catalogue disagree, so neither can be quoted:")
        for p in problems[:20]:
            print("   %s" % p)
        if len(problems) > 20:
            print("   ... and %d more" % (len(problems) - 20))
        sys.exit(1)
    print("%d books; the shelf and the catalogue agree on every one" % len(books))

    chosen = select(books)
    excluded = len([b for b in books if b["series"].startswith(EXCLUDE)])
    new = render(chosen, cfg.get("min_cover_width", 300), excluded)
    print("selected %d books across %d shelves (%s held back: %d books)"
          % (len(chosen), len({b["series"] for b in chosen}), EXCLUDE, excluded))

    old = ""
    if os.path.isfile(args.out):
        with io.open(args.out, encoding="utf-8") as fh:
            old = fh.read()
    was, now = named_in(old), named_in(new)
    gone, added = was - now, now - was
    print("the file names %d books; it would name %d" % (len(was), len(now)))
    # Said plainly, because "no books moved" and "the file is already right" are
    # different claims: the prose, the tile section and the genre lines all live
    # outside the tables that named_in() reads.
    print("the file on disk is already byte-identical: %s" % (old == new))

    if gone:
        print("")
        print("done since the file was written -- would drop %d:" % len(gone))
        for s, n in sorted(collections.Counter(s for s, _t in gone).items()):
            whole = s not in {x for x, _ in now}
            print("   %-36s %2d  %s"
                  % (s, n, "whole shelf finished" if whole else "part of the shelf"))
        bad = drops_without_art(cfg, gone, books)
        if bad:
            print("")
            print("%d of them have NO art behind them:" % len(bad))
            for s, t, why in bad:
                print("   %-30s %-40s %s" % (s[:30], t[:40], why))
            if not args.force:
                sys.exit("refusing to drop a book with no art; --force overrides")
        else:
            print("   every one is backed by an override file on disk")
    if added:
        print("")
        print("new on the list -- would add %d:" % len(added))
        for s, n in sorted(collections.Counter(s for s, _t in added).items()):
            print("   %-36s %2d" % (s, n))

    if not args.write:
        print("")
        print("dry run; pass --write to replace %s" % args.out)
        return 0

    tmp = args.out + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(new)
    os.replace(tmp, args.out)
    with io.open(args.out, encoding="utf-8") as fh:
        back = fh.read()
    print("")
    print("wrote %s" % args.out)
    print("   %d bytes, reads back identical: %s"
          % (len(back.encode("utf-8")), back == new))
    return 0 if back == new else 1


if __name__ == "__main__":
    sys.exit(main())
