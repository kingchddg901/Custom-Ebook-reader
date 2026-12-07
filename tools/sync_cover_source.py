"""Read the cover-provenance tags back out of the books and bring CATALOGUE.csv's
cover_source column into line with them.

  python tools/sync_cover_source.py              # report only, writes nothing
  python tools/sync_cover_source.py --write

WHY: tools/embed_covers.py writes <meta name="bookreader:cover-source"> into a book
when its cover is installed. The catalogue column is maintained by hand and never
hears about it, so after a cover batch the two records disagree -- and the epubs are
the more trustworthy of the two, because a tag backed by a C2PA signature is evidence
where the column is a judgement.

WHICH WAY AUTHORITY RUNS. Only a tag carrying evidence of its own may change the
column:

    c2pa-openai            the generator signed the file
    itxt-painting-method   a bespoke chunk this workflow wrote
    asserted               --cover-source, the operator's claim at install time

A tag reading catalogue-by-eye is NOT authority. It was copied out of this very
column, so writing it back is circular -- and worse, it would silently undo a
correction later made in the catalogue, which is the one place that split is
maintained by hand. Those rows are counted and skipped, and the count is printed so
the skip is visible rather than implied.

THIS WRITES TO THE LIBRARY, which everything else here treats as read-only. So:

  * CATALOGUE.csv is the ONLY file it touches. No epub is opened for writing.
  * The file is copied to the backup folder before anything is written.
  * The replacement is atomic: a temp file beside it, verified, then os.replace.
  * The UTF-8 BOM and CRLF line endings are preserved -- dropping the BOM is a real
    bug this project has already had once, in import_books.py, which read with
    utf-8-sig and wrote back with plain utf-8 for every import before it was caught.
  * The header is read from the FILE, not from a FIELDS constant here, so this tool
    cannot drop a column by disagreeing with the importer about what the columns are.
  * Row count and column count are asserted unchanged before the replace.

Run it AFTER a cover batch, as the step that makes the catalogue agree with the books:

    embed_covers --cover-source generated  ->  sync_cover_source --write  ->  rescan
"""
import argparse
import csv
import io
import os
import re
import shutil
import sys
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config  # noqa: E402

# Never opened, by standing instruction.
EXCLUDE = os.path.join("Memory, Sorrow and Thorn",
                       "03 - To Green Angel Tower - Tad Williams.epub")

TAG_SOURCE = "bookreader:cover-source"
TAG_EVIDENCE = "bookreader:cover-evidence"

# Evidence that outranks the catalogue column. catalogue-by-eye is deliberately
# absent: it came FROM that column.
AUTHORITATIVE = ("c2pa-openai", "itxt-painting-method", "asserted")

BACKUP_ROOT = os.path.join(os.path.expanduser("~"), "Downloads",
                           "Genned Covers", "_library-backups")


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def read_tag(path):
    """(source, evidence) out of a book's OPF, or (None, None).

    Reads the package document directly rather than through reader.epub: this
    needs two attributes out of the metadata, and a full parse of 1043 books to
    get them costs a minute for nothing.
    """
    try:
        with zipfile.ZipFile(path) as z:
            c = z.read("META-INF/container.xml").decode("utf-8", "replace")
            m = re.search(r'full-path="([^"]+)"', c)
            if not m:
                return None, None
            opf = z.read(m.group(1)).decode("utf-8", "replace")
    except Exception:
        return None, None
    got = {}
    for mm in re.finditer(r'(?is)<(?:\w+:)?meta\b([^>]*)>', opf):
        attrs = mm.group(1)
        nm = re.search(r'name="([^"]*)"', attrs)
        ct = re.search(r'content="([^"]*)"', attrs)
        if nm and ct and nm.group(1) in (TAG_SOURCE, TAG_EVIDENCE):
            got[nm.group(1)] = ct.group(1)
    return got.get(TAG_SOURCE), got.get(TAG_EVIDENCE)


def classify(column_value, src, ev, accept):
    """What a book's tag means for its catalogue row.

    One of "untagged", "echo" (a tag with no authority over the column),
    "agree", or "change". Pulled out of main() so the authority rule can be
    tested without a library to run it against.
    """
    if not src:
        return "untagged"
    if ev not in accept:
        return "echo"
    if column_value == src:
        return "agree"
    return "change"


def plan_changes(rows, lib, accept, series=None, reader=None):
    """Walk the catalogue and work out what each row's tag implies.

    reader is injectable for one specific reason: it lets a test prove the
    excluded book is never opened, by passing a reader that raises if it is.
    The exclusion above is the only thing standing between the two.
    """
    reader = reader or read_tag
    counts = {"agree": 0, "echo": 0, "untagged": 0, "missing": 0}
    changes = []
    for r in rows:
        rel = r.get("path") or ""
        if rel == EXCLUDE:
            counts["untagged"] += 1
            continue
        if series and series.lower() not in (r.get("series") or "").lower():
            continue
        full = os.path.join(lib, rel)
        if not os.path.isfile(full):
            counts["missing"] += 1
            continue
        src, ev = reader(full)
        kind = classify(r.get("cover_source"), src, ev, accept)
        if kind == "change":
            changes.append((rel, r.get("cover_source"), src, ev, r))
        else:
            counts[kind] += 1
    return changes, counts


def load_catalogue(cat_path):
    """rows, fieldnames -- header taken from the file so no column can be lost."""
    with io.open(cat_path, encoding="utf-8-sig", newline="") as fh:
        r = csv.DictReader(fh)
        rows = list(r)
        return rows, list(r.fieldnames or [])


def write_catalogue(cat_path, rows, fieldnames, want_rows, want_cols):
    """Atomic, BOM and CRLF intact, and refuses to shrink the file."""
    assert len(rows) == want_rows, (
        "row count changed: %d -> %d" % (want_rows, len(rows)))
    assert len(fieldnames) == want_cols, (
        "column count changed: %d -> %d" % (want_cols, len(fieldnames)))
    tmp = cat_path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    # closed explicitly: on Windows an open handle on tmp can make the
    # os.replace below fail outright, and relying on refcount timing for that
    # is the kind of thing that fails once in a hundred runs
    with open(tmp, "rb") as fh:
        raw = fh.read()
    bom = bytes((0xEF, 0xBB, 0xBF))
    lf, crlf = bytes((10,)), bytes((13, 10))
    problems = []
    if raw[:3] != bom:
        problems.append("the replacement lost the UTF-8 byte-order mark")
    if raw.count(lf) != raw.count(crlf):
        problems.append("the replacement has %d bare LF among %d CRLF"
                        % (raw.count(lf) - raw.count(crlf), raw.count(crlf)))
    back, _ = load_catalogue(tmp)
    if len(back) != want_rows:
        problems.append("reading it back gives %d rows, not %d"
                        % (len(back), want_rows))
    if problems:
        os.remove(tmp)
        return problems
    os.replace(tmp, cat_path)
    return []


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="actually update the column; without it, report only")
    ap.add_argument("--series", help="only books whose series contains this")
    ap.add_argument("--allow-by-eye", action="store_true",
                    help="also accept catalogue-by-eye tags as authority. Circular "
                         "by construction -- only for rebuilding a column that was "
                         "lost, never after a hand correction")
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    lib = cfg["library"]
    cat_path = os.path.join(lib, "CATALOGUE.csv")
    rows, fieldnames = load_catalogue(cat_path)
    if "cover_source" not in fieldnames:
        print("CATALOGUE.csv has no cover_source column.")
        return 2
    want_rows, want_cols = len(rows), len(fieldnames)
    print("catalogue: %d rows, %d columns" % (want_rows, want_cols))

    accept = AUTHORITATIVE + (("catalogue-by-eye",) if a.allow_by_eye else ())

    changes, counts = plan_changes(rows, lib, accept, series=a.series)

    print("")
    print("tagged and already agreed      : %d" % counts["agree"])
    print("tagged, evidence not authority : %d  (catalogue-by-eye; skipped)"
          % counts["echo"])
    print("carrying no tag                : %d" % counts["untagged"])
    print("row has no file on disk        : %d" % counts["missing"])
    print("DISAGREE, column would change  : %d" % len(changes))

    if changes:
        print("")
        head = "%-62s %-10s %-10s %s" % ("book", "column", "tag", "evidence")
        print(head)
        print("-" * len(head))
        for rel, old, new, ev, _ in changes:
            print("%-62s %-10s %-10s %s" % (rel[-62:], old, new, ev))

    if not a.write:
        print("")
        print("REPORT ONLY - nothing was written. Re-run with --write to apply.")
        return 0

    if not changes:
        print("")
        print("Nothing to change, so nothing was written.")
        return 0

    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    bdir = os.path.join(BACKUP_ROOT, "catalogue-" + stamp)
    os.makedirs(bdir, exist_ok=True)
    shutil.copy2(cat_path, os.path.join(bdir, "CATALOGUE.csv.before"))
    print("")
    print("backed up to %s" % bdir)

    for _, _, new, _, r in changes:
        r["cover_source"] = new
    problems = write_catalogue(cat_path, rows, fieldnames, want_rows, want_cols)
    if problems:
        print("REJECTED, the catalogue is untouched:")
        for p in problems:
            print("   %s" % p)
        return 1
    print("updated %d rows. Run a rescan so the reader picks the change up."
          % len(changes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
