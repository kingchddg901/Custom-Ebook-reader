"""Put everything the phone needs in one folder, ready to drag across.

  python tools/stage_for_phone.py            refresh the staging folder
  python tools/stage_for_phone.py --dry-run  say what it would do

WHAT THE PHONE NEEDS, and it is exactly two things: the books, and
`catalogue.json` beside them at the top. The app finds the catalogue by name in
the folder you point it at, and every book by the `rel` path the catalogue
records -- so the shelf folders have to survive the copy, which is why this
stages a tree rather than a flat pile.

THE CATALOGUE IS EXPORTED AS PART OF THIS, not left to be remembered. A staging
folder whose books and catalogue were made at different moments is the one shape
that fails quietly: the app opens, the shelf draws, and some books are missing
with nothing to say why.

RE-RUNNABLE. A book already staged at the same size and time is left alone, so a
refresh after changing a handful of books moves a handful of books. A book that
has LEFT the library is deleted from the staging folder, or the phone keeps
every book you ever removed.

Read-only against the library: it copies out and never writes in.
"""
import argparse
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import export_catalogue  # noqa: E402

DEST = os.path.join(os.path.expanduser("~"), "Downloads", "phone-dump",
                    "BookReader library")


def human(n):
    return "%.0f MB" % (n / 1048576) if n < 1073741824 else "%.2f GB" % (n / 1073741824)


def same(a, b):
    """Already staged and unchanged. Size and mtime, not a hash: a hash of 1.7 GB
    every run costs more than the copy it is trying to avoid."""
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    return sa.st_size == sb.st_size and abs(sa.st_mtime - sb.st_mtime) < 2


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=DEST)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    cfg, _ = config.load()
    lib = cfg["library"]
    dest = a.dest

    if not a.dry_run:
        os.makedirs(dest, exist_ok=True)
        print("exporting the catalogue into the staging folder ...", flush=True)
        rc = export_catalogue.main([dest])
        if rc != 0:
            print("\nthe export reported problems; staging anyway, but read them")

    want = {}
    for base, _, files in os.walk(lib):
        for f in files:
            if f.lower().endswith(".epub"):
                p = os.path.join(base, f)
                want[os.path.relpath(p, lib)] = p

    copied = skipped = 0
    bytes_copied = 0
    t0 = time.time()
    for n, (rel, src) in enumerate(sorted(want.items()), 1):
        dst = os.path.join(dest, rel)
        if same(src, dst):
            skipped += 1
            continue
        if a.dry_run:
            copied += 1
            bytes_copied += os.path.getsize(src)
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
        bytes_copied += os.path.getsize(dst)
        if copied % 100 == 0:
            print("  %4d copied, %4d already there (%s)"
                  % (copied, skipped, human(bytes_copied)), flush=True)

    # Books that have left the library since the last staging.
    stale = []
    for base, _, files in os.walk(dest):
        for f in files:
            if not f.lower().endswith(".epub"):
                continue
            p = os.path.join(base, f)
            if os.path.relpath(p, dest) not in want:
                stale.append(p)
    for p in stale:
        if not a.dry_run:
            os.remove(p)

    total = sum(os.path.getsize(os.path.join(b, f))
                for b, _, fs in os.walk(dest) for f in fs) if not a.dry_run else 0

    print()
    print("%d copied, %d already staged, %d removed (gone from the library)"
          % (copied, skipped, len(stale)))
    if copied:
        print("%s in %.0f s" % (human(bytes_copied), time.time() - t0))
    if not a.dry_run:
        print("%s in %s" % (human(total), dest))
        print()
        print("Copy that whole folder to the phone, then point the app at it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
