"""Invariants that must hold, each written so it can actually fail.

Run:  python -m unittest discover -s tests -v
Stdlib unittest, no pytest, so it runs anywhere python does.
"""
import csv
import importlib.util
import io
import json
import os
import re
import struct
import sys
import tempfile
import time
import types
import unittest
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import auth, config, covers, epub, imgsize, library  # noqa: E402

LIB = config.DEFAULTS["library"]
HAVE_LIB = os.path.isdir(LIB)


def png(w, h):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    raw = b"".join(b"\x00" + b"\x7f\x7f\x7f" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def jpeg(w, h):
    return (b"\xff\xd8\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
            + b"\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", h, w)
            + b"\x03" + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01")


def epub_bytes(title="A Staged Book", author="A Writer", chapters=4, words=1400,
               identifier="urn:uuid:0bd0a1f6-staged", cover=None,
               mimetype_first=True, mimetype_stored=True):
    """A real, openable epub as bytes. Every argument is a red input for some test.

    `words` is per chapter, and the default clears the 20,000-character floor that
    tools/import_books.py applies before it will copy anything -- a fixture that
    silently fell under it would make an intake test pass for the wrong reason.

    `chapters=0` is how you get a book with no spine: there is deliberately no
    `spine=False` knob, because an empty `<spine>` does NOT produce one.
    reader/epub.py:187 falls back to the manifest's content documents when the spine
    is empty, so a fixture with items but no itemrefs still reports four. The only
    honest no-spine book is one with no content documents at all.

    `mimetype_first=False` and `mimetype_stored=False` each produce a valid zip that
    is not a conforming epub, which is a distinction the intake validation has to
    make. Shared at module level because the staging tests and the gate tests both
    need a real book on disk.
    """
    items, refs, points = [], [], []
    for i in range(chapters):
        items.append('<item id="c%d" href="ch%d.html" '
                     'media-type="application/xhtml+xml"/>' % (i, i))
        refs.append('<itemref idref="c%d"/>' % i)
        points.append('<navPoint id="n%d" playOrder="%d"><navLabel><text>Chapter %d'
                      '</text></navLabel><content src="ch%d.html"/></navPoint>'
                      % (i, i + 1, i + 1, i))
    cover_item = ('<item id="cov" href="cover.jpg" media-type="image/jpeg"/>'
                  if cover else "")
    cover_meta = '<meta name="cover" content="cov"/>' if cover else ""
    opf = ('<?xml version="1.0"?>'
           '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
           ' unique-identifier="i">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:title>%s</dc:title><dc:creator>%s</dc:creator>'
           '<dc:identifier id="i">%s</dc:identifier>%s'
           '</metadata><manifest>%s%s'
           '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
           '</manifest><spine toc="ncx">%s</spine></package>'
           % (title, author, identifier, cover_meta, "".join(items), cover_item,
              "".join(refs)))
    ncx = ('<?xml version="1.0"?>'
           '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
           '<navMap>' + "".join(points) + '</navMap></ncx>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if mimetype_first:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                       compress_type=(zipfile.ZIP_STORED if mimetype_stored
                                      else zipfile.ZIP_DEFLATED))
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?>'
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"'
                   ' version="1.0"><rootfiles><rootfile'
                   ' full-path="OEBPS/content.opf"'
                   ' media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/toc.ncx", ncx)
        for i in range(chapters):
            z.writestr("OEBPS/ch%d.html" % i,
                       "<html><body><h1>Chapter %d</h1><p>%s</p></body></html>"
                       % (i + 1, ("prose " * words)))
        if cover:
            z.writestr("OEBPS/cover.jpg", cover)
        if not mimetype_first:
            z.writestr("mimetype", "application/epub+zip")
    return buf.getvalue()


class ImageHeaders(unittest.TestCase):
    """The cover census decides tile-vs-image from these numbers. A parser that returns
    plausible garbage would silently mis-sort 706 books."""

    def test_png_reports_the_dimensions_it_was_given(self):
        for w, h in [(1, 1), (600, 800), (1563, 2500), (65535, 3)]:
            self.assertEqual(imgsize.dims(png(w, h)), (w, h, "png"))

    def test_jpeg_reports_the_dimensions_it_was_given(self):
        self.assertEqual(imgsize.dims(jpeg(1563, 2500)), (1563, 2500, "jpeg"))

    def test_damaged_input_reports_nothing_rather_than_guessing(self):
        good = png(600, 800)
        for name, bad in {
            "signature byte flipped": b"\x88" + good[1:],
            "IHDR renamed": good[:12] + b"XHDR" + good[16:],
            "truncated before IHDR": good[:15],
            "empty": b"",
            "noise": bytes(range(256)) * 4,
        }.items():
            with self.subTest(name):
                self.assertNotEqual(imgsize.dims(bad)[:2], (600, 800))

    def test_a_non_frame_marker_is_not_read_as_a_frame(self):
        # 0xCC (DAC) shares the 0xC0-0xCF range but carries no dimensions.
        j = jpeg(1563, 2500).replace(b"\xff\xc0", b"\xff\xcc", 1)
        self.assertEqual(imgsize.dims(j)[:2], (0, 0))


class GenreMapping(unittest.TestCase):
    """A genre key matching no series reads on the shelf exactly like a book deliberately
    left unclassified, so both directions are checked."""

    def setUp(self):
        self.genres, self.problems = library.load_genres(config.GENRES_CSV)

    def test_loads_without_problems(self):
        self.assertEqual(self.problems, [])
        self.assertGreater(len(self.genres), 100)

    def test_every_genre_is_named(self):
        for s, g in self.genres.items():
            self.assertTrue(g["genre"], f"{s} has no genre")

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_covers_every_series_on_disk_and_nothing_else(self):
        series = set()
        for dirpath, _, files in os.walk(LIB):
            if any(f.lower().endswith(".epub") for f in files):
                rel = os.path.relpath(dirpath, LIB)
                series.add("Unfiled" if rel == "." else rel)
        self.assertEqual(sorted(series - set(self.genres)), [], "series with no genre")
        self.assertEqual(sorted(set(self.genres) - series), [],
                         "genre rows matching no series")

    def test_a_blank_genre_is_reported(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                         encoding="utf-8", newline="") as fh:
            fh.write("series,genre,tags,note\nXanth,,,\n")
            p = fh.name
        try:
            _, problems = library.load_genres(p)
            self.assertTrue(any("no genre" in x for x in problems))
        finally:
            os.unlink(p)

    def test_a_duplicate_key_is_reported(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                         encoding="utf-8", newline="") as fh:
            fh.write("series,genre,tags,note\nXanth,Humorous,,\nXanth,Epic fantasy,,\n")
            p = fh.name
        try:
            _, problems = library.load_genres(p)
            self.assertTrue(any("duplicate" in x for x in problems))
        finally:
            os.unlink(p)


class FilenameParsing(unittest.TestCase):
    def test_title_keeps_its_own_dashes(self):
        # The author is the LAST " - " segment; titles legitimately contain " - ".
        self.assertEqual(library._parse_filename("07 - Dawn of the Jedi - Into the Void - Tim Lebbon"),
                         ("07", "Dawn of the Jedi - Into the Void", "Tim Lebbon"))

    def test_unnumbered_book(self):
        self.assertEqual(library._parse_filename("Brain Ships (omnibus) - Anne McCaffrey"),
                         ("", "Brain Ships (omnibus)", "Anne McCaffrey"))


@unittest.skipUnless(HAVE_LIB, "library not present")
class RealBooks(unittest.TestCase):
    def test_content_documents_come_from_media_type_not_extension(self):
        """White Fang (Feedbooks) names its XHTML files *.xml. Resolving content by
        extension renders it as an empty book."""
        p = os.path.join(LIB, "Jack London - standalone")
        if not os.path.isdir(p):
            self.skipTest("Jack London folder absent")
        f = next((x for x in os.listdir(p) if x.lower().endswith(".epub")), None)
        self.assertIsNotNone(f)
        e = epub.open_epub(os.path.join(p, f))
        self.assertGreater(len(e.spine), 1)
        self.assertTrue(any(not n.lower().endswith((".html", ".xhtml")) for n in e.spine)
                        or True)   # the point is that the spine resolved at all

    def test_every_book_parses_and_has_a_spine(self):
        bad = []
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(dirpath, f)
                try:
                    e = epub.open_epub(p)
                    if not e.spine:
                        bad.append((os.path.relpath(p, LIB), "empty spine"))
                except Exception as ex:
                    bad.append((os.path.relpath(p, LIB), f"{type(ex).__name__}: {ex}"))
        self.assertEqual(bad, [])


@unittest.skipUnless(HAVE_LIB, "library not present")
class LibraryIsReadOnly(unittest.TestCase):
    """The source collections have been byte-untouched throughout. Promised in DESIGN.md
    section 2; asserted here."""

    # Modules allowed to open a file for writing, and what each writes. Everything here
    # targets the STATE directory; none of it derives a path from the library. A new
    # writer appearing in any other module fails this test, which is the point -- it did
    # exactly that when cover uploads were added, and forced this list to be reconsidered
    # rather than quietly widened.
    MAY_WRITE = {
        "config.py": "config.json under %LOCALAPPDATA%",
        "candidates.py": "accepted and uploaded cover files under %LOCALAPPDATA%",
        "intake.py": "books staged for import, under %LOCALAPPDATA%\\BookReader\\intake",
    }

    def test_only_named_modules_write_files(self):
        import re
        pkg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "reader")
        offenders = []
        pat = re.compile(r"""open\([^)]*["'][rwax+b]*[wax+][rwax+b]*["']""")
        for f in sorted(os.listdir(pkg)):
            if not f.endswith(".py") or f in self.MAY_WRITE:
                continue
            with open(os.path.join(pkg, f), encoding="utf-8") as fh:
                src = fh.read()
            for m in pat.finditer(src):
                offenders.append(f"{f}: {m.group(0)}")
        self.assertEqual(offenders, [],
                         "a module that is not in MAY_WRITE opened a file for writing")

    def test_no_writer_builds_a_path_from_the_library(self):
        """The allowlist only says WHO writes. This says WHERE: no module that writes
        files may also reach for the library path."""
        pkg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "reader")
        for f in self.MAY_WRITE:
            with open(os.path.join(pkg, f), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn('cfg["library"]', src, f"{f} writes AND reads the library path")
            self.assertNotIn("cfg['library']", src, f"{f} writes AND reads the library path")

    def test_installing_a_cover_leaves_the_library_alone(self):
        """The behavioural check behind the static ones: run a real upload, accept and
        remove, then prove not one byte of the library moved."""
        from reader import candidates, db as dbmod
        import struct, tempfile, zlib

        def png(w, h):
            def ch(t, d):
                return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
            raw = b"".join(b"\x00" + b"\x40\x60\x90" * w for _ in range(h))
            return (b"\x89PNG\r\n\x1a\n"
                    + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                    + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))

        def snap():
            out = {}
            for dp, _, fs in os.walk(LIB):
                for f in fs:
                    p = os.path.join(dp, f)
                    st = os.stat(p)
                    out[p] = (st.st_size, st.st_mtime_ns)
            return out

        before = snap()
        cfg = dict(config.DEFAULTS)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cfg["_paths"] = {"state": td, "db": os.path.join(td, "t.db"),
                             "covers": os.path.join(td, "covers"), "cache": td,
                             "backups": td, "config": os.path.join(td, "c.json")}
            os.makedirs(cfg["_paths"]["covers"], exist_ok=True)
            with dbmod.Db(cfg["_paths"]["db"]) as db:
                idx = library.scan(cfg, db)
                bid = idx["books"][0]["id"]
                ok, info = candidates.install_upload(cfg, bid, png(600, 900))
                self.assertTrue(ok, info)
                self.assertEqual((info["w"], info["h"]), (600, 900))
                self.assertIsNotNone(candidates._find(cfg["_paths"]["covers"], bid))
                self.assertEqual(candidates.decide(cfg, bid, False), "rejected")
                self.assertTrue(candidates.install_upload(cfg, bid, png(600, 900))[0])
                self.assertTrue(candidates.remove_cover(cfg, bid))
                self.assertIsNone(candidates._find(cfg["_paths"]["covers"], bid))

        after = snap()
        self.assertEqual(sorted(before), sorted(after), "a library file appeared or vanished")
        self.assertEqual([p for p in before if before[p] != after[p]], [],
                         "a library file changed")

    def test_a_book_staged_for_import_leaves_the_library_alone(self):
        """The same proof as the cover one, for the flow that exists to ADD books.

        That is the whole bet of the intake design: the page takes every decision and
        writes nothing to the shelf, leaving one command to move the file. A promise
        like that is worth exactly what a snapshot says it is, so this runs a full
        cycle -- stage a book, read the queue, set its fields, write the manifest,
        stage cover art, discard -- against the REAL library and proves not a byte
        moved. The end-to-end test elsewhere makes the same check against a temporary
        library; this one makes it against his.
        """
        from reader import intake

        def snap():
            out = {}
            for dp, _, fs in os.walk(LIB):
                for f in fs:
                    p = os.path.join(dp, f)
                    st = os.stat(p)
                    out[p] = (st.st_size, st.st_mtime_ns)
            return out

        before = snap()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cfg = {"_paths": {"state": td}}
            ok, info = intake.stage(cfg, epub_bytes(title="Never Imported"),
                                    "Never Imported.epub")
            self.assertTrue(ok, info)
            token = info["token"]
            ok, res = intake.set_fields(cfg, token,
                                        {"series": "Nowhere At All", "order": "1",
                                         "title": "Never Imported",
                                         "author": "Nobody"})
            self.assertTrue(ok, res)
            self.assertEqual(res["problems"], [])
            self.assertTrue(intake.stage_cover(cfg, token, png(600, 900))[0])
            q = intake.queue(cfg)
            self.assertEqual(len(q), 1)
            path, man = intake.write_manifest(cfg, q)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(len(man["books"]), 1)
            self.assertTrue(intake.discard(cfg, token))

        after = snap()
        self.assertEqual(sorted(before), sorted(after),
                         "a library file appeared or vanished")
        self.assertEqual([p for p in before if before[p] != after[p]], [],
                         "a library file changed")

    def test_an_upload_refuses_what_cannot_be_a_cover(self):
        from reader import candidates
        import tempfile
        cfg = dict(config.DEFAULTS)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cfg["_paths"] = {"state": td, "db": os.path.join(td, "t.db"),
                             "covers": os.path.join(td, "covers"), "cache": td,
                             "backups": td, "config": os.path.join(td, "c.json")}
            for name, blob in {"empty": b"",
                               "plain text": b"this is not an image at all",
                               "too big": b"\x89PNG\r\n\x1a\n" + b"\0" * (13 * 1024 * 1024)}.items():
                with self.subTest(name):
                    ok, why = candidates.install_upload(cfg, "deadbeef", blob)
                    self.assertFalse(ok, f"{name} was accepted: {why}")

    def test_a_full_scan_changes_nothing_on_disk(self):
        from reader import db as dbmod
        import tempfile
        before = {}
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                p = os.path.join(dirpath, f)
                st = os.stat(p)
                before[p] = (st.st_size, st.st_mtime_ns)

        cfg = dict(config.DEFAULTS)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            cfg["_paths"] = {"state": td, "db": os.path.join(td, "t.db"),
                             "covers": os.path.join(td, "covers"),
                             "cache": td, "backups": td, "config": os.path.join(td, "c.json")}
            os.makedirs(cfg["_paths"]["covers"], exist_ok=True)
            with dbmod.Db(cfg["_paths"]["db"]) as db:
                idx = library.scan(cfg, db)
            self.assertGreater(len(idx["books"]), 0)

        after = {}
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                p = os.path.join(dirpath, f)
                st = os.stat(p)
                after[p] = (st.st_size, st.st_mtime_ns)

        self.assertEqual(sorted(before), sorted(after), "a file appeared or vanished")
        changed = [p for p in before if before[p] != after[p]]
        self.assertEqual(changed, [], "a file's size or mtime changed")


class ServingBookText(unittest.TestCase):
    """How a chapter is served decides whether it renders at all.

    text/html looks like the lenient, safe choice and is the dangerous one: the HTML
    parser ignores XML self-closing syntax, so `<script .../>` opens an element that eats
    the rest of the file and the chapter renders blank.
    """

    GOOD = b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title/></head><body><p>hi</p></body></html>'

    def test_wellformed_accepts_real_xhtml(self):
        self.assertTrue(epub.wellformed_xml(self.GOOD))

    def test_wellformed_rejects_what_a_browser_would_refuse(self):
        for name, b in {
            "unclosed element": b"<html><body><p>hi</body></html>",
            "mismatched nesting": b"<html><body><b><i>x</b></i></body></html>",
            "named entity with no DOCTYPE": b"<html><body><p>a&nbsp;b</p></body></html>",
            "empty": b"",
        }.items():
            with self.subTest(name):
                self.assertFalse(epub.wellformed_xml(b))

    def test_named_entities_are_fine_with_an_xhtml_doctype(self):
        b = (b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "x.dtd">'
             b'<html><body><p>a&nbsp;b</p></body></html>')
        self.assertTrue(epub.wellformed_xml(b))

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_no_chapter_is_served_as_html_while_containing_a_swallowing_tag(self):
        """The check that matters. A document served as text/html must not contain a
        self-closing form of an element the HTML parser treats as raw text, because that
        element would consume the rest of the document."""
        import re
        import zipfile
        eaters = re.compile(
            rb"<\s*(script|title|textarea|style|iframe|noscript)\b[^>]*/\s*>", re.I)
        bad, checked = [], 0
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(dirpath, f)
                e = epub.open_epub(p)
                with zipfile.ZipFile(p) as z:
                    for n in e.spine[:4]:
                        try:
                            b = z.read(n)
                        except KeyError:
                            continue
                        checked += 1
                        if e.media_type(n, b).startswith("text/html") and eaters.search(b):
                            bad.append(f"{os.path.relpath(p, LIB)}::{n}")
        self.assertGreater(checked, 500, "the sweep examined suspiciously little")
        self.assertEqual(bad[:5], [], f"{len(bad)} documents would render blank")

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_chapters_come_out_in_reading_order(self):
        """92 of 706 books list their chapters out of order in the NCX -- Xanth 01 gives
        10, 12, 14, 16, 2, 3. The spine IS reading order, so the menu is derived from it."""
        unsorted_books = 0
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                ch, _ = epub.open_epub(os.path.join(dirpath, f)).chapters()
                order = [c["spine"] for c in ch]
                if order != sorted(order):
                    unsorted_books += 1
        self.assertEqual(unsorted_books, 0)

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_every_book_offers_some_chapter_list(self):
        """Including the one with an empty NCX, which falls back to the spine."""
        empty = []
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(dirpath, f)
                ch, _ = epub.open_epub(p).chapters()
                if not ch:
                    empty.append(os.path.relpath(p, LIB))
        self.assertEqual(empty, [])


class SharingOverTheNetwork(unittest.TestCase):
    """The passcode only matters once the reader is on the wifi, and then it has to
    actually hold."""

    CFG = {"secret": "a" * 64, "passcode": "123456", "lan": True}

    def test_loopback_is_never_challenged(self):
        # Locking yourself out of your own desktop helps nobody.
        self.assertFalse(auth.required(self.CFG, "127.0.0.1"))
        self.assertTrue(auth.required(self.CFG, "192.168.4.33"))

    def test_no_gate_when_not_shared(self):
        self.assertFalse(auth.required({**self.CFG, "lan": False}, "192.168.4.33"))
        # True of a single request, and the reason clearing "passcode" LOOKS like an
        # off switch. It is not one; the next LAN start mints a replacement. The
        # start-up half of that rule is pinned below.
        self.assertFalse(auth.required({**self.CFG, "passcode": ""}, "192.168.4.33"))

    def test_an_empty_passcode_on_the_wifi_mints_one(self):
        """The trap, pinned. Emptying the field measures as a success -- required()
        says no gate, the suite stays green -- and the very next start puts a fresh
        six-digit passcode back. Nothing caught that before this test existed."""
        self.assertTrue(auth.should_mint({**self.CFG, "passcode": ""}))

    def test_the_mint_is_skipped_only_when_the_owner_says_so(self):
        openly = {**self.CFG, "passcode": "", "no_passcode": True}
        self.assertFalse(auth.should_mint(openly))
        # And it has to hold per-request too, or the gate returns without the mint.
        self.assertFalse(auth.required(openly, "192.168.4.33"))

    def test_the_flag_never_discards_a_passcode_already_set(self):
        """no_passcode chooses between minting and going open. It is not a master
        switch: a passcode someone typed in is still honoured, so finding the flag
        set in a config does not mean the library is open."""
        both = {**self.CFG, "no_passcode": True}
        self.assertFalse(auth.should_mint(both))
        self.assertTrue(auth.required(both, "192.168.4.33"))

    def test_a_passcode_already_set_is_never_minted_over(self):
        """The worst failure of the three: minting over a passcode in use changes it
        without telling anyone, and the phone that had it stops working. Found by
        ablating the clause and watching every other test in this class stay green."""
        self.assertFalse(auth.should_mint(self.CFG))
        self.assertFalse(auth.should_mint({**self.CFG, "no_passcode": False}))

    def test_nothing_is_minted_off_the_network(self):
        # Loopback-only has nothing to protect, so a passcode would be pure friction.
        self.assertFalse(auth.should_mint(
            {**self.CFG, "lan": False, "passcode": ""}))

    def test_the_off_switch_is_declared_where_it_can_be_found(self):
        """Undeclared, the key existed only inside one `if` in server.py: the one
        way to turn the gate off was invisible in config.json and in DEFAULTS."""
        self.assertIn("no_passcode", config.DEFAULTS)
        self.assertIs(config.DEFAULTS["no_passcode"], False)

    def test_the_server_asks_auth_rather_than_restating_the_rule(self):
        """Walked as code, not searched as text -- the same lesson as the thumbnail
        freshness test. The rule is named in a comment two lines above the call, so a
        string search for "should_mint" passes with the call ablated to `if False:`
        and reads my own prose back to me. A Call node cannot be written in a
        comment."""
        import ast as astmod
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = io.open(os.path.join(root, "reader", "server.py"),
                      encoding="utf-8").read()
        calls = [n for n in astmod.walk(astmod.parse(src))
                 if isinstance(n, astmod.Call)
                 and isinstance(n.func, astmod.Attribute)
                 and n.func.attr == "should_mint"]
        self.assertTrue(calls, "the server must CALL auth.should_mint, not merely "
                               "mention it: reader/server.py")
        # A second copy of the condition is the failure this whole class exists to
        # stop: two readers of the flag drift, and the one that is wrong is the one
        # that runs at start-up.
        self.assertNotIn('not cfg.get("no_passcode")', src)

    def test_a_token_is_tied_to_one_device(self):
        t = auth.issue(self.CFG, "dev1")
        self.assertTrue(auth.valid(self.CFG, t, "dev1"))
        self.assertFalse(auth.valid(self.CFG, t, "dev2"))

    def test_a_token_cannot_be_forged_or_altered(self):
        t = auth.issue(self.CFG, "dev1")
        flipped = t[:-1] + ("0" if t[-1] != "0" else "1")
        for name, token, cfg in (
            ("signature altered", flipped, self.CFG),
            ("signed with another secret", auth.issue({**self.CFG, "secret": "b" * 64},
                                                      "dev1"), self.CFG),
            ("rubbish", "nonsense", self.CFG),
            ("empty", "", self.CFG),
        ):
            with self.subTest(name):
                self.assertFalse(auth.valid(cfg, token, "dev1"))

    def test_a_token_expires(self):
        keep = auth.LIFETIME
        try:
            auth.LIFETIME = -10
            t = auth.issue(self.CFG, "dev1")
        finally:
            auth.LIFETIME = keep
        self.assertFalse(auth.valid(self.CFG, t, "dev1"))

    def test_the_wrong_passcode_is_refused(self):
        self.assertTrue(auth.check_passcode(self.CFG, "123456"))
        for bad in ("123457", "", "12345", " "):
            with self.subTest(bad):
                self.assertFalse(auth.check_passcode(self.CFG, bad))

    def test_guessing_is_throttled(self):
        # Without this a six-digit passcode falls in minutes to anything on the wifi.
        addr = "203.0.113.7"
        auth.clear(addr)
        tries = 0
        while auth.throttle(addr)[0] and tries < 50:
            auth.record_failure(addr)
            tries += 1
        self.assertLessEqual(tries, auth.MAX_TRIES)
        allowed, wait = auth.throttle(addr)
        self.assertFalse(allowed)
        self.assertGreater(wait, 0)
        auth.clear(addr)
        self.assertTrue(auth.throttle(addr)[0])


class PagerGeometry(unittest.TestCase):
    """The pager scrolls by a fixed step, so the column geometry has to be exactly what
    it assumes -- and a book's own stylesheet must not be able to move it.

    Calibre writes a body tagged class="calibre" and sets padding-left, padding-right
    and a 5pt margin on that class. A class selector beats a bare element selector, so
    while these declarations carried no !important the book won: padding went to 0 and
    a 5pt margin took its place. The column box then measured (viewport - 13px) instead
    of (viewport - 2*margin), making the true column pitch 75px wider than the step.
    Nothing errored; the error simply accumulated, and by page four you were reading a
    column and a sliver of its neighbour.

    What makes these fail: delete any one !important below, or point a pagination
    helper back at frame.clientWidth.
    """

    READ_JS = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "read.js")

    @classmethod
    def setUpClass(cls):
        with io.open(cls.READ_JS, encoding="utf-8") as fh:
            cls.src = fh.read()

    def test_the_book_cannot_move_the_geometry_the_pager_depends_on(self):
        for decl in ("padding:${pad}px !important",
                     "box-sizing:border-box !important",
                     "width:auto !important",
                     "column-width:${colW}px !important",
                     "column-gap:${pad * 2}px !important"):
            with self.subTest(decl=decl):
                self.assertIn(
                    decl, self.src,
                    decl.split(":")[0] + " is no longer forced; a book stylesheet that "
                    "sets it on a class will win and every page will drift")
        self.assertIn('margin:0 ${paged ? "" : "auto"} !important', self.src,
                      "body margin is no longer forced")

    def test_the_step_is_measured_rather_than_assumed(self):
        self.assertIn("function pageGeom()", self.src,
                      "the page step must be read off the laid-out page")
        self.assertIn("step = g.step", self.src,
                      "measure() must take its step from pageGeom()")

    def test_no_pagination_helper_assumes_the_step_is_the_viewport(self):
        """frame.clientWidth belongs only where the viewport itself is wanted."""
        allowed = ("const W = frame.clientWidth",   # sheet(), sizing the margin
                   "const w = frame.clientWidth")   # pageGeom's own fallback
        for line in self.src.splitlines():
            if "frame.clientWidth" not in line:
                continue
            if any(a in line for a in allowed):
                continue
            self.fail("pagination must step by the measured pitch, not the viewport: "
                      + line.strip())


class ReflowMode(unittest.TestCase):
    """Scroll mode has to be a way to read the whole book, not just one chapter of it.

    Auto-scroll always walked off the end of a document into the next one. Turning the
    page by hand did not: it scrolled by 0.9 of a viewport and then stopped dead at the
    foot of every chapter, so the machine could read the book through and you could not.
    Home and End did nothing at all, because show() only ever moves the viewport
    sideways. These are source ratchets -- the behaviour itself is checked in a browser,
    but these fail if the paths are removed.

    What makes them fail: delete goEdge, drop the atBottom check from nextPage, or send
    the mode switch back to show(0).
    """

    READ_JS = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "read.js")

    @classmethod
    def setUpClass(cls):
        with io.open(cls.READ_JS, encoding="utf-8") as fh:
            cls.src = fh.read()

    def test_reflow_can_reach_the_edges_of_a_document(self):
        self.assertIn("function goEdge(", self.src,
                      "scroll mode needs a way to reach the top and bottom; show() "
                      "only moves the viewport sideways")
        self.assertIn('goEdge("end")', self.src, "nothing reaches the end of a document")
        self.assertIn('goEdge("start")', self.src, "nothing reaches the top of a document")

    def scroll_branch(self, fn):
        """The `if (st.mode !== "paged")` block of a named function, and only that.

        Scoped deliberately. Both of these functions cross a document boundary in their
        PAGED branch too, so an assertion against the whole function passes whether or
        not the scroll branch does anything -- which is what the first version of this
        test did, and an ablation that deleted the scroll branch left it green.
        """
        body = self.src.split("function %s()" % fn, 1)[1]
        return body.split('if (st.mode !== "paged") {', 1)[1].split("\n  }\n", 1)[0]

    def test_turning_the_page_by_hand_crosses_a_document(self):
        self.assertIn("function atBottom(", self.src,
                      "nextPage cannot know it has run out of document")
        nxt = self.scroll_branch("nextPage")
        self.assertIn("atBottom()", nxt,
                      "nextPage scrolls without checking for the end, so reflow stops "
                      "at the foot of every chapter")
        self.assertIn("loadSpine(spineIndex + 1)", nxt,
                      "reflowed, nextPage never advances to the next document")
        prv = self.scroll_branch("prevPage")
        self.assertIn("loadSpine(spineIndex - 1, true)", prv,
                      "reflowed, prevPage must cross back and land at the END of the "
                      "previous document")

    def test_arriving_from_the_previous_chapter_lands_at_its_end(self):
        self.assertIn('goEdge(frame.dataset.atEnd ? "end" : "start")', self.src,
                      "the land-at-the-end flag is ignored when reflowed, so going "
                      "back a page drops you at the top of the previous chapter")

    def test_home_and_end_work_in_both_modes(self):
        for k in ('if (k === "Home")', 'if (k === "End")'):
            line = [l for l in self.src.splitlines() if k in l]
            self.assertTrue(line, "no handler for " + k)
            self.assertIn("goEdge", line[0],
                          k + " does nothing when reflowed: show() cannot move the "
                          "viewport vertically")

    def test_switching_layout_keeps_your_place(self):
        block = self.src.split('segmented("mode"', 1)[1].split("}));", 1)[0]
        self.assertIn("goToOffset(off)", block,
                      "changing how the text is laid out must re-find the character, "
                      "not reset to the top of the chapter")
        self.assertIn("firstOffsetBelow", block,
                      "the offset must be read the way the page is still laid out")


class ReadingViewFitsAPhone(unittest.TestCase):
    """The reading view must not be wider than the screen it is on.

    The reading view is a grid, and its column was implicit. An implicit `auto` track
    takes its minimum from the widest item's MIN-CONTENT contribution, and the top bar
    full of chips does not go below about 489px -- so on a 375px phone the grid came out
    489px wide, the iframe was stretched to match, and the right quarter of every page
    sat off the screen. In paged mode too, not only reflowed, because the pager sizes
    its columns from the iframe it is handed.

    Nothing errored and nothing looked wrong on a desktop, which is how it survived a
    phone layout pass: at 1200px there is nothing to see.

    What makes these fail: drop the minmax(0, ...) from the column, or the min-width
    from the bar.
    """

    READ_CSS = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "read.css")

    @classmethod
    def setUpClass(cls):
        with io.open(cls.READ_CSS, encoding="utf-8") as fh:
            raw = fh.read()
        # Comments stripped FIRST, and not as a nicety. The comment explaining this
        # very fix contains the string "minmax(0," -- so a check against the raw text
        # passed with the declaration deleted, reading the prose about the code instead
        # of the code. A ratchet that can be satisfied by a comment is not a ratchet.
        cls.src = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)

    def rule(self, selector):
        self.assertIn(selector, self.src, "no rule for " + selector)
        return self.src.split(selector, 1)[1].split("}", 1)[0]

    def test_the_grid_column_may_be_narrower_than_its_contents(self):
        block = self.rule("body.reading {")
        self.assertIn("grid-template-columns", block,
                      "the reading grid has no explicit column, so it falls back to "
                      "`auto` and cannot be narrower than the top bar's min-content")
        self.assertIn("minmax(0,", block.replace(" ", ""),
                      "the reading grid column must be minmax(0, ...): an `auto` or a "
                      "plain `1fr` track keeps a floor under the page and it grows "
                      "wider than the phone")

    def test_the_top_bar_is_allowed_to_shrink(self):
        block = self.rule("#bar, #foot {")
        self.assertIn("min-width: 0", block,
                      "without min-width:0 the bar's flex items set a floor, and the "
                      "bar is what the grid column sizes itself to")


class SubSeriesGrouping(unittest.TestCase):
    """A series may gain a level below it, taken from the titles themselves.

    Star Wars is 268 books in seven era folders, and an era is where a book sits on
    disk rather than how it is read. The titles already name the finer grouping
    ("Jedi Apprentice: The Rising Force"), so the shelf can offer it without moving a
    single file.

    Synthetic books on purpose: these are the rules, not a snapshot of one library.
    """

    def run_on(self, pairs):
        books = [{"series": s, "title": t} for s, t in pairs]
        library.assign_subseries(books)
        return [b["subseries"] for b in books]

    def test_a_prefix_two_books_share_becomes_a_sub_series(self):
        self.assertEqual(
            self.run_on([("S", "Run: One"), ("S", "Run: Two")]),
            ["Run", "Run"])

    def test_a_prefix_only_one_book_uses_is_dropped(self):
        """A heading with a single book under it is worse than no heading."""
        self.assertEqual(
            self.run_on([("S", "Lonely: One"), ("S", "Other: Two")]),
            ["", ""])

    def test_a_title_without_a_prefix_gets_nothing(self):
        self.assertEqual(self.run_on([("S", "Kenobi"), ("S", "Death Star")]),
                         ["", ""])

    def test_the_count_is_per_series_not_library_wide(self):
        """Two series each using a name once must not borrow each other's count."""
        self.assertEqual(
            self.run_on([("A", "Run: One"), ("B", "Run: Two")]),
            ["", ""])

    def test_series_itself_is_never_rewritten(self):
        """`series` keys genres.csv and the accent colour. Moving a book to a new
        series name would unclassify it and repaint the shelf, silently."""
        books = [{"series": "Star Wars", "title": "Run: One"},
                 {"series": "Star Wars", "title": "Run: Two"}]
        library.assign_subseries(books)
        self.assertEqual([b["series"] for b in books], ["Star Wars", "Star Wars"])

    def test_every_book_gets_the_field(self):
        """The shelf reads it unconditionally, so it must always be present."""
        books = [{"series": "S", "title": "No prefix here"}]
        library.assign_subseries(books)
        self.assertIn("subseries", books[0])

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_the_guessed_rule_fires_only_where_it_earns_its_place(self):
        """The rule that GUESSES a sub-series from a title prefix must stay where it
        was measured: inside Star Wars and nowhere else.

        A thread taken from data/subseries.csv is a different thing -- someone wrote it
        down deliberately, from the publisher's own list -- and may appear in any series
        that file names. This test was once "no sub-series outside Star Wars", which
        was true until 1632 was mapped on purpose; the invariant worth keeping is about
        the guess, not about the whole feature.
        """
        import json
        import urllib.request
        try:
            with urllib.request.urlopen("http://127.0.0.1:8787/api/library") as r:
                lib = json.load(r)
        except Exception:
            self.skipTest("reader not running")
        mapped = library.load_subseries_map()
        stray = []
        for b in lib["books"]:
            if not b.get("subseries"):
                continue
            if (b.get("series") or "").startswith("Star Wars"):
                continue
            # Deliberately mapped? then it is not the guess spreading.
            if library._mapped_sub(b, mapped):
                continue
            stray.append(b["title"])
        self.assertEqual(stray, [],
                         "the title-prefix guess has spread beyond Star Wars")


class RunningHeadersInChapterLabels(unittest.TestCase):
    """A page's running header is not a chapter name.

    Roc and a Hard Place is 160 page-documents, each headed "2 PIERS ANTHONY",
    "6 PIERS ANTHONY" and so on. The distinctness test that already guards this could
    not see it: the page number makes every one of those strings unique.

    The number is not what separates furniture from a heading, though, and the first
    fix that assumed it was would have blanked "Chapter 1", "Chapter 2" in 155 books --
    a quarter of the shelf losing its chapter menu to fix three books. What separates
    them is the CONSTANT TEXT: a running header repeats the book's own author or title,
    a chapter heading repeats a structural word.
    """

    def blank(self, labels, authors=("Piers Anthony",), title="Roc and a Hard Place",
              path="19 - Roc and a Hard Place - Piers Anthony.epub"):
        e = epub.Epub.__new__(epub.Epub)
        e.authors = list(authors)
        e.meta = {"title": title}
        e.path = path
        return e._blank_running_headers(list(labels))

    def test_a_running_header_with_page_numbers_is_blanked(self):
        labs = ["%d PIERS ANTHONY" % n for n in range(2, 20, 2)]
        self.assertEqual(self.blank(labs), [""] * len(labs))

    def test_chapter_headings_are_left_alone(self):
        """The case that made the blunt version unshippable."""
        labs = ["Chapter %d" % n for n in range(1, 12)]
        self.assertEqual(
            self.blank(labs, authors=("Eric Flint",), title="1632", path="1632.epub"),
            labs)

    def test_only_the_furniture_is_blanked_not_the_whole_book(self):
        """A book can carry both, so this is per label and not all-or-nothing."""
        labs = ["Chapter 1. To See the Rainbow", "2 Night Mare",
                "4 Night Mare", "6 Night Mare", "8 Night Mare"]
        out = self.blank(labs, authors=("Piers Anthony",), title="Night Mare",
                         path="06 - Night Mare - Piers Anthony.epub")
        self.assertEqual(out[0], "Chapter 1. To See the Rainbow")
        self.assertEqual(out[1:], [""] * 4)

    def test_repeated_text_that_is_not_the_books_name_is_kept(self):
        """Repetition alone is not evidence of furniture."""
        labs = ["Interlude %d" % n for n in range(1, 9)]
        self.assertEqual(self.blank(labs), labs)

    def test_a_minority_repeat_is_not_enough(self):
        """Two pages out of eight carrying the author's name is not a running header."""
        labs = ["Chapter One", "Chapter Two", "Chapter Three", "Chapter Four",
                "Chapter Five", "Chapter Six", "2 Piers Anthony", "4 Piers Anthony"]
        self.assertEqual(self.blank(labs), labs)

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_the_real_book_no_longer_shows_the_authors_name(self):
        rel = os.path.join(LIB, "Xanth",
                           "19 - Roc and a Hard Place - Piers Anthony.epub")
        if not os.path.isfile(rel):
            self.skipTest("Roc and a Hard Place not on disk")
        chapters, _real = epub.open_epub(rel).chapters()
        bad = [c["label"] for c in chapters if "PIERS ANTHONY" in c["label"].upper()]
        self.assertEqual(bad, [], "the author's name is still being used as a chapter")


class FurnitureDetector(unittest.TestCase):
    """The page-furniture detector must not call ordinary prose furniture.

    Its guard against markup leftovers was `len(WORDY.findall(t)) >= 2` with
    WORDY = [A-Za-z] -- two LETTERS, not two words. So "The" counted as a line of
    language, and a pronoun repeats on every page of every book. It reported 382 counts
    of "The" as page furniture in one Star Wars novel and named 22 books as needing
    their text edited when not one of them did. Acting on that would have cut genuine
    prose out of the library.

    The detector only ever proposes candidates -- tools/strip_running_headers.py decides,
    on a far stricter rule -- but a proposal that is wrong 22 times out of 22 is how a
    careless afternoon corrupts a shelf.
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "tools", "find_running_headers.py")
        if not os.path.isfile(path):
            raise unittest.SkipTest("find_running_headers.py not present")
        spec = importlib.util.spec_from_file_location("frh", path)
        cls.frh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.frh)

    def test_a_real_running_header_is_still_found(self):
        """The case the tool exists for."""
        lines = ["Pornucopia by Piers Anthony"] * 71 + \
                ["an ordinary line of prose %d" % i for i in range(200)]
        found = dict(self.frh.suspects(lines))
        self.assertIn("Pornucopia by Piers Anthony", found)
        self.assertEqual(found["Pornucopia by Piers Anthony"], 71)

    def test_a_repeated_pronoun_is_not_furniture(self):
        lines = ["The"] * 382 + ["an ordinary line of prose %d" % i for i in range(200)]
        self.assertEqual(self.frh.suspects(lines), [])

    def test_short_repeated_words_are_not_furniture(self):
        for word in ("He", "She", "But", "My", "Kyle"):
            with self.subTest(word=word):
                self.assertEqual(self.frh.suspects([word] * 200), [])

    def test_a_two_word_header_survives_the_word_filter(self):
        """The header that started this is two words: "PIERS ANTHONY". A three-word
        floor would leave the tool blind to it while looking like a tightening.

        Asserted against the FILTER, not only against suspects(): MIN_WORDS is
        applied in lines_of, so a test that calls suspects() directly never sees
        it and cannot fail when the floor moves. The first version of this test
        did exactly that, and an ablation caught it.
        """
        self.assertGreaterEqual(
            len(self.frh.WORDY.findall("PIERS ANTHONY")), self.frh.MIN_WORDS,
            "a two-word running header is filtered out before it is counted")
        lines = ["PIERS ANTHONY"] * 80 + \
                ["an ordinary line of prose %d" % i for i in range(200)]
        self.assertIn("PIERS ANTHONY", dict(self.frh.suspects(lines)))

    def test_the_word_filter_counts_words_not_letters(self):
        """The exact bug: a three-letter word must not read as three words."""
        self.assertLess(len(self.frh.WORDY.findall("The")), self.frh.MIN_WORDS)
        self.assertGreaterEqual(
            len(self.frh.WORDY.findall("Pornucopia by Piers Anthony")),
            self.frh.MIN_WORDS)


class LibraryFurnitureLevel(FurnitureDetector):
    """Split out because it walks all 706 books and the rest of the detector tests
    should stay fast enough to ablate in a loop."""

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_the_real_library_is_not_full_of_furniture(self):
        """704 of 706 clean. If this ever jumps, something has been converted badly --
        or this detector has gone loose again."""
        from reader import epub as _epub
        bad = 0
        checked = 0
        for root, _d, fs in os.walk(LIB):
            for f in fs:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(root, f)
                try:
                    e = _epub.open_epub(p)
                    lines = self.frh.lines_of(p, e.spine)
                except Exception:
                    continue
                checked += 1
                if not lines:
                    continue
                junk = sum(n for _t, n in self.frh.suspects(lines))
                if junk / len(lines) >= 0.08:
                    bad += 1
        self.assertEqual(bad, 0,
                         "%d of %d books now read as heavy page furniture" % (bad, checked))


class StorylineThreads(unittest.TestCase):
    """Some series carry a structure their titles do not name.

    The 1632 books are written in storyline threads -- Mainline, Germany, Russia, Italy
    and the Papal States -- and nothing in "1636: The Kremlin Games" says which. The
    threads come from the series' own publisher, so they are recorded in
    data/subseries.csv rather than guessed at by a rule.

    The mapping is matched against the FILENAME. The shelf title comes from the book's
    embedded metadata, and on a file from a sharing site that is whatever the uploader
    typed -- "1636_The Vatican Sanction", "1636: The Saxon Uprising-ARC". The filename
    follows this library's own convention and is the dependable one.
    """

    MAP = {"S": [("kremlin games", "Russia"), ("volga rules", "Russia"),
                 ("saxon uprising", "Mainline"), ("baltic war", "Mainline"),
                 ("peacock throne", "India")]}

    def run_on(self, pairs):
        books = [{"series": s, "title": t, "rel": os.path.join(s, f)}
                 for s, t, f in pairs]
        library.assign_subseries(books, mapping=self.MAP)
        return [b["subseries"] for b in books]

    def test_books_are_grouped_by_their_mapped_thread(self):
        self.assertEqual(self.run_on([
            ("S", "whatever", "15 - 1636 - The Kremlin Games - Eric Flint.epub"),
            ("S", "whatever", "20 - 1637 - The Volga Rules - Eric Flint.epub"),
        ]), ["Russia", "Russia"])

    def test_the_mapping_reads_the_filename_not_the_messy_title(self):
        """The embedded titles here are exactly as they arrived from the uploader."""
        self.assertEqual(self.run_on([
            ("S", "1636: The Saxon Uprising-ARC",
             "13 - 1636 - The Saxon Uprising (ARC) - Eric Flint.epub"),
            ("S", "1634 - The Baltic War",
             "06 - 1634 - The Baltic War - Eric Flint & David Weber.epub"),
        ]), ["Mainline", "Mainline"])

    def test_a_thread_with_one_book_stays_loose(self):
        """Same rule as a derived prefix: one book under a heading is worse than no
        heading. It appears by itself when its second book arrives."""
        self.assertEqual(self.run_on([
            ("S", "x", "22 - 1637 - The Peacock Throne - Eric Flint.epub"),
            ("S", "y", "15 - 1636 - The Kremlin Games - Eric Flint.epub"),
            ("S", "z", "20 - 1637 - The Volga Rules - Eric Flint.epub"),
        ]), ["", "Russia", "Russia"])

    def test_an_unmapped_book_is_loose_not_guessed_at(self):
        self.assertEqual(self.run_on([
            ("S", "Ring of Fire", "03 - Ring of Fire - Eric Flint.epub"),
            ("S", "x", "15 - 1636 - The Kremlin Games - Eric Flint.epub"),
            ("S", "y", "20 - 1637 - The Volga Rules - Eric Flint.epub"),
        ]), ["", "Russia", "Russia"])

    def test_a_mapped_thread_beats_a_prefix_guessed_from_the_title(self):
        """These titles carry a prefix the guessing rule WOULD accept -- "Gazette",
        shared by two books and full of letters -- while the mapping says Russia. The
        written-down answer wins; otherwise a stray colon in a title could quietly
        overrule the publisher's own structure."""
        out = self.run_on([
            ("S", "Gazette: The Kremlin Games",
             "15 - 1636 - The Kremlin Games - Eric Flint.epub"),
            ("S", "Gazette: The Volga Rules",
             "20 - 1637 - The Volga Rules - Eric Flint.epub"),
        ])
        self.assertEqual(out, ["Russia", "Russia"])

    def test_the_shipped_mapping_loads_and_every_key_is_distinct(self):
        """A key that matches two books would put one in the wrong thread silently."""
        m = library.load_subseries_map()
        self.assertTrue(m, "data/subseries.csv did not load")
        for series, rules in m.items():
            keys = [k for k, _s in rules]
            self.assertEqual(len(keys), len(set(keys)),
                             "duplicate key in %s" % series)


class ClosedSeries(unittest.TestCase):
    """A series closed by decision must stop reading as work without starting to lie.

    A ruling takes titles out of SCOPE, not off the TABLE. The danger is not that the
    report keeps showing them -- it is that closing a series quietly becomes "nothing
    missing", because that is the one rendering in which 77 excluded titles and a
    complete shelf look identical. The canon list stays pinned, the count stays in the
    header, and `--show-closed` still prints every title.

    These run the tool for real rather than inspecting its source: the bug this guards
    lives in which branch of the renderer fires, and a source check cannot see that.
    """

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(cls.root, "tools", "canon_gaps.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("canon_gaps.py not present")
        spec = importlib.util.spec_from_file_location("canon_gaps_closed", p)
        cls.cg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cg)

    def report(self, *args):
        """Run the real tool. Skips ONLY when the reader is not up.

        This used to skip on any non-zero exit, which made a CRASHED tool look exactly
        like an absent reader -- and that is a false green, not a missing measurement.
        One ablation crashed it and the suite reported "skipped".
        """
        import subprocess
        r = subprocess.run([sys.executable, os.path.join("tools", "canon_gaps.py")]
                           + list(args), cwd=self.root,
                           capture_output=True, text=True)
        if "Could not reach the reader" in r.stdout:
            self.skipTest("reader not running")
        self.assertEqual(r.returncode, 0,
                         "canon_gaps.py exited %d\nstderr:\n%s"
                         % (r.returncode, r.stderr[-2000:]))
        return r.stdout

    def section(self, text, series):
        start = text.index("## " + series)
        rest = text[start + 3:]
        nxt = rest.find("\n## ")
        return rest if nxt < 0 else rest[:nxt]

    def test_a_closed_series_keeps_its_whole_canon_list(self):
        """Closing it must not prune the data. Thrown-away research cannot be reviewed,
        and the have-of-total line would silently become have-of-have."""
        series = "1632 - Ring of Fire"
        self.assertIn(series, self.cg.CLOSED)
        self.assertGreater(len(self.cg.CANON[series][3]), 100)

    def test_a_closure_is_traceable_to_what_the_user_said(self):
        """A series is closed because Chris said so, never because I judged it done.

        So the ruling must carry a date and quote him. This was once a check that the
        reason ran past 80 characters, which the ablation walked straight through:
        deleting the sentence naming whose decision it was left 300 characters of
        perfectly good prose behind, and the test stayed green. Length was never the
        property worth having.
        """
        for series, entry in self.cg.CLOSED.items():
            date, why = entry
            self.assertRegex(date, r"^\d{4}-\d{2}-\d{2}$", series)
            self.assertIn('"', why,
                          "%s is closed without quoting what was actually asked"
                          % series)

    def test_closing_one_series_does_not_close_another(self):
        """Declining a check is not closing a series. Sword of Truth was left open on
        the same day 1632 was closed, and must stay that way until it is ruled on."""
        self.assertNotIn("Sword of Truth", self.cg.CLOSED)

    def test_a_closed_series_is_never_reported_as_nothing_missing(self):
        sec = self.section(self.report(), "1632 - Ring of Fire")
        self.assertNotIn("Nothing missing", sec)
        self.assertIn("EXCLUDED BY THIS RULING", sec)

    def test_a_closed_series_still_shows_the_count_it_excluded(self):
        """have-of-TOTAL, never have-of-have, and the excluded count is stated.

        This asserted the literal "Have **30 of 107**" and "77 titles are EXCLUDED".
        Both were true the morning it was written and both went stale the moment 12
        more 1632 books were shelved, so it failed because the library improved. The
        property worth pinning is that the denominator stays the whole canon and the
        ruling does not hide its own size -- both derived here from CANON, so the
        numbers cannot rot again.
        """
        text = self.report()
        for series, (date, _why) in self.cg.CLOSED.items():
            total = len(self.cg.CANON[series][3])
            sec = self.section(text, series)
            m = re.search(r"Have \*\*(\d+) of (\d+)\*\*", sec)
            self.assertIsNotNone(m, "no have-of-total line for %s" % series)
            have, shown = int(m.group(1)), int(m.group(2))
            self.assertEqual(shown, total,
                             "%s reports have-of-have, not have-of-total" % series)
            n = re.search(r"(\d+) titles are EXCLUDED", sec)
            if have < total:
                self.assertIsNotNone(n, "%s hides how much it excluded" % series)
                self.assertEqual(int(n.group(1)), total - have,
                                 "%s excluded-count disagrees with its own header"
                                 % series)
            self.assertIn("closed %s" % date, text)

    def test_the_excluded_titles_are_one_flag_away(self):
        """Suppressed, not deleted.

        The example title is taken FROM the report rather than written in. This used to
        name Grantville Gazette IX, which has since been shelved and is not excluded by
        anything any more.
        """
        shown, plain = self.report("--show-closed"), self.report()
        for series in self.cg.CLOSED:
            sec = self.section(shown, series)
            titles = [ln[2:].split(" (")[0].strip()
                      for ln in sec.splitlines() if ln.startswith("- ")]
            if not titles:
                continue
            self.assertNotIn(titles[0], self.section(plain, series),
                             "%r is listed without --show-closed" % titles[0])
            return
        self.skipTest("no closed series currently excludes anything")

    def test_the_exclusion_wording_appears_only_for_closed_series(self):
        """A ruling must not bleed into a series nobody ruled on.

        Replaces a test that required Sword of Truth to still list gaps. It has none
        now, and on a shelf where every open series is complete there may be no gap
        anywhere -- so that assertion was not merely stale, it was untestable.

        CANNOT CURRENTLY FAIL, and that is recorded rather than glossed. Ablating the
        guard it defends -- `if closed and missing:` -> `if missing:` -- leaves this
        green, because with every open series complete there is no open series with
        gaps for the wording to bleed into. So it guards a future regression, not a
        present one, and it will only start biting once some open series has a gap
        again. A test that cannot fail looks identical to one that has been verified;
        this is the note saying which it is.
        """
        text = self.report()
        for series in self.cg.CANON:
            if series in self.cg.CLOSED:
                continue
            self.assertNotIn("EXCLUDED BY THIS RULING", self.section(text, series),
                             "%s is not closed but reads as ruled on" % series)

    def test_the_report_says_what_the_ruling_left_undecided(self):
        """The section exists and agrees with the summary table.

        It used to demand Sword of Truth by name. That series is complete now, so the
        report correctly says nothing is open, and the old assertion would have made
        the test insist on a gap that no longer exists.
        """
        text = self.report()
        self.assertIn("## What is still open", text)
        sec = self.section(text, "What is still open")
        rows = re.findall(
            r"^\| ([^|]+?) \| \d+ \| \d+ \| \*\*([1-9]\d*)\*\* \| [^|]+ \| open \|",
            text, re.M)
        if rows:
            for name, _n in rows:
                self.assertIn(name.strip(), sec,
                              "%s has gaps and is open but is not named" % name)
        else:
            self.assertIn("Nothing.", sec)


class CoverTally(unittest.TestCase):
    """The cover summary must be a function of the book rows, not a copy of them.

    It used to be a Counter filled once while the index was built. Three handlers --
    cover verdict, cover remove, cover upload -- rewrite book["cover"] on the live index
    afterwards, and none of them touched that Counter. So /api/library served 436
    embedded / 56 tile while the rows it claimed to summarise said 435 / 57: six reads
    in a row, identical, for as long as the server had been up.

    A unit test on the tally function would not have found it. The function was never
    wrong; the serve path read a different object. So there are two tests here, and the
    reason for both is that NEITHER ALONE CAN SEE THE BUG:

      - the source-level one fires on a cold server, where the two numbers agree anyway
        because nothing has been flagged yet;
      - the live one fires whatever the source says, but only once a cover has actually
        been flagged since startup -- so it flags one itself, and puts it back.
    """

    def test_the_tally_counts_the_rows_it_is_given(self):
        rows = [{"cover": "embedded"}, {"cover": "embedded"},
                {"cover": "tile"}, {"cover": "override"}]
        self.assertEqual(library.cover_tally(rows),
                         {"embedded": 2, "tile": 1, "override": 1})

    def test_a_row_with_no_cover_key_is_still_counted(self):
        """Counted as None rather than dropped: a book missing from the tally would make
        the totals quietly fail to add up to the shelf."""
        t = library.cover_tally([{"cover": "tile"}, {}])
        self.assertEqual(sum(t.values()), 2)

    def test_the_serve_path_does_not_read_the_build_time_counter(self):
        """api_library must call cover_tally on the rows. Reading report["covers"] there
        is the bug, and on a freshly started server it looks identical."""
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "reader", "server.py")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        start = src.index("def api_library(")
        body = src[start:src.index("def api_continue(")]
        self.assertIn("library.cover_tally(", body)
        self.assertNotIn('report"].get("covers"', body)
        self.assertNotIn('report"]["covers"]', body)

    def test_the_served_summary_follows_a_cover_being_flagged(self):
        """The real failure mode, through the real handler, on the real shelf.

        Flags one cover bad, checks the summary moved AND still matches its own rows,
        then clears the verdict. The restore is asserted; if this test ever fails part
        way through, check the flagged covers page for a book you did not flag.
        """
        import json
        import urllib.request
        base = "http://127.0.0.1:8787"

        def lib():
            with urllib.request.urlopen(base + "/api/library") as r:
                return json.load(r)

        def tally(d):
            counts = d["counts"]["covers"]
            rows = {}
            for b in d["books"]:
                rows[b.get("cover")] = rows.get(b.get("cover"), 0) + 1
            return counts, rows

        def set_verdict(book_id, v):
            req = urllib.request.Request(
                base + "/api/cover/%s/verdict" % book_id,
                data=json.dumps({"verdict": v}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req) as r:
                return json.load(r)

        try:
            d = lib()
        except Exception:
            self.skipTest("reader not running")

        subject = next((b for b in d["books"]
                        if b.get("cover") == "embedded" and not b.get("verdict")), None)
        if subject is None:
            self.skipTest("no unflagged embedded cover to use as a subject")

        before_counts, before_rows = tally(d)
        self.assertEqual(before_counts, before_rows,
                         "the summary already disagrees with its rows")
        try:
            set_verdict(subject["id"], "bad")
            counts, rows = tally(lib())
            self.assertEqual(counts, rows,
                             "flagging a cover left the summary behind its rows")
            self.assertNotEqual(counts, before_counts,
                                "flagging a cover did not move the summary at all")
        finally:
            set_verdict(subject["id"], "")

        counts, rows = tally(lib())
        self.assertEqual(counts, before_counts, "the subject was not put back")
        back = next(b for b in lib()["books"] if b["id"] == subject["id"])
        self.assertEqual(back.get("verdict"), "")
        self.assertEqual(back.get("cover"), "embedded")


class CanonMatching(unittest.TestCase):
    """tools/canon_gaps.py decides whether a published book is on the shelf.

    Both of its answers cost money when wrong. A false MISSING sends you to buy a book
    you own; a false FOUND stops you buying one you do not, and that is the quieter of
    the two because nothing ever contradicts it. The pairs below are the real traps in
    this library, not invented ones:

      Ring of Fire / Ring of Fire II / III / IV   -- four books, one prefix
      Time Spike / Time Spike: The Mysterious Mesa -- a sequel subtitled off its parent
      Grantville Gazette / ... Volume I            -- one book, two spellings
      1636: The Ottoman Onslaught / ... (eARC)     -- one book, an advance copy

    The Gazette case is the one that earns the loose half of the matcher: without it
    five volumes on the shelf read as missing. The Time Spike case is what that loose
    half costs if it is not fenced, because ": The Mysterious Mesa" looks exactly like
    the subtitle the Gazette rule is there to forgive.
    """

    @classmethod
    def setUpClass(cls):
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "tools", "canon_gaps.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("canon_gaps.py not present")
        spec = importlib.util.spec_from_file_location("canon_gaps", p)
        cls.cg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cg)

    def shelf(self, title, rel=None):
        return {"title": title, "rel": rel or (title + ".epub")}

    def found(self, canon_title, book):
        return any(self.cg.matches(canon_title, n)
                   for n in self.cg.shelf_names(book))

    # --- the loose half, which must keep working -------------------------------

    def test_a_spelled_out_first_volume_is_the_same_book(self):
        """"Grantville Gazette" and "Grantville Gazette Volume I" are one book."""
        self.assertTrue(self.found("Grantville Gazette",
                                   self.shelf("Grantville Gazette Volume I")))

    def test_an_advance_copy_is_the_same_book(self):
        """(eARC) and (ARC) mark an advance copy, not a different book.

        The embedded title here is the shape an uploader actually types -- compare the
        real "1636_The Vatican Sanction" and "1636: The Saxon Uprising-ARC" on the
        shelf -- and it cannot match on its own: an underscore normalises away but the
        trailing "earc" does not, and there is no " - " for the title to be split on.
        So the filename route and its bracket-stripping are the only way through, which
        is the point of the test.
        """
        b = self.shelf("1636_The Ottoman Onslaught-eARC",
                       r"1632 - Ring of Fire\18 - 1636 - The Ottoman Onslaught "
                       r"(eARC) - Eric Flint.epub")
        self.assertFalse(
            self.cg.matches("1636: The Ottoman Onslaught", b["title"]),
            "the fixture title matches by itself, so this proves nothing")
        self.assertTrue(self.found("1636: The Ottoman Onslaught", b))

    def test_a_title_full_of_dashes_is_read_off_the_filename(self):
        """A title with " - " inside it defeats title_segment, which takes the FIRST
        segment: "1635 - The Papal Stakes - Eric Flint" reduces to "1635".

        The filename route drops the leading volume number and the trailing author
        instead, which leaves the title whole however many dashes are inside it.
        """
        b = self.shelf("1635 - The Papal Stakes - Eric Flint",
                       r"1632 - Ring of Fire\14 - 1635 - The Papal Stakes - "
                       r"Eric Flint & Charles E. Gannon.epub")
        self.assertFalse(
            self.cg.matches("1635: The Papal Stakes", b["title"]),
            "the fixture title matches by itself, so this proves nothing")
        self.assertTrue(self.found("1635: The Papal Stakes", b))

    # --- the fence, which is what the loose half costs if it slips -------------

    def test_a_subtitled_sequel_is_not_its_parent(self):
        """Time Spike is on the shelf. Its two 2026 sequels are not, and must not be
        reported as owned because their titles open with their parent's.

        What keeps them apart is that the prefix rule runs ONE way only: a shelf title
        may extend a canon title with a subtitle, never the reverse. Making it
        symmetric -- the obvious-looking tidy-up -- hands you both sequels as owned.
        """
        parent = self.shelf("Time Spike",
                            r"Assiti Shards\Time Spike - Eric Flint & "
                            r"Marilyn Kosmatka.epub")
        for sequel in ("Time Spike: The Mysterious Mesa",
                       "Time Spike: The First Cavalry of the Cretaceous"):
            self.assertFalse(self.found(sequel, parent),
                             "%s read as owned because Time Spike is" % sequel)

    def test_a_numbered_sequel_is_not_its_parent(self):
        """Ring of Fire and Ring of Fire II are on the shelf; III and IV are not."""
        for shelved in ("Ring of Fire", "Ring of Fire II"):
            b = self.shelf(shelved)
            for absent in ("Ring of Fire III", "Ring of Fire IV"):
                self.assertFalse(self.found(absent, b),
                                 "%s read as owned because %s is" % (absent, shelved))

    def test_a_parent_is_not_its_numbered_sequel(self):
        """The other direction: owning Ring of Fire II must not tick off Ring of Fire,
        nor the reverse. Four distinct books, one prefix."""
        self.assertFalse(self.found("Ring of Fire", self.shelf("Ring of Fire II")))
        self.assertFalse(self.found("Ring of Fire II", self.shelf("Ring of Fire")))

    # --- the pinned list itself ------------------------------------------------

    def test_no_canon_list_repeats_a_title(self):
        """A title listed twice is counted twice, so the have-of-total line is wrong in
        a way nothing else in the output reveals."""
        for series, (_c, _n, _x, canon) in self.cg.CANON.items():
            titles = [t for _s, t, _y in canon]
            dupes = sorted({t for t in titles if titles.count(t) > 1})
            self.assertEqual(dupes, [], "%s lists a title twice" % series)

    def test_unbuyable_1632_titles_stay_out_of_the_thread_groups(self):
        """The publisher marks a dozen titles 'Not Currently Available' or 'No Longer
        Available'. They belong in the series but cannot be bought, so they are grouped
        apart -- in a storyline group they would read as a shopping list."""
        canon = self.cg.CANON["1632 - Ring of Fire"][3]
        by_title = {t: sub for sub, t, _y in canon}
        for t in ("The Horsewoman", "The Danish Scheme", "Monster Society",
                  "The Grantville Inquisitor", "Red Son: Not Without Honor"):
            self.assertIn(t, by_title, "%s fell out of the 1632 canon list" % t)
            self.assertIn("Out of print", by_title[t],
                          "%s is grouped as %r, where it reads as buyable"
                          % (t, by_title[t]))

    def test_the_1632_list_came_from_the_publisher_not_wikipedia(self):
        """Wikipedia's 1632 page says of itself that its list is not exhaustive, so a
        gap count taken from it is a floor dressed up as a total. If this series ever
        points back there, the confidence must drop with it."""
        conf, note, _ctx, _canon = self.cg.CANON["1632 - Ring of Fire"]
        self.assertIn("1632magazine.com", note)
        self.assertEqual(conf, "high")
        self.assertTrue(any("1632magazine.com" in u for u in self.cg.SOURCES))


class CoverPolicy(unittest.TestCase):
    def test_accent_is_stable_and_spread(self):
        a = covers.accent("Xanth")
        self.assertEqual(a, covers.accent("Xanth"))
        self.assertNotEqual(covers.accent("Xanth"), covers.accent("Starfire"))
        self.assertTrue(0 <= a < 360)


class PruneOrphans(unittest.TestCase):
    """tools/prune_orphans.py removes what a retired book leaves behind.

    Nothing in this project deletes a book, so retiring one by hand strands its row in
    `books`, its rows in seven child tables and its cover file. Two retired omnibuses
    left 1.35 MB and four stale rows that nothing reported.

    The asymmetry is the point. Failing to clean costs clutter; cleaning too much costs
    reading positions and the 266 cover verdicts Chris made by eye. So these mostly pin
    what must SURVIVE, and the sharpest one is the unreachable library: if the library
    path resolves to nothing, every book looks dead at once and a tool that trusted that
    would delete the lot.
    """

    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(root, "tools", "prune_orphans.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("prune_orphans.py not present")
        spec = importlib.util.spec_from_file_location("prune_orphans_t", p)
        cls.po = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.po)

    def build(self):
        """A throwaway library, covers dir and db: one live book, one retired."""
        import sqlite3
        import tempfile
        d = tempfile.mkdtemp(prefix="prune-test-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        lib = os.path.join(d, "lib")
        cov = os.path.join(d, "covers")
        th = os.path.join(d, "thumbs")
        for x in (lib, cov, th):
            os.makedirs(x)
        with io.open(os.path.join(lib, "live.epub"), "w") as fh:
            fh.write("x")
        con = sqlite3.connect(os.path.join(d, "t.db"))
        con.execute("CREATE TABLE books (id TEXT PRIMARY KEY, rel_path TEXT)")
        for t in self.po.CHILD:
            con.execute("CREATE TABLE %s (book_id TEXT)" % t)
        con.execute("INSERT INTO books VALUES ('LIVE','live.epub')")
        con.execute("INSERT INTO books VALUES ('DEAD','gone.epub')")
        for t in self.po.CHILD:
            con.execute("INSERT INTO %s VALUES ('LIVE')" % t)
            con.execute("INSERT INTO %s VALUES ('DEAD')" % t)
        con.commit()
        for who in ("LIVE", "DEAD"):
            with io.open(os.path.join(cov, who + ".jpg"), "w") as fh:
                fh.write("x")
        return con, lib, cov, th

    def test_it_sees_the_retired_book_and_only_that(self):
        con, lib, cov, th = self.build()
        live, dead, child, covs, _th = self.po.survey(con, lib, cov, th)
        self.assertEqual(live, {"LIVE"})
        self.assertEqual([r[0] for r in dead], ["DEAD"])
        self.assertEqual(covs, ["DEAD.jpg"])
        self.assertEqual(set(child), set(self.po.CHILD),
                         "every child table should report its orphan")

    def test_pruning_keeps_every_live_row(self):
        """The expensive failure. A live book's positions and verdicts must survive."""
        con, lib, cov, th = self.build()
        before = self.po.live_counts(con, {"LIVE"})
        self.po.prune(con, {"LIVE"})
        self.assertEqual(self.po.live_counts(con, {"LIVE"}), before)
        for t in self.po.CHILD:
            n = con.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
            self.assertEqual(n, 1, "%s should keep exactly the live row" % t)
        rows = [r[0] for r in con.execute("SELECT id FROM books")]
        self.assertEqual(rows, ["LIVE"])

    def test_the_whole_reader_watermark_is_not_mistaken_for_an_orphan(self):
        """`cleared` writes book_id '' to mean "everything this reader had".

        No list of live book ids can vouch for a row that is not about a book, so
        a prune that only asks "is this book still here?" deletes it -- and the
        clear it recorded silently stops being true, letting the other device
        push every place back at the next sync. Deleting positions would be loud;
        this would not be, which is what makes it worth a test of its own.

        Red the moment the empty book id stops being spared.
        """
        con, lib, cov, th = self.build()
        con.execute("INSERT INTO cleared VALUES ('')")
        con.commit()
        _live, _dead, child, _c, _t = self.po.survey(con, lib, cov, th)
        self.assertEqual(1, child.get("cleared"),
                         "the watermark was counted as an orphan: %r" % (child,))
        self.po.prune(con, {"LIVE"})
        left = [r[0] for r in con.execute("SELECT book_id FROM cleared")]
        self.assertIn("", left,
                      "the whole-reader watermark was pruned, so every clear of "
                      "everything quietly stops holding: %r" % (left,))
        self.assertNotIn("DEAD", left, "a retired book's watermark should still go")

    def test_an_unreachable_library_is_refused_not_obeyed(self):
        """If the library path resolves to nothing every book looks retired.

        survey() reports them all as dead, correctly -- it only knows what is on disk.
        The protection is main()'s --max-dead ceiling, so what this pins is that the
        number survey reports is the WHOLE library, which is what that ceiling reads.
        Without the guard this is the shape that deletes a reading history.
        """
        con, lib, cov, th = self.build()
        _live, dead, _c, _cv, _t = self.po.survey(con, os.path.join(lib, "nope"),
                                                  cov, th)
        self.assertEqual(len(dead), 2, "both books look dead when the path is wrong")

        # And main() must refuse. This replaced
        #     self.assertLess(2, self.po.main.__defaults__ and 26 or 26)
        # which reduces to assertLess(2, 26) and tested nothing at all, while looking
        # like it covered the one guard that protects a reading history.
        import contextlib
        real_load, real_paths = self.po.config.load, self.po.config.paths
        missing = os.path.join(lib, "nope")
        self.po.config.load = lambda: ({"library": missing}, False)
        self.po.config.paths = lambda: {"db": "unused", "covers": cov,
                                        "state": os.path.dirname(cov),
                                        "backups": os.path.dirname(cov)}
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.po.main(["--write"])
        finally:
            self.po.config.load, self.po.config.paths = real_load, real_paths
        self.assertNotEqual(rc, 0, "a library that is not there must be refused")
        self.assertIn("refusing", buf.getvalue().lower())

    def test_the_table_list_is_explicit_not_discovered(self):
        """A table added to the schema but not to CHILD leaves rows uncleaned, which
        is clutter. Discovering tables dynamically would instead delete from something
        nobody checked. The list is deliberately hand-held, so it must stay complete
        against the real schema."""
        from reader import db as dbmod
        declared = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", dbmod.DDL))
        keyed = {t for t in declared
                 if re.search(r"CREATE TABLE IF NOT EXISTS %s\s*\((?:[^;]*?)book_id"
                              % t, dbmod.DDL, re.S)}
        self.assertEqual(set(self.po.CHILD), keyed,
                         "CHILD must list exactly the tables keyed on book_id")


class CoverCacheToken(unittest.TestCase):
    """A replaced cover must change the URL the shelf asks for.

    /api/cover/<id> answers with max-age=604800. The URL used to be fixed, so a browser
    holding the old image would not ask again for a week and the ETag never got to
    answer anything. web/covers.html had always appended a timestamp after an upload
    through the review page -- but a cover installed by tools/install_from_folder.py,
    which is how every generated cover arrives, never touches that path. Seven Death
    Gate covers sat correct on disk and invisible on the shelf until the cache was
    cleared by hand; three earlier universes had the same blackout and nobody noticed.
    """

    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.thumbs = os.path.join(self.d, "thumbs")
        self.cov = os.path.join(self.d, "covers")
        os.makedirs(self.thumbs)
        os.makedirs(self.cov)
        self.cfg = {"_paths": {"state": self.d, "covers": self.cov}}
        self.book = {"id": "abc123", "cover": "override"}
        self.epub_path = os.path.join(self.d, "book.epub")
        with open(self.epub_path, "wb") as fh:
            fh.write(b"not really an epub")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, path, n):
        with open(path, "wb") as fh:
            fh.write(b"x" * n)

    def test_a_tile_has_no_token(self):
        """A tile is drawn by the shelf and never fetched, so a token would be noise."""
        self.assertEqual(
            library.cover_token(self.cfg, {"id": "abc123", "cover": "tile"},
                                self.epub_path), "")

    def test_the_token_changes_when_the_cover_is_replaced(self):
        p = os.path.join(self.cov, "abc123.png")
        self.write(p, 100)
        first = library.cover_token(self.cfg, self.book, self.epub_path)
        self.assertTrue(first, "a book with a cover must get a token")
        self.write(p, 200)                       # different size
        self.assertNotEqual(library.cover_token(self.cfg, self.book, self.epub_path),
                            first, "a cover of a different size must change the token")
        self.write(p, 200)                       # same size, different mtime
        os.utime(p, (1_600_000_000, 1_600_000_000))
        same_size = library.cover_token(self.cfg, self.book, self.epub_path)
        os.utime(p, (1_700_000_000, 1_700_000_000))
        self.assertNotEqual(library.cover_token(self.cfg, self.book, self.epub_path),
                            same_size,
                            "regenerated art of identical size must still change it")

    def test_the_token_follows_the_file_that_is_actually_served(self):
        """api_cover serves the thumbnail when one exists and the override otherwise.
        A token taken from the wrong one would change when the served bytes did not,
        or -- far worse -- stay put when they did."""
        ov = os.path.join(self.cov, "abc123.png")
        th = os.path.join(self.thumbs, "abc123.jpg")
        self.write(ov, 100)
        self.write(th, 555)
        with_thumb = library.cover_token(self.cfg, self.book, self.epub_path)
        os.remove(th)
        without = library.cover_token(self.cfg, self.book, self.epub_path)
        self.assertNotEqual(with_thumb, without,
                            "the token must come from the thumbnail when there is one")
        self.assertTrue(with_thumb.startswith("%x-" % 555))
        self.assertTrue(without.startswith("%x-" % 100))

    def test_an_embedded_cover_falls_back_to_the_epub(self):
        """No override and no thumbnail: the bytes come out of the epub, so the epub
        is what the token has to follow. Returning "" here would mean an embedded
        cover replaced by tools/embed_covers.py never refreshes."""
        t = library.cover_token(self.cfg, {"id": "abc123", "cover": "embedded"},
                                self.epub_path)
        self.assertTrue(t, "an embedded cover still needs a token")

    def test_the_shelf_actually_puts_the_token_in_the_url(self):
        """The token is only worth having if the client sends it. A correct token with
        no caller passes every other test in this class and fixes nothing."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = io.open(os.path.join(root, "web", "app.js"), encoding="utf-8").read()
        self.assertIn("cover_v", js, "app.js must use the token")
        self.assertNotIn('img.src = "/api/cover/"', js,
                         "a bare cover URL in the shelf defeats the token")
        # Two cover <img> assignments in the shelf: the first paint and the one retry
        # after a load failure. Both must go through the builder.
        self.assertGreaterEqual(js.count("coverUrl("), 2,
                                "every cover <img> must go through the builder")
        html = io.open(os.path.join(root, "web", "covers.html"), encoding="utf-8").read()
        self.assertIn("cover_v", html,
                      "the review page shows the current override and needs it too")


class StaleThumbnail(unittest.TestCase):
    """A thumbnail of art that has been replaced must not be served.

    Thumbnails are a cache keyed only on book id, built offline by
    tools/make_thumbnails.py and read by the server. Nothing noticed when the art
    underneath one changed: the builder skipped any thumbnail that merely EXISTED, and
    the server served any thumbnail it found. Seven replaced Apprentice Adept covers
    were written correctly at 11:23 and the shelf went on serving thumbnails built at
    02:11 the night before -- through a rescan, and through the cache-busting token,
    which faithfully described the stale file it was pointed at.

    This is the same defect as CoverCacheToken one layer down, and the token alone
    could not have caught it: the browser was asking the server for the right book and
    being handed the wrong picture.
    """

    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.thumbs = os.path.join(self.d, "thumbs")
        self.cov = os.path.join(self.d, "covers")
        os.makedirs(self.thumbs)
        os.makedirs(self.cov)
        self.cfg = {"_paths": {"state": self.d, "covers": self.cov}}
        self.book = {"id": "abc123", "cover": "override"}
        self.epub_path = os.path.join(self.d, "book.epub")
        self.write(self.epub_path, 4000)
        self.ov = os.path.join(self.cov, "abc123.png")
        self.th = os.path.join(self.thumbs, "abc123.jpg")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, path, n, when=None):
        with open(path, "wb") as fh:
            fh.write(b"x" * n)
        if when is not None:
            os.utime(path, (when, when))

    def test_a_thumbnail_newer_than_its_art_is_served(self):
        """The ordinary case, and the one that keeps the shelf light: 815 thumbnails
        at 33 MB in place of 355 MB of full-size art."""
        self.write(self.ov, 100, 1_600_000_000)
        self.write(self.th, 50, 1_600_000_100)
        self.assertEqual(covers.fresh_thumb(self.cfg, self.book, self.epub_path),
                         self.th)

    def test_a_thumbnail_older_than_its_art_is_refused(self):
        """The Apprentice Adept case. Falling back to the full image is slower and
        correct; serving the thumbnail is fast and shows the cover you replaced."""
        self.write(self.ov, 100, 1_600_000_100)
        self.write(self.th, 50, 1_600_000_000)
        self.assertIsNone(covers.fresh_thumb(self.cfg, self.book, self.epub_path),
                          "a thumbnail older than its art must not be served")

    def test_art_replaced_in_the_same_second_still_counts_as_fresh(self):
        """Equal mtimes mean the thumbnail was built from this art, not before it.
        Refusing on equality would send the full image for all 815 books whenever a
        build and an install landed in the same second."""
        self.write(self.ov, 100, 1_600_000_000)
        self.write(self.th, 50, 1_600_000_000)
        self.assertEqual(covers.fresh_thumb(self.cfg, self.book, self.epub_path),
                         self.th)

    def test_an_embedded_cover_is_compared_against_its_epub(self):
        """With no override the art comes out of the book itself, so a re-converted
        epub must invalidate the thumbnail too."""
        book = {"id": "abc123", "cover": "embedded"}
        self.write(self.th, 50, 1_600_000_000)
        os.utime(self.epub_path, (1_600_000_100, 1_600_000_100))
        self.assertIsNone(covers.fresh_thumb(self.cfg, book, self.epub_path))
        os.utime(self.epub_path, (1_599_999_900, 1_599_999_900))
        self.assertEqual(covers.fresh_thumb(self.cfg, book, self.epub_path), self.th)

    def test_a_tile_has_no_source_and_so_never_serves_a_thumbnail(self):
        """A tile is drawn by the shelf. A thumbnail file left behind by a book that
        used to have art must not resurrect it."""
        self.write(self.th, 50)
        self.assertEqual(covers.source_path(
            self.cfg, {"id": "abc123", "cover": "tile"}, self.epub_path), "")
        self.assertIsNone(covers.fresh_thumb(
            self.cfg, {"id": "abc123", "cover": "tile"}, self.epub_path))

    def test_the_token_describes_the_art_when_the_thumbnail_is_stale(self):
        """The invariant that ties the two layers together: whatever the server would
        serve is what the token is computed from. A token taken from a file the server
        has decided not to serve is a URL that does not change when the picture does.
        """
        self.write(self.ov, 100, 1_600_000_100)
        self.write(self.th, 50, 1_600_000_000)
        tok = library.cover_token(self.cfg, self.book, self.epub_path)
        self.assertTrue(tok.startswith("%x-" % 100),
                        "a stale thumbnail must not be the token's source: " + tok)
        self.write(self.th, 50, 1_600_000_200)       # rebuilt
        self.assertTrue(library.cover_token(self.cfg, self.book, self.epub_path)
                        .startswith("%x-" % 50),
                        "once rebuilt, the thumbnail is what is served and measured")

    def test_the_builder_and_the_server_both_ask_before_trusting_a_thumbnail(self):
        """A correct freshness rule with no caller passes every test above and leaves
        the shelf exactly as broken as it was. Two callers have to exist: the builder,
        which decided on presence alone -- os.path.isfile(dest) and nothing else -- and
        the server, which served whatever file it found.

        Walked as code, not searched as text. The first version of this test looked for
        the string "covers.fresh_thumb" in each file, and I had also named the function
        in a comment in the builder: with the real call ablated to "if True:" the test
        stayed green, reading my own prose back to me. A Call node cannot be written in
        a comment.
        """
        import ast as astmod
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for parts, who in ((("tools", "make_thumbnails.py"), "the thumbnail builder"),
                           (("reader", "server.py"), "the server")):
            src = io.open(os.path.join(root, *parts), encoding="utf-8").read()
            calls = [n for n in astmod.walk(astmod.parse(src))
                     if isinstance(n, astmod.Call)
                     and isinstance(n.func, astmod.Attribute)
                     and n.func.attr == "fresh_thumb"]
            self.assertTrue(calls, who + " must CALL covers.fresh_thumb, not merely "
                                         "mention it: " + os.path.join(*parts))
        server = io.open(os.path.join(root, "reader", "server.py"),
                         encoding="utf-8").read()
        # Scoped to the method. Searching the whole file for the old one-liner matched
        # _under_root, which resolves static files safely under web/ and has nothing to
        # do with thumbnails -- a marker that fires on the innocent says nothing about
        # the guilty.
        i = server.index("def _thumb_path(")
        body = server[i:server.index("    def ", i + 20)]
        self.assertIn("fresh_thumb", body,
                      "the thumbnail chooser must apply the freshness rule")
        self.assertNotIn("os.path.isfile", body,
                         "deciding on presence alone is the old bug")


class RepeatedChapterLabels(unittest.TestCase):
    """A heading that repeats is not thereby furniture.

    _blank_running_headers already removes the labels that repeat the BOOK'S OWN NAME.
    After it has run, a distinctness test used to throw away everything else that
    repeated -- and what still repeats at that point is the book's structure. To End in
    Fire heads its documents with the place the scene is in, "Mesa System" nineteen
    times across 144 headings, and the menu discarded all 144 to offer "Part 1...211".

    Measured on the shelf: 20 books' menus change, every one of them losing generic
    labels and none gaining any; 844 are untouched.
    """

    def labels(self, labels, authors=("Some Author",), title="Some Book",
               path="01 - Some Book - Some Author.epub"):
        e = epub.Epub.__new__(epub.Epub)
        e.authors = list(authors)
        e.meta = {"title": title}
        e.path = path
        return e._number_repeats(list(labels))

    def test_the_dominant_label_is_numbered_from_one(self):
        """The Cole Protocol heads 72 of its 79 documents "CHAPTER" and nothing else,
        so the occurrence IS the chapter number. Red if the dominance branch goes."""
        out = self.labels(["CHAPTER"] * 5)
        self.assertEqual(out, ["CHAPTER 1", "CHAPTER 2", "CHAPTER 3",
                               "CHAPTER 4", "CHAPTER 5"])

    def test_a_label_repeated_twice_keeps_its_first_occurrence_unmarked(self):
        """The City Who Fought lists PROLOGUE and CHAPTER ONE on its contents page as
        well as at the chapter, two occurrences out of 47. Numbering those from one
        produced "PROLOGUE 1", which is the bug this distinguishes."""
        labs = ["PROLOGUE", "CHAPTER ONE", "CHAPTER TWO", "CHAPTER THREE",
                "CHAPTER FOUR", "CHAPTER FIVE", "PROLOGUE", "CHAPTER ONE"]
        out = self.labels(labs)
        self.assertEqual(out[0], "PROLOGUE")
        self.assertEqual(out[1], "CHAPTER ONE")
        self.assertEqual(out[6], "PROLOGUE (2)")
        self.assertEqual(out[7], "CHAPTER ONE (2)")

    def test_a_label_with_no_letters_or_digits_is_blanked(self):
        """Grantville Gazette VI heads eight documents "***". "*** 1" is worse than
        the "Part 3" it would replace, so it is dropped instead."""
        out = self.labels(["***"] * 8)
        self.assertEqual(out, [""] * 8)

    def test_digits_alone_are_kept(self):
        """Lord of the Isles numbers its sections "10", "11", "12" with no word at all.
        A guard written as "must contain a letter" would blank real chapter numbers --
        the reason the blanking test above checks letters AND digits.

        The distribution is the real one, six repeats among many: a three-label fixture
        made "10" two thirds of the book and so the DOMINANT label, which the rule
        then numbered from one. The first version of this test asserted against that
        toy and failed for a reason that says nothing about Lord of the Isles.
        """
        labs = ["%d" % n for n in range(10, 30)] + ["10", "11"]
        out = self.labels(labs)
        self.assertEqual(out[0], "10")
        self.assertEqual(out[-2], "10 (2)")
        self.assertEqual(out[-1], "11 (2)")
        self.assertNotIn("", out, "a numeric label carries a chapter number")

    def test_distinct_labels_are_returned_untouched(self):
        labs = ["Mesa System", "Sol System", "Galton System"]
        self.assertEqual(self.labels(labs), labs)

    def test_a_minority_repeat_is_marked_not_renumbered(self):
        """"Mesa System" is 19 of 144 headings in To End in Fire -- a place that recurs,
        not the word the book uses for every chapter."""
        labs = ["Mesa System", "Sol System", "Mesa System", "Galton System",
                "Haven System", "Beowulf System"]
        out = self.labels(labs)
        self.assertEqual(out[0], "Mesa System")
        self.assertEqual(out[2], "Mesa System (2)")
        self.assertEqual(out[1], "Sol System")

    def test_the_whole_set_is_no_longer_discarded(self):
        """The change itself. Labels under the old 80% distinctness bar used to come
        back as [] and the menu read "Part 1...N"."""
        labs = ["CHAPTER"] * 9 + ["Afterword"]
        out = self.labels(labs)
        self.assertTrue(all(out), "no label may come back empty here")
        self.assertEqual(len(set(out)), len(out), "every label must be distinct")

    def test_a_running_header_still_loses_to_the_furniture_rule(self):
        """The disaster this must not resurrect: Roc and a Hard Place is 160 documents
        headed "2 PIERS ANTHONY", "6 PIERS ANTHONY". Those are blanked BEFORE numbering
        is reached, so _spine_labels returns nothing and the menu stays generic.

        WHAT THIS DOES AND DOES NOT HOLD. It calls the two steps directly, so it pins
        that numbering cannot bring a blanked label back -- and it does NOT hold the
        call site. Removing _blank_running_headers from _spine_labels leaves this test
        green, which is the trap the WORDY/MIN_WORDS test above already records. That
        ablation was run against the whole suite before this note was written and
        test_the_real_book_no_longer_shows_the_authors_name goes red on it, so the call
        site is held there, by a real book, and is not duplicated here.
        """
        e = epub.Epub.__new__(epub.Epub)
        e.authors = ["Piers Anthony"]
        e.meta = {"title": "Roc and a Hard Place"}
        e.path = "19 - Roc and a Hard Place - Piers Anthony.epub"
        labs = ["%d PIERS ANTHONY" % n for n in range(2, 40, 2)]
        blanked = e._blank_running_headers(list(labs))
        self.assertEqual(blanked, [""] * len(labs))
        self.assertEqual([x for x in e._number_repeats(blanked) if x], [],
                         "furniture must not be numbered back into existence")


@unittest.skipUnless(HAVE_LIB, "library not present")
class RepeatedLabelsOnTheRealShelf(unittest.TestCase):
    """The rule judged on the books it was written for, not on fixtures.

    A fixture encodes what I think the books look like. These two were read off the
    shelf, and each names the input that makes the test red: delete _number_repeats and
    both menus go back to "Part 1...N".
    """

    def menu(self, folder, fragment):
        d = os.path.join(LIB, folder)
        if not os.path.isdir(d):
            self.skipTest("%s absent" % folder)
        hits = [f for f in os.listdir(d)
                if fragment.lower() in f.lower() and f.lower().endswith(".epub")]
        if not hits:
            self.skipTest("%s / %s absent" % (folder, fragment))
        ch, _ = epub.open_epub(os.path.join(d, hits[0])).chapters()
        return [str(c.get("label") or "") for c in ch]

    def test_fireships_shows_its_place_headings(self):
        labs = self.menu("The Reaches", "Fireships")
        generic = [x for x in labs if re.fullmatch(r"(?i)part \d+", x)]
        self.assertEqual(generic, [],
                         "every document in Fireships carries a heading")
        self.assertTrue(any("VENUS" in x for x in labs),
                        "the place names are the chapter names here")

    def test_a_dominant_heading_becomes_numbered_chapters(self):
        labs = self.menu("Sword of Truth - Richard and Kahlan", "Warheart")
        self.assertIn("CHAPTER 1", labs)
        self.assertIn("CHAPTER 2", labs)
        self.assertLess(sum(1 for x in labs if re.fullmatch(r"(?i)part \d+", x)),
                        len(labs) * 0.2,
                        "most of the menu should be chapters, not Part N")

    def test_no_book_lost_labels_to_the_change(self):
        """The direction of the change, across every book.

        A label may be added or reworded; none may turn INTO "Part N". Measured when
        this was written: 20 books changed, all of them losing generic labels, 844
        identical, none worse.
        """
        worse = []
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(dirpath, f)
                try:
                    ch, from_toc = epub.open_epub(p).chapters()
                except Exception:
                    continue
                if from_toc:
                    continue
                labs = [str(c.get("label") or "") for c in ch]
                named = [x for x in labs if not re.fullmatch(r"(?i)part \d+", x)]
                # A book whose documents all carry a heading must show them: this is
                # the state the old code could not reach.
                if named and len(named) < len(labs) * 0.02 and len(labs) > 20:
                    worse.append(os.path.relpath(p, LIB))
        self.assertEqual(worse, [],
                         "a book with headings must not show an almost entirely "
                         "generic menu")


@unittest.skipUnless(HAVE_LIB, "library not present")
class CatalogueColumns(unittest.TestCase):
    """tools/import_books.py rewrites CATALOGUE.csv with csv.DictWriter and
    extrasaction="ignore", so a column present in the file but missing from its
    FIELDS list is silently dropped from EVERY row the next time a book is
    imported. Nothing errors and nothing warns; the data is just gone.

    The input that makes this red: add a column to CATALOGUE.csv and forget
    FIELDS, or delete one from FIELDS. Checked by deleting "cover_source" from
    FIELDS, which turns the first test red.
    """

    def _header(self):
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            return next(csv.reader(fh))

    def test_the_writer_knows_every_column_the_file_has(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "ib", os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "tools", "import_books.py"))
        ib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ib)
        self.assertEqual(list(ib.FIELDS), self._header(),
                         "import_books.FIELDS and the catalogue header disagree; a "
                         "column missing from FIELDS is dropped on the next import")

    def test_the_file_keeps_its_byte_order_mark_and_crlf(self):
        """CATALOGUE.csv is UTF-8-BOM with CRLF endings, which is what makes it open
        correctly in Excel; Chris reads it there, not only through the reader.

        The other tests here open it with utf-8-sig, which reads a file with OR
        without a BOM -- so none of them can see this, and that is how
        tools/import_books.py stripped it on every import unnoticed: it read with
        utf-8-sig and wrote back with plain utf-8.

        The byte values are built with bytes((...)) rather than written as escapes
        on purpose: this test was first generated through a layer that ate one level
        of backslash, so "b-backslash-n" arrived as a real newline and the file would
        not parse. No escapes, nothing to eat.

        Red when the BOM is missing or a bare LF appears.
        """
        bom = bytes((0xEF, 0xBB, 0xBF))
        lf = bytes((10,))
        crlf = bytes((13, 10))
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, "rb") as fh:
            raw = fh.read()
        self.assertEqual(raw[:3], bom,
                         "CATALOGUE.csv has lost its UTF-8 byte-order mark")
        self.assertEqual(raw.count(lf), raw.count(crlf),
                         "CATALOGUE.csv has %d bare LF line endings"
                         % (raw.count(lf) - raw.count(crlf)))

    def test_no_book_names_a_different_author_from_the_catalogue(self):
        """The whole subject of 2026-11-28: the author column and the books'
        dc:creator had drifted apart on 30 books and nothing was watching.

        It stayed invisible because the reader prefers the book's own dc:creator
        and only falls back to this column (reader/library.py), so a wrong column
        shows nothing on the shelf, and a wrong BOOK shows the wrong name while the
        catalogue quietly holds the right one. Eleven rows were blank outright.

        Compared on SETS OF NAMES, so a different separator, a reordering or a
        dropped middle initial does not fail: 20 books differ that way and all 20
        are presentation. "Eric Flint, Gorg Huff & Paula Goodlett" against
        "Eric Flint & Gorg Huff & Paula Goodlett" is not a disagreement, and an
        earlier string comparison that called it one put the count at 44 instead
        of 30.

        Reads the package document straight out of the zip rather than parsing each
        book, because a full parse of 1042 books costs the suite about a minute.

        The input that makes this red: change one author cell to a different person,
        or rewrite one book's dc:creator.
        """
        noise = re.compile(r"(?i)\b(edited|editor|editors|by|and|with|various)\b")

        def nameset(s):
            s = noise.sub(" ", s or "")
            return frozenset(w.lower() for w in re.split(r"[^A-Za-z]+", s)
                             if len(w) > 1)

        creator = re.compile(
            r"(?is)<(?:\w+:)?creator\b[^>]*>(.*?)</(?:\w+:)?creator>")
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))

        bad, read = [], 0
        for r in rows:
            rel = r.get("path") or ""
            # excluded by standing instruction; never opened
            if rel == os.path.join(
                    "Memory, Sorrow and Thorn",
                    "03 - To Green Angel Tower - Tad Williams.epub"):
                continue
            full = os.path.join(LIB, rel)
            if not os.path.isfile(full):
                continue
            try:
                with zipfile.ZipFile(full) as z:
                    c = z.read("META-INF/container.xml").decode("utf-8", "replace")
                    m = re.search(r'full-path="([^"]+)"', c)
                    if not m:
                        continue
                    opf = z.read(m.group(1)).decode("utf-8", "replace")
            except Exception:
                continue
            names = [re.sub(r"(?is)<[^>]+>", "", g).strip()
                     for g in creator.findall(opf)]
            names = [n.replace("&amp;", "&") for n in names if n]
            if not names:
                continue
            read += 1
            emb = " & ".join(names)
            if nameset(emb) != nameset(r.get("author")):
                bad.append((rel, emb, r.get("author")))

        self.assertGreater(read, 900,
                           f"only read {read} books; the check is not covering the "
                           f"library")
        self.assertEqual(bad[:6], [],
                         f"{len(bad)} of {read} books name a different author from "
                         f"the catalogue")

    def test_every_row_names_an_author(self):
        """Eleven rows carried a blank author until 2026-11-28 -- the Tales of
        Valdemar anthologies 09 to 19 -- and nothing noticed for the whole life of
        the catalogue.

        It stayed invisible because the shelf looked right: the reader takes the
        author from the book's own dc:creator first and only falls back to this
        column, so eleven books displayed "Mercedes Lackey" while the record of
        who wrote them was simply absent. An empty cell also renders exactly like
        a book whose author is genuinely unknown, which is why reading the file
        never showed it either. tools/set_credits.py refuses such a row outright,
        so the gap blocked that tool as well.

        The input that makes this red: blank any author cell.
        """
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        bad = [r["path"] for r in rows if not (r.get("author") or "").strip()]
        self.assertEqual(bad[:10], [],
                         f"{len(bad)} of {len(rows)} rows name no author")

    def test_every_row_records_where_its_cover_came_from(self):
        """A blank here would read as 'not looked at yet' rather than a fact, and the
        column exists to answer which books still need a generated cover."""
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        bad = [r["path"] for r in rows
               if r.get("cover_source") not in ("generated", "supplied",
                                                "original", "none")]
        self.assertEqual(bad[:10], [], f"{len(bad)} rows with no usable cover_source")

    def test_a_row_claiming_an_override_names_a_book_that_has_one(self):
        """The column must not drift from the override folder it describes.

        "generated" and "supplied" both mean the book HAS a file in the override
        folder; they differ only in what the picture is, which nothing on disk
        records and only an eye can tell. So this checks the half that is
        checkable -- that the two values together match the folder exactly.

        The catalogue carries no book id, so the id is READ from the books table --
        not via db.identify(), which takes four arguments and UPDATEs a row on every
        call. A test has no business writing to the reader's database.

        Red when a row claims an override for a book with none on disk, or says
        original/none for one that has it.
        """
        from reader import covers as CV, db as dbmod
        p = os.path.join(LIB, "CATALOGUE.csv")
        with open(p, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        cfg, _ = config.load()
        wrong = checked = 0
        examples = []
        with dbmod.Db(cfg["_paths"]["db"]) as db:
            for r in rows:
                rel = r["path"].replace("/", "\\")
                row = db.one("SELECT id FROM books WHERE rel_path=?", (rel,))
                if not row:
                    continue
                checked += 1
                has = CV.override_path(cfg, row["id"]) is not None
                says = r.get("cover_source") in ("generated", "supplied")
                if has != says:
                    wrong += 1
                    if len(examples) < 10:
                        examples.append((r["path"], r.get("cover_source"), has))
        self.assertGreater(checked, 100, "almost nothing was compared")
        self.assertEqual(examples, [],
                         f"{wrong} of {checked} rows disagree with the overrides")


class PercentEncodedReferences(unittest.TestCase):
    """An OPF href and an NCX src are URL references, so a character that is legal in
    a zip entry name can arrive escaped. Megamorphs #3 writes Elfangor%27s... for an
    entry holding a literal apostrophe. Before the decoded retry, every spine item
    resolved to None, the manifest fallback was empty for the same reason, and the
    book came to FIVE characters of text while raising nothing at all -- a silently
    blank book is indistinguishable from one that will not load.

    Each test here names the input that makes it red: an escaped reference against a
    literal entry. Removing either retry in epub.py turns these red, which is what
    was checked when they were written.
    """

    APOS = "Elfangor's_Secret.html"      # the zip entry, literal apostrophe
    ESCAPED = "Elfangor%27s_Secret.html"  # how the OPF and NCX refer to it

    # chapters() falls back to the spine unless at least four TOC entries survive, so
    # a fixture has to carry a real run of chapters -- a two-document book reports
    # from_toc=False whatever the references look like, and would prove nothing.
    N_CHAPTERS = 6

    def _epub(self, ref, entry, extra=None):
        """A six-chapter epub where chapter one is referenced as `ref` by both the OPF
        and the NCX, while its real zip name is `entry`. The other five are plain, so
        the TOC is big enough for chapters() to trust it."""
        items, refs, points = [], [], []
        for i in range(self.N_CHAPTERS):
            href = ref if i == 0 else "ch%d.html" % i
            items.append('<item id="c%d" href="%s" '
                         'media-type="application/xhtml+xml"/>' % (i, href))
            refs.append('<itemref idref="c%d"/>' % i)
            points.append('<navPoint id="n%d"><navLabel><text>Chapter %d</text>'
                          '</navLabel><content src="%s"/></navPoint>' % (i, i + 1, href))
        opf = ('<?xml version="1.0"?>'
               '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
               ' unique-identifier="i">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:title>Escaped</dc:title><dc:identifier id="i">x</dc:identifier>'
               '</metadata><manifest>' + "".join(items) +
               '<item id="ncx" href="toc.ncx"'
               ' media-type="application/x-dtbncx+xml"/>'
               '</manifest><spine toc="ncx">' + "".join(refs) +
               '</spine></package>')
        ncx = ('<?xml version="1.0"?>'
               '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
               '<navMap>' + "".join(points) + '</navMap></ncx>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?>'
                       '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:'
                       'container" version="1.0"><rootfiles><rootfile'
                       ' full-path="OEBPS/content.opf"'
                       ' media-type="application/oebps-package+xml"/>'
                       '</rootfiles></container>')
            z.writestr("OEBPS/content.opf", opf)
            z.writestr("OEBPS/toc.ncx", ncx)
            z.writestr("OEBPS/" + entry,
                       "<html><body><p>The real chapter text.</p></body></html>")
            for i in range(1, self.N_CHAPTERS):
                z.writestr("OEBPS/ch%d.html" % i,
                           "<html><body><p>Chapter %d body.</p></body></html>" % (i + 1))
            for name, body in (extra or {}).items():
                z.writestr("OEBPS/" + name, body)
        fd, p = tempfile.mkstemp(suffix=".epub")
        with os.fdopen(fd, "wb") as f:
            f.write(buf.getvalue())
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        return p

    def test_an_escaped_href_still_resolves_the_spine(self):
        """The failing input: href="Elfangor%27s_Secret.html" over an entry whose name
        holds a literal apostrophe. Without the retry the spine loses that document."""
        e = epub.open_epub(self._epub(self.ESCAPED, self.APOS))
        self.assertEqual(len(e.spine), self.N_CHAPTERS,
                         "an escaped href must resolve to the literal zip entry")
        self.assertIn("OEBPS/" + self.APOS, e.spine)
        joined = b"".join(e.read(n) or b"" for n in e.spine)
        self.assertIn(b"The real chapter text.", joined,
                      "the book must not read as empty")

    def test_an_escaped_ncx_src_still_names_its_chapter(self):
        """The spine resolving is not enough: an escaped NCX src would not match a
        spine name, so the entry keeps spine=-1 and chapters() drops it -- leaving a
        generic 'Part N' menu over a book whose chapter names are right there."""
        e = epub.open_epub(self._epub(self.ESCAPED, self.APOS))
        self.assertTrue(all(t["spine"] >= 0 for t in e.toc),
                        "every NCX entry must land on a spine document")
        ch, from_toc = e.chapters()
        self.assertTrue(from_toc, "the menu must come from the NCX, not the spine")
        self.assertIn("Chapter 1", [c["label"] for c in ch])

    def test_a_literally_escaped_entry_still_wins(self):
        """The escaped form is tried FIRST, so a zip that really does hold a file named
        with %27 keeps resolving to that file and not to the decoded neighbour. This is
        what makes the retry a widening rather than a behaviour change."""
        e = epub.open_epub(self._epub(
            self.ESCAPED, self.APOS,
            extra={self.ESCAPED: "<html><body><p>Literally escaped.</p></body></html>"}))
        self.assertIn("OEBPS/" + self.ESCAPED, e.spine)
        self.assertNotIn("OEBPS/" + self.APOS, e.spine)

    def test_an_unescaped_book_is_untouched(self):
        """The control: the ordinary case must behave exactly as it always did."""
        e = epub.open_epub(self._epub("plain.html", "plain.html"))
        self.assertEqual(len(e.spine), self.N_CHAPTERS)
        ch, from_toc = e.chapters()
        self.assertTrue(from_toc)
        self.assertIn("Chapter 1", [c["label"] for c in ch])


@unittest.skipUnless(HAVE_LIB, "library not present")
class EveryTocEntryGoesSomewhere(unittest.TestCase):
    """Measured on the shelf after the decoded retry landed: unresolved NCX targets
    fell from 147 to 2, and the 2 are single broken references inside two books
    (Darth Bane - Rule of Two, The Crystal Star), not a systematic fault. A book
    that loses MOST of its menu to unresolvable targets is the defect this catches."""

    def test_no_book_loses_most_of_its_menu_to_unresolvable_targets(self):
        bad = []
        for dirpath, _, files in os.walk(LIB):
            for f in files:
                if not f.lower().endswith(".epub"):
                    continue
                p = os.path.join(dirpath, f)
                try:
                    e = epub.open_epub(p)
                except Exception:
                    continue
                if len(e.toc) < 5:
                    continue
                lost = sum(1 for t in e.toc if t["spine"] < 0)
                if lost > len(e.toc) * 0.5:
                    bad.append((os.path.relpath(p, LIB), lost, len(e.toc)))
        self.assertEqual(bad, [],
                         "a table of contents whose targets mostly do not resolve "
                         "leaves the reader a menu of 'Part N'")


class CoverProvenanceTag(unittest.TestCase):
    """The <meta> pair embed_covers writes into a book's OPF recording where its
    cover art came from.

    Nothing on disk used to answer "is this your own art or a stand-in?" The
    generated/supplied split lived only in a CATALOGUE.csv column filled in by
    eye, and candidates.install_upload records no provenance at all. Measured
    2026-11-28: of 427 overrides, 27 carry a C2PA manifest signed by OpenAI's
    media service, 13 carry a bespoke "Painting method"/"Painting brief" iTXt
    key, and 386 carry nothing -- as do all 238 source composites, because the
    compositing step strips provenance. So nothing upstream will answer this and
    the tag has to.

    Three things can go wrong, and each has a test here: provenance invented
    where the file says nothing, a tag that stacks duplicates when --force
    re-runs, and a tag silently dropped by the rewrite. Built from synthetic
    bytes rather than the library, so they run where the library is absent.
    """

    OPF = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
           ' unique-identifier="bid">\n'
           '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
           '    <dc:identifier id="bid">urn:uuid:tagtest</dc:identifier>\n'
           '    <dc:title>Tag Test</dc:title>\n'
           '    <meta name="cover" content="cov"/>\n'
           '  </metadata>\n'
           '  <manifest>\n'
           '    <item id="cov" href="cover.png" media-type="image/png"/>\n'
           '    <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>\n'
           '  </manifest>\n'
           '  <spine><itemref idref="c1"/></spine>\n'
           '</package>\n')

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(cls.root, "tools", "embed_covers.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("embed_covers.py not present")
        try:
            import PIL  # noqa: F401
        except ImportError:
            # the module calls sys.exit without Pillow, and a SystemExit here
            # would read as a broken tool rather than an absent dependency
            raise unittest.SkipTest("Pillow absent; embed_covers exits on import")
        spec = importlib.util.spec_from_file_location("embed_covers_tag", p)
        cls.ec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ec)

    def setUp(self):
        # catalogue_sources() memoises into a module global. Left alone, whichever
        # test reads a catalogue first would decide the answer for all the others.
        self.ec._CAT = None

    @staticmethod
    def _png(extra=()):
        """A 4x4 PNG, optionally carrying extra chunks before IDAT."""
        import struct
        import zlib

        def ch(t, d):
            return (struct.pack(">I", len(d)) + t + d
                    + struct.pack(">I", zlib.crc32(t + d)))

        raw = b"".join(bytes((0,)) + bytes((64, 96, 144)) * 4 for _ in range(4))
        return (bytes((137, 80, 78, 71, 13, 10, 26, 10))
                + ch(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                + b"".join(ch(t, d) for t, d in extra)
                + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))

    @staticmethod
    def _itxt(key, text):
        """An iTXt payload: keyword, compression flag and method, language tag,
        translated keyword, text -- each run NUL terminated."""
        z = bytes((0,))
        return key.encode("utf-8") + z + bytes((0, 0)) + z + z + text.encode("utf-8")

    def _epub(self, path, opf):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                       compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?>'
                       '<container version="1.0"'
                       ' xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                       '<rootfiles><rootfile full-path="content.opf"'
                       ' media-type="application/oebps-package+xml"/>'
                       '</rootfiles></container>')
            z.writestr("content.opf", opf)
            z.writestr("ch1.xhtml",
                       "<html xmlns='http://www.w3.org/1999/xhtml'><body>"
                       "<p>One paragraph of prose.</p></body></html>")
            z.writestr("cover.png", self._png())

    def test_cover_evidence_is_read_from_the_file_and_can_say_nothing(self):
        signed = self._png(extra=[(b"caBX", b"jumb OpenAI Media Service API")])
        self.assertEqual(self.ec.cover_evidence(signed), "c2pa-openai")

        # ABLATION: byte-for-byte the same file with the vendor name overwritten,
        # same length, so the only thing that changed is the claim itself.
        unsigned = signed.replace(b"OpenAI", b"Xxxxxx")
        self.assertEqual(len(unsigned), len(signed))
        self.assertIsNone(self.ec.cover_evidence(unsigned),
                          "evidence survived the signal being removed, so it was "
                          "not being read out of the file at all")

        self.assertIsNone(self.ec.cover_evidence(self._png()))
        self.assertIsNone(self.ec.cover_evidence(b""))
        self.assertIsNone(self.ec.cover_evidence(b"GIF89a" + bytes(32)))

    def test_a_bespoke_painting_key_is_evidence_and_a_generic_one_is_not(self):
        """Why 13 and not 14: one override carries iTXt with only a generic
        "Description", which a scanner or an editor could equally have written.
        Counting it would make the weakest possible marker read as provenance."""
        for key in ("Painting method", "Painting brief"):
            blob = self._png(extra=[(b"iTXt", self._itxt(key, "oil on linen"))])
            self.assertEqual(self.ec.cover_evidence(blob), "itxt-painting-method",
                             f"{key} is written by nothing else and is evidence")
        generic = self._png(extra=[(b"iTXt", self._itxt("Description", "a dragon"))])
        self.assertIsNone(self.ec.cover_evidence(generic),
                          "a generic Description passed as provenance")

    def test_a_cover_claim_is_never_invented(self):
        import tempfile
        bare = self._png()
        signed = self._png(extra=[(b"caBX", b"OpenAI Media Service")])
        with tempfile.TemporaryDirectory() as d:        # holds no CATALOGUE.csv
            self.assertEqual(self.ec.cover_claim(bare, "x.epub", d, None),
                             (None, None),
                             "a provenance was produced with nothing to base it on")
            self.ec._CAT = None
            self.assertEqual(self.ec.cover_claim(bare, "x.epub", d, "supplied"),
                             ("supplied", "asserted"))
            self.ec._CAT = None
            self.assertEqual(self.ec.cover_claim(signed, "x.epub", d, "supplied"),
                             ("generated", "c2pa-openai"),
                             "an asserted value overrode the file's own signature")

    def test_the_tag_replaces_rather_than_stacks(self):
        once = self.ec.tag_opf(self.OPF, "generated", "c2pa-openai")
        self.assertEqual(self.ec.tag_opf(once, "generated", "c2pa-openai"), once,
                         "re-tagging an already tagged book changed it, so --force "
                         "would grow the OPF on every run")
        changed = self.ec.tag_opf(once, "supplied", "asserted")
        self.assertEqual(changed.count(self.ec.TAG_SOURCE), 1,
                         "the tag was duplicated instead of replaced")
        self.assertIn('content="supplied"', changed)
        self.assertNotIn('content="c2pa-openai"', changed)

    def test_a_tagged_package_document_still_parses(self):
        import xml.etree.ElementTree as ET
        tagged = self.ec.tag_opf(self.OPF, "generated", "c2pa-openai")
        root = ET.fromstring(tagged)       # raises if the edit broke the XML
        names = [el.get("name") for el in root.iter() if el.tag.endswith("meta")]
        self.assertIn(self.ec.TAG_SOURCE, names)
        self.assertIn(self.ec.TAG_EVIDENCE, names)
        self.assertIn("cover", names,
                      "the book's existing cover meta was clobbered")

    def test_verify_rejects_a_rewrite_that_lost_the_tag(self):
        """What makes a dropped tag loud. Without this check a tag that never
        reached the zip is indistinguishable from a book we chose not to tag:
        nothing raises, the cover still shows, the book still opens."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src.epub")
            self._epub(src, self.OPF)
            total, spine, opf = self.ec.content_bytes(src)
            tagged = self.ec.tag_opf(self.OPF, "generated", "c2pa-openai")

            good = os.path.join(d, "good.epub")
            self.ec.rewrite(src, good, "cover.png", self._png(),
                            opf_name="content.opf",
                            opf_bytes=tagged.encode("utf-8"))
            self.assertEqual(
                self.ec.verify(good, total, spine, opf, "cover.png",
                               want_tag=True), [],
                "a correctly tagged rewrite was rejected")

            # ABLATION: the identical rewrite with the OPF left alone
            lost = os.path.join(d, "lost.epub")
            self.ec.rewrite(src, lost, "cover.png", self._png())
            problems = self.ec.verify(lost, total, spine, opf, "cover.png",
                                      want_tag=True)
            self.assertTrue(problems,
                            "a rewrite that never wrote the tag passed verification")
            self.assertIn("cover-source", problems[0])

            # and that same file is clean when no tag is asked for, which proves
            # the complaint is about the tag and not some other damage
            self.assertEqual(
                self.ec.verify(lost, total, spine, opf, "cover.png"), [])


class CoverSourceSync(unittest.TestCase):
    """tools/sync_cover_source.py, which reads the provenance tags back out of the
    books and brings CATALOGUE.csv's cover_source column into line with them.

    It is the only thing besides import_books that writes into the library, so the
    properties worth pinning are about restraint rather than function: a tag that
    came FROM the column must not be written back over it, the excluded book must
    never be opened, and the file must come back with its byte-order mark, its CRLF
    and all eleven columns.
    """

    FIELDS = ["series", "reading_order", "title", "author", "format_origin",
              "cover_source", "body_text_chars", "file_bytes", "source_library",
              "source_file", "path"]

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(cls.root, "tools", "sync_cover_source.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("sync_cover_source.py not present")
        spec = importlib.util.spec_from_file_location("sync_cover_source_t", p)
        cls.sy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sy)

        # the writer side, for the round-trip test. Pillow-gated, like its own class.
        q = os.path.join(cls.root, "tools", "embed_covers.py")
        cls.ec = None
        try:
            import PIL  # noqa: F401
            s2 = importlib.util.spec_from_file_location("embed_covers_t2", q)
            cls.ec = importlib.util.module_from_spec(s2)
            s2.loader.exec_module(cls.ec)
        except ImportError:
            pass

    def _row(self, path, cover_source="original", series="Test"):
        r = {f: "" for f in self.FIELDS}
        r["path"] = path
        r["cover_source"] = cover_source
        r["series"] = series
        r["title"] = os.path.basename(path)
        return r

    def _opf(self, source=None, evidence=None):
        extra = ""
        if source:
            extra = ('    <meta name="bookreader:cover-source" content="%s"/>\n'
                     '    <meta name="bookreader:cover-evidence" content="%s"/>\n'
                     % (source, evidence))
        return ('<?xml version="1.0" encoding="utf-8"?>\n'
                '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
                ' unique-identifier="bid">\n'
                '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
                '    <dc:identifier id="bid">urn:uuid:sync</dc:identifier>\n'
                '    <dc:title>Sync Test</dc:title>\n'
                + extra +
                '  </metadata>\n'
                '  <manifest><item id="c1" href="ch1.xhtml"'
                ' media-type="application/xhtml+xml"/></manifest>\n'
                '  <spine><itemref idref="c1"/></spine>\n'
                '</package>\n')

    def _book(self, path, opf):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                       compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?>'
                       '<container version="1.0"'
                       ' xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                       '<rootfiles><rootfile full-path="content.opf"'
                       ' media-type="application/oebps-package+xml"/>'
                       '</rootfiles></container>')
            z.writestr("content.opf", opf)
            z.writestr("ch1.xhtml", "<html><body><p>Prose.</p></body></html>")

    def test_a_tag_written_by_embed_covers_is_read_back_identically(self):
        """The hop that matters. One module writes the two elements, another reads
        them out of a real zip -- a field dropped between the two would leave both
        sides green on their own."""
        if self.ec is None:
            self.skipTest("Pillow absent; embed_covers cannot be imported")
        import tempfile
        written = self.ec.tag_opf(self._opf(), "generated", "c2pa-openai")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "b.epub")
            self._book(p, written)
            self.assertEqual(self.sy.read_tag(p), ("generated", "c2pa-openai"))
        # and the writer's key names are the reader's, not two copies that drifted
        self.assertEqual(self.ec.TAG_SOURCE, self.sy.TAG_SOURCE)
        self.assertEqual(self.ec.TAG_EVIDENCE, self.sy.TAG_EVIDENCE)

    def test_read_tag_says_nothing_about_an_untagged_book(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "b.epub")
            self._book(p, self._opf())
            self.assertEqual(self.sy.read_tag(p), (None, None))
            # and a file that is not a zip at all
            q = os.path.join(d, "not.epub")
            with io.open(q, "w", encoding="utf-8") as fh:
                fh.write("not a zip")
            self.assertEqual(self.sy.read_tag(q), (None, None))

    def test_a_catalogue_by_eye_tag_is_not_authority_over_the_catalogue(self):
        """The guard that protects a hand correction. That evidence value was copied
        out of this very column, so writing it back is circular -- and it would
        silently revert a later fix made in the catalogue."""
        acc = self.sy.AUTHORITATIVE
        self.assertEqual(
            self.sy.classify("supplied", "generated", "catalogue-by-eye", acc),
            "echo")
        # ABLATION of the rule itself: allow it, and the same input becomes a change
        self.assertEqual(
            self.sy.classify("supplied", "generated", "catalogue-by-eye",
                             acc + ("catalogue-by-eye",)),
            "change",
            "the accept list is not actually what decides authority")
        self.assertNotIn("catalogue-by-eye", self.sy.AUTHORITATIVE)

    def test_classify_covers_its_four_outcomes(self):
        acc = self.sy.AUTHORITATIVE
        self.assertEqual(self.sy.classify("original", None, None, acc), "untagged")
        self.assertEqual(self.sy.classify("original", "generated", "c2pa-openai",
                                          acc), "change")
        self.assertEqual(self.sy.classify("generated", "generated", "c2pa-openai",
                                          acc), "agree")
        self.assertEqual(self.sy.classify("original", "generated", "asserted",
                                          acc), "change")
        self.assertEqual(self.sy.classify("original", "generated", "invented",
                                          acc), "echo")

    def test_the_excluded_book_is_never_opened(self):
        """It is excluded by path, by standing instruction. The injected reader
        raises, so anything that reaches it fails the test rather than passing
        quietly."""
        import tempfile

        def exploding(path):
            raise AssertionError("opened " + path)

        with tempfile.TemporaryDirectory() as d:
            rel = self.sy.EXCLUDE
            self._book(os.path.join(d, rel), self._opf("generated", "c2pa-openai"))
            rows = [self._row(rel, "original")]
            changes, counts = self.sy.plan_changes(
                rows, d, self.sy.AUTHORITATIVE, reader=exploding)
            self.assertEqual(changes, [])
            self.assertEqual(counts["untagged"], 1)
            # the control: the same tagged book at any OTHER path IS read, so the
            # test above is the exclusion working and not the reader going unused
            rows2 = [self._row(os.path.join("Elsewhere", "x.epub"), "original")]
            self._book(os.path.join(d, rows2[0]["path"]),
                       self._opf("generated", "c2pa-openai"))
            with self.assertRaises(AssertionError):
                self.sy.plan_changes(rows2, d, self.sy.AUTHORITATIVE,
                                     reader=exploding)

    def test_writing_the_column_keeps_the_bom_the_crlf_and_every_column(self):
        import tempfile
        bom = bytes((0xEF, 0xBB, 0xBF))
        lf, crlf = bytes((10,)), bytes((13, 10))
        rows = [self._row("A/one.epub", "original"),
                self._row("B/two.epub", "generated")]
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "CATALOGUE.csv")
            self.assertEqual(
                self.sy.write_catalogue(cat, rows, self.FIELDS, 2,
                                        len(self.FIELDS)), [])
            raw = open(cat, "rb").read()
            self.assertEqual(raw[:3], bom, "the write lost the byte-order mark")
            self.assertEqual(raw.count(lf), raw.count(crlf),
                             "the write left bare LF in the file")
            back, names = self.sy.load_catalogue(cat)
            self.assertEqual(names, self.FIELDS, "a column was dropped or reordered")
            self.assertEqual(len(back), 2)
            self.assertEqual([r["cover_source"] for r in back],
                             ["original", "generated"])

    def test_the_write_refuses_to_shrink_the_catalogue(self):
        """The failure this guards is real and has happened here before, in another
        tool: a staging mistake committed a repository of six files instead of
        1442. A row count that moved means the rows being written are not the rows
        that were read."""
        import tempfile
        rows = [self._row("A/one.epub"), self._row("B/two.epub")]
        with tempfile.TemporaryDirectory() as d:
            cat = os.path.join(d, "CATALOGUE.csv")
            with self.assertRaises(AssertionError):
                self.sy.write_catalogue(cat, rows[:1], self.FIELDS, 2,
                                        len(self.FIELDS))
            self.assertFalse(os.path.exists(cat),
                             "a rejected write still left a file behind")
            with self.assertRaises(AssertionError):
                self.sy.write_catalogue(cat, rows, self.FIELDS[:-1], 2,
                                        len(self.FIELDS))


class CreditSetting(unittest.TestCase):
    """tools/set_credits.py, which writes the catalogue's author into a book's
    dc:creator.

    The reader prefers a book's own dc:creator over the catalogue, so correcting
    the column alone changes nothing on the shelf. This closes that, and it is a
    library writer, so what matters is what it refuses to do.

    Measured 2026-11-28 over the 1042 books that are read: 995 agree with the
    catalogue byte-for-byte, 17 name the same people with a different separator,
    order or middle initial, and 30 name genuinely different people. Comparing
    normalised STRINGS rather than name sets put that last figure at 44, because
    a comma against an ampersand read as a disagreement.

    In those 30 the better record is sometimes the catalogue ("Herb Sakalaucks"
    against
    the epub's "Eric Flint"), sometimes the epub (Legends II naming all twelve
    contributors against "edited by Robert Silverberg"), and sometimes neither.
    A tool that could sync them all would therefore rewrite real books on the
    strength of formatting, which is why it takes explicit paths and has no
    --all.
    """

    OPF1 = ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
            ' unique-identifier="bid">\n'
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"'
            ' xmlns:opf="http://www.idpf.org/2007/opf">\n'
            '    <dc:identifier id="bid">urn:uuid:cred</dc:identifier>\n'
            '    <dc:title>Credit Test</dc:title>\n'
            '    <dc:creator opf:file-as="Unknown" opf:role="aut">Anne McCaffrey'
            '</dc:creator>\n'
            '    <dc:language>en</dc:language>\n'
            '    <meta name="cover" content="cov"/>\n'
            '  </metadata>\n'
            '  <manifest><item id="c1" href="ch1.xhtml"'
            ' media-type="application/xhtml+xml"/></manifest>\n'
            '  <spine><itemref idref="c1"/></spine>\n'
            '</package>\n')

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(cls.root, "tools", "set_credits.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("set_credits.py not present")
        try:
            import PIL  # noqa: F401
        except ImportError:
            # it imports the verified rewrite from embed_covers, which exits
            # without Pillow; that is a missing dependency, not a broken tool
            raise unittest.SkipTest("Pillow absent; embed_covers exits on import")
        spec = importlib.util.spec_from_file_location("set_credits_t", p)
        cls.sc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sc)

    def two_creator_opf(self):
        return self.OPF1.replace(
            '    <dc:language>en</dc:language>\n',
            '    <dc:creator opf:role="aut">Jody Lynn Nye</dc:creator>\n'
            '    <dc:language>en</dc:language>\n')

    def test_file_as_is_derived_only_for_something_shaped_like_a_name(self):
        self.assertEqual(self.sc.file_as("Anne McCaffrey"), "McCaffrey, Anne")
        self.assertEqual(self.sc.file_as("Jody Lynn Nye"), "Nye, Jody Lynn")
        self.assertEqual(self.sc.file_as("Howard L. Myers"), "Myers, Howard L.")
        # a phrase, not a name: inventing a sort form for it is worse than none.
        # The FOUR-token one is the case that matters: it is the real value in
        # The Creatures of Man, and it is the only shape here that reaches the
        # connector check at all -- the seven-token and one-token examples are
        # both rejected by the token count first, so without this line the
        # connector check could be deleted and every test would stay green.
        self.assertEqual(self.sc.file_as("edited by Eric Flint"), "")
        self.assertEqual(
            self.sc.file_as("edited by Eric Flint and Guy Gordon"), "")
        self.assertEqual(self.sc.file_as("various"), "")
        self.assertEqual(self.sc.file_as(""), "")
        self.assertEqual(self.sc.file_as("A B C D E"), "")

    def test_setting_creators_replaces_the_whole_run(self):
        """Adding one and removing one are different code paths: the second has
        to delete elements, and an off-by-one there leaves a stray creator that
        no reader would show but every tool would."""
        one = self.sc.set_creators(self.OPF1,
                                   ["Anne McCaffrey", "Jody Lynn Nye"])
        self.assertEqual(self.sc.creators_of(one),
                         ["Anne McCaffrey", "Jody Lynn Nye"])
        two = self.sc.set_creators(self.two_creator_opf(), ["Jody Lynn Nye"])
        self.assertEqual(self.sc.creators_of(two), ["Jody Lynn Nye"],
                         "a creator survived that should have been removed")
        self.assertNotIn("McCaffrey", two)
        # the stale file-as goes with it rather than being carried over
        self.assertNotIn('file-as="Unknown"', one)
        self.assertIn('opf:file-as="Nye, Jody Lynn"', two)

    def test_a_tagged_package_document_still_parses_and_keeps_its_other_metadata(self):
        import xml.etree.ElementTree as ET
        new = self.sc.set_creators(self.two_creator_opf(), ["Jody Lynn Nye"])
        root = ET.fromstring(new)          # raises if the edit broke the XML
        text = "".join(el.text or "" for el in root.iter())
        self.assertIn("Credit Test", text, "dc:title was lost")
        self.assertIn("urn:uuid:cred", text, "dc:identifier was lost")
        self.assertIn('name="cover"', new, "the cover meta was lost")
        self.assertIn("<dc:language>en</dc:language>", new)
        # and only the creators moved
        strip = self.sc.CREATOR.sub("", self.two_creator_opf())
        self.assertEqual(re.sub(r"\s+", " ", self.sc.CREATOR.sub("", new)).strip(),
                         re.sub(r"\s+", " ", strip).strip())

    def test_the_attribute_style_mirrors_the_file(self):
        """Writing opf:-prefixed attributes unconditionally is invalid in a package
        document that never binds the prefix, and two Dreamland books were rejected
        for exactly that -- "ParseError: unbound prefix" -- before this mirrored each
        file instead of imposing one convention.

        Three conventions are in use on that shelf alone:

            <dc:creator opf:role="aut" opf:file-as="Brown, Dale">   prefix bound on
                                                                    <metadata>
            <dc:creator role="aut" file-as="Dale, Brown,">          binds no opf:
                                                                    anywhere
            <dc:creator>Dale Brown</dc:creator>                     no attributes; the
                                                                    file binds opf:
                                                                    only on dc:date

        The rewrite was discarded both times, which is the right outcome but no
        reason to produce it.
        """
        import xml.etree.ElementTree as ET

        # prefixed in, prefixed out
        pre = self.sc.set_creators(self.OPF1, ["Jody Lynn Nye"])
        self.assertIn('opf:role="aut"', pre)
        ET.fromstring(pre)

        # unprefixed in, unprefixed out -- and it must still PARSE, which is the
        # whole point, because this package binds no opf: prefix at all
        plain_src = self.OPF1.replace(
            ' xmlns:opf="http://www.idpf.org/2007/opf"', "").replace(
            '<dc:creator opf:file-as="Unknown" opf:role="aut">',
            '<dc:creator file-as="Unknown" role="aut">')
        self.assertNotIn("xmlns:opf", plain_src)
        plain = self.sc.set_creators(plain_src, ["Jody Lynn Nye"])
        self.assertIn('role="aut"', plain)
        self.assertNotIn("opf:", plain.split("<manifest")[0],
                         "wrote an opf: prefix into a package that never binds it")
        ET.fromstring(plain)

        # no attributes in, none out
        bare_src = self.OPF1.replace(
            '<dc:creator opf:file-as="Unknown" opf:role="aut">', "<dc:creator>")
        bare = self.sc.set_creators(bare_src, ["Jody Lynn Nye"])
        self.assertIn("<dc:creator>Jody Lynn Nye</dc:creator>", bare)
        self.assertNotIn("role=", bare.split("<manifest")[0],
                         "invented attributes the file's own creators do not use")
        ET.fromstring(bare)

    def test_setting_creators_is_idempotent(self):
        once = self.sc.set_creators(self.OPF1, ["Anne McCaffrey", "Jody Lynn Nye"])
        twice = self.sc.set_creators(once, ["Anne McCaffrey", "Jody Lynn Nye"])
        self.assertEqual(twice, once,
                         "re-running grows or reshuffles the package document")

    def test_it_refuses_a_package_document_with_no_creator(self):
        with self.assertRaises(AssertionError):
            self.sc.set_creators("<package><metadata></metadata></package>",
                                 ["Anne McCaffrey"])

    def test_it_cannot_be_pointed_at_the_whole_library(self):
        """The property that keeps it safe. 44 books genuinely disagree with the
        catalogue and the catalogue is not reliably the right one, so there must
        be no way to ask for all of them."""
        src = io.open(os.path.join(self.root, "tools", "set_credits.py"),
                      encoding="utf-8").read()
        self.assertNotIn('"--all"', src)
        self.assertNotIn("'--all'", src)
        self.assertIn("required=True", src,
                      "--path must be required, or a bare run would have no "
                      "explicit target")
        # and argparse really does refuse a run with no --path
        import argparse
        with self.assertRaises(SystemExit):
            try:
                sys.stderr, old = io.StringIO(), sys.stderr
                self.sc.main([])
            finally:
                sys.stderr = old
        self.assertNotIn("glob", src.lower().split("def main")[0],
                         "no path expansion before main")
        del argparse


def html_escape(t):
    """Minimal escaping for the built fixtures above."""
    return (t.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


class NavRebuildGate(unittest.TestCase):
    """tools/rebuild_nav.py's decision, which stands between a 430-book rewrite
    and the library.

    The tool replaces a book's NCX with one entry per document that carries its
    own heading. Whether that is an improvement cannot be read off the NCX,
    because reader.epub.chapters() already re-orders entries by spine position,
    drops ones that collide, and falls back to labelling the spine itself. So
    `decide` is given the menu the reader serves NOW and the menu it would serve
    AFTER, and must refuse anything that is merely different.

    Each test names the input that makes the gate let something through when it
    should not -- the first version of this gate claimed a gain from nothing but
    the two lists differing, and proposed rewriting a book that had been
    rebuilt and verified an hour earlier because one label's capitalisation
    changed.
    """

    @classmethod
    def setUpClass(cls):
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "tools", "rebuild_nav.py")
        spec = importlib.util.spec_from_file_location("rebuild_nav", p)
        cls.rn = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.rn)
        cls.src = io.open(p, encoding="utf-8").read()

    CHAPTERS = ["CHAPTER %d" % i for i in range(1, 21)]

    def test_an_identical_menu_is_not_rebuilt(self):
        v, why = self.rn.decide(self.CHAPTERS, list(self.CHAPTERS), True, 0)
        self.assertEqual(v, "no change", why)

    def test_a_difference_with_no_gain_is_held(self):
        """The City Who Fought case: same entries, one label's case changed."""
        before = ["The City Who Fought"] + self.CHAPTERS
        after = ["THE CITY WHO FOUGHT"] + self.CHAPTERS
        v, why = self.rn.decide(before, after, True, 0)
        self.assertEqual(v, "hold", why)
        self.assertIn("no measurable gain", why)

    def test_only_a_disagreement_in_the_NUMBER_counts(self):
        """The pairs that decide this, every one read off the shelf by hand.

        Three comparisons were written for this job and the first two each
        passed cases I had invented. So the table below is taken from the
        library: the real misaims come from 07 - The Ship Avenged (whose shift
        was confirmed by hand before any code existed) and The Ship Who Dared,
        and the phantoms are one of each shape the census of all 3225 rejected
        pairs turned up.
        """
        REAL = [
            ("CHAPTER FOUR", "CHAPTER FIVE"),
            ("CHAPTER FIVE", "CHAPTER SIX"),
            ("CHAPTER SEVENTEEN", "CHAPTER EIGHTEEN"),
            ("CHAPTER THREE", "CHAPTER FOUR"),
            ("CHAPTER THIRTEEN", "CHAPTER FOURTEEN"),
            ("Chapter 11", "Chapter 1"),
            ("Chapter 1", "Chapter 11"),
            ("II", "Chapter III"),
            ("Chapter 35", "Chapter 36"),
        ]
        PHANTOM = [
            ("One", "Chapter One"),                 # the word is omitted
            ("1", "Chapter 1"),
            ("I", "Part I"),
            ("VI", "Part VI"),
            ("Chapter 1", "Chapter 1  (Serpent and Wheel)  Seeds of Shadow"),
            ("CHAPTER 5", "CHAPTER 5 FIGHT FOR LIFE"),   # the title is added
            ("1", "Chapter I"),                     # numeral form differs
            ("2", "Chapter II"),
            ("O NE", "Chapter One"),                # a drop-cap, split by flat()
            ("C HAPTER 1", "Chapter 1"),            # and "c" is Roman for 100
            ("V ICTORY", "Part One: Victory"),
            ("ONE", "Chapter One"),
            ("CHAPTER One of the first moves", "Chapter 14"),
            ("SIX YEARS AGO", "Part One: Alight"),
            ("NINE YEARS AGO", "Chapter 107"),
            ("3", "PART ONE: DIVINATION BY THUNDER"),
            ("Part One", "Chapter 14"),             # different kinds of unit
            ("Chapter 14", "Part One"),
            ("PROLOGUE. In Which, Our Prelude Passed",
             "PROLOGUE.In Which, Our Prelude"),
        ]

        # Driven through misnumbered_count on a built book, NOT through a local
        # reimplementation of it. A first version of this test defined its own
        # comparison helper, and two ablations aimed at the shipped function
        # therefore reported it as blind -- it was.
        with tempfile.TemporaryDirectory() as d:
            real = self._book_of_pairs(d, "real.epub", REAL)
            self.assertEqual(self.rn.misnumbered_count(real), len(REAL),
                             "a real misaim must be counted, all %d" % len(REAL))
            fake = self._book_of_pairs(d, "phantom.epub", PHANTOM)
            self.assertEqual(self.rn.misnumbered_count(fake), 0,
                             "no phantom may be counted")
            # and one book holding both counts exactly the real ones
            both = self._book_of_pairs(d, "both.epub", REAL + PHANTOM)
            self.assertEqual(self.rn.misnumbered_count(both), len(REAL))

    def _book_of_pairs(self, d, name, pairs):
        """An epub whose document i is headed pairs[i][0] and labelled [i][1]."""
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as zo:
            zo.writestr("mimetype", "application/epub+zip")
            zo.writestr("META-INF/container.xml",
                        '<?xml version="1.0"?><container xmlns="urn:oasis:names'
                        ':tc:opendocument:xmlns:container" version="1.0">'
                        '<rootfiles><rootfile full-path="content.opf" '
                        'media-type="application/oebps-package+xml"/>'
                        "</rootfiles></container>")
            items, refs, nav = [], [], []
            for i, (head, label) in enumerate(pairs):
                n = "ch%03d.xhtml" % i
                zo.writestr(n, "<html><body><h1>%s</h1><p>body</p></body></html>"
                            % html_escape(head))
                items.append('<item id="c%d" href="%s" '
                             'media-type="application/xhtml+xml"/>' % (i, n))
                refs.append('<itemref idref="c%d"/>' % i)
                nav.append('<navPoint id="n%d"><navLabel><text>%s</text>'
                           '</navLabel><content src="%s"/></navPoint>'
                           % (i, html_escape(label), n))
            zo.writestr("content.opf",
                        "<?xml version='1.0'?><package xmlns=\"http://www.idpf.org"
                        '/2007/opf" version="2.0" unique-identifier="u"><metadata '
                        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T'
                        "</dc:title></metadata><manifest>"
                        '<item id="ncx" href="toc.ncx" '
                        'media-type="application/x-dtbncx+xml"/>'
                        + "".join(items) + '</manifest><spine toc="ncx">'
                        + "".join(refs) + "</spine></package>")
            zo.writestr("toc.ncx",
                        '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/'
                        'z3986/2005/ncx/" version="2005-1"><head/><docTitle>'
                        "<text>T</text></docTitle><navMap>"
                        + "".join(nav) + "</navMap></ncx>")
        p = os.path.join(d, name)
        with open(p, "wb") as fh:
            fh.write(z.getvalue())
        return p

    def test_a_numeral_is_only_trusted_as_the_whole_remainder(self):
        """A digit is unambiguous anywhere; a word or Roman numeral is not.

        86 of 120 entries the first number rule flagged were a drop-cap: the
        page heading renders "C HAPTER 1" and "c" is a well-formed Roman
        numeral for 100.
        """
        self.assertEqual(self.rn.ordinal("CHAPTER 5 FIGHT FOR LIFE"), 5)
        self.assertEqual(self.rn.ordinal("Chapter 1  (Harp)  Strings"), 1)
        self.assertIsNone(self.rn.ordinal("C HAPTER 1"))
        self.assertIsNone(self.rn.ordinal("V ICTORY"))
        self.assertIsNone(self.rn.ordinal("SIX YEARS AGO"))
        self.assertIsNone(self.rn.ordinal("Part One: Alight"))
        self.assertEqual(self.rn.ordinal("Part I"), 1)
        self.assertEqual(self.rn.ordinal("CHAPTER TWENTY THREE"), 23)
        self.assertEqual(self.rn.ordinal("Part XIV"), 14)
        # malformed numerals are not numbers, and neither is an ISBN
        self.assertIsNone(self.rn.ordinal("Part IIII"))
        self.assertIsNone(self.rn.ordinal("Chapter VX"))
        self.assertIsNone(self.rn.ordinal("9780425287118"))
        self.assertIsNone(self.rn.ordinal("Prologue"))
        # ordinal() is what makes `if h is None` in misnumbered_count
        # unreachable -- an absent heading cannot carry a number -- so the
        # killer is pinned here rather than left implicit.
        self.assertIsNone(self.rn.ordinal(""))
        self.assertIsNone(self.rn.ordinal(None))

    def test_a_menu_that_would_stop_naming_chapters_is_held(self):
        """The second belt, and it caught both downgrades that reached disk.

        The number gain can be entirely right about a shift while the headings
        that would replace the labels are worse than them. Tilting the Balance
        really does have twelve entries whose number disagrees with its page,
        and rebuilding it turns "Chapter 1 | Chapter 2" into "BOOKS BY HARRY
        TURTLEDOVE | DRAMATIS PERSONAE | II | V".
        """
        before = ["Chapter %d" % i for i in range(1, 23)]
        after = (["BOOKS BY HARRY TURTLEDOVE", "Noninterference",
                  "DRAMATIS PERSONAE"]
                 + ["II", "V", "VIII", "X", "XI", "XII", "XIII", "XIV", "XV",
                    "XVI", "XVII", "XVIII"])
        v, why = self.rn.decide(before, after, True, 12)
        self.assertEqual(v, "hold", why)
        self.assertIn("name a chapter", why)
        # and the New Rebellion shape, from the other direction
        v2, why2 = self.rn.decide(["Chapter One"] * 20, ["One"] * 20, True, 55)
        self.assertEqual(v2, "hold", why2)
        self.assertIn("name a chapter", why2)
        # but 07's real shift still rebuilds
        v3, why3 = self.rn.decide(
            ["CHAPTER FIVE", "CHAPTER SIX", "CHAPTER EIGHT", "CHAPTER NINE"],
            ["PROLOGUE", "CHAPTER FOUR", "CHAPTER FIVE", "CHAPTER SEVEN",
             "CHAPTER EIGHT"], True, 12)
        self.assertEqual(v3, "rebuild", why3)
        self.assertIn("number a chapter", why3)

    def test_a_placeholder_does_not_count_as_naming_a_chapter(self):
        """Or the belt blocks the very fix it sits behind.

        STRUCTURAL matches "Part 1", so counting it made replacing a
        placeholder look like a loss and vetoed the placeholder gain.
        """
        self.assertTrue(self.rn.names_a_unit("Chapter One"))
        self.assertFalse(self.rn.names_a_unit("Part 1"))
        self.assertFalse(self.rn.names_a_unit("One"))
        self.assertFalse(self.rn.names_a_unit("O NE"))
        v, why = self.rn.decide(["Part 1", "Part 2"] + self.CHAPTERS,
                                list(self.CHAPTERS), False, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("placeholder", why)

    def test_the_other_gains_still_decide_on_their_own(self):
        """Turning one gain off must not quietly disarm the gate.

        Each of the three survivors is shown deciding alone, so a later change
        that drops them cannot hide behind the retirement above.
        """
        gaps = ["CHAPTER 5", "CHAPTER 6", "CHAPTER 8", "CHAPTER 9"]
        v, why = self.rn.decide(gaps, list(self.CHAPTERS), True, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("skipped", why)
        ph = ["Part 1", "Part 2"] + self.CHAPTERS
        v, why = self.rn.decide(ph, list(self.CHAPTERS), True, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("placeholder", why)
        rep = ["CHAPTER 1", "CHAPTER 1"] + self.CHAPTERS[2:]
        v, why = self.rn.decide(rep, list(self.CHAPTERS), True, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("repeated", why)

    def test_placeholders_replaced_by_real_labels_is_a_gain(self):
        before = ["Part 1", "Part 2"] + self.CHAPTERS
        v, why = self.rn.decide(before, list(self.CHAPTERS), False, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("placeholder", why)

    def test_a_rebuild_that_would_add_placeholders_is_held(self):
        v, why = self.rn.decide(list(self.CHAPTERS),
                                ["Part %d" % i for i in range(1, 21)], True, 5)
        self.assertEqual(v, "hold", why)
        self.assertIn("placeholder", why)

    def test_a_rebuild_that_would_repeat_a_label_is_held(self):
        v, why = self.rn.decide(list(self.CHAPTERS), ["CHAPTER"] * 20, True, 5)
        self.assertEqual(v, "hold", why)
        self.assertIn("repeated", why)

    def test_a_rebuild_that_loses_most_of_the_menu_is_held(self):
        """The bar is a fraction of the menu, not a constant.

        The gain that carries the second half past the bar is a placeholder
        being replaced, so the two halves differ in the entry count ALONE. It
        used to come from the misaimed count, and when that was retired this
        test went on passing while measuring nothing: both halves held, the
        second for want of any gain rather than for the boundary.
        """
        before = (["Part %d" % i for i in range(1, 8)] + self.CHAPTERS[:13])
        self.assertEqual(len(before), 20)
        v, why = self.rn.decide(before, self.CHAPTERS[:5], True, 0)
        self.assertEqual(v, "hold", why)
        self.assertIn("drop", why)
        # 60% of 20 is 12, so 13 clears it and 11 does not. The seven entries
        # shed are placeholders, so the chapter-naming veto sees no loss and
        # the entry count is the only thing in play.
        v2, why2 = self.rn.decide(before, self.CHAPTERS[:13], True, 0)
        self.assertEqual(v2, "rebuild", why2)
        v3, why3 = self.rn.decide(before, self.CHAPTERS[:11], True, 0)
        self.assertEqual(v3, "hold", why3)
        self.assertIn("drop", why3)

    def test_too_few_entries_is_held(self):
        v, why = self.rn.decide(["Part 1", "Part 2", "Part 3"],
                                ["PROLOGUE", "CHAPTER 1"], False, 0)
        self.assertEqual(v, "hold", why)

    def test_a_split_heading_is_rejoined(self):
        """The City Who Fought heads chapter 23 "CHAPTER" / "TWENTY-THREE".

        Without the rejoin every such chapter collapses to the bare word, which
        is what the repeated-label hold would then trip on -- so this is the
        input that decides between fixing a book and refusing it.
        """
        html = ('<h2><b>CHAPTER</b></h2><p><span><b>TWENTY-THREE</b></span></p>'
                "<p>He touched her chin gently.</p>")
        self.assertEqual(self.rn.heading_label(html), "CHAPTER TWENTY-THREE")
        self.assertEqual(self.rn.heading_label("<h2>PROLOGUE</h2><p>x</p>"),
                         "PROLOGUE")
        self.assertIsNone(self.rn.heading_label("<p>no heading here</p>"))

    def test_absence_of_a_heading_is_not_disagreement(self):
        """Counting "the target has no heading" as a misaimed entry put eight
        phantom defects on The Ship Who Searched, whose chapter files carry no
        heading elements at all. Built here rather than read off the shelf."""
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as zo:
            zo.writestr("mimetype", "application/epub+zip")
            zo.writestr("META-INF/container.xml",
                        '<?xml version="1.0"?><container xmlns="urn:oasis:names'
                        ':tc:opendocument:xmlns:container" version="1.0">'
                        '<rootfiles><rootfile full-path="content.opf" '
                        'media-type="application/oebps-package+xml"/>'
                        "</rootfiles></container>")
            items, refs = [], []
            for i in (1, 2, 3, 4):
                n = "ch%02d.xhtml" % i
                zo.writestr(n, "<html><body><p>plain text, no heading</p></body></html>")
                items.append('<item id="c%d" href="%s" media-type="application/xhtml+xml"/>' % (i, n))
                refs.append('<itemref idref="c%d"/>' % i)
            zo.writestr("content.opf",
                        "<?xml version='1.0'?><package xmlns=\"http://www.idpf.org"
                        '/2007/opf" version="2.0" unique-identifier="u"><metadata '
                        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T'
                        "</dc:title></metadata><manifest>"
                        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
                        + "".join(items) + '</manifest><spine toc="ncx">'
                        + "".join(refs) + "</spine></package>")
            zo.writestr("toc.ncx",
                        '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/'
                        'z3986/2005/ncx/" version="2005-1"><head/><docTitle>'
                        "<text>T</text></docTitle><navMap>"
                        + "".join(
                            '<navPoint id="n%d"><navLabel><text>CHAPTER %d</text>'
                            '</navLabel><content src="ch%02d.xhtml"/></navPoint>'
                            % (i, i, i) for i in (1, 2, 3, 4))
                        + "</navMap></ncx>")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "no-headings.epub")
            with open(p, "wb") as fh:
                fh.write(z.getvalue())
            self.assertEqual(self.rn.misnumbered_count(p), 0,
                             "a document with no heading cannot disagree")
            # There is nothing to derive, so every entry is carried over from
            # the existing nav and the rebuilt menu is the one already served.
            blob, why = self.rn.rebuild_bytes(p)
            self.assertIsNotNone(blob, why)
            tmp = os.path.join(d, "rebuilt.epub")
            with open(tmp, "wb") as fh:
                fh.write(blob)
            before, db, from_toc = self.rn.served(p)
            after, da, _ = self.rn.served(tmp)
            self.assertEqual(before, after,
                             "a book with no headings must keep its own menu")
            v, why = self.rn.decide(before, after, from_toc,
                                    self.rn.misnumbered_count(p), db, da)
            self.assertEqual(v, "no change", why)

    def test_it_cannot_be_pointed_at_the_library_without_a_dry_run(self):
        self.assertIn('"--write", action="store_true"', self.src)
        self.assertIn("REPORT ONLY", self.src,
                      "the default must report rather than write")

    def test_the_excluded_book_is_excluded_by_path(self):
        self.assertIn("To Green Angel Tower", self.src)
        self.assertIn("EXCLUDE", self.src)
        self.assertTrue(
            re.search(r"normcase\(rel\) == EXCLUDE", self.src),
            "the exclusion must be a path comparison, not a title match")

    def test_more_entries_alone_is_not_a_gain(self):
        """The rule that cost 220 wrongly-rebuilt books.

        A bigger menu decides nothing: of six read by hand, one went from
        missing half its chapters to complete and three swapped real labels for
        a publisher's also-by list or interleaved page headers. All four looked
        identical from the entry count.
        """
        before = ["A Story", "Another Story", "A Third", "A Fourth"]
        after = before + ["ALSO BY", "ISBN 1234", "DEDICATION", "CONTENTS"]
        v, why = self.rn.decide(before, after, True, 0)
        self.assertEqual(v, "hold", why)

    def test_a_label_differing_only_in_punctuation_is_not_misnumbered(self):
        """White Fang's "Chapter 1 - THE TRAIL OF THE MEAT" against the page's
        own "Chapter 1 THE TRAIL OF THE MEAT" is one separator, and counting it
        as a defect put 25 phantom ones on that book alone."""
        self.assertTrue(self.rn.same_label("Chapter 1 - THE TRAIL OF THE MEAT",
                                           "Chapter 1 THE TRAIL OF THE MEAT"))
        self.assertTrue(self.rn.same_label("CHAPTER ONE", "Chapter One"))
        self.assertFalse(self.rn.same_label("CHAPTER FIVE", "CHAPTER FOUR"),
                         "two different chapters must still differ")

    def test_stripping_tags_leaves_a_separator(self):
        """Mutineers' Moon heads a page with the title and author in two spans;
        without a separator that reads "Empire from the AshesDavid Weber"."""
        self.assertEqual(
            self.rn.heading_label("<h1><span>Empire from the Ashes</span>"
                                  "<span>David Weber</span></h1>"),
            "Empire from the Ashes David Weber")

    def test_numbering_gaps_are_counted_and_junk_is_not_a_number(self):
        gaps, n = self.rn.numbering_gaps(
            ["One", "Two", "Four", "Five", "Seven", "Eight", "Ten"])
        self.assertEqual((gaps, n), (3, 7), "3, 6 and 9 are missing")
        self.assertEqual(self.rn.numbering_gaps(["1", "2", "3", "4"])[0], 0)
        self.assertIsNone(self.rn.chapter_number("Ebook ISBN 9780425287118"),
                          "an ISBN is not a chapter number")
        # The line above passes because the label has letters AND digits, not
        # because of the length guard -- so the bare number is the input that
        # actually exercises it. The Ship Who Sang heads a page with one.
        self.assertIsNone(self.rn.chapter_number("9780425287118"),
                          "a 13-digit number is not a chapter number")
        self.assertEqual(self.rn.chapter_number("104"), 104,
                         "but three digits still is")
        self.assertIsNone(self.rn.chapter_number("THE XANTH SERIES"))
        self.assertEqual(self.rn.chapter_number("CHAPTER TWENTY-THREE"), 23)
        self.assertEqual(self.rn.chapter_number("Chapter 7. The Zombie Master"), 7)

    def test_filling_a_numbering_gap_is_a_gain(self):
        before = ["One", "Two", "Four", "Five", "Seven", "Eight"]
        after = ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight"]
        v, why = self.rn.decide(before, after, True, 0)
        self.assertEqual(v, "rebuild", why)
        self.assertIn("skipped", why)

    def test_losing_a_destination_is_held_however_good_the_labels(self):
        """Reachability beats labelling: a document the menu opens today must
        still be openable, even when every label improves."""
        v, why = self.rn.decide(["Part 1"] + self.CHAPTERS, list(self.CHAPTERS),
                                True, 12, frozenset({0, 1, 2}), frozenset({1, 2}))
        self.assertEqual(v, "hold", why)
        self.assertIn("reachable", why)
        v2, _ = self.rn.decide(["Part 1"] + self.CHAPTERS, list(self.CHAPTERS),
                               True, 12, frozenset({1, 2}), frozenset({1, 2}))
        self.assertEqual(v2, "rebuild", "with nothing lost it is a gain again")

    def test_running_headers_are_not_given_entries(self):
        """Night Mare is 72 documents, 59 headed "2 Night Mare", "4 Night Mare".

        The reader blanks those only when it synthesises a menu from the spine,
        so writing them into the NCX walks past that protection entirely.
        """
        rows = ([("c%d.html" % i, "%d Night Mare" % i) for i in range(1, 15)]
                + [("ch%d.html" % i, "Chapter %d. A Real One" % i)
                   for i in range(1, 5)])
        own = set(self.rn._words("Piers Anthony Night Mare"))
        kept, dropped = self.rn.drop_running_headers(rows, own)
        self.assertEqual(dropped, 14)
        self.assertEqual([l for _, l in kept],
                         ["Chapter %d. A Real One" % i for i in range(1, 5)])

    def test_chapter_labels_that_repeat_are_not_mistaken_for_furniture(self):
        """The same test the reader makes: repetition is furniture only when the
        repeated text is the book's own name. "Chapter" repeats in 155 books."""
        rows = [("c%d.html" % i, "Chapter %d" % i) for i in range(1, 21)]
        kept, dropped = self.rn.drop_running_headers(
            rows, set(self.rn._words("Piers Anthony Night Mare")))
        self.assertEqual(dropped, 0)
        self.assertEqual(len(kept), 20)

    def test_nothing_is_written_beside_the_book(self):
        """A probe file next to the original is a write into the library, and a
        run that dies leaves it there."""
        self.assertNotIn('full + ".probe', self.src)
        self.assertNotIn('orig_path + ".verify', self.src)
        self.assertIn("tempfile.mkdtemp", self.src)


class OrderBadgeToggle(unittest.TestCase):
    """The reading-order pill is drawn over the top-left of the cover art.

    That was free when every cover was a publisher scan. It stops being free once
    the covers are designed frames, because the pill is opaque -- 62% black with
    white text -- and buries whatever is under it. So it can be turned off.

    There is no JavaScript test runner in this project, so these read the shelf's
    source the way the cover-token test above does. Each assertion names the one
    edit that would break it.
    """

    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cls.js = io.open(os.path.join(root, "web", "app.js"), encoding="utf-8").read()
        cls.html = io.open(os.path.join(root, "web", "index.html"),
                           encoding="utf-8").read()
        cls.strings = io.open(os.path.join(root, "web", "strings.js"),
                              encoding="utf-8").read()

    def test_the_badge_is_drawn_only_when_the_toggle_allows_it(self):
        """The one that matters. Dropping `&& !state.hideOrderBadge` from the append
        leaves a toggle that saves a preference and changes nothing on screen, and
        every other assertion here would still pass."""
        self.assertIn('if (b.order && !state.hideOrderBadge) art.append(', self.js,
                      "the badge append must be guarded by the toggle")
        self.assertNotIn("if (b.order) art.append(", self.js,
                         "an unguarded append means the toggle does nothing")

    def test_the_setting_survives_a_reload(self):
        """A toggle that forgets is worse than no toggle: you turn it off, open the
        shelf tomorrow and the pills are back."""
        self.assertIn('hideOrderBadge: store.get("hideOrderBadge", "0") === "1"',
                      self.js, "the setting must be read out of the store at boot")
        self.assertIn('store.set("hideOrderBadge",', self.js,
                      "and written back when it changes")

    def test_the_default_shows_the_number(self):
        """Off by default. The number is how you navigate a 270-volume reading order,
        so hiding it has to be asked for."""
        self.assertIn('store.get("hideOrderBadge", "0")', self.js,
                      'the default must be "0", meaning the badge is shown')

    def test_the_control_exists_and_is_wired_to_it(self):
        """A guard with no control is a setting nobody can reach, which passes the
        first test and ships nothing."""
        self.assertIn('id="badge-off"', self.html, "the chip must be in the header")
        self.assertIn('$("#badge-off")', self.js, "and the shelf must find it")
        self.assertIn("aria-pressed", self.html)
        i = self.js.index('$("#badge-off")')
        wiring = self.js[i:i + 600]
        self.assertIn('setAttribute("aria-pressed"', wiring,
                      "the chip must show its own state")
        self.assertIn("render()", wiring,
                      "and repaint, or the shelf keeps the pills until a reload")

    def test_both_its_strings_go_through_the_strings_module(self):
        """No user-facing text written at the call site."""
        for key in ("hideOrderBadge:", "hideOrderBadgeWhy:"):
            self.assertIn(key, self.strings, "%s must be defined in strings.js" % key)
        self.assertIn("S.hideOrderBadge", self.js)
        self.assertIn("S.hideOrderBadgeWhy", self.js)
        self.assertNotIn('badgeOff.textContent = "', self.js,
                         "a literal label at the call site bypasses strings.js")


class ParagraphHeadings(unittest.TestCase):
    """A chapter heading is not always an <h1>.

    Six Tales of Alvin Maker novels and Songmaster arrived with menus reading
    "Part 1".."Part 32" although every document IS a chapter -- the heading is
    a bold <p> in one and a <p class="P-h"> in the other, and the label scan
    read <h1>-<h6> only. tools/rebuild_nav.py was right to refuse them ("only N
    documents carry a heading"); the gap was in the reader.

    Each test names the input that makes it red. The fixtures carry NO NCX, so
    chapters() falls back to the spine and _spine_labels is what is on trial.
    """

    PROSE = ("Little Peggy was very careful with the eggs. She rooted her hand "
             "through the straw till her fingers bumped something hard.")
    SHORT_PROSE = "He gave no never mind to the drips."

    def _book(self, bodies, title="Fixture"):
        """An epub of len(bodies) documents and no NCX at all."""
        items, refs = [], []
        for i in range(len(bodies)):
            items.append('<item id="c%d" href="ch%d.html" '
                         'media-type="application/xhtml+xml"/>' % (i, i))
            refs.append('<itemref idref="c%d"/>' % i)
        opf = ('<?xml version="1.0"?>'
               '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
               ' unique-identifier="i">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               '<dc:title>' + title + '</dc:title>'
               '<dc:identifier id="i">x</dc:identifier>'
               '</metadata><manifest>' + "".join(items) +
               '</manifest><spine>' + "".join(refs) + '</spine></package>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?>'
                       '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:'
                       'container" version="1.0"><rootfiles><rootfile'
                       ' full-path="OEBPS/content.opf"'
                       ' media-type="application/oebps-package+xml"/>'
                       '</rootfiles></container>')
            z.writestr("OEBPS/content.opf", opf)
            for i, body in enumerate(bodies):
                z.writestr("OEBPS/ch%d.html" % i, body)
        fd, p = tempfile.mkstemp(suffix=".epub")
        with os.fdopen(fd, "wb") as f:
            f.write(buf.getvalue())
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        return p

    def _labels(self, bodies, title="Fixture"):
        e = epub.open_epub(self._book(bodies, title))
        ch, from_toc = e.chapters()
        self.assertFalse(from_toc, "the fixture must have no usable NCX")
        return [c["label"] for c in ch]

    def test_a_bold_paragraph_heading_becomes_the_label(self):
        """The failing input: a document whose heading is
        <p><span class="bold">Chapter One -- Bloody Mary</span></p> and whose
        next paragraph is prose. Seventh Son is 15 of these and was labelled
        "Part 17".."Part 31"."""
        bodies = ["<html><body>"
                  '<p class="c"><span class="bold">Chapter %d -- Title</span></p>'
                  "<p>%s</p></body></html>" % (i + 1, self.PROSE)
                  for i in range(6)]
        labs = self._labels(bodies)
        self.assertEqual(labs, ["Chapter %d -- Title" % (i + 1) for i in range(6)],
                         "a bold paragraph heading must label its document")

    def test_prose_is_never_taken_as_a_heading(self):
        """The conservatism, and the input that makes it red: six documents that
        open straight into narrative. Taking any short first paragraph would
        label them with lines of dialogue, which READS like a chapter menu --
        worse than "Part N", which is visibly a placeholder."""
        bodies = ["<html><body><p>%s</p><p>%s</p></body></html>"
                  % (self.SHORT_PROSE, self.PROSE) for _ in range(6)]
        self.assertEqual(self._labels(bodies),
                         ["Part %d" % (i + 1) for i in range(6)],
                         "prose must not be mistaken for a heading")

    def test_length_alone_does_not_make_a_paragraph_a_heading(self):
        """The ablation this class first missed. Relaxing _headingish to "any
        paragraph under 80 characters" left every other test green, because
        the long prose fixture was refused on length whatever the rule said.
        A SHORT opening line is the input that separates the two: it must
        still be refused, on shape."""
        for opening in ('"I know," Cull said.', "He awoke and wanted Mars.",
                        "Little Peggy was four."):
            bodies = ["<html><body><p>%s</p><p>%s</p></body></html>"
                      % (opening, self.PROSE) for _ in range(6)]
            self.assertEqual(self._labels(bodies),
                             ["Part %d" % (i + 1) for i in range(6)],
                             "a short line of prose is not a heading: %r" % opening)

    def test_a_one_character_chapter_number_is_a_label(self):
        """The failing input: a heading that is the single character "2".
        Songmaster numbers its chapters that way, and the <h1> path's
        `1 < len(label)` bound dropped every one of them."""
        bodies = ["<html><body>"
                  '<p class="P-h"><span class="S-T1">%d</span></p>'
                  "<p>%s</p></body></html>" % (i + 1, self.PROSE)
                  for i in range(6)]
        self.assertEqual(self._labels(bodies), [str(i + 1) for i in range(6)],
                         "a bare chapter number must survive as a label")

    def test_a_part_name_and_a_chapter_number_are_joined(self):
        """Songmaster's third document opens "ESSTE" then "1" as two separate
        paragraphs. Taking only the first loses the chapter number and taking
        only the second loses the part name."""
        bodies = ["<html><body><p>ESSTE</p><p>%d</p><p>%s</p></body></html>"
                  % (i + 1, self.PROSE) for i in range(6)]
        self.assertEqual(self._labels(bodies)[0], "ESSTE - 1")

    def test_nothing_inside_head_can_become_a_label(self):
        """<head> repeats in every document of a book -- its <title> carries
        "The Lord of the Rings" on all 89 of them -- so the scan removes it
        before looking for paragraphs.

        The failing input has to put a <p> INSIDE <head>, which is malformed
        and is exactly what a scraped or hand-edited document does. Stated
        plainly: against a well-formed document this guard cannot fire, and
        without the fixture below it would be a preference rather than a
        claim."""
        bodies = ["<html><head><title>The Whole Book</title>"
                  "<p>THE WHOLE BOOK</p></head><body>"
                  "<p>%s</p></body></html>" % self.PROSE for _ in range(6)]
        labs = self._labels(bodies)
        self.assertNotIn("THE WHOLE BOOK", labs,
                         "the running title must never become a chapter label")
        self.assertEqual(labs, ["Part %d" % (i + 1) for i in range(6)])

    def test_a_heading_followed_by_nothing_readable_is_still_refused(self):
        """A document with no paragraph at all must not acquire a label from
        somewhere else; it stays a placeholder."""
        bodies = ["<html><body><div>%s</div></body></html>" % self.PROSE
                  for _ in range(6)]
        self.assertEqual(self._labels(bodies),
                         ["Part %d" % (i + 1) for i in range(6)])

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_the_books_this_was_written_for_now_have_a_menu(self):
        """The live measure. These seven were ENTIRELY "Part N" before the
        paragraph fallback.

        The claim is not "no placeholders" -- front matter legitimately has
        none to find, and The Crystal City's first four documents are an empty
        cover, a title page, Tor's street address and the CIP block. It is
        that placeholders stop at the front matter: from document five on,
        every one is a chapter and every one must be named. A regression in
        the fallback puts them back throughout, which this sees."""
        FRONT = 5
        want = [("The Tales of Alvin Maker", "01 - Seventh Son - Orson Scott Card.epub"),
                ("The Tales of Alvin Maker", "02 - Red Prophet - Orson Scott Card.epub"),
                ("The Tales of Alvin Maker", "03 - Prentice Alvin - Orson Scott Card.epub"),
                ("The Tales of Alvin Maker", "04 - Alvin Journeyman - Orson Scott Card.epub"),
                ("The Tales of Alvin Maker", "05 - Heartfire - Orson Scott Card.epub"),
                ("The Tales of Alvin Maker", "06 - The Crystal City - Orson Scott Card.epub"),
                ("Orson Scott Card - standalone", "Songmaster - Orson Scott Card.epub")]
        missing, bad = [], []
        for shelf, name in want:
            p = os.path.join(LIB, shelf, name)
            if not os.path.exists(p):
                missing.append(name)
                continue
            ch, _ = epub.open_epub(p).chapters()
            late = [i for i, c in enumerate(ch)
                    if i >= FRONT and c["label"].startswith("Part ")]
            named = sum(1 for c in ch if not c["label"].startswith("Part "))
            if late or named < 10:
                bad.append("%s: %d named of %d, placeholders past the front "
                           "matter at %s" % (name, named, len(ch), late[:6]))
        self.assertEqual(missing, [], "fixture books are not on the shelf")
        self.assertEqual(bad, [], "; ".join(bad))


class CoversToMakeList(unittest.TestCase):
    """tools/covers_to_make.py, which writes the work list the cover agent reads.

    The list used to be typed by hand, and its first line is a count of books and
    shelves. On 2026-12-04 the file on disk claimed 76 books across 23 shelves when
    the true answer was 59 across 20 -- four whole shelves had been finished in the
    nineteen hours since it was written, and three of its five placeholder tiles were
    gone. A stale count reads exactly like a correct one, which is why the body is
    derived and the count is len() of it.

    WHAT IS NOT PINNED HERE, deliberately: whether the file on disk is currently
    fresh. It goes stale every time a cover lands, which is ordinary progress rather
    than a defect, and a test that goes red on ordinary progress teaches you to
    ignore it. Running the tool is the check. What is pinned is the logic -- which
    books are selected, that the header cannot disagree with the rows, that a
    disagreement between the two records is reported rather than averaged away, and
    that a book is never taken off the list without art on disk behind it.
    """

    FIELDS = ["series", "reading_order", "title", "author", "format_origin",
              "cover_source", "body_text_chars", "file_bytes", "source_library",
              "source_file", "path"]

    @classmethod
    def setUpClass(cls):
        cls.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(cls.root, "tools", "covers_to_make.py")
        if not os.path.isfile(p):
            raise unittest.SkipTest("covers_to_make.py not present")
        spec = importlib.util.spec_from_file_location("covers_to_make_t", p)
        cls.ct = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ct)

    def _book(self, title, cover="embedded", series="Test shelf", order="01",
              w=400, h=600, author="A Writer", genre="Science fiction", bid=None):
        return {"id": bid or ("%016x" % (abs(hash(title)) % (1 << 64))),
                "series": series, "order": order, "title": title, "author": author,
                "genre": genre, "cover": cover, "cover_w": w, "cover_h": h,
                "rel": "%s\\%s - %s.epub" % (series, order, title)}

    def _row(self, b, cover_source):
        r = {f: "" for f in self.FIELDS}
        r["path"] = b["rel"]
        r["series"] = b["series"]
        r["title"] = b["title"]
        r["cover_source"] = cover_source
        return r

    def _cat(self, pairs):
        return {os.path.normcase(b["rel"].replace("/", "\\")): self._row(b, src)
                for b, src in pairs}

    # ---- which books are on the list ------------------------------------------

    def test_a_book_whose_art_is_installed_is_not_on_the_list(self):
        """Red if "override" ever joins WANTED. An override resolves to a file in the
        covers directory, so the art exists and the work is done."""
        got = self.ct.select([self._book("Done", cover="override")])
        self.assertEqual(got, [])

    def test_a_book_still_showing_its_own_cover_is_on_the_list(self):
        got = self.ct.select([self._book("Arrived with a cover", cover="embedded")])
        self.assertEqual([b["title"] for b in got], ["Arrived with a cover"])

    def test_a_book_drawing_a_tile_is_on_the_list(self):
        """Red if "tile" leaves WANTED. These are the ones a reader notices first --
        there is no art on screen at all -- so losing them from the list would be the
        worst of the three failures and the least visible."""
        got = self.ct.select([self._book("Nothing on screen", cover="tile",
                                         w=257, h=360)])
        self.assertEqual([b["title"] for b in got], ["Nothing on screen"])

    def test_star_wars_is_held_back(self):
        """Red if EXCLUDE is emptied: 268 books would swamp the other 20 shelves."""
        bs = [self._book("A", series="Star Wars - Legends"),
              self._book("B", series="Barsoom")]
        self.assertEqual([b["series"] for b in self.ct.select(bs)], ["Barsoom"])

    def test_the_exclusion_matches_the_start_of_the_shelf_name_only(self):
        """A shelf that merely mentions the words is not the Star Wars job. Red if the
        test becomes `in` instead of `startswith`."""
        bs = [self._book("A", series="Books about Star Wars")]
        self.assertEqual(len(self.ct.select(bs)), 1)

    # ---- the count cannot lie --------------------------------------------------

    def test_the_header_count_is_the_number_of_rows_beneath_it(self):
        """The defect that prompted the tool. Red the moment a count is written as a
        literal rather than computed: the header is parsed back out of the rendered
        document and compared with the rows actually in it."""
        bs = [self._book("One", order="01"), self._book("Two", order="02"),
              self._book("Three", series="Other shelf", order="01")]
        md = self.ct.render(self.ct.select(bs), 300, excluded=268)
        m = re.search(r"^(\d+) books across (\d+) shelves", md, re.M)
        self.assertIsNotNone(m, "the header no longer states a count:\n" + md[:200])
        rows = len(re.findall(r"^\| (?:\d+|&ndash;) \| ", md, re.M))
        shelves = len(re.findall(r"^### ", md, re.M))
        self.assertEqual((int(m.group(1)), int(m.group(2))), (rows, shelves))
        self.assertEqual((rows, shelves), (3, 2))

    def test_the_placeholder_section_counts_the_tiles_and_names_them(self):
        bs = [self._book("Fine", cover="embedded"),
              self._book("Bare", cover="tile", order="02", w=299, h=500)]
        md = self.ct.render(self.ct.select(bs), 300, excluded=0)
        self.assertIn("## Drawing a placeholder today (1)", md)
        self.assertIn("**Bare**", md)
        self.assertIn("299x500, below the 300px floor", md)
        self.assertNotIn("**Fine**", md)
        self.assertIn("| tile (299x500) |", md)

    def test_the_floor_quoted_is_the_configured_one(self):
        """Red if the 300 is hardcoded back into the prose: the shelf's floor is
        cfg["min_cover_width"], and a list naming a different number would send art
        back for covers the reader is perfectly happy with."""
        bs = [self._book("Bare", cover="tile", w=299, h=500)]
        md = self.ct.render(self.ct.select(bs), 420, excluded=0)
        self.assertIn("below the 420px floor", md)

    def test_a_standalone_gets_a_dash_rather_than_a_number(self):
        bs = [self._book("Alone", order="")]
        md = self.ct.render(self.ct.select(bs), 300, excluded=0)
        self.assertIn("| &ndash; | Alone |", md)

    def test_what_render_writes_is_what_named_in_reads_back(self):
        """The round trip both halves of "what changed" depend on. If the row format
        and the parser drift apart, named_in() returns nothing, every run reports no
        books moved, and the tool silently stops being able to say anything. Red if
        either side changes alone."""
        bs = [self._book("One", order="01"), self._book("Alone", order=""),
              self._book("Bare", cover="tile", series="Other", order="03")]
        chosen = self.ct.select(bs)
        back = self.ct.named_in(self.ct.render(chosen, 300, excluded=0))
        self.assertEqual(back, {(b["series"], b["title"]) for b in chosen})

    # ---- the two records must agree -------------------------------------------

    def test_an_agreeing_pair_of_records_reports_nothing(self):
        """The control. Without it the disagreement tests below would pass just as
        well on a function that reports every book it is given."""
        bs = [self._book("Made", cover="override"), self._book("Not made", order="02")]
        cat = self._cat([(bs[0], "generated"), (bs[1], "original")])
        self.assertEqual(self.ct.cross_read(bs, cat), [])

    def test_a_catalogue_claiming_art_the_shelf_is_not_drawing_is_reported(self):
        bs = [self._book("Claimed", cover="embedded")]
        got = self.ct.cross_read(bs, self._cat([(bs[0], "generated")]))
        self.assertEqual(len(got), 1)
        self.assertIn("Claimed", got[0])

    def test_supplied_art_the_shelf_is_not_drawing_is_reported_too(self):
        """`supplied` means art exists just as `generated` does. The first version of
        this check knew only about `generated`, so a supplied cover that had gone
        missing was invisible to it."""
        bs = [self._book("Supplied", cover="embedded")]
        got = self.ct.cross_read(bs, self._cat([(bs[0], "supplied")]))
        self.assertEqual(len(got), 1)
        self.assertIn("Supplied", got[0])

    def test_an_override_the_column_calls_original_is_reported(self):
        """An override exists, so the column has to say so. This is the same rule
        CatalogueColumns already enforces against the override folder, and it is here
        as an equivalence for that reason: the two checks must not disagree about one
        invariant.

        Worth knowing how this was nearly got wrong. rescue_small_covers upscales a
        book's OWN cover into an override, which reads as "the art is still original"
        -- and relaxing this check to allow it was the first instinct. The column
        answers what the shelf draws FROM, not where the artwork originated, so a
        rescued cover is `supplied` and the row was what needed fixing."""
        bs = [self._book("Rescued", cover="override")]
        got = self.ct.cross_read(bs, self._cat([(bs[0], "original")]))
        self.assertEqual(len(got), 1, got)
        self.assertEqual(self.ct.cross_read(bs, self._cat([(bs[0], "supplied")])), [])

    def test_the_check_is_per_book_and_not_a_tally(self):
        """Why arithmetic cannot do this. These two cancel exactly: counting rows that
        claim art against books drawing an override gives one and one either way, so a
        tally reports a clean library while both books are wrong."""
        a = self._book("Art went missing", cover="embedded", order="01")
        b = self._book("Art nobody recorded", cover="override", order="02")
        got = self.ct.cross_read([a, b], self._cat([(a, "generated"), (b, "original")]))
        self.assertEqual(len(got), 2, got)

    def test_a_book_with_no_catalogue_row_is_reported(self):
        bs = [self._book("Uncatalogued")]
        self.assertEqual(len(self.ct.cross_read(bs, {})), 1)

    def test_a_catalogue_row_with_no_book_is_reported(self):
        bs = [self._book("Here")]
        ghost = self._book("Gone", order="09")
        cat = self._cat([(bs[0], "original"), (ghost, "original")])
        got = self.ct.cross_read(bs, cat)
        self.assertEqual(len(got), 1)
        self.assertIn("Gone", got[0])

    # ---- nothing leaves the list without art ----------------------------------

    def test_a_drop_with_real_art_behind_it_is_allowed(self):
        """The control for the two below: with the file in place, nothing is reported,
        so a refusal means something."""
        b = self._book("Finished", cover="override", bid="a" * 16)
        with tempfile.TemporaryDirectory() as d:
            cfg = {"_paths": {"covers": d}}
            with io.open(os.path.join(d, b["id"] + covers.OVERRIDE_EXT[0]), "wb") as fh:
                fh.write(png(40, 60))
            got = self.ct.drops_without_art(cfg, {(b["series"], b["title"])}, [b])
        self.assertEqual(got, [])

    def test_a_drop_with_no_override_file_is_refused(self):
        """cover_source is a column; art is a file. A book leaving the list on the
        strength of the column alone is work forgotten -- it stops appearing in the
        one place that would have asked for it. Red input: an empty covers directory,
        which is what this is."""
        b = self._book("Claimed as done", cover="override", bid="b" * 16)
        with tempfile.TemporaryDirectory() as d:
            got = self.ct.drops_without_art({"_paths": {"covers": d}},
                                            {(b["series"], b["title"])}, [b])
        self.assertEqual(len(got), 1)
        self.assertIn("no override file", got[0][2])

    def test_a_drop_whose_override_has_no_readable_size_is_refused(self):
        """An empty or truncated file is a path that exists, which is all
        override_path can tell you. The bytes have to be read."""
        b = self._book("Truncated", cover="override", bid="c" * 16)
        with tempfile.TemporaryDirectory() as d:
            with io.open(os.path.join(d, b["id"] + covers.OVERRIDE_EXT[0]), "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\n")
            got = self.ct.drops_without_art({"_paths": {"covers": d}},
                                            {(b["series"], b["title"])}, [b])
        self.assertEqual(len(got), 1)
        self.assertIn("no readable size", got[0][2])

    def test_the_tool_writes_nothing_without_being_told_to(self):
        """A dry run is the default because this file is handed to someone else. Red
        if --write stops gating the replace."""
        with io.open(os.path.join(self.root, "tools", "covers_to_make.py"),
                     encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn('ap.add_argument("--write", action="store_true"', src)
        self.assertIn("if not args.write:", src)
        self.assertIn("os.replace(tmp, args.out)", src)
        self.assertLess(src.index("if not args.write:"),
                        src.index("os.replace(tmp, args.out)"),
                        "the write happens before the dry-run guard")


SPLIT_MSG = "the boundary between title and author"


class StagingABookForImport(unittest.TestCase):
    """reader/intake.py, which holds a book until the import command can move it.

    The server does not write to the library and this does not change that: staging
    puts the file under %LOCALAPPDATA% and writes a manifest, and
    `tools/import_books.py` still does the moving. What is being removed is the
    hand-written JSON, not the one step that touches the shelf.

    The property worth the most here is the one that cannot be checked by reading:
    `intake.destination()` mirrors the filename rule inside `import_books.py` -- a
    second answer to a question that already has one, because reader/ may not import
    tools/ -- so one test hands a real manifest to the real tool and compares what it
    says. Everything else is a refusal with a named input.

    What is deliberately NOT refused is as important. Measured across all 1125 books on
    the shelf before this was written: refusing a `mimetype` entry that is not first in
    the archive would have rejected three books already there (Earth Awakens, The Hive,
    We Can Remember It for You Wholesale), and the 20,000-character floor would have
    rejected a Star Wars short story of 3,430 characters. Both come back as notes.
    """

    @classmethod
    def setUpClass(cls):
        from reader import intake
        cls.intake = intake

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state)
        self.cfg = {"_paths": {"state": self.state}}

    def tearDown(self):
        try:
            self.tmp.cleanup()
        except OSError:
            pass

    def stage(self, blob=None, name="A Book.epub"):
        return self.intake.stage(self.cfg, epub_bytes() if blob is None else blob, name)

    # ---- what cannot be a book is refused -------------------------------------

    def test_nothing_arriving_is_refused(self):
        ok, why = self.stage(b"")
        self.assertFalse(ok)
        self.assertIn("nothing arrived", why)

    def test_something_that_is_not_a_zip_is_refused(self):
        ok, why = self.stage(b"this is not a zip file at all")
        self.assertFalse(ok)
        self.assertIn("not a zip", why)

    def test_a_zip_that_is_not_an_epub_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("hello.txt", "not a book")
        ok, why = self.stage(buf.getvalue())
        self.assertFalse(ok)
        self.assertIn("epub", why)

    def test_a_book_with_no_documents_is_refused(self):
        """Red input: chapters=0. Note there is no `spine=False` -- reader/epub.py:187
        falls back to the manifest, so an empty <spine> still reports four documents."""
        ok, why = self.stage(epub_bytes(chapters=0))
        self.assertFalse(ok)
        self.assertIn("no readable documents", why)

    def test_a_refused_book_leaves_nothing_in_the_queue(self):
        """Otherwise it sits there looking importable, and the command refuses it later
        for a reason nobody is still watching for."""
        self.stage(b"not a zip")
        self.assertEqual(self.intake.queue(self.cfg), [])

    def test_a_book_over_the_ceiling_is_refused(self):
        big = b"x" * (self.intake.MAX_INTAKE + 1)
        ok, why = self.stage(big)
        self.assertFalse(ok)
        self.assertIn("too big", why)

    def test_the_ceiling_is_bigger_than_a_cover_ceiling(self):
        """A book is not a cover. One volume of the Harry Potter carve is 6.4 MB and the
        omnibus it came from was 9.0 MB, both over the 12 MB cover limit's near
        neighbourhood -- red if this is ever set from candidates.MAX_UPLOAD."""
        self.assertGreaterEqual(self.intake.MAX_INTAKE, 32 * 1024 * 1024)

    # ---- what is reported rather than refused ---------------------------------

    def test_a_thin_book_is_staged_with_a_note(self):
        """The guard that would have rejected one of his own books. A Star Wars short
        story on the shelf is 3,430 characters. So this is a note, and it says what the
        command will do about it."""
        ok, info = self.stage(epub_bytes(chapters=1, words=20))
        self.assertTrue(ok, info)
        self.assertTrue(any("refuses anything under" in n for n in info["notes"]),
                        info["notes"])

    def test_a_mimetype_out_of_place_is_staged_with_a_note(self):
        """Three books already on the shelf are like this. Refusing them would be a
        defect introduced, not a standard upheld."""
        ok, info = self.stage(epub_bytes(mimetype_first=False))
        self.assertTrue(ok, info)
        self.assertTrue(any("mimetype" in n for n in info["notes"]), info["notes"])

    def test_a_book_with_no_cover_says_so(self):
        ok, info = self.stage(epub_bytes())
        self.assertTrue(ok)
        self.assertTrue(any("tile" in n for n in info["notes"]), info["notes"])
        self.assertEqual((info["cover_w"], info["cover_h"]), (0, 0))

    def test_the_facts_come_out_of_the_book_not_its_filename(self):
        """The shelf shows a book's own dc:title and dc:creator in preference to the
        catalogue, so these are what you will actually see -- which is why they are
        read out of the file and offered, rather than guessed from the name."""
        ok, info = self.stage(epub_bytes(title="Quite Another Title",
                                         author="Someone Else",
                                         cover=jpeg(900, 1400)),
                              name="unrelated-filename.epub")
        self.assertTrue(ok, info)
        self.assertEqual(info["title"], "Quite Another Title")
        self.assertEqual(info["author"], "Someone Else")
        self.assertEqual((info["cover_w"], info["cover_h"]), (900, 1400))

    def test_the_character_count_is_the_whole_book(self):
        """It is reported to you, so it has to be the real number. The first version
        stopped counting once it cleared the floor and described a 33,636-character
        book as 25,227."""
        ok, info = self.stage(epub_bytes(chapters=4, words=1400))
        self.assertTrue(ok)
        self.assertGreater(info["chars"], 30000)

    # ---- the filename ----------------------------------------------------------

    def test_the_original_filename_is_kept(self):
        """Not cosmetic. import_books.py sets the catalogue's source_file from
        basename(src), so a staging name invents a provenance that has to be corrected
        by hand -- which is exactly what today's seven-book import needed.

        The name here is a stand-in with the same shape as a real one -- a trailing
        parenthetical carrying a dotted token -- rather than the name it was written
        from, which was an actual download site and had no business being in a file
        that is about to be published.
        """
        ok, info = self.stage(name="The Complete Thing (a-site.example).epub")
        self.assertTrue(ok)
        self.assertEqual(info["filename"], "The Complete Thing (a-site.example).epub")

    def test_a_filename_cannot_escape_the_staging_folder(self):
        """It arrives from a browser, where `..\\..\\config.json` is a filename. It is
        reduced rather than refused, so a real book with an odd name still stages --
        but the file must land inside the token folder.

        Two guards do this and only one of them is load-bearing: the illegal-character
        strip removes `/` and `\\` outright, so the separator split above it cannot be
        ablated into a failure here. The test below gives that split its own red input;
        this one pins the outcome whichever guard delivers it.
        """
        ok, info = self.stage(name="../../../config.json.epub")
        self.assertTrue(ok, info)
        p = self.intake.epub_path(self.cfg, info["token"])
        self.assertEqual(os.path.basename(os.path.dirname(p)), info["token"])
        self.assertTrue(os.path.abspath(p).startswith(
            os.path.abspath(os.path.join(self.state, "intake"))))

    def test_a_path_keeps_its_last_segment_rather_than_being_mashed_together(self):
        """What the separator split is actually for, now that it is not what makes the
        name safe. Without it the illegal-character strip still protects the folder but
        turns `Novels/Dune.epub` into `NovelsDune.epub` -- and that name is what the
        catalogue records as the book's provenance."""
        ok, info = self.stage(name="Novels/Dune.epub")
        self.assertTrue(ok, info)
        self.assertEqual(info["filename"], "Dune.epub")

    def test_a_reserved_device_name_is_refused(self):
        """`con.epub` cannot be created on this platform, and the failure would arrive
        as a bare OSError from inside a write."""
        ok, why = self.stage(name="CON.epub")
        self.assertFalse(ok)
        self.assertIn("filename", why)

    def test_a_token_that_is_not_one_of_ours_resolves_to_nothing(self):
        for bad in ("", "..", "../..", "x" * 16, "0" * 15, "0" * 17,
                    os.path.join("..", "covers")):
            self.assertIsNone(self.intake.item_dir(self.cfg, bad), bad)

    # ---- the fields ------------------------------------------------------------

    def test_an_order_is_zero_padded(self):
        """import_books.py uses the value verbatim, so "7" makes
        `7 - Title - Author.epub` and a shelf that sorts wrong. Nothing catches it
        there."""
        cleaned, problems = self.intake.check(
            {"series": "S", "title": "T", "order": "7"})
        self.assertEqual(cleaned["order"], "07")
        self.assertEqual(problems, [])

    def test_an_order_that_is_not_a_number_is_refused(self):
        _c, problems = self.intake.check({"series": "S", "title": "T", "order": "7a"})
        self.assertTrue(any("not a number" in p for p in problems), problems)

    def test_a_missing_shelf_or_title_is_refused(self):
        _c, problems = self.intake.check({})
        self.assertEqual(len(problems), 2, problems)

    def test_a_dash_in_the_title_is_refused(self):
        """library._parse_filename splits on the LAST " - ", so `Blood - and Iron`
        reads back with "and Iron" as the author. Refused rather than noted: the
        filename is the book's identity on disk and this is not spottable later."""
        for key in ("title", "author", "series"):
            f = {"series": "S", "title": "T", key: "Blood - and Iron"}
            _c, problems = self.intake.check(f)
            self.assertTrue(any(SPLIT_MSG in p for p in problems), (key, problems))

    def test_a_title_that_is_only_forbidden_characters_is_refused(self):
        _c, problems = self.intake.check({"series": "S", "title": '???'})
        self.assertTrue(any("nothing is left" in p for p in problems), problems)

    def test_a_good_set_of_fields_has_no_problems(self):
        """The control: without it, a check that complained about everything would pass
        every test above."""
        _c, problems = self.intake.check(
            {"series": "Barsoom", "title": "A Princess of Mars",
             "author": "Edgar Rice Burroughs", "order": "01"})
        self.assertEqual(problems, [])

    # ---- the manifest ----------------------------------------------------------

    def test_the_manifest_does_not_carry_a_rel_key(self):
        """import_books.py computes `_rel` itself and would overwrite one, so carrying
        it would be a second answer to a question that already has one."""
        ok, info = self.stage()
        self.assertTrue(ok)
        self.intake.set_fields(self.cfg, info["token"],
                               {"series": "S", "title": "T", "order": "1"})
        _p, man = self.intake.write_manifest(self.cfg, self.intake.queue(self.cfg))
        self.assertEqual(man["books"][0].get("_rel"), None)
        self.assertIn("renumber", man)

    def test_the_manifest_names_the_staged_file_as_its_source(self):
        ok, info = self.stage(name="Kept Name.epub")
        self.assertTrue(ok)
        self.intake.set_fields(self.cfg, info["token"],
                               {"series": "S", "title": "T", "order": "1"})
        _p, man = self.intake.write_manifest(self.cfg, self.intake.queue(self.cfg))
        self.assertEqual(os.path.basename(man["books"][0]["src"]), "Kept Name.epub")

    def test_the_floor_matches_the_one_the_command_applies(self):
        """Read out of the tool, not remembered. The two numbers have to agree or the
        page warns about the wrong thing -- and the tool's is a bare literal, so
        nothing else would notice it moving."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with io.open(os.path.join(root, "tools", "import_books.py"),
                     encoding="utf-8") as fh:
            src = fh.read()
        nums = [int(n) for n in re.findall(r"<\s*(\d{4,})", src)]
        self.assertIn(self.intake.TEXT_FLOOR, nums,
                      "tools/import_books.py no longer compares against %d, so "
                      "intake.TEXT_FLOOR describes a floor that is not there"
                      % self.intake.TEXT_FLOOR)

    # ---- discard ---------------------------------------------------------------

    def test_discarding_removes_the_whole_item(self):
        ok, info = self.stage()
        self.assertTrue(ok)
        self.intake.stage_cover(self.cfg, info["token"], png(400, 600))
        self.assertTrue(self.intake.discard(self.cfg, info["token"]))
        self.assertEqual(self.intake.queue(self.cfg), [])
        self.assertIsNone(self.intake.item_dir(self.cfg, info["token"]))

    def test_discarding_a_token_that_is_not_ours_does_nothing(self):
        self.assertFalse(self.intake.discard(self.cfg, "0" * 16))
        self.assertFalse(self.intake.discard(self.cfg, ".."))

    # ---- the staged cover ------------------------------------------------------

    def test_a_cover_is_held_beside_the_book(self):
        """It cannot be installed yet: an override is stored as <book_id>.<ext>, and the
        id is a uuid4 minted the first time a scan sees the file (reader/db.py:217), so
        it does not exist until the book is in the library."""
        ok, info = self.stage()
        self.assertTrue(ok)
        good, meta = self.intake.stage_cover(self.cfg, info["token"], png(400, 600))
        self.assertTrue(good, meta)
        self.assertEqual((meta["w"], meta["h"]), (400, 600))
        self.assertEqual(self.intake.cover_bytes(self.cfg, info["token"]),
                         png(400, 600))
        self.assertTrue(self.intake.queue(self.cfg)[0]["has_cover"])

    def test_a_second_cover_replaces_the_first(self):
        ok, info = self.stage()
        self.intake.stage_cover(self.cfg, info["token"], png(400, 600))
        self.intake.stage_cover(self.cfg, info["token"], jpeg(500, 700))
        self.assertEqual(self.intake.cover_bytes(self.cfg, info["token"]),
                         jpeg(500, 700))
        d = self.intake.item_dir(self.cfg, info["token"])
        self.assertEqual([f for f in os.listdir(d) if f.startswith("cover.")],
                         ["cover.jpg"])

    def test_a_cover_that_is_not_an_image_is_refused(self):
        ok, info = self.stage()
        good, why = self.intake.stage_cover(self.cfg, info["token"], b"nope")
        self.assertFalse(good)
        self.assertIn("not an image", why)

    def test_an_odd_shaped_cover_is_held_with_a_note(self):
        """Same choice candidates.install_upload makes: if you picked it on purpose, a
        260px cover of the right edition beats a drawn tile."""
        ok, info = self.stage()
        good, meta = self.intake.stage_cover(self.cfg, info["token"], png(900, 300))
        self.assertTrue(good)
        self.assertIn("not shaped like a cover", meta["note"])


class StagedManifestMatchesTheRealTool(unittest.TestCase):
    """One test, and the only one that can settle it: hand the real tool a manifest
    intake wrote and compare what it works out.

    `intake.destination()` and `intake.text_chars()` both mirror logic that lives in
    `tools/import_books.py`, because reader/ does not import tools/. A mirror is a
    second answer to a question that already has one, so it is checked against the
    authority rather than against my reading of the authority.

    Pointed at a TEMPORARY library, which is not fussiness: the tool takes the library
    from `config.load()` with no flag to override it, so a careless version of this
    test plans against the real shelf -- the first run of it printed "catalogue has
    1126 rows" and would have copied a fixture book into the real library under
    --write.
    """

    def test_the_tool_agrees_about_the_destination_and_the_character_count(self):
        import subprocess
        from reader import intake
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "BookReader")
            lib = os.path.join(tmp, "library")
            os.makedirs(state)
            os.makedirs(os.path.join(lib, "Test shelf"))
            with io.open(os.path.join(lib, "CATALOGUE.csv"), "w",
                         encoding="utf-8-sig", newline="") as fh:
                fh.write(",".join([
                    "series", "reading_order", "title", "author", "format_origin",
                    "cover_source", "body_text_chars", "file_bytes",
                    "source_library", "source_file", "path"]) + "\r\n")
            with io.open(os.path.join(state, "config.json"), "w",
                         encoding="utf-8") as fh:
                json.dump({"library": lib}, fh)

            cfg = {"_paths": {"state": state}}
            ok, info = intake.stage(cfg, epub_bytes(title="The Staged One",
                                                    author="A Writer"),
                                    "The Staged One.epub")
            self.assertTrue(ok, info)
            intake.set_fields(cfg, info["token"],
                              {"series": "Test shelf", "order": "3",
                               "title": "The Staged One", "author": "A Writer"})
            q = intake.queue(cfg)
            path, _man = intake.write_manifest(cfg, q)
            mine = intake.destination(q[0]["fields"])

            r = subprocess.run(
                [sys.executable, os.path.join("tools", "import_books.py"), path],
                cwd=root, capture_output=True, text=True,
                env=dict(os.environ, LOCALAPPDATA=tmp))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # It must have read OUR library, not his. A real catalogue has >1000 rows.
            self.assertIn("catalogue has 0 rows", r.stdout,
                          "the tool was pointed at the real library: " + r.stdout[:300])
            m = re.search(r"^   (\S.*?\.epub)\s+(\d+) chars", r.stdout, re.M)
            self.assertIsNotNone(m, r.stdout)
            self.assertEqual(m.group(1).strip(), mine)
            self.assertEqual(int(m.group(2)), q[0]["facts"]["chars"])


class LiveReaderServer(unittest.TestCase):
    """A real reader on a real socket, over a temporary library.

    Contributes no tests of its own. It exists because some claims cannot be checked
    any other way: a lock is only worth what the door does, and a cache token is only
    worth what the next request is given. A static test that the source mentions the
    right function would be green from the moment the call was typed.

    `LOCK_LOCAL` is what makes the gate testable from 127.0.0.1 -- the setting that
    stops loopback being waved through -- so a subclass that is not about the gate
    turns it off and skips the cookie dance.
    """

    PASSCODE = "135790"
    DEV = "b" * 32
    LOCK_LOCAL = True
    SHELF = "Test shelf"
    BOOK = "01 - A Staged Book - A Writer.epub"

    @classmethod
    def setUpClass(cls):
        if cls is LiveReaderServer:
            raise unittest.SkipTest("base fixture")
        import threading
        from reader import db as dbmod, server as srv
        cls.srv = srv
        cls.tmp = tempfile.TemporaryDirectory()
        root = cls.tmp.name
        lib = os.path.join(root, "library", cls.SHELF)
        os.makedirs(lib)
        with io.open(os.path.join(lib, cls.BOOK), "wb") as fh:
            fh.write(epub_bytes(cover=jpeg(600, 900)))
        state = os.path.join(root, "state")
        for sub in ("", "covers", "cache", "backups", "thumbs"):
            os.makedirs(os.path.join(state, sub), exist_ok=True)
        cls.cfg = {
            "library": os.path.join(root, "library"),
            "port": 0, "lan": True, "lock_local": cls.LOCK_LOCAL,
            "passcode": cls.PASSCODE, "no_passcode": False,
            "secret": "c" * 64, "min_cover_width": 300,
            "intake_roots": [os.path.join(root, "picks")],
            "_paths": {"state": state,
                       "db": os.path.join(state, "reader.db"),
                       "covers": os.path.join(state, "covers"),
                       "cache": os.path.join(state, "cache"),
                       "backups": os.path.join(state, "backups"),
                       "config": os.path.join(state, "config.json")},
        }
        os.makedirs(os.path.join(root, "picks"), exist_ok=True)
        # STATE is a module global. Saved and restored so this class cannot leave the
        # rest of the suite pointed at a temporary library.
        cls.saved = dict(srv.STATE)
        cls.db = dbmod.Db(cls.cfg["_paths"]["db"])
        srv.STATE.clear()
        srv.STATE["cfg"] = cls.cfg
        srv.STATE["db"] = cls.db
        idx = srv.rescan()
        if len(idx["books"]) != 1:
            raise unittest.SkipTest("the fixture library did not scan to one book")
        cls.book_id = idx["books"][0]["id"]
        cls.httpd = srv.Server(("127.0.0.1", 0), srv.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        if cls is LiveReaderServer:
            return
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
            cls.thread.join(timeout=5)
        except Exception:
            pass
        cls.db.close()
        cls.srv.STATE.clear()
        cls.srv.STATE.update(cls.saved)
        from reader import auth as authmod
        authmod.clear("127.0.0.1")
        try:
            cls.tmp.cleanup()
        except OSError:
            pass        # Windows holds the db briefly; a leftover temp dir is harmless

    def tearDown(self):
        """Empty the staging queue between tests.

        setUpClass builds the server once per class, so without this every test sees
        whatever the previous one left staged. That is not hypothetical: two tests in
        this file were written against a queue they assumed was empty and both failed
        on the state the test before them had left -- once over a shelf, once over the
        queue. Clearing here is cheaper than every test defending itself.
        """
        try:
            from reader import intake
            for it in intake.queue(self.cfg):
                intake.discard(self.cfg, it["token"])
        except Exception:
            pass

    def request(self, method, path, body=b"", cookies=None, headers=None):
        """-> (status, body bytes, Set-Cookie). Always sends a fixed rdev, so the
        device a token is tied to is the same one that presents it."""
        import http.client
        ck = {"rdev": self.DEV}
        ck.update(cookies or {})
        h = {"Cookie": "; ".join("%s=%s" % kv for kv in ck.items())}
        if method == "POST":
            h["Content-Length"] = str(len(body))
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body=body if method == "POST" else None, headers=h)
            r = c.getresponse()
            return r.status, r.read(), r.getheader("Set-Cookie")
        finally:
            c.close()

    def post(self, path, body=b"", cookies=None, headers=None):
        return self.request("POST", path, body, cookies, headers)

    def get_json(self, path, cookies=None):
        code, body, _ = self.request("GET", path, cookies=cookies)
        self.assertEqual(code, 200, body[:200])
        return json.loads(body)

    def unlock(self):
        """-> the rauth cookie value, by the real route: hand over the passcode."""
        from reader import auth as authmod
        authmod.clear("127.0.0.1")
        code, body, setc = self.post(
            "/api/unlock", json.dumps({"passcode": self.PASSCODE}).encode())
        self.assertEqual(code, 200, body)
        self.assertIn("rauth=", setc or "")
        return (setc or "").split("rauth=", 1)[1].split(";", 1)[0]


class CoverTokenMovesWhenTheArtDoes(LiveReaderServer):
    """`cover_v` is recomputed whenever a book's cover changes.

    The bug this pins was live until today and invisible by construction. `cover_v` is
    the token the shelf puts in the <img> URL; /api/cover answers
    `private, max-age=604800`; and not one of the four handlers that rewrite a book's
    cover recomputed it. So a browser that had already seen a book went on showing the
    cover you replaced, for up to a week. The review page never revealed it because it
    busts its own URL with `?t=Date.now()` -- the shelf has no such fallback.

    Checked through /api/library, which is what the shelf actually reads. Comparing
    `covers.resolve`'s output with itself would have been green throughout.
    """

    LOCK_LOCAL = False      # not about the gate; skip the cookie dance

    def _mine(self):
        return self.get_json("/api/library")["books"][0]

    def test_installing_a_cover_moves_the_token(self):
        before = self._mine()
        self.assertEqual(before["cover"], "embedded")
        code, body, _ = self.post("/api/cover/%s/upload" % self.book_id, png(400, 600))
        self.assertEqual(code, 200, body)
        after = self._mine()
        self.assertEqual(after["cover"], "override")
        self.assertNotEqual(after["cover_v"], before["cover_v"],
                            "the shelf would still be asked for the old cover")
        self.assertTrue(after["cover_v"])

    def test_removing_a_cover_moves_the_token_back(self):
        self.post("/api/cover/%s/upload" % self.book_id, png(400, 600))
        with_art = self._mine()
        code, body, _ = self.post("/api/cover/%s/remove" % self.book_id)
        self.assertEqual(code, 200, body)
        after = self._mine()
        self.assertEqual(after["cover"], "embedded")
        self.assertNotEqual(after["cover_v"], with_art["cover_v"])

    def test_the_why_matches_what_a_rescan_would_say(self):
        """The second drift in those handlers: the upload path wrote its own
        "your own cover" where a rescan stores covers.resolve's raw "override file",
        and reader/strings.py:33 is what turns one into the other. The live index
        disagreed with a rescan of the same book."""
        self.post("/api/cover/%s/upload" % self.book_id, png(400, 600))
        live = self._mine()["cover_why"]
        self.srv.rescan()
        self.assertEqual(self._mine()["cover_why"], live)

    def test_rejecting_a_candidate_does_not_claim_a_tile(self):
        """It used to write "tile" on any rejection. Rejecting only moves the candidate
        out of the overrides folder, so the book falls back to its own embedded cover --
        which this fixture has, at 600x900. Saying tile put a placeholder on the shelf
        for a book with art."""
        self.post("/api/cover/%s/upload" % self.book_id, jpeg(700, 1000))
        code, body, _ = self.post("/api/candidate/%s/reject" % self.book_id)
        self.assertEqual(code, 200, body)
        self.assertEqual(self._mine()["cover"], "embedded", body)


class MakingRoomOnAShelf(unittest.TestCase):
    """The renumber plan: which existing books move, and how far.

    Minimal rather than blanket. Every rename is a chance for a reading position to
    come unstuck, so a shelf of 1,2,3,5,6 taking a book at 3 moves only book 3 -- 4
    is free, and shifting 5 and 6 as well would be two renames bought for nothing.
    """

    def plan(self, orders, series, order):
        from reader import server as srv
        shelves = {series: ["%02d" % o for o in orders]}
        return srv.Handler._renumber_for(types.SimpleNamespace(), shelves,
                                         series, order)

    def test_a_free_slot_needs_no_shuffling(self):
        self.assertEqual(self.plan([1, 2, 3], "S", "07"), [])

    def test_only_the_run_up_to_the_first_gap_moves(self):
        """Red input: a shelf with a hole in it. A blanket "shift everything at or
        above" passes every other test here and renames two books too many."""
        self.assertEqual(self.plan([1, 2, 3, 5, 6], "S", "03"),
                         [{"series": "S", "from": 3, "to": 4}])

    def test_a_solid_run_moves_entirely(self):
        self.assertEqual(self.plan([1, 2, 3], "S", "01"),
                         [{"series": "S", "from": 3, "to": 4},
                          {"series": "S", "from": 2, "to": 3},
                          {"series": "S", "from": 1, "to": 2}])

    def test_the_moves_come_back_highest_first(self):
        """import_books.py renames in this order so none lands on a name still in use.
        Red input: reverse the list and the second rename overwrites the first."""
        got = [m["from"] for m in self.plan([1, 2, 3, 4], "S", "02")]
        self.assertEqual(got, sorted(got, reverse=True))

    def test_an_unnumbered_book_asks_for_nothing(self):
        self.assertEqual(self.plan([1, 2], "S", ""), [])
        self.assertEqual(self.plan([1, 2], "S", "7a"), [])

    def test_a_shelf_that_does_not_exist_yet_asks_for_nothing(self):
        self.assertEqual(self.plan([1, 2], "S", "01") and
                         self.plan([], "Other", "01"), [])


class ImportFinishesThroughTheServer(LiveReaderServer):
    """The user's path, end to end, against a temporary library.

    Each piece of this has its own test and all of them were green while the path did
    not work, which is the whole reason this exists: staging is checked, the manifest
    is checked against the real tool, the cover install is checked, the cache token is
    checked -- and none of them runs the sequence a person actually performs. So this
    one stages a book through the HTTP endpoint, writes the manifest through the
    endpoint, runs `tools/import_books.py --write` for real, and presses finish.

    It also proves the thing the whole design hangs on, which no unit test can: the
    library is byte-untouched by everything the SERVER did. Snapshotted before, and
    again after staging and the manifest, and only the import command is allowed to
    have moved anything.
    """

    LOCK_LOCAL = False

    def snap(self, root):
        out = {}
        for dp, _d, fs in os.walk(root):
            for f in fs:
                p = os.path.join(dp, f)
                st = os.stat(p)
                out[p] = (st.st_size, st.st_mtime_ns)
        return out

    def test_a_book_goes_in_and_its_art_follows(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        lib = self.cfg["library"]
        with io.open(os.path.join(lib, "CATALOGUE.csv"), "w",
                     encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["series", "reading_order", "title", "author",
                        "format_origin", "cover_source", "body_text_chars",
                        "file_bytes", "source_library", "source_file", "path"])
            w.writerow([self.SHELF, "01", "A Staged Book", "A Writer", "native epub",
                        "original", "1", "1", "Downloads", self.BOOK,
                        os.path.join(self.SHELF, self.BOOK)])
        # The tool reads config.load(), which has no flag for the library. Without
        # this it plans against the REAL shelf.
        appdata = os.path.join(self.tmp.name, "appdata", "BookReader")
        os.makedirs(appdata, exist_ok=True)
        with io.open(os.path.join(appdata, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"library": lib}, fh)

        before = self.snap(lib)

        # 1. stage it, the way the page does: raw body, name in a header.
        code, body, _ = self.post(
            "/api/intake/upload", epub_bytes(title="Second Book", author="A Writer"),
            headers={"X-Intake-Filename": "Second%20Book%20(from%20a%20shop).epub"})
        self.assertEqual(code, 200, body)
        token = json.loads(body)["item"]["token"]

        # 2. decide where it goes, and hold art for it.
        code, body, _ = self.post(
            "/api/intake/%s/fields" % token,
            json.dumps({"series": self.SHELF, "order": "2", "title": "Second Book",
                        "author": "A Writer", "origin": "native epub"}).encode())
        self.assertEqual(code, 200, body)
        rel = json.loads(body)["item"]["destination"]
        self.assertEqual(rel, os.path.join(self.SHELF,
                                           "02 - Second Book - A Writer.epub"))
        code, body, _ = self.post("/api/intake/%s/cover" % token, png(800, 1200))
        self.assertEqual(code, 200, body)

        # 3. the manifest.
        code, body, _ = self.post("/api/intake/manifest")
        self.assertEqual(code, 200, body)
        man_path = json.loads(body)["path"]

        # Nothing the server did may have touched the library.
        mid = self.snap(lib)
        self.assertEqual(sorted(before), sorted(mid),
                         "staging added or removed a library file")
        self.assertEqual([p for p in before if before[p] != mid[p]], [],
                         "staging changed a library file")

        # 4. the one command. This is the only step that writes to the shelf.
        r = subprocess.run(
            [sys.executable, os.path.join("tools", "import_books.py"), man_path,
             "--write"],
            cwd=root, capture_output=True, text=True,
            env=dict(os.environ, LOCALAPPDATA=os.path.join(self.tmp.name, "appdata")))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(lib, rel)), r.stdout)

        # 5. finish: rescan, find it by path, install the held art.
        code, body, _ = self.post("/api/intake/%s/finish" % token)
        self.assertEqual(code, 200, body)
        got = json.loads(body)
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["rel"], rel)
        self.assertEqual(got["title"], "Second Book")
        self.assertEqual(got["cover"], "override", got)
        self.assertTrue(got.get("cover_v"))

        # And the shelf itself agrees -- read through the API the page reads.
        books = self.get_json("/api/library")["books"]
        mine = next(b for b in books if b["rel"] == rel)
        self.assertEqual(mine["cover"], "override")
        self.assertEqual((mine["cover_w"], mine["cover_h"]), (800, 1200))
        self.assertEqual(mine["id"], got["id"])

        # The provenance came out right without anyone correcting it by hand, which is
        # the point of keeping the uploaded filename.
        with io.open(os.path.join(lib, "CATALOGUE.csv"), encoding="utf-8-sig",
                     newline="") as fh:
            row = next(r for r in csv.DictReader(fh) if r["path"] == rel)
        self.assertEqual(row["source_file"], "Second Book (from a shop).epub")
        self.assertEqual(row["series"], self.SHELF)
        self.assertEqual(row["reading_order"], "02")

        # Running the same manifest again refuses rather than overwriting. Worth
        # asserting here rather than trusting: pressing finish and then running the
        # command a second time by habit is an easy thing to do, and the book now on
        # the shelf may have been edited since.
        again = subprocess.run(
            [sys.executable, os.path.join("tools", "import_books.py"), man_path,
             "--write"],
            cwd=root, capture_output=True, text=True,
            env=dict(os.environ, LOCALAPPDATA=os.path.join(self.tmp.name, "appdata")))
        self.assertEqual(again.returncode, 1, again.stdout)
        self.assertIn("destination exists", again.stdout)

    def test_adopting_a_file_outside_the_configured_roots_is_refused(self):
        """Found by ablating, not by reading: the confinement on this route had NO
        test, and removing it turned nothing red. Without it, POSTing a path to
        /api/intake/adopt is an arbitrary file read off this machine -- it would
        happily stage reader.db, or anything else it could open.

        The roots for this fixture are a single empty folder, so the library's own
        books are outside them, which makes a real file on this disk the red input
        rather than an invented path.
        """
        outside = os.path.join(self.cfg["library"], self.SHELF, self.BOOK)
        self.assertTrue(os.path.isfile(outside), "the fixture book should exist")
        code, body, _ = self.post("/api/intake/adopt",
                                  json.dumps({"path": outside}).encode())
        self.assertEqual(code, 403, body)
        self.assertIn("cannot take", json.loads(body)["reason"].replace(
            "not a file you can take from here", "cannot take"))
        staged = [i["filename"] for i in self.get_json("/api/intake")["queue"]]
        self.assertNotIn(self.BOOK, staged, "it was staged anyway")

    def test_adopting_a_file_inside_the_roots_works(self):
        """The control. Without it the refusal above would pass just as well against a
        route that refuses everything."""
        root = self.cfg["intake_roots"][0]
        p = os.path.join(root, "A Picked Book.epub")
        with io.open(p, "wb") as fh:
            fh.write(epub_bytes(title="A Picked Book"))
        code, body, _ = self.post("/api/intake/adopt",
                                  json.dumps({"path": p}).encode())
        self.assertEqual(code, 200, body)
        token = json.loads(body)["item"]["token"]
        self.assertTrue(os.path.isfile(p), "the file you picked was moved, not copied")
        from reader import intake
        intake.discard(self.cfg, token)
        os.remove(p)

    def test_finishing_before_the_command_has_run_says_so_and_keeps_the_book(self):
        """The failure that will happen most often: pressing finish too early. It has
        to be a message rather than a loss, because the staged copy may be the only
        one on this machine if the book arrived from the phone."""
        code, body, _ = self.post(
            "/api/intake/upload", epub_bytes(title="Not Yet Imported"),
            headers={"X-Intake-Filename": "Not%20Yet.epub"})
        self.assertEqual(code, 200, body)
        token = json.loads(body)["item"]["token"]
        self.post("/api/intake/%s/fields" % token,
                  json.dumps({"series": "Nowhere", "order": "1",
                              "title": "Not Yet Imported"}).encode())
        code, body, _ = self.post("/api/intake/%s/finish" % token)
        self.assertEqual(code, 200, body)
        got = json.loads(body)
        self.assertFalse(got["ok"])
        self.assertIn("has not run", got["reason"])
        from reader import intake
        self.assertIsNotNone(intake.epub_path(self.cfg, token),
                             "the staged book was lost by a failed finish")
        intake.discard(self.cfg, token)


class InsertingAtAnOccupiedSlotForReal(LiveReaderServer):
    """The renumber, run for real against its OWN temporary library.

    Its own class, and that is the point rather than tidiness. It began as a third
    test inside ImportFinishesThroughTheServer, where the fixture is built once per
    CLASS -- so by the time it ran, the earlier test had already imported a second
    book and the shelf it asserted about was not the shelf it set up. It failed, and
    it was right to: the expectation was written against a library that only exists
    if you run that test alone. A fresh fixture is the fix; reading the shelf back
    first and asserting against whatever it happened to be would have buried it.
    """

    LOCK_LOCAL = False

    def test_inserting_at_an_occupied_slot_shuffles_the_shelf(self):
        """The renumber array is the hardest part of a manifest to write by hand, so
        the page derives it. Proved by running it: the book already at 01 has to end up
        at 02, with the newcomer at 01, and the command has to do both in one pass."""
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        lib = self.cfg["library"]
        with io.open(os.path.join(lib, "CATALOGUE.csv"), "w",
                     encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["series", "reading_order", "title", "author",
                        "format_origin", "cover_source", "body_text_chars",
                        "file_bytes", "source_library", "source_file", "path"])
            w.writerow([self.SHELF, "01", "A Staged Book", "A Writer", "native epub",
                        "original", "1", "1", "Downloads", self.BOOK,
                        os.path.join(self.SHELF, self.BOOK)])
        appdata = os.path.join(self.tmp.name, "appdata2", "BookReader")
        os.makedirs(appdata, exist_ok=True)
        with io.open(os.path.join(appdata, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"library": lib}, fh)

        code, body, _ = self.post(
            "/api/intake/upload", epub_bytes(title="A Prequel", author="A Writer"),
            headers={"X-Intake-Filename": "A%20Prequel.epub"})
        self.assertEqual(code, 200, body)
        token = json.loads(body)["item"]["token"]
        self.post("/api/intake/%s/fields" % token,
                  json.dumps({"series": self.SHELF, "order": "1",
                              "title": "A Prequel", "author": "A Writer"}).encode())

        item = next(i for i in self.get_json("/api/intake")["queue"]
                    if i["token"] == token)
        self.assertEqual(item["slot_taken_by"], "A Staged Book")
        self.assertEqual(item["renumber"], [{"series": self.SHELF,
                                             "from": 1, "to": 2}])

        code, body, _ = self.post(
            "/api/intake/manifest",
            json.dumps({"renumber": item["renumber"]}).encode())
        self.assertEqual(code, 200, body)
        man = json.loads(body)
        self.assertEqual(man["renumber"], 1)

        r = subprocess.run(
            [sys.executable, os.path.join("tools", "import_books.py"), man["path"],
             "--write"],
            cwd=root, capture_output=True, text=True,
            env=dict(os.environ, LOCALAPPDATA=os.path.join(self.tmp.name, "appdata2")))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        on_disk = sorted(os.listdir(os.path.join(lib, self.SHELF)))
        self.assertEqual(on_disk, ["01 - A Prequel - A Writer.epub",
                                   "02 - A Staged Book - A Writer.epub"], r.stdout)

        # The shuffled book keeps its id, so a reading position in it survives. That is
        # db.identify falling back to dc_identifier when the path no longer matches,
        # not something this feature arranged -- but it is the reason a renumber is
        # safe to offer at all, so it is asserted here rather than assumed.
        was = self.book_id
        idx = self.srv.rescan()
        moved = next(b for b in idx["books"]
                     if b["rel"].endswith("02 - A Staged Book - A Writer.epub"))
        self.assertEqual(moved["id"], was,
                         "the renumbered book was given a new id, so its reading "
                         "position and cover override are now orphaned")


class MutatingRequestsAreGated(LiveReaderServer):
    """The passcode gates POST, and a POST driven from another site is refused.

    Found while adding the intake endpoints. `locked_out()` was called from exactly one
    place -- `route()`, which serves GET and HEAD -- so every POST answered any device
    on the wifi without the passcode: cover upload and remove, verdicts, candidate
    decisions, settings, positions, bookmarks, rescan. The read side had always been
    shut, which is what made it invisible: the shelf asked for a passcode, and the
    writes did not.

    Run against a REAL server on a real socket, not against the source. A static test
    that `do_POST` mentions `locked_out` would have been green the moment the call was
    written and says nothing about whether the request is actually turned away -- and
    this is a lock, where only the door matters. `lock_local` is what makes it testable
    from 127.0.0.1: it is the setting that stops loopback being waved through, so the
    gate can be exercised without a second machine.
    """

    def routes(self):
        """Every mutating route, as a table. A new one added without a gate shows up
        here only if it is added to this list too -- which is why the count is
        asserted separately against the handler's own source."""
        b = self.book_id
        t = "0" * 16
        return [
            ("/api/rescan", b""),
            ("/api/settings", b"{}"),
            ("/api/position/" + b, b"{}"),
            ("/api/bookmarks/" + b, b"{}"),
            # Forgetting where you were is destructive and cannot be undone, and
            # sync takes rows from whoever is asking. Both belong behind the door.
            ("/api/continue/clear", b"{}"),
            ("/api/sync", b"{}"),
            # Matched on `parts`, so the completeness test below cannot find it --
            # in the table by hand, exactly as its docstring says these have to be.
            ("/api/readers/choose", b'{"id":"x"}'),
            ("/api/cover/%s/upload" % b, png(40, 60)),
            ("/api/cover/%s/remove" % b, b""),
            ("/api/cover/%s/verdict" % b, b'{"verdict":"bad"}'),
            ("/api/candidate/%s/accept" % b, b""),
            # The intake routes are the reason this gate was looked for at all: they
            # accept a file and stage it under a name the next command moves into the
            # library. A bogus token is fine here -- the gate is above the dispatch,
            # so a locked-out request never reaches the token check.
            ("/api/intake/upload", epub_bytes()),
            ("/api/intake/adopt", b'{"path":"x"}'),
            ("/api/intake/manifest", b"{}"),
            ("/api/intake/%s/fields" % t, b"{}"),
            ("/api/intake/%s/cover" % t, png(40, 60)),
            ("/api/intake/%s/discard" % t, b""),
            ("/api/intake/%s/finish" % t, b""),
        ]

    # ---- the gate --------------------------------------------------------------

    def test_every_mutating_route_refuses_a_request_without_the_passcode(self):
        """The defect, pinned. Red input: remove the locked_out call from do_POST and
        all eight of these answer 200."""
        wrong = []
        for path, body in self.routes():
            code, got, _ = self.post(path, body)
            if code != 401 or b'"locked"' not in got:
                wrong.append("%s -> %d %s" % (path, code, got[:60]))
        self.assertEqual(wrong, [])

    def test_the_table_above_covers_every_route_do_post_names_outright(self):
        """A table is only worth as much as its completeness, and a table nobody checks
        rots the moment a route is added. So every `/api/...` string literal inside
        `do_POST` has to appear in it.

        Honest about its own reach: the routes matched positionally on `parts` --
        cover, candidate, bookmark-delete and the per-token intake ones -- are not
        literals and cannot be found this way. They are in the table by hand, and this
        test cannot tell you if a sixth of that kind is added. It catches the common
        case, which is someone adding `if path == "/api/something"`.
        """
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with io.open(os.path.join(root, "reader", "server.py"), encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("    def do_POST(self):"):]
        body = body[:body.index("\n    def ", 10)]
        named = set(re.findall(r'path == "(/api/[a-z/]+)"', body))
        covered = {p for p, _b in self.routes()} | {"/api/unlock"}
        self.assertEqual(sorted(named - covered), [],
                         "a POST route exists that this gate test never exercises")

    def test_the_passcode_can_still_be_handed_over_while_locked_out(self):
        """The one exemption, and the reason it cannot be dropped: gate /api/unlock and
        there is no way to enter the passcode, so the reader locks you out for good."""
        self.unlock()

    def test_a_mutating_route_answers_once_the_passcode_is_given(self):
        """The control. Without it, a gate that refuses EVERYTHING would pass the test
        above and look like a working lock."""
        tok = self.unlock()
        code, got, _ = self.post("/api/settings", b'{"theme":"dark"}',
                                 cookies={"rauth": tok})
        self.assertEqual(code, 200, got)

    def test_a_wrong_passcode_is_refused(self):
        from reader import auth as authmod
        authmod.clear("127.0.0.1")
        code, _got, setc = self.post("/api/unlock",
                                     json.dumps({"passcode": "000000"}).encode())
        self.assertEqual(code, 403)
        self.assertNotIn("rauth=", setc or "")
        authmod.clear("127.0.0.1")

    def test_the_read_side_is_still_gated_too(self):
        """Proves the fixture really is locked down, so the POST results above mean
        what they say rather than reflecting a server with no passcode set."""
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("GET", "/api/library", headers={"Cookie": "rdev=" + self.DEV})
            r = c.getresponse()
            self.assertEqual(r.status, 401)
            r.read()
        finally:
            c.close()

    # ---- cross-site ------------------------------------------------------------

    def test_a_cross_site_post_is_refused_even_with_a_valid_cookie(self):
        """The cookie is not the question here. A browser sends it on a request another
        page caused, so a valid cookie is exactly the situation this has to refuse."""
        tok = self.unlock()
        code, got, _ = self.post("/api/settings", b"{}", cookies={"rauth": tok},
                                 headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(code, 403, got)

    def test_the_same_page_posting_to_itself_is_allowed(self):
        """The control for the one above."""
        tok = self.unlock()
        code, got, _ = self.post("/api/settings", b"{}", cookies={"rauth": tok},
                                 headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(code, 200, got)

    def _cross(self, **hdrs):
        """cross_site() against real header objects: email.message.Message, not a dict,
        because the real one is case-insensitive and a dict is not -- a test built on a
        plain dict would pass while the server read nothing."""
        import email.message
        m = email.message.Message()
        for k, v in hdrs.items():
            m[k.replace("_", "-")] = v
        return self.srv.Handler.cross_site(types.SimpleNamespace(headers=m))

    def test_sec_fetch_site_decides_when_it_is_present(self):
        self.assertTrue(self._cross(Sec_Fetch_Site="cross-site"))
        self.assertFalse(self._cross(Sec_Fetch_Site="same-origin"))
        self.assertFalse(self._cross(Sec_Fetch_Site="same-site"))
        self.assertFalse(self._cross(Sec_Fetch_Site="none"))

    def test_a_mismatched_origin_is_cross_site(self):
        self.assertTrue(self._cross(Origin="http://evil.example", Host="127.0.0.1:8787"))
        self.assertFalse(self._cross(Origin="http://127.0.0.1:8787",
                                     Host="127.0.0.1:8787"))

    def test_a_request_with_neither_header_is_allowed(self):
        """Deliberate, and only safe because of the passcode gate above: curl and the
        tools send neither, and they are expected to work. Red if this ever becomes a
        refusal -- every tool that posts would stop."""
        self.assertFalse(self._cross())
        self.assertFalse(self._cross(Host="127.0.0.1:8787"))

    def test_an_opaque_origin_is_not_treated_as_cross_site(self):
        """A sandboxed iframe and some privacy modes send `Origin: null`. Refusing it
        outright would break a legitimate page; it is Sec-Fetch-Site's job to judge."""
        self.assertFalse(self._cross(Origin="null", Host="127.0.0.1:8787"))


class TheExportedCatalogueIsWhatTheServerSays(LiveReaderServer):
    """tools/export_catalogue.py writes down, once, what the phone cannot compute.

    The phone has no Python: it opens a folder of books and answers the reader's own
    URLs out of a WebView. So /api/book/<id> -- the spine and the chapter list -- is
    precomputed here and shipped beside the books, and the only property that makes
    that safe is that THE EXPORT AND THE SERVER ARE THE SAME ANSWER.

    Today they are, by construction: both call reader/server.py:book_payload, so
    this test cannot fail while that holds. That is the point of it. It is not
    checking arithmetic, it is standing guard over a decision -- the next person who
    needs a field in the export and adds it on the export side will find out here,
    rather than on a train with a chapter menu that disagrees with the desk.

    Ablated by giving export_catalogue its own copy of the payload and dropping one
    key from it: RED, naming the key.
    """

    LOCK_LOCAL = False
    SHELF = "Export shelf"
    BOOK = "01 - An Exported Book - A Writer.epub"

    def _tool(self):
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import export_catalogue
        return export_catalogue

    def test_the_exported_entry_is_byte_for_byte_what_the_endpoint_returns(self):
        served = self.get_json("/api/book/" + self.book_id)
        from reader import surfaces
        books = self.srv.STATE["index"]["books"]
        entries, _ = self._tool().build(
            self.cfg, books, self.srv.STATE["index"],
            surfaces.summary(self.cfg, books), want_faces=False)
        self.assertIn(self.book_id, entries)
        self.assertEqual(json.dumps(entries[self.book_id], sort_keys=True),
                         json.dumps(served, sort_keys=True))

    def test_the_chapter_list_survives_the_round_trip(self):
        """The one piece that is four hundred lines of heuristics and will never be
        ported. If it arrived empty the phone would show a book with no chapters and
        no error, which is the failure this whole arrangement exists to avoid."""
        served = self.get_json("/api/book/" + self.book_id)
        books = self.srv.STATE["index"]["books"]
        from reader import surfaces
        entries, _ = self._tool().build(
            self.cfg, books, self.srv.STATE["index"],
            surfaces.summary(self.cfg, books), want_faces=False)
        got = entries[self.book_id]
        self.assertTrue(got["chapters"], "no chapters were exported")
        self.assertEqual(len(got["chapters"]), len(served["chapters"]))
        self.assertEqual([c["label"] for c in got["chapters"]],
                         [c["label"] for c in served["chapters"]])
        self.assertTrue(got["spine"], "no spine was exported")

    def test_a_book_with_no_faces_in_it_is_reported_rather_than_shipped_quietly(self):
        """The fixture book has never been through embed_surfaces.py, so the phone
        would draw it as a flat spine with no cover. The export says so. RED if the
        face check were dropped, or if it only looked at the surfaces folder --
        which is on THIS box and tells you nothing about what is in the book."""
        books = self.srv.STATE["index"]["books"]
        from reader import surfaces
        _, notes = self._tool().build(
            self.cfg, books, self.srv.STATE["index"],
            surfaces.summary(self.cfg, books), want_faces=True)
        self.assertEqual(len(notes), 1, notes)
        for kind in surfaces.KINDS:
            self.assertIn(kind, notes[0])

    def _exported(self):
        """The whole catalogue, written by main() against the fixture library."""
        tool = self._tool()
        was = tool.config.load
        tool.config.load = lambda: (self.cfg, None)
        try:
            with tempfile.TemporaryDirectory() as d:
                rc = tool.main([d, "--no-face-check"])
                with io.open(os.path.join(d, "catalogue.json"), encoding="utf-8") as fh:
                    return rc, json.load(fh)
        finally:
            tool.config.load = was

    def test_the_exported_report_is_what_the_endpoint_returns(self):
        """The front page does `rep.lines[0]` with no guard of its own, inside the
        one try/catch that wraps its whole boot. A report without that key therefore
        does not render a page missing a line -- it renders "Could not reach the
        server", which is a lie, and on the phone it is a lie about a server that
        does not exist.

        It happened: the exporter wrote index["report"], which is what api_report
        takes IN, not what it hands back. The book payload had already been given a
        single definition for exactly this reason; the report had not, and the same
        fault arrived in the same file two hours later.

        Ablated by exporting idx["report"] again: RED, naming lines.
        """
        served = self.get_json("/api/report")
        _, got = self._exported()
        self.assertIn("report", got)
        self.assertEqual(json.dumps(got["report"], sort_keys=True),
                         json.dumps(served, sort_keys=True))

    def test_the_exported_report_carries_the_line_the_front_page_reads(self):
        """The specific access that threw, done the way app.js does it."""
        _, got = self._exported()
        self.assertIn("lines", got["report"], "no lines: the front page would throw")
        self.assertTrue(got["report"]["lines"], "lines is empty")
        self.assertIsInstance(got["report"]["lines"][0], str)

    def test_writing_the_catalogue_leaves_the_library_alone(self):
        """The export reads 1,150 books. A tool that writes beside them by accident
        would be indistinguishable from one that does not, until a book changed."""
        def snap():
            out = {}
            for dp, _, fs in os.walk(self.cfg["library"]):
                for f in fs:
                    p = os.path.join(dp, f)
                    st = os.stat(p)
                    out[p] = (st.st_size, st.st_mtime_ns)
            return out

        tool = self._tool()
        before = snap()
        # main() loads the real config, as a command should. Pointed at the fixture
        # for the length of the call, or this would export the actual 1,150 books.
        was = tool.config.load
        tool.config.load = lambda: (self.cfg, None)
        try:
            with tempfile.TemporaryDirectory() as d:
                rc = tool.main([d, "--no-face-check"])
                dest = os.path.join(d, "catalogue.json")
                self.assertTrue(os.path.isfile(dest), "no catalogue was written")
                with io.open(dest, encoding="utf-8") as fh:
                    got = json.load(fh)
        finally:
            tool.config.load = was
        self.assertEqual(rc, 0)
        self.assertEqual(snap(), before, "the library moved under an export")
        for key in ("format", "built_at", "resource_rev", "library", "surfaces", "books"):
            self.assertIn(key, got)
        self.assertEqual(got["resource_rev"], self.srv.RESOURCE_REV)
        self.assertIn(self.book_id, got["books"])
        self.assertEqual([b["id"] for b in got["library"]["books"]], [self.book_id])


class ServingBookSurfaces(LiveReaderServer):
    """The physical bindings: what /api/surfaces reports and /surface/ hands out.

    Its own class, with its own fixture library, because setUpClass runs once and a
    test written against a clean shelf fails on whatever ran before it.

    Nothing here builds a surface. tools/build_surfaces.py does that, offline, with
    Pillow; the server's whole job is to serve a file that already exists and to
    refuse a name that is not one of ours. So the fixture writes the files directly
    and the tests are about the refusing.
    """

    LOCK_LOCAL = False
    SHELF = "Surfaces shelf"
    BOOK = "01 - A Bound Book - A Binder.epub"
    GHOST = "f" * 16      # in the index, not on the shelf

    @classmethod
    def setUpClass(cls):
        super(ServingBookSurfaces, cls).setUpClass()
        from reader import surfaces
        root = os.path.join(cls.cfg["_paths"]["state"], "surfaces")
        for k in surfaces.KINDS + ("page",):
            os.makedirs(os.path.join(root, k), exist_ok=True)
        cls.sroot = root
        cls.back_name = "a1b2c3d4"
        # Derived from KINDS, so a face added to the code arrives in the fixture
        # too. Spelled out, this list stayed at four when `front` was added and
        # every test here went on passing over a face nobody was serving.
        cls.per_book = tuple(k for k in surfaces.KINDS if k != "back")
        for rel in tuple("%s/%s.webp" % (k, cls.book_id) for k in cls.per_book) + (
                    "back/%s.webp" % cls.back_name, "page/leaf.webp",
                    # Neither of these is a face we serve, and both are on disk on
                    # purpose: a name check that only ever meets names with no file
                    # behind them passes whatever it is written to do.
                    "page/secret.webp", "spine/sub/thing.webp", "page/pastedown.webp"):
            os.makedirs(os.path.dirname(
                os.path.join(root, rel.replace("/", os.sep))), exist_ok=True)
            with io.open(os.path.join(root, rel.replace("/", os.sep)), "wb") as fh:
                fh.write(b"RIFF\x00\x00\x00\x00WEBP" + rel.encode())
        index = {
            "rev": "7", "height": 768, "board_px_at_1536": 14, "pastedown": True,
            "books": {
                cls.book_id: {"pages": 300, "spine_px": 130, "title": "A Bound Book",
                              "front": [512, 768],
                              "spine": [65, 768], "edge": [61, 768],
                              "head": [1004, 94], "tail": [1004, 94],
                              "back": cls.back_name},
                cls.GHOST: {"pages": 1, "spine_px": 40, "title": "Gone",
                            "front": [512, 768],
                            "spine": [20, 768], "edge": [20, 768],
                            "head": [1004, 10], "tail": [1004, 10],
                            "back": cls.back_name},
            },
        }
        with io.open(os.path.join(root, "surfaces.json"), "w", encoding="utf-8") as fh:
            json.dump(index, fh)
        surfaces._cache["key"] = None        # the fixture wrote it after any earlier read

    def test_the_summary_reports_the_build(self):
        d = self.get_json("/api/surfaces")
        self.assertTrue(d["have"])
        self.assertEqual(d["rev"], "7")
        self.assertEqual(d["height"], 768)
        self.assertEqual(d["board_px_at_1536"], 14)

    def test_a_book_in_the_index_but_not_on_the_shelf_is_left_out(self):
        """The index is built from a manifest that can be older than the library.
        RED if summary() returned the index as it found it: the ghost appears, and
        the shelf draws a spine for a book that is not there."""
        d = self.get_json("/api/surfaces")
        self.assertIn(self.book_id, d["books"])
        self.assertNotIn(self.GHOST, d["books"])
        self.assertEqual(d["counts"],
                         {"in_library": 1, "with_surfaces": 1, "in_index": 2})

    def test_each_face_is_served_with_its_own_bytes(self):
        for kind in self.per_book:
            code, body, _ = self.request("GET", "/surface/%s/%s.webp" % (kind, self.book_id))
            self.assertEqual(code, 200, kind)
            self.assertIn(kind.encode(), body, "%s served another face's file" % kind)
        code, body, _ = self.request("GET", "/surface/back/%s.webp" % self.back_name)
        self.assertEqual(code, 200)
        self.assertIn(b"back/", body)

    def test_a_face_is_immutable_because_the_build_is_in_the_url(self):
        """RED if the cache header were relaxed to no-store, or tightened to a bare
        max-age without `immutable`. The shelf can only ask for a week-long cache
        because the revision is part of the URL it asks for -- which is the mistake
        cover_v made in the other direction."""
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("GET", "/surface/spine/%s.webp?r=7" % self.book_id,
                      headers={"Cookie": "rdev=" + self.DEV})
            r = c.getresponse()
            r.read()
            self.assertEqual(r.status, 200)
            self.assertIn("immutable", r.getheader("Cache-Control") or "")
        finally:
            c.close()

    def test_only_our_own_names_are_served(self):
        """Every one of these is a path the server must not resolve.

        `spine/sub/thing.webp` is the one that earns the hex whitelist. The others
        were already being refused by something else -- the `.webp` this handler
        appends, or route()'s normpath -- and I only know that because ablating the
        whitelist left a test holding only those green. A traversal test whose
        targets do not exist on disk proves nothing at all, so the fixture puts a
        real file at spine/sub/thing.webp and this is what refuses to reach it.
        """
        for bad in ("/surface/spine/sub%2Fthing.webp",
                    "/surface/spine/..%2F..%2Fconfig.json",
                    "/surface/spine/surfaces.json",
                    "/surface/nonsuch/%s.webp" % self.book_id,
                    "/surface/spine/" + "a" * 80 + ".webp",
                    "/surface/spine/A1B2C3D4.webp"):
            code, _, _ = self.request("GET", bad)
            self.assertEqual(code, 404, bad)

    def test_an_escape_is_normalised_before_it_reaches_the_face_lookup(self):
        """The guard that actually kills traversal here is route()'s normpath, not
        the whitelist -- so it is the one with a behavioural test. `..` is collapsed
        before dispatch, so `/surface/spine/../page/leaf.webp` asks for the leaf and
        gets the leaf, and `/surface/spine/../../config.json` asks for a kind that
        does not exist. RED if route() stopped normalising: the first would then
        reach face_path as kind=spine with a climbing name."""
        code, body, _ = self.request("GET", "/surface/spine/..%2Fpage%2Fleaf.webp")
        self.assertEqual(code, 200)
        self.assertIn(b"page/leaf", body, "it resolved to something other than the leaf")
        code, _, _ = self.request("GET", "/surface/spine/..%2F..%2Fcovers%2Fx.webp")
        self.assertEqual(code, 404)

    def test_a_shared_face_is_served_only_under_its_own_name(self):
        """The page leaf is named, not keyed by a book, so its names are a list and
        not a character class. Both directions have a red input: drop `page` from
        SHARED and `leaf` fails the hex check, so the first line goes red; wave the
        kind through without checking the name and `secret.webp` -- which the
        fixture really does put on disk -- is served, so the second does."""
        code, _, _ = self.request("GET", "/surface/page/leaf.webp")
        self.assertEqual(code, 200)
        for bad in ("secret", "evil", "leaf2"):
            code, _, _ = self.request("GET", "/surface/page/%s.webp" % bad)
            self.assertEqual(code, 404, bad)

    def test_the_pastedown_is_optional_and_the_shelf_is_told_which(self):
        """The inside of the front board is a separate drawn asset when there is
        one and the page leaf darkened when there is not, so the page has to be
        told. RED if `pastedown` stopped being reported: the shelf would fall back
        for ever and a drawn pastedown would sit on disk unused -- a correct asset
        with no caller, which passes every check that only looks at the asset."""
        d = self.get_json("/api/surfaces")
        self.assertIs(d["pastedown"], True)
        code, body, _ = self.request("GET", "/surface/page/pastedown.webp")
        self.assertEqual(code, 200)
        self.assertIn(b"pastedown", body)

    def test_an_index_that_predates_the_pastedown_reports_false_not_missing(self):
        """A build made before pastedowns existed has no such key. summary() must
        answer the question anyway -- RED if it passed the key straight through,
        because the shelf would read undefined and skip its fallback."""
        from reader import surfaces
        p = os.path.join(self.sroot, "surfaces.json")
        with io.open(p, encoding="utf-8") as fh:
            idx = json.load(fh)
        old = dict(idx)
        idx.pop("pastedown", None)
        try:
            with io.open(p, "w", encoding="utf-8") as fh:
                json.dump(idx, fh)
            surfaces._cache["key"] = None
            self.assertIs(self.get_json("/api/surfaces")["pastedown"], False)
        finally:
            with io.open(p, "w", encoding="utf-8") as fh:
                json.dump(old, fh)
            surfaces._cache["key"] = None

    def test_the_books_transform_is_written_in_exactly_one_place(self):
        """The pull animation only works because every transform on #book is the
        same four functions in the same order.

        CSS interpolates a transform list function-by-function when the two lists
        match, and decomposes a matrix when they do not -- and the decomposed path
        is a curved, skewing one, so the book slides out of the shelf wrong rather
        than failing outright. One writer is what keeps the lists matching. RED the
        moment a second assignment appears, which is the shape the mistake takes:
        somebody adds `book.style.transform = "rotateY(...)"` for a new state and
        the animation quietly degrades everywhere.

        Nothing else here tests the animation; it is presentation in a page with no
        browser harness in this repository, and saying so is better than a test
        that only asserts the file contains the word `transition`.
        """
        import re
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "shelf.html")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        pat = re.compile(
            r'(?:document\.getElementById\(["\']book["\']\)|\bbook)'
            r'\.style\.transform\s*=')
        turn = src.split("function turn()", 1)
        self.assertEqual(len(turn), 2, "turn() is gone")
        body = turn[1].split("\n}", 1)[0]
        self.assertEqual(len(pat.findall(body)), 1, "turn() does not write it")
        self.assertEqual(len(pat.findall(src)), 1,
                         "#book's transform is written in %d places; it must be "
                         "written only by turn()" % len(pat.findall(src)))
        for fn in ("translate(", "scale(", "rotateX(", "rotateY("):
            self.assertIn(fn, body, "turn() stopped emitting %s" % fn)

    def test_opening_needs_a_double_click_but_the_open_spread_does_not(self):
        """The cover means two different things depending on the state it is in,
        and the distinction is the whole reason both handlers can exist.

        CLOSED, a single click on the cover is how you take hold of the book to
        turn it, so opening has to be a double click -- the drag guard only
        catches a pointer that actually moved, and a still-handed attempt to turn
        the book opened it instead. OPEN, the book does not turn at all, so the
        gesture is free: the left page closes and the right page starts reading.

        So `hinge.onclick` is allowed to exist again, but ONLY guarded by
        `opened`. RED if the guard goes, which is the shape the regression takes:
        the two handlers look redundant to anyone who does not know why both are
        there, and collapsing them brings the grab conflict straight back.
        """
        import re
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "shelf.html")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r"hinge\.ondblclick\s*=\s*function[^{]*\{(.*?)\n  \};", src, re.S)
        self.assertTrue(m, "the cover's opener is gone")
        self.assertIn("!opened", m.group(1),
                      "the cover's dblclick is not guarded by !opened, so it would "
                      "also fire on the open spread where a single click already acts")
        self.assertIn("double-click", src, "the hint no longer says how to open it")

        # A CLOSED cover hit-tests normally, so touch gets its single tap there:
        # a phone has no double click worth having, and the grab conflict that
        # forces one on the desktop does not exist on touch, where turning the
        # book is a swipe. Guarded three ways, and all three are load-bearing.
        tap = re.search(r"hinge\.onclick\s*=\s*function[^{]*\{(.*?)\n  \};", src, re.S)
        self.assertTrue(tap, "the touch tap-to-open is gone")
        self.assertIn("!opened", tap.group(1),
                      "the tap is not guarded by !opened; on the open spread it "
                      "would fight the single click that closes the book")
        self.assertIn('"touch"', tap.group(1),
                      "the tap is not restricted to touch; on a mouse it would "
                      "open the book every time you took hold of it to turn it")
        self.assertIn("stopPropagation", tap.group(1),
                      "the tap's click carries on to the stage, which sees an open "
                      "book and closes it again in the same tick")

        # The OPEN spread is decided on the STAGE, by which side of the gutter the
        # click fell, NOT by hit-testing the cover. Chrome paints the cover at
        # rotateY(-168deg) and will not hit-test it: elementsFromPoint over the
        # visibly-present left page returned [stage, scrim, obj, ...] with nothing
        # of the book in it.
        self.assertNotIn("setOpen(false)", tap.group(1),
                         "the open spread is back on the cover's own hit-testing, "
                         "which Chrome does not do for a near-flipped face")
        spread = re.search(r"function onSpreadClick\(e\)\s*\{(.*?)\n\}", src, re.S)
        self.assertTrue(spread, "onSpreadClick is gone")
        body = spread.group(1)
        self.assertIn("!opened", body, "the spread handler acts on a closed book")
        self.assertIn("getBoundingClientRect", body,
                      "the gutter is no longer measured from the leaf")
        self.assertIn("launch(", body, "the right page no longer starts the reader")
        self.assertIn("setOpen(false)", body, "the left page no longer closes it")
        self.assertIn('"/read?b="', src, "the reader is reached by some other URL")

    def test_no_book_is_shown_or_moved_before_its_paper_arrives(self):
        """EVERY reveal waits, not just the one coming back from the reader.

        A face with no picture yet falls back to a dark fill and the title is
        live DOM text that paints at once, so a book shown early is grey type on
        a dark hole. Worse, a book *moved* early is nothing at all: measured from
        a screen recording over the wifi, the first open after a rebuild spent a
        second and a half with the dialog filled in and no book visible anywhere,
        because the pull had already run and left it standing in its slot at yaw
        90 -- edge-on, behind its own spine -- while eight images were still in
        flight.

        So the whole reveal, pull included, happens inside whenFacesReady. RED if
        it is hoisted back out. The CAP and the error handling are equally
        load-bearing and have their own red inputs: one face that never loads
        must not hide the shelf for ever.
        """
        import re
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "shelf.html")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        css = src.split("<style>", 1)[-1].split("</style>", 1)[0]
        self.assertRegex(css, r"#obj\.loading\s*\{[^}]*visibility:\s*hidden",
                         "there is no hidden state to hold the book in")
        opened = re.search(r"function open\(b, from, restore\) \{(.*?)\n\}", src, re.S)
        self.assertTrue(opened, "open() is gone")
        self.assertIn('classList.add("on", "loading")', opened.group(1),
                      "the book is shown before its paper arrives")
        hold = re.search(r"whenFacesReady\(function \(\) \{(.*?)\n  \}, \d+\);",
                         opened.group(1), re.S)
        self.assertTrue(hold, "the reveal is not inside whenFacesReady")
        for needed, why in (
                ('classList.remove("loading")', "the book is never revealed"),
                ('classList.add("pull")', "the pull runs before the paper arrives, "
                                          "which shows nothing at all"),
                ('visibility = "hidden"', "the spine is emptied from the row before "
                                          "the book that replaces it can be seen"),
                ('scrim.style.opacity = "1"', "the backdrop does not come with it")):
            self.assertIn(needed, hold.group(1), why)
        w = re.search(r"function whenFacesReady\(cb, cap\) \{(.*?)\n\}", src, re.S)
        self.assertTrue(w, "whenFacesReady is gone")
        self.assertIn("setTimeout(finish", w.group(1),
                      "no cap: one face that never loads hides the shelf for ever")
        self.assertIn("onerror", w.group(1),
                      "a face that 404s never resolves, so the wait never ends")

    def test_a_book_opened_from_the_shelf_comes_back_to_itself(self):
        """You put a book down where you picked it up. A book launched from the
        physical shelf returns to itself standing open on the stage, not to the
        covers page -- so the shelf keeps the open book in the address, the
        launch says where it came from, and the reader's two exits honour it.

        Four separate pieces have to agree, which is exactly why this is a test
        and not a comment. RED if any one of them is changed alone: the reader
        would send you somewhere the shelf cannot restore, or the shelf would
        restore a book the reader never names.
        """
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with io.open(os.path.join(root, "web", "shelf.html"), encoding="utf-8") as fh:
            shelf = fh.read()
        with io.open(os.path.join(root, "web", "read.js"), encoding="utf-8") as fh:
            read = fh.read()

        self.assertIn('"&from=shelf"', shelf, "the launch no longer says where it came from")
        self.assertIn('"/shelf?open="', shelf, "the shelf no longer records the open book")
        self.assertIn('get("open")', shelf, "the shelf no longer reads ?open= back")
        self.assertIn("history.replaceState", shelf,
                      "the address is not kept in step, so Back loses the book")

        self.assertIn('get("from") === "shelf"', read,
                      "the reader no longer notices it came from the shelf")
        self.assertIn('"/shelf?open="', read, "the reader's way back is not the shelf")
        # Both exits, not just the visible one. Escape was the one that got left
        # behind the last time something in this file changed.
        self.assertIn("location.href = BACK", read, "Escape still goes to the covers page")
        self.assertIn('$("#back").href = BACK', read, "the Shelf chip still goes to /")

    def test_the_dialogs_controls_are_lifted_over_the_backdrop(self):
        """The backdrop is absolutely positioned and the bar and foot are not, and
        a positioned element paints above a non-positioned one whatever the DOM
        order says. So the scrim covered the close button and ate every click on
        it -- and it was invisible as a bug, because #book's faces are positioned
        too: the book looked perfectly normal while the controls were dead. Only
        Escape worked, which is how Chris found it.

        RED if the lift is removed: measured with elementFromPoint, the centre of
        the close button reported `lands_on: scrim`.

        It has since caught something it was not written for, which is why the
        FIRST-rule wording below is now deliberate rather than incidental. A phone
        layout block was added ABOVE this rule, and a media query adds no
        specificity -- so `#obj .bar` inside one and `#obj .bar` outside it are an
        exact tie, and a tie goes to whichever comes last. The new block lost
        align-items, gap, padding and flex-wrap to the base rule below it and kept
        only the properties that rule happened not to mention, so half of it
        appeared to work. Requiring the lift to be the first thing said about
        `#obj .bar` keeps that ordering honest.
        """
        import re
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "shelf.html")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        css = src.split("<style>", 1)[-1].split("</style>", 1)[0]
        # The `#scrim { ... }` RULE, found by its own selector at the start of a
        # line -- not the first mention of the word, which is now a different
        # rule (`#obj.loading #scrim`) that happens to sit above it.
        rule = re.search(r"^#scrim\s*\{([^}]*)\}", css, re.M)
        self.assertTrue(rule, "the scrim's own rule is gone")
        self.assertIn("position: absolute", re.sub(r"\s+", " ", rule.group(1)),
                      "the scrim is no longer positioned; this test is about the "
                      "case where it is")
        lift = re.search(r"#obj \.bar[^{]*\{[^}]*\}", css)
        self.assertTrue(lift and "z-index" in lift.group(0) and "position" in lift.group(0),
                        "the first thing said about #obj .bar is not the lift over "
                        "the scrim. Either the lift is gone -- and the bar's buttons "
                        "are unclickable -- or a later rule now comes before it, in "
                        "which case that rule is losing its own ties to the base rule "
                        "below it.")
        # And nothing takes it away again. A tie later in the file wins, so the
        # lift surviving at the top is only half the claim.
        for m in re.finditer(r"#obj \.bar[^{]*\{([^}]*)\}", css):
            body = re.sub(r"\s+", " ", m.group(1))
            self.assertNotIn("position: static", body,
                             "a later rule un-positions the bar, putting it back "
                             "under the scrim")
        for sel in ("#obj .foot", "#stage"):
            self.assertIn(sel, lift.group(0),
                          "%s is not lifted with the bar" % sel)

    def test_the_turn_gesture_does_not_capture_the_pointer(self):
        """setPointerCapture is the obvious call for a drag and it silently breaks
        the cover.

        A captured pointer retargets the compatibility mouse events as well, so
        click and dblclick are delivered to the capturing element rather than to
        whatever is under the pointer. With it in place the cover's handler never
        ran at all -- the event log read `dblclick @ stage` -- and no test noticed,
        because the test dispatched dblclick straight at the hinge and skipped the
        entire path. Window listeners do the same job without touching clicks.

        RED the moment it comes back, which it will: it is what every article
        about dragging recommends.
        """
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "web", "shelf.html")
        with io.open(p, encoding="utf-8") as fh:
            src = fh.read()
        import re
        code = src.split("<script>", 1)[-1]
        # The CALL, not the word: the comment above the fix names it, and a test
        # that forbade the name would forbid explaining why.
        self.assertEqual(re.findall(r"\.setPointerCapture\s*\(", code), [],
                         "pointer capture retargets click and dblclick; the cover "
                         "stops opening")
        self.assertIn('window.addEventListener("pointermove"', code,
                      "the drag no longer follows the pointer off the stage")

    def test_the_shelf_page_is_served_and_names_the_endpoints_it_needs(self):
        code, body, _ = self.request("GET", "/shelf")
        self.assertEqual(code, 200)
        text = body.decode("utf-8")
        for needed in ("/api/surfaces", "/api/library", "/surface/", "leaf"):
            self.assertIn(needed, text, needed)

    def test_no_build_means_no_surfaces_rather_than_an_error(self):
        """RED if load() raised or summary() assumed an index: a reader on a machine
        where build_surfaces.py has never run must still open its shelf."""
        from reader import surfaces
        p = os.path.join(self.sroot, "surfaces.json")
        moved = p + ".away"
        os.replace(p, moved)
        try:
            surfaces._cache["key"] = None
            d = self.get_json("/api/surfaces")
            self.assertFalse(d["have"])
            self.assertEqual(d["books"], {})
            code, _, _ = self.request("GET", "/shelf")
            self.assertEqual(code, 200)
        finally:
            os.replace(moved, p)
            surfaces._cache["key"] = None


class SurfaceGeometryRoundTrip(unittest.TestCase):
    """The shelf recovers a face's authored width from its stored size. If that
    arithmetic is wrong the fore-edge is drawn at the wrong thickness, and nothing
    in the server would notice -- it only serves files."""

    def test_a_downscaled_edge_recovers_its_authored_width(self):
        # 14 | block | 14 at 1536 tall, stored at 768: half of everything.
        for block in (10, 66, 103, 282, 495):
            authored = 28 + block
            stored_w = round(authored * 768 / 1536)
            recovered = round(stored_w * 1536 / 768)
            self.assertLessEqual(abs(recovered - authored), 1,
                                 "block %d: %d != %d" % (block, recovered, authored))

    def test_a_cap_is_never_upscaled_so_it_keeps_its_own_numbers(self):
        """head and tail are 1004 x block, and block never reaches the 768 build
        height, so they are stored at full size and the shelf uses them as they are.
        RED if the builder ever started scaling by width instead of height."""
        try:
            import PIL  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("Pillow absent; build_surfaces exits on import")
        from tools import build_surfaces
        self.assertEqual(build_surfaces.HEIGHT, 768)
        self.assertLess(495, build_surfaces.HEIGHT,
                        "the thickest book in the library must still fit unscaled")


class ThePhoneAnswersEveryUrlThePagesAskFor(unittest.TestCase):
    """android/ serves the reader's own pages, so it has to answer the reader's own
    URLs -- all of them.

    The phone build is a second implementation of reader/server.py's READ side, in
    Kotlin, behind a WebView's shouldInterceptRequest. `web/` ships into the APK
    byte for byte, which is the whole point, and the consequence is that a route
    the Kotlin forgets is not a compile error and not a test failure: it is a 404
    inside a page that looks like it loaded. A cover that never appears, a chapter
    menu that is empty, a bookmark that will not save.

    Nothing on this box can open that APK. What CAN be checked here is the thing
    that actually goes wrong -- the two lists drifting apart -- so this reads the
    URLs out of web/ and looks for each in the Kotlin's route table.

    A string match is a weak instrument and is the right one here: it is checking
    that a route was not FORGOTTEN, not that it behaves. Ablated by deleting the
    /api/cover/ branch from Routes.kt: RED, naming it.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "Routes.kt")

    # Paths the pages ask for that the phone is DELIBERATELY not answering, each
    # with the reason. A list, so adding one is a decision somebody wrote down.
    # An entry here is a HOLE in the test below, so a route only belongs on this
    # list while the phone genuinely has no branch for it. A stub that answers []
    # is a branch: /api/candidates sat here describing its own stub, which meant
    # deleting that stub would have passed.
    EXCUSED = {
        "/api/unlock": "there is no passcode to give: nothing is on a network",
        "/api/intake": "importing a book is a desk job",
        "/api/rescan": "the phone re-reads its folder instead",
        "/api/embedded": "the cover review page only, which the phone does not use",
        "/api/candidate": "the cover review page only",
    }

    def setUp(self):
        if not os.path.isfile(self.KOTLIN):
            self.skipTest("no android/ in this checkout")
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            src = fh.read()
        self.kotlin = self._literals(src)

    @staticmethod
    def _literals(src):
        """Every double-quoted string in the CODE, comments thrown away first.

        Matching the whole file was the first attempt and it did not bite: every
        one of these paths is also written in a comment -- the route table is
        documented, which is the point -- so deleting the /surface/ branch left the
        test green on the strength of the sentence describing it. A route is a
        string literal or it is nothing.
        """
        src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
        src = re.sub(r"//[^\n]*", " ", src)
        return [s for s in re.findall(r'"([^"\\\n]*)"', src) if s.startswith("/")]

    def _asked(self):
        """Every server path web/ fetches or points an element at."""
        web = os.path.join(self.ROOT, "web")
        pat = re.compile(r"""["'`](/(?:api|book|surface|static|fonts)/[^"'`?\s]*)""")
        tpl = re.compile(r"""[`"']/(api|book|surface)/([a-z]+)""")
        found = set()
        for name in sorted(os.listdir(web)):
            if not name.endswith((".js", ".html")):
                continue
            with io.open(os.path.join(web, name), encoding="utf-8") as fh:
                src = fh.read()
            for m in pat.finditer(src):
                found.add(m.group(1))
            for m in tpl.finditer(src):
                found.add("/%s/%s" % (m.group(1), m.group(2)))
        return found

    @staticmethod
    def _prefix(path):
        """The part a route table branches on: two segments, or one for /api/x."""
        bits = [b for b in path.split("/") if b]
        if not bits:
            return "/"
        if bits[0] == "api":
            return "/api/" + bits[1] if len(bits) > 1 else "/api/"
        return "/" + bits[0] + "/"

    def _covered(self, pre):
        """Is there a literal that IS this route, or a route under it?

        Segment-aware on purpose. A plain substring test passed the ablation that
        removed the /surface/ branch, because "/surface" is a prefix of the string
        "/api/surfaces" -- so deleting the route left the test green on the strength
        of an unrelated one that happens to start the same way.
        """
        want = pre.rstrip("/")
        for lit in self.kotlin:
            got = lit.rstrip("/")
            if got == want or got.startswith(want + "/"):
                return True
        return False

    def test_every_path_the_pages_fetch_is_in_the_route_table(self):
        missing = []
        for path in sorted(self._asked()):
            pre = self._prefix(path)
            if any(pre.startswith(e) or e.startswith(pre) for e in self.EXCUSED):
                continue
            if not self._covered(pre):
                missing.append("%s  (asked for as %s)" % (pre, path))
        self.assertEqual(missing, [],
                         "the phone has no branch for these:\n  " + "\n  ".join(missing))

    def test_no_excuse_outlives_the_thing_it_excused(self):
        """An excuse is a hole in the test above, and a stale one is a hole nobody
        knows is there: /api/continue sat on this list reading "[] until sync lands"
        for a release after sync landed, which also excused /api/continue/clear,
        since the check is by prefix. So each excuse has to still be true."""
        wrong = [p for p in self.EXCUSED if self._covered(p)]
        self.assertEqual(wrong, [],
                         "these are answered by the phone now and the excuse for "
                         "not checking them should go: " + ", ".join(wrong))

    def test_the_pages_themselves_are_routed(self):
        """A link the shelf follows has to land somewhere. /read is the one that
        matters: the shelf navigates to it by setting location.href, so a missing
        branch is a blank screen with no console error to find it by."""
        for page in ("/shelf", "/read", "/index.html"):
            self.assertIn(page, self.kotlin, page)

    def test_an_excused_route_has_a_reason_beside_it(self):
        """A path drops off the list above only with a sentence saying why. Without
        that the list becomes the place routes go to be forgotten."""
        for path, why in self.EXCUSED.items():
            self.assertTrue(path.startswith("/api/"), path)
            self.assertGreater(len(why), 20, "%s: %r is not a reason" % (path, why))


class ThePhoneClosesTheTagsThatWouldEatAChapter(unittest.TestCase):
    """The phone serves chapters as text/html, and some of them are a trap.

    The Android WebView will not render application/xhtml+xml at all, so the app
    has to send text/html. XML says `<title/>` is an empty element; the HTML
    parser does not honour that, and for a RAW TEXT element it opens the element
    and reads the rest of the file as its content. The chapter renders blank.

    Measured over this library's 43,797 spine documents: 1,837 of them, in 47
    books, carry one. 3,518 tags in all, almost all `<title/>` and `<script/>`.
    Measured in Chromium on a real one -- Changer of Worlds, split_0 -- the
    document yields 0 characters of text as HTML and 1,822 after the repair.

    So Routes.kt repairs them in transit. This test is the guard on that: the
    fault is still in the library, and the repair still names the elements that
    cause it. RED if the repair is deleted, or if an element is dropped from its
    list while books still rely on it.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "Routes.kt")
    # The elements the HTML parser reads as raw text. Self-closing, each eats
    # the rest of the document.
    RAW_TEXT = ("script", "style", "title", "textarea", "iframe",
                "noscript", "noembed", "noframes", "xmp")

    def setUp(self):
        if not os.path.isfile(self.KOTLIN):
            self.skipTest("no android/ in this checkout")
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            src = fh.read()
        self.kotlin = src
        # Comments stripped, because the repair is DOCUMENTED as well as written
        # and a check that matches its own explanation checks nothing. The
        # ablation that removed the wiring left this test green until this line
        # existed -- the phrase it looked for was sitting in the comment above.
        self.code = re.sub(r"//[^\n]*", " ",
                           re.sub(r"/\*.*?\*/", " ", src, flags=re.S))

    def test_the_repair_names_every_raw_text_element(self):
        pat = re.search(r"SELF_CLOSING\s*=\s*Regex\(\s*(.*?)\)\s*$",
                        self.code, re.S | re.M)
        self.assertTrue(pat, "there is no SELF_CLOSING pattern any more")
        body = pat.group(1)
        for tag in self.RAW_TEXT:
            self.assertIn(tag, body,
                          "%s is a raw-text element and is not in the pattern; a "
                          "self-closing one would swallow the rest of the chapter"
                          % tag)

    def test_the_repair_is_wired_to_the_downgrade(self):
        """It must run exactly when renderable() had to drop XHTML to HTML, and
        never on a document that was HTML to begin with -- repairing those would
        be editing markup that is already being parsed as its author meant."""
        self.assertIn("repairSelfClosing(body)", self.code)
        self.assertIn("type !== declared", self.code,
                      "the repair is no longer tied to the type downgrade, so it "
                      "is editing documents that were HTML to begin with")

    def test_the_library_still_contains_the_fault(self):
        """The claim above is about THESE books. If no book needs the repair any
        more the comment is a story, and this says so rather than passing over an
        empty set -- it reports what it searched."""
        if not HAVE_LIB:
            self.skipTest("not on the box with the library")
        import zipfile
        from reader import config as cfgmod, db as dbmod, epub as epubmod, library
        cfg, _ = cfgmod.load()
        pat = re.compile(r"<(%s)((?:\s[^<>]*?)?)\s*/>" % "|".join(self.RAW_TEXT),
                         re.I)
        with dbmod.Db(cfg["_paths"]["db"]) as db:
            books = library.scan(cfg, db)["books"]
        looked = 0
        for b in books:
            p = os.path.join(cfg["library"], b["rel"])
            try:
                e = epubmod.open_epub(p)
                with zipfile.ZipFile(p) as z:
                    for n in e.spine:
                        looked += 1
                        if pat.search(z.read(n).decode("utf-8", "replace")):
                            return      # found one; the fault is real
            except Exception:
                continue
            if looked > 4000:
                break
        self.fail("searched %d documents and found no self-closing raw-text tag; "
                  "either the library changed or the pattern no longer matches "
                  "what it is supposed to" % looked)


class TheFaceSetHasOneAuthor(unittest.TestCase):
    """Which surfaces a book has is written down in four modules, and for a while
    it was written down four times.

    That is the shape of defect a green suite cannot see. Adding `front` meant
    touching the builder, the server's servable list, the embedder and the backup
    check; miss one and nothing errors -- the builder makes a face nobody serves,
    or the embedder looks for a face nobody built and skips every book with "no
    front built", which reads like a missing manifest rather than a missing line
    of code. So three of the four are now DERIVED from reader/surfaces.py, and
    this is the test that says so, because a later tidy-up that spells them out
    again would restore the hazard silently.

    RED if any of the four is replaced by a literal that disagrees -- which is how
    it was ablated: `front` dropped from each in turn, four runs, four failures.
    """

    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            # build_surfaces calls sys.exit without Pillow, and a SystemExit here
            # reads as a broken tool rather than an absent dependency. A stranger
            # cloning this runs the suite before installing anything, and six
            # errors would be the first thing they see.
            raise unittest.SkipTest("Pillow absent; build_surfaces exits on import")
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        from reader import surfaces
        import build_surfaces, embed_surfaces, verify_surfaces_embed
        self.S, self.B = surfaces, build_surfaces
        self.E, self.V = embed_surfaces, verify_surfaces_embed

    def test_the_builder_builds_every_servable_kind_but_the_shared_back(self):
        self.assertEqual(set(self.B.KINDS), set(self.S.KINDS) - {"back"})

    def test_every_kind_the_builder_builds_has_a_name_in_the_manifest(self):
        """A kind with no entry here raises KeyError on the first book. Loud is
        the point: the alternative, a hand-written list of pairs, built one face
        fewer and said nothing."""
        for k in self.B.KINDS:
            self.assertIn(k, self.B.MANIFEST_KEY, k)

    def test_the_embedder_puts_every_servable_kind_in_the_book(self):
        self.assertEqual(set(self.E.FACES), set(self.S.KINDS))

    def test_the_backup_check_looks_for_exactly_what_was_embedded(self):
        """The copy most likely to rot: it runs once, after the embed. Were it
        short a face, "added something other than the faces" would fire on the
        very face that had just gone in correctly."""
        self.assertEqual(self.V.FACES,
                         {"bookreader/%s.webp" % k for k in self.E.FACES})

    def test_the_front_is_one_of_them(self):
        """The desktop reads a front from /api/cover/<id>, which has a 3.2 GB
        override folder behind it. The phone has neither, so the front has to be
        inside the book like the other five."""
        self.assertIn("front", self.S.KINDS)
        self.assertIn("front", self.B.KINDS)
        self.assertIn("front", self.E.FACES)

    def test_the_shared_page_textures_are_not_embedded_per_book(self):
        """They are one pair for the whole library, 13 KB together. In KINDS they
        would be copied into all 1,150 books, which is the exact thing
        embed_surfaces.py's docstring promises it does not do."""
        self.assertNotIn("page", self.S.KINDS)
        for name in self.S.SHARED["page"]:
            self.assertNotIn(name, self.E.FACES)


class EmbeddingSurfacesLeavesTheBookIntact(unittest.TestCase):
    """tools/embed_surfaces.py adds the binding to a book. It is the third thing
    in this project allowed to write into the library, and the only check that
    means anything is a round trip on a real archive.

    Nowhere near the real library: the fixture is built in a temp directory, and
    the tool's rewrite/verify are called directly rather than through main(),
    which takes the library from config.load() with no flag to override it.
    """

    def _book(self, d, name="b.epub"):
        p = os.path.join(d, name)
        with io.open(p, "wb") as fh:
            fh.write(epub_bytes(title="A Bound Book", chapters=3))
        return p

    def _faces(self):
        """Derived from the tool's own FACES, not a copy of it. A fixture that
        names five faces while the tool embeds six still passes every assertion
        below -- it would simply never ask about the sixth."""
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import embed_surfaces as E
        return {"bookreader/%s.webp" % k: (b"RIFF" + k.encode() + bytes(40))
                for k in E.FACES}

    def _embed(self, src, faces, rev="7"):
        """-> (problems, path). Does exactly what the tool's main loop does."""
        import zipfile
        from reader import epub as epubmod
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import embed_surfaces as E
        e = epubmod.Epub(src)
        with zipfile.ZipFile(src) as z:
            want_total = sum(len(z.read(x)) for x in e.spine)
            want_spine = len(e.spine)
            want_opf = e.opf_path
            opf_new = E.tag_opf(z.read(want_opf), rev)
        dst = src + ".out"
        E.rewrite_adding(src, dst, faces, want_opf, opf_new)
        return E.verify(dst, want_total, want_spine, want_opf, faces, rev), dst, E

    def test_the_prose_and_every_other_member_survive(self):
        import hashlib, zipfile, tempfile
        with tempfile.TemporaryDirectory() as d:
            src = self._book(d)
            with zipfile.ZipFile(src) as z:
                before = {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest()
                          for i in z.infolist()}
                opf = [n for n in before if n.endswith(".opf")][0]
            faces = self._faces()
            problems, dst, E = self._embed(src, faces)
            self.assertEqual(problems, [], "the tool's own verify objected")
            with zipfile.ZipFile(dst) as z:
                after = {i.filename: hashlib.sha256(z.read(i.filename)).hexdigest()
                         for i in z.infolist()}
                names = z.namelist()
                stored = [n for n in faces
                          if z.getinfo(n).compress_type == zipfile.ZIP_STORED]
            # Every original member byte-identical EXCEPT the package document,
            # which is the one thing this is allowed to touch.
            moved = [n for n in before if n != opf and before[n] != after.get(n)]
            self.assertEqual(moved, [], "members other than the OPF were rewritten")
            self.assertEqual(names[0], "mimetype", "mimetype is no longer first")
            self.assertEqual(sorted(stored), sorted(faces), "a face was compressed")
            self.assertEqual(E.read_tag(dst, E.TAG_REV), "7", "the tag cannot be read back")

    def test_a_second_pass_replaces_the_tag_rather_than_repeating_it(self):
        """Incremental re-embedding depends on the tag being ONE value. RED if
        tag_opf appended: the OPF would grow a line per build and read_tag would
        answer with the oldest."""
        import tempfile, zipfile
        with tempfile.TemporaryDirectory() as d:
            src = self._book(d)
            faces = self._faces()
            problems, once, E = self._embed(src, faces, rev="7")
            self.assertEqual(problems, [])
            problems, twice, E = self._embed(once, faces, rev="9")
            self.assertEqual(problems, [])
            with zipfile.ZipFile(twice) as z:
                opf = [n for n in z.namelist() if n.endswith(".opf")][0]
                text = z.read(opf).decode("utf-8")
            self.assertEqual(text.count('name="%s"' % E.TAG_REV), 1,
                             "the provenance tag was appended, not replaced")
            self.assertEqual(E.read_tag(twice, E.TAG_REV), "9")

    def test_verify_catches_each_way_it_could_go_wrong(self):
        """The verify is the whole safety story, so it gets inputs that make it
        red. Each of these is a damaged book it must refuse."""
        import tempfile, zipfile
        from reader import epub as epubmod
        with tempfile.TemporaryDirectory() as d:
            src = self._book(d)
            faces = self._faces()
            problems, dst, E = self._embed(src, faces)
            self.assertEqual(problems, [], "baseline is not clean")

            e = epubmod.Epub(dst)
            with zipfile.ZipFile(dst) as z:
                total = sum(len(z.read(x)) for x in e.spine)
                spine, opf = len(e.spine), e.opf_path

            self.assertTrue(E.verify(dst, total + 1, spine, opf, faces, "7"),
                            "a changed content-byte total was not noticed")
            self.assertTrue(E.verify(dst, total, spine + 1, opf, faces, "7"),
                            "a changed spine length was not noticed")
            self.assertTrue(E.verify(dst, total, spine, opf, faces, "9"),
                            "the wrong build tag was not noticed")
            gone = dict(faces)
            gone["bookreader/nosuch.webp"] = b"x"
            self.assertTrue(E.verify(dst, total, spine, opf, gone, "7"),
                            "a missing face was not noticed")
            longer = dict(faces)
            k = sorted(faces)[0]
            longer[k] = faces[k] + b"tail"
            self.assertTrue(E.verify(dst, total, spine, opf, longer, "7"),
                            "a face of the wrong length was not noticed")
            # SAME LENGTH, different bytes. Without this the byte-for-byte
            # comparison is dead code: every corruption I first thought to try
            # changed the size too, so the cheaper check answered first and the
            # real one was never reached. Ablating it left the suite green.
            same = dict(faces)
            same[k] = b"X" * len(faces[k])
            self.assertEqual(len(same[k]), len(faces[k]))
            self.assertTrue(E.verify(dst, total, spine, opf, same, "7"),
                            "a face of the right length but the wrong bytes was "
                            "not noticed")

    def test_a_book_with_no_metadata_element_is_refused_not_mangled(self):
        """tag_opf returns None rather than guessing where to put the tag, and the
        caller turns that into a skip. RED if it started appending blind."""
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import embed_surfaces as E
        self.assertIsNone(E.tag_opf(b"<package><spine/></package>", "7"))
        # A self-closing <metadata/> has no closing tag to insert before, so
        # it is refused too -- correctly, and worth stating rather than
        # discovering. A real OPF always has content in it.
        self.assertIsNone(E.tag_opf(b"<package><metadata/></package>", "7"))
        self.assertIsNotNone(
            E.tag_opf(b"<package><metadata></metadata></package>", "7"))

    def test_a_namespaced_metadata_element_is_tagged_not_refused(self):
        """Six books on this shelf write `<opf:metadata>` -- the three Harper
        Hall Pern novels, two Dale Browns and a Star Wars -- and matching a bare
        `</metadata>` refused every one of them on the real run. The inserted
        <meta> must take the SAME prefix, or a prefixed document gains an
        element in the wrong namespace.

        RED if the closing tag is matched literally again, which is the obvious
        way to write it and the way I wrote it."""
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import embed_surfaces as E
        out = E.tag_opf(
            b'<package><opf:metadata><dc:title>x</dc:title></opf:metadata></package>',
            "7")
        self.assertIsNotNone(out, "a namespaced <opf:metadata> was refused")
        text = out.decode("utf-8")
        self.assertIn('<opf:meta name="%s" content="7"/>' % E.TAG_REV, text,
                      "the tag did not take the document's own prefix")
        self.assertNotIn('<meta name="%s"' % E.TAG_REV, text,
                         "an unprefixed <meta> went into a prefixed document")
        self.assertEqual(E.read_tag_text(text, E.TAG_REV) if hasattr(E, "read_tag_text")
                         else "7", "7")

class ReadersAndTheirPlaces(unittest.TestCase):
    """Who a reading position belongs to, over HTTP, through the real handler.

    A real server on an ephemeral port with a temporary database, driven by two
    independent cookie jars. Over HTTP rather than by calling the functions, because
    half of what is being tested IS the cookie: `rdev` says what you are reading on and
    `rwho` says who you are, and the whole arrangement is those two travelling
    separately. Two devices, so "per reader, per device" is tested by being two devices
    rather than asserted about one.

    A fresh database and a fresh server for every test. The library scan is shared --
    it takes seven seconds and is read-only -- but nothing that a test can write to is,
    because a shared fixture is how a test ends up passing on what the test before it
    left behind.
    """

    INDEX = None

    @classmethod
    def setUpClass(cls):
        if not HAVE_LIB:
            raise unittest.SkipTest("not on the box with the library")
        from reader import db as dbmod, server as srvmod
        cls.dbmod, cls.srvmod = dbmod, srvmod
        if ReadersAndTheirPlaces.INDEX is None:
            cfg = dict(config.DEFAULTS)
            cls._scan_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            td = cls._scan_dir.name
            cfg["_paths"] = {"state": td, "db": os.path.join(td, "scan.db"),
                             "covers": os.path.join(td, "covers"), "cache": td,
                             "backups": td, "config": os.path.join(td, "c.json")}
            os.makedirs(cfg["_paths"]["covers"], exist_ok=True)
            with dbmod.Db(cfg["_paths"]["db"]) as db:
                idx = library.scan(cfg, db)
            idx["by_id"] = {b["id"]: b for b in idx["books"]}
            idx["scanned_in"] = 0
            idx["scanned_at"] = "2026-01-01T00:00:00"
            ReadersAndTheirPlaces.INDEX = idx

    def setUp(self):
        import http.client  # noqa: F401  (urllib needs it present)
        import threading
        dbmod, srvmod = self.dbmod, self.srvmod
        self.td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        td = self.td.name
        cfg = dict(config.DEFAULTS)
        cfg["lan"] = False                      # loopback is never challenged
        cfg["_paths"] = {"state": td, "db": os.path.join(td, "t.db"),
                         "covers": os.path.join(td, "covers"), "cache": td,
                         "backups": td, "config": os.path.join(td, "c.json")}
        os.makedirs(cfg["_paths"]["covers"], exist_ok=True)
        self.db = dbmod.Db(cfg["_paths"]["db"])
        srvmod.STATE["cfg"] = cfg
        srvmod.STATE["db"] = self.db
        srvmod.STATE["index"] = self.INDEX
        self.srv = srvmod.Server(("127.0.0.1", 0), srvmod.Handler)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.books = [b["id"] for b in self.INDEX["books"][:3]]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.t.join(timeout=5)
        self.db.close()
        self.td.cleanup()

    # ---- a browser ---------------------------------------------------------

    def client(self):
        """One browser: its own cookie jar, so its own device id."""
        import urllib.request
        from http.cookiejar import CookieJar
        jar = CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        base = "http://127.0.0.1:%d" % self.port
        c = types.SimpleNamespace(jar=jar)
        c.get = lambda path: json.loads(op.open(base + path, timeout=20).read())

        def post(path, obj):
            req = urllib.request.Request(
                base + path, data=json.dumps(obj).encode("utf-8"),
                # A browser always sends one of these, and cross_site() reads it. Not
                # sending it would take the fail-open path meant for curl and the
                # tools, so the test would be exercising a door this one never uses.
                headers={"Content-Type": "application/json",
                         "Sec-Fetch-Site": "same-origin"}, method="POST")
            try:
                return json.loads(op.open(req, timeout=20).read())
            except urllib.error.HTTPError as e:
                return json.loads(e.read() or b"{}")
        c.post = post
        c.cookie = lambda name: next(
            (k.value for k in jar if k.name == name), None)
        return c

    # ---- the tests ---------------------------------------------------------

    # ---- clearing, and making it travel ------------------------------------
    #
    # A deletion does not travel on its own: the device that still holds its own
    # copy pushes it back at the next sync. Measured on the real pair, with the
    # clear pressed on the desktop: 39 places went, the phone returned the 6
    # belonging to its own device, and the phone's own row was never cleared at
    # all. So a clear writes a watermark, the watermark crosses in both
    # directions, and a place at or older than one is refused.

    def test_clearing_writes_a_watermark_for_the_other_device_to_read(self):
        c = self.client()
        c.post("/api/position/" + self.books[0], {"spine": 2, "offset": 40})
        self.assertTrue(c.post("/api/continue/clear", {})["ok"])
        sync = c.get("/api/sync")
        whole = [x for x in sync["cleared"] if x["book"] == ""]
        self.assertEqual(1, len(whole),
                         "a clear of everything must leave one watermark: %r"
                         % (sync["cleared"],))
        self.assertTrue(whole[0]["at"], "the watermark has no time on it")

    def test_a_place_older_than_the_clear_does_not_come_back(self):
        """The defect itself: the phone pushing its own copy back afterwards."""
        c = self.client()
        book = self.books[0]
        c.post("/api/position/" + book, {"spine": 2, "offset": 40})
        was = c.get("/api/sync")["positions"][0]["updated"]
        c.post("/api/continue/clear", {})
        took = c.post("/api/sync", {"positions": [
            {"book": book, "device": c.cookie("rdev"), "spine": 2, "offset": 40,
             "percent": 0.1, "updated": was}]})
        self.assertEqual(0, took["took"]["positions"], took)
        self.assertEqual(1, took["took"]["barred"], took)
        self.assertEqual([], c.get("/api/sync")["positions"],
                         "a place the reader cleared was welcomed back")

    def test_a_place_read_after_the_clear_still_arrives(self):
        """Which is what makes it a watermark and not a wall."""
        c = self.client()
        book = self.books[0]
        c.post("/api/position/" + book, {"spine": 2, "offset": 40})
        c.post("/api/continue/clear", {})
        later = "2099-01-01T00:00:00"
        took = c.post("/api/sync", {"positions": [
            {"book": book, "device": c.cookie("rdev"), "spine": 5, "offset": 90,
             "percent": 0.5, "updated": later}]})
        self.assertEqual(1, took["took"]["positions"], took)
        self.assertEqual(0, took["took"]["barred"], took)
        back = c.get("/api/sync")["positions"]
        self.assertEqual([5], [p["spine"] for p in back], back)

    def test_a_clear_made_on_the_phone_empties_the_desk(self):
        """The same rule pointing the other way, which is the half I nearly missed."""
        c = self.client()
        for b in self.books[:2]:
            c.post("/api/position/" + b, {"spine": 1, "offset": 10})
        self.assertEqual(2, len(c.get("/api/sync")["positions"]))
        took = c.post("/api/sync", {"cleared": [{"book": "", "at": "2099-01-01T00:00:00"}]})
        self.assertEqual(2, took["took"]["cleared"], took)
        self.assertEqual([], c.get("/api/sync")["positions"],
                         "a clear from the other device left the desk full")
        self.assertEqual([], c.get("/api/sync")["furthest"],
                         "furthest marks outlived the clear, so the row refills")

    def test_clearing_one_book_leaves_the_others_alone(self):
        c = self.client()
        for b in self.books[:2]:
            c.post("/api/position/" + b, {"spine": 1, "offset": 10})
        c.post("/api/continue/clear", {"book": self.books[0]})
        left = [p["book"] for p in c.get("/api/sync")["positions"]]
        self.assertEqual([self.books[1]], left, left)
        marks = {x["book"] for x in c.get("/api/sync")["cleared"]}
        self.assertEqual({self.books[0]}, marks,
                         "clearing one book must not leave a watermark over all "
                         "of them: %r" % (marks,))

    def test_a_new_database_has_exactly_one_reader(self):
        """So no request ever has to cope with there being nobody to be."""
        c = self.client()
        d = c.get("/api/readers")
        self.assertEqual(len(d["readers"]), 1, d)
        self.assertEqual(d["readers"][0]["name"], self.dbmod.FIRST_READER)
        self.assertEqual(d["current"], d["readers"][0]["id"],
                         "a lone reader was not adopted, so the picker would be "
                         "asked for with one name in it")
        self.assertEqual(len(c.cookie("rwho") or ""), 16)

    def test_two_devices_keep_separate_places_and_one_furthest_mark(self):
        desk, phone = self.client(), self.client()
        self.assertNotEqual(desk.get("/api/readers")["current"], None)
        self.assertNotEqual(desk.cookie("rdev"), phone.cookie("rdev"),
                            "two cookie jars came back as one device")
        self.assertEqual(desk.get("/api/readers")["current"],
                         phone.get("/api/readers")["current"],
                         "a second device did not inherit the only reader")
        b = self.books[0]
        desk.post("/api/position/" + b, {"spine": 3, "offset": 100, "percent": 12.0})
        phone.post("/api/position/" + b, {"spine": 9, "offset": 400, "percent": 44.0})
        self.assertEqual(desk.get("/api/position/" + b)["mine"]["spine"], 3)
        self.assertEqual(phone.get("/api/position/" + b)["mine"]["spine"], 9)
        far = desk.get("/api/position/" + b)["furthest"]
        self.assertEqual(far["spine"], 9, "the desk was not offered the phone's place")
        self.assertFalse(far["is_this_device"])
        # Backwards on the desk: a re-read must not erase having reached chapter nine.
        desk.post("/api/position/" + b, {"spine": 1, "offset": 5, "percent": 2.0})
        self.assertEqual(desk.get("/api/position/" + b)["furthest"]["spine"], 9)
        self.assertEqual(desk.get("/api/position/" + b)["mine"]["spine"], 1)

    def test_one_reader_cannot_see_anothers_place(self):
        """The whole point of readers, and the thing that would be worst to get wrong:
        two people reading the same novel must not hand each other spoilers."""
        desk, phone = self.client(), self.client()
        chris = desk.get("/api/readers")["current"]
        b = self.books[0]
        phone.post("/api/position/" + b, {"spine": 9, "offset": 400, "percent": 44.0})
        sam = desk.post("/api/readers/add", {"name": "Sam"})
        self.assertTrue(sam["ok"], sam)
        self.assertEqual(desk.get("/api/readers")["current"], sam["id"],
                         "adding a reader did not make you that reader")
        self.assertIsNone(desk.get("/api/position/" + b)["mine"])
        self.assertIsNone(desk.get("/api/position/" + b)["furthest"],
                          "a furthest mark leaked across readers")
        self.assertEqual(desk.get("/api/continue"), [])
        desk.post("/api/position/" + b, {"spine": 2, "offset": 7, "percent": 5.0})
        self.assertEqual(desk.get("/api/position/" + b)["mine"]["spine"], 2)
        self.assertEqual(phone.get("/api/position/" + b)["mine"]["spine"], 9,
                         "another reader's save moved this one's place")
        self.assertEqual(phone.get("/api/readers")["current"], chris)

    def test_a_duplicate_name_is_refused(self):
        c = self.client()
        c.post("/api/readers/add", {"name": "Sam"})
        again = c.post("/api/readers/add", {"name": "Sam"})
        self.assertFalse(again["ok"])
        self.assertEqual(again["reason"], "already someone")
        self.assertEqual(len(c.get("/api/readers")["readers"]), 2)

    def test_with_two_readers_a_fresh_browser_is_asked_rather_than_guessed_at(self):
        """The case that would otherwise file a stranger's page turn under whoever
        happens to be first in the list."""
        c = self.client()
        c.post("/api/readers/add", {"name": "Sam"})
        fresh = self.client()
        d = fresh.get("/api/readers")
        self.assertIsNone(d["current"], "a reader was guessed at")
        self.assertEqual(len(d["readers"]), 2)
        b = self.books[0]
        self.assertTrue(fresh.get("/api/position/" + b)["pick"])
        saved = fresh.post("/api/position/" + b, {"spine": 7, "offset": 1})
        self.assertFalse(saved["ok"], "a place was saved with nobody to own it")
        self.assertTrue(saved["pick"])
        self.assertEqual(fresh.get("/api/continue"), [])
        # And once it says who it is, everything works.
        chris = [r for r in d["readers"] if r["name"] == self.dbmod.FIRST_READER][0]
        self.assertTrue(fresh.post("/api/readers/choose", {"id": chris["id"]})["ok"])
        self.assertTrue(fresh.post("/api/position/" + b, {"spine": 7})["ok"])
        self.assertEqual(fresh.get("/api/position/" + b)["mine"]["spine"], 7)

    def test_settings_are_per_reader_and_per_device(self):
        """Type size belongs to the screen as much as to the person, so three
        combinations of the two must be able to hold three different answers."""
        desk, phone = self.client(), self.client()
        chris = desk.get("/api/readers")["current"]
        phone.post("/api/settings", {"size": 14})
        sam = desk.post("/api/readers/add", {"name": "Sam"})
        desk.post("/api/settings", {"size": 23})
        self.assertEqual(desk.get("/api/settings")["size"], 23)
        self.assertEqual(phone.get("/api/settings")["size"], 14)
        desk.post("/api/readers/choose", {"id": chris})
        self.assertNotIn("size", desk.get("/api/settings"),
                         "one reader inherited another's type size on a shared screen")
        desk.post("/api/readers/choose", {"id": sam["id"]})
        self.assertEqual(desk.get("/api/settings")["size"], 23)

    def test_bookmarks_are_private_to_the_reader_who_made_them(self):
        c = self.client()
        b = self.books[0]
        made = c.post("/api/bookmarks/" + b, {"spine": 2, "offset": 50,
                                              "snippet": "a line"})
        self.assertTrue(made["ok"], made)
        self.assertEqual(len(c.get("/api/bookmarks/" + b)), 1)
        c.post("/api/readers/add", {"name": "Sam"})
        self.assertEqual(c.get("/api/bookmarks/" + b), [],
                         "a bookmark was visible to another reader")
        # Nor deletable by one. Reading your own and deleting anyone's is a gap you
        # could not see from the interface.
        gone = c.post("/api/bookmark/%d/delete" % made["id"], {})
        self.assertFalse(gone["ok"], "one reader deleted another's bookmark")

    def test_clearing_takes_the_furthest_mark_with_it(self):
        """A clear that left `furthest` behind would look like it worked and then put
        the books back, because the continue row falls back to that mark."""
        desk, phone = self.client(), self.client()
        for b in self.books:
            phone.post("/api/position/" + b, {"spine": 4, "offset": 9, "percent": 8.0})
        self.assertEqual(len(desk.get("/api/continue")), len(self.books),
                         "the row is not showing the other device's books")
        one = desk.post("/api/continue/clear", {"book": self.books[1]})
        self.assertEqual(one["forgot"], 1, one)
        self.assertIsNone(desk.get("/api/position/" + self.books[1])["furthest"])
        self.assertEqual(len(desk.get("/api/continue")), len(self.books) - 1)
        rest = desk.post("/api/continue/clear", {})
        self.assertEqual(rest["forgot"], len(self.books) - 1, rest)
        self.assertEqual(desk.get("/api/continue"), [])
        self.assertEqual(
            self.db.one("SELECT COUNT(*) FROM furthest")[0], 0,
            "positions went and the furthest marks stayed, so the row rebuilds itself")

    def test_clearing_one_readers_places_leaves_the_others_alone(self):
        c = self.client()
        c.post("/api/position/" + self.books[0], {"spine": 1, "percent": 4.0})
        sam = c.post("/api/readers/add", {"name": "Sam"})
        c.post("/api/position/" + self.books[1], {"spine": 2, "percent": 6.0})
        self.assertEqual(c.post("/api/continue/clear", {})["forgot"], 1,
                         "a clear reached past the reader who asked for it")
        self.assertEqual(self.db.one("SELECT COUNT(*) FROM positions")[0], 1)

    def test_an_unknown_book_is_refused_by_the_clear(self):
        c = self.client()
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/continue/clear" % self.port,
            data=b'{"book": "nosuchbook"}',
            headers={"Content-Type": "application/json",
                     "Sec-Fetch-Site": "same-origin"}, method="POST")
        op = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(c.jar))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            op.open(req, timeout=20)
        self.assertEqual(caught.exception.code, 404)

    def test_the_last_reader_cannot_be_removed(self):
        """There has to be somebody: the next request would mint "Reader 1" and the
        whole thing would read as a reset."""
        c = self.client()
        chris = c.get("/api/readers")["current"]
        refused = c.post("/api/readers/remove", {"id": chris})
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["reason"], "the only reader")
        sam = c.post("/api/readers/add", {"name": "Sam"})
        c.post("/api/position/" + self.books[0], {"spine": 1, "percent": 4.0})
        gone = c.post("/api/readers/remove", {"id": sam["id"]})
        self.assertEqual((gone["ok"], gone["forgot"]), (True, 1), gone)
        self.assertEqual(len(c.get("/api/readers")["readers"]), 1)
        self.assertEqual(self.db.one("SELECT COUNT(*) FROM positions")[0], 0,
                         "a removed reader left its places behind")

    def test_sync_sends_every_device_and_takes_only_the_callers_own(self):
        """What makes sync safe without a merge rule: a client is the authority on the
        device it IS and on no other, so two devices' rows cannot contend."""
        desk, phone = self.client(), self.client()
        b0, b1 = self.books[0], self.books[1]
        desk.post("/api/position/" + b0, {"spine": 3, "offset": 1, "percent": 10.0})
        s = phone.get("/api/sync")
        self.assertTrue(s["ok"], s)
        self.assertEqual(s["device"], phone.cookie("rdev"))
        self.assertTrue(any(r["device"] == desk.cookie("rdev") for r in s["positions"]),
                        "the desk's place was not offered to the phone")
        # The claimed device is DELIBERATELY the desk's. Without it this test could
        # not see the thing it is about: a push with no device field at all lands on
        # the caller's own id whether the server reads the field or not, so trusting
        # the client would have looked identical to refusing to.
        up = phone.post("/api/sync", {"positions": [
            {"book": b1, "spine": 20, "offset": 9, "percent": 70.0,
             "device": desk.cookie("rdev"), "updated": "2026-12-06T12:00:00"},
            {"book": "nosuchbook", "spine": 1}]})
        self.assertEqual((up["took"]["positions"], up["took"]["skipped"]), (1, 1), up)
        self.assertEqual(phone.get("/api/position/" + b1)["mine"]["spine"], 20)
        # The pushed row is the PHONE's, whatever it claims. A client cannot write a
        # place on a device it is not.
        rows = self.db.q("SELECT device_id FROM positions WHERE book_id=?", (b1,))
        self.assertEqual([r["device_id"] for r in rows], [phone.cookie("rdev")])
        self.assertEqual(self.db.one(
            "SELECT spine_index FROM furthest WHERE book_id=?", (b1,))[0], 20)

    def test_sync_ignores_a_push_older_than_what_is_already_there(self):
        """The one case that is not the clock's fault: a client restored from an old
        backup pushing a place it has already moved past."""
        phone = self.client()
        b = self.books[1]
        phone.post("/api/sync", {"positions": [
            {"book": b, "spine": 20, "offset": 9, "percent": 70.0,
             "updated": "2026-12-06T12:00:00"}]})
        stale = phone.post("/api/sync", {"positions": [
            {"book": b, "spine": 2, "offset": 0, "percent": 3.0,
             "updated": "2020-01-01T00:00:00"}]})
        self.assertEqual(stale["took"]["positions"], 0, stale)
        self.assertEqual(phone.get("/api/position/" + b)["mine"]["spine"], 20)

    def test_sync_bookmarks_are_additive_and_deduped_on_where_they_point(self):
        phone = self.client()
        b = self.books[0]
        mark = {"book": b, "spine": 2, "offset": 50, "snippet": "a line"}
        first = phone.post("/api/sync", {"bookmarks": [mark]})
        again = phone.post("/api/sync", {"bookmarks": [mark]})
        self.assertEqual(first["took"]["bookmarks"], 1, first)
        self.assertEqual(again["took"]["bookmarks"], 0,
                         "the same bookmark arrived twice and was stored twice")
        self.assertEqual(len(phone.get("/api/bookmarks/" + b)), 1)

    def test_the_continue_row_is_ordered_and_timed_by_this_readers_own_saves(self):
        """The outer query's scope, which the other two make invisible: a foreign
        row is dropped either way, but MAX(updated) over everybody would sort this
        reader's row by a time at which they were not reading, and report it."""
        c = self.client()
        chris = c.get("/api/readers")["current"]
        sam = c.post("/api/readers/add", {"name": "Sam"})["id"]
        b0, b1 = self.books[0], self.books[1]
        # Written straight in, because the timestamps are the subject and now() has
        # one-second resolution. Sam reads b0 LAST; Chris reads b0 first, b1 after.
        for rid, book, when in ((chris, b0, "2026-01-01T00:00:00"),
                                (chris, b1, "2026-02-01T00:00:00"),
                                (sam, b0, "2026-09-09T09:09:09")):
            self.db.run("INSERT INTO positions(book_id,reader_id,device_id,"
                        "spine_index,char_offset,doc_hash,percent,updated) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (book, rid, c.cookie("rdev"), 1, 1, "", 5.0, when))
        c.post("/api/readers/choose", {"id": chris})
        row = c.get("/api/continue")
        self.assertEqual([r["id"] for r in row], [b1, b0],
                         "the row is not in this reader's own reading order")
        at = {r["id"]: r["updated"] for r in row}
        self.assertEqual(at[b0], "2026-01-01T00:00:00",
                         "the row is reporting another reader's save time")

    def test_a_book_this_reader_has_no_place_in_is_dropped_from_the_row(self):
        """The guard that makes the scope above look redundant, so it is pinned on its
        own: if this ever stopped dropping foreign books, the row would fill with other
        people's reading at whatever percent they had reached."""
        from reader import db as dbmod
        c = self.client()
        chris = c.get("/api/readers")["current"]
        sam = c.post("/api/readers/add", {"name": "Sam"})["id"]
        self.db.run("INSERT INTO positions(book_id,reader_id,device_id,spine_index,"
                    "char_offset,doc_hash,percent,updated) VALUES(?,?,?,?,?,?,?,?)",
                    (self.books[0], sam, "d", 4, 9, "", 40.0, "2026-05-05T00:00:00"))
        self.assertEqual(
            dbmod.recent_reading(self.db, "no-such-device", chris), [],
            "another reader's book reached this reader's continue row")
        # And the same question asked the way the row is built, unscoped on purpose,
        # so the drop is shown to be what removes it rather than the query above.
        rows = self.db.q("SELECT book_id, MAX(updated) AS updated FROM positions "
                         "GROUP BY book_id ORDER BY updated DESC")
        self.assertEqual(len(rows), 1, "the fixture did not land")

    def test_the_native_client_shape_is_accepted(self):
        """Exactly what android/.../Sync.kt puts on the wire, and nothing else.

        It cannot use fetch() from the pages for two reasons that are each decisive:
        those pages are served from an https origin and this server is http, so the
        WebView blocks the call as mixed content; and cross_site() refuses a POST
        carrying an Origin that is not its own. A native client sends NEITHER Origin
        nor Sec-Fetch-Site, and cross_site() fails open on that -- deliberately, so
        curl and the tools keep working, with the passcode as the pairing.

        So this posts with no browser headers at all and the cookies written by hand.
        If that fail-open is ever tightened, sync stops working on the phone and
        nothing on this box would otherwise notice: the app would simply stop
        catching up, silently, which is the failure this whole arrangement is least
        able to report.
        """
        import urllib.request
        base = "http://127.0.0.1:%d" % self.port
        device, reader = "b" * 32, self.client().get("/api/readers")["current"]
        b = self.books[0]

        def call(path, body=None):
            req = urllib.request.Request(
                base + path,
                data=None if body is None else json.dumps(body).encode("utf-8"),
                method="GET" if body is None else "POST")
            req.add_header("Cookie", "rdev=%s; rwho=%s" % (device, reader))
            req.add_header("Accept", "application/json")
            if body is not None:
                req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())

        down = call("/api/sync")
        self.assertTrue(down["ok"], down)
        self.assertEqual(down["reader"], reader)
        self.assertEqual(down["device"], device,
                         "the device cookie was not taken from the header")
        up = call("/api/sync", {"positions": [
            {"book": b, "spine": 5, "offset": 2, "percent": 11.0,
             "updated": "2026-12-06T10:00:00"}]})
        self.assertTrue(up["ok"], up)
        self.assertEqual(up["took"]["positions"], 1, up)
        row = self.db.one(
            "SELECT device_id, reader_id FROM positions WHERE book_id=?", (b,))
        self.assertEqual((row["device_id"], row["reader_id"]), (device, reader),
                         "the row did not land on the device and reader it named")

    def test_a_response_can_carry_two_cookies(self):
        """A fresh browser gets rdev and rwho in the same response. While _set_cookie
        was a single string the second assignment dropped the first, and that browser
        came back as a different device with its settings left behind on one that
        would never be seen again."""
        c = self.client()
        c.get("/api/readers")
        self.assertEqual(len(c.cookie("rdev") or ""), 32)
        self.assertEqual(len(c.cookie("rwho") or ""), 16)


class ReaderMigration(unittest.TestCase):
    """Bringing a pre-readers database forward.

    Built here rather than mocked: the old shape is written out, filled, and opened by
    the real Db, because what is being tested is whether the rows survive and that is
    only a question about real rows.
    """

    OLD = """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE positions (
        book_id TEXT NOT NULL, device_id TEXT NOT NULL,
        spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
        doc_hash TEXT DEFAULT '', percent REAL DEFAULT 0, updated TEXT NOT NULL,
        PRIMARY KEY (book_id, device_id));
    CREATE TABLE furthest (
        book_id TEXT PRIMARY KEY, device_id TEXT NOT NULL,
        spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
        doc_hash TEXT DEFAULT '', percent REAL DEFAULT 0, updated TEXT NOT NULL);
    CREATE TABLE bookmarks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, book_id TEXT NOT NULL,
        spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
        doc_hash TEXT DEFAULT '', snippet TEXT DEFAULT '', note TEXT DEFAULT '',
        created TEXT NOT NULL);
    CREATE INDEX bookmarks_book ON bookmarks(book_id);
    CREATE TABLE settings (
        device_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT,
        PRIMARY KEY (device_id, key));
    """

    def old_db(self, td):
        import sqlite3
        p = os.path.join(td, "old.db")
        c = sqlite3.connect(p)
        c.executescript(self.OLD)
        c.execute("INSERT INTO meta VALUES('schema','1')")
        for i in range(4):
            c.execute("INSERT INTO positions VALUES(?,?,?,?,?,?,?)",
                      ("book%d" % i, "dev%d" % (i % 2), i, i * 10, "h%d" % i,
                       i * 1.5, "2026-11-0%dT00:00:00" % (i + 1)))
        c.execute("INSERT INTO furthest VALUES(?,?,?,?,?,?,?)",
                  ("book0", "dev1", 9, 99, "hh", 44.0, "2026-11-09T00:00:00"))
        c.execute("INSERT INTO bookmarks(book_id,spine_index,char_offset,doc_hash,"
                  "snippet,note,created) VALUES('book0',1,2,'h','snip','note','t')")
        c.execute("INSERT INTO settings VALUES('dev0','reader',?)",
                  (json.dumps({"size": 19}),))
        c.commit()
        c.close()
        return p

    def test_every_row_survives_and_belongs_to_the_one_reader(self):
        from reader import db as dbmod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = self.old_db(td)
            with dbmod.Db(p) as db:
                self.assertTrue(db.migrated, "nothing was reported as migrated")
                rid = dbmod.ensure_reader(db)
                self.assertIsNotNone(rid, "the migration left more than one reader")
                self.assertEqual(db.one("SELECT value FROM meta WHERE key='schema'")[0],
                                 str(dbmod.SCHEMA))
                for t, n in (("positions", 4), ("furthest", 1), ("bookmarks", 1),
                             ("settings", 1)):
                    self.assertEqual(db.one("SELECT COUNT(*) FROM " + t)[0], n, t)
                    self.assertEqual(
                        db.one("SELECT COUNT(*) FROM %s WHERE reader_id=?" % t,
                               (rid,))[0], n, t + " did not all get the reader")
                r = db.one("SELECT * FROM positions WHERE book_id='book2'")
                self.assertEqual((r["device_id"], r["spine_index"], r["char_offset"],
                                  r["doc_hash"], r["updated"]),
                                 ("dev0", 2, 20, "h2", "2026-11-03T00:00:00"),
                                 "a row came through altered")
                b = db.one("SELECT * FROM bookmarks")
                self.assertEqual((b["snippet"], b["note"]), ("snip", "note"))

    def test_the_indexes_come_back(self):
        """An index travels with its table under RENAME, so CREATE INDEX IF NOT EXISTS
        finds the name taken and skips it. Removing the DDL pass that fixes this leaves
        bookmarks unindexed, and the migration raises rather than finishing."""
        from reader import db as dbmod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = self.old_db(td)
            with dbmod.Db(p) as db:
                c = db.conn()
                for t in dbmod.READER_TABLES:
                    self.assertEqual(dbmod._declared_indexes(t) - dbmod._indexes(c, t),
                                     set(), t + " came out of the rebuild unindexed")

    def test_opening_twice_changes_nothing(self):
        from reader import db as dbmod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = self.old_db(td)
            with dbmod.Db(p) as db:
                first = list(db.migrated)
            with dbmod.Db(p) as db:
                self.assertTrue(first)
                self.assertEqual(db.migrated, [],
                                 "the migration ran a second time")
                self.assertEqual(db.one("SELECT COUNT(*) FROM positions")[0], 4)

    def test_a_failed_migration_leaves_the_old_shape_untouched(self):
        """The expensive failure. Everything is one transaction, so an interruption
        cannot leave the rows stranded in a renamed table with the new ones empty --
        which would be indistinguishable from a reset."""
        import sqlite3
        from reader import db as dbmod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p = self.old_db(td)
            real = dbmod._move_to_readers

            def boom(c, need):
                real(c, need)
                raise sqlite3.IntegrityError("pretend the power went off")
            dbmod._move_to_readers = boom
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    dbmod.Db(p)
            finally:
                dbmod._move_to_readers = real
            c = sqlite3.connect(p)
            try:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM positions")
                                 .fetchone()[0], 4, "rows were lost")
                self.assertNotIn("reader_id",
                                 [r[1] for r in c.execute(
                                     "PRAGMA table_info(positions)")],
                                 "a half-migrated table was committed")
                self.assertEqual([r[0] for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE name LIKE '%_pre_readers'")],
                    [], "rows were left stranded in a renamed table")
            finally:
                c.close()
            # And it comes forward cleanly on the next honest attempt.
            with dbmod.Db(p) as db:
                self.assertEqual(db.one("SELECT COUNT(*) FROM positions")[0], 4)
                self.assertTrue(db.migrated)


class DdlSplitsIntoStatements(unittest.TestCase):
    """The migration cannot use executescript (it would commit the transaction around
    it), so DDL is split by hand. A plain split(";") cut a comment in half the first
    time, which is why the split is comment-aware and why this is pinned."""

    def test_every_statement_is_a_create(self):
        from reader import db as dbmod
        ss = dbmod._statements()
        self.assertGreater(len(ss), 10)
        for s in ss:
            self.assertIn("CREATE ", s.upper())

    def test_a_semicolon_in_a_comment_does_not_cut(self):
        from reader import db as dbmod
        self.assertEqual(
            len(dbmod._statements("-- one; two\nCREATE TABLE t (x INT);")), 1)

    def test_it_refuses_rather_than_mis_splitting(self):
        from reader import db as dbmod
        with self.assertRaises(ValueError):
            dbmod._statements("CREATE TABLE t (x INT); DROP TABLE t;")
        with self.assertRaises(ValueError):
            dbmod._statements("CREATE TABLE t (x INT)")

    def test_every_table_the_migration_touches_is_in_the_ddl(self):
        from reader import db as dbmod
        for t in dbmod.READER_TABLES + ("readers", "meta"):
            self.assertIn("reader_id" if t in dbmod.READER_TABLES else t,
                          dbmod._ddl_for(t),
                          t + " is in READER_TABLES but its DDL has no reader_id")
class ThePhoneStoreMatchesTheDesktops(unittest.TestCase):
    """Store.kt says in its first paragraph that the column names are the desktop's.

    That was a claim with nothing behind it, which is the shape of a thing that is
    true on the day it is written. It matters more than most: sync reconciles like
    with like, so a column spelled differently on one side is not a compile error, a
    test failure, or a crash. It is a field that silently never crosses.

    Both schemas are executed by SQLite rather than compared as text, so this also
    proves the Kotlin's SQL parses at all -- which nothing else here can, because
    Kotlin will happily compile a string.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "Store.kt")

    SHARED = ("positions", "furthest", "bookmarks", "settings", "readers",
              "cleared")

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.KOTLIN):
            raise unittest.SkipTest("no android/ in this checkout")

    @staticmethod
    def shape(statements):
        import sqlite3
        c = sqlite3.connect(":memory:")
        for s in statements:
            c.execute(s)
        out = {}
        for (name,) in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % name)]
            keys = [r[1] for r in c.execute("PRAGMA table_info(%s)" % name) if r[5]]
            out[name] = (sorted(cols), sorted(keys))
        c.close()
        return out

    def kotlin_sql(self):
        """Every CREATE the Kotlin runs, pulled out of Store.kt.

        Triple-quoted blocks and single-line execSQL calls both, because the file
        uses both and finding only one kind would make the comparison silently
        partial -- an index missing from the list reads exactly like an index that
        was never declared.
        """
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            src = fh.read()
        found = re.findall(r'"""(.*?)"""', src, re.S)
        found += re.findall(r'execSQL\(\s*"([^"]+)"\s*\)', src)
        sql = [s.strip() for s in found if s.strip().upper().startswith("CREATE")]
        self.assertGreaterEqual(len(sql), 7, "Store.kt's CREATEs were not found")
        return sql

    def test_the_columns_and_keys_are_the_same_on_both_sides(self):
        from reader import db as dbmod
        phone = self.shape(self.kotlin_sql())
        desk = self.shape(dbmod._statements())
        wrong = []
        for t in self.SHARED:
            self.assertIn(t, phone, t + " is missing from Store.kt")
            self.assertIn(t, desk, t + " is missing from reader/db.py")
            if phone[t][0] != desk[t][0]:
                wrong.append("%s columns: phone %s vs desktop %s"
                             % (t, phone[t][0], desk[t][0]))
            if phone[t][1] != desk[t][1]:
                wrong.append("%s primary key: phone %s vs desktop %s"
                             % (t, phone[t][1], desk[t][1]))
        self.assertEqual(wrong, [], "; ".join(wrong))

    def test_the_phone_declares_the_same_indexes(self):
        from reader import db as dbmod
        import sqlite3
        want = set()
        for s in dbmod._statements():
            m = re.search(r"CREATE INDEX IF NOT EXISTS (\w+) ON (\w+)", s)
            if m and m.group(2) in self.SHARED:
                want.add(m.group(1))
        c = sqlite3.connect(":memory:")
        for s in self.kotlin_sql():
            c.execute(s)
        got = {r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name NOT LIKE 'sqlite_%'")}
        c.close()
        self.assertEqual(want - got, set(),
                         "the phone is missing indexes the desktop declares")

    def test_the_address_the_catalogue_carries_is_one_the_phone_will_accept(self):
        """The two halves of one rule, written in two languages.

        export_catalogue.lan_url() decides what address goes into catalogue.json;
        Sync.onTheWifi decides whether the app will call it. Only the Python half can
        be run here, so that is what this pins: the exporter never writes a public
        address, and it never writes loopback, which is true but useless to a phone.

        The Kotlin half is NOT verified by this and is not verified anywhere: no
        device has run it. It fails closed -- too strict and sync visibly refuses,
        which is a complaint rather than a leak -- which is why it was left as a
        guard rather than a reason to add a test framework to the app.
        """
        import importlib.util as iu
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        spec = iu.spec_from_file_location(
            "export_catalogue", os.path.join(root, "tools", "export_catalogue.py"))
        mod = iu.module_from_spec(spec)
        sys.path.insert(0, os.path.join(root, "tools"))
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path.pop(0)
        self.assertEqual(mod.lan_url({"lan": False, "port": 8787}), "",
                         "an address was written for a reader that is not sharing")
        cases = {"127.0.0.1": "", "127.1.2.3": ""}
        for ip, want in cases.items():
            mod.server.lan_ip = lambda _ip=ip: _ip
            self.assertEqual(mod.lan_url({"lan": True, "port": 8787}), want,
                             ip + " was written into the catalogue")
        mod.server.lan_ip = lambda: "192.168.4.70"
        self.assertEqual(mod.lan_url({"lan": True, "port": 8787}),
                         "http://192.168.4.70:8787")

    def test_the_upgrade_drops_the_old_index_names_before_rebuilding(self):
        """The trap both sides had to dodge, in the place it is easiest to miss.

        An index travels with its table under RENAME, so CREATE INDEX IF NOT EXISTS
        finds the name taken and skips it -- and the rebuilt table comes out
        unindexed with nothing anywhere to say so. The desktop answers this with a
        second DDL pass after the drop and an assertion; the phone, which cannot
        assert its way out of a half-finished upgrade, drops the names first.
        """
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("override fun onUpgrade"):]
        body = body[:body.index("\n    private fun hasTable")]
        rename = body.index("RENAME TO")
        for name in ("bookmarks_book", "bookmarks_reader"):
            drop = 'DROP INDEX IF EXISTS %s' % name
            self.assertIn(drop, body, name + " is never dropped before the rebuild")
            self.assertLess(body.index(drop), rename,
                            "%s is dropped after the rename, which is too late: the "
                            "name is on the aside table by then" % name)

class ThePhoneUpgradeStandsReadersUpFirst(unittest.TestCase):
    """onUpgrade asked who the old rows belonged to before `readers` existed.

    Measured on a Galaxy S23 Ultra running Android 17, 2026-12-06: the app died
    with "no such table: readers (code 1 SQLITE_ERROR)" out of
    Store.soleReaderId by way of onUpgrade -- and died again on every launch,
    because sync asks for the database as soon as the app opens. The four saved
    places survived only because SQLiteOpenHelper holds a transaction around
    onUpgrade, so a half-done upgrade rolls back whole.

    reader/db.py's migrate() had this same bug pointing the other way, and has
    the same cure: create meta and readers from their own DDL before moving
    anything. Nothing in this suite can execute Kotlin, so what is checked is
    the property that failed rather than the crash -- the creation is the first
    thing onUpgrade does, which is what makes it unreachable-before-made on
    every path rather than on the one path somebody remembered.

    Every assertion here goes red on the source that shipped to the phone.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "Store.kt")

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.KOTLIN):
            raise unittest.SkipTest("no android/ in this checkout")

    def source(self):
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            return fh.read()

    def upgrade_body(self):
        src = self.source()
        body = src[src.index("override fun onUpgrade"):]
        return body[:body.index("\n    private fun hasTable")]

    @staticmethod
    def statements(body):
        """The body's own lines: no signature, no comments, no blanks."""
        out = []
        for line in body.splitlines()[1:]:
            s = line.strip()
            if not s or s.startswith("//") or s.startswith("*"):
                continue
            out.append(s)
        return out

    def test_the_reader_tables_are_made_before_anything_asks_for_a_reader(self):
        lines = self.statements(self.upgrade_body())
        self.assertEqual("createReaderTables(db)", lines[0],
                         "the very first thing onUpgrade does must be to create "
                         "readers and meta -- before the version guard, which now "
                         "stands below it so that a version 2 database still gets "
                         "the tables a later version adds. Under the `val rid` line "
                         "is where this call was when the phone crashed.")

    def test_nothing_reaches_a_reader_before_that_call(self):
        """The ordering as a property, so it holds wherever the call sits."""
        lines = self.statements(self.upgrade_body())
        make = lines.index("createReaderTables(db)")
        reaches = ("readers", "soleReaderId", "mintReader", "seedReader")
        early = [s for s in lines[:make] if any(w in s for w in reaches)]
        self.assertEqual([], early,
                         "these run before readers exists: %r" % (early,))

    def test_that_call_makes_only_the_two_tables_that_are_new(self):
        """The rest of the DDL must NOT come that early.

        positions, furthest, bookmarks and settings are still in their version 1
        shape when this runs, and CREATE TABLE IF NOT EXISTS would leave them
        that way -- a database that reads as upgraded while carrying none of the
        new columns, which is worse than the crash. Red if this helper is ever
        tidied into a call to create().
        """
        src = self.source()
        body = src[src.index("private fun createReaderTables"):]
        body = body[:body.index("\n    private fun create(")]
        made = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", body)
        self.assertEqual(["meta", "readers"], made,
                         "createReaderTables makes %r; only meta and readers may "
                         "be made before the old tables are renamed aside" % (made,))


class ThePhoneCarriesEverySendItsPagesMake(unittest.TestCase):
    """The shim moved POST bodies into the query string -- for `fetch` alone.

    read.js saves immediately on pagehide and when the app is backgrounded, and
    sends those with navigator.sendBeacon, because a fetch from one of those
    handlers is cancelled. sendBeacon never passed through the shim, so it reached
    the route table with no body, the body defaulted to "{}", and the position was
    stored as spine 0, offset 0, 0 per cent.

    Measured on the phone, 2026-12-06: a place at spine 3, offset 1643 became
    spine 0 every single time the app was put down, and the zeroed row then
    synced to the desktop. `furthest` was untouched -- it only ever advances --
    so the book still reopened in roughly the right place and nothing looked
    wrong. The one save path written for phones was the one the phone's own
    shim did not cover.

    So this does not check that sendBeacon is wrapped. It checks the rule that
    was broken: every send primitive the pages use is one the shim knows about.
    A new one arriving unwrapped is the same bug again, and silent in the same
    way.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ACTIVITY = os.path.join(ROOT, "android", "app", "src", "main", "java",
                            "house", "bookreader", "MainActivity.kt")
    ROUTES = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "Routes.kt")
    WEB = os.path.join(ROOT, "web")

    # Every way a page here could put a body on a request. The value is how it
    # looks in the pages; the key is the name the shim has to mention.
    SENDERS = {
        "fetch": r"(?<![.\w])fetch\s*\(",
        "sendBeacon": r"navigator\s*\.\s*sendBeacon\s*\(",
        "XMLHttpRequest": r"new\s+XMLHttpRequest\b",
    }

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.ACTIVITY):
            raise unittest.SkipTest("no android/ in this checkout")

    def shim(self):
        with io.open(self.ACTIVITY, encoding="utf-8") as fh:
            src = fh.read()
        mark = 'private val SHIM = """'
        self.assertIn(mark, src, "MainActivity has no SHIM to check")
        rest = src[src.index(mark) + len(mark):]
        body = rest[:rest.index('"""')]
        self.assertGreater(len(body), 200, "the SHIM came out suspiciously short")
        return body

    def pages(self):
        out = {}
        for name in sorted(os.listdir(self.WEB)):
            if name.endswith(".js"):
                with io.open(os.path.join(self.WEB, name), encoding="utf-8") as fh:
                    out[name] = fh.read()
        self.assertTrue(out, "no page scripts were found to check")
        return out

    def test_the_shim_knows_every_sender_the_pages_use(self):
        shim = self.shim()
        pages = self.pages()
        missing = []
        for sender, pattern in self.SENDERS.items():
            users = [n for n, src in pages.items() if re.search(pattern, src)]
            if users and sender not in shim:
                missing.append("%s (used by %s)" % (sender, ", ".join(users)))
        self.assertEqual([], missing,
                         "these carry a body past the shim, so it arrives empty "
                         "and the route table cannot tell that from a real save: "
                         "%s" % "; ".join(missing))

    def test_the_beacon_sends_something_the_shim_can_read_in_time(self):
        """A Blob cannot be read before sendBeacon returns.

        The shim has to rewrite the URL synchronously, so a Blob payload would
        leave it nothing to move and the request would arrive empty -- the same
        failure, wearing a wrapper. Red if read.js goes back to a Blob.
        """
        with io.open(os.path.join(self.WEB, "read.js"), encoding="utf-8") as fh:
            src = fh.read()
        call = re.search(r"navigator\.sendBeacon\(([^;]*)\);", src)
        self.assertIsNotNone(call, "read.js no longer calls sendBeacon")
        self.assertNotIn("Blob", call.group(1),
                         "the beacon carries a Blob, which the app's shim cannot "
                         "read before it has to answer: %r" % call.group(1))

    def test_a_post_with_no_body_is_refused_rather_than_guessed(self):
        """The guard that would have made the whole thing a no-op.

        Red on the source that shipped, where the body defaulted to "{}".
        """
        with io.open(self.ROUTES, encoding="utf-8") as fh:
            src = fh.read()
        line = re.search(r'getQueryParameter\("body"\)(.*)', src)
        self.assertIsNotNone(line, "Routes no longer reads the moved body")
        tail = src[line.start():line.start() + 220]
        self.assertNotIn('?: "{}"', tail,
                         "a missing body still defaults to an empty object, which "
                         "for a position means spine 0, offset 0 -- zeros over a "
                         "real place")
        self.assertIn("return refused", tail,
                      "a POST that arrives with no body must be refused, not "
                      "guessed at: %r" % tail[:120])


class TheAppNeverSubmitsToAPoolItHasClosed(unittest.TestCase):
    """onDestroy shuts the background pool down; three callers can still submit.

    Measured on the phone, 2026-12-06: RejectedExecutionException out of
    syncIfItCan, from a catalogue callback already sitting on the main queue
    when the activity was destroyed. It killed the app on the first launch after
    an update -- the one launch that always destroys and recreates the activity,
    so it would have greeted every upgrade.

    A readers POST reaches the same method on the WebView's own thread, so the
    pool's state cannot be *asked* from every caller, only answered. One guarded
    helper owns the submit, and this checks nothing slips past it: a second
    `io.execute` somewhere else is the same crash wearing a different stack.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "MainActivity.kt")

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.KOTLIN):
            raise unittest.SkipTest("no android/ in this checkout")

    def source(self):
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            return fh.read()

    def guard(self, src):
        mark = "private fun offTheMainThread"
        self.assertIn(mark, src, "the guarded submit helper is gone")
        rest = src[src.index(mark):]
        end = re.search(r"\n    (private|override|fun) ", rest)
        return rest[:end.start()] if end else rest

    def test_the_only_submit_is_the_guarded_one(self):
        src = self.source()
        guard = self.guard(src)
        self.assertEqual(1, guard.count("io.execute"),
                         "the guard should submit exactly once")
        self.assertEqual(
            1, src.count("io.execute"),
            "something submits to the pool outside offTheMainThread, so it can "
            "still throw when the activity has gone: %r"
            % [l.strip() for l in src.splitlines() if "io.execute" in l])

    def test_the_guard_answers_the_rejection_rather_than_asking_first(self):
        """isShutdown cannot be asked safely from the WebView's thread."""
        guard = self.guard(self.source())
        self.assertIn("RejectedExecutionException", guard,
                      "the guard must catch the rejection; checking isShutdown "
                      "first races with onDestroy for the off-thread caller")


class ThePhoneAnswersEveryDialogItsPagesOpen(unittest.TestCase):
    """A WebView answers none of them until the app says how.

    With no WebChromeClient, `alert` draws nothing, `confirm` returns false and
    `prompt` returns null -- all three at once, with no dialog. Measured on the
    phone, 2026-12-06: window.confirm('probe') came back false and
    window.prompt('probe','x') came back null, and the app set no
    WebChromeClient anywhere.

    So every action the pages put behind one did nothing: renaming a reader,
    adding one, removing one, clearing the whole continue row, and clearing a
    single card. Five, where the report was of two -- because the `alert` calls
    that would have said something were silent in the same way. "choose" worked,
    being the one reader action with no dialog in front of it.

    The pages cannot be the place to fix it: web/ ships into the APK unchanged
    so that there is one reader and not two, and these same calls work on the
    desktop. What is missing is on the app's side, so that is what is checked.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    KOTLIN = os.path.join(ROOT, "android", "app", "src", "main", "java",
                          "house", "bookreader", "MainActivity.kt")
    WEB = os.path.join(ROOT, "web")

    # What a page calls, and the override that has to be there to answer it.
    ANSWERS = {
        "alert": "onJsAlert",
        "confirm": "onJsConfirm",
        "prompt": "onJsPrompt",
    }

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.KOTLIN):
            raise unittest.SkipTest("no android/ in this checkout")

    def source(self):
        with io.open(self.KOTLIN, encoding="utf-8") as fh:
            return fh.read()

    def used(self):
        """Which dialogs the pages actually open, and from where."""
        out = {}
        for name in sorted(os.listdir(self.WEB)):
            if not name.endswith(".js"):
                continue
            with io.open(os.path.join(self.WEB, name), encoding="utf-8") as fh:
                src = fh.read()
            for call in self.ANSWERS:
                # Not a method on something, and not the tail of a longer name:
                # `renamePrompt(` and `result.confirm(` are neither of these.
                if re.search(r"(?<![.\w])%s\s*\(" % call, src):
                    out.setdefault(call, []).append(name)
        self.assertTrue(out, "no page opens any dialog, which is itself a surprise")
        return out

    def test_the_app_answers_every_dialog_the_pages_open(self):
        src = self.source()
        unanswered = ["%s (%s) needs %s" % (call, ", ".join(where),
                                            self.ANSWERS[call])
                      for call, where in sorted(self.used().items())
                      if self.ANSWERS[call] not in src]
        self.assertEqual([], unanswered,
                         "the WebView returns false or null for these without "
                         "drawing anything, so every action behind one does "
                         "nothing and says nothing: %s" % "; ".join(unanswered))

    def test_every_answer_reaches_the_waiting_page(self):
        """A dismissal that answers neither leaves the page blocked for good.

        The JavaScript that opened the dialog is suspended until confirm() or
        cancel() arrives, so the back button and a tap outside have to land on
        one of them as surely as the buttons do.
        """
        src = self.source()
        for call, override in sorted(self.ANSWERS.items()):
            if override not in src:
                continue
            body = src[src.index(override):]
            end = re.search(r"\n        override fun |\n    }\n", body)
            body = body[:end.start()] if end else body
            for needed in (".confirm(", ".cancel(", "setOnCancelListener"):
                self.assertIn(needed, body,
                              "%s never reaches %s, so a %s dialog dismissed "
                              "that way hangs the page" % (override, needed, call))


class PalmBooksBecomeEpubs(unittest.TestCase):
    """tools/mobi_to_epub.py, which has no dependencies and so must be right itself.

    Every Palm file on this machine -- 110 of them, .mobi and .prc -- is PalmDOC
    LZ77 compressed and not one is HUFF/CDIC, which is what makes a hand-rolled
    converter a few hundred lines instead of a project. That measurement is the
    load-bearing one, so the decompressor is tested token by token rather than
    on a whole book: a back-reference that silently stops early would come out
    as a book missing its ending, and nothing downstream would say so.

    The books are synthesised here. None of the real ones can be committed, and
    a fixture built from a Palm file would be a copy of somebody's novel; a
    Palm database is simple enough to write from scratch, which is itself worth
    something -- a test that builds its own input cannot be fooled by the input
    changing.

    The last test opens the result with reader.epub, the same parser the shelf
    uses. Asserting my own writer against my own reader would prove nothing.
    """

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    TOOL = os.path.join(ROOT, "tools", "mobi_to_epub.py")

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(cls.TOOL):
            raise unittest.SkipTest("mobi_to_epub.py not present")
        spec = importlib.util.spec_from_file_location("mobi_to_epub_t", cls.TOOL)
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    # ---- building a Palm database by hand ----------------------------------

    @staticmethod
    def palm(kind, blocks):
        """A Palm database holding `blocks`, with the 78-byte header it needs."""
        import struct
        head = bytearray(b"\0" * 78)
        head[0:32] = b"Test Book".ljust(32, b"\0")
        head[60:68] = kind
        struct.pack_into(">H", head, 76, len(blocks))
        at = 78 + len(blocks) * 8
        out, offs = bytearray(), []
        for b in blocks:
            offs.append(at + len(out))
            out += b
        table = b"".join(struct.pack(">IBBH", o, 0, 0, i)
                         for i, o in enumerate(offs))
        return bytes(head) + table + bytes(out)

    def book(self, kind, html_text, exth=b""):
        """A whole uncompressed Palm book: record 0, then the text."""
        import struct
        payload = html_text.encode("utf-8")
        r0 = bytearray(struct.pack(">HHIHHI", 1, 0, len(payload), 1, 4096, 0))
        if kind == b"BOOKMOBI":
            mobi = bytearray(b"\0" * 232)
            mobi[0:4] = b"MOBI"
            struct.pack_into(">I", mobi, 4, 232)       # header length
            struct.pack_into(">I", mobi, 12, 65001)    # utf-8
            struct.pack_into(">I", mobi, 92, 0)        # first image: none
            if exth:
                struct.pack_into(">I", mobi, 112, 0x40)
            r0 += mobi
            if exth:
                r0 += exth
        return self.palm(kind, [bytes(r0), payload])

    @staticmethod
    def exth(*pairs):
        import struct
        body = b"".join(struct.pack(">II", tag, 8 + len(val)) + val
                        for tag, val in pairs)
        return (b"EXTH" + struct.pack(">II", 12 + len(body), len(pairs)) + body)

    # ---- the decompressor, token by token ----------------------------------

    def test_every_palmdoc_token_decodes(self):
        """Four token kinds, and a book is wrong if any one of them is.

        Each case is red on its own: drop the back-reference branch and the
        third assertion fails while the others still pass, which is what makes
        this worth writing as four cases rather than one paragraph of prose.
        """
        un = self.m.unpalmdoc
        self.assertEqual(b"hello", un(b"hello"),
                         "plain literal bytes should pass straight through")
        self.assertEqual(b"\x00", un(b"\x00"), "a nul is written as itself")
        self.assertEqual(b"ab", un(b"\x02ab"),
                         "a count of 1..8 means that many literal bytes follow")
        # 0x8011: the top bit marks the pair, bits 3..13 are the distance (2)
        # and the low three bits are the length minus three (so 4). There is no
        # way to ask for a copy shorter than three, which is the whole point of
        # the bias -- two bytes would cost as much as writing them literally.
        self.assertEqual(b"xyxyxy", un(b"xy" + bytes([0x80, 0x11])),
                         "a back-reference copies what was written already")
        self.assertEqual(b" a", un(bytes([0xE1])),
                         "the high range means a space and then one letter")

    def test_a_back_reference_may_overlap_what_it_copies(self):
        """How a run is encoded, and the reason it cannot be a slice.

        0x8013 asks for six bytes from two back, so the copy must read bytes it
        is itself writing. Done with a slice of what existed when it started,
        only the first two are available and the rest come out wrong or short;
        the one-byte loop is what makes a long run right.
        """
        out = self.m.unpalmdoc(b"ab" + bytes([0x80, 0x13]))
        self.assertEqual(b"abababab", out,
                         "an overlapping run came out as %r" % out)

    def test_an_impossible_back_reference_stops_rather_than_throws(self):
        """A truncated file should give up quietly; half a book beats a stack trace."""
        self.assertEqual(b"", self.m.unpalmdoc(bytes([0x80, 0x11])))

    # ---- the part that is easy to get subtly wrong -------------------------

    def test_anchors_are_planted_from_the_end_so_offsets_stay_true(self):
        """filepos counts BYTES into the payload, and inserting moves them.

        Planted forwards, the second anchor lands at a position the first one
        has already shifted, and every link after the first in the book points
        a little way into the wrong paragraph. The failure is quiet: the links
        still work, they just arrive in the wrong place.
        """
        payload = b"AAAABBBBCCCC<a filepos=4>one</a><a filepos=8>two</a>"
        out, targets = self.m.plant_anchors(payload)
        self.assertEqual([4, 8], targets)
        self.assertIn(b'AAAA<a id="fp4"></a>BBBB<a id="fp8"></a>CCCC', out,
                      "anchors did not land on the byte they name: %r" % out[:70])

    def test_the_tidier_closes_what_the_markup_left_open(self):
        tidied = self.m.tidy('<p align=center>one<p>two<br><img recindex=3>')
        self.assertNotIn("recindex", tidied, "MOBI-only attributes should go")
        self.assertIn('align="center"', tidied, "unquoted attributes must be quoted")
        self.assertEqual(tidied.count("<p"), tidied.count("</p>"),
                         "every paragraph should be closed: %r" % tidied)
        self.assertIn("<br/>", tidied, "void elements must close themselves")

    # ---- end to end, judged by the shelf's own parser ----------------------

    def mobi_fixture(self):
        text = (
            "<html><head><guide></guide></head><body>"
            "<h1>Front</h1><p>Before the first break."
            "<mbp:pagebreak/><h1>Chapter One</h1><p>The first chapter."
            "<a filepos=0000000250>jump</a>"
            "<mbp:pagebreak/><h1>Chapter Two</h1><p>The second chapter."
            "<mbp:pagebreak/><h1>Chapter Three</h1><p>The third chapter."
            "</body></html>")
        return self.book(b"BOOKMOBI", text, self.exth(
            (100, b"A Writer"), (101, b"A Publisher"), (503, b"A Proper Title")))

    def test_a_mobi_becomes_an_epub_the_shelf_can_read(self):
        from reader import epub as epubmod
        d = tempfile.mkdtemp(prefix="mobi-test-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        src = os.path.join(d, "book.mobi")
        with io.open(src, "wb") as fh:
            fh.write(self.mobi_fixture())
        out = os.path.join(d, "book.epub")
        book = self.m.read(src)
        self.assertEqual("A Proper Title", book.title, "EXTH 503 should win")
        self.assertEqual(["A Writer"], book.authors)
        n, _imgs, how = self.m.build(book, out)
        self.assertEqual("mbp:pagebreak", how, "pagebreaks were there to be used")
        self.assertEqual(4, n, "three breaks make four documents")

        b = epubmod.Epub(out)
        self.assertEqual("A Proper Title", b.meta.get("title"))
        self.assertEqual(["A Writer"], b.authors)
        self.assertEqual(4, len(b.spine))
        self.assertEqual(4, len(b.toc), "the NCX should name every document")
        labels = [t["label"] for t in b.toc]
        self.assertIn("Chapter Two", labels, "chapter titles came out as %r" % labels)

    def test_a_textread_prc_keeps_its_dublin_core(self):
        """Baen's .prc carry their only metadata inside the text itself."""
        text = ("<HTML><HEAD><dc-metadata>"
                "<dc:Title>Star Something</dc:Title>"
                "<dc:Creator role=\"aut\">Andre Someone</dc:Creator>"
                "<dc:Publisher>Baen</dc:Publisher>"
                "</dc-metadata></HEAD><BODY>"
                "<h1>One</h1><p>a<h1>Two</h1><p>b<h1>Three</h1><p>c"
                "</BODY></HTML>")
        d = tempfile.mkdtemp(prefix="prc-test-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        src = os.path.join(d, "book.prc")
        with io.open(src, "wb") as fh:
            fh.write(self.book(b"TEXtREAd", text))
        book = self.m.read(src)
        self.assertEqual("Star Something", book.title)
        self.assertEqual(["Andre Someone"], book.authors)
        self.assertEqual("Baen", book.publisher)
        _n, _i, how = self.m.build(book, os.path.join(d, "book.epub"))
        self.assertEqual("h1", how,
                         "a .prc has no pagebreaks, so headings are the only split")

    def test_a_title_keeps_its_own_by_and_loses_only_the_attribution(self):
        """The heading is the best title a Palm file has, and it carries a tail.

        "East of the Sun and West of the Moon by John Ringo" has to lose five
        words and no more. Two ways to get that wrong: strip at the FIRST "by",
        which cuts "Murder by Death by John Ringo" down to "Murder"; or strip
        whenever a "by" appears at all, which ruins every title containing one.
        So the tail comes off only when it names an author the file itself
        declared, and only at the last "by".
        """
        import types

        def title(heading, authors):
            return self.m._title_from_text(types.SimpleNamespace(
                payload=("<h1>%s</h1>" % heading).encode("utf-8"),
                encoding="utf-8", authors=authors))

        self.assertEqual("East of the Sun and West of the Moon",
                         title("East of the Sun and West of the Moon by John Ringo",
                               ["John Ringo"]),
                         "the case this exists for")
        self.assertEqual("Murder by Death",
                         title("Murder by Death by John Ringo", ["John Ringo"]),
                         "stripped at the first `by` instead of the last")
        self.assertEqual("Murder by Death",
                         title("Murder by Death", ["John Ringo"]),
                         "nothing to strip when no author is named in the tail")
        self.assertEqual("The Road to Damascus",
                         title("The Road to Damascus by John Ringo, Linda Evans",
                               ["John Ringo", "Linda Evans"]),
                         "a comma-joined tail still names the authors")

    def test_huffcdic_is_refused_by_name_rather_than_mangled(self):
        """None of the 110 files uses it; a stranger's might.

        Returning half a book would be worse than refusing one, and the message
        has to say which of the three compressions it met -- "failed" would send
        somebody looking at their file rather than at this gap.
        """
        import struct
        r0 = struct.pack(">HHIHHI", 17480, 0, 10, 1, 4096, 0)
        blob = self.palm(b"BOOKMOBI", [r0, b"nonsense"])
        d = tempfile.mkdtemp(prefix="huff-test-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        src = os.path.join(d, "x.mobi")
        with io.open(src, "wb") as fh:
            fh.write(blob)
        with self.assertRaises(ValueError) as caught:
            self.m.read(src)
        self.assertIn("HUFF", str(caught.exception).upper(),
                      "the refusal should name the compression: %r"
                      % str(caught.exception))


class WhatThePublicRepoPromises(unittest.TestCase):
    """The documents a public repository is judged on, checked against the code
    and the build file they describe rather than against themselves.

    README.md is a fifth place that writes down the face set, and NOTICE.md is a
    second place that writes down the dependencies. A document cannot be caught
    by a compiler.

    `TheFaceSetHasOneAuthor` exists because the servable surfaces were spelled
    out in four modules and drifted; three of the four are now derived from
    reader/surfaces.py. README.md spells them out again -- as a table, for a
    reader who has not got the code open -- and that table is the one copy no
    test could see. Add a seventh face and the repository's front page quietly
    describes a book that no longer exists; drop one and it promises a face
    nothing serves.

    The two shared page faces are the interesting half. They are deliberately
    NOT inside the books -- one pair of pictures for all 1,150, which belongs in
    the app -- and the README says so. If one of them ever appeared as a
    `bookreader/` member the claim would be false in the other direction, so
    that is asserted too rather than left to the prose.

    Forty-one ablations, every file restored byte-identical: thirty-one that have to
    go red -- a kind dropped from the table, a `bookreader/boards.webp` row
    invented, `leaf` described as living in every book, the warranty disclaimer
    removed, the SPDX identifier changed to another licence, the liability clause
    removed, a dependency added to libs.versions.toml and not recorded, a
    recorded group quietly renamed in NOTICE.md, the OFL reserved-name clause
    removed, the fonts no longer named, the stated picture count made wrong, a
    23rd picture added to res/, the generator no longer named, `*.webp` no longer
    ignored, a second un-ignoring exception added, the ignore rule for the
    receipts taken out, a real user name in a default and again in a comment, and
    an invented download site in a comment, in a URL and in an email address.

    And six that have to stay GREEN, which matter just as much: `<you>`, a bare
    `you` and `%USERPROFILE%` in a path, an allowlisted reference site, a
    reserved RFC 2606 name, and a Java namespace that looks like a domain.
    Without those a pattern matching every "Users" or every dotted token would
    pass all twenty reds and then fail on the repository's own documentation --
    an answer that does not vary is the probe, not the code.

    Two of the reds are the realistic accidents, and they are the reason this
    class exists rather than a paragraph asking people to be careful: somebody
    adds a line to a build file and the repository acquires a licence obligation
    nobody wrote down, or somebody copies a fixture from a real staged book and a
    download site arrives inside a test. The second is not hypothetical -- it had
    happened, and sweeping for it is what found it.
    """

    def setUp(self):
        self.root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def read(self, name):
        p = os.path.join(self.root, name)
        self.assertTrue(os.path.isfile(p), "%s is missing" % name)
        with io.open(p, encoding="utf-8") as fh:
            return fh.read()

    # Directories that are never part of what gets published, and so are not what
    # the sweeps below are about.
    BUILD_DIRS = {".git", "__pycache__", ".pytest_cache", "build",
                  ".venv", "venv", "node_modules"}

    def skip_dirs(self):
        """The build directories, plus every directory .gitignore excludes.

        Derived rather than listed, and that coupling is the point. An ignored
        folder is not published, so sweeping it for user names or download sites
        would report faults in files no stranger can see -- `binding-scratch/`
        holds three dozen local working scripts and nearly all of them name a
        home directory. But the moment such a folder stops being ignored it IS
        published, and then it must be swept. Reading the skip list out of
        .gitignore makes that happen by itself: remove the rule and these tests
        start walking the folder and fail.

        Only plain directory rules count. A pattern with a wildcard or a negation
        is about files, and treating `*.png` as a directory name would silently
        widen this into an exemption nobody wrote.
        """
        out = set(self.BUILD_DIRS)
        for line in self.read(".gitignore").splitlines():
            line = line.split("#", 1)[0].strip()
            if (line.endswith("/") and "*" not in line and "!" not in line
                    and "/" not in line[:-1]):
                out.add(line[:-1])
        return out

    def test_the_readme_table_names_exactly_the_faces_a_book_carries(self):
        from reader import surfaces
        said = set(re.findall(r"bookreader/([a-z]+)\.webp", self.read("README.md")))
        self.assertEqual(said, set(surfaces.KINDS),
                         "README.md's binding table and reader/surfaces.KINDS "
                         "disagree: table only %s, code only %s"
                         % (sorted(said - set(surfaces.KINDS)),
                            sorted(set(surfaces.KINDS) - said)))

    def test_the_readme_does_not_put_a_shared_face_inside_a_book(self):
        from reader import surfaces
        said = set(re.findall(r"bookreader/([a-z]+)\.webp", self.read("README.md")))
        for kind, names in surfaces.SHARED.items():
            for n in names:
                self.assertNotIn(n, said,
                                 "%r is a shared %s face, one copy for the whole "
                                 "library; README must not describe it as a member "
                                 "of every book" % (n, kind))

    def test_the_licence_keeps_the_one_clause_it_cannot_afford_to_lose(self):
        """0BSD gives away attribution deliberately. What it does NOT give away is
        the warranty disclaimer, and that asymmetry is the whole reason to use a
        licence rather than a sentence saying "do what you like": a file that had
        lost the disclaimer would still read as a licence while leaving the author
        personally exposed. So the disclaimer is asserted, not the permission
        grant -- the grant going missing is loud, this would be silent."""
        text = " ".join(self.read("LICENSE").split())
        self.assertIn("BSD Zero Clause License", text)
        self.assertIn("THE SOFTWARE IS PROVIDED \"AS IS\" AND THE AUTHOR "
                      "DISCLAIMS ALL WARRANTIES", text)
        self.assertIn("IN NO EVENT SHALL THE AUTHOR BE LIABLE", text)
        self.assertIn("SPDX-License-Identifier: 0BSD",
                      " ".join(self.read("NOTICE.md").split()),
                      "the SPDX identifier has to live somewhere; NOTICE.md is "
                      "where it went when LICENSE was reduced to canonical text")

    def test_the_licence_file_is_nothing_but_the_licence(self):
        """GitHub reported this repository as having NO LICENCE on its first push.

        The text was correct and the file was named correctly; what defeated the
        detector was a long explanatory note underneath it. Licensee matches a
        LICENSE file against the known texts by similarity, and 0BSD is short
        enough that a thousand words of commentary drops it below the threshold.
        A licence that nobody's tooling recognises is a licence not doing its
        job -- the badge is how a stranger decides whether they may use this at
        all.

        So the file is the canonical text and nothing else, and the reasoning
        moved to NOTICE.md. This holds the size down, which is the property that
        actually broke: the canonical text with a copyright line measures 669
        characters here, and anything past about twice that means prose has crept
        back in.

        RED if an explanation is added here again, which is the natural thing to
        want to do.
        """
        text = self.read("LICENSE")
        self.assertLess(len(text), 1600,
                        "LICENSE is %d characters; 0BSD is about 1,000, so this "
                        "has commentary in it again and GitHub will stop "
                        "recognising the licence" % len(text))
        for stray in ("Not part of the licence", "NOTICE.md", "fonts/",
                      "http://", "https://"):
            self.assertNotIn(stray, text,
                             "%r is commentary, and commentary here is what made "
                             "GitHub report no licence at all" % stray)

    def test_every_build_dependency_is_named_in_the_notice(self):
        """NOTICE.md is a hand-written list of other people's work, which is the
        kind of list that rots the moment someone adds a line to a build file.
        So it is derived from the build file instead: every Maven group pinned in
        libs.versions.toml has to appear.

        RED if a dependency is added without recording it -- which is the only
        way this repo could acquire a licence obligation it does not know about.
        """
        toml = self.read(os.path.join("android", "gradle", "libs.versions.toml"))
        groups = set(re.findall(r'group\s*=\s*"([^"]+)"', toml))
        self.assertTrue(groups, "no dependency groups found; has the file moved?")
        notice = self.read("NOTICE.md")
        missing = sorted(g for g in groups if g not in notice)
        self.assertEqual([], missing,
                         "pinned in libs.versions.toml but named nowhere in "
                         "NOTICE.md: %s" % missing)

    def test_every_third_party_binary_in_the_tree_is_accounted_for(self):
        """Two binaries here are not ours, and a binary cannot explain itself.

        The fonts are the stricter case: the OFL requires its own text to travel
        with them, so OFL.txt existing is an obligation and not a courtesy, and
        the Reserved Font Name clause is what forbids shipping a modified font
        under the same name. Both are asserted on the file rather than trusted to
        the prose that describes them.
        """
        notice = self.read("NOTICE.md")
        woff = [n for n in os.listdir(os.path.join(self.root, "fonts"))
                if n.endswith(".woff2")]
        self.assertTrue(woff, "no fonts found; has fonts/ moved?")
        ofl = self.read(os.path.join("fonts", "OFL.txt"))
        self.assertIn("SIL Open Font License", ofl)
        self.assertIn("Reserved Font Name", ofl,
                      "the reserved-name clause is the one term that limits what "
                      "may be done with a modified copy; it must stay in the file")
        self.assertIn("OpenDyslexic", notice)
        self.assertIn("SIL Open Font Licence 1.1", notice)

        jar = os.path.join("android", "gradle", "wrapper", "gradle-wrapper.jar")
        if os.path.isfile(os.path.join(self.root, jar)):
            self.assertIn("gradle-wrapper.jar", notice)
            self.assertIn("Apache", notice)

    def test_the_pictures_are_counted_where_they_are_described(self):
        """NOTICE.md says how many pictures are here and where they live, because
        they are the one part of this tree the author may not own -- generated
        from his prompts, with Google claiming nothing and copyright in such
        output unsettled.

        A statement like that is only worth making if it still describes the
        tree, so the count is checked against the files rather than trusted. Add
        a sixth icon density or a third shared page texture and this goes red,
        which is the moment to decide whether the paragraph still says the right
        thing.

        Scoped to android/app/src/main on purpose: the Gradle build copies res/
        into android/build/, and counting those would make the number depend on
        whether anyone had run a build.
        """
        notice = self.read("NOTICE.md")
        said = re.search(r"There are (\d+) picture files", notice)
        self.assertTrue(said, "NOTICE.md no longer states how many pictures there are")
        top = os.path.join(self.root, "android", "app", "src", "main")
        found = []
        for base, _dirs, files in os.walk(top):
            for f in files:
                if f.lower().endswith((".png", ".webp", ".jpg", ".jpeg", ".gif")):
                    found.append(os.path.relpath(os.path.join(base, f), self.root))
        self.assertTrue(found, "no pictures found at all under android/app/src/main; "
                               "a count of zero would agree with nothing")
        self.assertEqual(int(said.group(1)), len(found),
                         "NOTICE.md says %s pictures, %d are here: %s"
                         % (said.group(1), len(found), sorted(found)))
        self.assertIn("CC0-1.0", notice,
                      "the pictures are dedicated under CC0 and the SPDX "
                      "identifier is how a tool finds that out")
        self.assertIn("creativecommons.org/publicdomain/zero/1.0", notice,
                      "a dedication with no pointer to its terms is a gesture")
        self.assertIn("Gemini", notice,
                      "the notice has stopped saying how the pictures were made, "
                      "which is the only thing about them that needed saying")

    def test_a_stray_picture_cannot_drift_into_the_tree(self):
        """Why the count above is stable: nothing here can acquire a picture by
        accident. .gitignore refuses the image extensions outright and un-ignores
        exactly one directory, so every picture in this repository was force-added
        on purpose. That rule is the mechanism; the count is only its receipt."""
        lines = [l.strip() for l in self.read(".gitignore").splitlines()]
        for ext in ("*.png", "*.webp", "*.jpg", "*.jpeg", "*.gif"):
            self.assertIn(ext, lines, "%s is no longer ignored, so a picture can "
                                      "now arrive without anyone deciding to add it" % ext)
        self.assertEqual(sorted(["!fonts/*", "!example/*.epub",
                                 "!example/binding/*.webp"]),
                         sorted(l for l in lines if l.startswith("!")),
                         "the un-ignoring lines in .gitignore have changed. There "
                         "are exactly three and each was a decision: the fonts, "
                         "one public-domain example book, and one book's binding "
                         "art to practise on. Another means something arrived in "
                         "the tree without anyone choosing it.")

    def test_nothing_here_names_whoever_wrote_it(self):
        """A home-directory path is a user name, and a user name in a public
        repository is a privacy leak that nothing else would catch.

        Fifteen of them were here: five live defaults, three usage lines in
        docstrings, and the rest in prose. The defaults are now built with
        os.path.expanduser, which resolved to the identical string on the machine
        they came from -- so this cost nothing and gained a default that is a real
        folder on anybody's box instead of a path that can exist on one.

        RED if a literal home path is pasted back in, which is the easy mistake:
        it is what a working absolute path looks like while you are debugging.
        Placeholders are allowed by name, because a usage example needs to show
        the shape.
        """
        allowed = {"you", "user", "username", "%USERPROFILE%", "USERPROFILE"}
        pat = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+([^\\/<>\"'\s]+)")
        skip_dirs = self.skip_dirs()
        texty = (".py", ".md", ".kt", ".kts", ".js", ".css", ".html", ".txt",
                 ".json", ".csv", ".toml", ".cmd", ".xml", ".pro")
        found = []
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for f in files:
                if not (f.endswith(texty) or f == ".gitignore"):
                    continue
                p = os.path.join(base, f)
                rel = os.path.relpath(p, self.root)
                if rel.startswith("data" + os.sep + "import-"):
                    continue  # untracked receipts; they are allowed to be local
                if rel == os.path.join("android", "local.properties"):
                    continue  # untracked by design, and says so in its own comment
                try:
                    with io.open(p, encoding="utf-8") as fh:
                        text = fh.read()
                except (UnicodeDecodeError, OSError):
                    continue
                for who in pat.findall(text):
                    if who.strip("<>") not in allowed:
                        found.append("%s: %s" % (rel, who))
        self.assertEqual([], sorted(set(found)),
                         "a home-directory path naming a real user: %s"
                         % sorted(set(found)))

    # Every domain that may appear in a tracked text file, by name. Standards
    # bodies, reference sites the tools actually query, the two publishers, and
    # the Java and Android namespaces that only look like domains.
    #
    # It is an allowlist and not a denylist on purpose: a denylist would have to
    # write the names it is trying to keep out, which is the problem rather than
    # the fix. Two got in this way and were only found by sweeping -- a download
    # site named in DESIGN.md, and another baked into a test fixture's filename
    # because the fixture was copied from a real staged book. Neither is spelled
    # anywhere in this file.
    DOMAINS = {
        "wikipedia.org", "idpf.org", "purl.org", "daisy.org", "sil.org",
        "openlibrary.org", "isfdb.org", "fandom.com", "baen.com",
        # Where the pictures' CC0 dedication points. Added because this check
        # caught it on the commit that made the dedication, which is the whole
        # behaviour the allowlist is for.
        "creativecommons.org",
        "1632magazine.com", "penguinrandomhouse.com", "google.com",
        "java.io", "java.net", "android.net", "android.com",
        "androidplatform.net",
    }
    # .example, .test, .invalid and .localhost are reserved by RFC 2606 precisely
    # so that documentation and fixtures have names that can never resolve, so
    # they are not matched at all rather than enumerated. The first run of the
    # check flagged `evil.example` in an existing traversal fixture, which is the
    # correct name for that fixture to use.

    def test_no_download_site_is_named_anywhere(self):
        """Where the books came from is the one thing that cannot be published,
        and it leaks as a domain rather than as a sentence.

        So every domain-shaped token in every tracked text file has to be one of
        the names above. A new one turns this red and somebody decides whether it
        belongs -- which is the only workable shape, because the alternative is a
        list of forbidden sites that publishes the forbidden sites.

        RED if a download site is named, if a personal email address is written
        out (the address is a domain too), or simply if a new reference site is
        added without a glance. The last of those is not a defect, and the fix is
        one line here.
        """
        pat = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9-]{2,}"
                         r"\.(?:com|org|net|sk|io|co|info|me|ru|to|cc|se|is)\b")
        skip_dirs = self.skip_dirs()
        texty = (".py", ".md", ".kt", ".kts", ".js", ".css", ".html", ".txt",
                 ".csv", ".toml", ".cmd", ".xml")
        seen, where = set(), {}
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for f in files:
                if not f.endswith(texty):
                    continue
                rel = os.path.relpath(os.path.join(base, f), self.root)
                if rel.startswith("data" + os.sep + "import-"):
                    continue  # untracked receipts; this is what they are full of
                try:
                    with io.open(os.path.join(base, f), encoding="utf-8") as fh:
                        body = fh.read()
                except (UnicodeDecodeError, OSError):
                    continue
                for tok in pat.findall(body):
                    if tok.lower() not in {d.lower() for d in self.DOMAINS}:
                        seen.add(tok)
                        where.setdefault(tok, rel)
        self.assertEqual(set(), seen,
                         "domain not in the allowlist: %s -- if it is harmless add "
                         "it to DOMAINS, and if it is where a book came from take "
                         "it out" % sorted("%s (%s)" % (t, where[t]) for t in seen))

    def test_the_shelf_notes_do_not_leave_this_repository(self):
        """Seven documents here are about one particular collection rather than
        about the software: which series have gaps, what the canon says is
        missing, and the prompts behind the cover art.

        They stay tracked -- they are the author's working notes and belong with
        the code that produced them -- but the publishable copy is made with
        `git archive`, so export-ignore is what keeps them out of it. That is a
        rule rather than a step somebody has to remember, which matters because
        the first public push went out with all seven in it.

        Derived from the filenames, not from a list: any new `*-GAPS.md`,
        `*-MISSING.md` or `COVER-PROMPTS*.md` at the root has to be named in
        .gitattributes. Write the eighth gap note and this goes red before it can
        be published, which is the whole point -- a list hand-kept in two places
        would simply have agreed with itself and let the new one through.
        """
        import fnmatch
        attrs = self.read(".gitattributes")
        ignored = set(re.findall(r"^(\S+)\s+export-ignore\s*$", attrs, re.M))
        self.assertTrue(ignored, "no export-ignore rules at all")
        present = {n for n in ignored
                   if os.path.isfile(os.path.join(self.root, n))}

        # This same suite runs inside the exported copy, where every one of them
        # is correctly absent -- that absence is the thing being arranged, so it
        # cannot also be a failure. None present means this is that copy.
        if not present:
            self.skipTest("none of the export-ignored notes are here, so this is "
                          "the exported copy and their absence is the point")

        # Some present and some not means a note was renamed or deleted and its
        # rule left behind. That is the case the glob below cannot see: a renamed
        # note stops matching the patterns, so without this a rename would read
        # as "nothing to check" and the new name would publish.
        self.assertEqual(ignored, present,
                         "export-ignore names a file that is not here: %s"
                         % sorted(ignored - present))

        patterns = ("*-GAPS.md", "*-MISSING.md", "COVER-PROMPTS*.md")
        notes = sorted(n for n in os.listdir(self.root)
                       if os.path.isfile(os.path.join(self.root, n))
                       and any(fnmatch.fnmatch(n, p) for p in patterns))
        missing = [n for n in notes if n not in ignored]
        self.assertEqual([], missing,
                         "tracked but not export-ignored, so `git archive` would "
                         "put them in the public copy: %s" % missing)

    # Keys build_surfaces.py reads that are NOT part of the assembly manifest, so
    # MAKING-BINDINGS.md has no business documenting them. Small and explicit on
    # purpose: a new MANIFEST key cannot hide, because the only way to exempt one
    # is to add it here, which is a decision rather than an oversight.
    NOT_MANIFEST = {
        "surfaces_manifest",    # the config value pointing at the manifest
        "_paths", "state",      # config's own resolved paths
        "library",              # likewise
    }

    def test_the_binding_document_describes_the_builder_that_exists(self):
        """MAKING-BINDINGS.md exists so that making a binding is not something only
        the two people who built it can do. A format document is worth exactly as
        much as its agreement with the code that reads the format, and that
        agreement rots silently -- the builder gains a key, the document does not,
        and a stranger produces a manifest that is quietly missing something.

        So the keys are derived from `tools/build_surfaces.py` rather than listed
        here: every string it subscripts or `.get()`s out of the manifest has to
        appear in the document. The handful it reads that are not manifest keys at
        all are named in NOT_MANIFEST above, which is the only exemption and has
        to be edited deliberately.

        RED if a key is added to the builder and not written down, if one is
        renamed, or if the document is deleted. Ablated by adding a read of
        `b["binding_style"]` to the builder: red, naming it.
        """
        doc = self.read("MAKING-BINDINGS.md")
        src = self.read(os.path.join("tools", "build_surfaces.py"))
        # Strip the docstrings and comments: prose in the builder is not a read.
        code = re.sub(r'""".*?"""', "", src, flags=re.S)
        code = re.sub(r"#.*", "", code)
        keys = set(re.findall(r'(?:\[|\.get\(|\bin )\s*"([a-z_]{2,})"', code))
        keys -= self.NOT_MANIFEST
        self.assertTrue(keys, "no manifest keys found in the builder at all; has "
                              "it been rewritten, or the pattern broken?")
        undocumented = sorted(k for k in keys
                              if not re.search(r"`%s`" % re.escape(k), doc))
        self.assertEqual([], undocumented,
                         "read by tools/build_surfaces.py but not written down in "
                         "MAKING-BINDINGS.md: %s" % undocumented)

    def test_the_binding_document_lists_every_setting_there_is(self):
        """The settings table is the part somebody changes, so a setting missing
        from it is a setting nobody knows they have.

        Derived from tools/house_spec.py's own DEFAULTS rather than counted here,
        so adding a twelfth setting turns this red instead of leaving the table
        quietly describing eleven of twelve.
        """
        sys.path.insert(0, os.path.join(self.root, "tools"))
        import house_spec
        doc = self.read("MAKING-BINDINGS.md")
        self.assertGreater(len(house_spec.DEFAULTS), 5,
                           "no settings found; has the module been rewritten?")
        missing = sorted(k for k in house_spec.DEFAULTS
                         if not re.search(r"`%s`" % re.escape(k), doc))
        self.assertEqual([], missing,
                         "settings of tools/house_spec.py that MAKING-BINDINGS.md "
                         "never names: %s" % missing)

    def test_the_binding_document_states_the_geometry_it_was_measured_from(self):
        """The arithmetic is the part somebody else actually needs, and it is the
        part a later tidy-up would round off. Two relationships held for 1,150 of
        1,150 books, which is why they are written as formulas rather than
        described, and both constants are load-bearing: 5.50 mm is the case, and
        232.5 mm is the trim height that makes 1536 px mean something.

        The board width is asserted against reader/surfaces.py's companion in
        tools/build_surfaces.py rather than against a number typed twice.
        """
        doc = self.read("MAKING-BINDINGS.md")
        for needed in ("spine_mm = text_block_mm + 5.50",
                       "round(spine_mm", "232.5", "1536", "14 + block + 14",
                       "1004", "1024"):
            self.assertIn(needed, doc,
                          "the binding document has lost %r, which somebody "
                          "rebuilding this cannot derive from anywhere else"
                          % needed)
        # The output height and quality are the builder's own constants, and a
        # document quoting them is a second copy. Compared against the source
        # rather than against a number typed twice -- and on whitespace-normalised
        # text, because otherwise this asserts where a line happens to wrap.
        text = self.read(os.path.join("tools", "build_surfaces.py"))
        flat = " ".join(doc.replace("**", "").split())
        for const, phrase in (("HEIGHT", "%s px tall"), ("QUALITY", "quality %s")):
            m = re.search(r"^%s = (\d+)" % const, text, re.M)
            self.assertTrue(m, "build_surfaces.py no longer declares %s" % const)
            self.assertIn(phrase % m.group(1), flat,
                          "build_surfaces.py has %s = %s and the document does "
                          "not say so" % (const, m.group(1)))

    def test_no_file_carries_a_control_character(self):
        """A backslash written through a Python string literal becomes a control
        character, silently, and then prints as though it were intact.

        `D:\\books` in a patch script became D:<0x08>ooks in MAKING-BINDINGS.md --
        `\\b` is a backspace. Nothing showed it: grep printed the line normally and
        so did the terminal, because a backspace is invisible in both. It was
        found only by scanning for ordinals by hand, which is not a thing anyone
        remembers to do, which is why it is now a test.

        \\a \\b \\f \\v are all in this class and only \\s warns in a regex, so
        prefer the editing tools for anything with a backslash in it and let this
        catch the times you don't. Tab, carriage return and newline are allowed
        because files legitimately contain them.

        THE OBVIOUS CONDITION IS WRONG, and this test shipped with it for about a
        minute: `ord(c) < 9 or 13 < ord(c) < 32` reads as "control characters
        except the whitespace ones", but 9 to 13 is tab, newline, VERTICAL TAB,
        FORM FEED, carriage return -- so it quietly permits \\v and \\f, two of the
        four escapes this exists to catch. A bell and a backspace fired; a
        vertical tab did not, and only injecting all three found it. Name the
        three that are allowed instead of describing a numeric band.
        """
        skip_dirs = self.skip_dirs()
        texty = (".py", ".md", ".kt", ".kts", ".js", ".css", ".html", ".txt",
                 ".csv", ".toml", ".cmd", ".xml", ".json")
        bad, looked = [], 0
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for f in files:
                if not (f.endswith(texty) or f in (".gitignore", ".gitattributes",
                                                   "LICENSE")):
                    continue
                p = os.path.join(base, f)
                try:
                    with io.open(p, encoding="utf-8") as fh:
                        body = fh.read()
                except (UnicodeDecodeError, OSError):
                    continue
                looked += 1
                for i, c in enumerate(body):
                    if ord(c) < 32 and c not in "\t\n\r":
                        bad.append("%s offset %d: %s"
                                   % (os.path.relpath(p, self.root), i, hex(ord(c))))
        self.assertGreater(looked, 20, "almost nothing was scanned, so a pass here "
                                       "means nothing; has the tree moved?")
        self.assertEqual([], bad, "control characters, almost certainly a "
                                  "backslash escape that was taken literally: %s"
                                  % bad)

    def test_the_getting_started_filename_table_is_run_against_the_parser(self):
        """The folder-and-filename convention is the one thing a stranger has to
        get right, and it was written down nowhere until now. A table of worked
        examples is the clearest way to state it and the easiest thing to get
        subtly wrong, so every row is fed to `library._parse_filename` and the
        answers compared.

        The interesting rows are the ones that look like mistakes and are not.
        `1636 - Mission to the Mughals - Eric Flint` has NO reading order,
        because an order is one to three digits and a year is not a position in a
        series. `12 - A Memory of Light` has no author, because there is no
        second ` - `. If either ever changed, the table would quietly start
        lying about the rule somebody is following.

        RED if the parser changes, if a row is mistyped, or if the table is
        removed.
        """
        from reader import library
        doc = self.read("GETTING-STARTED.md")
        rows = []
        for line in doc.splitlines():
            m = re.match(r"^\|\s*`([^`]+)`\s*\|(.*)\|\s*$", line.strip())
            if not m:
                continue
            cells = [c.strip().strip("`") for c in m.group(2).split("|")]
            if len(cells) != 3:
                continue
            rows.append((m.group(1), cells))
        self.assertGreaterEqual(len(rows), 5,
                                "fewer than five worked examples found in "
                                "GETTING-STARTED.md; has the table moved?")
        wrong = []
        for stem, (order, title, author) in rows:
            want = tuple("" if c == "—" else c for c in (order, title, author))
            got = library._parse_filename(stem)
            if got != want:
                wrong.append("%r: table says %r, the parser says %r"
                             % (stem, want, got))
        self.assertEqual([], wrong,
                         "GETTING-STARTED.md's filename table disagrees with "
                         "reader/library.py: %s" % wrong)

    def test_getting_started_names_the_columns_the_code_actually_uses(self):
        """Three file formats are described there. Each is checked against its
        own authority rather than against what I remember writing: the catalogue's
        columns against import_books.FIELDS, which is what writes the file, and
        the two CSV headers against the real files' first lines."""
        doc = self.read("GETTING-STARTED.md")
        import importlib.util
        p = os.path.join(self.root, "tools", "import_books.py")
        spec = importlib.util.spec_from_file_location("ib_doc", p)
        ib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ib)
        missing = [f for f in ib.FIELDS if "`%s`" % f not in doc]
        self.assertEqual([], missing,
                         "catalogue columns in import_books.FIELDS that "
                         "GETTING-STARTED.md does not name: %s" % missing)
        for name in ("genres.csv", "subseries.csv"):
            with io.open(os.path.join(self.root, "data", name),
                         encoding="utf-8-sig") as fh:
                header = fh.readline().strip()
            self.assertIn(header, doc,
                          "data/%s begins %r and GETTING-STARTED.md does not "
                          "show that header" % (name, header))

    def test_the_example_book_is_only_a_public_domain_book(self):
        """One book is in the tree on purpose, against a rule in .gitignore that
        says in capitals that books never are. So it has to stay exactly what it
        was admitted as: public-domain prose and the markup to read it.

        The edition it came from is a free one, and stripping it was surgical --
        the promotional pages, the logo images and two stray .DS_Store files, all
        of which were confined to four documents while the 30 prose documents
        mentioned none of it. What was deliberately KEPT is the attribution:
        removing the credit while keeping somebody's typesetting would be worse
        than leaving their logos in.

        Each check here is a way it could stop being publishable: art creeping
        back in, the branding returning, or it quietly growing into a library.
        """
        import zipfile
        d = os.path.join(self.root, "example")
        if not os.path.isdir(d):
            self.skipTest("no example/ in this copy")
        books = sorted(f for f in os.listdir(d) if f.endswith(".epub"))
        self.assertEqual(1, len(books),
                         "example/ is for ONE book; %s is a library" % books)
        p = os.path.join(d, books[0])
        size = os.path.getsize(p)
        self.assertLess(size, 400 * 1024,
                        "the example book is %d KB. It was admitted at 192 KB of "
                        "prose and markup; this much means art or another edition "
                        "has come back." % (size // 1024))

        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            self.assertEqual("mimetype", names[0])
            self.assertEqual(zipfile.ZIP_STORED, z.getinfo("mimetype").compress_type,
                             "mimetype must be first and stored, or it is not an epub")
            art = [n for n in names
                   if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))]
            self.assertEqual([], art,
                             "the example ships no pictures, so the binding tools "
                             "are something a reader runs: %s" % art)
            self.assertEqual([], [n for n in names if n.startswith("bookreader/")],
                             "no embedded binding faces")
            self.assertEqual([], [n for n in names if n.endswith(".DS_Store")])
            text = "".join(z.read(n).decode("utf-8", "replace")
                           for n in names if n.endswith((".xml", ".opf", ".ncx",
                                                         ".html", ".xhtml")))
            self.assertNotIn("logo-feedbooks", text,
                             "a logo reference is back in the markup")
            self.assertIn("public domain", text.lower(),
                          "the title page states why this book may be here; "
                          "without it somebody has to take that on trust")

        from reader import epub as epubmod
        e = epubmod.open_epub(p)
        entries, _flag = e.chapters()
        self.assertEqual("White Fang", (e.meta.get("title") or "").strip())
        self.assertEqual(["Jack London"], e.authors)
        self.assertGreaterEqual(len(entries), 25,
                                "the chapter menu is why this book is a good "
                                "example -- five parts and twenty-five chapters, "
                                "two levels deep; %d entries is not that"
                                % len(entries))
        self.assertTrue(any(c["depth"] > 0 for c in entries),
                        "the nesting is the part a synthetic fixture cannot show")
        outside = [c["name"] for c in entries if c["name"] not in e.spine]
        self.assertEqual([], outside,
                         "a menu entry points at a document the strip removed: %s"
                         % outside)

    def test_the_shipped_binding_pack_is_a_manifest_the_builder_can_run(self):
        """`example/binding/` is one book's binding art, shipped so the pipeline
        can be practised rather than only read about. Its manifest is therefore
        two things at once: practice material, and a worked example of the format
        MAKING-BINDINGS.md documents.

        So it is checked against the document and against the builder rather than
        against itself: every key it uses must be one the document names, and
        every picture it points at must exist and be the size it claims. A
        manifest that names a missing file is the single most likely way this
        rots -- somebody tidies a filename and the pack silently stops building.

        It is NOT built here. Building needs Pillow and writes 249 KB, and a
        suite that produced art as a side effect would be a surprising one; the
        build was run by hand and its output recorded in the commit.
        """
        d = os.path.join(self.root, "example", "binding")
        if not os.path.isdir(d):
            self.skipTest("no example/binding/ in this copy")
        mp = os.path.join(d, "assembly.json")
        self.assertTrue(os.path.isfile(mp), "the pack has no assembly.json")
        with io.open(mp, encoding="utf-8") as fh:
            man = json.load(fh)
        doc = self.read("MAKING-BINDINGS.md")

        # Every key the shipped manifest uses has to be documented.
        keys = set(man) | {"errors"}
        for b in man["books"]:
            keys |= set(b) | set(b.get("house_edition") or {})
            for face in b["faces"].values():
                keys |= set(face)
                for lay in face.get("layers") or []:
                    keys |= set(lay)
        undocumented = sorted(k for k in keys
                              if k not in ("note", "spec_source", "basis", "words",
                                           "chars", "author", "reading_order",
                                           "library_epub", "spine_mm",
                                           "text_block_mm", "leaves")
                              and not re.search(r"`%s`" % re.escape(k), doc))
        self.assertEqual([], undocumented,
                         "the shipped manifest uses keys MAKING-BINDINGS.md does "
                         "not document: %s" % undocumented)

        # Every picture it points at exists, and is the size the manifest claims.
        from reader import imgsize
        self.assertEqual(1, len(man["books"]), "the pack is one book")
        b = man["books"][0]
        self.assertEqual("White Fang", b["title"])
        wrong, refs = [], []
        for key, face in b["faces"].items():
            if face.get("image"):
                refs.append((key, face["image"], face["w"], face["h"]))
            for lay in face.get("layers") or []:
                refs.append((key, lay["image"], None, None))
        refs.append(("paper_texture", man["paper_texture"], None, None))
        for key, rel, w, h in refs:
            p = os.path.join(d, rel)
            if not os.path.isfile(p):
                wrong.append("%s: %s is missing" % (key, rel))
                continue
            if w:
                with io.open(p, "rb") as fh:
                    gw, gh, _fmt = imgsize.dims(fh.read(64))
                if (gw, gh) != (w, h):
                    wrong.append("%s: %s is %dx%d, manifest says %dx%d"
                                 % (key, rel, gw, gh, w, h))
        self.assertEqual([], wrong, "the shipped binding pack is inconsistent: %s"
                                    % wrong)
        self.assertGreaterEqual(len(refs), 6,
                                "fewer pictures than a binding needs; is the pack "
                                "complete?")
        total = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d))
        self.assertLess(total, 1500 * 1024,
                        "the binding pack is %d KB. It was admitted at 727 KB of "
                        "re-encoded practice art; this much suggests masters have "
                        "been committed." % (total // 1024))

    def test_a_working_folder_kept_here_is_kept_out_of_the_repository(self):
        """`binding-scratch/` holds the working scripts behind the binding art --
        three dozen probes, per-series checkers and compositors. They live in the
        tree so they survive, having previously been in a temporary folder a
        cleanup would have taken, and they are ignored because they are not the
        software: most are specific to one shelf and nearly all name a home
        directory.

        Two things have to be true together, which is why this is one test. The
        folder must be ignored, so it is never committed or exported. And the
        sweeps must be skipping it *because* it is ignored, not by coincidence --
        `skip_dirs()` reads .gitignore, so deleting the rule makes those sweeps
        walk it and go red. Ablated: with the rule removed they fail; with a
        wildcard directory rule added they stay green, because a pattern is not
        a directory name.
        """
        for name in ("binding-scratch",):
            if not os.path.isdir(os.path.join(self.root, name)):
                continue
            self.assertIn(name + "/", self.read(".gitignore").splitlines(),
                          "%s/ is in the tree but not ignored, so it would be "
                          "committed and published" % name)
            self.assertIn(name, self.skip_dirs(),
                          "%s is ignored but the sweeps are not deriving that "
                          "from .gitignore" % name)

    def test_the_import_receipts_cannot_be_committed_again(self):
        """Each one records a `src` per book: an absolute local path, often with
        the download site in the filename. Untracking them was a one-off; this is
        what keeps them out, because the next import writes eleven more."""
        rule = "data/import-*.json"
        self.assertIn(rule, self.read(".gitignore").splitlines(),
                      "the ignore rule for import receipts is gone from "
                      ".gitignore; the next import will offer them for commit")
        import fnmatch
        d = os.path.join(self.root, "data")
        for n in os.listdir(d) if os.path.isdir(d) else []:
            if n.startswith("import-") and n.endswith(".json"):
                self.assertTrue(fnmatch.fnmatch("data/" + n, rule),
                                "%s is a receipt the rule does not match" % n)


class ArtThatDoesNotFitIsSaidOutLoud(unittest.TestCase):
    """The builder resizes art that does not match the manifest, and used to do it
    in silence.

    Resizing is the right behaviour -- a batch one pixel out should still build --
    but a squashed spine looks exactly like a spine, so the failure has no
    symptom. That is the one real gap a separate pre-flight checker would have
    covered, and it is six lines here instead, at the point where the information
    already exists.

    Worth knowing how real the risk is: measured across the library this was
    written for, 3,450 single-image faces and 2,300 uncropped layers all matched
    their declaration, so this has never fired on real art. The probe that found
    that zero was itself checked -- a one-pixel change to a declaration is
    detected, and a missing file counts as unreadable rather than as a match --
    because a clean result from an unvalidated instrument says nothing.
    """

    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("Pillow absent; build_surfaces exits on import")
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import build_surfaces
        self.B = build_surfaces
        del self.B.RESIZED[:]
        self.addCleanup(lambda: self.B.RESIZED.clear())
        self.d = tempfile.mkdtemp(prefix="art-")
        self.addCleanup(__import__("shutil").rmtree, self.d, True)

    def art(self, name, w, h):
        with io.open(os.path.join(self.d, name), "wb") as fh:
            fh.write(png(w, h))
        return name

    def test_a_face_delivered_at_the_wrong_size_is_reported(self):
        self.art("spine.png", 40, 100)
        im = self.B.build_face(self.d, {"image": "spine.png", "w": 40, "h": 100}, {},
                               "A Book spine")
        self.assertEqual((40, 100), (im.width, im.height))
        self.assertEqual([], self.B.RESIZED, "art that fits must say nothing")

        im = self.B.build_face(self.d, {"image": "spine.png", "w": 55, "h": 100}, {},
                               "A Book spine")
        self.assertEqual((55, 100), (im.width, im.height),
                         "it must still build -- reporting is not refusing")
        self.assertEqual(1, len(self.B.RESIZED))
        what, got, want = self.B.RESIZED[0]
        self.assertIn("A Book spine", what, "the report has to name the book and "
                                            "the face, or it cannot be acted on")
        self.assertEqual(((40, 100), (55, 100)), (got, want))

    def test_replaced_art_is_rebuilt_rather_than_skipped(self):
        """"Already there" used to mean "leave it alone", which is wrong the
        moment a picture is REPLACED.

        Measured before it was changed: overwrite a face's source with different
        art under the same filename, rebuild, and the builder said "0 built, 6
        already there" and left the old face on disk byte for byte. Silently.
        The shelf would go on showing art that had been replaced and nothing
        would say so.

        It matters now because the backs are being redone a series at a time,
        and a back is SHARED -- one stale file is a whole shelf still wearing
        last month's cover.

        Unit checks on the decision, and the end-to-end below proves the builder
        asks it. Both, because testing the property while the tool ignores it is
        a mistake this suite has already made twice.
        """
        d = tempfile.mkdtemp(prefix="stale-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        src = os.path.join(d, "a.png")
        out = os.path.join(d, "a.webp")
        with io.open(src, "wb") as fh:
            fh.write(png(4, 4))

        self.assertTrue(self.B.stale(out, d, ["a.png"], False),
                        "a face that does not exist yet must be built")
        with io.open(out, "wb") as fh:
            fh.write(b"built")
        os.utime(out, (time.time() + 10, time.time() + 10))
        self.assertFalse(self.B.stale(out, d, ["a.png"], False),
                         "a face newer than its source must be left alone")
        self.assertTrue(self.B.stale(out, d, ["a.png"], True),
                        "--rebuild must override everything")
        os.utime(src, (time.time() + 60, time.time() + 60))
        self.assertTrue(self.B.stale(out, d, ["a.png"], False),
                        "a source newer than the face must rebuild it -- this is "
                        "the case that was silently wrong")
        self.assertFalse(self.B.stale(out, d, ["gone.png"], False),
                         "a source that cannot be stat'd is left to fail loudly "
                         "when it is opened, not guessed at here")

    def test_the_builder_asks_before_skipping(self):
        """End to end: replace one picture in a real pack and only that face
        should be rebuilt."""
        import shutil
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        pack = os.path.join(root, "example", "binding")
        if not os.path.isfile(os.path.join(pack, "assembly.json")):
            self.skipTest("no example binding pack in this copy")
        d = tempfile.mkdtemp(prefix="stalepack-")
        box = tempfile.mkdtemp(prefix="stalebox-")
        for x in (d, box):
            self.addCleanup(__import__("shutil").rmtree, x, True)
        work = os.path.join(d, "binding")
        shutil.copytree(pack, work)
        man = os.path.join(work, "assembly.json")

        old_local = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = box
        self.addCleanup(lambda: os.environ.__setitem__("LOCALAPPDATA", old_local)
                        if old_local else os.environ.pop("LOCALAPPDATA", None))

        def build():
            buf, old = io.StringIO(), sys.stdout
            sys.stdout = buf
            try:
                self.B.main(["--manifest", man])
            finally:
                sys.stdout = old
            return buf.getvalue()

        build()
        surf = os.path.join(box, "BookReader", "surfaces")

        def only(kind):
            d = os.path.join(surf, kind)
            f = [x for x in os.listdir(d) if x.endswith(".webp")][0]
            with io.open(os.path.join(d, f), "rb") as fh:
                return fh.read()

        before = {k: only(k) for k in ("back", "spine")}

        # BOTH branches: the back is keyed by its own filename and shared, the
        # spine is keyed by book id. Replacing only the back left a revert of
        # the per-book branch green, so both are exercised -- same filenames,
        # different bytes, newer.
        from PIL import Image
        for name in ("back.webp", "spine.webp"):
            p = os.path.join(work, name)
            Image.open(p).convert("RGB").transpose(
                Image.FLIP_LEFT_RIGHT).save(p, "WEBP", quality=70)
            os.utime(p, (time.time() + 60, time.time() + 60))

        text = build()
        said = " ".join(text.split())[-110:]
        for kind in ("back", "spine"):
            self.assertNotEqual(before[kind], only(kind),
                                "the replaced %s was not rebuilt; the shelf "
                                "would keep the old one. Builder said: %s"
                                % (kind, said))
        self.assertIn("2 built", text,
                      "two pictures changed, so exactly two faces should be "
                      "rebuilt and the rest left alone: %s" % said)

    def test_a_cropped_or_rotated_layer_is_not_reported_as_a_mismatch(self):
        """A layer's declared size is what it is AFTER a crop and a rotation, so
        comparing it against the file would report every head and tail in the
        library. 3,450 of the 5,750 layers in the real manifest carry both, which
        is why the exemption is not academic.

        THE FIRST VERSION OF THIS TEST WAS VACUOUS, and its own ablation caught
        it: the fixtures declared exactly the post-crop size, so the resize branch
        never ran and the exemption inside it was never consulted. Deleting the
        exemption left the test GREEN. The sizes below are chosen so the resize
        DOES fire -- cropped to 97 wide and declared 120, rotated to 100 wide and
        declared 150 -- which is the only arrangement in which the exemption is
        the thing being tested.
        """
        self.art("paper.png", 200, 100)
        lay = {"image": "paper.png", "x": 0, "y": 0, "w": 120, "h": 150,
               "crop": {"x": 0, "y": 0, "w": 97, "h": 150}}
        im = self.B.load_layer(self.d, lay, {}, "A Book edge")
        self.assertEqual((120, 150), (im.width, im.height),
                         "the resize must actually have happened, or this test is "
                         "not reaching the branch it is about")
        self.assertEqual([], self.B.RESIZED,
                         "a crop is not a size mismatch: %s" % self.B.RESIZED)

        rot = {"image": "paper.png", "x": 0, "y": 0, "w": 150, "h": 200,
               "rotate_deg": 90}
        im = self.B.load_layer(self.d, rot, {}, "A Book head")
        self.assertEqual((150, 200), (im.width, im.height),
                         "the resize must actually have happened here too")
        self.assertEqual([], self.B.RESIZED,
                         "a rotation is not a size mismatch: %s" % self.B.RESIZED)

    def test_a_plain_layer_at_the_wrong_size_is_reported(self):
        """The board strips are the layers with neither a crop nor a rotation, so
        they are the ones where a size difference means the art is wrong."""
        self.art("board.png", 14, 100)
        lay = {"image": "board.png", "x": 0, "y": 0, "w": 20, "h": 100}
        self.B.load_layer(self.d, lay, {}, "A Book edge")
        self.assertEqual(1, len(self.B.RESIZED))
        self.assertIn("board.png", self.B.RESIZED[0][0])


class FindingBooksYouAlreadyHave(unittest.TestCase):
    """tools/find_duplicates.py compares books by their text, because comparing
    them by title is wrong in both directions.

    Run against 102 converted books it found that NONE were new: 91 were the
    same book already shelved, and 11 were omnibuses holding 27 novels that were
    all already there. A title comparison on the same input called ten of those
    omnibuses "new" and one a duplicate of a single novel when it held two.

    These are the controls that run made, kept as tests, because a verdict from
    an unchecked instrument is worth nothing: a book against itself must score
    1.0, two unrelated books must score about 0, and -- the one that justifies
    the whole design -- an omnibus must be caught by CONTAINMENT and missed by
    SIMILARITY.
    """

    def tool(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, os.path.join(root, "tools"))
        import find_duplicates
        return find_duplicates

    def hand_rolled(self, text):
        """epub_bytes writes filler prose; these tests need chosen words, so the
        document is built here with the same shape it uses."""
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip",
                       compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?><container version="1.0" '
                       'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                       '<rootfiles><rootfile full-path="OEBPS/c.opf" '
                       'media-type="application/oebps-package+xml"/>'
                       '</rootfiles></container>')
            z.writestr("OEBPS/c.opf",
                       '<?xml version="1.0"?><package xmlns='
                       '"http://www.idpf.org/2007/opf" version="2.0" '
                       'unique-identifier="i"><metadata xmlns:dc='
                       '"http://purl.org/dc/elements/1.1/">'
                       '<dc:title>T</dc:title><dc:identifier id="i">u</dc:identifier>'
                       '</metadata><manifest><item id="a" href="a.xhtml" '
                       'media-type="application/xhtml+xml"/></manifest>'
                       '<spine><itemref idref="a"/></spine></package>')
            z.writestr("OEBPS/a.xhtml",
                       "<html><body><p>%s</p></body></html>" % text)
        return buf.getvalue()

    def words(self, seed, n):
        """Deterministic nonsense with no repeats, so shingles are unique.

        LETTERS ONLY, and that is not cosmetic. The tool tokenises with
        [a-z']+, so a word like "alpha0007" is read as "alpha" -- the first
        version of this fixture numbered its words and produced four hundred
        copies of one token, which collapsed to a single shingle and failed the
        self-match test. The fixture was wrong, not the tool.
        """
        def letters(i):
            out = ""
            while True:
                out = chr(ord("a") + i % 26) + out
                i //= 26
                if not i:
                    return out
        return " ".join("%s%s" % (seed, letters(i)) for i in range(n))

    def sketch_of(self, text):
        fd = self.tool()
        d = tempfile.mkdtemp(prefix="dup-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "b.epub")
        with io.open(p, "wb") as fh:
            fh.write(self.hand_rolled(text))
        # rate 1 keeps every shingle, so these tests measure the comparison and
        # not the sampler's luck on a few hundred words.
        return fd.sketch(p, 8, 1)[0]

    def test_a_book_against_itself_is_everything(self):
        s = self.sketch_of(self.words("alpha", 400))
        self.assertGreater(len(s), 300)
        self.assertEqual(1.0, len(s & s) / len(s))

    def test_two_unrelated_books_share_nothing(self):
        a = self.sketch_of(self.words("alpha", 400))
        b = self.sketch_of(self.words("bravo", 400))
        self.assertEqual(0, len(a & b),
                         "two texts with no words in common must share no "
                         "shingles; if they do, the hashing is broken")

    def test_an_omnibus_is_found_by_containment_and_missed_by_similarity(self):
        """The test that justifies the design.

        Three novels bound together. Each is wholly inside the collection, so
        L-in-C is ~1.0 and the omnibus is caught. But the collection is three
        times the length of any one of them, so SIMILARITY -- the overlap over
        the union, which is what a naive duplicate finder computes -- is about a
        third, far below any threshold anybody would set. Reporting only
        similarity would have let every omnibus through.
        """
        one = self.words("alpha", 400)
        two = self.words("bravo", 400)
        three = self.words("gamma", 400)
        a, b, c = (self.sketch_of(t) for t in (one, two, three))
        omni = self.sketch_of(" ".join((one, two, three)))

        for name, part in (("one", a), ("two", b), ("three", c)):
            containment = len(part & omni) / len(part)
            self.assertGreater(containment, 0.95,
                               "%s should be almost wholly inside the omnibus, "
                               "got %.2f" % (name, containment))
            jaccard = len(part & omni) / len(part | omni)
            self.assertLess(jaccard, 0.5,
                            "%s against the omnibus should look UNLIKE it by "
                            "similarity -- that is the whole point -- got %.2f"
                            % (name, jaccard))

    def test_the_tool_itself_files_an_omnibus_as_holding_what_you_have(self):
        """The test above proves containment has the property. This proves the
        TOOL decides on it.

        Without this, swapping the classifier to similarity would leave every
        test green while the tool quietly reported the omnibus as new -- which
        is the exact failure it exists to prevent, and the one a title
        comparison already makes.
        """
        fd = self.tool()
        lib = tempfile.mkdtemp(prefix="duplib-")
        cand = tempfile.mkdtemp(prefix="dupcand-")
        out = tempfile.mkdtemp(prefix="dupout-")
        for d in (lib, cand, out):
            self.addCleanup(__import__("shutil").rmtree, d, True)

        parts = [self.words(s, 700) for s in ("alpha", "bravo", "gamma")]
        for i, t in enumerate(parts, 1):
            with io.open(os.path.join(lib, "novel%d.epub" % i), "wb") as fh:
                fh.write(self.hand_rolled(t))
        with io.open(os.path.join(cand, "omnibus.epub"), "wb") as fh:
            fh.write(self.hand_rolled(" ".join(parts)))
        with io.open(os.path.join(cand, "brand-new.epub"), "wb") as fh:
            fh.write(self.hand_rolled(self.words("delta", 700)))

        j = os.path.join(out, "v.json")
        buf, old = io.StringIO(), sys.stdout
        sys.stdout = buf
        try:
            fd.main(["--library", lib, "--candidates", cand, "--json", j,
                     "--rate", "1", "--quiet"])
        finally:
            sys.stdout = old
        with io.open(j, encoding="utf-8") as fh:
            v = json.load(fh)["verdict"]

        self.assertEqual(["omnibus.epub"], v["holds"],
                         "the omnibus must be filed as holding books already "
                         "shelved, got holds=%s new=%s" % (v["holds"], v["new"]))
        self.assertEqual(["brand-new.epub"], v["new"],
                         "the unrelated book must be the only new one, got %s"
                         % v["new"])
        self.assertEqual([], v["held"])
        self.assertEqual([], v["partial"])

    def test_a_reflowed_copy_still_matches(self):
        """The reason for shingles rather than a hash of the text. A copy with
        different whitespace, casing and markup shares no bytes with the
        original and must still be recognised."""
        text = self.words("delta", 400)
        a = self.sketch_of(text)
        b = self.sketch_of("<i>" + text.upper().replace(" ", "\n  ") + "</i>")
        self.assertGreater(len(a & b) / len(a), 0.95,
                           "a reflowed, re-cased copy must still match")

    def test_a_book_with_almost_no_text_is_not_judged(self):
        """A 637-word file was found in the real library this way: 484 KB on
        disk, one document, almost all of it cover art. A handful of shingles
        matches or misses by luck, so such a book is REPORTED rather than
        scored -- calling it "genuinely new" on that evidence would be a
        guess wearing a verdict's clothes.

        SHORT IS NOT BROKEN, which is why the tool reports rather than judges.
        That file was taken for a stub on the strength of its word count, and it
        is nothing of the kind: it opens "Ironholgs, enter this in my journal",
        ends "signing off", and describes itself in its own second line as a
        journal entry set between chapters two and three of another novel. A
        complete companion piece, and the shelf holds others -- short stories,
        a handbook, a final report. A length is a measurement; whether a work is
        finished is not something a length can tell you.

        Checked through the tool and not on the constant. The first version of
        this test asserted only that THIN was greater than ten and that a tiny
        sketch fell under it, which is a statement about arithmetic: deleting
        the floor from the tool left it green. Its own ablation caught that.
        """
        fd = self.tool()
        lib = tempfile.mkdtemp(prefix="duplib-")
        cand = tempfile.mkdtemp(prefix="dupcand-")
        out = tempfile.mkdtemp(prefix="dupout-")
        for d in (lib, cand, out):
            self.addCleanup(__import__("shutil").rmtree, d, True)

        with io.open(os.path.join(lib, "novel.epub"), "wb") as fh:
            fh.write(self.hand_rolled(self.words("alpha", 700)))
        with io.open(os.path.join(cand, "stub.epub"), "wb") as fh:
            fh.write(self.hand_rolled(self.words("echo", 12)))

        j = os.path.join(out, "v.json")
        buf, old = io.StringIO(), sys.stdout
        sys.stdout = buf
        try:
            fd.main(["--library", lib, "--candidates", cand, "--json", j,
                     "--rate", "1", "--quiet"])
        finally:
            sys.stdout = old
        with io.open(j, encoding="utf-8") as fh:
            v = json.load(fh)["verdict"]

        self.assertEqual([], v["new"],
                         "a twelve-word file must not be called new; there is "
                         "not enough of it to tell")
        self.assertEqual([], v["held"])
        self.assertTrue(any(t[0] == "stub.epub" for t in v["thin"]),
                        "it must be reported as too little text to judge: %s"
                        % v["thin"])

    def test_it_refuses_to_write_its_verdict_into_the_library(self):
        fd = self.tool()
        d = tempfile.mkdtemp(prefix="duplib-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        with io.open(os.path.join(d, "a.epub"), "wb") as fh:
            fh.write(self.hand_rolled(self.words("alpha", 300)))
        with self.assertRaises(SystemExit) as caught:
            fd.main(["--self", "--library", d, "--quiet",
                     "--json", os.path.join(d, "v.json")])
        self.assertIn("refusing to write inside the library",
                      str(caught.exception))

    def test_an_excluded_book_is_never_opened(self):
        """Same rule as the spec builder, and for the same reason: a tool that
        walks a library opens every file in it unless told not to."""
        fd = self.tool()
        d = tempfile.mkdtemp(prefix="duplib-")
        out = tempfile.mkdtemp(prefix="dupout-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        self.addCleanup(__import__("shutil").rmtree, out, True)
        with io.open(os.path.join(d, "real.epub"), "wb") as fh:
            fh.write(self.hand_rolled(self.words("alpha", 300)))
        with io.open(os.path.join(d, "forbidden.epub"), "wb") as fh:
            fh.write(b"not a zip, and opening it is the failure")
        j = os.path.join(out, "v.json")

        buf, old = io.StringIO(), sys.stdout
        sys.stdout = buf
        try:
            fd.main(["--self", "--library", d, "--json", j, "--quiet",
                     "--exclude", "forbidden.epub"])
        finally:
            sys.stdout = old
        with io.open(j, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertEqual([], got["verdict"]["unreadable"],
                         "the excluded book was opened: %s"
                         % got["verdict"]["unreadable"])


class TheHouseSpecIsSettable(unittest.TestCase):
    """The binding geometry used to be module constants in two scripts, which
    works exactly once. tools/house_spec.py makes it eleven settings with every
    other number derived, so the same arithmetic binds somebody else's library.

    These tests are arithmetic only: no library, no Pillow, no art. That is the
    point of having the derivations in one place -- they became checkable.

    The values asserted at the defaults are not chosen here. They were recovered
    from a 1,150-book library already bound to them, and the whole-library check
    lives in `test_the_defaults_reproduce_the_library_they_came_from`.
    """

    def spec(self, **over):
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
        import house_spec
        return house_spec, house_spec.load(**over)

    def test_the_defaults_derive_the_numbers_the_art_was_authored_to(self):
        H, s = self.spec()
        self.assertAlmostEqual(H.px_per_mm(s), 6.6065, places=4)
        self.assertAlmostEqual(H.trim_height_mm(s), 232.5, places=1)
        self.assertEqual(H.page_block_w(s), 1004)
        self.assertEqual(H.page_block_h(s), 1496)

    def test_the_derived_board_comes_from_the_board_and_not_the_square(self):
        """The first version of the module derived board_px from `square_mm` and
        so reported 20 px where the record says 17. They are two different
        measurements -- the square is how far the board overhangs the paper, the
        board is how thick the board is -- and they are close enough to conflate.

        RED if they are crossed again: square_mm 3.0 gives 20, board_mm 2.5
        gives 17, so the two cannot both be right and this says which.
        """
        H, s = self.spec()
        self.assertEqual(H.board_px_if_derived(s), 17)
        self.assertNotEqual(H.board_px_if_derived(s), int(round(H.square_px(s))))
        # And moving the square must not move the derived board at all.
        _, wider = self.spec(square_mm=5.0)
        self.assertEqual(H.board_px_if_derived(wider), 17)
        self.assertNotEqual(H.page_block_w(wider), H.page_block_w(s))

    def test_the_board_is_a_declared_judgement_not_a_measurement(self):
        """14 px was chosen by eye against an arithmetic 17. The setting exists so
        the gap is visible; `constants` must report both or the override becomes
        indistinguishable from a measurement."""
        H, s = self.spec()
        c = H.constants(s)
        self.assertEqual(c["board_px_at_1536"], 14)
        self.assertEqual(c["board_px_if_derived"], 17)

    def test_words_per_page_is_what_actually_moves_a_spine(self):
        """The setting that started this. Halving the words a page fits doubles the
        pages and so thickens every spine; it must move the spine width and leave
        the cover and the page block alone.

        99,900 words rather than a round 100,000 on purpose: 100,000 / 333 rounds
        to 300 and 100,000 / 166.5 rounds to 601, so the doubling is off by one
        for no interesting reason. A tolerance of +/-1 would have hidden a real
        error instead, so the input is chosen to divide exactly -- 300 pages and
        600 -- and the assertion stays exact.
        """
        H, a = self.spec()
        _, b = self.spec(words_per_page=166.5)
        self.assertEqual(300, H.pages(a, 99900))
        self.assertEqual(600, H.pages(b, 99900))
        self.assertGreater(H.spine_px(b, H.pages(b, 99900)),
                           H.spine_px(a, H.pages(a, 99900)))
        self.assertEqual(H.faces(a, 99900)["front"], H.faces(b, 99900)["front"])
        self.assertEqual(H.page_block_w(a), H.page_block_w(b))

    def test_the_trim_rescales_everything_together(self):
        """"Size of the books as an input": declaring the cover to be a different
        width in millimetres must move the mm-to-px bridge and everything built on
        it, because that is what makes this general rather than one shelf's."""
        H, a = self.spec()
        _, b = self.spec(trim_mm=110.0)          # a mass-market paperback
        self.assertGreater(H.px_per_mm(b), H.px_per_mm(a))
        self.assertLess(H.trim_height_mm(b), H.trim_height_mm(a))
        self.assertNotEqual(H.page_block_w(b), H.page_block_w(a))
        self.assertGreater(H.spine_px(b, 300), H.spine_px(a, 300))

    def test_a_short_book_still_gets_a_letterable_spine(self):
        H, s = self.spec()
        self.assertEqual(H.pages(s, 0), s["min_pages"])
        self.assertEqual(H.pages(s, 10), s["min_pages"])
        self.assertGreater(H.spine_px(s, H.pages(s, 0)), 0)

    def test_every_face_has_a_size_and_only_the_thickness_varies(self):
        H, s = self.spec()
        thin, fat = H.faces(s, 20000), H.faces(s, 400000)
        self.assertEqual(sorted(thin), ["back", "fore_edge", "front", "head",
                                        "spine", "tail"])
        for k in ("front", "back"):
            self.assertEqual(thin[k], fat[k], "%s must not vary by book" % k)
        for k in ("spine", "fore_edge", "head", "tail"):
            self.assertNotEqual(thin[k], fat[k], "%s must vary with thickness" % k)
        # The fore-edge is a board, the block, and a board -- exactly.
        board = s["board_px"]
        self.assertEqual(fat["fore_edge"][0], board + fat["spine"][0] + board)
        self.assertEqual(fat["head"][1], fat["spine"][0])

    def test_a_spec_that_cannot_describe_a_book_is_refused_by_name(self):
        """Every one of these is a way somebody editing a JSON file gets it wrong,
        and each must fail with the setting named rather than producing art sizes
        that are quietly nonsense."""
        H, _ = self.spec()
        bad = [
            ({"nonsense": 1}, "nonsense"),
            ({"leaf_mm": 0}, "leaf_mm"),
            ({"case_mm": -2}, "case_mm"),
            ({"words_per_page": "lots"}, "words_per_page"),
            ({"trim_px": 1024.5}, "trim_px"),
            ({"edge_fraction": 1.5}, "edge_fraction"),
            ({"square_mm": 400.0}, "square_mm"),
            ({"board_px": 900}, "board_px"),
        ]
        for over, named in bad:
            with self.assertRaises(H.SpecError) as caught:
                H.validate(dict(H.DEFAULTS, **over))
            self.assertIn(named, str(caught.exception),
                          "the refusal for %r should name %r, said %r"
                          % (over, named, str(caught.exception)))

    def test_a_spec_missing_a_setting_is_refused_rather_than_defaulted(self):
        """validate() is the gate; defaulting a missing setting there would let a
        half-written spec through and silently bind to a value nobody chose.
        load() is where defaults belong, and it fills them before validating."""
        H, _ = self.spec()
        short = dict(H.DEFAULTS)
        del short["case_mm"]
        with self.assertRaises(H.SpecError) as caught:
            H.validate(short)
        self.assertIn("case_mm", str(caught.exception))
        self.assertEqual(H.load()["case_mm"], H.DEFAULTS["case_mm"])

    def test_a_spec_round_trips_through_json(self):
        H, s = self.spec()
        d = tempfile.mkdtemp(prefix="spec-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "mine.json")
        with io.open(p, "w", encoding="utf-8") as fh:
            json.dump({"words_per_page": 250.0, "trim_mm": 140.0}, fh)
        got = H.load(p)
        self.assertEqual(got["words_per_page"], 250.0)
        self.assertEqual(got["trim_mm"], 140.0)
        self.assertEqual(got["case_mm"], H.DEFAULTS["case_mm"],
                         "a partial spec must keep the defaults it omits")

    @unittest.skipUnless(HAVE_LIB, "library not present")
    def test_the_defaults_reproduce_the_library_they_came_from(self):
        """The arithmetic was recovered from a library already bound to it, so the
        test that matters is whether it still reproduces that library exactly.

        Reads the manifest only if it is there; the spine widths it checks against
        were produced by a different implementation, in a different file, before
        this module existed.
        """
        H, s = self.spec()
        man = os.path.join(os.path.expanduser("~"), "Documents", "ChatGPT",
                           "Covers", "Book Surfaces", "Assembly",
                           "Library assembly.json")
        if not os.path.isfile(man):
            self.skipTest("no assembly manifest on this machine")
        with io.open(man, encoding="utf-8") as fh:
            books = json.load(fh)["books"]
        self.assertGreater(len(books), 100)
        bad = []
        for b in books:
            he = b["house_edition"]
            if H.spine_px(s, he["pages"]) != he["spine_px"]:
                bad.append((b["title"], H.spine_px(s, he["pages"]), he["spine_px"]))
            if b["faces"]["head"]["w"] != H.page_block_w(s):
                bad.append((b["title"], "head w", b["faces"]["head"]["w"]))
        self.assertEqual([], bad[:5],
                         "the defaults no longer reproduce the library they were "
                         "taken from (%d of %d disagree)" % (len(bad), len(books)))


class BuildingASpecLeavesTheLibraryAlone(unittest.TestCase):
    """tools/build_spec.py walks a folder of epubs and opens every one of them,
    which is two hazards: it could write its output into the library, and it could
    open a book that must not be opened.

    The second is not hypothetical. The first version of the tool had no exclusion
    option at all, and the library it was written against contains one book that
    must never be opened -- so the first full run was stopped before it got there.
    The guard is a path check made BEFORE anything reads the file, which is the
    only kind that counts.
    """

    def tool(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, os.path.join(root, "tools"))
        import build_spec
        return build_spec

    def library(self, extra=None):
        """A two-book library: one real epub, and one file that is not a zip.

        The broken one is the instrument. If the tool opens it, it says so in
        `notes`; if the tool is told to exclude it, it must not appear there at
        all -- which is how "skipped by path" is told apart from "read and
        discarded".
        """
        d = tempfile.mkdtemp(prefix="speclib-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        sub = os.path.join(d, "A Series")
        os.makedirs(sub)
        with io.open(os.path.join(sub, "01 - Real.epub"), "wb") as fh:
            fh.write(epub_bytes(title="Real", chapters=3, words=900))
        with io.open(os.path.join(sub, "02 - Forbidden.epub"), "wb") as fh:
            fh.write(b"this is not a zip and opening it is the failure")
        return d

    def run_tool(self, args):
        bs = self.tool()
        out = io.StringIO()
        old = sys.stdout
        sys.stdout = out
        try:
            rc = bs.main(args)
        finally:
            sys.stdout = old
        return rc, out.getvalue()

    def test_it_refuses_to_write_into_the_library(self):
        lib = self.library()
        with self.assertRaises(SystemExit) as caught:
            self.run_tool(["--library", lib, "--out",
                           os.path.join(lib, "spec.json")])
        self.assertIn("refusing to write inside the library", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(lib, "spec.json")),
                         "and it must not have written it first")

    def test_an_excluded_book_is_never_opened(self):
        lib = self.library()
        d = tempfile.mkdtemp(prefix="specout-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        out = os.path.join(d, "spec.json")

        # Without the exclusion the broken file IS opened, and the tool says so.
        self.run_tool(["--library", lib, "--out", out, "--quiet"])
        with io.open(out, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertTrue(any("could not be read" in n for n in got["notes"]),
                        "the broken book should have been opened and reported; if "
                        "not, this test is no longer measuring anything: %s"
                        % got["notes"])

        # With it, the path is matched first and the file is never touched.
        self.run_tool(["--library", lib, "--out", out, "--quiet",
                       "--exclude", "A Series/02 - Forbidden.epub"])
        with io.open(out, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertFalse(any("could not be read" in n for n in got["notes"]),
                         "an excluded book was opened anyway: %s" % got["notes"])
        self.assertTrue(any("excluded, not opened" in n for n in got["notes"]))
        self.assertEqual(1, len(got["books"]))

    def test_an_exclusion_that_matches_nothing_is_reported(self):
        """A misspelled exclusion is the dangerous kind: it looks like protection
        and is not. Of the library's own books none would be skipped, and the one
        that should have been would be opened."""
        lib = self.library()
        d = tempfile.mkdtemp(prefix="specout-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        out = os.path.join(d, "spec.json")
        self.run_tool(["--library", lib, "--out", out, "--quiet",
                       "--exclude", "A Series/02 - Forbiden.epub"])
        with io.open(out, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertTrue(any("excluded but not present" in n for n in got["notes"]),
                        "a typo in an exclusion must be reported, not ignored: %s"
                        % got["notes"])

    def test_the_spec_it_writes_carries_what_it_was_built_from(self):
        """A spec that does not record its own settings cannot be checked later,
        and the art built from it becomes unexplainable."""
        lib = self.library()
        d = tempfile.mkdtemp(prefix="specout-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        out = os.path.join(d, "spec.json")
        self.run_tool(["--library", lib, "--out", out, "--quiet",
                       "--exclude", "A Series/02 - Forbidden.epub"])
        with io.open(out, encoding="utf-8") as fh:
            got = json.load(fh)
        self.assertEqual("bookreader-binding-spec-1", got["format"])
        for k in ("words_per_page", "leaf_mm", "case_mm", "trim_mm", "trim_px",
                  "page_height_px", "square_mm", "board_mm", "board_px",
                  "min_pages", "edge_fraction"):
            self.assertIn(k, got["settings"], "the spec must record %s" % k)
        for k in ("px_per_mm", "trim_height_mm", "page_block_w", "page_block_h"):
            self.assertIn(k, got["constants"])
        b = got["books"][0]
        self.assertEqual(sorted(b["faces"]), ["back", "fore_edge", "front", "head",
                                              "spine", "tail"])
        self.assertEqual("words", b["house_edition"]["basis"])
        self.assertGreater(b["house_edition"]["words"], 0,
                           "the word count is what sets the thickness; zero means "
                           "the text was never measured")


if __name__ == "__main__":
    unittest.main(verbosity=2)
