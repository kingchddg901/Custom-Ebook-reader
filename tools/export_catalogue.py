"""Write the whole library down, once, for a reader that cannot run this server.

  python tools/export_catalogue.py                 into the default staging folder
  python tools/export_catalogue.py D:\\phone        into a folder of your choosing
  python tools/export_catalogue.py --limit 20      a small one, to look at

WHAT IT IS FOR. The phone build has no Python behind it. It opens a folder of books
and answers the reader's own URLs out of a WebView, so everything the desktop works
out at request time has to be worked out HERE instead and handed over as a file.

WHAT IS IN IT, and why each piece has to be:

  * `library` -- exactly what GET /api/library returns: the books, the series, the
    genres and the counts. The shelf is built from this and nothing else.
  * `surfaces` -- exactly what GET /api/surfaces returns, so the object view knows
    each book's spine thickness and the height the faces were built at.
  * `books` -- one entry per book, exactly what GET /api/book/<id> returns: the
    spine in reading order and the chapter list.

THE CHAPTER LIST IS THE WHOLE POINT. reader/epub.py works it out from the NCX, or
from the spine when there is no usable one, through four hundred lines of
heuristics -- running headers that are not chapter names, headings that repeat,
headings that are not <h1>, numbers that recur. None of that is going to be written
a second time in Kotlin. So it is computed once, here, by the same function the
server calls: reader/server.py:book_payload. One definition, so the two can never
drift. Two definitions would agree on the day they were written and stop agreeing
quietly, and the symptom would be a chapter menu that is right at the desk and
wrong in your hand.

Speed is NOT the reason. Measured over a 40-book sample, the whole library parses in
about four seconds -- precomputing buys agreement, not time, and it is worth saying
so plainly because "too slow for a phone" is the plausible wrong reason that would
have led to the same code and a false note beside it.

WHAT IS NOT IN IT. No cover bytes and no face bytes: those live inside the epubs
themselves, put there by tools/embed_surfaces.py, which is why this file is 4 MB and
not 400. No reading positions -- those are the phone's own, reconciled with this box
when it can see it.

READ-ONLY against the library. It writes one file, into a folder you name, and the
default is a staging folder under %LOCALAPPDATA% rather than the library itself: the
library is books, and the copy you put on the phone is a different thing that merely
starts as one. (reader/'s MAY_WRITE allowlist does not reach here -- it governs the
server package only, and tools have always been allowed to write.)
"""
import argparse
import json
import os
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, epub, library, server, surfaces  # noqa: E402

# Bumped when the SHAPE of this file changes, so a phone holding an older one can
# say so rather than half-working. Not a cache token: the phone re-reads the file
# whenever it is replaced, because it reads it from a folder and not over a wire.
FORMAT = 1


def lan_url(cfg):
    """This machine's address on the wifi, or "" when it is not sharing.

    server.lan_ip() opens a UDP socket to work out which interface would be used to
    reach the outside; no packet leaves the machine. It can answer 127.0.0.1 when
    there is no network, which is useless to a phone, so that is treated as no
    address at all rather than written down as one.
    """
    if not cfg.get("lan"):
        return ""
    ip = server.lan_ip()
    if not ip or ip.startswith("127."):
        return ""
    return "http://%s:%d" % (ip, int(cfg["port"]))
NAME = "catalogue.json"
INSIDE = "bookreader/"


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def faces_in(path):
    """Which of our faces this book carries, from the zip's CENTRAL DIRECTORY only.

    Nothing is decompressed, which is both quick across 1,150 books and the only way
    to ask the question of the one book on this shelf that must not be opened.
    """
    try:
        with zipfile.ZipFile(path) as z:
            return {n[len(INSIDE):-len(".webp")] for n in z.namelist()
                    if n.startswith(INSIDE) and n.endswith(".webp")}
    except Exception:
        return set()


def build(cfg, books, idx, surf, want_faces=True):
    """-> (payload, [complaint, ...]). Complaints are about the LIBRARY, not this
    tool: a book whose faces never got embedded will show up on the phone as a
    flat spine, and the moment to find that out is now and not on the train."""
    out, notes = {}, []
    want = set(surfaces.KINDS)
    for b in books:
        full = os.path.join(cfg["library"], b["rel"])
        try:
            e = epub.open_epub(full)
            out[b["id"]] = server.book_payload(b, e)
        except Exception as ex:
            notes.append("%s: could not be read (%s)" % (b["rel"], type(ex).__name__))
            continue
        if want_faces:
            missing = want - faces_in(full)
            if missing:
                notes.append("%s: no %s inside it"
                             % (b["rel"], ", ".join(sorted(missing))))
    return out, notes


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default=None,
                    help="the folder to write %s into; "
                         "defaults to the phone staging folder" % NAME)
    ap.add_argument("--limit", type=int, default=0, help="only the first N books")
    ap.add_argument("--no-face-check", action="store_true",
                    help="skip looking inside each book for its six faces")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        books = idx["books"][:a.limit] if a.limit else idx["books"]
        surf = surfaces.summary(cfg, books)

        t0 = time.time()
        entries, notes = build(cfg, books, idx, surf, not a.no_face_check)
        took = time.time() - t0

        payload = {
            "format": FORMAT,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "resource_rev": server.RESOURCE_REV,
            # Where to find this machine, so the phone can reconcile its reading
            # places without anyone typing an address into it. The catalogue already
            # travels from here to the phone's folder, so it is the one channel
            # certain to be current: re-stage and the address comes with it.
            # Empty when the reader is not sharing on the wifi, because then there is
            # nothing on the other end to sync with.
            "server": lan_url(cfg),
            # The whole of /api/library, under the name the page asks for it by, so
            # the phone's route table is a lookup and not a translation.
            "library": {
                "books": books,
                "series": idx["series"],
                "genres": idx["genres"],
                "counts": {
                    "books": len(books),
                    "series": len(idx["series"]),
                    "genres": len(idx["genres"]),
                    "covers": library.cover_tally(books),
                },
            },
            # What GET /api/report ANSWERS -- not index["report"], which is its input.
            # The front page does rep.lines[0] with no guard, and report_lines() is
            # what puts `lines` there. Written out raw, the phone's front page threw
            # and said "Could not reach the server", in an app with no server.
            "report": server.report_payload(idx),
            "surfaces": surf,
            "books": entries,
        }

    out_dir = a.out or os.path.join(cfg["_paths"]["state"], "phone")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, NAME)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, dest)

    size = os.path.getsize(dest)
    epub_bytes = sum(os.path.getsize(os.path.join(cfg["library"], b["rel"]))
                     for b in books if os.path.isfile(
                         os.path.join(cfg["library"], b["rel"])))
    print("%d books, %d with a chapter list, parsed in %.1f s"
          % (len(books), len(entries), took))
    print("%s  ->  %s" % (human(size), dest))
    print("%.0f bytes a book" % (size / max(1, len(entries))))
    print()
    print("what the phone would hold: %s of books + %s of catalogue = %s"
          % (human(epub_bytes), human(size), human(epub_bytes + size)))
    if notes:
        print()
        print("%d book(s) the phone will not draw properly:" % len(notes))
        for n in notes[:12]:
            print("   %s" % n)
        if len(notes) > 12:
            print("   ... and %d more" % (len(notes) - 12))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
