"""Cover resolution, in precedence order:

  1. An override in %LOCALAPPDATA%\\BookReader\\covers\\<book-id>.{jpg,png,webp}
     This is how better covers get added, now or in a year, WITHOUT ever writing into the
     library -- the invariant the source collections have held throughout.
  2. The embedded cover, if it is wide enough and actually book-shaped.
  3. Otherwise: nothing, and the shelf draws a tile.

Measured over all 706: 704 have an embedded cover, but 126 are under 400px wide (62 of
them web thumbnails near 160x240) and 2 are magazine banners at 382x162. So 128 books get
a tile, and an undersized cover is never stretched into a blurry mess.

The tile is drawn by the shelf, in the page's own DOM, not generated here as an SVG --
an SVG loaded through <img> cannot load a web font, so a server-side tile could not use
OpenDyslexic. The accent colour is computed here so it is stable everywhere.
"""
import hashlib
import os

from . import epub, imgsize

OVERRIDE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
# Bump when cover resolution changes, so cached verdicts are discarded.
RESOLVE_REV = "2"
# Book covers run about 0.6-0.8 wide/high. Anything wider than tall is not a cover.
MAX_RATIO = 0.95


def accent(series):
    """A stable colour per series. Hue from the name, so a series looks the same forever."""
    h = int(hashlib.sha256(series.encode("utf-8")).hexdigest()[:8], 16)
    return h % 360


def override_path(cfg, book_id):
    d = cfg["_paths"]["covers"]
    for ext in OVERRIDE_EXT:
        p = os.path.join(d, book_id + ext)
        if os.path.isfile(p):
            return p
    return None


def source_path(cfg, book, full_path):
    """The file whose bytes become this book's cover art.

    An installed override when there is one, otherwise the epub the embedded cover is
    read out of. A tile has no art, so it has no source. One question asked in three
    places -- the shelf's cache token, the server's choice of what to serve, and the
    thumbnail builder's idea of what is out of date all need to know when the art for
    a book last changed.
    """
    if book.get("cover") == "tile":
        return ""
    return override_path(cfg, book["id"]) or full_path


def thumb_path(cfg, book_id):
    """Where a book's shelf-sized thumbnail lives, built or not."""
    return os.path.join(cfg["_paths"]["state"], "thumbs", book_id + ".jpg")


def fresh_thumb(cfg, book, full_path):
    """The thumbnail to serve for this book, or None to fall back to the full image.

    A thumbnail is a cache keyed only on book id, so replacing a cover leaves the old
    one sitting there and the shelf goes on showing art that is no longer on disk.
    Presence was the whole test until seven replaced Apprentice Adept covers stayed
    invisible through a rescan: correct overrides written at 11:23, thumbnails still
    from 02:11 the night before, and the shelf faithfully serving the old pictures.

    An out-of-date thumbnail is worse than no thumbnail. The full image is heavier but
    it is the right picture, so the shelf is correct whether or not anyone has run
    tools/make_thumbnails.py since the art changed -- and the builder uses the same
    rule to decide what to rebuild, which is why it lives here and not in the tool.
    """
    p = thumb_path(cfg, book["id"])
    src = source_path(cfg, book, full_path)
    try:
        return p if os.path.getmtime(p) >= os.path.getmtime(src) else None
    except OSError:
        return None


def resolve(cfg, db, book, full_path):
    """-> {"kind": "override"|"embedded"|"tile", "w", "h", "fmt", "why"}

    Cached in the db against the file fingerprint, so a re-converted book re-measures
    rather than keeping a verdict about content it no longer has.
    """
    ov = override_path(cfg, book["id"])
    if ov:
        with open(ov, "rb") as fh:
            w, h, fmt = imgsize.dims(fh.read(65536))
        return {"kind": "override", "w": w, "h": h, "fmt": fmt, "why": "override file"}

    # Your verdict outranks every measurement below. A cover can be 1200x1600 and
    # perfectly sharp and still be a generated placeholder with the title typed on it --
    # which no width or sharpness test can see, and your eye settles in a moment.
    v = db.one("SELECT verdict FROM cover_verdict WHERE book_id=?", (book["id"],))
    if v and v["verdict"] == "bad":
        return {"kind": "tile", "w": 0, "h": 0, "fmt": "",
                "why": "you marked this cover as not the real artwork"}

    fh_ = db.one("SELECT file_hash FROM books WHERE id=?", (book["id"],))
    fhash = fh_["file_hash"] if fh_ else ""
    # The cache key carries a LOGIC version as well as the file hash. The file not
    # changing does not mean the answer has not: improving cover resolution left
    # every cached verdict stale and invisible, because the books were untouched.
    fhash = f"{RESOLVE_REV}:{fhash}"
    row = db.one("SELECT * FROM cover_info WHERE book_id=? AND file_hash=?",
                 (book["id"], fhash))
    if row:
        w, h, fmt, name = row["w"], row["h"], row["fmt"], row["zip_name"]
        how = row["how"]
    else:
        c = epub.open_epub(full_path).cover()
        w, h, fmt, name, how = (c["w"], c["h"], c["fmt"], c["name"], c["how"]) if c \
            else (0, 0, "", "", "none-declared")
        db.run("INSERT OR REPLACE INTO cover_info"
               "(book_id,file_hash,zip_name,w,h,fmt,how,checked)"
               " VALUES(?,?,?,?,?,?,?,datetime('now'))",
               (book["id"], fhash, name, w, h, fmt, how))

    minw = cfg.get("min_cover_width", 400)
    if not name:
        return {"kind": "tile", "w": 0, "h": 0, "fmt": "", "why": "no cover in the book"}
    if fmt == "svg":
        return {"kind": "embedded", "w": w, "h": h, "fmt": fmt, "why": "vector"}
    if not w or not h:
        return {"kind": "tile", "w": w, "h": h, "fmt": fmt,
                "why": f"unreadable {fmt or 'image'} header"}
    if h and w / h > MAX_RATIO:
        return {"kind": "tile", "w": w, "h": h, "fmt": fmt,
                "why": f"not book-shaped ({w}x{h})"}
    if w < minw:
        return {"kind": "tile", "w": w, "h": h, "fmt": fmt,
                "why": f"only {w}px wide, below {minw}"}
    return {"kind": "embedded", "w": w, "h": h, "fmt": fmt, "why": f"{w}x{h}"}


def read(cfg, db, book, full_path):
    """-> (bytes, content_type) for a book whose cover kind is override or embedded."""
    ov = override_path(cfg, book["id"])
    if ov:
        with open(ov, "rb") as fh:
            b = fh.read()
        return b, imgsize.mime(imgsize.dims(b)[2])
    c = epub.open_epub(full_path).cover()
    if not c:
        return None, None
    return c["bytes"], imgsize.mime(c["fmt"])
