"""Build a binding spec from a folder of epubs: what art each book needs.

  python tools/build_spec.py --out spec.json                 the whole library
  python tools/build_spec.py --out spec.json --only 20        the first 20, for a look
  python tools/build_spec.py --out spec.json --spec mine.json your own settings
  python tools/build_spec.py --out spec.json --library D:\\books

WHAT IT PRODUCES. One JSON file naming every book and the exact pixel size of
each of its six faces, plus the settings it was built from. That is the whole
brief for whoever makes the art, and it is the input the assembly manifest is
later built against. See MAKING-BINDINGS.md.

WHAT DECIDES A SPINE'S WIDTH. The words in the book, counted here out of the
book's own text, through the arithmetic in tools/house_spec.py. Nothing is
looked up and nothing is guessed.

READ-ONLY, AND IT CHECKS. The library is never written to by anything in this
repository, and this refuses to put its output inside the library rather than
trusting itself not to.

SOME BOOKS MUST NOT BE OPENED, and that is the caller's list rather than this
tool's. A library can hold a file that is known to be corrupt, or one large
enough to be worth skipping, or one somebody has simply ruled out -- and a tool
that walks a whole folder opens every file in it unless told otherwise. So
--exclude and --exclude-from take relative paths, every skip is printed and
recorded in the output's `notes`, and a skipped book is never opened at all:
the path is matched before anything reads the file. The first version of this
had no such option, which is a defect worth recording rather than quietly
fixing -- the library it was first run against contains exactly such a book.
"""
import argparse
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import house_spec  # noqa: E402
from reader import config, epub  # noqa: E402

TAGS = re.compile(rb"<[^>]+>")
SPACE = re.compile(rb"\s+")
EMBEDDED = "bookreader/"


def measure(path):
    """-> (characters, words) of the visible text.

    Tags are replaced by a space rather than removed: dropping them joins the
    last word of one block to the first of the next and quietly undercounts.
    """
    e = epub.open_epub(path)
    chars = words = 0
    for name in e.spine:
        raw = e.read(name) or b""
        flat = SPACE.sub(b" ", TAGS.sub(b" ", raw)).strip()
        text = flat.decode("utf-8", "replace")
        chars += len(text)
        words += len(text.split())
    return chars, words


def already_embedded(path):
    """Does this book already carry a binding?

    It matters because the book id is a hash of the FILE, and embedding changes
    the file -- so a spec built after an embed gets different ids from the art
    that is already in place. Measured, not assumed: of 40 books in a library
    that had been embedded, 0 still hashed to the id their faces were filed
    under. Read from the central directory only, so the book is not opened.
    """
    try:
        with zipfile.ZipFile(path) as z:
            return any(n.startswith(EMBEDDED) for n in z.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def inside(child, parent):
    a = os.path.abspath(child)
    b = os.path.abspath(parent)
    return a == b or a.startswith(b + os.sep)


def books_in(lib):
    """Every epub under a folder, in a stable order so two runs agree."""
    out = []
    for base, dirs, files in os.walk(lib):
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(".epub"):
                out.append(os.path.join(base, f))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="where to write the spec")
    ap.add_argument("--library", default=None,
                    help="the folder of epubs; defaults to the configured library")
    ap.add_argument("--spec", default=None,
                    help="a JSON house spec; see tools/house_spec.py --template")
    ap.add_argument("--only", type=int, default=0, help="stop after this many books")
    ap.add_argument("--exclude", action="append", default=[], metavar="REL",
                    help="a path relative to the library that must not be opened; "
                         "repeatable")
    ap.add_argument("--exclude-from", metavar="FILE",
                    help="a text file of such paths, one per line, # for comments")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    cfg, _ = config.load()
    lib = a.library or cfg["library"]
    if not os.path.isdir(lib):
        sys.exit("no such folder: %s" % lib)
    if inside(a.out, lib):
        sys.exit("refusing to write inside the library.\n"
                 "  library: %s\n  out:     %s\n"
                 "The library is read-only to everything here; put the spec "
                 "somewhere else." % (os.path.abspath(lib), os.path.abspath(a.out)))
    try:
        s = house_spec.load(a.spec)
    except (house_spec.SpecError, OSError, ValueError) as ex:
        sys.exit("%s: %s" % (type(ex).__name__, ex))

    # Normalised before anything is opened: an excluded book must be skipped by
    # PATH, never by reading it and then discarding what was read.
    skip = {os.path.normcase(x.strip().replace("/", os.sep))
            for x in a.exclude if x.strip()}
    if a.exclude_from:
        with open(a.exclude_from, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip()
                if line:
                    skip.add(os.path.normcase(line.replace("/", os.sep)))

    paths, left_out = [], []
    for p in books_in(lib):
        rel = os.path.relpath(p, lib)
        if os.path.normcase(rel) in skip:
            left_out.append(rel.replace(os.sep, "/"))
        else:
            paths.append(p)
    if a.only:
        paths = paths[:a.only]
    if not paths:
        sys.exit("no epubs under %s" % lib)

    def say(m):
        if not a.quiet:
            print(m, flush=True)

    say("%d books under %s" % (len(paths), lib))
    say("%s words a page, %s mm a leaf, %s mm of case, %s px per mm"
        % (s["words_per_page"], s["leaf_mm"], s["case_mm"],
           round(house_spec.px_per_mm(s), 4)))

    rows, notes, embedded = [], [], 0
    for rel in left_out:
        notes.append("%s: excluded, not opened" % rel)
    unused = sorted(x for x in skip
                    if x not in {os.path.normcase(r.replace("/", os.sep))
                                 for r in left_out})
    for x in unused:
        notes.append("%s: excluded but not present in the library" % x)
    for n, p in enumerate(paths, 1):
        rel = os.path.relpath(p, lib)
        try:
            chars, words = measure(p)
        except Exception as ex:
            notes.append("%s: could not be read (%s: %s)"
                         % (rel, type(ex).__name__, ex))
            continue
        if already_embedded(p):
            embedded += 1
        he = house_spec.house_edition(s, words)
        he["chars"] = chars
        rows.append({
            "id": epub.quick_hash(p),
            "rel": rel.replace(os.sep, "/"),
            "title": os.path.splitext(os.path.basename(p))[0],
            "house_edition": he,
            "faces": {k: {"w": w, "h": h}
                      for k, (w, h) in house_spec.faces(s, words).items()},
        })
        if n % 100 == 0 or n == len(paths):
            say("  %4d/%d" % (n, len(paths)))

    doc = {
        "format": "bookreader-binding-spec-1",
        "settings": s,
        "constants": house_spec.constants(s),
        "books": rows,
        "notes": notes,
    }
    tmp = a.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(tmp, a.out)

    widths = sorted(b["house_edition"]["spine_px"] for b in rows)
    say("")
    say("%d books written to %s" % (len(rows), a.out))
    if left_out:
        say("%d excluded and never opened: %s"
            % (len(left_out), ", ".join(left_out)))
    if widths:
        say("spines run %d px to %d px, median %d"
            % (widths[0], widths[-1], widths[len(widths) // 2]))
    for m in notes:
        say("  " + m)
    if embedded:
        say("")
        say("WARNING: %d of these books already carry a %s binding. A book id is a "
            "hash of the file, and embedding changed the file, so these ids will "
            "NOT match the art already filed under the earlier ones. Build a spec "
            "from unembedded books, or carry the old ids forward by `rel`."
            % (embedded, EMBEDDED))
    return 0


if __name__ == "__main__":
    sys.exit(main())
