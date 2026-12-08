"""Install converted books into the library, from a manifest.

    python tools/import_books.py data/import-2026-11-20.json            # dry run
    python tools/import_books.py data/import-2026-11-20.json --write

Those manifests are not in the repository -- they record where each book came
from, which is nobody else's business, so `data/import-*.json` is ignored. Write
your own; the format is below and is the whole of it.

THIS WRITES TO THE LIBRARY, which nothing else in this project does except the cover
embedder. So it is built to be boring:

  * Dry run by default. --write is the only way anything moves.
  * Every source epub is opened and must parse, have a spine and carry real text before
    it is copied. A book that will not open is refused, not installed and fixed later.
  * It refuses to overwrite an existing file. A collision is a mistake in the manifest,
    not something to resolve silently.
  * Renumbering happens before any new file lands, in descending order, so a rename
    never lands on a name still in use.
  * CATALOGUE.csv is rewritten once at the end, from the rows it already had plus the
    new ones, and the row count is checked against the file count afterwards.

The manifest is JSON:

    {"renumber": [{"series": "...", "from": 17, "to": 18}, ...],
     "books": [{"src": "<staged epub>", "series": "...", "order": "17",
                "title": "...", "author": "...", "origin": "converted from pdf"}, ...]}
"""
import argparse
import csv
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, epub  # noqa: E402

FIELDS = ["series", "reading_order", "title", "author", "format_origin",
          "cover_source", "body_text_chars", "file_bytes", "source_library",
          "source_file", "path"]

# cover_source records where a book's cover art came from, which is how the
# catalogue answers "what still needs one":
#   generated  art made for this library (288)
#   supplied   an override added by hand that is NOT generated art (139) --
#              mostly publisher jackets and scans, and one photograph of a model
#              tank standing in for a fan-writing volume
#   original   the cover the file arrived with (572)
#   none       no cover at all; the shelf draws a tile (44)
# So 755 of 1043 books still want generated art.
#
# generated and supplied BOTH mean "this book has a file in the override
# folder". Nothing on disk told them apart -- candidates.install_upload writes
# the blob and records no provenance -- so the 427 overrides were split by eye
# from contact sheets on 2026-11-28. Until that pass, every override counted as
# "generated" and the figure overstated the work done by 139 books. Size is no
# help: a 591x887 override is generated art and a 400x608 one is a publisher
# jacket.
#
# THIS COLUMN IS NO LONGER THE ONLY RECORD. tools/embed_covers.py writes the
# same fact into the book itself as <meta name="bookreader:cover-source">,
# with a bookreader:cover-evidence element beside it saying how it was
# established -- the file's own C2PA signature, a bespoke iTXt key, an
# asserted --cover-source, or "catalogue-by-eye", meaning this column. A book
# tagged from its own bytes is better evidence than this column is, so when
# the two disagree, read the epub. Writing here does NOT update the epubs:
# the tag reaches a book when its cover is next embedded.
#
# Deliberately not "embedded": the generated covers are embedded in the epubs as
# well now, so that word no longer distinguishes anything. And not "publisher",
# which is wrong for the ones that never had a publisher.
#
# A freshly imported book can never be "generated" -- no override exists for it
# yet -- so this derives only original/none here, and the cover review promotes a
# book later. Anything already in the catalogue keeps its value, which is why the
# field has to be in FIELDS: DictWriter uses extrasaction="ignore", so a column
# missing from this list is silently dropped from every row on the next rewrite.
COVER_SOURCES = ("generated", "supplied", "original", "none")


def cover_source_of(path):
    """original if the file carries a cover, none if it does not."""
    try:
        return "original" if epub.open_epub(path).cover() else "none"
    except Exception:
        return "none"


def text_chars(e):
    total = 0
    for n in e.spine:
        try:
            b = e.read(n)
        except Exception:
            continue
        t = re.sub(rb"<[^>]+>", b" ", b)
        total += len(re.sub(rb"\s+", b" ", t).strip())
    return total


def safe_name(s):
    """A filename the library's own parser will read back correctly."""
    return re.sub(r'[<>:"/\\|?*]', "", s).strip()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest")
    ap.add_argument("--write", action="store_true", help="actually move files")
    a = ap.parse_args(argv)

    cfg, _ = config.load()
    lib = cfg["library"]
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)

    cat_path = os.path.join(lib, "CATALOGUE.csv")
    with open(cat_path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    by_path = {r["path"]: r for r in rows}
    print("catalogue has %d rows" % len(rows))

    problems = []

    # ---- 1. verify every source before anything moves ------------------------
    print()
    print("checking sources")
    for b in man["books"]:
        if not os.path.isfile(b["src"]):
            problems.append("missing source: %s" % b["src"])
            continue
        try:
            e = epub.open_epub(b["src"])
        except Exception as ex:
            problems.append("will not open: %s (%s)" % (b["src"], str(ex)[:40]))
            continue
        if not e.spine:
            problems.append("no spine: %s" % b["src"])
            continue
        n = text_chars(e)
        if n < 20000:
            problems.append("almost no text (%d chars): %s" % (n, b["src"]))
            continue
        b["_chars"] = n
        b["_bytes"] = os.path.getsize(b["src"])
        dest_dir = os.path.join(lib, b["series"])
        # An un-numbered book is not a special case to work around: it is the
        # shelf's own omnibus convention, "Title (omnibus) - Author.epub".
        # Prefixing "" produced a leading " - ".
        fname = safe_name(b["title"])
        if b.get("order"):
            fname = "%s - %s" % (b["order"], fname)
        if b.get("author"):
            fname += " - %s" % safe_name(b["author"])
        b["_rel"] = os.path.join(b["series"], fname + ".epub")
        b["_dest"] = os.path.join(dest_dir, fname + ".epub")
        if os.path.exists(b["_dest"]):
            problems.append("destination exists: %s" % b["_rel"])

    # ---- 2. check the renumbering ------------------------------------------
    moves = []
    for r in man.get("renumber", []):
        d = os.path.join(lib, r["series"])
        hits = [f for f in os.listdir(d)
                if f.startswith("%02d - " % r["from"]) and f.endswith(".epub")]
        if len(hits) != 1:
            problems.append("renumber %s %s: matched %d files"
                            % (r["series"], r["from"], len(hits)))
            continue
        old = hits[0]
        new = "%02d - %s" % (r["to"], old.split(" - ", 1)[1])
        moves.append((r["series"], old, new))
        if os.path.exists(os.path.join(d, new)) and new != old:
            # only a problem if the holder is not itself about to move
            if not any(m[1] == new for m in moves):
                problems.append("rename target exists: %s" % new)

    if problems:
        print()
        print("REFUSING - %d problem(s):" % len(problems))
        for p in problems:
            print("   ", p)
        return 1

    # ---- 3. report ----------------------------------------------------------
    print("  all %d sources parse and carry text" % len(man["books"]))
    print()
    print("renames (%d), highest first so none lands on a name in use:" % len(moves))
    for series, old, new in sorted(moves, key=lambda m: m[1], reverse=True):
        print("   %-24s %s" % (series[:24], old[:34] + "  ->  " + new[:34]))
    print()
    print("new books (%d):" % len(man["books"]))
    for b in sorted(man["books"], key=lambda x: x["_rel"]):
        print("   %-62s %8d chars" % (b["_rel"][:62], b["_chars"]))

    if not a.write:
        print()
        print("DRY RUN - nothing was written. Pass --write to do it.")
        return 0

    # ---- 4. do it -----------------------------------------------------------
    print()
    for series, old, new in sorted(moves, key=lambda m: m[1], reverse=True):
        d = os.path.join(lib, series)
        os.rename(os.path.join(d, old), os.path.join(d, new))
        key_old = os.path.join(series, old)
        if key_old in by_path:
            row = by_path.pop(key_old)
            row["path"] = os.path.join(series, new)
            row["reading_order"] = new.split(" - ", 1)[0]
            by_path[row["path"]] = row
    print("renamed %d" % len(moves))

    added = 0
    for b in man["books"]:
        os.makedirs(os.path.dirname(b["_dest"]), exist_ok=True)
        shutil.copy2(b["src"], b["_dest"])
        by_path[b["_rel"]] = {
            "series": b["series"], "reading_order": b["order"],
            "title": b["title"], "author": b.get("author", ""),
            "format_origin": b.get("origin", "converted from pdf"),
            "cover_source": cover_source_of(b["_dest"]),
            "body_text_chars": str(b["_chars"]), "file_bytes": str(b["_bytes"]),
            "source_library": b.get("source_library", "Downloads"),
            "source_file": os.path.basename(b["src"]),
            "path": b["_rel"],
        }
        added += 1
    print("copied in %d" % added)

    out = sorted(by_path.values(), key=lambda r: (r["series"], r["reading_order"]))
    tmp = cat_path + ".tmp"
    # utf-8-SIG, not utf-8: the file is read with utf-8-sig above, and writing
    # it back without the BOM silently strips one that was there. Measured
    # 2026-11-28 -- every earlier import had dropped it, unnoticed because
    # utf-8-sig reads a file with or without one, so nothing ever complained.
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    os.replace(tmp, cat_path)
    print("catalogue rewritten: %d rows" % len(out))

    on_disk = sum(1 for _r, _d, fs in os.walk(lib) for f in fs
                  if f.lower().endswith(".epub"))
    print()
    print("epubs on disk : %d" % on_disk)
    print("catalogue rows: %d" % len(out))
    print("MATCH" if on_disk == len(out) else "MISMATCH - look at this before reading")
    return 0 if on_disk == len(out) else 1


if __name__ == "__main__":
    sys.exit(main())
