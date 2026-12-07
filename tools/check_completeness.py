"""Is each series actually complete? Compare the shelf against a published list.

  python tools/check_completeness.py                      every series
  python tools/check_completeness.py --series Honorverse  one of them

WHAT THIS EXISTS TO CATCH. The reader's startup check compares the disk to the
catalogue, and a gap check can only find holes BETWEEN the books present. Neither can
see a series that simply stops early, or one that starts at book 9. Honor Harrington sat
there looking complete while missing its last two novels, and SERRAted Edge holds books
9, 10 and 11 of a longer run.

THE POSITIVE CONTROL IS THE POINT. An article that mentions none of your books will
report nothing missing, which reads exactly like a complete series. So before any absence
is believed, the source must be shown to name books you DO have. Fail that and the series
is reported as UNVERIFIED, never as complete. Writing this check the obvious way gave
"0 missing" for Honor Harrington from an article whose extract was zero characters long.

Titles are read from the WIKITEXT, where a book title is ''italicised'' -- far more
reliable than hunting for them in rendered prose.
"""
import argparse
import difflib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, library  # noqa: E402

UA = "BookShelfCoverFetch/1.0 (personal library tool)"

# Where to look for each series. A Wikipedia article unless a franchise wiki is better.
SOURCES = {
    "Honorverse - Honor Harrington": ("en.wikipedia.org", "Honorverse"),
    "Honorverse - Saganami Island": ("en.wikipedia.org", "Honorverse"),
    "Honorverse - Wages of Sin": ("en.wikipedia.org", "Honorverse"),
    "Honorverse - Worlds of Honor anthologies": ("en.wikipedia.org", "Honorverse"),
    "Dragonriders of Pern": ("en.wikipedia.org", "Dragonriders of Pern"),
    "Xanth": ("en.wikipedia.org", "Xanth"),
    "The Wheel of Time": ("en.wikipedia.org", "The Wheel of Time"),
    "Safehold": ("en.wikipedia.org", "Safehold"),
    "Mistborn": ("en.wikipedia.org", "Mistborn"),
    "The Stormlight Archive": ("en.wikipedia.org", "The Stormlight Archive"),
    "Halo": ("en.wikipedia.org", "List of Halo media"),
    "Sword of Truth": ("en.wikipedia.org", "The Sword of Truth"),
    "The Death Gate Cycle": ("en.wikipedia.org", "The Death Gate Cycle"),
    "Belisarius": ("en.wikipedia.org", "Belisarius series"),
    "1632 - Ring of Fire": ("en.wikipedia.org", "1632 series"),
    "1632 - Grantville Gazette": ("en.wikipedia.org", "1632 series"),
    "Legacy of the Aldenata": ("en.wikipedia.org", "Legacy of the Aldenata"),
    "Empire of Man": ("en.wikipedia.org", "Empire of Man"),
    "RCN - Lt. Leary": ("en.wikipedia.org", "Republic of Cinnabar Navy"),
    "SERRAted Edge": ("en.wikipedia.org", "SERRAted Edge"),
    "Council Wars": ("en.wikipedia.org", "Council Wars"),
    "Paladin of Shadows": ("en.wikipedia.org", "Paladin of Shadows"),
    "Starfire": ("en.wikipedia.org", "Starfire (series)"),
    "Crown of Stars": ("en.wikipedia.org", "Crown of Stars (series)"),
    "Memory, Sorrow and Thorn": ("en.wikipedia.org", "Memory, Sorrow and Thorn"),
    "Apprentice Adept": ("en.wikipedia.org", "Apprentice Adept"),
    "Bio of a Space Tyrant": ("en.wikipedia.org", "Bio of a Space Tyrant"),
    "Cluster": ("en.wikipedia.org", "Cluster (novel series)"),
    "Mode": ("en.wikipedia.org", "Mode (series)"),
    "Tarot": ("en.wikipedia.org", "Tarot (novel)"),
    "Worldwar": ("en.wikipedia.org", "Worldwar"),
    "Colonization": ("en.wikipedia.org", "Colonization (series)"),
    "Darkness": ("en.wikipedia.org", "The Darkness Series"),
    "Heirs of Alexandria": ("en.wikipedia.org", "Heirs of Alexandria"),
    "The General - Raj Whitehall": ("en.wikipedia.org", "The General (novel series)"),
    "Hammer's Slammers": ("en.wikipedia.org", "Hammer's Slammers"),
    "Shongairi": ("en.wikipedia.org", "Out of the Dark (Weber novel)"),
    "Ascent to Empire": ("en.wikipedia.org", "David Weber"),
    "Multiverse - Hell's Gate": ("en.wikipedia.org", "Multiverse (series)"),
    "Bolo": ("en.wikipedia.org", "Bolo (tank)"),
    "Looking Glass": ("en.wikipedia.org", "Into the Looking Glass"),
    "Lord of the Isles": ("en.wikipedia.org", "Lord of the Isles (series)"),
    "The Reaches": ("en.wikipedia.org", "The Reaches"),
    "Northworld": ("en.wikipedia.org", "Northworld"),
    "Ranks of Bronze": ("en.wikipedia.org", "Ranks of Bronze"),
}
for sub in ("Collegium Chronicles", "Darian's Tale", "Exiles", "Heralds of Valdemar",
            "Kerowyn's Tale", "Tales of Valdemar", "The Herald Spy",
            "The Last Herald-Mage", "The Mage Storms", "The Mage Wars",
            "The Mage Winds", "Vows and Honor", "standalone"):
    SOURCES[f"Valdemar - {sub}"] = ("en.wikipedia.org", "Valdemar series")

ERRORS = []
# A year, a publisher, a magazine: italicised in wikitext but not a book in this series.
NOT_A_TITLE = re.compile(r"^(baen|tor|daw|bantam|ace|del rey|locus|analog|asimov|"
                         r"the new york times|publishers weekly|kirkus|[0-9 ]+)$", re.I)


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def wikitext(host, page):
    # Wikipedia serves its API from /w/api.php; Fandom from /api.php. Getting this
    # wrong returns a plain 404, which the control below correctly refused to read as
    # "this series is complete".
    base = "/w/api.php" if host.endswith("wikipedia.org") else "/api.php"
    url = (f"https://{host}{base}?action=parse&prop=wikitext&format=json"
           f"&formatversion=2&redirects=1&page=" + urllib.parse.quote(page))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            if "error" in d:
                return None, d["error"].get("code", "error")
            return d.get("parse", {}).get("wikitext", ""), ""
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and attempt < 3:
                time.sleep(3 * (attempt + 1))
                continue
            ERRORS.append(ex.code)
            return None, f"HTTP {ex.code}"
        except (urllib.error.URLError, ValueError, TimeoutError) as ex:
            ERRORS.append(type(ex).__name__)
            return None, type(ex).__name__
    return None, "retries exhausted"


def norm(s):
    s = (s or "").lower().replace("'", "").replace(chr(8217), "")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def italic_titles(text):
    """Book titles as wikitext marks them: ''Title'' or [[Link|''Title'']]."""
    out = []
    for m in re.finditer(r"''+([^'\n]{2,90})''+", text):
        t = m.group(1).strip()
        t = t.split("|")[-1]
        # Wikitext leaves brackets and sentence punctuation glued to the title:
        # "Torch of Freedom]]." came through as part of the name.
        t = t.replace("[[", "").replace("]]", "").strip(" .,;:—-").strip()
        if not t or NOT_A_TITLE.match(t):
            continue
        out.append(t)
    return out


def close(a, pool):
    a = norm(a)
    return any(a == p or difflib.SequenceMatcher(None, a, p).ratio() > 0.9 for p in pool)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", help="check only series whose name contains this")
    ap.add_argument("--pause", type=float, default=1.0)
    ap.add_argument("--control", type=int, default=3,
                    help="how many of YOUR titles the source must name before an "
                         "absence is believed (default 3)")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    from collections import defaultdict
    by = defaultdict(list)
    for b in idx["books"]:
        by[b["series"]].append(b)

    todo = sorted(s for s in by if s in SOURCES)
    if a.series:
        todo = [s for s in todo if a.series.lower() in s.lower()]
    print(f"{len(by)} series in the library; {len(SOURCES)} have a source mapped; "
          f"checking {len(todo)}\n")

    complete, missing_any, unverified = [], [], []
    seen_text = {}
    for s in todo:
        host, page = SOURCES[s]
        key = (host, page)
        if key not in seen_text:
            seen_text[key], err = wikitext(host, page)
            time.sleep(a.pause)
        text = seen_text[key]
        if not text:
            unverified.append((s, f"could not read {page!r}"))
            continue

        mine = [b["title"] for b in by[s]]
        mine_n = [norm(t) for t in mine]
        # Compared against the WHOLE library, not just this series. A shared article
        # covers every sub-series, and Crown of Slaves is not missing just because it
        # is filed under Wages of Sin.
        everything = {norm(b["title"]) for b in idx["books"]}
        # The series and its universe are italicised constantly; they are not books.
        selfnames = {norm(s), norm(s.split(" - ")[-1]), norm(s.split(" - ")[0]),
                     norm(page)}
        titles = italic_titles(text)
        titles_n = {norm(t) for t in titles}

        # THE CONTROL: can this source see the books we already own?
        seen_mine = sum(1 for t in mine_n if t and close(t, titles_n))
        if seen_mine < min(a.control, len(mine)):
            unverified.append((s, f"source names only {seen_mine}/{len(mine)} of your "
                                  f"books, so its silence means nothing"))
            continue

        extra = []
        for t in titles:
            tn = norm(t)
            if not tn or len(tn) < 4:
                continue
            if tn in selfnames:
                continue
            if close(tn, everything):
                continue
            extra.append(t)
        # de-duplicate, keep order
        seen, uniq = set(), []
        for t in extra:
            if norm(t) not in seen:
                seen.add(norm(t))
                uniq.append(t)
        if uniq:
            missing_any.append((s, len(mine), seen_mine, uniq))
        else:
            complete.append((s, len(mine), seen_mine))

    print(f"=== LOOK COMPLETE ({len(complete)}) ===")
    for s, n, ctl in complete:
        print(f"  {s[:44]:<44} {n:>3} books, source confirmed {ctl} of them")

    print(f"\n=== SOURCE NAMES BOOKS YOU DO NOT HAVE ({len(missing_any)}) ===")
    print("    (candidates, not verdicts: an article also names spin-offs and omnibuses)")
    for s, n, ctl, extra in missing_any:
        print(f"\n  {s}  — you have {n}, source confirmed {ctl}")
        for t in extra[:14]:
            print(f"      {t}")
        if len(extra) > 14:
            print(f"      ... and {len(extra) - 14} more")

    print(f"\n=== UNVERIFIED ({len(unverified)}) — NOT the same as complete ===")
    for s, why in unverified:
        print(f"  {s[:44]:<44} {why}")

    nosrc = sorted(s for s in by if s not in SOURCES)
    print(f"\n=== NO SOURCE MAPPED ({len(nosrc)}) ===")
    print("  " + ", ".join(s[:30] for s in nosrc[:18]) + (" ..." if len(nosrc) > 18 else ""))
    if ERRORS:
        from collections import Counter
        print(f"\nHTTP failures: {dict(Counter(ERRORS))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
