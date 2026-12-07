"""Find cover art on Wikipedia for books no catalogue could place.

  python tools/wikipedia_covers.py --dry-run
  python tools/wikipedia_covers.py

Open Library and Google Books between them could not cover every book. Wikipedia often
has an article for the novel itself, and that article carries the cover.

Two things make this work:

  * The PageImages API returns NOTHING for these. It skips non-free files, and a book
    cover is exactly that. The images have to be listed and resolved directly.

  * Picking the right file out of an article needs a rule, because the list also holds
    portal icons, author photographs and random frontispieces. The rule: a cover is
    hosted under /wikipedia/en/ (uploaded locally as non-free) while generic images sit
    on /wikipedia/commons/ (freely licensed). That single test separates them cleanly.

Nothing is installed. Results land in the candidates folder for review, because matching
an article to a book is still a guess -- a search for a novel readily lands on the page
for its series.
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, epub, imgsize, library  # noqa: E402

UA = "BookShelfCoverFetch/1.0 (personal library tool)"
API = "https://en.wikipedia.org/w/api.php"
JUNK = re.compile(r"(icon|logo|commons|wiki|edit|symbol|padlock|question|ambox|portal|"
                  r"flag|stub|disambig|speaker|loudspeaker|OTRS|signature)", re.I)


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


ERRORS = []


def api(**params):
    """Wikipedia's API, with the failure NOT swallowed.

    Returning {} on an HTTP error turns "you are rate limited" into "this book has no
    article" -- the same mistake that made an entire source look empty earlier today.
    """
    params.setdefault("format", "json")
    params.setdefault("formatversion", "2")
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.load(r)
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and attempt < 4:
                time.sleep(3 * (attempt + 1))
                continue
            ERRORS.append(ex.code)
            return {"__failed__": ex.code}
        except (urllib.error.URLError, ValueError, TimeoutError) as ex:
            ERRORS.append(type(ex).__name__)
            return {"__failed__": type(ex).__name__}
    return {"__failed__": "retries exhausted"}


def norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()


WRONG_KIND = re.compile(r"[(](" + r"[0-9]{4} )?(film|movie|album|song|TV series|"
                        r"video game|band|play|musical|opera)[)]", re.I)


def find_article(title, author):
    """The article most likely to BE this book, not its series."""
    surname = ((author or "").split("&")[0].strip().split() or [""])[-1]
    j = api(action="query", list="search", srsearch=f"{title} {surname}", srlimit=6)
    if "__failed__" in j:
        return (0, None, "lookup failed: " + str(j["__failed__"]))
    best = None
    for hit in j.get("query", {}).get("search", []):
        t = hit["title"]
        if WRONG_KIND.search(t):
            continue
        blurb = re.sub("<[^>]+>", " ", hit.get("snippet", ""))
        # Without this, "Rebel" matches a 2012 Telugu film and installs its poster.
        if surname and surname.lower() not in (t + " " + blurb).lower():
            continue
        score = difflib.SequenceMatcher(None, norm(title), norm(t)).ratio()
        # "Moreta: Dragonlady of Pern (novel)" should beat "Dragonriders of Pern"
        if norm(title) in norm(t):
            score += 0.3
        if best is None or score > best[0]:
            best = (score, t)
    return best + ("",) if best else (0, None, "no article mentions that author")


def cover_of(article):
    """-> (url, w, h, filename) for the article's non-free image, or None."""
    j = api(action="query", titles=article, prop="images", imlimit=60)
    pages = j.get("query", {}).get("pages", [])
    if not pages:
        return None
    files = [i["title"] for i in pages[0].get("images", []) if not JUNK.search(i["title"])]
    if not files:
        return None
    # One call covering every image on the page. A book article carries half a dozen,
    # and 25 books at six calls each is what earned the rate limit.
    ii = api(action="query", titles="|".join(files[:30]), prop="imageinfo",
             iiprop="url|size|mime")
    info_by = {}
    for pg in ii.get("query", {}).get("pages", []) or []:
        info_by[pg.get("title")] = (pg.get("imageinfo") or [{}])[0]
    for f in files:
        info = info_by.get(f) or {}
        url = info.get("url") or ""
        w, h = info.get("width") or 0, info.get("height") or 0
        # The discriminator: locally-hosted (non-free) means a cover; commons means
        # a portal icon, an author photograph or a public-domain frontispiece.
        if "/wikipedia/en/" not in url:
            continue
        if not w or not h or not (0.45 <= w / h <= 0.95):
            continue
        if (info.get("mime") or "") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        return url.split("?")[0], w, h, f
    return None


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-width", type=int, default=160,
                    help="anything narrower is not worth upscaling (default 160)")
    ap.add_argument("--pause", type=float, default=1.2,
                    help="seconds between books; 429s are how Wikipedia asks you to "
                         "slow down")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    CD = os.path.join(cfg["_paths"]["state"], "covers-candidates")
    os.makedirs(CD, exist_ok=True)
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    todo = [b for b in idx["books"] if b["cover"] == "tile"]
    print(f"{len(todo)} books still without a cover\n")

    head = f"{'book':<42} {'wikipedia article':<40} result"
    print(head)
    print("-" * len(head))
    found, rows = 0, []
    for b in todo:
        score, article, why = find_article(b["title"], b["author"])
        time.sleep(a.pause)
        if not article or score < 0.5:
            print(f"{b['title'][:42]:<42} {'-':<40} {why or 'no close article'}")
            continue
        got = cover_of(article)
        time.sleep(a.pause)
        if not got:
            print(f"{b['title'][:42]:<42} {article[:40]:<40} no cover on the page")
            continue
        url, w, h, fname = got
        if w < a.min_width:
            print(f"{b['title'][:42]:<42} {article[:40]:<40} only {w}px wide")
            continue
        blob = fetch(url) if not a.dry_run else b"x" * 3000
        if not blob or len(blob) < 2000:
            print(f"{b['title'][:42]:<42} {article[:40]:<40} download failed")
            continue
        if not a.dry_run:
            fmt = imgsize.dims(blob)[2]
            ext = {"jpeg": "jpg"}.get(fmt, fmt)
            with open(os.path.join(CD, f"{b['id']}.{ext}"), "wb") as fh:
                fh.write(blob)
            rows.append({"id": b["id"], "series": b["series"], "order": b["order"],
                         "title": b["title"], "author": b["author"],
                         "cover_w": 0, "cover_h": 0, "isbn": "", "rel": b["rel"],
                         "found": True, "source": "wikipedia", "new_w": w, "new_h": h,
                         "fmt": fmt, "file": f"{b['id']}.{ext}",
                         "their_title": article, "their_author": "",
                         "title_ratio": round(score, 3), "author_hit": None,
                         "exact": False, "bytes": len(blob)})
        found += 1
        print(f"{b['title'][:42]:<42} {article[:40]:<40} {w}x{h}  {fname[5:45]}")

    print(f"\nfound {found} of {len(todo)}")
    if ERRORS:
        from collections import Counter
        print(f"HTTP failures: {dict(Counter(ERRORS))}"
              "  -- a rate limit is NOT a book having no article")
    if a.dry_run:
        print("DRY RUN - nothing written.")
        return 0
    mp = os.path.join(CD, "candidates.json")
    existing = []
    if os.path.isfile(mp):
        with open(mp, encoding="utf-8") as fh:
            existing = json.load(fh)
    by = {r["id"]: r for r in existing}
    by.update({r["id"]: r for r in rows})
    with open(mp, "w", encoding="utf-8") as fh:
        json.dump(list(by.values()), fh, indent=1, ensure_ascii=False)
    print(f"added to the review queue ({len(by)} candidates in total)")
    print("These are matched to an ARTICLE, not an ISBN. Review them at /covers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
