"""Convert a folder of PDFs to epub, into a staging directory.

Staging, not the library. Conversion is the slow, lossy step and it is worth looking at
the result before anything lands on the shelf: nothing here writes to the library.

    python tools/convert_batch.py <src-folder> <staging-folder> [--pattern PAT]

Calibre does the work -- the same route the 138 books already marked "converted from
pdf" came in by. One conversion measured at 8.5s, so a batch of forty is minutes, not
hours.
"""
import argparse
import os
import subprocess
import sys
import time

CALIBRE = r"C:\Program Files\Calibre2\ebook-convert.exe"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("staging")
    ap.add_argument("--pattern", default=".pdf")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    if not os.path.isfile(CALIBRE):
        print("ebook-convert not found at", CALIBRE)
        return 2
    os.makedirs(a.staging, exist_ok=True)

    srcs = sorted(f for f in os.listdir(a.src)
                  if f.lower().endswith(a.pattern.lower()))
    print("%d source files" % len(srcs))
    ok = fail = skip = 0
    for i, f in enumerate(srcs, 1):
        out = os.path.join(a.staging, os.path.splitext(f)[0] + ".epub")
        if os.path.isfile(out):
            print("  [%2d/%d] already converted: %s" % (i, len(srcs), f[:54]))
            skip += 1
            continue
        if a.dry_run:
            print("  [%2d/%d] would convert %s" % (i, len(srcs), f[:54]))
            continue
        t0 = time.time()
        r = subprocess.run([CALIBRE, os.path.join(a.src, f), out,
                            "--enable-heuristics"],
                           capture_output=True, text=True)
        if r.returncode == 0 and os.path.isfile(out):
            ok += 1
            print("  [%2d/%d] %5.1fs  %s" % (i, len(srcs), time.time() - t0, f[:54]))
        else:
            fail += 1
            print("  [%2d/%d] FAILED  %s" % (i, len(srcs), f[:54]))
            print("           %s" % (r.stderr or r.stdout or "")[-200:].replace("\n", " "))
    print()
    print("converted %d · already there %d · failed %d" % (ok, skip, fail))
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
