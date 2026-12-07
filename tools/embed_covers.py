"""Write the covers you chose INTO the epub files themselves.

  python tools/embed_covers.py --dry-run
  python tools/embed_covers.py

WHY: a cover in the override folder is only visible to this reader. Embedded, it travels
with the book -- Calibre, a phone, anything else sees it, and the library stops depending
on anything outside itself.

WHY IT WILL NOT MAKE THE SHELF FASTER: the shelf was slow because each cover was 400-540
KB, not because of where it was stored. Reading the same bytes out of a zip is no faster.
Thumbnails fixed that; this is about portability.

THIS IS ONE OF TWO THINGS THAT WRITE INTO THE BOOKS. Everything else in this project
treats the library as read-only, and three tests assert that for the reader package.
The other writer is tools/set_credits.py, which replaces one book's dc:creator and
reuses the rewrite and verify below rather than keeping a second copy of them. So:

  * It replaces the BYTES OF ONE FILE inside the zip -- the image the book already
    declares as its cover -- and makes ONE metadata edit beside it: two <meta>
    elements recording where that cover art came from, written into <metadata>
    (see TAG_SOURCE below). No manifest edit, no spine change, nothing structural.
    The tag is written ONLY when something can actually say where the art came
    from -- the file's own C2PA or iTXt provenance, an explicit --cover-source, or
    the catalogue -- and verify() rejects a rewrite that lost it, so it cannot go
    missing quietly. A book that declares no cover is skipped rather than
    restructured, unless --add-missing is passed: that is the one mode that adds to
    the MANIFEST, and it exists because 20 books on this shelf declare no cover at
    all and would otherwise never carry one.

RUN IT AFTER EVERY COVER BATCH. It is incremental by default: a book whose embedded
image already IS the chosen cover is skipped, measured by comparing the two images
rather than by keeping a record anywhere. So the post-cover ritual is

    rescan -> make_thumbnails -> embed_covers -> rescan

and the third step costs almost nothing on books already done. --force re-embeds
regardless, which is what you want after changing --max-width or QUALITY.
  * The new image is written in the SAME FORMAT the book already used, so the declared
    media-type stays true.
  * Every rewritten file is verified before it replaces the original: the archive tests
    clean, mimetype is still the first entry and still stored uncompressed, the OPF still
    parses, the spine is the same length, and the total bytes of the content documents
    are UNCHANGED -- that last one proves no prose was lost.
  * A file that fails any check is discarded and the original left alone.

Back up the library first. This rewrites real books.
"""
import argparse
import csv
import io
import os
import shutil
import sys
import zipfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

from reader import config, covers as CV, db as dbmod, epub, library  # noqa: E402

MAX_W = 1000        # a cover inside a book; bigger only bloats the file
QUALITY = 86

# ---- where the cover art came from -------------------------------------
# Two <meta> elements written into the OPF beside the cover, so the answer to
# "is this your art or a stand-in?" lives in the book instead of only in a
# column of CATALOGUE.csv that is maintained by hand. tools/sync_cover_source.py
# reads these back and brings that column into line with them.
TAG_SOURCE = "bookreader:cover-source"
TAG_EVIDENCE = "bookreader:cover-evidence"

PNG_SIG = bytes((137, 80, 78, 71, 13, 10, 26, 10))
NUL = bytes((0,))

_CAT = None


def cover_evidence(blob):
    """What the override FILE itself says about where it came from.

    Measured over all 427 overrides on 2026-11-28: 27 carry a C2PA manifest
    signed by OpenAI's media service and 14 carry iTXt text. Only 13 of those
    14 are counted here, because evidence means a BESPOKE key -- "Painting
    method" or "Painting brief", which no other tool writes. The 14th carries
    only a generic "Description", which a scanner or an editor could equally
    have put there, so it falls through to the catalogue below and is tagged
    by-eye rather than from the file. The remaining 386 carry nothing at all --
    bare IHDR/IDAT/IEND.
    So do the composites: all 238 on disk are bare, because the compositing
    step strips provenance. Nothing upstream will answer this for us, which is
    why --cover-source and the catalogue exist as fallbacks below.

    Returns an evidence string, or None when the bytes say nothing.
    """
    if not blob or blob[:8] != PNG_SIG:
        return None
    off, n = 8, len(blob)
    while off + 8 <= n:
        ln = int.from_bytes(blob[off:off + 4], "big")
        typ = blob[off + 4:off + 8]
        data = blob[off + 8:off + 8 + ln]
        if typ == b"caBX" and b"OpenAI" in data:
            return "c2pa-openai"
        if typ == b"iTXt" and data.split(NUL, 1)[0] in (b"Painting method",
                                                        b"Painting brief"):
            return "itxt-painting-method"
        if typ == b"IEND":
            break
        off += 12 + ln
    return None


def catalogue_sources(library_dir):
    """path -> cover_source out of CATALOGUE.csv.

    That column is the only authority for the generated/supplied split, and it
    was filled in by eye, so anything taken from here is tagged as such rather
    than presented as measured. An absent or unreadable catalogue yields {},
    which means no tag rather than a guess.
    """
    global _CAT
    if _CAT is None:
        _CAT = {}
        try:
            with open(os.path.join(library_dir, "CATALOGUE.csv"),
                      encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    if row.get("cover_source"):
                        _CAT[row["path"]] = row["cover_source"]
        except OSError:
            pass
    return _CAT


def cover_claim(blob, rel, library_dir, asserted=None):
    """(source, evidence) to write, or (None, None) to write no tag at all.

    The file's own evidence wins: a C2PA signature or a Painting method chunk
    is a stronger claim than anything we could be told. Then an explicit
    --cover-source for a batch the operator knows. Then the catalogue's by-eye
    split. When nothing can say, NO TAG IS WRITTEN -- an absent tag reads as
    unknown, where a guessed one would read as fact.
    """
    ev = cover_evidence(blob)
    if ev:
        return "generated", ev
    if asserted:
        return asserted, "asserted"
    cs = catalogue_sources(library_dir).get(rel)
    if cs in ("generated", "supplied"):
        return cs, "catalogue-by-eye"
    return None, None


def tag_opf(opf, source, evidence):
    """Write the two elements into <metadata>, replacing any already there.

    Idempotent, so --force can re-run over a book that is already tagged
    without stacking duplicates.

    The epub2 name/content form is used even for the 20 epub3 packages in this
    library, which is what add_cover_to_opf already does for <meta name="cover">
    and what calibre has been writing into 769 of these books for years.
    """
    import re
    out = opf
    for key, val in ((TAG_SOURCE, source), (TAG_EVIDENCE, evidence)):
        el = '<meta name="%s" content="%s"/>' % (key, val)
        pat = re.compile(r'(?is)<(?:\w+:)?meta\b[^>]*name="' + key + r'"[^>]*>')
        m = pat.search(out)
        if m:
            out = out[:m.start()] + el + out[m.end():]
        else:
            md = re.search(r"(?is)</(?:\w+:)?metadata>", out)
            assert md, "no metadata close tag"
            out = out[:md.start()] + "  " + el + "\n  " + out[md.start():]
    return out



def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def shaped(blob, fmt, max_w=MAX_W, max_h=None):
    """The new cover, in the format the book already uses, at a sane size.

    A cover is portrait, so HEIGHT is the dimension that decides how it looks on a
    device and how much it weighs; --max-height is the useful lever and a width cap
    alone bites unevenly across the 91 different cover shapes on this shelf.
    Whichever cap binds harder wins, and neither ever upscales.
    """
    im = Image.open(io.BytesIO(blob))
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[-1])
        im = flat
    else:
        im = im.convert("RGB")
    w, h = im.size
    scale = 1.0
    if max_w and w > max_w:
        scale = min(scale, max_w / w)
    if max_h and h > max_h:
        scale = min(scale, max_h / h)
    if scale < 1.0:
        im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))),
                       Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    if fmt == "png":
        im.save(buf, "PNG", optimize=True)
    else:
        im.save(buf, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    return buf.getvalue(), im.size


def same_art(a_blob, b_blob, at=(48, 72), tol=12.0):
    """Are these two images the same artwork?

    Compared at thumbnail size so JPEG quantisation and a resize do not register.
    Measured across all 427 books on this shelf: a cover that IS the chosen art
    scores 0.29 median and 0.81 worst, while the same test against the publisher
    cover it replaced scores 64 -- so 12 sits an order of magnitude clear of both
    and the check is not one that cannot fail.
    """
    try:
        from PIL import ImageChops
        ims = []
        for blob in (a_blob, b_blob):
            im = Image.open(io.BytesIO(blob))
            im.load()
            ims.append(im.convert("RGB").resize(at, Image.Resampling.LANCZOS))
        diff = ImageChops.difference(*ims).convert("L")
        try:
            px = list(diff.get_flattened_data())
        except AttributeError:          # Pillow < 11
            px = list(diff.getdata())
        return (sum(px) / len(px)) <= tol
    except Exception:
        return False                    # cannot tell -> do the work


def content_bytes(path):
    """Total bytes of every content document, and the spine length. If either changes,
    the rewrite damaged the book."""
    e = epub.Epub(path)
    with zipfile.ZipFile(path) as z:
        total = sum(len(z.read(n)) for n in e.spine)
    return total, len(e.spine), e.opf_path


def add_cover_to_opf(opf, href, item_id="genned-cover"):
    """Declare href as the book's cover. Only used by --add-missing.

    Both forms are written because readers disagree about which one counts: epub2
    looks at <meta name="cover"> and epub3 at properties="cover-image".
    """
    import re
    mm = re.search(r"(?is)</(?:\w+:)?manifest>", opf)
    assert mm, "no manifest close tag"
    item = ('    <item id="%s" href="%s" media-type="image/jpeg"'
            ' properties="cover-image"/>\n  ' % (item_id, href))
    opf = opf[:mm.start()] + item + opf[mm.start():]
    meta = '<meta name="cover" content="%s"/>' % item_id
    mc = re.search(r'(?is)<(?:\w+:)?meta\b[^>]*name="cover"[^>]*>', opf)
    if mc:
        opf = opf[:mc.start()] + meta + opf[mc.end():]
    else:
        md = re.search(r"(?is)</(?:\w+:)?metadata>", opf)
        assert md, "no metadata close tag"
        opf = opf[:md.start()] + "  " + meta + "\n  " + opf[md.start():]
    return opf


def rewrite(src, dest, target_name, new_bytes, opf_name=None, opf_bytes=None):
    """Copy the archive, replacing one file's bytes. mimetype stays first and stored.

    target_name may be a file the archive does not yet hold, which is how
    --add-missing adds a cover image; opf_name/opf_bytes replace the package
    document in the same pass.
    """
    with zipfile.ZipFile(src) as z:
        infos = z.infolist()
        have = {i.filename for i in infos}
        with zipfile.ZipFile(dest, "w") as out:
            mt = next((i for i in infos if i.filename == "mimetype"), None)
            if mt is not None:
                out.writestr(zipfile.ZipInfo("mimetype"), z.read("mimetype"),
                             compress_type=zipfile.ZIP_STORED)
            for i in infos:
                if i.filename == "mimetype":
                    continue
                if i.filename == target_name:
                    data = new_bytes
                elif opf_name and i.filename == opf_name:
                    data = opf_bytes
                else:
                    data = z.read(i.filename)
                zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
                zi.external_attr = i.external_attr
                out.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED)
            if target_name not in have:
                out.writestr(zipfile.ZipInfo(target_name,
                                             date_time=(2026, 11, 27, 12, 0, 0)),
                             new_bytes, compress_type=zipfile.ZIP_DEFLATED)


def verify(path, want_total, want_spine, want_opf, target_name,
           want_tag=False):
    """Every way this could have gone wrong.

    want_tag asserts the provenance tag is in the rewritten OPF. Without it a
    dropped tag would be invisible: the book still opens, the cover still shows,
    and an absent tag is indistinguishable from a book we chose not to tag.
    """
    problems = []
    try:
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                problems.append("archive is corrupt")
            names = z.namelist()
            if not names or names[0] != "mimetype":
                problems.append("mimetype is not the first entry")
            else:
                mi = z.getinfo("mimetype")
                if mi.compress_type != zipfile.ZIP_STORED:
                    problems.append("mimetype is compressed")
            if target_name not in names:
                problems.append("the cover file vanished")
            if want_tag:
                try:
                    o = z.read(want_opf).decode("utf-8", "replace")
                except KeyError:
                    o = ""
                for key in (TAG_SOURCE, TAG_EVIDENCE):
                    if ('name="%s"' % key) not in o:
                        problems.append("%s did not survive the rewrite" % key)
        total, spine, opf = content_bytes(path)
        if opf != want_opf:
            problems.append(f"opf moved: {want_opf} -> {opf}")
        if spine != want_spine:
            problems.append(f"spine changed: {want_spine} -> {spine}")
        if total != want_total:
            problems.append(f"content bytes changed: {want_total} -> {total}")
    except Exception as ex:
        problems.append(f"{type(ex).__name__}: {ex}")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-width", type=int, default=MAX_W)
    ap.add_argument("--max-height", type=int, default=0,
                    help="cap the height too; 0 = no height cap")
    ap.add_argument("--limit", type=int, default=0, help="stop after N books (for a trial)")
    ap.add_argument("--title", help="only books whose title contains this")
    ap.add_argument("--series", help="only books whose series contains this")
    ap.add_argument("--force", action="store_true",
                    help="re-embed even where the cover is already the chosen art")
    ap.add_argument("--cover-source", choices=("generated", "supplied"),
                    help="assert what this batch of covers is, for the ones "
                         "whose own bytes do not say and that the catalogue "
                         "cannot answer either")
    ap.add_argument("--add-missing", action="store_true",
                    help="give a book that declares NO cover one, by editing its OPF")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        todo = [b for b in idx["books"] if b["cover"] == "override"]
        if a.title:
            todo = [b for b in todo if a.title.lower() in b["title"].lower()]
        if a.series:
            todo = [b for b in todo if a.series.lower() in b["series"].lower()]
        print(f"{len(todo)} books have a cover you chose\n")

        head = f"{'book':<40} {'into':<22} {'size':<20} result"
        print(head)
        print("-" * len(head))
        done = skipped = failed = 0
        before_total = after_total = 0

        for n, b in enumerate(todo):
            if a.limit and n >= a.limit:
                break
            full = os.path.join(cfg["library"], b["rel"])
            try:
                e = epub.open_epub(full)
                c = e.cover()
                if not c or not c["name"]:
                    if not a.add_missing:
                        print(f"{b['title'][:40]:<40} {'-':<22} {'-':<20} "
                              f"declares no cover; skipped rather than restructured")
                        skipped += 1
                        continue
                    blob, _ = CV.read(cfg, db, b, full)
                    if not blob:
                        skipped += 1
                        continue
                    new, size = shaped(blob, "jpeg", a.max_width, a.max_height)
                    href = "genned-cover.jpg"
                    name = (e.opf_dir + "/" + href).lstrip("/") if e.opf_dir else href
                    csrc, cev = cover_claim(blob, b["rel"], cfg["library"],
                                            a.cover_source)
                    tagnote = ("tag " + csrc + "/" + cev) if csrc else "no tag"
                    if a.dry_run:
                        print(f"{b['title'][:40]:<40} {href:<22} {'add':<20} "
                              f"{size[0]}x{size[1]} jpeg (OPF edited) {tagnote}")
                        done += 1
                        continue
                    want_total, want_spine, want_opf = content_bytes(full)
                    with zipfile.ZipFile(full) as z:
                        opf_src = z.read(e.opf_path).decode("utf-8", "replace")
                    tmp = full + ".rewrite"
                    opf_new = add_cover_to_opf(opf_src, href)
                    if csrc:
                        opf_new = tag_opf(opf_new, csrc, cev)
                    rewrite(full, tmp, name, new, opf_name=e.opf_path,
                            opf_bytes=opf_new.encode("utf-8"))
                    problems = verify(tmp, want_total, want_spine, want_opf, name,
                                      want_tag=bool(csrc))
                    if problems:
                        os.remove(tmp)
                        failed += 1
                        print(f"{b['title'][:40]:<40} {href:<22} {'':<20} "
                              f"REJECTED: {problems[0]}")
                        continue
                    os.replace(tmp, full)
                    done += 1
                    print(f"{b['title'][:40]:<40} {href:<22} "
                          f"{'added':<20} {size[0]}x{size[1]} jpeg")
                    continue
                blob, _ = CV.read(cfg, db, b, full)
                if not blob:
                    skipped += 1
                    continue
                new, size = shaped(blob, c["fmt"], a.max_width, a.max_height)
                if not a.force and same_art(c["bytes"], new):
                    print(f"{b['title'][:40]:<40} {c['name'][:22]:<22} {'':<20} "
                          f"already the chosen cover; skipped")
                    skipped += 1
                    continue
                csrc, cev = cover_claim(blob, b["rel"], cfg["library"],
                                        a.cover_source)
                tagnote = ("tag " + csrc + "/" + cev) if csrc else "no tag"
                before = os.path.getsize(full)
                before_total += before
                if a.dry_run:
                    print(f"{b['title'][:40]:<40} {c['name'][:22]:<22} "
                          f"{human(before) + ' -> ~' + human(before - len(c['bytes']) + len(new)):<20} "
                          f"{size[0]}x{size[1]} {c['fmt']} {tagnote}")
                    after_total += before - len(c["bytes"]) + len(new)
                    done += 1
                    continue

                want_total, want_spine, want_opf = content_bytes(full)
                tmp = full + ".rewrite"
                opf_name = opf_bytes = None
                if csrc:
                    with zipfile.ZipFile(full) as z:
                        opf_src = z.read(e.opf_path).decode("utf-8", "replace")
                    opf_name = e.opf_path
                    opf_bytes = tag_opf(opf_src, csrc, cev).encode("utf-8")
                rewrite(full, tmp, c["name"], new, opf_name=opf_name,
                        opf_bytes=opf_bytes)
                problems = verify(tmp, want_total, want_spine, want_opf, c["name"],
                                  want_tag=bool(csrc))
                if problems:
                    os.remove(tmp)
                    failed += 1
                    print(f"{b['title'][:40]:<40} {c['name'][:22]:<22} {'':<20} "
                          f"REJECTED: {problems[0]}")
                    continue
                os.replace(tmp, full)
                after = os.path.getsize(full)
                after_total += after
                done += 1
                print(f"{b['title'][:40]:<40} {c['name'][:22]:<22} "
                      f"{human(before) + ' -> ' + human(after):<20} "
                      f"{size[0]}x{size[1]} {tagnote}")
            except Exception as ex:
                failed += 1
                print(f"{b['title'][:40]:<40} {'':<22} {'':<20} "
                      f"ERROR {type(ex).__name__}: {ex}")

        print(f"\nembedded {done} · skipped {skipped} · failed {failed}")
        print(f"library grew {human(before_total)} -> {human(after_total)}")
        if a.dry_run:
            print("\nDRY RUN - no book was written to.")
        else:
            print("\nThe override folder is untouched, so nothing is lost either way.")
            print("Run tools/make_thumbnails.py --rebuild if you want thumbnails re-cut.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
