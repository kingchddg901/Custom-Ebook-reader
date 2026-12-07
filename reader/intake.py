"""Books waiting to be imported, staged where the server is allowed to write.

A book is added to the library by `tools/import_books.py`, from a manifest naming the
series, the reading-order slot, the title, the author and the origin. Writing that JSON
by hand is the part worth removing: the decisions in it are judgement calls, and
judgement calls belong in front of you, not in a text editor.

So this module holds a staging area:

  intake\\<token>\\<the book's own filename>.epub     the file itself
  intake\\<token>\\cover.<ext>                        art to install once it is in
  intake\\<token>\\fields.json                        what you decided about it

and writes a manifest `tools/import_books.py` can read unchanged. **It does not touch
the library.** The server never has, two tests say so, and routing an import through
here rather than through a new library writer is what keeps that true. The one step that
moves files stays a command you type.

WHY THE COVER CANNOT BE INSTALLED HERE. A cover override is stored as `<book_id>.<ext>`,
and a book's id is `uuid.uuid4().hex[:16]`, minted the first time a scan sees the file
(reader/db.py:217). It is not a hash of the path or the bytes, so the id does not exist
until the book is in the library and has been scanned. The art is therefore held beside
the epub and installed afterwards, matched on the relative path this manifest already
knows -- never on the title, which gave ~300 false positives when this library was built.

WHAT IS REFUSED, AND WHY SO LITTLE. Only what cannot be a book at all: nothing arrived,
absurdly large, not a zip, will not parse, no spine. Those five were measured against
all 1125 books on the shelf and refuse none of them.

Everything else is REPORTED, not enforced -- the same choice `candidates.install_upload`
makes about cover shape, and for the same reason. Measured 2026-12-04, before this was
written: a `mimetype` entry that is not first in the zip would have refused three books
already on the shelf (Earth Awakens, The Hive, We Can Remember It for You Wholesale),
and the 20,000-character floor would have refused a Star Wars short story of 3,430. A
guard that rejects what the library already holds is a defect introduced, not a standard
upheld, so both of those come back as notes you can read and overrule.

This module never learns where the library is. That is not squeamishness: the moment it
joins `LibraryIsReadOnly.MAY_WRITE`, a test asserts no writer also reaches for the
library path. Everything library-side -- which shelves exist, which slots are taken,
whether a destination is occupied -- is read by the caller and passed in.
"""
import io
import json
import os
import re
import time
import uuid
import zipfile

DIRNAME = "intake"
FIELDS_FILE = "fields.json"

# A book is not a cover. The cover ceiling is 12 MB and books go well past it: the Harry
# Potter omnibus was 9.0 MB and one illustrated volume of it is 6.4 MB on its own.
MAX_INTAKE = 64 * 1024 * 1024

# Mirrors the floor in tools/import_books.py, which refuses to copy a book with less
# text than this. Stated here so the page can warn BEFORE you run the command, and
# pinned by a test that reads the number out of that tool rather than trusting this
# copy of it. Not enforced here -- see the module docstring for the book it would
# have refused.
TEXT_FLOOR = 20000

COVER_EXT = {"jpeg": "jpg", "png": "png", "webp": "webp", "gif": "gif"}

# What `library._parse_filename` splits on. A title or author containing it reads back
# as a different author entirely, so it is refused rather than noted: the filename is
# the book's identity on disk and this one is not recoverable by eye later.
SPLIT = " - "

# Windows reserves these whatever the extension. A staged file named `con.epub` cannot
# be created, and the failure arrives as a bare OSError from deep inside a write.
RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} \
    | {"lpt%d" % i for i in range(1, 10)}


def root(cfg):
    d = os.path.join(cfg["_paths"]["state"], DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


def item_dir(cfg, token):
    """The folder for one staged book, or None if the token is not one of ours.

    The token is checked against the shape we mint rather than merely joined and
    normalised: it arrives from a URL, and `..` or an absolute path would otherwise
    walk straight out of the staging area.
    """
    if not token or len(token) != 16 or any(c not in "0123456789abcdef" for c in token):
        return None
    d = os.path.join(root(cfg), token)
    return d if os.path.isdir(d) else None


def safe_filename(name):
    """-> a filename safe to create here, or "" if nothing usable is left.

    The same illegal-character rule `tools/import_books.py:100` applies to titles, plus
    the three things that rule does not cover: a path separator, which would place the
    file somewhere else entirely; a reserved device name; and a leading dot, which on
    this platform is merely odd but makes the file invisible to a casual listing.

    Both separators are cut before anything else, because the name arrives from a
    browser and `..\\..\\config.json` is a filename as far as a browser is concerned.
    """
    name = re.split(r"[\\/]", str(name or ""))[-1]
    name = re.sub(r'[<>:"/\\|?*]', "", name).strip().strip(".")
    if not name:
        return ""
    stem, ext = os.path.splitext(name)
    if stem.lower() in RESERVED:
        return ""
    if ext.lower() != ".epub":
        name = stem + ".epub"
    return name[:180]


def text_chars(e):
    """Visible characters across the whole spine, the way import_books.py counts them.

    Counted in full, with no early exit once a floor is cleared. An early exit was the
    first version of this and it was wrong in a way that would not have looked wrong:
    the page reports this number, so a book of 33,636 characters was described as
    25,227 -- the point at which the loop stopped caring. Reading every document of a
    6 MB book costs a few milliseconds, which is not worth one misleading figure.
    """
    n = 0
    for name in e.spine:
        b = e.read(name) or b""
        b = re.sub(rb"<[^>]+>", b" ", b)
        n += len(re.sub(rb"\s+", b" ", b).strip())
    return n


def inspect(path):
    """-> (ok, reason_or_facts). What this file is, read rather than assumed.

    The facts are what the page pre-fills from, so they come out of the book itself and
    not out of its filename: the shelf shows a book's own `dc:title` and `dc:creator` in
    preference to the catalogue, so these are what you will actually see.
    """
    from . import epub
    notes = []
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if not names:
                return False, "that archive is empty"
            if names[0] != "mimetype":
                notes.append("the mimetype entry is not first in the archive, which is "
                             "untidy but not fatal -- three books on the shelf are the "
                             "same")
            elif z.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
                notes.append("the mimetype entry is compressed, which is untidy but "
                             "not fatal")
    except zipfile.BadZipFile:
        return False, "that is not a zip file, so it cannot be an epub"
    except OSError as ex:
        return False, "could not be read (%s)" % type(ex).__name__
    try:
        e = epub.open_epub(path)
    except Exception as ex:
        return False, "will not open as an epub (%s)" % type(ex).__name__
    if not e.spine:
        return False, "has no readable documents in it"
    chars = text_chars(e)
    if chars < TEXT_FLOOR:
        notes.append("only %d characters of text, and the import command refuses "
                     "anything under %d -- it will not copy this as it stands"
                     % (chars, TEXT_FLOOR))
    cov = e.cover()
    cw, ch, cfmt = (cov["w"], cov["h"], cov["fmt"]) if cov else (0, 0, "")
    if not cov:
        notes.append("no cover in the book, so the shelf will draw a tile")
    return True, {
        "title": (e.meta.get("title") or "").strip(),
        "authors": list(e.authors),
        "author": " & ".join(e.authors),
        "identifier": e.identifier(),
        "spine": len(e.spine),
        "chars": chars,
        "cover_w": cw, "cover_h": ch, "cover_fmt": cfmt,
        "bytes": os.path.getsize(path),
        "notes": notes,
    }


def _write_json(path, obj):
    tmp = path + ".part"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def stage(cfg, blob, filename):
    """Put an uploaded book in the staging area. -> (ok, info-or-reason).

    The file keeps its own name, sanitised. That is not cosmetic: import_books.py sets
    the catalogue's `source_file` from `basename(src)`, so a staging name invents a
    provenance that has to be corrected by hand afterwards -- which is exactly what
    today's seven-book import needed.
    """
    if not blob:
        return False, "nothing arrived"
    if len(blob) > MAX_INTAKE:
        return False, "too big (%d MB; the limit is %d MB)" % (
            len(blob) // 1048576, MAX_INTAKE // 1048576)
    name = safe_filename(filename)
    if not name:
        return False, "that filename cannot be used here"
    token = uuid.uuid4().hex[:16]
    d = os.path.join(root(cfg), token)
    os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, name)
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)
    ok, facts = inspect(dest)
    if not ok:
        # Refused, so it does not sit in the queue looking importable.
        os.remove(dest)
        try:
            os.rmdir(d)
        except OSError:
            pass
        return False, facts
    _write_json(os.path.join(d, FIELDS_FILE), {
        "token": token, "filename": name, "staged": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "series": "", "order": "", "title": facts["title"],
        "author": facts["author"], "origin": "native epub",
        "source_library": "Downloads",
    })
    return True, dict(facts, token=token, filename=name)


def adopt(cfg, path):
    """Stage a book already on this machine, by reading it in. -> (ok, info-or-reason).

    A copy, not a move or a link. The file you picked is left exactly where it was: it
    is yours, it may be the only copy, and an import that silently empties a download
    folder is not a thing to build.
    """
    if not os.path.isfile(path):
        return False, "no such file"
    try:
        size = os.path.getsize(path)
    except OSError as ex:
        return False, "could not be read (%s)" % type(ex).__name__
    if size > MAX_INTAKE:
        return False, "too big (%d MB; the limit is %d MB)" % (
            size // 1048576, MAX_INTAKE // 1048576)
    with open(path, "rb") as fh:
        blob = fh.read()
    return stage(cfg, blob, os.path.basename(path))


def stage_cover(cfg, token, blob):
    """Hold cover art beside a staged book until the book has an id to attach it to."""
    from . import imgsize
    d = item_dir(cfg, token)
    if not d:
        return False, "that book is not in the queue"
    if not blob:
        return False, "nothing arrived"
    if len(blob) > 12 * 1024 * 1024:
        return False, "too big (%d MB; the limit is 12 MB)" % (len(blob) // 1048576)
    w, h, fmt = imgsize.dims(blob)
    if fmt not in COVER_EXT:
        return False, "that is not an image file"
    for ext in set(COVER_EXT.values()):
        old = os.path.join(d, "cover." + ext)
        if os.path.isfile(old):
            os.remove(old)
    dest = os.path.join(d, "cover." + COVER_EXT[fmt])
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)
    note = ""
    if h and not (0.45 <= w / h <= 0.95):
        note = "that is not shaped like a cover, but it is held"
    elif w < 300:
        note = "only %dpx wide, so it will look soft" % w
    return True, {"w": w, "h": h, "fmt": fmt, "bytes": len(blob), "note": note}


def cover_bytes(cfg, token):
    """-> the held art, or None. Read at the moment it is installed, not before."""
    d = item_dir(cfg, token)
    if not d:
        return None
    for ext in set(COVER_EXT.values()):
        p = os.path.join(d, "cover." + ext)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                return fh.read()
    return None


def epub_path(cfg, token):
    d = item_dir(cfg, token)
    if not d:
        return None
    for f in sorted(os.listdir(d)):
        if f.lower().endswith(".epub"):
            return os.path.join(d, f)
    return None


def check(fields):
    """-> (cleaned, problems). What must be true before a manifest is worth writing.

    Three of these the command does not check and cannot:

      * the order is zero-padded. import_books.py uses the value verbatim, so a "7"
        produces `7 - Title - Author.epub` and a shelf that sorts wrong. Padded here
        rather than reported, because there is only one thing it could mean.
      * the title and author do not contain " - ". library._parse_filename splits on
        the last one, so such a name reads back with a different author.
      * the title survives the illegal-character strip. A title made entirely of
        characters Windows forbids leaves an empty filename.
    """
    f = {k: str(v if v is not None else "").strip()
         for k, v in (fields or {}).items()}
    problems = []
    if not f.get("series"):
        problems.append("which shelf it goes on is not set")
    if not f.get("title"):
        problems.append("the title is empty")
    order = f.get("order", "")
    if order:
        if not order.isdigit():
            problems.append("the reading-order slot %r is not a number" % order)
        else:
            f["order"] = "%02d" % int(order)
    for key in ("title", "author", "series"):
        if SPLIT in f.get(key, ""):
            problems.append("the %s contains %r, which the filename parser reads as "
                            "the boundary between title and author" % (key, SPLIT))
    if f.get("title") and not re.sub(r'[<>:"/\\|?*]', "", f["title"]).strip():
        problems.append("nothing is left of that title once the characters Windows "
                        "forbids in a filename are removed")
    return f, problems


def destination(fields):
    """-> the relative path import_books.py will build, so it can be shown and checked.

    Deliberately mirrors that tool rather than importing it: reader/ does not depend on
    tools/, and a test asserts the two agree by running the real one.
    """
    def safe(s):
        return re.sub(r'[<>:"/\\|?*]', "", s or "").strip()
    name = safe(fields.get("title"))
    if fields.get("order"):
        name = "%s - %s" % (fields["order"], name)
    if fields.get("author"):
        name += " - %s" % safe(fields["author"])
    return os.path.join(safe(fields.get("series")), name + ".epub")


def queue(cfg):
    """-> [item, ...], oldest first. Each item carries what was decided and what the
    file itself says, so a disagreement between the two is visible rather than implied.
    """
    out = []
    base = root(cfg)
    for token in sorted(os.listdir(base)):
        d = os.path.join(base, token)
        if not os.path.isdir(d) or not item_dir(cfg, token):
            continue
        p = epub_path(cfg, token)
        if not p:
            continue
        fields = {}
        fp = os.path.join(d, FIELDS_FILE)
        if os.path.isfile(fp):
            try:
                with io.open(fp, encoding="utf-8") as fh:
                    fields = json.load(fh)
            except (OSError, ValueError):
                fields = {}
        ok, facts = inspect(p)
        cleaned, problems = check(fields)
        item = {"token": token, "filename": os.path.basename(p),
                "fields": cleaned, "problems": problems,
                "readable": ok, "facts": facts if ok else {},
                "reason": "" if ok else facts,
                "has_cover": cover_bytes(cfg, token) is not None,
                "destination": destination(cleaned) if not problems else ""}
        out.append(item)
    out.sort(key=lambda i: i["fields"].get("staged") or "")
    return out


def set_fields(cfg, token, fields):
    """-> (ok, item-or-reason). Stored as given; checked, not corrected, except the
    zero-padding that has only one meaning."""
    d = item_dir(cfg, token)
    if not d:
        return False, "that book is not in the queue"
    fp = os.path.join(d, FIELDS_FILE)
    cur = {}
    if os.path.isfile(fp):
        try:
            with io.open(fp, encoding="utf-8") as fh:
                cur = json.load(fh)
        except (OSError, ValueError):
            cur = {}
    allowed = ("series", "order", "title", "author", "origin", "source_library")
    cur.update({k: v for k, v in (fields or {}).items() if k in allowed})
    cur["token"] = token
    cleaned, problems = check(cur)
    cur.update({k: cleaned[k] for k in allowed if k in cleaned})
    _write_json(fp, cur)
    return True, {"fields": cur, "problems": problems,
                  "destination": destination(cur) if not problems else ""}


def discard(cfg, token):
    """Drop a staged book, and everything staged with it.

    A whole-folder delete rather than a file-by-file one, so a half-removed item cannot
    sit in the queue. It is safe for one reason worth stating: `item_dir` already
    refused anything that is not sixteen hex characters naming a real directory
    directly under our own staging root, so the path cannot have come from a caller.
    The belt-and-braces check below says the same thing again in the form a reader of
    this function can verify without going to look.
    """
    import shutil
    d = item_dir(cfg, token)
    if not d:
        return False
    base = root(cfg)
    if os.path.dirname(os.path.abspath(d)) != os.path.abspath(base):
        return False
    shutil.rmtree(d, ignore_errors=True)
    return not os.path.isdir(d)


def write_manifest(cfg, items, renumber=None, stamp=None):
    """-> (path, manifest). Exactly the shape tools/import_books.py already parses.

    One file for the whole queue rather than one per book, because the command takes a
    manifest and renumbering a shelf has to happen in one pass to be safe.
    """
    books = []
    for it in items:
        f = it["fields"]
        books.append({"src": epub_path(cfg, it["token"]),
                      "series": f.get("series", ""),
                      "order": f.get("order", ""),
                      "title": f.get("title", ""),
                      "author": f.get("author", ""),
                      "origin": f.get("origin") or "native epub",
                      "source_library": f.get("source_library") or "Downloads",
                      # Deliberately not "_rel": import_books.py computes that key
                      # itself and would overwrite whatever was here, so carrying one
                      # would be a second answer to a question that already has one.
                      "_token": it["token"]})
    man = {"renumber": list(renumber or []), "books": books}
    name = "import-%s.json" % (stamp or time.strftime("%Y-%m-%d-%H%M%S"))
    p = os.path.join(root(cfg), name)
    _write_json(p, man)
    return p, man
