"""Find books you already have, by what is in them rather than what they are called.

  python tools/find_duplicates.py --candidates D:/converted      is any of this new?
  python tools/find_duplicates.py --self                         does the library repeat itself?
  python tools/find_duplicates.py --candidates D:/x --json out.json

WHY NOT COMPARE TITLES. Because it is wrong in both directions, and knowably so.

  A title that MATCHES does not mean the books match. A file can carry the right
  title, the right author and a correct catalogue row and hold a different
  novel; that has happened in this library.

  A title that does NOT match does not mean the book is new. Omnibuses are the
  expensive case: run against 102 converted Baen books, a title comparison
  called ten omnibuses "new" and one a duplicate of a single novel when it held
  two. Importing on that answer would have put a second copy of 27 novels on
  the shelf, each buried inside a collection, to be discovered one confusing
  shelf at a time.

CONTAINMENT, NOT SIMILARITY. The two numbers answer different questions:

    C-in-L   |C and L| / |C|    the candidate is inside a book you have
    L-in-C   |C and L| / |L|    a book you have is inside the candidate

The second is what finds an omnibus. Three novels bound together score LOW on
any similarity measure -- the collection is three times the length, so most of
it is not any one novel -- while each component scores near 1.0 on L-in-C.
Similarity would miss precisely the case worth catching, which is why this
reports both and decides on the pair.

HOW IT COMPARES. Word-level 8-shingles, hashed, keeping every hash where
h % rate == 0. That is a uniform random sample at a fixed RATE rather than a
fixed count, which is what makes containment estimable at all: with a fixed
count, a long book and a short one are sampled at different densities and the
ratio means nothing. Shingles rather than a hash of the whole text because a
reconverted or reflowed copy of a novel shares nearly all of its eight-word
runs while sharing none of its bytes.

READ-ONLY, and it checks. The library is never written to; --json refuses to
write inside it. Books that must not be opened are skipped BY PATH, before
anything reads them: see --exclude.
"""
import argparse
import collections
import hashlib
import io
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, epub  # noqa: E402

TAGS = re.compile(rb"<[^>]+>")

# Letters and apostrophes only -- digits are deliberately dropped. Numbers in a
# book are mostly page numbers, chapter numbers and footnote markers, which is
# exactly where two conversions of the same novel disagree. Throwing them away
# makes a match more robust across formats, and prose is overwhelmingly letters,
# so almost nothing is lost. The consequence to know: a token like "1632" is not
# a token at all, and a word like "alpha0007" is read as "alpha".
WORD = re.compile(r"[a-z']+")

# A book with very little text cannot be compared: a handful of sampled shingles
# matches or misses by luck. Reported rather than silently scored.
THIN = 40


def sketch(path, k, rate):
    """-> (sampled shingle hashes, word count)."""
    e = epub.open_epub(path)
    words = []
    for name in e.spine:
        raw = e.read(name) or b""
        words.extend(WORD.findall(
            TAGS.sub(b" ", raw).decode("utf-8", "replace").lower()))
    keep = set()
    for i in range(len(words) - k + 1):
        v = int.from_bytes(
            hashlib.blake2b(" ".join(words[i:i + k]).encode(),
                            digest_size=8).digest(), "big")
        if v % rate == 0:
            keep.add(v)
    return keep, len(words)


def books_in(root, skip):
    out = []
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            if not f.lower().endswith(".epub"):
                continue
            p = os.path.join(base, f)
            rel = os.path.relpath(p, root)
            if os.path.normcase(rel) in skip:
                continue
            out.append((rel.replace(os.sep, "/"), p))
    return out


def inside(child, parent):
    a, b = os.path.abspath(child), os.path.abspath(parent)
    return a == b or a.startswith(b + os.sep)


def fingerprint(items, k, rate, say):
    out, thin, broken = {}, [], []
    t0 = time.time()
    for n, (rel, p) in enumerate(items, 1):
        try:
            s, words = sketch(p, k, rate)
        except Exception as ex:
            broken.append((rel, "%s: %s" % (type(ex).__name__, ex)))
            continue
        out[rel] = (s, words)
        if len(s) < THIN:
            thin.append((rel, words, len(s)))
        if n % 200 == 0 or n == len(items):
            say("   %4d/%d  %.0fs" % (n, len(items), time.time() - t0))
    return out, thin, broken


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--candidates", help="a folder of books to check against the "
                                         "library")
    ap.add_argument("--self", action="store_true",
                    help="look for repeats inside the library itself")
    ap.add_argument("--library", default=None)
    ap.add_argument("--json", help="write the full verdict here (not in the library)")
    ap.add_argument("--exclude", action="append", default=[], metavar="REL",
                    help="a path relative to the library that must not be opened")
    ap.add_argument("--exclude-from", metavar="FILE")
    ap.add_argument("--k", type=int, default=8, help="words to a shingle")
    ap.add_argument("--rate", type=int, default=128, help="keep one hash in this many")
    ap.add_argument("--hold", type=float, default=0.85,
                    help="containment at or above this counts as held")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    if not a.candidates and not a.self:
        sys.exit("give --candidates FOLDER, or --self to search the library itself")

    cfg, _ = config.load()
    lib = a.library or cfg["library"]
    if not os.path.isdir(lib):
        sys.exit("no such folder: %s" % lib)
    if a.json and inside(a.json, lib):
        sys.exit("refusing to write inside the library: %s" % a.json)

    skip = {os.path.normcase(x.strip().replace("/", os.sep))
            for x in a.exclude if x.strip()}
    if a.exclude_from:
        with io.open(a.exclude_from, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip()
                if line:
                    skip.add(os.path.normcase(line.replace("/", os.sep)))

    def say(m):
        if not a.quiet:
            print(m, flush=True)

    shelf = books_in(lib, skip)
    say("library: %d books%s"
        % (len(shelf), (", %d excluded and not opened" % len(skip)) if skip else ""))
    L, thin_l, broken_l = fingerprint(shelf, a.k, a.rate, say)

    if a.self:
        C, thin_c, broken_c = L, [], []
        cand = shelf
    else:
        cand = books_in(a.candidates, set())
        if not cand:
            sys.exit("no epubs under %s" % a.candidates)
        say("candidates: %d books" % len(cand))
        C, thin_c, broken_c = fingerprint(cand, a.k, a.rate, say)

    index = collections.defaultdict(list)
    for name, (s, _w) in L.items():
        for h in s:
            index[h].append(name)

    verdict = {"held": [], "holds": [], "partial": [], "new": [],
               "thin": thin_l + thin_c,
               "unreadable": broken_l + broken_c}
    detail = {}
    for cname in sorted(C):
        cs, cwords = C[cname]
        ov = collections.Counter()
        for h in cs:
            for n in index.get(h, ()):
                if not (a.self and n == cname):
                    ov[n] += 1
        best = []
        for lname, hits in ov.most_common(16):
            c_in_l = hits / max(1, len(cs))
            l_in_c = hits / max(1, len(L[lname][0]))
            if c_in_l > 0.2 or l_in_c > 0.2:
                best.append({"book": lname, "c_in_l": round(c_in_l, 3),
                             "l_in_c": round(l_in_c, 3)})
        detail[cname] = best
        if len(cs) < THIN:
            continue                      # too little text to judge; in `thin`
        top = max((b["c_in_l"] for b in best), default=0.0)
        held = [b for b in best if b["l_in_c"] >= a.hold]
        if top >= a.hold:
            verdict["held"].append(cname)
        elif held:
            verdict["holds"].append(cname)
        elif top >= 0.4:
            verdict["partial"].append(cname)
        else:
            verdict["new"].append(cname)

    say("")
    say("already on the shelf          : %d" % len(verdict["held"]))
    say("holds books you already have  : %d" % len(verdict["holds"]))
    say("partial overlap, needs a look : %d" % len(verdict["partial"]))
    say("no meaningful overlap         : %d" % len(verdict["new"]))
    if verdict["thin"]:
        say("too little text to judge      : %d" % len(verdict["thin"]))
    if verdict["unreadable"]:
        say("could not be opened           : %d" % len(verdict["unreadable"]))

    for key, title in (("holds", "holds books already on the shelf"),
                       ("partial", "partial overlap, settle by hand")):
        if not verdict[key]:
            continue
        say("")
        say("--- %s ---" % title)
        for cname in verdict[key]:
            say("   %s" % cname)
            for b in sorted(detail[cname], key=lambda x: -x["l_in_c"])[:6]:
                if b["l_in_c"] >= 0.2:
                    say("      holds %-54s %.0f%% of it"
                        % (b["book"][:54], b["l_in_c"] * 100))

    if verdict["new"]:
        say("")
        say("--- no meaningful overlap (%d) ---" % len(verdict["new"]))
        for cname in verdict["new"]:
            say("   %s" % cname)

    if verdict["thin"]:
        say("")
        say("--- too little text to compare ---")
        for rel, words, n in sorted(verdict["thin"])[:20]:
            say("   %-58s %s words" % (rel[:58], "{:,}".format(words)))

    if a.json:
        with io.open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"library": lib, "candidates": a.candidates,
                       "k": a.k, "rate": a.rate, "hold": a.hold,
                       "verdict": verdict, "detail": detail}, fh, indent=1)
        say("")
        say("written to %s" % a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
