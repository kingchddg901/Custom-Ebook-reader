"""The library index: what exists, and what we know about it.

THE FILESYSTEM IS THE SOURCE OF TRUTH FOR WHAT EXISTS. The catalogue enriches it.

Not the other way round, and not a stylistic choice. While this library was being built,
CATALOGUE.csv wrongly listed two Starfire novels as missing, and a cleanup script skipped
54 books because it trusted the catalogue's row list instead of walking the disk. So the
reconciliation that caught two lost Star Wars books is a permanent startup check here,
not a one-off probe.

Measured: parsing all 706 epubs takes 0.88s single-threaded, so this is done in full at
startup and there is no staleness to manage.
"""
import csv
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import covers, epub

# "07 - Title - Author.epub" / "Title - Author.epub"
FNAME = re.compile(r"^(?:(?P<order>\d{1,3})\s*-\s*)?(?P<rest>.+)$")


def _parse_filename(stem):
    m = FNAME.match(stem)
    order, rest = (m.group("order") or ""), m.group("rest")
    # The author is the last " - " segment; titles legitimately contain " - ".
    if " - " in rest:
        title, author = rest.rsplit(" - ", 1)
    else:
        title, author = rest, ""
    return order, title.strip(), author.strip()


def load_genres(path):
    """-> ({series: {genre, tags}}, [problem, ...]). Problems are reported, never guessed
    around: a key matching no series reads on the shelf exactly like a book deliberately
    left unclassified."""
    out, problems, seen = {}, [], set()
    if not os.path.isfile(path):
        return out, [f"genres.csv not found at {path}"]
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for n, row in enumerate(csv.DictReader(fh), 2):
            s = (row.get("series") or "").strip()
            g = (row.get("genre") or "").strip()
            if not s:
                problems.append(f"line {n}: blank series")
                continue
            if s in seen:
                problems.append(f"line {n}: duplicate series {s!r}")
                continue
            if not g:
                problems.append(f"line {n}: {s!r} has no genre")
            seen.add(s)
            out[s] = {"genre": g or "Unclassified",
                      "tags": [t for t in (row.get("tags") or "").split() if t]}
    return out, problems


def load_catalogue(library_dir):
    """-> {normalised relative path: row}. Keyed on path, not title: a reconciliation by
    title gave ~300 false positives when this library was built, because the embedded
    titles and the filename-derived ones legitimately differ."""
    p = os.path.join(library_dir, "CATALOGUE.csv")
    if not os.path.isfile(p):
        return {}, f"CATALOGUE.csv not found in {library_dir}"
    rows = {}
    with open(p, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            key = os.path.normcase((row.get("path") or "").replace("/", "\\"))
            if key:
                rows[key] = row
    return rows, None


class Book(dict):
    """A shelf entry. A dict so it serialises straight to JSON."""


# "Jedi Apprentice: The Rising Force" -- the sub-series the title already names.
_SUB = re.compile(r"^([^:]{2,34}):" + chr(92) + "s")


def _sub_name(title):
    """The sub-series a title names, or "" if it names none.

    The prefix must contain a letter. Eric Flint's novels are titled by year --
    "1636: The Saxon Uprising", "1636: The Ottoman Onslaught" -- and two of those in
    one series made "1636" look exactly like a sub-series shared by two books. It is a
    date in the title, not the name of anything. A sub-series is called something.
    """
    m = _SUB.match(title or "")
    if not m:
        return ""
    name = m.group(1).strip()
    return name if any(c.isalpha() for c in name) else ""


def load_subseries_map(path=None):
    """series -> [(key, subseries)], from data/subseries.csv.

    Some series carry a structure their titles do not name. The 1632 books are written
    in storyline threads -- Mainline, Germany, Russia, Italy and the Papal States -- and
    nothing in "1636: The Kremlin Games" says which. The threads come from the series'
    own publisher at author.1632magazine.com, so they are recorded as data rather than
    guessed at by a rule.

    Keys are matched against the FILENAME, not the shelf title: the title comes from the
    book's embedded metadata, which on a file from a sharing site is whatever the
    uploader typed. The filename follows this library's own convention.
    """
    if path is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "subseries.csv")
    out = defaultdict(list)
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ser = (row.get("series") or "").strip()
            key = _norm_key(row.get("key") or "")
            sub = (row.get("subseries") or "").strip()
            if ser and key and sub:
                out[ser].append((key, sub))
    return out


def _norm_key(s):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split())


def _mapped_sub(book, mapping):
    """The thread this book is assigned, or "" if none."""
    rules = mapping.get(book.get("series") or "")
    if not rules:
        return ""
    base = os.path.basename(book.get("rel") or "")
    if base.lower().endswith(".epub"):
        base = base[:-5]
    hay = _norm_key(base)
    # Longest key first: a short key must not win over a more specific one.
    for key, sub in sorted(rules, key=lambda r: -len(r[0])):
        if key in hay:
            return sub
    return ""


def assign_subseries(books, mapping=None):
    """Give each book the sub-series its own title names, where there is one.

    Star Wars is 268 books across seven era folders. An era is a place on disk, not a
    reading order, so the shelf needs a level below it -- and the titles already carry
    one.

    Deliberately NOT a Star Wars rule. It is the same rule applied to every book, and
    measured across the whole library it fires only inside Star Wars: 31 sub-groups over
    184 books, nothing else matched. A rule that needs no exception is worth more than a
    special case someone has to maintain.

    `series` itself is left alone, which matters: it keys genres.csv and the accent
    colour, so changing it would silently unclassify every Star Wars book and repaint
    the shelf. This is an extra field, used for grouping and nothing else.

    A prefix only one book uses is dropped. A heading with a single book under it is
    worse than no heading.
    """
    if mapping is None:
        mapping = load_subseries_map()

    def name_for(b):
        # An explicit thread beats a prefix guessed from the title.
        return _mapped_sub(b, mapping) or _sub_name(b.get("title"))

    counts = defaultdict(Counter)
    for b in books:
        name = name_for(b)
        if name:
            counts[b["series"]][name] += 1
    for b in books:
        name = name_for(b)
        # The same rule for mapped and derived names: one book under a heading is worse
        # than no heading. A thread with a single book on the shelf stays loose until
        # its second arrives, and then appears by itself.
        b["subseries"] = name if name and counts[b["series"]][name] >= 2 else ""


def cover_token(cfg, book, full_path):
    """A token that changes whenever the bytes served for this book's cover change.

    The shelf puts it in the <img src>, so replacing a cover changes the URL.

    WHY THIS HAS TO EXIST. /api/cover/<id> answers with max-age=604800, so a browser
    that already has the old image will not ask again for a week -- the ETag never gets
    a chance to do anything, because no request is made for it to answer. web/covers.html
    has always appended a timestamp after an upload through the review page, which is
    the same guard; but a cover installed by tools/install_from_folder.py never goes
    near that path, and that is how every generated cover arrives. Seven Death Gate
    covers sat correct on disk and invisible on the shelf until the cache was cleared
    by hand, and the three universes before them had the same blackout unnoticed.

    Same ingredients as the ETag the server already sends for these files -- size and
    mtime -- and taken from whichever file api_cover would actually serve, which is
    covers.fresh_thumb's decision and not a second copy of it: the shelf thumbnail when
    one has been built and still matches the art, otherwise the override, otherwise the
    epub whose embedded cover is read out. A tile has no image, so it has no token.
    """
    # Doubly held, and measured to be: covers.source_path also returns "" for a tile,
    # and the os.stat below then fails. Ablating EITHER guard alone leaves every test
    # green, so neither one is the holder and no single-point ablation can show this
    # line biting. Both are kept -- an explicit early return is cheaper to read than an
    # exception path, and source_path owes its caller a sensible answer either way --
    # and the ablation set has a case that removes both at once to prove the invariant
    # is tested at all. Do not delete one believing the other is doing the work.
    if book.get("cover") == "tile":
        return ""
    p = (covers.fresh_thumb(cfg, book, full_path)
         or covers.source_path(cfg, book, full_path))
    try:
        st = os.stat(p)
    except OSError:
        return ""
    return "%x-%x" % (st.st_size, int(st.st_mtime))


def scan(cfg, db):
    lib = cfg["library"]
    genres, genre_problems = load_genres(cfg.get("genres_csv") or
                                        os.path.join(os.path.dirname(os.path.dirname(
                                            os.path.abspath(__file__))), "data",
                                            "genres.csv"))
    cat, cat_err = load_catalogue(lib)

    paths = []
    for dirpath, _, files in os.walk(lib):
        for f in files:
            if f.lower().endswith(".epub"):
                paths.append(os.path.join(dirpath, f))
    paths.sort()

    def probe(p):
        rel = os.path.relpath(p, lib)
        try:
            e = epub.open_epub(p)
            return rel, p, e, epub.quick_hash(p), None
        except Exception as ex:
            return rel, p, None, "", f"{type(ex).__name__}: {ex}"

    with ThreadPoolExecutor(max_workers=8) as ex:
        probed = list(ex.map(probe, paths))

    books, broken, rematched, uncatalogued = [], [], [], []
    for rel, full, e, fhash, err in probed:
        if err:
            broken.append((rel, err))
            continue
        row = cat.get(os.path.normcase(rel))
        series = os.path.dirname(rel) or "Unfiled"
        stem = os.path.splitext(os.path.basename(rel))[0]
        f_order, f_title, f_author = _parse_filename(stem)

        # Precedence: embedded epub metadata, then the catalogue, then the filename.
        title = (e.meta.get("title") or "").strip() or (row or {}).get("title") or f_title
        authors = " & ".join(e.authors) if e.authors else \
            ((row or {}).get("author") or f_author)
        order = (row or {}).get("reading_order") or f_order
        gi = genres.get(series) or {"genre": "Unclassified", "tags": []}

        bid, note = db.identify(rel, e.identifier(), fhash, os.path.getsize(full))
        if note:
            rematched.append(note)
        if row is None:
            uncatalogued.append(rel)

        books.append(Book(
            id=bid, rel=rel, series=series, order=order,
            order_num=int(order) if str(order).isdigit() else None,
            title=title, author=authors,
            genre=gi["genre"], tags=gi["tags"],
            spine=len(e.spine), chapters=len(e.toc),
            bytes=os.path.getsize(full),
            chars=int((row or {}).get("body_text_chars") or 0),
            origin=(row or {}).get("format_origin") or "",
            source=(row or {}).get("source_library") or "",
            added=int(os.path.getmtime(full)),
            catalogued=row is not None,
        ))

    # Which books get a real cover and which get a tile. Single-threaded: it writes to
    # the cover_info cache, and the first run is the only slow one.
    from collections import Counter
    cover_kinds = Counter()
    quality = {r["book_id"]: r["top5"]
               for r in db.q("SELECT book_id, top5 FROM cover_quality")}
    verdicts = {r["book_id"]: r["verdict"]
                for r in db.q("SELECT book_id, verdict FROM cover_verdict")}
    for b in books:
        b["flat"] = round(quality.get(b["id"], -1), 4)   # -1 = not yet measured
        b["verdict"] = verdicts.get(b["id"], "")
        try:
            c = covers.resolve(cfg, db, b, os.path.join(lib, b["rel"]))
        except Exception as ex:
            c = {"kind": "tile", "w": 0, "h": 0, "fmt": "",
                 "why": f"{type(ex).__name__}: {ex}"}
        b["cover"] = c["kind"]
        b["cover_w"], b["cover_h"] = c["w"], c["h"]
        b["cover_why"] = c["why"]
        b["cover_v"] = cover_token(cfg, b, os.path.join(lib, b["rel"]))
        b["accent"] = covers.accent(b["series"])
        cover_kinds[c["kind"]] += 1

    # After every book exists: the rule counts how many books share a prefix, so it
    # cannot be decided one book at a time.
    assign_subseries(books)

    on_disk = {os.path.normcase(b["rel"]) for b in books}
    missing = sorted(cat[k].get("path") for k in cat if k not in on_disk)

    # Genre check, both directions.
    series_present = {b["series"] for b in books}
    orphan_genre_keys = sorted(set(genres) - series_present)
    ungenred = sorted(series_present - set(genres))

    return {
        "books": books,
        "series": sorted(series_present),
        "genres": sorted({b["genre"] for b in books}),
        "report": {
            "on_disk": len(books),
            "catalogued": sum(1 for b in books if b["catalogued"]),
            "uncatalogued": uncatalogued,
            "missing": missing,
            "broken": broken,
            "rematched": rematched,
            "genre_rows": len(genres),
            "series_count": len(series_present),
            "orphan_genre_keys": orphan_genre_keys,
            "ungenred": ungenred,
            "genre_problems": genre_problems,
            "catalogue_error": cat_err,
            # Correct at build time. /api/library does not read this one -- it
            # calls cover_tally() on the rows, because by then a cover may have
            # been flagged or replaced and this number would be stale.
            "covers": cover_tally(books),
        },
    }


def cover_tally(books):
    """How many books of each cover kind, counted FROM the rows.

    Not a second tally kept alongside them. The cover kind of a book changes while the
    server runs -- flag a cover, upload one, remove one -- and those handlers write
    book["cover"] on the live index. A Counter filled once at build time cannot see
    that, and did not: it served 436 embedded / 56 tile while the rows it claimed to
    summarise said 435 / 57, every read, for as long as the server had been up.

    Derived, so there is nothing left to drift.
    """
    return dict(Counter(b.get("cover") for b in books))


def report_lines(rep):
    """The startup reconciliation, as lines. Prints what it measured, not just a verdict:
    a clean result over an empty set renders identically to a clean result otherwise."""
    out = [
        f"{rep['on_disk']} epubs on disk · {rep['catalogued']} catalogued · "
        f"{len(rep['uncatalogued'])} uncatalogued · "
        f"{len(rep['missing'])} catalogued-but-missing",
        f"{rep['series_count']} series · {rep['genre_rows']} genre rows · "
        f"{len(rep['ungenred'])} without a genre · "
        f"{len(rep['orphan_genre_keys'])} genre rows matching no series",
        "covers: " + " · ".join(f"{k} {v}" for k, v in
                                     sorted(rep.get("covers", {}).items())),
    ]
    if rep["catalogue_error"]:
        out.append(f"  ! {rep['catalogue_error']}")
    for label, items in (("uncatalogued", rep["uncatalogued"]),
                         ("missing", rep["missing"]),
                         ("no genre", rep["ungenred"]),
                         ("genre row matches no series", rep["orphan_genre_keys"]),
                         ("genres.csv", rep["genre_problems"]),
                         ("re-identified", rep["rematched"])):
        for x in items[:12]:
            out.append(f"  ! {label}: {x}")
        if len(items) > 12:
            out.append(f"  ! {label}: ... and {len(items) - 12} more")
    for rel, err in rep["broken"][:12]:
        out.append(f"  ! unreadable: {rel}  {err}")
    if rep["on_disk"] == 0:
        out.append("  ! nothing found -- is the library path right?")
    return out
