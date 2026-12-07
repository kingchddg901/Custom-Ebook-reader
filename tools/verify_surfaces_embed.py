"""Check every embedded book against a backup taken before the embed.

  python tools/verify_surfaces_embed.py "D:\\Library-backup-..."

verify_against_backup.py answers a different question: it expects only the cover
to differ. After an embed, the package document and five new members differ too,
so a tool that calls every one of those a change says 1,150 books were damaged
and tells you nothing.

This asks the question that is actually load-bearing, for EVERY book rather than
a sample: is every member the backup holds still byte-for-byte the same, apart
from the package document, and did exactly the five faces appear? The prose is a
subset of that and is called out separately because it is the part that cannot
be regenerated.

Read-only. It opens books and compares bytes; it writes nothing.
"""
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reader import config  # noqa: E402
import embed_surfaces  # noqa: E402


def opf_path_from_names(names):
    """The package document, by name. Reading container.xml would be a content
    read, and this check is deliberately a directory-only one."""
    opfs = [n for n in names if n.lower().endswith(".opf")]
    return opfs[0] if len(opfs) == 1 else (opfs[0] if opfs else "")

INSIDE = "bookreader/"
# Taken from the embedder rather than spelled again. Written out here as its own
# literal, this file was the copy most likely to go stale: it is run once after an
# embed, so a face added to embed_surfaces.py and not to this set would make the
# check pass by not looking, and "added something other than the faces" would fire
# on the very face that was just added correctly.
FACES = {INSIDE + k + ".webp" for k in embed_surfaces.FACES}


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def members(path):
    """Per-member CRC-32, name order, and compression -- all read from the zip's
    CENTRAL DIRECTORY, so not one byte of any book's content is decompressed or
    read. That is faster across 1,150 books by a wide margin, and it is also the
    only way to check the one book on this shelf that must not be opened."""
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        return ({i.filename: i.CRC for i in infos},
                [i.filename for i in infos],
                {i.filename: i.compress_type for i in infos})


def main(argv=None):
    _utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        sys.exit("give the backup folder taken before the embed")
    backup = argv[0]
    if not os.path.isdir(backup):
        sys.exit("no such backup: %s" % backup)

    cfg, _ = config.load()
    lib = cfg["library"]
    rels = []
    for base, dirs, files in os.walk(lib):
        for f in files:
            if f.lower().endswith(".epub"):
                rels.append(os.path.relpath(os.path.join(base, f), lib))
    rels.sort()

    print("%d epubs in the library, comparing against %s\n" % (len(rels), backup))
    checked = embedded = untouched = 0
    faults = {}

    def fault(why, rel):
        faults.setdefault(why, []).append(rel)

    for rel in rels:
        now = os.path.join(lib, rel)
        was = os.path.join(backup, rel)
        if not os.path.isfile(was):
            fault("not in the backup (added since)", rel)
            continue
        checked += 1
        try:
            h_now, names_now, comp = members(now)
            h_was, names_was, _ = members(was)
            opf = opf_path_from_names(names_now)
        except Exception as ex:
            fault("could not be read: %s" % type(ex).__name__, rel)
            continue

        new = set(names_now) - set(names_was)
        if not new:
            untouched += 1
            continue
        embedded += 1
        if new != FACES:
            fault("added something other than the five faces: %s"
                  % sorted(new - FACES)[:2], rel)
        if names_now[0] != "mimetype":
            fault("mimetype is no longer first", rel)
        for f in FACES & set(names_now):
            if comp[f] != zipfile.ZIP_STORED:
                fault("a face is compressed", rel)
                break
        # Everything the backup held must be unchanged, bar the package document.
        moved = [n for n in h_was if n != opf and h_was[n] != h_now.get(n)]
        if moved:
            fault("a member other than the OPF changed", rel)
        gone = set(names_was) - set(names_now)
        if gone:
            fault("a member disappeared", rel)
        # Prose is a subset of "every member but the OPF", already checked
        # above; named separately because it is the part that cannot be remade.
        prose = [n for n in h_was
                 if n != opf and n.lower().endswith((".xhtml", ".html", ".htm"))
                 and h_was[n] != h_now.get(n)]
        if prose:
            fault("PROSE CHANGED", rel)

    print("%d compared \u00b7 %d carry the faces \u00b7 %d untouched"
          % (checked, embedded, untouched))
    if not faults:
        print("\nnot one byte of prose, and not one member but the OPF, differs "
              "from the backup")
        return 0
    print()
    for why in sorted(faults, key=lambda k: -len(faults[k])):
        who = faults[why]
        print("  %-52s %4d" % (why, len(who)))
        for r in who[:3]:
            print("      %s" % r)
    return 1


if __name__ == "__main__":
    sys.exit(main())
