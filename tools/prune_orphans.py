"""Remove database rows and cover files left behind by a book that is gone.

  python tools/prune_orphans.py            report only
  python tools/prune_orphans.py --write    actually remove

Nothing in this project deletes a book. import_books.py only adds, and when a book IS
retired by hand -- an omnibus replaced by the novels split out of it, a file that turned
out to be a sample rather than the book -- removing the epub and its catalogue row
leaves three things behind:

  * its row in `books`
  * its rows in positions, furthest, bookmarks, history, cover_quality, cover_verdict
    and cover_info, all of which key on book_id
  * its override cover and its thumbnail, both named after the book id

None of it shows on the shelf, because the index is built by walking the library, which
is exactly why it accumulates unnoticed. Two retired omnibuses left 1.35 MB of cover
files and four stale rows that nothing would ever have reported.

WHY THIS IS CAREFUL. It deletes from the table holding reading positions and the cover
verdicts, which are the only judgements on this shelf made by a person looking at the
picture. So:

  * the database is copied first and the copy's integrity checked before any delete
  * every live book's child rows are counted before and after, and must be IDENTICAL
  * a book is only "gone" if its file is absent from the library. A book whose file is
    temporarily unreachable -- an unmounted drive, a renamed folder -- would look
    identical, so the count of dead rows is printed and a run that would delete more
    than --max-dead (default 25) refuses rather than proceeding.

That last guard is the one that matters. The failure this must never have is a library
path that resolves to nothing, every book looking dead at once, and the reading history
going with it.
"""
import argparse
import os
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reader import config  # noqa: E402

# Every table that keys on a book. Kept here rather than discovered, so a new table
# added to the schema without being added here shows up as rows this never cleans,
# which is the safe direction to be wrong in.
CHILD = ("positions", "furthest", "bookmarks", "history",
         "cover_quality", "cover_verdict", "cover_info", "cleared")

# A row whose book_id is empty is not about a book at all, so no list of live book
# ids can vouch for it. `cleared` writes '' to mean "everything this reader had",
# and that watermark has to outlive any book leaving the library: pruned, it would
# silently undo every clear of the lot and let the other device push its copies
# back. No other table here ever writes an empty book_id, so this costs them
# nothing and there is no per-table exception to remember.
NOT_A_BOOK = "book_id <> ''"


def live_ids(con, library):
    """Book ids whose file is still on disk."""
    return {r[0] for r in con.execute("SELECT id, rel_path FROM books")
            if os.path.isfile(os.path.join(library, r[1]))}


def live_counts(con, live):
    """Child rows belonging to books that still exist. Must not move."""
    marks = ",".join("?" * len(live)) or "NULL"
    return {t: con.execute("SELECT COUNT(*) FROM %s WHERE book_id IN (%s)"
                           % (t, marks), tuple(live)).fetchone()[0]
            for t in CHILD}


def survey(con, library, covers_dir, thumbs_dir):
    """-> (live ids, dead book rows, {table: n}, [cover file], [thumb file])"""
    live = live_ids(con, library)
    dead = [(r[0], r[1]) for r in con.execute("SELECT id, rel_path FROM books")
            if r[0] not in live]
    marks = ",".join("?" * len(live)) or "NULL"
    child = {}
    for t in CHILD:
        n = con.execute("SELECT COUNT(*) FROM %s WHERE book_id NOT IN (%s) AND %s"
                        % (t, marks, NOT_A_BOOK), tuple(live)).fetchone()[0]
        if n:
            child[t] = n
    cov = [f for f in sorted(os.listdir(covers_dir))
           if f.rsplit(".", 1)[0] not in live] if os.path.isdir(covers_dir) else []
    th = [f for f in sorted(os.listdir(thumbs_dir))
          if f.rsplit(".", 1)[0] not in live] if os.path.isdir(thumbs_dir) else []
    return live, dead, child, cov, th


def prune(con, live):
    """Delete orphan child rows then orphan books. Caller handles the backup."""
    marks = ",".join("?" * len(live)) or "NULL"
    for t in CHILD:
        con.execute("DELETE FROM %s WHERE book_id NOT IN (%s) AND %s"
                    % (t, marks, NOT_A_BOOK), tuple(live))
    con.execute("DELETE FROM books WHERE id NOT IN (%s)" % marks, tuple(live))
    con.commit()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="actually remove")
    ap.add_argument("--max-dead", type=int, default=25,
                    help="refuse if more books look dead than this (default 25)")
    a = ap.parse_args(argv)

    cfg, _ = config.load()
    p = config.paths()
    lib, covers = cfg["library"], p["covers"]
    thumbs = os.path.join(p["state"], "thumbs")

    if not os.path.isdir(lib):
        print("library does not exist: %s" % lib)
        print("refusing: every book would look dead")
        return 2

    con = sqlite3.connect(p["db"])
    live, dead, child, cov, th = survey(con, lib, covers, thumbs)
    total = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    print("book rows        : %d   live %d   dead %d" % (total, len(live), len(dead)))
    for _i, rel in dead:
        print("    %s" % rel[:72])
    print("orphan child rows: %s" % (child or "none"))
    sz = sum(os.path.getsize(os.path.join(covers, f)) for f in cov)
    print("orphan overrides : %d (%.2f MB)" % (len(cov), sz / 1e6))
    for f in cov:
        print("    %s" % f)
    print("orphan thumbnails: %d" % len(th))

    if not (dead or child or cov or th):
        print("\nnothing to clean")
        return 0
    if len(dead) > a.max_dead:
        print("\nREFUSING: %d books look dead, over the --max-dead limit of %d."
              % (len(dead), a.max_dead))
        print("That is the shape of an unreachable library, not a retirement.")
        return 1
    if not a.write:
        print("\nreport only. pass --write to remove.")
        return 0

    before = live_counts(con, live)
    os.makedirs(p["backups"], exist_ok=True)
    bak = os.path.join(p["backups"],
                       "reader-%s.db" % time.strftime("%Y%m%d-%H%M%S"))
    con.close()
    shutil.copy2(p["db"], bak)
    chk = sqlite3.connect(bak).execute("PRAGMA integrity_check").fetchone()[0]
    print("\nbackup: %s  integrity %s" % (bak, chk))
    if chk != "ok":
        print("refusing: the backup is not sound")
        return 1

    con = sqlite3.connect(p["db"])
    prune(con, live)
    for f in cov:
        os.remove(os.path.join(covers, f))
    for f in th:
        os.remove(os.path.join(thumbs, f))

    after = live_counts(con, live)
    print("book rows now    : %d"
          % con.execute("SELECT COUNT(*) FROM books").fetchone()[0])
    if after != before:
        print("live rows CHANGED %s -> %s" % (before, after))
        print("restore from %s" % bak)
        return 1
    print("live child rows unchanged: %s" % after)
    return 0


if __name__ == "__main__":
    sys.exit(main())
