"""Find page furniture that a PDF conversion left in the text.

  python tools/find_running_headers.py
  python tools/find_running_headers.py --title Pornucopia --show

A PDF has the book's title and the author's name printed at the top of every page. A
converter that reads the page as text pulls those in as prose, so the title ends up
repeated once per page -- hundreds of times -- scattered through the chapters.

What counts as suspect here: a SHORT line (page furniture is short) that appears MANY
times across the book, far more often than any real sentence would. A chapter heading
repeats a handful of times; "Pornucopia" appearing 300 times is not the author's doing.

This only reports. Nothing is changed.
"""
import argparse
import io
import os
import re
import sys
import zipfile
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, epub, library  # noqa: E402

TAG = re.compile("<[^>]+>")
BLOCK = re.compile("</(p|div|h[1-6]|li|td|br)>", re.I)
# Stylesheets and scripts live INSIDE the document and are not prose. Counting
# their text made Death Star look 39% page furniture on 570 closing braces.
NOTEXT = re.compile("<(style|script)[^>]*>.*?</(style|script)>", re.I | re.S)
# The whole <head> is metadata, not prose. Every document carries a <title>, so
# counting it made Death Star look like it repeats its name 115 times in the text
# when the name is not in the text at all.
HEAD = re.compile("<head[^>]*>.*?</head>", re.I | re.S)
# What survives must still look like language, not markup leftovers.
#
# This matched a single LETTER and the test below asked for two of them, so "The"
# counted as a line of language -- and a pronoun repeats on every page of every book.
# The result was 382 counts of "The" reported as page furniture in one Star Wars novel
# and 22 books called affected when none of them were. A running header is several
# WORDS ("Pornucopia by Piers Anthony"), so count words.
WORDY = re.compile("[A-Za-z]{2,}")
# TWO words, not three. Counting words rather than letters is what fixes the bug; the
# floor on top of it only decides how short a header may be. Three would miss a bare
# "PIERS ANTHONY" -- two words, thirteen characters, and exactly the header that
# started this. An ablation caught it: no test could tell 2 from 3, because at three
# the rule was not protecting anything, only narrowing what the tool can see.
MIN_WORDS = 2
# And it is a line, not a fragment. "Tap. Tap. Tap." is three words and still prose.
MIN_LEN = 12


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def lines_of(path, spine):
    """Every block of text in the book, as trimmed lines."""
    out = []
    with zipfile.ZipFile(path) as z:
        for n in spine:
            try:
                raw = z.read(n).decode("utf-8", "replace")
                body = NOTEXT.sub(" ", HEAD.sub(" ", raw))
            except KeyError:
                continue
            body = BLOCK.sub("\n", body)
            text = TAG.sub(" ", body)
            for line in text.split("\n"):
                t = " ".join(line.split())
                if t and len(WORDY.findall(t)) >= MIN_WORDS:
                    out.append(t)
    return out


def suspects(lines, min_count=8, max_len=70, min_len=MIN_LEN):
    """Lines repeated often enough, and long enough, to be page furniture.

    A length floor as well as a repeat count: a short line repeats for ordinary
    reasons. Without it '"Aye, aye, sir."' in a military SF novel reads as furniture.
    """
    c = Counter(l for l in lines if min_len <= len(l) <= max_len)
    return [(t, n) for t, n in c.most_common(40) if n >= min_count]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", help="only books whose title contains this")
    ap.add_argument("--show", action="store_true", help="list the repeated lines")
    ap.add_argument("--min-count", type=int, default=8)
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    books = idx["books"]
    if a.title:
        books = [b for b in books if a.title.lower() in b["title"].lower()]

    rows = []
    for b in books:
        p = os.path.join(cfg["library"], b["rel"])
        try:
            e = epub.open_epub(p)
            lines = lines_of(p, e.spine)
        except Exception:
            continue
        if not lines:
            continue
        sus = suspects(lines, a.min_count)
        # how much of the book is page furniture?
        junk = sum(n for _, n in sus)
        rows.append((b, len(lines), sus, junk / max(1, len(lines))))

    rows.sort(key=lambda r: -r[3])
    bad = [r for r in rows if r[3] >= 0.08]
    some = [r for r in rows if 0.02 <= r[3] < 0.08]
    print(f"{len(rows)} books examined")
    print(f"  heavy page furniture (8%+ of all lines) : {len(bad)}")
    print(f"  some (2-8%)                             : {len(some)}")
    print(f"  clean                                   : {len(rows) - len(bad) - len(some)}")

    print("\nworst affected:")
    print(f"  {'book':<44} {'origin':<20} {'lines':>7} {'junk':>6}")
    for b, n, sus, frac in rows[:18]:
        if frac < 0.02:
            break
        print(f"  {b['title'][:44]:<44} {(b['origin'] or '?')[:20]:<20} {n:>7} {frac:>5.0%}")

    if a.show:
        for b, n, sus, frac in rows[:6]:
            print(f"\n{b['title']} — {frac:.0%} of lines, repeated blocks:")
            for t, c in sus[:12]:
                print(f"   {c:>5}x  {t[:62]!r}")

    byorigin = Counter((b["origin"] or "?") for b, _, _, f in rows if f >= 0.02)
    print(f"\naffected books by how they got here: {dict(byorigin)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
