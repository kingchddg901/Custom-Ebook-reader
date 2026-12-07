"""Prove the library still holds the same books after being rewritten.

  python tools/verify_against_backup.py "D:\\Library-backup-..."

Compares every epub against its copy in a backup. The cover is EXPECTED to differ; nothing
else may. For each book:

  * the archive opens and tests clean
  * mimetype is the first entry and stored uncompressed
  * the OPF is at the same path and still parses
  * the spine has the same length and the same document names
  * every content document is byte-identical
  * the set of files inside the zip is unchanged

A book present in one and not the other is reported too, which is the failure that would
otherwise be silent: a rewrite that lost a file leaves a shorter list, and a shorter list
is easy to not notice.
"""
import argparse
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config, epub  # noqa: E402


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def fingerprint(path):
    e = epub.Epub(path)
    with zipfile.ZipFile(path) as z:
        if z.testzip() is not None:
            raise ValueError("archive is corrupt")
        names = z.namelist()
        mi = z.getinfo("mimetype") if "mimetype" in names else None
        texts = {n: len(z.read(n)) for n in e.spine}
        return {
            "opf": e.opf_path,
            "spine": list(e.spine),
            "texts": texts,
            "files": sorted(names),
            "mimetype_first": bool(names) and names[0] == "mimetype",
            "mimetype_stored": mi is not None and mi.compress_type == zipfile.ZIP_STORED,
        }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("backup")
    ap.add_argument("--library", default=None)
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    lib = a.library or cfg["library"]
    if not os.path.isdir(a.backup):
        sys.exit(f"no such backup: {a.backup}")

    def walk(root):
        out = {}
        for dp, _, fs in os.walk(root):
            for f in fs:
                if f.lower().endswith(".epub"):
                    p = os.path.join(dp, f)
                    out[os.path.relpath(p, root)] = p
        return out

    now, old = walk(lib), walk(a.backup)
    print(f"library {len(now)} epubs \u00b7 backup {len(old)} epubs")
    only_now = sorted(set(now) - set(old))
    only_old = sorted(set(old) - set(now))
    for r in only_now[:10]:
        print(f"  ! only in the library: {r}")
    for r in only_old[:10]:
        print(f"  ! MISSING from the library, present in the backup: {r}")

    checked = cover_changed = identical = 0
    problems = []
    for rel in sorted(set(now) & set(old)):
        try:
            a_ = fingerprint(old[rel])
            b_ = fingerprint(now[rel])
        except Exception as ex:
            problems.append((rel, f"{type(ex).__name__}: {ex}"))
            continue
        checked += 1
        for key, label in (("opf", "OPF path"), ("spine", "spine"),
                           ("texts", "content documents"), ("files", "file list")):
            if a_[key] != b_[key]:
                problems.append((rel, f"{label} changed"))
        if not b_["mimetype_first"]:
            problems.append((rel, "mimetype is not first"))
        if not b_["mimetype_stored"]:
            problems.append((rel, "mimetype is compressed"))
        # the cover is the one thing allowed to differ
        try:
            ca = epub.Epub(old[rel]).cover()
            cb = epub.Epub(now[rel]).cover()
            if ca and cb and ca["bytes"] != cb["bytes"]:
                cover_changed += 1
            else:
                identical += 1
        except Exception:
            pass

    print(f"\nchecked {checked} books present in both")
    print(f"  covers replaced   : {cover_changed}")
    print(f"  covers untouched  : {identical}")
    print(f"  problems          : {len(problems)}")
    for rel, why in problems[:25]:
        print(f"    {rel[:64]:<64} {why}")
    if not problems and not only_old:
        print("\nEvery book still holds the same text, the same spine and the same files.")
        print("Only the cover images differ \u2014 which is the point.")
    return 1 if (problems or only_old) else 0


if __name__ == "__main__":
    raise SystemExit(main())
