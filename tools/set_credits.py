"""Make a named book's dc:creator agree with the catalogue's author column.

  python tools/set_credits.py --path "Shelf\\01 - Title - Author.epub"
  python tools/set_credits.py --path "..." --path "..." --write

WHY: the reader takes a book's author from its own dc:creator first and only
falls back to the catalogue (reader/library.py). So correcting CATALOGUE.csv
fixes the record the catalogue is, and changes nothing you see on the shelf.
This writes the corrected credit into the book.

WHY IT WILL NOT RUN OVER THE WHOLE LIBRARY, and must not be made to. Measured
2026-11-28 over the 1042 books that are read: 995 already agree byte-for-byte,
17 name the same people with a different separator, order or middle initial, and
30 name genuinely DIFFERENT people. (Comparing normalised strings instead of
name sets put that last figure at 44: a comma against an ampersand read as a
disagreement, as did a reordering and a dropped middle initial.)

In many of those 30 the CATALOGUE is the better record, in others the EPUB is,
and in several neither is clearly right:

    The Danish Scheme     epub "Eric Flint"        catalogue "Herb Sakalaucks"
    Legends II            epub lists all twelve    catalogue "edited by Robert
                          contributors             Silverberg"
    Baen Free Stories     epub "Baen Books"        catalogue "various"

A blanket sync would rewrite real books on the strength of formatting, or
propagate whichever record happened to be wrong. So this tool acts ONLY on paths
named on the command line, and prints what it would do unless --write is passed.
There is deliberately no --all.

THIS WRITES TO THE LIBRARY. It replaces the dc:creator elements in the package
document and nothing else:

  * The verified rewrite machinery is embed_covers', not a second copy of it:
    the archive tests clean, mimetype stays first and stored, the OPF still
    parses at the same path, the spine is the same length, and every content
    document is BYTE-IDENTICAL. A file failing any check is discarded.
  * On top of those, the new names must be present in the rewritten OPF and the
    removed ones absent, so a change that did not take cannot pass quietly.
  * opf:role="aut" is kept. opf:file-as is derived only for something shaped
    like a personal name, and omitted otherwise -- "edited by Eric Flint and Guy
    Gordon" has no sensible sort form and inventing one is worse than none.
  * Filenames are NOT touched, although they embed the author: the reader's book
    id and its cover override are keyed on the relative path, so renaming a file
    orphans its cover and loses its reading position.

Back the books up first. This rewrites real files.
"""
import argparse
import csv
import io
import os
import re
import shutil
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, epub  # noqa: E402

# The verified rewrite lives in embed_covers; this imports it rather than
# keeping a second copy that can drift. The cost is that embed_covers needs
# Pillow at import, which this tool does not otherwise need.
from tools.embed_covers import content_bytes, rewrite, verify  # noqa: E402

BACKUP_ROOT = os.path.join(os.path.expanduser("~"), "Downloads",
                           "Genned Covers", "_library-backups")

CONNECTORS = ("and", "by", "edited", "with", "editor", "editors", "various")


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def file_as(name):
    """"Surname, Forenames" for a personal name, or "" when it is not one.

    Returns "" for anything carrying a connector word, so phrases like
    "edited by Eric Flint" -- the real value in one of these books -- get no
    opf:file-as rather than "Flint, edited by Eric", which is what that book
    already had.

    KNOWN LIMIT: a collective credit of two plain words is indistinguishable
    from a personal name, so "Baen Books" yields "Books, Baen". Two books here
    carry it. Nothing guesses: this tool only ever runs on paths named on the
    command line, so that case cannot be reached by accident.
    """
    parts = name.split()
    if not 2 <= len(parts) <= 4:
        return ""
    if any(p.lower().strip(".,") in CONNECTORS for p in parts):
        return ""
    if not all(re.fullmatch(r"[A-Za-z][A-Za-z'\-.]*", p) for p in parts):
        return ""
    return "%s, %s" % (parts[-1], " ".join(parts[:-1]))


def esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


CREATOR = re.compile(
    r"(?is)<(?:\w+:)?creator\b[^>]*>.*?</(?:\w+:)?creator>"
    r"|<(?:\w+:)?creator\b[^>]*/>")


def set_creators(opf, names):
    """Replace every dc:creator with one element per name, in order.

    The first existing element's position and indentation are reused, so the
    package document keeps its shape instead of growing a block at the end.
    """
    ms = list(CREATOR.finditer(opf))
    assert ms, "the package document declares no dc:creator"
    # the prefix this file uses: dc:creator, or creator in a default namespace
    tag = re.match(r"(?is)<((?:\w+:)?creator)", ms[0].group(0)).group(1)
    line_start = opf.rfind("\n", 0, ms[0].start()) + 1
    indent = opf[line_start:ms[0].start()]
    if indent.strip():
        indent = ""
    # Mirror the attribute style this file already uses, rather than imposing
    # one. Measured 2026-11-28 across the Dreamland shelf, three conventions are
    # in use and writing opf: unconditionally is invalid in two of them:
    #
    #   <dc:creator opf:role="aut" opf:file-as="Brown, Dale">   prefix bound on
    #                                                           <metadata>
    #   <dc:creator role="aut" file-as="Dale, Brown,">          no opf: binding
    #                                                           anywhere
    #   <dc:creator>Dale Brown</dc:creator>                     no attributes;
    #                                                           this file binds
    #                                                           opf: only on its
    #                                                           dc:date elements
    #
    # The last two gave "ParseError: unbound prefix" and verify() discarded the
    # rewrite, which is the right outcome but no reason to produce it.
    first = ms[0].group(0)
    if re.search(r"opf:(?:role|file-as)=", first):
        style = "opf:"
    elif re.search(r"(?<![-:\w])(?:role|file-as)=", first):
        style = ""
    else:
        style = None                   # the file gives its creators no attributes
    built = []
    for n in names:
        fa = file_as(n) if style is not None else ""
        attrs = ""
        if style is not None:
            attrs = ' %srole="aut"' % style
            if fa:
                attrs += ' %sfile-as="%s"' % (style, esc(fa))
        built.append("<%s%s>%s</%s>" % (tag, attrs, esc(n), tag))
    block = ("\n" + indent).join(built)

    # Remove the trailing elements FIRST, back to front, then substitute the
    # first one. Every removal is after ms[0], so ms[0]'s offsets stay valid
    # and nothing has to be shifted by hand -- an arithmetic correction on
    # offsets into a string that has already been mutated is how this goes
    # wrong silently.
    out = opf
    for m in reversed(ms[1:]):
        start = m.start()
        while start > 0 and out[start - 1] in " \t":
            start -= 1
        if start > 0 and out[start - 1] == "\n":
            start -= 1
        out = out[:start] + out[m.end():]
    return out[:ms[0].start()] + block + out[ms[0].end():]


def creators_of(opf):
    got = []
    for m in CREATOR.finditer(opf):
        t = re.sub(r"(?is)<[^>]+>", "", m.group(0))
        t = (t.replace("&amp;", "&").replace("&lt;", "<")
             .replace("&gt;", ">").replace("&quot;", '"').strip())
        if t:
            got.append(t)
    return got


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", action="append", default=[], required=True,
                    help="library-relative path of ONE book; repeat for more")
    ap.add_argument("--write", action="store_true",
                    help="actually rewrite the books; without it, report only")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    lib = cfg["library"]
    cat = {}
    with io.open(os.path.join(lib, "CATALOGUE.csv"),
                 encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            cat[os.path.normcase(row["path"])] = row

    jobs, problems = [], []
    for rel in a.path:
        rel = rel.replace("/", os.sep)
        row = cat.get(os.path.normcase(rel))
        full = os.path.join(lib, rel)
        if row is None:
            problems.append("%s -> no catalogue row" % rel)
            continue
        if not os.path.isfile(full):
            problems.append("%s -> not on disk" % rel)
            continue
        want = [x.strip() for x in (row["author"] or "").split("&") if x.strip()]
        if not want:
            problems.append("%s -> the catalogue gives no author" % rel)
            continue
        e = epub.open_epub(full)
        with zipfile.ZipFile(full) as z:
            opf = z.read(e.opf_path).decode("utf-8", "replace")
        have = creators_of(opf)
        if have == want:
            print("%s\n   already %r; nothing to do" % (rel, have))
            continue
        jobs.append((rel, full, e, opf, have, want))

    if problems:
        print("STOPPING, nothing written:")
        for p in problems:
            print("   %s" % p)
        return 1
    if not jobs:
        print("Every named book already agrees with the catalogue.")
        return 0

    print("%d book(s) to change\n" % len(jobs))
    for rel, _, _, _, have, want in jobs:
        print("   %s" % rel)
        print("      epub      %r" % have)
        print("   -> catalogue %r" % want)
        for n in want:
            fa = file_as(n)
            print("         %-34s file-as %s"
                  % (n, ('"%s"' % fa) if fa else "(omitted, not a personal name)"))
    if not a.write:
        print("\nREPORT ONLY - no book was written to. Re-run with --write.")
        return 0

    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    bdir = os.path.join(BACKUP_ROOT, "credits-epub-" + stamp)
    os.makedirs(bdir, exist_ok=True)
    print("")
    done = failed = 0
    for rel, full, e, opf, have, want in jobs:
        shutil.copy2(full, os.path.join(bdir, os.path.basename(full)))
        new_opf = set_creators(opf, want)
        want_total, want_spine, want_opf = content_bytes(full)
        tmp = full + ".credits"
        # The package document IS the one file being replaced, so it goes in as
        # rewrite's target. Passing it as BOTH target_name and opf_name would
        # write the OLD bytes: rewrite checks target_name first and its branch
        # wins, so opf_bytes would never be reached.
        rewrite(full, tmp, e.opf_path, new_opf.encode("utf-8"))
        probs = verify(tmp, want_total, want_spine, want_opf, e.opf_path)
        with zipfile.ZipFile(tmp) as z:
            got = creators_of(z.read(e.opf_path).decode("utf-8", "replace"))
        if got != want:
            probs.append("the new credit did not take: %r" % (got,))
        for gone in [h for h in have if h not in want]:
            if gone in got:
                probs.append("%r is still declared" % gone)
        if probs:
            os.remove(tmp)
            failed += 1
            print("REJECTED %s\n   %s" % (rel, probs[0]))
            continue
        os.replace(tmp, full)
        done += 1
        print("%-64s %r" % (rel[-64:], got))

    print("\nrewrote %d - failed %d" % (done, failed))
    print("originals in %s" % bdir)
    print("Run a rescan so the shelf picks the new credit up.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
