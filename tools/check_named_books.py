"""Given a list of titles, say for each one: missing, or present and how it opens.

"Missing" and "does not load" look identical from the shelf -- both are a book you
cannot read -- but they have nothing in common underneath, so the first job is to split
them. For anything present this opens it exactly the way the server does and reports the
numbers that decide whether it can be read: spine documents, how many of those actually
serve, extractable text, a chapter list, a cover.

Read-only. Never writes to the library.

    python tools/check_named_books.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reader import config, epub  # noqa: E402

WANTED = [
    "Phaze Doubt",
    "Cluster",
    "Into the Darkness",
    "Off Armageddon Reef",
    "By Heresies Distressed",
    "Extremis",
    "Serpent Mage",
    "The Seventh Gate",
    "Intrigues",
    "In the Balance",
    # Xanth, by number
    "Crewel Lye",            # 8
    "Golem in the Gears",    # 9
    "Vale of the Vole",      # 10
    "Geis of the Gargoyle",  # 18
    "Roc and a Hard Place",  # 19
    "Cube Route",            # 27
    "Well-Tempered Clavicle",  # 35
]


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def main():
    lib = config.DEFAULTS["library"]
    files = []
    for root, _d, fs in os.walk(lib):
        for f in fs:
            if f.lower().endswith(".epub"):
                files.append(os.path.join(root, f))

    index = [(norm(os.path.basename(p)), p) for p in files]

    print("%-26s %s" % ("wanted", "verdict"))
    print("-" * 78)
    present, missing = [], []
    for title in WANTED:
        t = norm(title)
        hits = [p for n, p in index if t in n]
        if not hits:
            missing.append(title)
            print("%-26s MISSING from the library" % title[:26])
            continue
        present.append((title, hits[0]))
        extra = "" if len(hits) == 1 else "  (+%d more match)" % (len(hits) - 1)
        print("%-26s present: %s%s"
              % (title[:26], os.path.relpath(hits[0], lib)[:40], extra))

    print()
    print("%-26s %6s %6s %6s %8s %-9s %s"
          % ("book", "spine", "serve", "chaps", "chars", "cover", "trouble"))
    print("-" * 92)
    for title, path in present:
        try:
            bk = epub.open_epub(path)
        except Exception as ex:
            print("%-26s  !! will not open: %s" % (title[:26], str(ex)[:44]))
            continue
        spine = bk.spine                 # a list of zip names, not a method
        servable, chars, bad = 0, 0, []
        for name in spine:
            try:
                body = bk.read(name)
            except Exception as ex:
                bad.append("%s: %s" % (name[-20:], str(ex)[:26]))
                continue
            try:
                mt = bk.media_type(name, body)
            except Exception as ex:
                bad.append("%s: media_type %s" % (name[-20:], str(ex)[:20]))
                mt = None
            if mt:
                servable += 1
            text = re.sub(rb"<[^>]+>", b" ", body)
            chars += len(re.sub(rb"\s+", b" ", text).strip())
        try:
            chaps = len(bk.chapters())
        except Exception as ex:
            chaps, bad = 0, bad + ["chapters: " + str(ex)[:20]]
        try:
            cov = bk.cover()
            cover = "yes" if cov else "none"
        except Exception:
            cover = "error"
        trouble = ""
        if not spine:
            trouble = "NO SPINE"
        elif servable < len(spine):
            trouble = "%d of %d documents will not serve" % (len(spine) - servable, len(spine))
        elif chars < 2000:
            trouble = "almost no text"
        elif chaps <= 1:
            trouble = "no chapter list"
        print("%-26s %6d %6d %6d %8d %-9s %s"
              % (title[:26], len(spine), servable, chaps, chars, cover, trouble))
        for b in bad[:3]:
            print("%-26s    %s" % ("", b))

    print()
    print("present: %d   missing: %d" % (len(present), len(missing)))
    if missing:
        print("missing:", ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
