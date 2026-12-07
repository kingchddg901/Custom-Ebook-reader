"""What of the published Valdemar canon is not on disk.

Every canon title is searched for across the WHOLE library, not just the Valdemar
folders: a book filed under the wrong series would otherwise be reported missing and
bought twice.

Canon as of 2026-11-20, from the Wikipedia Mercedes Lackey bibliography (which stops at
November 2024) plus a web check for 2025-2026. Sources are listed at the bottom of the
generated report. Publication dates for forthcoming titles disagree between retailers;
where they do, the publisher's date is used and the disagreement is noted.

Read-only.

    python tools/valdemar_gaps.py [--md PATH]
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reader import config  # noqa: E402

# (sub-series, title, year, note)
CANON = [
    ("Heralds of Valdemar (Arrows)", "Arrows of the Queen", 1987, ""),
    ("Heralds of Valdemar (Arrows)", "Arrow's Flight", 1987, ""),
    ("Heralds of Valdemar (Arrows)", "Arrow's Fall", 1988, ""),

    ("Vows and Honor", "The Oathbound", 1988, ""),
    ("Vows and Honor", "Oathbreakers", 1989, ""),
    ("Vows and Honor", "Oathblood", 1998, "collection"),

    ("Kerowyn's Tale", "By the Sword", 1991, ""),

    ("The Last Herald-Mage", "Magic's Pawn", 1989, ""),
    ("The Last Herald-Mage", "Magic's Promise", 1990, ""),
    ("The Last Herald-Mage", "Magic's Price", 1991, ""),

    ("The Mage Winds", "Winds of Fate", 1991, ""),
    ("The Mage Winds", "Winds of Change", 1992, ""),
    ("The Mage Winds", "Winds of Fury", 1993, ""),

    ("The Mage Storms", "Storm Warning", 1994, ""),
    ("The Mage Storms", "Storm Rising", 1995, ""),
    ("The Mage Storms", "Storm Breaking", 1996, ""),

    ("The Mage Wars", "The Black Gryphon", 1994, "with Larry Dixon"),
    ("The Mage Wars", "The White Gryphon", 1995, "with Larry Dixon"),
    ("The Mage Wars", "The Silver Gryphon", 1996, "with Larry Dixon"),

    ("Darian's Tale", "Owlflight", 1997, "with Larry Dixon"),
    ("Darian's Tale", "Owlsight", 1998, "with Larry Dixon"),
    ("Darian's Tale", "Owlknight", 1999, "with Larry Dixon"),

    ("Exiles", "Exile's Honor", 2002, ""),
    ("Exiles", "Exile's Valor", 2003, ""),

    ("Standalone", "Brightly Burning", 2000, ""),
    ("Standalone", "Take a Thief", 2001, ""),

    ("Collegium Chronicles", "Foundation", 2008, ""),
    ("Collegium Chronicles", "Intrigues", 2010, ""),
    ("Collegium Chronicles", "Changes", 2011, ""),
    ("Collegium Chronicles", "Redoubt", 2012, ""),
    ("Collegium Chronicles", "Bastion", 2013, ""),

    ("The Herald Spy", "Closer to Home", 2014, ""),
    ("The Herald Spy", "Closer to the Heart", 2015, ""),
    ("The Herald Spy", "Closer to the Chest", 2016, ""),

    ("Family Spies", "The Hills Have Spies", 2018, ""),
    ("Family Spies", "Eye Spy", 2019, ""),
    ("Family Spies", "Spy, Spy Again", 2020, ""),

    ("The Founding of Valdemar", "Beyond", 2021, ""),
    ("The Founding of Valdemar", "Into the West", 2022, ""),
    ("The Founding of Valdemar", "Valdemar", 2023, ""),

    ("Kelvren's Saga", "Gryphon in Light", 2023, "with Larry Dixon"),

    ("Companion", "The Valdemar Companion", 2001, "reference, Helfers & Little"),

    ("Anthologies", "Sword of Ice", 1997, "vol 1"),
    ("Anthologies", "Sun in Glory", 2003, "vol 2"),
    ("Anthologies", "Crossroads", 2005, "vol 3"),
    ("Anthologies", "Moving Targets", 2008, "vol 4"),
    ("Anthologies", "Changing the World", 2009, "vol 5"),
    ("Anthologies", "Finding the Way", 2010, "vol 6"),
    ("Anthologies", "Under the Vale", 2011, "vol 7"),
    ("Anthologies", "No True Way", 2014, "vol 8"),
    ("Anthologies", "Crucible", 2015, "vol 9"),
    ("Anthologies", "Tempest", 2016, "vol 10"),
    ("Anthologies", "Pathways", 2017, "vol 11"),
    ("Anthologies", "Choices", 2018, "vol 12"),
    ("Anthologies", "Seasons", 2019, "vol 13"),
    ("Anthologies", "Passages", 2020, "vol 14"),
    ("Anthologies", "Boundaries", 2021, "vol 15"),
    ("Anthologies", "Shenanigans", 2022, "vol 16"),
    ("Anthologies", "Anything with Nothing", 2023, "vol 17"),
    ("Anthologies", "Feuds", 2024, "vol 18"),
    ("Anthologies", "Smoke and Mirrors", 2025, "vol 19"),
]

# Announced but not published as of 2026-11-20. Kept apart from the gaps: you cannot
# buy what is not out, and listing them together would overstate what is missing.
FORTHCOMING = [
    ("Anthologies", "A Many-Splintered Thing", "vol 20; ebook 24 Nov 2026, "
     "paperback 1 Dec 2026 (DAW)"),
    ("Vanyel", "Vanyel and Vixen", "DAW gives 15 Dec 2026; some retailers "
     "list June or August 2026, publisher date used"),
]

SOURCES = [
    "https://en.wikipedia.org/wiki/Mercedes_Lackey_bibliography",
    "https://www.penguinrandomhouse.com/books/827289/a-many-splintered-thing-by-mercedes-lackey/",
    "https://www.penguinrandomhouse.com/books/808923/vanyel-and-vixen-by-mercedes-lackey/",
    "https://valdemar.fandom.com/wiki/The_Valdemar_Anthology_series",
]


def norm(s):
    s = s.lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def title_segment(filename):
    """The book's own title, out of "07 - Title - Author.epub".

    Filenames carry a volume number in front and an author list behind, and both have to
    come off before a title can be compared. Splitting on " - " keeps a title that
    contains its own dash intact in the first segment, which is what matters here.
    """
    t = filename[:-5] if filename.lower().endswith(".epub") else filename
    t = re.sub(r"^\s*\d+[A-Za-z]?\s*-\s*", "", t)   # leading volume number
    return t.split(" - ")[0].strip()


# A volume's title is followed by its anthology tagline, never by more title.
TAGLINES = ("and other tales of valdemar", "all new tales of valdemar",
            "other tales of valdemar", "all new tales")


def is_match(canon_title, filename, rel_path):
    """Strict. A loose substring test reports books you do not own as owned.

    Measured: matching "canon in filename" claimed Beyond (Founding of Valdemar) from
    Bedlam's Bard's "Beyond World's End", Valdemar from "The Valdemar Companion",
    Crucible from the Jao Empire's "The Crucible of Empire", and Tempest and Choices from
    two Star Wars novels -- five books reported present that are not here. That error
    points the wrong way: it stops you buying what you are missing.
    """
    seg, canon = norm(title_segment(filename)), norm(canon_title)
    if seg == canon:
        ok = True
    elif seg.startswith(canon + " "):
        rest = seg[len(canon):].strip()
        ok = any(rest.startswith(t) for t in TAGLINES)
    else:
        ok = False
    if not ok:
        return False
    # A title alone is not enough -- "Foundation" is both a Collegium Chronicles volume
    # and an Asimov novel. The book has to be shelved as Valdemar or written by Lackey.
    ctx = norm(rel_path)
    return "valdemar" in ctx or "lackey" in ctx


def main(argv):
    lib = config.DEFAULTS["library"]
    files = []
    for root, _d, fs in os.walk(lib):
        for f in fs:
            if f.lower().endswith(".epub"):
                files.append((f, os.path.relpath(os.path.join(root, f), lib)))

    have, missing = [], []
    for series, title, year, note in CANON:
        hit = next((rel for f, rel in files if is_match(title, f, rel)), None)
        (have if hit else missing).append((series, title, year, note, hit))

    order = []
    for s, _t, _y, _n in CANON:
        if s not in order:
            order.append(s)

    lines = []
    w = lines.append
    w("# Valdemar: what is missing")
    w("")
    w("Checked %s against the published canon. Every title was searched for across the"
      % lib)
    w("whole library, not only the Valdemar folders, so a book filed under the wrong")
    w("series is not reported missing.")
    w("")
    w("**Have %d of %d. Missing %d.**" % (len(have), len(CANON), len(missing)))
    w("")
    w("## Missing")
    w("")
    for s in order:
        rows = [r for r in missing if r[0] == s]
        if not rows:
            continue
        total = sum(1 for c in CANON if c[0] == s)
        w("### %s  (missing %d of %d)" % (s, len(rows), total))
        w("")
        for _s, title, year, note, _h in rows:
            w("- **%s** (%s)%s" % (title, year, "  — " + note if note else ""))
        w("")
    w("## Found, and where")
    w("")
    for s_, title, _y, _n, hit in have:
        w("- %s  <-  `%s`" % (title, hit))
    w("")
    w("## Complete sub-series")
    w("")
    for s in order:
        if not any(r[0] == s for r in missing):
            n = sum(1 for c in CANON if c[0] == s)
            w("- %s — all %d" % (s, n))
    w("")
    w("## Announced, not out yet")
    w("")
    for _s, title, note in FORTHCOMING:
        w("- **%s** — %s" % (title, note))
    w("")
    w("## Sources")
    w("")
    for u in SOURCES:
        w("- %s" % u)
    w("")
    w("Dates for forthcoming titles disagree between retailers; the publisher's date is")
    w("used above. The Wikipedia bibliography stops at November 2024, so volumes 19 and")
    w("20 come from the publisher and retailer listings instead.")

    text = "\n".join(lines)
    print(text)
    if "--md" in argv:
        path = argv[argv.index("--md") + 1]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print()
        print("written to", path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
