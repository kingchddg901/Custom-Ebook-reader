"""Write each book's binding -- front, spine, fore-edge, head, tail, back -- INTO the epub.

  python tools/embed_surfaces.py                 dry run, the default
  python tools/embed_surfaces.py --write         actually rewrite the books
  python tools/embed_surfaces.py --write --limit 5

WHY, AND WHAT IT COSTS. The phone build has no server: it reads a folder. Chris's
call is that the folder should be the library and nothing else, so a book carries
its own binding the way it already carries its own cover. That is a real decision
with a real price, and the price is written down here so nobody has to rediscover
it:

  * 259.6 MB of faces, taking the library from 1,483 MB to 1,744. Measured, after
    the run, not estimated before it.
  * HALF OF THAT IS THE FRONT: 128.6 MB, a mean of 114 KB a book. It is the only
    face that is a photograph rather than a strip of texture, and the only one
    drawn at the full width of the board. The other five come to 131 MB together.
  * 46.4 MB of the rest is pure duplication. The back is SHARED -- 283 distinct
    backs across 1,150 books, 15.3 MB of actual pictures -- so a copy in every book
    costs 61.7 MB where one shared folder would cost 15.3.
  * It rewrites all 1,150 books. Back the library up first, and verify against that
    backup afterwards with tools/verify_surfaces_embed.py rather than trusting the
    count this prints: this tool checking its own work is not an independent read.
  * Nothing but this reader can use a spine, so unlike a cover these bytes buy no
    portability. They buy one folder instead of two.

The two page textures -- the leaf and the pastedown -- are NOT embedded. They are
one pair for the whole library, 13 KB together, and belong in the app rather than
copied 1,150 times.

THIS IS THE THIRD THING THAT WRITES INTO THE BOOKS, after embed_covers.py and
set_credits.py, and it holds to the same rules:

  * It ADDS files under `bookreader/` inside the zip and makes ONE metadata edit:
    two <meta> elements recording which build the faces came from. No manifest
    edit, no spine change, no existing file touched. The faces are app data, not
    publication resources, which is exactly why they stay out of the manifest.
  * Every rewritten file is verified before it replaces the original: the archive
    tests clean, mimetype is still first and still stored, the OPF still parses at
    the same path, the spine is the same length, every face is present at its
    exact byte length, the provenance tag survived, and the total bytes of the
    content documents are UNCHANGED -- which is what proves no prose was lost.
  * A file that fails any check is discarded and the original left alone.

It is incremental: a book already carrying this build's faces is skipped, decided
by the tag rather than by a record kept anywhere else. Re-run it after every
surfaces build; --force re-embeds regardless.

DEFAULTS TO A DRY RUN, which embed_covers.py does not. Deliberate: that one
replaces bytes in a file the book already has, and this one rewrites 1,150 books
to add 137 MB. The flag is the pause.
"""
import argparse
import io
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, db as dbmod, epub, library, surfaces  # noqa: E402

# Where the faces live inside the book. Not under META-INF (reserved) and not in
# the manifest (they are not publication resources); a folder of our own, named
# so that anyone opening the zip can see whose they are.
INSIDE = "bookreader/"
# What goes inside the book: everything reader/surfaces.py can serve, DERIVED from
# that one list rather than spelled again here. The two page textures are not in it
# and are not meant to be -- they are shared, and reader/surfaces.py keeps them in
# SHARED, apart from KINDS, for exactly that reason.
FACES = tuple(surfaces.KINDS)
TAG_REV = "bookreader:surfaces-rev"
TAG_FACES = "bookreader:surfaces"


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def face_blobs(cfg, book_id, rec):
    """The five faces for one book, or None with a reason."""
    out = {}
    for kind in FACES:
        name = rec["back"] if kind == "back" else book_id
        p = surfaces.face_path(cfg, kind, name)
        if not p:
            return None, "no %s built" % kind
        with open(p, "rb") as fh:
            out[INSIDE + kind + ".webp"] = fh.read()
    return out, None


def read_tag(path, key):
    """The value of one <meta name=...> in the OPF, or None."""
    try:
        e = epub.Epub(path)
        with zipfile.ZipFile(path) as z:
            opf = z.read(e.opf_path).decode("utf-8", "replace")
    except Exception:
        return None
    marker = 'name="%s"' % key
    i = opf.find(marker)
    if i < 0:
        return None
    j = opf.find('content="', i)
    if j < 0:
        return None
    j += len('content="')
    k = opf.find('"', j)
    return opf[j:k] if k > j else None


CLOSE_METADATA = re.compile(r"</([A-Za-z0-9_.-]+:)?metadata\s*>")


def tag_opf(opf_bytes, rev):
    """Add or replace the two provenance <meta> elements. Text, not a parse:
    ElementTree would rewrite the whole document and its namespaces, and this
    tool's whole claim is that it changes nothing it was not asked to.

    The closing tag MAY CARRY A NAMESPACE PREFIX. Six books on this shelf write
    `<opf:metadata>` -- the three Harper Hall Pern novels, two Dale Browns and a
    Star Wars -- and matching a bare `</metadata>` refused all six. The inserted
    <meta> takes the same prefix as the element it goes inside, so a prefixed
    document stays a prefixed document.
    """
    s = opf_bytes.decode("utf-8", "replace")
    for key in (TAG_REV, TAG_FACES):
        i = s.find('name="%s"' % key)
        while i >= 0:
            start = s.rfind("<", 0, i)
            end = s.find(">", i)
            if start < 0 or end < 0:
                break
            s = s[:start] + s[end + 1:]
            i = s.find('name="%s"' % key)
    m = CLOSE_METADATA.search(s)
    if not m:
        return None
    pre = m.group(1) or ""
    add = ('<%smeta name="%s" content="%s"/>'
           '<%smeta name="%s" content="%s"/>'
           % (pre, TAG_REV, rev, pre, TAG_FACES, " ".join(FACES)))
    k = m.start()
    return (s[:k] + add + s[k:]).encode("utf-8")


def rewrite_adding(src, dest, additions, opf_name, opf_bytes):
    """Copy the archive, adding files and replacing the OPF. mimetype stays first
    and stored, every other entry keeps its name, date and attributes."""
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
                if i.filename in additions:
                    data = additions[i.filename]
                elif i.filename == opf_name:
                    data = opf_bytes
                else:
                    data = z.read(i.filename)
                zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
                zi.external_attr = i.external_attr
                # A face keeps STORED whether it is being added or replaced. The
                # replace path is the SECOND run -- a rebuild, or --force -- and
                # it went through the deflate branch until the compression check
                # caught it, which is a fault that only ever shows up on a phone
                # as a slow shelf, never here.
                out.writestr(zi, data,
                             compress_type=(zipfile.ZIP_STORED
                                            if i.filename in additions
                                            else zipfile.ZIP_DEFLATED))
            for name, data in sorted(additions.items()):
                if name in have:
                    continue
                # WebP is already compressed; deflating it again spends time to
                # gain nothing, and STORED keeps the member readable by a plain
                # byte range, which the phone build will thank us for.
                out.writestr(zipfile.ZipInfo(name, date_time=(2026, 12, 5, 12, 0, 0)),
                             data, compress_type=zipfile.ZIP_STORED)


def verify(path, want_total, want_spine, want_opf, additions, want_rev):
    """Every way this could have gone wrong."""
    problems = []
    try:
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None:
                problems.append("archive is corrupt")
            names = z.namelist()
            if not names or names[0] != "mimetype":
                problems.append("mimetype is not the first entry")
            elif z.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
                problems.append("mimetype is compressed")
            for name, blob in additions.items():
                if name not in names:
                    problems.append("%s is missing" % name)
                elif z.getinfo(name).file_size != len(blob):
                    problems.append("%s is %d bytes, wanted %d"
                                    % (name, z.getinfo(name).file_size, len(blob)))
                elif z.read(name) != blob:
                    problems.append("%s does not match what we wrote" % name)
                elif z.getinfo(name).compress_type != zipfile.ZIP_STORED:
                    # Checked, not assumed. A deflated WebP is the same picture
                    # and costs nothing to read on a desktop, so the mistake is
                    # invisible here and shows up only as a slow phone.
                    problems.append("%s was compressed" % name)
        # The tag, read back the way anything else would read it. Without this a
        # dropped tag is invisible: the book opens, the faces are there, and the
        # next run re-embeds all 1,150 of them for ever.
        if read_tag(path, TAG_REV) != want_rev:
            problems.append("%s did not survive the rewrite" % TAG_REV)
        e = epub.Epub(path)
        with zipfile.ZipFile(path) as z:
            total = sum(len(z.read(n)) for n in e.spine)
        if e.opf_path != want_opf:
            problems.append("opf moved: %s -> %s" % (want_opf, e.opf_path))
        if len(e.spine) != want_spine:
            problems.append("spine changed: %d -> %d" % (want_spine, len(e.spine)))
        if total != want_total:
            problems.append("content bytes changed: %d -> %d" % (want_total, total))
    except Exception as ex:
        problems.append("%s: %s" % (type(ex).__name__, ex))
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="actually rewrite the books; without it this is a dry run")
    ap.add_argument("--limit", type=int, default=0, help="stop after N books")
    ap.add_argument("--title", help="only books whose title contains this")
    ap.add_argument("--series", help="only books whose series contains this")
    ap.add_argument("--force", action="store_true",
                    help="re-embed even where this build's faces are already in")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    idx_s = surfaces.load(cfg)
    if not idx_s:
        sys.exit("No surfaces have been built. Run tools/build_surfaces.py first.")
    rev = idx_s.get("rev") or "?"
    recs = idx_s.get("books") or {}

    with dbmod.Db(cfg["_paths"]["db"]) as db:
        idx = library.scan(cfg, db)
        todo = idx["books"]
        if a.title:
            todo = [b for b in todo if a.title.lower() in b["title"].lower()]
        if a.series:
            todo = [b for b in todo if a.series.lower() in (b.get("series") or "").lower()]

        print("surfaces build %s, %d books on the shelf\n" % (rev, len(todo)))
        head = "%-44s %9s %9s  %s" % ("book", "added", "now", "result")
        print(head)
        print("-" * len(head))

        done = skipped = failed = nofaces = 0
        added_bytes = 0
        for n, b in enumerate(todo):
            if a.limit and done + failed >= a.limit:
                break
            rec = recs.get(b["id"])
            label = b["title"][:44]
            if not rec:
                nofaces += 1
                continue
            full = os.path.join(cfg["library"], b["rel"])
            if not a.force and read_tag(full, TAG_REV) == rev:
                skipped += 1
                continue
            blobs, why = face_blobs(cfg, b["id"], rec)
            if blobs is None:
                nofaces += 1
                print("%-44s %9s %9s  skipped: %s" % (label, "-", "-", why))
                continue
            size = sum(len(v) for v in blobs.values())
            added_bytes += size
            before = os.path.getsize(full)

            if not a.write:
                done += 1
                print("%-44s %9s %9s  would embed"
                      % (label, human(size), human(before + size)))
                continue

            try:
                e = epub.Epub(full)
                with zipfile.ZipFile(full) as z:
                    want_total = sum(len(z.read(x)) for x in e.spine)
                    want_spine = len(e.spine)
                    want_opf = e.opf_path
                    opf_new = tag_opf(z.read(want_opf), rev)
                if opf_new is None:
                    failed += 1
                    print("%-44s %9s %9s  FAILED: no </metadata> to tag"
                          % (label, human(size), "-"))
                    continue
                tmp = full + ".surfaces.tmp"
                rewrite_adding(full, tmp, blobs, want_opf, opf_new)
                problems = verify(tmp, want_total, want_spine, want_opf, blobs, rev)
                if problems:
                    os.remove(tmp)
                    failed += 1
                    print("%-44s %9s %9s  FAILED: %s"
                          % (label, human(size), "-", "; ".join(problems[:2])))
                    continue
                os.replace(tmp, full)
                done += 1
                print("%-44s %9s %9s  embedded"
                      % (label, human(size), human(os.path.getsize(full))))
            except Exception as ex:
                failed += 1
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                print("%-44s %9s %9s  FAILED: %s: %s"
                      % (label, human(size), "-", type(ex).__name__, ex))

    print()
    print("%d %s, %d already carried this build, %d with no faces built, %d failed"
          % (done, "embedded" if a.write else "to embed", skipped, nofaces, failed))
    print("%s of faces%s" % (human(added_bytes), "" if a.write else " would be added"))
    if not a.write:
        print("\nDry run. Nothing was written. Re-run with --write.")


if __name__ == "__main__":
    main()
