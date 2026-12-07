"""Holes in the numbering of every series on the shelf.

Two different questions get confused when people say a series is incomplete:

  1. Is a volume missing from the MIDDLE of what you have? Books 1, 2 and 4 means 3 is
     missing, and nothing outside the library has to be consulted to know it.
  2. Does what you have run to the END of what was published? That cannot be answered
     from the shelf at all -- it needs the publisher's list -- and this tool does not
     pretend to answer it.

This answers the first, for everything, in a second. It is the cheap half, and it finds
the gaps you can be certain about. The expensive half is a canon check per series, which
is what tools/valdemar_gaps.py does for one.

Series and volume numbers come from the reader's own index, so this agrees with the
shelf by construction rather than by a second guess at the filenames.

Read-only.

    python tools/series_gaps.py [--url http://127.0.0.1:8787] [--md PATH]
"""
import json
import re
import sys
import urllib.request
from collections import defaultdict


def fetch(base):
    with urllib.request.urlopen(base + "/api/library") as r:
        return json.load(r)


def main(argv):
    base = "http://127.0.0.1:8787"
    if "--url" in argv:
        base = argv[argv.index("--url") + 1]
    try:
        lib = fetch(base)
    except Exception as ex:
        print("Could not reach the reader at %s (%s)." % (base, ex))
        print("Start it first: python -m reader.server")
        return 2

    by_series = defaultdict(list)
    for b in lib["books"]:
        s = (b.get("series") or "").strip()
        if s:
            by_series[s].append(b)

    gapped, unnumbered, singles, complete = [], [], [], []
    for s, books in by_series.items():
        nums = []
        no_number = 0
        for b in books:
            o = b.get("order")
            try:
                n = int(str(o).strip())
            except (TypeError, ValueError):
                no_number += 1
                continue
            nums.append(n)
        if not nums:
            unnumbered.append((s, len(books)))
            continue
        lo, hi = min(nums), max(nums)
        have = set(nums)
        holes = [n for n in range(lo, hi + 1) if n not in have]
        rec = (s, len(books), lo, hi, holes, no_number)
        if holes:
            gapped.append(rec)
        elif hi == 1 and len(nums) == 1:
            singles.append(rec)
        else:
            complete.append(rec)

    gapped.sort(key=lambda r: (-len(r[4]), r[0]))

    lines = []
    w = lines.append
    w("# Gaps in the numbering")
    w("")
    w("What is missing from the MIDDLE of each series. A series absent from this list")
    w("is contiguous from its lowest number to its highest -- which does NOT mean it is")
    w("complete, only that it has no holes. Whether it runs to the end of what was")
    w("published needs the publisher's list, not the shelf.")
    w("")
    w("%d series on the shelf. %d have holes." % (len(by_series), len(gapped)))
    w("")
    w("## Series with holes")
    w("")
    w("| series | have | range | missing |")
    w("|---|---|---|---|")
    for s, n, lo, hi, holes, _nn in gapped:
        miss = ", ".join(str(h) for h in holes)
        w("| %s | %d | %d-%d | **%s** |" % (s, n, lo, hi, miss))
    w("")
    if unnumbered:
        w("## Series with no volume numbers at all")
        w("")
        w("Nothing can be said about holes in these -- the numbering is what a hole is")
        w("measured against. Standalones and collections live here legitimately.")
        w("")
        for s, n in sorted(unnumbered):
            w("- %s (%d)" % (s, n))
        w("")
    w("## Single volumes")
    w("")
    w("One book numbered 01, so either the series starts here or the rest is absent --")
    w("indistinguishable from the shelf alone.")
    w("")
    for s, n, _lo, _hi, _h, _nn in sorted(singles):
        w("- %s" % s)
    w("")
    w("## Contiguous (no holes)")
    w("")
    for s, n, lo, hi, _h, _nn in sorted(complete):
        w("- %s - %d books, %d-%d" % (s, n, lo, hi))

    # Duplicates. A hole in the numbering and a book shelved twice look the same from
    # a distance -- both leave a number unused -- but only one of them means you are
    # missing something. Dark Forces: Jedi Knight sat at 118 and 167, which is what made
    # 166 look like a gap.
    # Keyed on title AND primary author. Title alone paired Kate Elliott's "The
    # Gathering Storm" (Crown of Stars 5) with Jordan and Sanderson's (Wheel of Time
    # 12) -- two different novels that happen to share a name.
    def key(b):
        t = re.sub(r"[^a-z0-9]+", " ", b["title"].lower()).strip()
        a = (b.get("author") or "").split("&")[0]
        a = re.sub(r"[^a-z0-9]+", " ", a.lower()).strip()
        return (t, a)

    seen = defaultdict(list)
    for b in lib["books"]:
        seen[key(b)].append(b)
    dupes = [(t, v) for t, v in seen.items() if len(v) > 1]
    dupes.sort()
    w("")
    w("## Shelved twice")
    w("")
    if not dupes:
        w("None.")
    else:
        w("The same title under more than one entry. Worth a look: a duplicate leaves a")
        w("number unused, which reads as a hole in the series above.")
        w("")
        w("| title | copies | sizes | where |")
        w("|---|---|---|---|")
        for _k, v in dupes:
            sizes = ", ".join("%.1f MB" % ((b.get("bytes") or 0) / 1048576.0) for b in v)
            where = " / ".join(str(b.get("order") or "-") for b in v)
            w("| %s | %d | %s | %s |" % (v[0]["title"][:40], len(v), sizes, where))
    w("")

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
