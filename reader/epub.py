"""EPUB internals: the OPF, the spine, the NCX table of contents, the cover.

Two rules here are load-bearing, both learned the hard way:

  * Content documents are resolved from the manifest's MEDIA-TYPE, never the file
    extension. One book in this library (White Fang, from Feedbooks) names its XHTML
    files "*.xml"; an extension-based reader renders it as an empty book.

  * A resource is only ever served if its name is already in the zip's namelist. User
    input never reaches the filesystem and never gets joined onto a real path, so there
    is no traversal to defend against.
"""
import hashlib
import re
from collections import Counter
import os
import posixpath
import threading
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from . import imgsize

XHTML_MT = {"application/xhtml+xml", "text/html", "application/x-dtbook+xml"}
IMG_MT = {"image/jpeg", "image/jpg", "image/png", "image/gif", "image/webp", "image/svg+xml"}
NCX_MT = "application/x-dtbncx+xml"

# A chapter heading is not always an <h1>. In the Tales of Alvin Maker it is a
# bold <p>, in Songmaster a <p class="P-h">, and those books were serving menus
# of "Part 1".."Part 32" because the label scan read headings only. These three
# patterns are the paragraph fallback; see Epub._paragraph_label for why it is
# deliberately hard to satisfy.
#
# Raw strings throughout. "\b" written into a plain string is BACKSPACE and
# converts silently -- this file has been bitten by that twice.
_P_EL = re.compile(r"(?is)<p\b[^>]*>(.*?)</p>")
_HEAD_EL = re.compile(r"(?is)<head\b[^>]*>.*?</head>")
_HEADING_WORD = re.compile(
    r"(?i)^(?:chapter|part|book|prologue|epilogue|interlude|foreword"
    r"|afterword|preface|introduction)\b")
_BARE_NUMBER = re.compile(r"(?i)^(?:[0-9]{1,3}|[ivxlcdm]{1,7})[.:]?$")

_cache = {}
_lock = threading.Lock()


def _text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _percent_decoded(path):
    """The percent-decoded form of a reference, or None if decoding changes nothing.

    An href in the OPF and a src in the NCX are URL references, so a character that
    is perfectly legal in a zip entry name may arrive escaped. Megamorphs #3 writes
    "Elfangor%27s_Secre_split_000.html" for an entry holding a literal apostrophe.
    """
    if "%" not in path:
        return None
    try:
        dec = urllib.parse.unquote(path, errors="strict")
    except (UnicodeDecodeError, ValueError):
        return None
    return dec if dec != path else None


def _without_numbers(s):
    """The label with its page number taken out, so two pages of the same running
    header compare equal."""
    return " ".join(w for w in s.split() if not w.strip(".,:-()[]").isdigit())


def _words(s):
    return {w for w in re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split() if w}


# Does the label carry anything at all? "***" does not, and numbering it helps nobody.
_ALNUM = re.compile("[A-Za-z0-9]")


class Epub:
    """A parsed epub. Structure is cached; byte reads always reopen the file.

    zipfile.ZipFile is not safe for concurrent reads through one object, and this server
    is threaded, so the parse is shared and the reads are not.
    """

    def __init__(self, path):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.names = set(z.namelist())
            self.opf_path = self._find_opf(z)
            self.opf_dir = posixpath.dirname(self.opf_path)
            root = ET.fromstring(z.read(self.opf_path))
            self._parse_opf(root)
            self.toc = self._parse_ncx(z)

    # ---- construction -------------------------------------------------------

    def _find_opf(self, z):
        root = ET.fromstring(z.read("META-INF/container.xml"))
        for e in root.iter():
            if _local(e.tag) == "rootfile" and e.get("full-path"):
                return e.get("full-path")
        raise ValueError(f"no rootfile in container.xml: {self.path}")

    def _join(self, base_dir, path):
        """base_dir + path, normalised the way a zip entry name is written."""
        return posixpath.normpath(posixpath.join(base_dir, path)) if base_dir else \
            posixpath.normpath(path)

    def _in_zip(self, base_dir, path):
        """base_dir + path -> a real name in the zip, or None.

        The escaped form is tried first, so a book that already resolves keeps the
        name it always had; the decoded retry only ever turns a None into a hit.
        Without it, an escaped href resolves to nothing, the manifest fallback in
        _parse_opf is empty for the same reason, and the book reads as no text at
        all -- Megamorphs #3 came to 5 characters and raised nothing.
        """
        for cand in (path, _percent_decoded(path)):
            if cand is None:
                continue
            p = self._join(base_dir, cand)
            if p in self.names:
                return p
        return None

    def _resolve(self, href):
        """An href relative to the OPF -> a real name in the zip, or None."""
        if not href:
            return None
        return self._in_zip(self.opf_dir, href.split("#", 1)[0])

    def _parse_opf(self, root):
        self.manifest = {}          # id -> {"href", "mt", "props", "name"}
        self.meta = {}
        self.identifiers = []
        self.authors = []
        for e in root.iter():
            t = _local(e.tag)
            if t == "item":
                i = e.get("id")
                if not i:
                    continue
                self.manifest[i] = {
                    "href": e.get("href") or "",
                    "mt": (e.get("media-type") or "").lower(),
                    "props": (e.get("properties") or "").split(),
                    "name": self._resolve(e.get("href")),
                }
            elif t == "title" and "title" not in self.meta:
                self.meta["title"] = _text(e)
            elif t == "creator":
                v = _text(e)
                if v:
                    self.authors.append(v)
            elif t == "language" and "language" not in self.meta:
                self.meta["language"] = _text(e)
            elif t == "identifier":
                v = _text(e)
                if v:
                    self.identifiers.append(v)
            elif t == "meta":
                n, c = e.get("name"), e.get("content")
                if n and c is not None:
                    self.meta.setdefault("x:" + n, c)
                prop = e.get("property")
                if prop:
                    self.meta.setdefault(prop, _text(e))

        self.spine = []             # zip names, in reading order
        self.spine_ids = []
        for e in root.iter():
            if _local(e.tag) == "itemref":
                it = self.manifest.get(e.get("idref"))
                if it and it["name"] and it["mt"] in XHTML_MT:
                    self.spine.append(it["name"])
                    self.spine_ids.append(e.get("idref"))

        # A spine that resolved to nothing is a parse failure, not an empty book.
        if not self.spine:
            self.spine = [m["name"] for m in self.manifest.values()
                          if m["mt"] in XHTML_MT and m["name"]]
            self.spine_ids = [None] * len(self.spine)

    def _parse_ncx(self, z):
        ncx = next((m for m in self.manifest.values()
                    if m["mt"] == NCX_MT and m["name"]), None)
        if not ncx:
            return []
        try:
            root = ET.fromstring(z.read(ncx["name"]))
        except Exception:
            return []
        ncx_dir = posixpath.dirname(ncx["name"])
        index = {n: i for i, n in enumerate(self.spine)}
        out = []

        def walk(el, depth):
            for ch in el:
                if _local(ch.tag) != "navPoint":
                    continue
                label, src = "", ""
                for d in ch.iter():
                    dt = _local(d.tag)
                    if dt == "text" and not label:
                        label = _text(d)
                    elif dt == "content" and not src:
                        src = d.get("src") or ""
                if src:
                    frag = src.split("#", 1)[1] if "#" in src else ""
                    base = src.split("#", 1)[0]
                    # The escaped src has to be retried decoded here too, or a book
                    # whose spine resolves still loses every chapter: the name would
                    # not match a spine entry, so spine stays -1 and chapters()
                    # drops it. Falling back to the plain join keeps name a string
                    # for a target that is genuinely absent from the zip.
                    name = (self._in_zip(ncx_dir, base)
                            or self._join(ncx_dir, base))
                    out.append({"label": label, "name": name, "frag": frag,
                                "spine": index.get(name, -1), "depth": depth})
                walk(ch, depth + 1)

        for el in root:
            if _local(el.tag) == "navMap":
                walk(el, 0)
        return out

    # ---- reading ------------------------------------------------------------

    def read(self, name):
        """Raw bytes of a resource, by its exact zip name. None if not in the zip."""
        if name not in self.names:
            return None
        with zipfile.ZipFile(self.path) as z:
            return z.read(name)

    def doc_hash(self, spine_index):
        """Hash of one spine document. Positions carry this so a changed book degrades
        to a percentage instead of dropping you in the wrong chapter."""
        if not 0 <= spine_index < len(self.spine):
            return ""
        b = self.read(self.spine[spine_index]) or b""
        return hashlib.sha256(b).hexdigest()[:16]

    def cover(self):
        """-> {"name", "w", "h", "fmt", "bytes", "how"} or None.

        Rules in order; "how" records which one fired, so a census can tell a declared
        cover from one found by naming convention.
        """
        cand = []
        cid = self.meta.get("x:cover")
        if cid and cid in self.manifest and self.manifest[cid]["mt"] in IMG_MT:
            cand.append((self.manifest[cid], "meta-cover"))
        elif cid:
            # The spec says content= holds a manifest item ID. 19 books in this library
            # put the HREF there instead. Most were caught by accident further down,
            # because their path contains the word "cover" -- but Knife of Dreams points
            # at "images/_123.jpg" and looked like a book with no cover at all.
            # What a book declares as its cover is its cover, even when it declares it
            # wrongly; a book that names the wrong picture is a judgement for the cover
            # review, not something to fix by ignoring it.
            want = cid.replace("\\", "/").lstrip("./")
            for m in self.manifest.values():
                if m["mt"] not in IMG_MT or not m["name"]:
                    continue
                href = (m["href"] or "").replace("\\", "/").lstrip("./")
                if href == want or m["name"].endswith("/" + want) or m["name"] == want:
                    cand.append((m, "meta-cover-by-href"))
                    break
        for m in self.manifest.values():
            if "cover-image" in m["props"] and m["mt"] in IMG_MT:
                cand.append((m, "cover-image-prop"))
        for m in self.manifest.values():
            if m["mt"] in IMG_MT and "cover" in (m["href"] or "").lower():
                cand.append((m, "named-cover"))
        # Read every candidate, then prefer one that is actually shaped like a cover.
        # Crossroads of Twilight declares its MAP as the cover and also carries a real
        # images/cover.jpg; taking the declaration at face value swapped a good portrait
        # cover for a landscape map. A book that declares the wrong picture should lose
        # to a correctly named one, while a book with only a wrong picture still shows
        # something rather than nothing.
        shaped, anything = None, None
        seen = set()
        for m, how in cand:
            if not m["name"] or m["name"] in seen:
                continue
            seen.add(m["name"])
            b = self.read(m["name"])
            if not b:
                continue
            w, h, fmt = imgsize.dims(b)
            found = {"name": m["name"], "w": w, "h": h, "fmt": fmt, "bytes": b, "how": how}
            if anything is None:
                anything = found
            if w and h and 0.45 <= w / h <= 0.95:
                shaped = found
                break
        return shaped or anything

    def media_type(self, name, body=None):
        """The content type to serve a resource as.

        XHTML is served as application/xhtml+xml WHEN THE DOCUMENT IS WELL-FORMED XML,
        and only falls back to text/html when it is not. That is the opposite of the
        obvious choice, and the obvious choice is wrong here.

        text/html looks like the safe, lenient option. But the HTML parser does not
        honour XML self-closing syntax, so `<script .../>` in a head opens a script
        element that swallows the entire rest of the file -- the body ends up empty and
        the chapter renders blank. Measured over 703 documents in 120 books: 19% of
        documents, in 28% of books, carry a self-closing tag the HTML parser misreads,
        including 35 `<script/>` and 35 `<title/>` that eat the document. Meanwhile 700
        of those 703 parse as well-formed XML, the three exceptions being `&nbsp;` alone.

        So the lenient parser is the one that loses whole chapters, and strictness is the
        safer default for this library.
        """
        mt = ""
        for m in self.manifest.values():
            if m["name"] == name:
                mt = m["mt"]
                break
        if mt in XHTML_MT or (not mt and name.lower().endswith((".xhtml", ".html", ".htm"))):
            if body is None:
                body = self.read(name) or b""
            return ("application/xhtml+xml; charset=utf-8" if wellformed_xml(body)
                    else "text/html; charset=utf-8")
        if mt:
            return mt + ("; charset=utf-8" if mt.startswith("text/") or "css" in mt else "")
        import mimetypes
        return mimetypes.guess_type(name)[0] or "application/octet-stream"

    @staticmethod
    def _anchor_at(body, frag):
        """Where an anchor sits inside a document, as a character offset, or -1.

        Plain string search rather than a pattern: an id can contain characters that
        would need escaping, and an escape written through a generator is exactly how
        a regex ends up silently broken.
        """
        if not frag:
            return -1
        for pat in ('id="' + frag + '"', "id='" + frag + "'",
                    'name="' + frag + '"', "name='" + frag + "'"):
            i = body.find(pat)
            if i >= 0:
                return i
        return -1

    def _anchor_order(self, entries):
        """Order entries that share a document by where their anchor appears in it.

        6,271 of this library's table-of-contents entries carry a #fragment, and 152
        books put several chapters in one document -- 18 of them put EVERY chapter in
        one. Sorting by spine index alone cannot separate those, so the menu fell back
        to the order the file happened to list, which in a converted book is often the
        column-by-column reading of a contents page: 10, 20, 1, 11, 21, 2.
        """
        need = {}
        for t in entries:
            if t["frag"] and 0 <= t["spine"] < len(self.spine):
                need.setdefault(self.spine[t["spine"]], []).append(t)
        if not need:
            return
        try:
            with zipfile.ZipFile(self.path) as z:
                for name, group in need.items():
                    try:
                        body = z.read(name).decode("utf-8", "replace")
                    except KeyError:
                        continue
                    for t in group:
                        t["anchor"] = self._anchor_at(body, t["frag"])
        except (OSError, zipfile.BadZipFile):
            return

    @staticmethod
    def _headingish(t):
        """Could this paragraph's whole text be a chapter heading?

        Three shapes, measured on the books that needed this: a structural word
        ("Chapter One -- Bloody Mary", "Prologue"), an all-capitals line
        ("ESSTE", a part name in Songmaster), or a bare number or numeral ("1").

        Everything else is refused, and that refusal is the point. Taking any
        short first paragraph would label a heading-less novel with forty lines
        of opening dialogue -- which READS like a chapter menu and is worse than
        "Part 1", because "Part 1" is visibly a placeholder and a line of
        dialogue is not.
        """
        # Not "1 < len", which is the bound the <h1> path uses: a chapter
        # heading that is just "2" is ONE character, and Songmaster's are.
        if not 0 < len(t) < 80:
            return False
        if _HEADING_WORD.match(t):
            return True
        if t.upper() == t and any(c.isalpha() for c in t):
            return True
        return bool(_BARE_NUMBER.match(t))

    def _paragraph_label(self, txt):
        """A heading carried as a plain <p> rather than an <h1>-<h6>.

        Only the paragraphs at the very start of the body are considered, and
        the scan stops at the first one that is not heading-shaped, so prose can
        never be reached. Up to two are joined, because a part name and a
        chapter number are often consecutive paragraphs -- Songmaster's third
        document opens "ESSTE" then "1".

        <head> is removed first. Its <title> is a running header repeated in
        every document of the book, and letting it through would label every
        chapter with the book's own name.
        """
        body = _HEAD_EL.sub(" ", txt)
        got = []
        for m in _P_EL.finditer(body):
            t = " ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split())
            if not t:
                continue
            if not self._headingish(t):
                break
            got.append(t)
            if len(got) == 2:
                break
        return " - ".join(got)[:79]

    def _spine_labels(self):
        """Label each spine document by its own first heading, when that is trustworthy.

        Only used if the headings are mostly DISTINCT. Without that test an earlier
        attempt labelled all 102 chapters of a Safehold book "Off Armageddon Reef -
        David We...", because every page carries a running title -- worse than the wrong
        labels it replaced.
        """
        # No backreference and no escapes: a pattern built through a generator is where
        # backslashes get eaten, and this file has been bitten by that twice.
        head = re.compile("<h[1-6][^>]*>(.*?)</h[1-6]>", re.I | re.S)
        tag = re.compile(r"<[^>]+>")
        out = []
        try:
            with zipfile.ZipFile(self.path) as z:
                for n in self.spine:
                    try:
                        txt = z.read(n).decode("utf-8", "replace")
                    except KeyError:
                        out.append("")
                        continue
                    m = head.search(txt)
                    lab = ""
                    if m:
                        lab = " ".join(tag.sub(" ", m.group(1)).split())
                    if 1 < len(lab) < 80:
                        out.append(lab)
                        continue
                    # No usable <h1>-<h6>: the heading may be a plain <p>. A
                    # one-character label is allowed on THIS path only, where
                    # it can only be a chapter number, and not on the heading
                    # path, where it is more likely a dropped-cap artefact.
                    lab = self._paragraph_label(txt)
                    out.append(lab if 0 < len(lab) < 80 else "")
        except (OSError, zipfile.BadZipFile):
            return []
        named = [x for x in out if x]
        if len(named) < max(2, len(out) * 0.6):
            return []
        out = self._blank_running_headers(out)
        named = [x for x in out if x]
        if not named:
            return []
        if len(set(named)) < len(named) * 0.8:
            return self._number_repeats(out)
        return out

    def _number_repeats(self, labels):
        """Disambiguate labels that repeat, instead of throwing the whole set away.

        The distinctness test above used to return [] here, and the menu fell back to
        "Part 1...N". It was written when the furniture check did not exist yet, and
        between them they now mean two different things: _blank_running_headers has
        already removed the labels that repeat the book's own name, so what is still
        repeating is structure, not page furniture.

        Measured across the library: 47 books are rejected by that test alone, and in
        them the repeating text is the book's own shape --

            To End in Fire     "Mesa System" x19, "Sol System" x17   144 headings
            The Cole Protocol  "CHAPTER" x72                          79 headings
            Off Armageddon Reef ".I." x15, ".II." x15                 88 headings
            Fireships          "BETAPORT, VENUS" x12                  56 headings

        -- so the menu was discarding 211 real place names to offer "Part 1...211".

        HOW THE NUMBER IS ADDED turns on whether the repeated label IS the book's
        structure or is merely duplicated, which are different things:

          * THE DOMINANT LABEL -- one string that is at least half of everything the
            headings say -- carries no identity of its own. The Cole Protocol heads 72
            of its 79 documents "CHAPTER" and nothing else, so the occurrence IS the
            chapter number: "CHAPTER 1" ... "CHAPTER 72".
          * ANY OTHER REPEAT is an accident, nearly always a contents page carrying the
            same text as the chapter, so only the later ones are marked: "Chapter 32",
            "Chapter 32 (2)".

        Testing "does it already end in a digit" instead was tried first and measured
        wrong on the real shelf: "CHAPTER ONE" and "PROLOGUE" appear exactly twice in
        The City Who Fought and came out as "CHAPTER ONE 1" and "PROLOGUE 1", numbering
        a label that needed no number. Half of all headings is not an arbitrary bar --
        it is the point at which the word stops naming a chapter and starts being the
        word the book uses for every chapter.

        A label with no letters and no digits is blanked rather than numbered: "***"
        appears eight times in Grantville Gazette VI and "*** 1" is worse than "Part 3".
        Blanked one at a time, like the furniture above, so the book keeps the labels
        that do say something.
        """
        counts = Counter(x for x in labels if x)
        if not any(n > 1 for n in counts.values()):
            return labels
        total = sum(counts.values())
        top, n_top = counts.most_common(1)[0]
        dominant = top if n_top >= total * 0.5 and n_top > 1 else None

        seen = Counter()
        out = []
        for lab in labels:
            if not lab or counts[lab] == 1:
                out.append(lab)
                continue
            if not _ALNUM.search(lab):
                out.append("")
                continue
            seen[lab] += 1
            i = seen[lab]
            if lab == dominant:
                out.append("%s %d" % (lab, i))
            else:
                out.append(lab if i == 1 else "%s (%d)" % (lab, i))
        return out

    def _blank_running_headers(self, labels):
        """Blank the labels that are page furniture rather than chapter headings.

        A running header carries the page number, so "2 PIERS ANTHONY" and
        "6 PIERS ANTHONY" are different strings and the same furniture -- which is
        exactly why the distinctness test above passes them. Roc and a Hard Place is
        160 page-documents, every one labelled with the author's name and a number.

        Comparing with the numbers removed finds that repetition, but on its own it is
        far too blunt. Measured across the library before this was written: it would
        also have blanked "Chapter 1", "Chapter 2" in 155 books, because those collapse
        to "Chapter" the same way. A quarter of the shelf would have lost its chapter
        menu to fix three books.

        The number is not what separates furniture from a heading. The CONSTANT TEXT
        is: a running header repeats the book's own author or title, a chapter heading
        repeats a structural word. So repetition is only treated as furniture when the
        repeated text matches this book's own author or title. Measured again with that
        condition: 3 books affected, all 155 "Chapter N" books untouched.

        Blanked one label at a time rather than rejecting the whole set, because a book
        can carry both -- Night Mare has real chapter titles on some pages and a running
        header on the rest, and the earlier all-or-nothing version threw the real ones
        away with the furniture.
        """
        bare = [_without_numbers(x) for x in labels]
        counted = [b for b in bare if b]
        if not counted:
            return labels
        common, n = Counter(counted).most_common(1)[0]
        if n < len(counted) * 0.6:
            return labels                     # no dominant repeated text
        own = _words(" ".join(self.authors or []) + " "
                     + (self.meta.get("title") or "") + " "
                     + os.path.basename(self.path))
        cw = _words(common)
        if not cw or sum(1 for w in cw if w in own) < len(cw) * 0.7:
            return labels                     # repeated, but not the book's own name
        return ["" if b == common else lab for lab, b in zip(labels, bare)]

    def _from_spine(self):
        labels = self._spine_labels()
        return [{"label": (labels[i] if labels and labels[i] else f"Part {i + 1}"),
                 "name": n, "frag": "", "spine": i, "depth": 0, "anchor": -1}
                for i, n in enumerate(self.spine)]

    def chapters(self):
        """The table of contents, or one synthesised from the spine.

        One book in this library (Pern 15, The Masterharper of Pern) has an NCX with no
        navPoints at all, and a reader with no chapter list for it is a reader you cannot
        navigate. Measured across all 706: exactly that one.
        """
        real = [t for t in self.toc if t["spine"] >= 0]
        if real:
            # Ordered by SPINE POSITION, not by the NCX's own playOrder.
            #
            # The NCX in a converted book cannot be trusted to be in reading order: Xanth
            # 01 lists its chapters 10, 12, 14, 16, 2, 3 -- an alphabetical sort of the
            # chapter numbers, baked into the file. The spine is the reading order by
            # definition, so deriving the menu from it is right wherever the two disagree
            # and identical wherever they agree. A stable sort keeps several entries that
            # land in one document in the order the file gave them.
            for t in real:
                t.setdefault("anchor", -1)
            self._anchor_order(real)
            # Does this table of contents actually go anywhere? 62 books in this library
            # list dozens of chapters that all resolve to ONE place -- Pornucopia offers
            # 34 chapters and every one points at the same 707-character document. A
            # menu that cannot navigate is worse than no menu, so the spine is used
            # instead: every document is a real, distinct destination.
            # Entries that land in a place an earlier entry already claimed cannot be
            # navigated to separately, so they are dropped rather than listed. This
            # keeps the real chapter names of a book whose TOC is only partly broken --
            # Off Armageddon Reef has dozens of good entries and dozens that collapse
            # onto one document, and discarding the whole list traded 110 real titles
            # for "Part 1..110".
            seen, kept = set(), []
            for t in real:
                key = (t["spine"], t["anchor"])
                if key in seen:
                    continue
                seen.add(key)
                kept.append(t)
            # If almost nothing survives, the TOC never worked: use the spine, where
            # every document is a distinct destination.
            if len(kept) < 4 or (len(real) >= 4 and len(kept) < len(real) * 0.25):
                return self._from_spine(), False
            real = kept
            # Spine first, then position within the document. An entry whose anchor was
            # not found keeps its original place rather than jumping to the front.
            order = {id(t): i for i, t in enumerate(real)}
            return sorted(real, key=lambda t: (t["spine"],
                                               t["anchor"] if t["anchor"] >= 0 else 1 << 30,
                                               order[id(t)])), True
        return self._from_spine(), False


    def identifier(self):
        """The most durable identifier the book declares. Prefers a URN/UUID/ISBN."""
        for want in ("urn:uuid:", "uuid:", "urn:isbn:", "isbn:"):
            for i in self.identifiers:
                if i.lower().startswith(want):
                    return i
        return self.identifiers[0] if self.identifiers else ""


# Named entities other than the XML five. Browsers resolve these in XHTML only when the
# document declares an XHTML DOCTYPE; without one they are a fatal XML error, so a
# document carrying them and no DOCTYPE must go out as text/html.
_NAMED_ENT = re.compile(rb"&(?!#|amp;|lt;|gt;|quot;|apos;)[a-zA-Z][a-zA-Z0-9]{0,30};")
_DOCTYPE_XHTML = re.compile(rb"<!DOCTYPE\s+html[^>]*(XHTML|xhtml)", re.I)


def wellformed_xml(body):
    """Can a browser's XML parser take this document?

    Entities are neutralised before the structural check, because ElementTree has no DTD
    and would reject `&nbsp;` as undefined even though a browser with an XHTML DOCTYPE
    accepts it. Structure is what is being tested here, not entities -- and entities get
    their own test immediately after.
    """
    if not body:
        return False
    if _NAMED_ENT.search(body) and not _DOCTYPE_XHTML.search(body):
        return False
    try:
        ET.fromstring(_NAMED_ENT.sub(b"&amp;", body))
        return True
    except ET.ParseError:
        return False


def open_epub(path):
    """Cached parse, invalidated on size or mtime change."""
    st = os.stat(path)
    key = (os.path.normcase(path), st.st_size, int(st.st_mtime))
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit
    e = Epub(path)
    with _lock:
        if len(_cache) > 240:
            _cache.clear()
        _cache[key] = e
    return e


def quick_hash(path):
    """Identity fingerprint: size + first and last 64 KiB. Not a content hash -- it is
    for re-matching a renamed file, and hashing 0.82 GB at every startup is not worth it.
    """
    st = os.stat(path)
    h = hashlib.sha256(str(st.st_size).encode())
    with open(path, "rb") as fh:
        h.update(fh.read(65536))
        if st.st_size > 131072:
            fh.seek(-65536, os.SEEK_END)
            h.update(fh.read(65536))
    return h.hexdigest()[:20]
