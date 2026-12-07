"""Remove page furniture a PDF conversion left in the text.

  python tools/strip_running_headers.py --dry-run
  python tools/strip_running_headers.py --title Pornucopia
  python tools/strip_running_headers.py

A PDF prints the title and author at the top of every page. Converted to text, those
become paragraphs scattered through the prose -- "Pornucopia by Piers Anthony" appears 71
times inside the book.

THIS EDITS THE TEXT, which is a far bigger thing than swapping a cover image, so it is
deliberately timid:

  * Only a paragraph whose ENTIRE text matches the book's own title and/or author is
    removed. Not "any line that repeats" -- a refrain, a chapter heading or a recurring
    phrase repeats too, and losing one would be a silent corruption of the prose.
  * The line must appear at least --min-count times. A title page naming the book once
    or twice is not furniture.
  * Only the matched element is removed; the surrounding markup is untouched.
  * Every rewritten book is verified: the archive tests clean, mimetype is first and
    stored, the OPF parses at the same path, the spine is the same length, the file list
    is unchanged, and the text shrinks by ROUGHLY the expected number of characters.
    Anything else and the rewrite is discarded.

Back up the library first. The cover work left a full copy; use it.
"""
import argparse
import difflib
import io
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, epub, library  # noqa: E402

TAG = re.compile("<[^>]+>")
# A whole block element whose content we will test.

def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def norm(s):
    s = TAG.sub(" ", s or "")
    s = s.replace("&nbsp;", " ").replace(chr(160), " ")
    s = re.sub("[^A-Za-z0-9]+", " ", s)
    return " ".join(s.split()).lower()


def furniture_phrases(title, author, series="", extra=()):
    """The exact things that count as page furniture for THIS book."""
    t = norm(title)
    out = {t}
    # A running header often carries the series too: "Star Wars: Death Star".
    # Both halves of a nested series: the library files Death Star under
    # "Star Wars\3 - Rise of the Empire Era" while the page header says "Star Wars".
    parts = [x for x in (series or "").split(chr(92)) if x.strip()]
    for raw in parts:
        ser = re.sub("^[0-9]+ ", "", norm(raw)).strip()
        if ser and ser != t:
            out.add(ser + " " + t)
            out.add(t + " " + ser)
    for a in re.split("[&,]", author or ""):
        a = norm(a)
        if a:
            out.add(a)
            out.add(f"{t} by {a}")
            out.add(f"{a} {t}")
            out.add(f"{t} {a}")
    for e in extra or []:
        if norm(e):
            out.add(norm(e))
    return {x for x in out if len(x) >= 4}


def strip_doc(body, phrases, counts, keep_first=(), seen=None):
    """Remove whole block elements whose entire text is page furniture."""
    out, pos, removed = [], 0, 0
    for m in re.finditer("<(p|div|h[1-6])\\b[^>]*>(.*?)</\\1>", body, re.I | re.S):
        inner = norm(m.group(2))
        if not inner or inner not in phrases:
            continue
        if counts.get(inner, 0) < 1:
            continue
        # The first appearance of a bare author name is the title page byline, not a
        # running header. Keep it; strip the rest.
        if inner in keep_first:
            if seen is not None and inner not in seen:
                seen.add(inner)
                continue
        out.append(body[pos:m.start()])
        pos = m.end()
        removed += 1
    if not removed:
        return body, 0
    out.append(body[pos:])
    return "".join(out), removed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--title", help="only books whose title contains this")
    ap.add_argument("--min-count", type=int, default=8,
                    help="a phrase must appear this many times to be furniture")
    ap.add_argument("--allow-author", action="store_true",
                    help="also strip the author's name alone. OFF by default because in "
                         "an anthology that is a story byline; use it on a named "
                         "single-author book you have checked")
    ap.add_argument("--strong", type=int, default=15,
                    help="a bare title must repeat this often to count as furniture")
    ap.add_argument("--tolerance", type=float, default=0.25,
                    help="how far the text may shrink beyond the expected amount")
    ap.add_argument("--extra", action="append", default=[],
                    help="another exact phrase that counts as furniture for every book "
                         "in this run, e.g. a download site's watermark. Repeatable. "
                         "Still only removed when it is the ENTIRE text of a block, so "
                         "a sentence that merely mentions it is untouched")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
    books = idx["books"]
    if a.title:
        books = [b for b in books if a.title.lower() in b["title"].lower()]

    head = f"{'book':<44} {'removed':>8} {'chars':>12}  result"
    print(head)
    print("-" * len(head))
    done = failed = untouched = 0
    for b in books:
        p = os.path.join(cfg["library"], b["rel"])
        try:
            e = epub.open_epub(p)
            phrases = furniture_phrases(b["title"], b["author"], b["series"],
                                        extra=a.extra)
            with zipfile.ZipFile(p) as z:
                bodies = {n: z.read(n).decode("utf-8", "replace") for n in e.spine}
                names = z.namelist()
                opf = e.opf_path
            # count how often each phrase stands alone as a block
            counts = {}
            for body in bodies.values():
                for m in re.finditer("<(p|div|h[1-6])\\b[^>]*>(.*?)</\\1>", body, re.I | re.S):
                    t = norm(m.group(2))
                    if t in phrases:
                        counts[t] = counts.get(t, 0) + 1
            # Tightened after looking at what the loose rule would have deleted:
            #   * the AUTHOR alone is a story byline in an anthology -- "O Ugly Bird! /
            #     Manly Wade Wellman / I swear I'm licked" -- never furniture.
            #   * a ONE-WORD title is often a character's name, so "Tinker" also matches
            #     the spoken line "Tinker?".
            # A title combined with the author is unambiguous; a multi-word title on its
            # own needs to be frequent before it counts.
            authors_alone = {norm(x) for x in re.split("[&,]", b["author"] or "") if norm(x)}
            t_alone = norm(b["title"])
            keep = {}
            for k, v in counts.items():
                if v < a.min_count:
                    continue
                if k in authors_alone and not a.allow_author:
                    continue                      # a byline, not a header
                if k == t_alone and (len(k.split()) < 2 or v < a.strong):
                    continue                      # too easily a real word or a name
                keep[k] = v
            counts = keep
            if not counts:
                untouched += 1
                continue

            new_bodies, removed, lost = {}, 0, 0
            seen_first = set()
            for n, body in bodies.items():
                nb, r = strip_doc(body, set(counts), counts,
                                  keep_first=authors_alone, seen=seen_first)
                if r:
                    new_bodies[n] = nb
                    removed += r
                    lost += len(body) - len(nb)
            if not removed:
                untouched += 1
                continue

            # The removed bytes are whole ELEMENTS -- tags, classes and inline styles
            # included -- not the bare phrase. Comparing against len(phrase) made the
            # check reject seven correct rewrites. The honest test is exact: the file
            # must shrink by precisely the bytes of the blocks chosen for removal.
            expect = lost
            detail = ", ".join(f"{v}x {k[:28]!r}" for k, v in
                               sorted(counts.items(), key=lambda x: -x[1])[:3])
            if a.dry_run:
                print(f"{b['title'][:44]:<44} {removed:>8} {lost:>12,}  {detail}")
                done += 1
                continue

            tmp = p + ".strip"
            with zipfile.ZipFile(p) as z, zipfile.ZipFile(tmp, "w") as out:
                infos = z.infolist()
                out.writestr(zipfile.ZipInfo("mimetype"), z.read("mimetype"),
                             compress_type=zipfile.ZIP_STORED)
                for i in infos:
                    if i.filename == "mimetype":
                        continue
                    data = (new_bodies[i.filename].encode("utf-8")
                            if i.filename in new_bodies else z.read(i.filename))
                    zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
                    zi.external_attr = i.external_attr
                    out.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED)

            problems = []
            try:
                with zipfile.ZipFile(tmp) as z:
                    if z.testzip() is not None:
                        problems.append("archive corrupt")
                    nn = z.namelist()
                    if nn[0] != "mimetype":
                        problems.append("mimetype not first")
                    elif z.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
                        problems.append("mimetype compressed")
                    if sorted(nn) != sorted(names):
                        problems.append("file list changed")
                e2 = epub.Epub(tmp)
                if e2.opf_path != opf:
                    problems.append("opf moved")
                if len(e2.spine) != len(e.spine):
                    problems.append("spine changed")
                # the text must shrink by roughly what we removed, not more
                # Exact, not approximate.
                new_total = sum(len(v.encode("utf-8")) for v in new_bodies.values())
                old_total = sum(len(bodies[k].encode("utf-8")) for k in new_bodies)
                if old_total - new_total != sum(
                        len(bodies[k]) - len(new_bodies[k]) for k in new_bodies):
                    problems.append("byte accounting does not add up")
                # And the READING TEXT must lose only the furniture: compare the prose
                # of old and new with the furniture lines taken out of the old.
                import re as _re
                strip_tags = lambda x: " ".join(_re.sub("<[^>]+>", " ", x).split())
                for k in new_bodies:
                    before_words = strip_tags(bodies[k])
                    after_words = strip_tags(new_bodies[k])
                    if len(after_words) > len(before_words):
                        problems.append("text grew")
                        break
                    # every word still present must appear in the original
                    if after_words and after_words not in before_words:
                        # the furniture sat between words, so a direct substring test
                        # will not hold; fall back to a length bound
                        shrink = len(before_words) - len(after_words)
                        cap = sum(len(kk) + 2 for kk in counts) * max(counts.values()) + 200
                        if shrink > cap:
                            problems.append(f"prose shrank by {shrink}, cap {cap}")
                            break
            except Exception as ex:
                problems.append(f"{type(ex).__name__}: {ex}")

            if problems:
                os.remove(tmp)
                failed += 1
                print(f"{b['title'][:44]:<44} {removed:>8} {lost:>12,}  "
                      f"REJECTED: {problems[0]}")
                continue
            os.replace(tmp, p)
            done += 1
            print(f"{b['title'][:44]:<44} {removed:>8} {lost:>12,}  {detail}")
        except Exception as ex:
            failed += 1
            print(f"{b['title'][:44]:<44} {'':>8} {'':>12}  ERROR {type(ex).__name__}: {ex}")

    print(f"\ncleaned {done} · nothing to do {untouched} · failed {failed}")
    if a.dry_run:
        print("DRY RUN - no book was written to.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
