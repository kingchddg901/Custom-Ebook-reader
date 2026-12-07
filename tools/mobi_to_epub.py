"""Convert a Palm database book -- .mobi, .prc, .azw -- to epub. No dependencies.

    python tools/mobi_to_epub.py <file-or-folder> <staging-folder> [--force]

Staging, never the library: conversion is the lossy step and the result is worth
looking at before it lands on a shelf. Nothing here writes to the library.

**Why this can be hand-rolled at all.** The format's hard part is its compression,
and there are three kinds: none, PalmDOC LZ77, and HUFF/CDIC. HUFF/CDIC is a few
hundred lines of Huffman tables and is the reason people reach for a library.
Measured across all 110 Palm files on this machine on 2026-12-06: every one is
PalmDOC, and not one is HUFF/CDIC. PalmDOC is the twenty-five lines in
`unpalmdoc` below. A file that does use HUFF/CDIC is refused by name rather than
mangled -- see `read`.

**What is inside turns out to be HTML already**, in both populations:

- A `BOOKMOBI` file has a MOBI header: text encoding, the first image record,
  and an EXTH block with author, publisher, rights and the cover's image index.
- A `TEXtREAd` file -- Baen's own .prc -- has no MOBI header, but its payload
  opens with an OEB `<dc-metadata>` block carrying title, creator and ISBNs.

So the conversion is mostly repackaging, and the care goes into three places:
the links, the chapter breaks, and the markup.

**Links are byte offsets.** `<a filepos=0000035912>` points at a byte position in
the decompressed payload, not at an id. So anchors are inserted at those offsets
BEFORE the bytes are decoded to text, working from the end backwards so that
inserting one does not move the next.

**Chapter breaks differ by population.** MOBI marks them with `<mbp:pagebreak/>`
and the Dreeson file has 76. The Baen .prc has none at all, and is split on its
`<h1>` headings instead -- 40 of them in Star Soldiers. Neither is guessed at:
`split_points` looks and says which it used.

**The markup is HTML 4 with unquoted attributes**, which no epub reader is
obliged to accept. It is re-emitted through `html.parser` with a tag stack, so
what comes out is well-formed: quoted attributes, closed paragraphs, void
elements self-closed. The documents are named `.html` and declared
`application/xhtml+xml`, which is exactly what the books already on the shelf do
-- and the phone's WebView downloads a document served as XHTML instead of
rendering it, so the extension is load-bearing.
"""
import argparse
import html
import io
import os
import re
import struct
import sys
import zipfile
from html.parser import HTMLParser

PALM_HEADER = 78
COMPRESSION = {1: "none", 2: "PalmDOC LZ77", 17480: "HUFF/CDIC"}

# Elements that never have content, so they close themselves.
VOID = {"br", "hr", "img", "meta", "link", "input", "area", "base", "col"}
# Elements that cannot sit inside a paragraph: seeing one closes an open <p>.
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul",
         "ol", "li", "table", "tr", "td", "th", "pre", "hr", "center"}
# Dropped entirely: MOBI's own furniture, and markup an epub has no use for.
DROP = {"guide", "reference", "mbp:pagebreak", "mbp:frameset", "mbp:slave-frameset",
        "dc-metadata", "oebpackage", "metadata", "x-metadata", "font", "style"}

IMAGE_MAGIC = ((b"\xff\xd8\xff", "jpg", "image/jpeg"),
               (b"\x89PNG", "png", "image/png"),
               (b"GIF8", "gif", "image/gif"),
               (b"BM", "bmp", "image/bmp"))


def say(msg):
    print(msg, flush=True)


# ---- the container -----------------------------------------------------------

def records(blob):
    """Every record in the Palm database, as (start, end) byte pairs.

    The header is a fixed 78 bytes and has not changed since 1996; what follows
    is an 8-byte entry per record whose first four bytes are its offset. The
    last record runs to the end of the file, which is why the list is closed
    with len(blob) rather than another offset.
    """
    if len(blob) < PALM_HEADER + 8:
        raise ValueError("too short to be a Palm database")
    count, = struct.unpack(">H", blob[76:78])
    offs = []
    for i in range(count):
        at = PALM_HEADER + i * 8
        offs.append(struct.unpack(">I", blob[at:at + 4])[0])
    offs.append(len(blob))
    return [(offs[i], offs[i + 1]) for i in range(count)]


def unpalmdoc(data):
    """PalmDOC LZ77, which is the whole of the compression this format needs here.

    Four cases, decided by the first byte: a literal run, a single literal, a
    back-reference into what has been written already, or a space followed by a
    letter. The back-reference may overlap what it is copying -- it is how runs
    are encoded -- so it is copied one byte at a time rather than sliced.
    """
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        i += 1
        if b == 0:
            out.append(0)
        elif b <= 8:
            out += data[i:i + b]
            i += b
        elif b <= 0x7F:
            out.append(b)
        elif b <= 0xBF:
            if i >= n:
                break
            pair = (b << 8) | data[i]
            i += 1
            dist, length = (pair >> 3) & 0x7FF, (pair & 7) + 3
            if dist == 0 or dist > len(out):
                break
            for _ in range(length):
                out.append(out[-dist])
        else:
            out.append(0x20)
            out.append(b ^ 0x80)
    return bytes(out)


class Book(object):
    """What a Palm file turns out to hold, before any of it becomes an epub."""

    def __init__(self):
        self.title = ""
        self.authors = []
        self.publisher = ""
        self.date = ""
        self.language = "en"
        self.identifier = ""
        self.payload = b""          # raw bytes: filepos offsets index THIS
        self.encoding = "cp1252"
        self.images = []            # [(bytes, ext, media-type)]
        self.cover = None           # index into self.images
        self.kind = ""


def _exth(block, book):
    """Author, publisher and the rest, out of a MOBI EXTH block."""
    if block[:4] != b"EXTH":
        return
    count, = struct.unpack(">I", block[8:12])
    at = 12
    for _ in range(count):
        if at + 8 > len(block):
            break
        tag, length = struct.unpack(">II", block[at:at + 8])
        raw = block[at + 8:at + length]
        at += max(length, 8)
        text = raw.decode("utf-8", "replace").strip()
        if tag == 100:
            book.authors.append(html.unescape(text))
        elif tag == 101:
            book.publisher = html.unescape(text)
        elif tag == 106:
            book.date = text
        elif tag == 104 and not book.identifier:
            book.identifier = "isbn:" + re.sub(r"[^0-9Xx]", "", text)
        elif tag == 503 and text:
            book.title = html.unescape(text)
        elif tag == 524 and text:
            book.language = text.split("-")[0].lower()
        elif tag == 201 and len(raw) == 4:
            n, = struct.unpack(">I", raw)
            if n != 0xFFFFFFFF:
                book.cover = n


def _dc_metadata(payload, book):
    """Title and author out of the OEB block a TEXtREAd file opens with.

    Baen's .prc carry a real Dublin Core header inside the text itself, which is
    the only metadata those files have -- the Palm header holds nothing but a
    32-character name.
    """
    head = payload[:8000].decode("latin-1", "replace")
    for tag, attr in (("Title", "title"), ("Publisher", "publisher"),
                      ("Language", "language")):
        m = re.search(r"<dc:%s[^>]*>(.*?)</dc:%s>" % (tag, tag), head,
                      re.I | re.S)
        if m and m.group(1).strip():
            setattr(book, attr, html.unescape(m.group(1).strip()))
    for m in re.finditer(r"<dc:Creator[^>]*>(.*?)</dc:Creator>", head, re.I | re.S):
        who = html.unescape(m.group(1).strip())
        if who:
            book.authors.append(who)
    m = re.search(r'<dc:Identifier[^>]*scheme="ISBN[^"]*"[^>]*>(.*?)</dc:Identifier>',
                  head, re.I | re.S)
    if m:
        book.identifier = "isbn:" + re.sub(r"[^0-9Xx]", "", m.group(1))


def read(path):
    """-> Book, or ValueError naming what is wrong with the file."""
    with open(path, "rb") as fh:
        blob = fh.read()
    recs = records(blob)
    if not recs:
        raise ValueError("no records")
    book = Book()
    book.kind = blob[60:68].decode("latin-1", "replace")

    r0 = blob[recs[0][0]:recs[0][1]]
    if len(r0) < 16:
        raise ValueError("first record is too short to be a PalmDOC header")
    comp, _, text_len, text_recs, _rec_size, _ = struct.unpack(">HHIHHI", r0[:16])
    if comp == 17480:
        raise ValueError("HUFF/CDIC compression, which this does not implement")
    if comp not in (1, 2):
        raise ValueError("unknown compression %d" % comp)

    first_image = None
    if r0[16:20] == b"MOBI":
        hdr_len, _type, enc, _uid, _ver = struct.unpack(">IIIII", r0[20:40])
        book.encoding = {65001: "utf-8", 1252: "cp1252"}.get(enc, "cp1252")
        if hdr_len >= 108:
            n, = struct.unpack(">I", r0[108:112])
            if 0 < n < len(recs):
                first_image = n
        if hdr_len >= 132:
            flags, = struct.unpack(">I", r0[128:132])
            if flags & 0x40:
                _exth(r0[16 + hdr_len:], book)

    chunks = []
    for a, b in recs[1:1 + text_recs]:
        piece = blob[a:b]
        chunks.append(unpalmdoc(piece) if comp == 2 else piece)
    book.payload = b"".join(chunks)[:text_len] if text_len else b"".join(chunks)

    if r0[16:20] != b"MOBI":
        _dc_metadata(book.payload, book)

    # A MOBI says where its images start. A TEXtREAd does not say anything at
    # all, so the records after the text are sniffed instead -- Star Soldiers
    # has one picture and referred to it by recindex, which would otherwise have
    # been dropped on the floor with nothing said.
    start = first_image if first_image else 1 + text_recs
    for a, b in recs[start:]:
        data = blob[a:b]
        for magic, ext, mime in IMAGE_MAGIC:
            if data[:len(magic)] == magic:
                book.images.append((data, ext, mime))
                break
        else:
            book.images.append(None)            # keep recindex aligned

    if not book.title:
        book.title = _title_from_text(book)
    if not book.title:
        # The Palm name is 32 characters with spaces written as underscores,
        # which is a filename rather than a title.
        name = blob[:32].split(b"\0")[0].decode("latin-1", "replace")
        book.title = name.replace("_", " ").strip()
    if not book.title:
        book.title = os.path.splitext(os.path.basename(path))[0].replace("_", " ")
    return book


def _title_from_text(book):
    """The book's own first heading, preferred over the name in the container.

    The Palm name is a 32-byte field, and whoever packs a book that does not fit
    squeezes it: two Baen files here carry `East_of_the_-st_of_the_Moon` and
    `Neighborhood-h_Final_Report`, which is what the file says and not what the
    book is called. The first <h1> has it right in both, usually with the author
    appended -- "East of the Sun and West of the Moon by John Ringo" -- so the
    trailing "by ..." comes off when it names an author already known.
    """
    head = book.payload[:20000].decode(book.encoding, "replace")
    m = re.search(r"<h1[^>]*>(.*?)</h1>", head, re.I | re.S)
    if not m:
        return ""
    title = html.unescape(" ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split()))
    # Strip a trailing "by ..." only when it actually names one of the authors
    # this file has already declared. A blanket rule would eat the title of
    # anything called "Murder by Death", and the tail is not always the author
    # list verbatim -- "by John Ringo, Linda Evans" against two EXTH records.
    # The greedy prefix anchors this on the LAST "by", not the first: a book
    # called "Murder by Death by John Ringo" must lose the attribution and keep
    # the title, and searching forwards would cut it down to "Murder".
    cut = re.match(r"^(.*)\s+by\s+(.{2,90})$", title, re.I | re.S)
    if cut:
        tail = cut.group(2).lower()
        surnames = [a.split()[-1].lower() for a in book.authors if a.split()]
        if any(s in tail for s in surnames):
            title = cut.group(1)
    return title.strip(" -—:")


# ---- links, which are byte offsets --------------------------------------------

def plant_anchors(payload):
    """Put an id at every byte offset a `filepos` link points at.

    Backwards through the file on purpose: inserting at offset N moves every
    offset after it, so the targets are planted from the end and each one is
    still correct when its turn comes. Done on BYTES because that is what the
    offsets count -- doing it after decoding would be off by one for every
    non-ASCII character earlier in the book.
    """
    targets = sorted({int(m.group(1))
                      for m in re.finditer(rb'filepos=["\']?(\d+)', payload)})
    targets = [t for t in targets if 0 < t <= len(payload)]
    out = payload
    for t in reversed(targets):
        out = out[:t] + (b'<a id="fp%d"></a>' % t) + out[t:]
    return out, targets


# ---- markup -------------------------------------------------------------------

class Tidy(HTMLParser):
    """Re-emit HTML 4 as well-formed XHTML, with a stack so nothing is left open.

    The input has unquoted attributes and paragraphs that never close, which is
    legal HTML and not legal XML. Rather than repair it with regexes -- which is
    where this sort of tool usually goes wrong -- it is parsed and written out
    again, and the stack is emptied at the end of every chapter so a tag opened
    before a break cannot leak into the next one.
    """

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.out = []
        self.stack = []

    def _close_to(self, name):
        if name not in self.stack:
            return
        while self.stack:
            top = self.stack.pop()
            self.out.append("</%s>" % top)
            if top == name:
                return

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP:
            return
        if tag in BLOCK and "p" in self.stack:
            self._close_to("p")
        bits = []
        for k, v in attrs:
            k = k.lower()
            if k.startswith("on") or k in ("filepos", "recindex", "height", "width"):
                continue
            bits.append(' %s="%s"' % (k, html.escape(v or "", quote=True)))
        if tag in VOID:
            self.out.append("<%s%s/>" % (tag, "".join(bits)))
        else:
            self.out.append("<%s%s>" % (tag, "".join(bits)))
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag.lower() in DROP:
            return
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID:
            self._close_to(tag.lower())

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP or tag in VOID:
            return
        self._close_to(tag)

    def handle_data(self, data):
        self.out.append(html.escape(data, quote=False))

    def finish(self):
        while self.stack:
            self.out.append("</%s>" % self.stack.pop())
        return "".join(self.out)


def tidy(fragment):
    p = Tidy()
    p.feed(fragment)
    p.close()
    return p.finish()


def rewrite_links(fragment, where):
    """filepos byte offsets become hrefs into whichever document holds them."""
    def one(m):
        target = int(m.group(1))
        doc = where.get(target)
        return 'href="%s#fp%d"' % (doc, target) if doc else 'href="#fp%d"' % target
    return re.sub(r'filepos=["\']?(\d+)["\']?', one, fragment)


def rewrite_images(fragment, images):
    """`recindex` is a one-based index into the image records."""
    def one(m):
        n = int(m.group(1))
        got = images.get(n)
        return 'src="images/%s"' % got if got else 'alt=""'
    return re.sub(r'recindex=["\']?(\d+)["\']?', one, fragment)


# ---- chapters -----------------------------------------------------------------

def split_points(text):
    """Where the chapters begin, and which marker said so.

    Looked at rather than assumed: MOBI writes <mbp:pagebreak/> and a Baen .prc
    writes none at all, so a converter that only knew one of them would turn
    half the shelf into a single enormous document and look like it worked.
    """
    breaks = [m.start() for m in re.finditer(r"<mbp:pagebreak[^>]*>", text, re.I)]
    if len(breaks) >= 3:
        return breaks, "mbp:pagebreak"
    heads = [m.start() for m in re.finditer(r"<h1\b", text, re.I)]
    if len(heads) >= 3:
        return heads, "h1"
    return [], "none"


def chapter_title(fragment, n):
    for tag in ("h1", "h2", "h3", "title"):
        m = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), fragment, re.I | re.S)
        if m:
            text = re.sub(r"<[^>]+>", " ", m.group(1))
            text = html.unescape(" ".join(text.split()))[:80]
            if text:
                return text
    return "Part %d" % n


# ---- writing ------------------------------------------------------------------

PAGE = ('<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        '<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>'
        '<title>%s</title></head>\n<body>\n%s\n</body>\n</html>\n')


def build(book, out_path):
    """-> (chapters, images, how the chapters were found)"""
    payload, _targets = plant_anchors(book.payload)
    text = payload.decode(book.encoding, "replace")

    cuts, how = split_points(text)
    pieces = []
    if cuts:
        bounds = [0] + cuts + [len(text)]
        for i in range(len(bounds) - 1):
            piece = text[bounds[i]:bounds[i + 1]]
            if piece.strip():
                pieces.append(piece)
    else:
        pieces = [text]

    names = ["content/chap%03d.html" % i for i in range(len(pieces))]
    where = {}
    for name, piece in zip(names, pieces):
        for m in re.finditer(r'<a id="fp(\d+)"></a>', piece):
            where[int(m.group(1))] = os.path.basename(name)

    kept = {}
    for i, got in enumerate(book.images, start=1):
        if got:
            data, ext, mime = got
            kept[i] = "img%03d.%s" % (i, ext)

    chapters = []
    for i, (name, piece) in enumerate(zip(names, pieces)):
        body = rewrite_images(rewrite_links(piece, where), kept)
        chapters.append((name, chapter_title(body, i), tidy(body)))

    _write(book, out_path, chapters, kept)
    return len(chapters), len([k for k in kept]), how


def _opf(book, chapters, kept):
    def esc(s):
        return html.escape(s or "", quote=True)
    ident = book.identifier or ("palm:" + re.sub(r"\W+", "", book.title)[:40])
    items, spine = [], []
    for i, (name, _title, _body) in enumerate(chapters):
        items.append('    <item id="c%d" href="%s" media-type="application/xhtml+xml"/>'
                     % (i, name))
        spine.append('    <itemref idref="c%d"/>' % i)
    for n, fname in sorted(kept.items()):
        mime = next((m for _x, e, m in IMAGE_MAGIC if fname.endswith(e)), "image/jpeg")
        items.append('    <item id="i%d" href="content/images/%s" media-type="%s"/>'
                     % (n, fname, mime))
    cover = ""
    if book.cover is not None and (book.cover + 1) in kept:
        cover = '    <meta name="cover" content="i%d"/>\n' % (book.cover + 1)
    authors = "\n".join(
        '    <dc:creator opf:role="aut">%s</dc:creator>' % esc(a)
        for a in book.authors) or "    <dc:creator>Unknown</dc:creator>"
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"'
        ' unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:opf="http://www.idpf.org/2007/opf">\n'
        '    <dc:title>%s</dc:title>\n%s\n'
        '    <dc:language>%s</dc:language>\n'
        '    <dc:identifier id="bookid">%s</dc:identifier>\n'
        '%s%s%s  </metadata>\n'
        '  <manifest>\n'
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>\n'
        '%s\n  </manifest>\n'
        '  <spine toc="ncx">\n%s\n  </spine>\n'
        '</package>\n'
        % (esc(book.title), authors, esc(book.language), esc(ident),
           ('    <dc:publisher>%s</dc:publisher>\n' % esc(book.publisher))
           if book.publisher else "",
           ('    <dc:date>%s</dc:date>\n' % esc(book.date)) if book.date else "",
           cover, "\n".join(items), "\n".join(spine)))


def _ncx(book, chapters):
    points = []
    for i, (name, title, _body) in enumerate(chapters):
        points.append(
            '    <navPoint id="n%d" playOrder="%d">\n'
            '      <navLabel><text>%s</text></navLabel>\n'
            '      <content src="%s"/>\n    </navPoint>'
            % (i, i + 1, html.escape(title, quote=True), name))
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        '  <head><meta name="dtb:uid" content="%s"/></head>\n'
        '  <docTitle><text>%s</text></docTitle>\n'
        '  <navMap>\n%s\n  </navMap>\n</ncx>\n'
        % (html.escape(book.identifier or book.title, quote=True),
           html.escape(book.title, quote=True), "\n".join(points)))


CONTAINER = ('<?xml version="1.0" encoding="utf-8"?>\n'
             '<container version="1.0"'
             ' xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
             '  <rootfiles><rootfile full-path="content.opf"'
             ' media-type="application/oebps-package+xml"/></rootfiles>\n'
             '</container>\n')


def _write(book, out_path, chapters, kept):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        # mimetype first and STORED, which is the one thing about an epub's zip
        # that is not merely convention.
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                   compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("content.opf", _opf(book, chapters, kept))
        z.writestr("toc.ncx", _ncx(book, chapters))
        for name, title, body in chapters:
            z.writestr(name, PAGE % (html.escape(title, quote=True), body))
        for n, fname in sorted(kept.items()):
            data = book.images[n - 1][0]
            z.writestr("content/images/" + fname, data)


# ---- the command ---------------------------------------------------------------

def sources(where):
    if os.path.isfile(where):
        return [where]
    out = []
    for dirpath, _dirs, files in os.walk(where):
        for f in sorted(files):
            if f.lower().endswith((".mobi", ".prc", ".azw")):
                out.append(os.path.join(dirpath, f))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("src", help="a Palm file, or a folder to walk")
    ap.add_argument("staging", help="where the epubs go -- never the library")
    ap.add_argument("--force", action="store_true",
                    help="convert again even if the output is already there")
    a = ap.parse_args(argv)

    files = sources(a.src)
    if not files:
        say("nothing to convert under %s" % a.src)
        return 1
    say("%d file(s) to convert" % len(files))
    done = skipped = failed = 0
    for i, path in enumerate(files, 1):
        stem = os.path.splitext(os.path.basename(path))[0]
        out = os.path.join(a.staging, stem + ".epub")
        if os.path.isfile(out) and not a.force:
            say("  [%d/%d] already there: %s" % (i, len(files), stem[:50]))
            skipped += 1
            continue
        try:
            book = read(path)
            n, imgs, how = build(book, out)
        except Exception as e:                       # noqa: BLE001 -- reported, not hidden
            say("  [%d/%d] FAILED %s: %s" % (i, len(files), stem[:40], e))
            failed += 1
            continue
        say("  [%d/%d] %s -- %d chapters by %s, %d images, %s"
            % (i, len(files), stem[:40], n, how, imgs,
               " + ".join(book.authors) or "no author"))
        done += 1
    say("converted %d, skipped %d, failed %d" % (done, skipped, failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
