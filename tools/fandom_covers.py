"""Find cover art on the franchise wikis, which know these books far better than any
general catalogue does.

  python tools/fandom_covers.py --dry-run
  python tools/fandom_covers.py

A fan wiki's page for a novel often carries every edition's cover. The Pern wiki holds
six for *Moreta*, the largest at 1256x2063 -- against 256x388 on Wikipedia and nothing at
all on Open Library. These are the people who care about exactly this.

Two rules do the work:

  * Everything on a Fandom wiki is hosted on the same domain, so the free-versus-non-free
    test that picks covers out of a Wikipedia article is useless here. Instead the FILE
    NAME is matched against the book title: a page for a novel also carries character
    art, maps and author photographs, and those are not named after the book.

  * Among the files that pass, the LARGEST is taken. Several editions means several
    covers, and the biggest is the one worth upscaling from.

Nothing is installed; results go to the review queue. The wiki may describe a different
edition, an omnibus, or the wrong book entirely.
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

from reader import config, db as dbmod, imgsize, library  # noqa: E402

UA = "BookShelfCoverFetch/1.0 (personal library tool)"

# Library series -> the wiki that covers it. Verified to exist and answer the API.
WIKIS = {
    "Dragonriders of Pern": "pern.fandom.com",
    "Xanth": "xanth.fandom.com",
    "The Wheel of Time": "wot.fandom.com",
    "Halo": "halo.fandom.com",
    "Safehold": "safehold.fandom.com",
    "Starfire": "starfire.fandom.com",
    "Worldwar": "turtledove.fandom.com",
    "Colonization": "turtledove.fandom.com",
    "Darkness": "turtledove.fandom.com",
}
# Every Valdemar sub-series shares one wiki.
VALDEMAR = "valdemar.fandom.com"

# Words that mark a cover as a translation, a reissue or another format. Kept only if
# nothing plainer exists.
OTHER_EDITION = re.compile(
    r"(french|german|italian|spanish|russian|polish|dutch|japanese|chinese|korean|"
    r"portuguese|czech|hungarian|turkish|hebrew|audio|ebook|omnibus|back|uk|2nd|alt)",
    re.I)

ERRORS = []


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def wiki_for(series):
    if series.startswith("Valdemar"):
        return VALDEMAR
    return WIKIS.get(series)


def api(host, **params):
    """As with Wikipedia: an HTTP failure is recorded, never turned into an empty result."""
    params.setdefault("format", "json")
    params.setdefault("formatversion", "2")
    url = f"https://{host}/api.php?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.load(r)
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and attempt < 3:
                time.sleep(3 * (attempt + 1))
                continue
            ERRORS.append(f"{host}:{ex.code}")
            return {"__failed__": ex.code}
        except (urllib.error.URLError, ValueError, TimeoutError) as ex:
            ERRORS.append(f"{host}:{type(ex).__name__}")
            return {"__failed__": type(ex).__name__}
    return {"__failed__": "retries exhausted"}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


IS_BOOK = re.compile(r"[(](novel|book|anthology|collection)[)]", re.I)
NOT_BOOK = re.compile(r"[(](song|album|film|episode|character|chapter)[)]|/", re.I)


def find_page(host, title):
    """The page for the NOVEL. "Arrow's Flight" is also a song on that wiki, and the
    song's page carries no cover at all."""
    j = api(host, action="query", list="search", srsearch=title, srlimit=8)
    if "__failed__" in j:
        return None, "lookup failed: " + str(j["__failed__"])
    best = None
    for hit in j.get("query", {}).get("search", []):
        t = hit["title"]
        if NOT_BOOK.search(t):
            continue
        r = difflib.SequenceMatcher(None, norm(title), norm(t)).ratio()
        if IS_BOOK.search(t):
            r += 0.25
        if best is None or r > best[0]:
            best = (r, t)
    if not best or best[0] < 0.6:
        return None, f"closest page was {best[1]!r}" if best else "no pages matched"
    return best[1], ""


def best_cover(host, page, title, min_w):
    """The largest portrait image whose NAME looks like this book."""
    j = api(host, action="query", titles=page, prop="images", imlimit=60)
    if "__failed__" in j:
        return None, "image list failed"
    pages = j.get("query", {}).get("pages") or [{}]
    files = [i["title"] for i in pages[0].get("images", [])]
    if not files:
        return None, "page has no images"

    want = norm(title)
    initials = "".join(w[0] for w in want.split() if w)
    named = []
    for f in files:
        stem = norm(re.sub(r"^File:", "", f).rsplit(".", 1)[0])
        # Covers are not always named after the book. On these wikis they are just as
        # often an abbreviation plus the word "cover": Onyx cover, WHCover, HFQ-cover.
        hit = (want and want in stem)             or difflib.SequenceMatcher(None, want, stem).ratio() > 0.6             or "cover" in stem             or (len(initials) >= 3 and initials in stem.replace(" ", ""))
        if hit and "back" not in stem:
            named.append((f, stem))
    if not named:
        return None, f"none of {len(files)} images looks like a cover"

    ii = api(host, action="query", titles="|".join(f for f, _ in named[:40]),
             prop="imageinfo", iiprop="url|size|mime")
    stems = dict(named)
    if "__failed__" in ii:
        return None, "imageinfo failed"
    best = None
    for pg in ii.get("query", {}).get("pages") or []:
        inf = (pg.get("imageinfo") or [{}])[0]
        w, h = inf.get("width") or 0, inf.get("height") or 0
        if not w or not h or not (0.45 <= w / h <= 0.95):
            continue
        if (inf.get("mime") or "") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        if w < min_w:
            continue
        # A wiki often holds every edition. Prefer the plain one over a translation or
        # an audiobook: "largest" alone picks the Japanese cover of Arrow's Flight.
        stem = stems.get(pg["title"], "")
        foreign = bool(OTHER_EDITION.search(stem))
        rank = (0 if foreign else 1, w * h)
        if best is None or rank > best[0]:
            best = (rank, inf["url"].split("/revision/")[0], w, h, pg["title"])
    if not best:
        return None, f"{len(named)} candidate images, none a usable portrait"
    return best[1:], ""


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as ex:
        ERRORS.append(f"download:{getattr(ex, 'code', type(ex).__name__)}")
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-width", type=int, default=200)
    ap.add_argument("--pause", type=float, default=0.8)
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    CD = os.path.join(cfg["_paths"]["state"], "covers-candidates")
    os.makedirs(CD, exist_ok=True)
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    todo = [b for b in idx["books"] if b["cover"] == "tile"]
    covered = [b for b in todo if wiki_for(b["series"])]
    print(f"{len(todo)} books without a cover; {len(covered)} have a wiki\n")

    head = f"{'book':<40} {'wiki':<24} result"
    print(head)
    print("-" * len(head))
    rows, found = [], 0
    for b in covered:
        host = wiki_for(b["series"])
        page, why = find_page(host, b["title"])
        time.sleep(a.pause)
        if not page:
            print(f"{b['title'][:40]:<40} {host[:24]:<24} {why}")
            continue
        got, why2 = best_cover(host, page, b["title"], a.min_width)
        time.sleep(a.pause)
        if not got:
            print(f"{b['title'][:40]:<40} {host[:24]:<24} {why2}")
            continue
        url, w, h, fname = got
        blob = b"x" * 3000 if a.dry_run else fetch(url)
        if not blob or len(blob) < 2000:
            print(f"{b['title'][:40]:<40} {host[:24]:<24} download failed")
            continue
        found += 1
        print(f"{b['title'][:40]:<40} {host[:24]:<24} {w}x{h}  {fname[5:48]}")
        if a.dry_run:
            continue
        fmt = imgsize.dims(blob)[2]
        ext = {"jpeg": "jpg"}.get(fmt, fmt)
        with open(os.path.join(CD, f"{b['id']}.{ext}"), "wb") as fh:
            fh.write(blob)
        rows.append({"id": b["id"], "series": b["series"], "order": b["order"],
                     "title": b["title"], "author": b["author"], "cover_w": 0,
                     "cover_h": 0, "isbn": "", "rel": b["rel"], "found": True,
                     "source": "fandom:" + host, "new_w": w, "new_h": h, "fmt": fmt,
                     "file": f"{b['id']}.{ext}", "their_title": page,
                     "their_author": "", "title_ratio": None, "author_hit": None,
                     "exact": False, "bytes": len(blob)})

    print(f"\nfound {found} of {len(covered)}")
    if ERRORS:
        from collections import Counter
        print(f"HTTP failures: {dict(Counter(ERRORS))}  "
              "-- a rate limit is NOT a book having no page")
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
    print(f"added to the review queue ({len(by)} in total). Review at /covers.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
