# -*- coding: utf-8 -*-
"""Rebuild a book's chapter menu from the headings its own documents carry.

WHAT THIS IS FOR.  Most of the library's NCX files were produced by a PDF
conversion and are wrong: entries aimed one document short of their chapter,
anchors that exist nowhere, whole runs of chapters missing.  This replaces the
NCX with one entry per document that has its own heading, in spine order, with
no fragment at all -- so every entry is a distinct, reachable destination
labelled by the text the page itself shows.

WHY THE DEFECT COUNT IS NOT THE MEASURE.  `reader/epub.py:chapters()` already
compensates for a good deal of this: it re-orders entries by spine position
rather than the NCX's playOrder, drops entries that land where an earlier one
landed, and falls back to labelling the spine from its own headings when almost
nothing survives.  A badly broken NCX can therefore already be serving a
perfectly good menu, and rebuilding it would buy nothing.  So the decision is
made on WHAT THE READER SERVES, before against after, never on the NCX's
internal tidiness.  Measured on the two books done by hand first:

    07 - The Ship Avenged     before: 15 entries from its TOC, beginning
                                      "CHAPTER SEVENTEEN | PROLOGUE |
                                       CHAPTER FIVE | CHAPTER SIX |
                                       CHAPTER EIGHT" -- every label naming a
                                      chapter other than the one it reached
                              after:  22 entries, prologue and all twenty
                                      chapters in order
    04 - The City Who Fought  before: 49 entries SYNTHESISED from the spine,
                                      "Part 1 | Part 2 | THE CITY WHO FOUGHT |
                                       ... | CHAPTER TWENTY (2)"
                              after:  26 entries, no placeholder, no suffix

Both were real gains, but one had fallen back to the spine and one had not, and
nothing in the NCX itself distinguishes those two cases.

WHAT IS NEVER TOUCHED.  Every zip entry is carried across with its own bytes,
compression and order; only the NCX is replaced.  The book's visible text,
cover, provenance tags, credits, spine and identifier are therefore unchanged
by construction, and `verify()` proves it rather than assuming it.

A book whose rebuild is not clearly better is HELD, not written.  `decide()`
below is the whole of that judgement and is kept pure so a test can drive it.
"""
import argparse
import collections
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reader import config, epub  # noqa: E402

# Never opened, never scanned, by explicit standing instruction.
EXCLUDE = os.path.normcase(
    r"Memory, Sorrow and Thorn\03 - To Green Angel Tower - Tad Williams.epub")
PLACEHOLDER = re.compile(r"^Part \d+$")
STRUCTURAL = re.compile(
    r"^(CHAPTER|PROLOGUE|EPILOGUE|PART|BOOK|INTERLUDE|APPENDIX)\b", re.I)
MIN_ENTRIES = 4
KEEP_FRACTION = 0.6

# WHICH LABEL DISAGREEMENTS COUNT, and this is the third attempt. The first
# compared an NCX label with its target page's heading for equality of case and
# punctuation, and on that reading 88 books were rebuilt to a WORSE menu on
# 2026-11-29 and restored from backup -- The Wheel of Time's "Chapter 1
# (Serpent and Wheel)  Seeds of Shadow" had become "Chapter 1".
#
# A census of all 3225 rejected pairs on the shelf showed 81% were phantoms of
# four shapes, none of them a defect:
#
#     page 'One'         NCX 'Chapter One'                  60.7%  word omitted
#     page 'Chapter 5'   NCX 'CHAPTER 5 FIGHT FOR LIFE'     18.8%  title added
#     page 'PROLOGUE. In' NCX 'PROLOGUE.In'                  2.6%  whitespace,
#                                                  because flat() spaces a tag
#                                                  boundary and the NCX does not
#     page '1'           NCX 'Chapter I'                       --  numeral form
#
# SO THE GAIN IS NOW THE NUMBER, NOT THE TEXT: the label names chapter N, the
# document it opens is headed chapter M, both are present, and N != M. That is
# the defect the whole tool exists for -- a PDF conversion shifting the NCX
# against the spine -- and every phantom above is excluded by construction,
# because each either agrees on the number or has no number on one side.
#
# Measured after: 3225 -> 25 entries in 6 books, and all 25 read as real. 07 -
# The Ship Avenged, whose shift was confirmed by hand before any of this, still
# scores 12, so the gain can see the one book it was proved on.
#
# WHAT IT GIVES UP, said plainly: an entry labelled "Prologue" that opens the
# contents page has no number anywhere and is invisible to this. A narrow gain
# that can be proved beats a broad one that has twice been wrong.
# Candidate files are opened from a scratch directory, never written beside the
# book: the library holds the originals and nothing of this tool's working state
# belongs in it, least of all a leftover from a run that died.
SCRATCH = tempfile.mkdtemp(prefix="rebuild-nav-")


def _utf8():
    """-I implies -E, so PYTHONIOENCODING is ignored; wrap stdout instead."""
    def w(s):
        sys.stdout.buffer.write((s + "\n").encode("ascii", "replace"))
    return w


out = _utf8()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def flat(x):
    """Visible text of a fragment, with a SPACE where each tag was.

    Dropping tags without a separator welds adjacent runs together: Mutineers'
    Moon heads its first page with the omnibus title and the author in two
    spans, and that came out as "Empire from the AshesDavid Weber", with a
    chapter opener reading "BOOK ONEChapter One".
    """
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", x)).strip()


def same_label(a, b):
    """Do these two name the same thing, ignoring how it is punctuated?

    "Chapter 1 - THE TRAIL OF THE MEAT" against the page's own
    "Chapter 1 THE TRAIL OF THE MEAT" is one separator, not a different
    chapter -- and counting it as one put 25 phantom defects on White Fang and
    would have rewritten the file to lose the hyphen. This is the same mistake
    as comparing author credits by string instead of by name set.
    """
    return (re.sub(r"[^a-z0-9]+", "", (a or "").lower())
            == re.sub(r"[^a-z0-9]+", "", (b or "").lower()))


def heading_label(html):
    """The document's own first heading, with a split heading rejoined.

    The rejoin is not cosmetic: The City Who Fought heads its twenty-third
    chapter with an <h2> reading "CHAPTER" and a following <p> reading
    "TWENTY-THREE". Without it the label is the bare word, which then collides
    with every other chapter in books that do the same throughout.
    """
    m = re.search(r"(?is)<h([1-6])[^>]*>(.*?)</h\1>", html)
    if not m:
        return None
    lab = flat(m.group(2))
    if lab.upper() == "CHAPTER":
        p = re.search(r"(?is)<p[^>]*>(.*?)</p>", html[m.end():])
        if p:
            lab = "%s %s" % (lab, flat(p.group(1)))
    return lab[:120] if lab else None


NUMWORD = {w: i + 1 for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen twenty "
    "twentyone twentytwo twentythree twentyfour twentyfive".split())}
_NUMLAB = re.compile(r"^(?:chapter|ch\.?|part)?\s*([0-9]{1,3}|[a-z\- ]{3,12})"
                     r"\s*[.:)\]]?\s*$", re.I)


def chapter_number(label):
    """The chapter number a label designates, or None.

    Matches "CHAPTER 7", "Chapter 7. The Zombie Master", "Seven", "7." and
    "TWENTY-THREE" -- the forms actually on this shelf. A label that merely
    contains a digit is not a chapter number: "Ebook ISBN 9780425287118" must
    not read as chapter 9780425287118.
    """
    s = label.strip()
    m = re.match(r"^(?:chapter|ch\.?|part)\s+([0-9]{1,3})\b", s, re.I)
    if m:
        return int(m.group(1))
    m = re.match(r"^(?:chapter|ch\.?|part)\s+([a-z\-]+)\b", s, re.I)
    if m:
        return NUMWORD.get(m.group(1).replace("-", "").lower())
    m = _NUMLAB.match(s)
    if not m:
        return None
    tok = m.group(1).strip()
    if tok.isdigit():
        # No length test here: `_NUMLAB`'s own `[0-9]{1,3}` is what stops
        # "9780425287118" reading as a chapter number, and a second check after
        # it could never fail. Widening that group to `[0-9]+` is what makes
        # the ISBN case go wrong, so that is where the test aims.
        return int(tok)
    return NUMWORD.get(tok.replace("-", "").replace(" ", "").lower())


NUMBER_WORD = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}
ROMAN_VALUE = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
WELL_FORMED_ROMAN = re.compile(
    r"m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})")
UNIT_WORD = {"chapter": "chapter", "chap": "chapter", "ch": "chapter",
             "part": "part", "book": "part", "section": "part"}
LABEL_TOKEN = re.compile(r"[a-z0-9]+")


def label_tokens(s):
    return LABEL_TOKEN.findall((s or "").lower())


def roman_value(tok):
    """A well-formed Roman numeral as an int, else None.

    The well-formedness test is what stops "VX" and "IIII" reading as numbers,
    and it matters because the tokens this is handed come from page headings.
    """
    if not tok or not all(c in ROMAN_VALUE for c in tok):
        return None
    if WELL_FORMED_ROMAN.fullmatch(tok) is None or not tok:
        return None
    n, prev = 0, 0
    for c in reversed(tok):
        v = ROMAN_VALUE[c]
        n = n - v if v < prev else n + v
        prev = max(prev, v)
    return n or None


def unit_named(label):
    """"chapter", "part", or "" when the label names no unit; None if empty.

    A document can open Part One and Chapter 14 at the same moment, so two
    numbers are only comparable when they count the same kind of thing.
    """
    t = label_tokens(label)
    if not t:
        return None
    return UNIT_WORD.get(t[0], "")


def ordinal(label):
    """The chapter number a label names, or None.

    A DIGIT IS UNAMBIGUOUS ANYWHERE, so "CHAPTER 5 FIGHT FOR LIFE" reads 5 and
    the editor's title costs nothing.

    A WORD OR A ROMAN NUMERAL IS ONLY TRUSTED WHEN IT IS ALL THAT IS LEFT.
    Without that condition 86 of 120 flagged entries were a drop-cap: the page's
    heading renders as "C HAPTER 1" because flat() puts a space where the
    drop-cap's own element ended, and "c" is a well-formed Roman numeral for
    100. The same trap read prose -- "CHAPTER <<I'm sorry, Luke,>>" gave 1,
    "V ICTORY" gave 5, and "SIX YEARS AGO" gave 6 against a label reading "Part
    One". In every one of those the numeral is followed by the rest of a word or
    a sentence, so requiring it to be the whole remainder removes them all.

    Distinct from chapter_number() below ON PURPOSE, and they must not be
    merged. numbering_gaps asks which numbers a MENU mentions, where a lenient
    reading is harmless because a stray number only closes a gap that was not
    there. This asks whether TWO labels name the same chapter, where one wrong
    answer is one wrongly rewritten book.
    """
    t = label_tokens(label)
    if not t:
        return None
    if t[0] in UNIT_WORD:
        t = t[1:]
    if not t:
        return None
    if t[0].isdigit():
        return int(t[0]) if len(t[0]) <= 3 else None
    rest = t[1:]
    if t[0] in NUMBER_WORD:
        n = NUMBER_WORD[t[0]]
        if (n in (20, 30, 40, 50, 60, 70, 80, 90) and len(rest) == 1
                and rest[0] in NUMBER_WORD and NUMBER_WORD[rest[0]] < 10):
            return n + NUMBER_WORD[rest[0]]
        return n if not rest else None
    return roman_value(t[0]) if not rest else None


def names_a_unit(label):
    """Does this label name a structural unit at all?

    Used to refuse a rebuild that would stop the menu naming chapters. It is
    the second belt behind ordinal(): a book can have genuinely shifted numbers
    AND pages whose headings are worse than the labels they would replace, and
    the number alone cannot see that.

    A `Part N` PLACEHOLDER DOES NOT COUNT, though STRUCTURAL matches it. It is
    the reader's own stand-in for a document it could not label, so counting it
    made replacing one look like a loss and vetoed the placeholder gain -- the
    belt would have blocked the very fix it sits behind.
    """
    return bool(STRUCTURAL.match(label or "")) and not PLACEHOLDER.match(label or "")


def numbering_gaps(labels):
    """How many chapter numbers the menu skips between its own first and last.

    Jaws of Darkness listed One, Two, Four, Five, Seven, Eight ... Twenty: its
    menu could not reach half the book, and that is a defect with a number on
    it rather than a matter of taste.
    """
    ns = sorted({n for n in (chapter_number(l) for l in labels) if n})
    if len(ns) < 3:
        return 0, 0
    return len(set(range(ns[0], ns[-1] + 1)) - set(ns)), len(ns)


def served(path):
    """(labels, destinations, came_from_the_books_own_toc).

    The destinations are spine indices: what the menu can actually REACH. They
    matter because a label is not a destination -- a rebuild may rename an entry
    truthfully while still reaching the same document, and comparing only the
    label text calls that a loss.
    """
    bk = epub.open_epub(path)
    chaps, from_toc = bk.chapters()
    return ([c["label"] for c in chaps],
            {c["spine"] for c in chaps if c.get("spine", -1) >= 0},
            from_toc)


def misnumbered_count(path):
    """How many existing entries name a chapter other than the one they reach.

    Counts only a disagreement in the NUMBER: both sides name one, they name the
    same kind of unit, and the numbers differ. The previous version compared the
    label text and over-reported by 128 to 1 -- 3225 entries against 25 -- which
    is how 88 books came to be rebuilt to a worse menu and restored.

    Only entries whose label names a structural unit are judged, and only
    against a target that HAS a heading of its own: a document with no heading
    cannot disagree with anything. Counting absence as disagreement put eight
    phantom defects on The Ship Who Searched, whose chapter files carry no
    heading elements at all and whose labels were written by hand.
    """
    try:
        z = zipfile.ZipFile(path)
        nx = ncx_name(z)
        if not nx:
            return 0
        root = ET.fromstring(z.read(nx))
    except Exception:
        return 0
    ns = "{http://www.daisy.org/z3986/2005/ncx/}"
    base = posixpath.dirname(nx)
    n = 0
    for p in root.findall(".//" + ns + "navPoint"):
        lab_el = p.find(ns + "navLabel/" + ns + "text")
        c = p.find(ns + "content")
        if lab_el is None or c is None:
            continue
        lab = (lab_el.text or "").strip()
        if not STRUCTURAL.match(lab):
            continue
        f = (c.get("src") or "").partition("#")[0]
        f = posixpath.normpath(posixpath.join(base, f)) if base else f
        try:
            html = z.read(f).decode("utf-8", "replace")
        except Exception:
            continue
        h = heading_label(html)
        if h is None:
            continue
        a, b = ordinal(h), ordinal(lab)
        if a is None or b is None or a == b:
            continue
        ua, ub = unit_named(h), unit_named(lab)
        if ua and ub and ua != ub:
            continue            # Part One against Chapter 14 is not a misaim
        n += 1
    return n


def ncx_name(z):
    return next((n for n in z.namelist() if n.lower().endswith(".ncx")), None)


def _bare(s):
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z ]+", " ", s)).strip().lower()


def _words(s):
    return [w for w in re.split(r"[^a-z]+", s.lower()) if len(w) > 2]


def drop_running_headers(rows, own):
    """Remove the entries whose heading is page furniture, not a chapter.

    This mirrors `reader.epub._blank_running_headers`, and it has to: that
    protection runs only when the reader SYNTHESISES a menu from the spine, so
    writing the same labels into the NCX turns them into table-of-contents
    entries and walks straight past it. Night Mare is 72 documents of which 59
    are headed "2 Night Mare", "4 Night Mare" and so on; derived without this
    its menu interleaved 59 page headers with its 13 real chapters, which is
    worse than the 13 it had.

    The test is the reader's: repetition alone is not furniture -- "Chapter 1",
    "Chapter 2" repeat the same way and are real -- so the repeated text must
    also be this book's own title or author.
    """
    if not rows:
        return rows, 0
    bare = [_bare(l) for _, l in rows]
    counted = [b for b in bare if b]
    if not counted:
        return rows, 0
    common, n = collections.Counter(counted).most_common(1)[0]
    if n < len(counted) * 0.6 or not common:
        return rows, 0
    cw = _words(common)
    if not cw or sum(1 for w in cw if w in own) < len(cw) * 0.7:
        return rows, 0
    kept = [(s, l) for (s, l), b in zip(rows, bare) if b != common]
    return kept, len(rows) - len(kept)


def derive(z, spine, ncxdir, own=()):
    """[(src_relative_to_the_ncx, label)] for every document with a heading."""
    rows = []
    for n in spine:
        try:
            html = z.read(n).decode("utf-8", "replace")
        except Exception:
            continue
        lab = heading_label(html)
        if not lab:
            continue
        rel = posixpath.relpath(n, ncxdir) if ncxdir else n
        rows.append((rel, lab))
    rows, _dropped = drop_running_headers(rows, own)
    return rows


def build_ncx(rows, uid, title):
    pts = []
    for rel, lab in rows:
        pts.append(
            '    <navPoint id="num_%d" playOrder="%d" class="chapter">\n'
            "      <navLabel>\n        <text>%s</text>\n      </navLabel>\n"
            '      <content src="%s"/>\n'
            "    </navPoint>"
            % (len(pts) + 1, len(pts), _x(lab), _x(rel)))
    return ("<?xml version='1.0' encoding='utf-8'?>\n"
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"'
            ' xml:lang="eng">\n'
            "  <head>\n"
            '    <meta name="dtb:uid" content="%s"/>\n'
            '    <meta name="dtb:depth" content="1"/>\n'
            '    <meta name="dtb:totalPageCount" content="0"/>\n'
            '    <meta name="dtb:maxPageNumber" content="0"/>\n'
            "  </head>\n"
            "  <docTitle>\n    <text>%s</text>\n  </docTitle>\n"
            "  <navMap>\n%s\n  </navMap>\n"
            "</ncx>\n" % (_x(uid), _x(title), "\n".join(pts)))


def _x(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


def old_entries(z, nx, spine):
    """{spine document name: the label the existing nav gives it}.

    Only entries whose target file actually resolves, and the first entry wins
    where several land in one document.
    """
    try:
        root = ET.fromstring(z.read(nx))
    except Exception:
        return {}
    ns = "{http://www.daisy.org/z3986/2005/ncx/}"
    base = posixpath.dirname(nx)
    in_spine = set(spine)
    got = {}
    for p in root.findall(".//" + ns + "navPoint"):
        lab_el = p.find(ns + "navLabel/" + ns + "text")
        c = p.find(ns + "content")
        if lab_el is None or c is None:
            continue
        lab = (lab_el.text or "").strip()
        if not lab:
            continue
        f = (c.get("src") or "").partition("#")[0]
        f = posixpath.normpath(posixpath.join(base, f)) if base else f
        if f in in_spine and f not in got:
            got[f] = lab[:120]
    return got


def rebuild_bytes(path):
    """New epub bytes with only the NCX replaced, or (None, reason)."""
    z = zipfile.ZipFile(path)
    nx = ncx_name(z)
    if not nx:
        return None, "no NCX to replace"
    bk = epub.open_epub(path)
    own = set(_words(" ".join(bk.authors or []) + " "
                     + (bk.meta.get("title") or "") + " "
                     + os.path.basename(path)))
    ncxdir = posixpath.dirname(nx)
    rows = derive(z, bk.spine, ncxdir, own)
    # KEEP EVERY DESTINATION THE OLD MENU COULD REACH. A document with no
    # heading of its own has nothing to derive a label from, so the existing
    # label is carried across unchanged -- which is exactly what the reader
    # shows for it today, so that entry is left as it is while the rest of the
    # menu is corrected. Without this the rebuild silently drops such an entry,
    # and 287 books were held for that reason alone: a map, a dramatis
    # personae, a front-matter page.
    headed = {posixpath.normpath(posixpath.join(ncxdir, s)) if ncxdir else s
              for s, _ in rows}
    pos = {n: i for i, n in enumerate(bk.spine)}
    for name, lab in old_entries(z, nx, bk.spine).items():
        if name in headed:
            continue
        if heading_label(z.read(name).decode("utf-8", "replace")):
            # It HAS a heading and was dropped on purpose, as page furniture.
            continue
        rel = posixpath.relpath(name, ncxdir) if ncxdir else name
        rows.append((rel, lab))
    rows.sort(key=lambda r: pos.get(
        posixpath.normpath(posixpath.join(ncxdir, r[0])) if ncxdir else r[0],
        1 << 30))
    if len(rows) < MIN_ENTRIES:
        return None, "only %d documents carry a heading" % len(rows)
    labs = [l for _, l in rows]
    dup = [k for k, n in collections.Counter(labs).items() if n > 1]
    if dup:
        return None, "%d label(s) would repeat, e.g. %r" % (len(dup), dup[0][:40])
    m = re.search(r'name="dtb:uid" content="([^"]+)"',
                  z.read(nx).decode("utf-8", "replace"))
    ncx = build_ncx(rows, m.group(1) if m else (bk.identifier() or "unknown"),
                    bk.meta.get("title") or os.path.basename(path))
    try:
        ET.fromstring(ncx.encode("utf-8"))
    except ET.ParseError as e:
        return None, "the rebuilt NCX does not parse: %s" % e
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zo:
        for info in z.infolist():
            data = ncx.encode("utf-8") if info.filename == nx \
                else z.read(info.filename)
            zo.writestr(zipfile.ZipInfo(info.filename, info.date_time), data,
                        compress_type=info.compress_type)
    return buf.getvalue(), None


def decide(before, after, from_toc_before, misnumbered_before=0,
           dest_before=frozenset(), dest_after=frozenset()):
    """Is the rebuilt menu clearly better? (verdict, reason) -- verdict is
    "rebuild", "no change" or "hold".

    Kept pure and free of file handles so a test can drive every branch. The
    bar is deliberately conservative: the rebuild has to remove a defect that
    is visible IN THE SERVED MENU and must not cost entries.

    `misnumbered_before` is why this takes a count rather than working the gain out
    from the two label lists. The first version claimed "labels now match the
    pages they open" from nothing more than the lists differing while the old
    menu came from the book's own TOC -- and so proposed rebuilding
    The City Who Fought, which had been rebuilt and verified an hour earlier,
    because its half-title heading reads THE CITY WHO FOUGHT in capitals and the
    entry had been written in title case. A difference of casing in one label is
    not a gain, and a gate that cannot tell the two apart would rewrite several
    hundred files to no purpose.
    """
    if before == after:
        return "no change", "the reader already serves this menu"
    if len(after) < MIN_ENTRIES:
        return "hold", "only %d entries" % len(after)
    ph_before = sum(1 for l in before if PLACEHOLDER.match(l))
    ph_after = sum(1 for l in after if PLACEHOLDER.match(l))
    if ph_after > ph_before:
        return "hold", "would add %d placeholder label(s)" % (ph_after - ph_before)
    dup_after = len(after) - len(set(after))
    dup_before = len(before) - len(set(before))
    if dup_after > dup_before:
        return "hold", "would add %d repeated label(s)" % (dup_after - dup_before)
    if len(after) < len(before) * KEEP_FRACTION:
        return "hold", ("would drop the menu from %d entries to %d"
                        % (len(before), len(after)))
    # A DESTINATION THE READER CAN REACH TODAY MUST STILL BE REACHABLE.
    lost = dest_before - dest_after
    if lost:
        return "hold", ("%d document(s) would stop being reachable" % len(lost))
    # AND THE MENU MUST NOT STOP NAMING CHAPTERS. The number gain can be
    # entirely right about a shift while the page headings that would replace
    # the labels are worse than them: Tilting the Balance has twelve entries
    # whose number really does disagree with the page, and rebuilding it turns
    # "Chapter 1 | Chapter 2 | Chapter 3" into "BOOKS BY HARRY TURTLEDOVE |
    # Noninterference | DRAMATIS PERSONAE | II | V". This also catches, from the
    # other direction, the downgrade that reached disk: The New Rebellion's
    # "Chapter One" becoming "One", and I, Jedi's becoming "O NE".
    named_before = sum(1 for l in before if names_a_unit(l))
    named_after = sum(1 for l in after if names_a_unit(l))
    if named_after < named_before:
        return "hold", ("%d fewer entries would name a chapter"
                        % (named_before - named_after))
    gains = []
    if ph_before > ph_after:
        gains.append("%d placeholder label(s) replaced by real ones"
                     % (ph_before - ph_after))
    if dup_before > dup_after:
        gains.append("%d repeated label(s) resolved" % (dup_before - dup_after))
    if from_toc_before and misnumbered_before:
        # The reader kept the book's own entries, so their labels are what is
        # on screen, and this many of them name a chapter other than the
        # document they open. The rebuild takes every label from the page it
        # reaches, so those are the ones it fixes.
        gains.append("%d label(s) number a chapter other than the one they open"
                     % misnumbered_before)
    gaps_before, n_before = numbering_gaps(before)
    gaps_after, _n_after = numbering_gaps(after)
    if gaps_before > gaps_after:
        gains.append("%d chapter(s) the menu skipped are now reachable"
                     % (gaps_before - gaps_after))
    # MORE ENTRIES IS NOT A GAIN, and this is the one rule here that was learnt
    # the expensive way. 220 of the first 430 rebuilds were justified by nothing
    # else, and reading six of them showed it decides nothing: Jaws of Darkness
    # went from a menu missing half its chapters to a complete one, while The
    # Ship Who Sang traded its six story titles for the publisher's also-by
    # list, Into the West lost every "Chapter N" it had, and Night Mare
    # interleaved 59 page headers among its 13 chapters. All four looked the
    # same from the entry count. So a bigger menu earns nothing on its own; it
    # has to fix a defect that can be counted -- a label that opens the wrong
    # chapter, a placeholder, a repeat, or a gap in the numbering.
    if not gains:
        return "hold", "different, but no measurable gain"
    return "rebuild", "; ".join(gains)


def verify(orig_path, blob, nx):
    """Everything that must NOT have moved. Returns a list of problems."""
    bad = []
    zo = zipfile.ZipFile(orig_path)
    zn = zipfile.ZipFile(io.BytesIO(blob))
    if zn.namelist() != zo.namelist():
        bad.append("the zip entry list changed")
    for n in zo.namelist():
        if n == nx or n.endswith("/"):
            continue
        if sha(zo.read(n)) != sha(zn.read(n)):
            bad.append("entry %s changed" % n)
    if zn.infolist() and zn.infolist()[0].filename != "mimetype":
        bad.append("mimetype is no longer the first entry")
    elif zn.infolist() and zn.infolist()[0].compress_type != zipfile.ZIP_STORED:
        bad.append("mimetype is no longer stored uncompressed")
    tmp = os.path.join(SCRATCH, "verify.epub")
    try:
        with open(tmp, "wb") as fh:
            fh.write(blob)
        a = epub.open_epub(orig_path)
        b = epub.open_epub(tmp)
        if a.spine != b.spine:
            bad.append("the spine moved")
        if a.authors != b.authors:
            bad.append("the credits changed: %r -> %r" % (a.authors, b.authors))
        for k in ("title", "x:bookreader:cover-source",
                  "x:bookreader:cover-evidence"):
            if a.meta.get(k) != b.meta.get(k):
                bad.append("metadata %s changed: %r -> %r"
                           % (k, a.meta.get(k), b.meta.get(k)))
        ca, cb = a.cover(), b.cover()
        if bool(ca) != bool(cb) or (ca and (ca["w"], ca["h"]) != (cb["w"], cb["h"])):
            bad.append("the cover changed")
        if a.identifier() != b.identifier():
            bad.append("the identifier changed")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return bad


def shelf_of(rel):
    head = rel.split(os.sep)[0]
    return head if head != rel else "(no shelf)"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="actually replace the NCX; without it, report only")
    ap.add_argument("--shelf", action="append", default=[],
                    help="only shelves containing this text (repeatable)")
    ap.add_argument("--limit", type=int, help="stop after this many books")
    ap.add_argument("--json", help="write the full per-book decision here")
    a = ap.parse_args(argv)

    cfg, _ = config.load()
    lib = os.path.normpath(cfg["library"])
    books = []
    for root, _dirs, files in os.walk(lib):
        for f in sorted(files):
            if not f.lower().endswith(".epub"):
                continue
            rel = os.path.relpath(os.path.join(root, f), lib)
            if os.path.normcase(rel) == EXCLUDE:
                continue
            if a.shelf and not any(s.lower() in rel.lower() for s in a.shelf):
                continue
            books.append(rel)
    books.sort()
    if a.limit:
        books = books[:a.limit]
    out("considering %d book(s)%s"
        % (len(books), " on shelves matching %r" % a.shelf if a.shelf else ""))

    plan, verdicts, errors = [], collections.Counter(), []
    rows = []
    for rel in books:
        full = os.path.join(lib, rel)
        try:
            before, dest_before, from_toc = served(full)
        except Exception as e:
            errors.append((rel, "unreadable: %s" % e))
            verdicts["error"] += 1
            continue
        blob, why = rebuild_bytes(full)
        if blob is None:
            verdicts["hold"] += 1
            rows.append((rel, "hold", why, len(before), 0))
            continue
        tmp = os.path.join(SCRATCH, "probe.epub")
        try:
            with open(tmp, "wb") as fh:
                fh.write(blob)
            after, dest_after, _ = served(tmp)
        except Exception as e:
            errors.append((rel, "rebuilt copy unreadable: %s" % e))
            verdicts["error"] += 1
            continue
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        verdict, reason = decide(before, after, from_toc,
                                 misnumbered_count(full),
                                 dest_before, dest_after)
        verdicts[verdict] += 1
        rows.append((rel, verdict, reason, len(before), len(after)))
        if verdict == "rebuild":
            plan.append((rel, blob, before, after, reason))

    out("")
    out("=== verdicts ===")
    for k in ("rebuild", "no change", "hold", "error"):
        out("   %-10s %4d" % (k, verdicts[k]))

    byshelf = collections.Counter(shelf_of(r[0]) for r in rows if r[1] == "rebuild")
    out("")
    out("=== shelves with a book to rebuild (%d shelves) ===" % len(byshelf))
    for s, n in byshelf.most_common():
        out("   %-52s %3d" % (s[:52], n))

    held = [r for r in rows if r[1] == "hold"]
    out("")
    out("=== held, by reason (%d books) ===" % len(held))
    for why, n in collections.Counter(
            re.sub(r"\d+", "N", r[2]) for r in held).most_common(12):
        out("   %4d  %s" % (n, why[:90]))

    if errors:
        out("")
        out("=== errors (%d) ===" % len(errors))
        for rel, e in errors[:10]:
            out("   %-50s %s" % (rel[-50:], e[:50]))

    if a.json:
        with io.open(a.json, "w", encoding="utf-8") as fh:
            json.dump([{"rel": r[0], "verdict": r[1], "reason": r[2],
                        "before": r[3], "after": r[4]} for r in rows],
                      fh, indent=1)
        out("")
        out("wrote %s" % a.json)

    if not a.write:
        out("")
        out("REPORT ONLY - the library is untouched. Re-run with --write.")
        return 0

    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    bdir = os.path.join(os.path.expanduser("~"), "Downloads", "Genned Covers",
                        "_library-backups", "nav-" + stamp)
    os.makedirs(bdir, exist_ok=True)
    shutil.copy2(os.path.join(lib, "CATALOGUE.csv"),
                 os.path.join(bdir, "CATALOGUE.csv"))
    out("")
    out("=== writing %d book(s), backups in %s ===" % (len(plan), bdir))
    done, failed = 0, []
    for rel, blob, before, after, reason in plan:
        full = os.path.join(lib, rel)
        nx = ncx_name(zipfile.ZipFile(full))
        problems = verify(full, blob, nx)
        if problems:
            failed.append((rel, "; ".join(problems[:3])))
            continue
        dest = os.path.join(bdir, rel.replace(os.sep, "__"))
        shutil.copy2(full, dest)
        with open(full, "rb") as fh:
            h1 = sha(fh.read())
        with open(dest, "rb") as fh:
            h2 = sha(fh.read())
        if h1 != h2:
            failed.append((rel, "backup does not match the original"))
            continue
        with open(full, "wb") as fh:
            fh.write(blob)
        with open(full, "rb") as fh:
            if sha(fh.read()) != sha(blob):
                failed.append((rel, "what landed is not what was built"))
                continue
        done += 1
    out("   rebuilt %d | refused %d" % (done, len(failed)))
    # The list of books actually written, so the catalogue sweep touches only
    # these rows. file_bytes is already stale on hundreds of other rows for an
    # unrelated reason, and refreshing those is not this tool's decision.
    refused_rels = {r for r, _ in failed}
    with io.open(os.path.join(bdir, "written.json"), "w", encoding="utf-8") as fh:
        json.dump([p[0] for p in plan if p[0] not in refused_rels], fh, indent=1)
    out("   wrote %s" % os.path.join(bdir, "written.json"))
    for rel, why in failed[:10]:
        out("   REFUSED %-44s %s" % (rel[-44:], why[:60]))
    with io.open(os.path.join(bdir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("%d book(s) had their NCX rebuilt on %s by "
                 "tools/rebuild_nav.py.\n\nOnly the NCX differs; every other "
                 "zip entry is byte-identical. Restore one by copying it back "
                 "into the library at the path its filename spells with "
                 "'__' for a separator.\n\n" % (done, stamp)
                 + "".join("- `%s`\n  %s\n" % (r[0], r[4]) for r in plan))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
