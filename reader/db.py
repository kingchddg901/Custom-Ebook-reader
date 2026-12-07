"""SQLite state: book identity, reading positions, bookmarks, settings, history.

SQLite rather than JSON files because writes land on every page turn, possibly from two
devices at once, and read-modify-write on a JSON blob is a corruption waiting to happen.
sqlite3 is in the standard library, so this costs no dependency.
"""
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid

SCHEMA = 3

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS books (
    id            TEXT PRIMARY KEY,
    rel_path      TEXT UNIQUE NOT NULL,
    dc_identifier TEXT DEFAULT '',
    file_hash     TEXT DEFAULT '',
    file_bytes    INTEGER DEFAULT 0,
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS books_ident ON books(dc_identifier);
CREATE INDEX IF NOT EXISTS books_hash  ON books(file_hash);

CREATE TABLE IF NOT EXISTS devices (
    id         TEXT PRIMARY KEY,
    name       TEXT DEFAULT '',
    user_agent TEXT DEFAULT '',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL
);

-- Who is reading, as against what they are reading on. A device is a cookie jar and
-- there are hundreds of them: a new one every time you reach the server on a different
-- address, in a private window, or after clearing the browser. A reader is a person,
-- chosen by name, and that is what a reading position actually belongs to.
--
-- Names, no passwords. The passcode at the door answers "may this device be here at
-- all"; inside the house there is nothing worth a second gate, and a second gate on
-- the shelf would be a lock whose key is written on the database next to it.
CREATE TABLE IF NOT EXISTS readers (
    id      TEXT PRIMARY KEY,
    name    TEXT NOT NULL,
    created TEXT NOT NULL
);

-- One row per (book, reader, device): where YOU are on THIS device.
--
-- Both keys, not one. Reader alone would make a page turn on the phone and a save from
-- the sleeping desk the same row, and last-write-wins then quietly discards whichever
-- landed second. Keeping the device in the key means the phone's place and the desk's
-- place are different rows that cannot collide -- which is also what makes sync a push
-- of my own rows and a pull of everyone else's, with no merge rule that could pick
-- wrong.
CREATE TABLE IF NOT EXISTS positions (
    book_id     TEXT NOT NULL,
    reader_id   TEXT NOT NULL,
    device_id   TEXT NOT NULL,
    spine_index INTEGER NOT NULL,
    char_offset INTEGER NOT NULL,
    doc_hash    TEXT DEFAULT '',
    percent     REAL DEFAULT 0,
    updated     TEXT NOT NULL,
    PRIMARY KEY (book_id, reader_id, device_id)
);

-- One row per (book, reader): the furthest THIS reader reached on any device. Drives
-- the handoff prompt, so finishing a chapter on the phone is not discarded by the desk
-- saving an older place afterwards. Per reader, never per book: one person's progress
-- is not a fact about the book, and two people reading the same novel must not be able
-- to hand each other spoilers.
CREATE TABLE IF NOT EXISTS furthest (
    book_id     TEXT NOT NULL,
    reader_id   TEXT NOT NULL,
    device_id   TEXT NOT NULL,
    spine_index INTEGER NOT NULL,
    char_offset INTEGER NOT NULL,
    doc_hash    TEXT DEFAULT '',
    percent     REAL DEFAULT 0,
    updated     TEXT NOT NULL,
    PRIMARY KEY (book_id, reader_id)
);

-- Shared across a reader's devices, unlike positions, and private to them. Snippet is
-- what makes a bookmark list useful a month later; "Chapter 14, 38%" is not.
CREATE TABLE IF NOT EXISTS bookmarks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id     TEXT NOT NULL,
    reader_id   TEXT NOT NULL DEFAULT '',
    spine_index INTEGER NOT NULL,
    char_offset INTEGER NOT NULL,
    doc_hash    TEXT DEFAULT '',
    snippet     TEXT DEFAULT '',
    note        TEXT DEFAULT '',
    created     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bookmarks_book ON bookmarks(book_id);
CREATE INDEX IF NOT EXISTS bookmarks_reader ON bookmarks(reader_id, book_id);

-- Per reader AND per device: type size is a property of the screen you are looking at
-- as much as of the person looking, so the phone keeps 16px while the desk keeps 19px,
-- and two people sharing one screen do not fight over the font.
CREATE TABLE IF NOT EXISTS settings (
    reader_id TEXT NOT NULL DEFAULT '',
    device_id TEXT NOT NULL,
    key       TEXT NOT NULL,
    value     TEXT,
    PRIMARY KEY (reader_id, device_id, key)
);

-- When a reader last cleared their places, so that a clear can travel.
--
-- Deleting a row does not travel: a client that still holds its own copy pushes
-- it back at the next sync, and the desk fills up again with books it never
-- read. Measured, with the clear pressed on the desktop: 39 positions went, the
-- phone returned the 6 belonging to its own device, and the phone's own row was
-- never cleared at all. A missing row and a row the other side has not seen yet
-- look exactly alike, so the deletion has to be recorded rather than inferred.
--
-- One row per book, and book_id '' for "everything this reader has". A position
-- is admissible only if its `updated` is after every clear that covers it, so a
-- place read AFTER the clear still arrives -- which is the whole point of a
-- watermark rather than a block.
CREATE TABLE IF NOT EXISTS cleared (
    reader_id  TEXT NOT NULL,
    book_id    TEXT NOT NULL DEFAULT '',
    cleared_at TEXT NOT NULL,
    PRIMARY KEY (reader_id, book_id)
);

CREATE TABLE IF NOT EXISTS history (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id   TEXT NOT NULL,
    device_id TEXT NOT NULL,
    opened    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history_book ON history(book_id, opened);

-- How plain a cover looks, measured offline by tools/assess_covers.py (which may use
-- Pillow; the server may not). A cache: safe to delete, re-measured per file_hash.
CREATE TABLE IF NOT EXISTS cover_quality (
    book_id   TEXT PRIMARY KEY,
    file_hash TEXT NOT NULL,
    w         INTEGER DEFAULT 0,
    h         INTEGER DEFAULT 0,
    top1      REAL DEFAULT 0,      -- share of the commonest colour
    top5      REAL DEFAULT 0,      -- share of the five commonest; high = flat artwork
    edge      REAL DEFAULT 0,
    checked   TEXT NOT NULL
);

-- YOUR verdict on a cover, which beats any measurement. "bad" makes the shelf draw a
-- tile and puts the book in the needs-art queue even though it has a large cover.
-- No score is ever applied on its own: the metric only decides what to SHOW you.
CREATE TABLE IF NOT EXISTS cover_verdict (
    book_id TEXT PRIMARY KEY,
    verdict TEXT NOT NULL,         -- 'bad' | 'ok'
    decided TEXT NOT NULL
);

-- Cache only. Populated on first cover request so startup never opens 706 zips;
-- safe to delete, and keyed on file_hash so a re-converted book re-measures.
CREATE TABLE IF NOT EXISTS cover_info (
    book_id   TEXT PRIMARY KEY,
    file_hash TEXT NOT NULL,
    zip_name  TEXT DEFAULT '',
    w         INTEGER DEFAULT 0,
    h         INTEGER DEFAULT 0,
    fmt       TEXT DEFAULT '',
    how       TEXT DEFAULT '',
    checked   TEXT NOT NULL
);
"""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


FIRST_READER = "Reader 1"       # placeholder, renameable; never a guessed real name

# Tables that gained a reader_id when readers arrived. Named once, and the migration
# reads the column list off the file rather than trusting this, so a table added to
# the list without the DDL to match is caught rather than half-applied.
READER_TABLES = ("positions", "furthest", "bookmarks", "settings")
ASIDE = "_pre_readers"


def _statements(ddl=None):
    """DDL as individual statements, for use inside a transaction.

    executescript() cannot be used there: it commits any pending transaction first,
    which would silently end the one wrapping the migration and leave a half-moved
    database that looks finished.

    So this splits on the semicolons that END STATEMENTS, which means knowing which
    ones are prose. A plain `split(";")` was tried first and cut a comment in half --
    the comments here are load-bearing, and a rule forbidding a semicolon inside one
    would be a trap waiting for the next person to write a sentence. The scan tracks
    comments and quoted strings instead; the CREATE check below is then a real test of
    the split rather than of the writing, since a mis-cut leaves a chunk of pure prose.
    """
    text = ddl or DDL
    out, start, i, n = [], 0, 0, len(text)
    while i < n:
        if text[i] == "'":
            i = text.find("'", i + 1)
            if i < 0:
                raise ValueError("unterminated string literal in DDL")
        elif text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text[i] == ";":
            out.append(text[start:i])
            start = i + 1
        i += 1
    if text[start:].strip():
        raise ValueError("DDL does not end in a semicolon: " + text[start:].strip()[:60])
    for s in out:
        if "CREATE " not in s.upper():
            raise ValueError("DDL did not split into statements: " + s.strip()[:60])
    return out


def _run_ddl(c):
    for s in _statements():
        c.execute(s)


def _ddl_for(name):
    """One table's CREATE, taken from DDL rather than written out a second time.

    The migration needs `readers` and `meta` to exist before it can do anything, and it
    runs before the DDL pass. Selecting the statement keeps a single definition: a copy
    here would be a replica to reconcile every time a column is added.
    """
    for s in _statements():
        if f"IF NOT EXISTS {name} " in s or f"IF NOT EXISTS {name}(" in s:
            return s
    raise ValueError("no CREATE TABLE in DDL for " + name)


def _declared_indexes(table):
    """The indexes DDL declares over `table`.

    The migration checks against this rather than against the indexes the old file
    happened to carry. An index travels with its table under RENAME, so CREATE INDEX IF
    NOT EXISTS finds the name taken and skips it -- and that happens to a NEW index
    whose name collides just as readily as to an old one, which a before-and-after
    comparison could not see.
    """
    out = set()
    for s in _statements():
        m = re.search(r"CREATE INDEX IF NOT EXISTS (\w+) ON (\w+)", s)
        if m and m.group(2) == table:
            out.add(m.group(1))
    return out


def _exists(c, table):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                     (table,)).fetchone() is not None


def _cols(c, table):
    return [r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()]


def _indexes(c, table):
    return {r[1] for r in c.execute(f"PRAGMA index_list({table})").fetchall()
            if not r[1].startswith("sqlite_")}


def migrate(c):
    """Bring an existing file up to SCHEMA. Returns lines describing what moved.

    Driven by the columns actually on disk, never by the stored schema number: the
    number is a claim about the file and the columns are the file, and a migration
    interrupted between the two would leave them disagreeing with no way to tell which
    was right. Every step is a no-op on a database already in the new shape.

    The new tables are created by running DDL again rather than by CREATE statements
    written out here, so there is one definition of each table and nothing to keep in
    step. That ordering has one trap: an index travels with its table under RENAME, so
    `CREATE INDEX IF NOT EXISTS` finds the name taken and silently skips it, leaving the
    rebuilt table unindexed. Hence the final DDL pass AFTER the old tables are dropped,
    and the assertion that the indexes came back.
    """
    need = [t for t in READER_TABLES
            if _exists(c, t) and "reader_id" not in _cols(c, t)]
    if not need:
        return []
    c.execute("BEGIN IMMEDIATE")
    try:
        for t in ("meta", "readers"):
            c.execute(_ddl_for(t))
        done = _move_to_readers(c, need)
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    return done


def _move_to_readers(c, need):
    done = []

    row = c.execute("SELECT id FROM readers ORDER BY created, id LIMIT 1").fetchone()
    if row is None:
        rid = uuid.uuid4().hex[:16]
        c.execute("INSERT INTO readers(id,name,created) VALUES(?,?,?)",
                  (rid, FIRST_READER, now()))
        done.append(f"created the first reader, {FIRST_READER!r}")
    else:
        rid = row[0]

    counts = {}
    for t in need:
        counts[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        c.execute(f"ALTER TABLE {t} RENAME TO {t}{ASIDE}")
    _run_ddl(c)                                # the new shape, with reader_id
    for t in need:
        shared = [x for x in _cols(c, t) if x in _cols(c, t + ASIDE)]
        cols = ",".join(shared)
        c.execute(f"INSERT INTO {t}({cols},reader_id) SELECT {cols},? FROM {t}{ASIDE}",
                  (rid,))
        moved = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        if moved != counts[t]:
            # Before the drop, while the rows are still there to be rescued.
            raise sqlite3.IntegrityError(
                f"{t}: {counts[t]} rows went in and {moved} came out; left {t}{ASIDE} "
                "in place and changed nothing else")
        done.append(f"{t}: {moved} rows now belong to a reader")
    for t in need:
        c.execute(f"DROP TABLE {t}{ASIDE}")
    _run_ddl(c)                                # the indexes the rename had shadowed
    for t in need:
        missing = _declared_indexes(t) - _indexes(c, t)
        if missing:
            raise sqlite3.IntegrityError(f"{t} lost indexes in the rebuild: {missing}")
    c.execute("INSERT INTO meta(key,value) VALUES('schema',?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(SCHEMA),))
    return done


# ---- readers ---------------------------------------------------------------


def readers(db):
    return [{"id": r["id"], "name": r["name"], "created": r["created"]}
            for r in db.q("SELECT * FROM readers ORDER BY created, id")]


def add_reader(db, name):
    rid = uuid.uuid4().hex[:16]
    db.run("INSERT INTO readers(id,name,created) VALUES(?,?,?)",
           (rid, (name or "").strip()[:40] or FIRST_READER, now()))
    return rid


def ensure_reader(db):
    """The id of the sole reader, minting one if the file has none.

    A database always has at least one reader, so no request ever has to cope with
    there being nobody to be. Returns None when there is more than one, because then
    the answer is not ours to guess -- it is a question for the picker.
    """
    rows = db.q("SELECT id FROM readers ORDER BY created, id")
    if not rows:
        return add_reader(db, FIRST_READER)
    return rows[0]["id"] if len(rows) == 1 else None


def reader_name(db, reader_id):
    r = db.one("SELECT name FROM readers WHERE id=?", (reader_id,))
    return (r["name"] if r else "") or ""


def forget_reading(db, reader_id, book_id=None):
    """Drop a reader's saved places -- one book's, or every one of them.

    Positions AND furthest together. Dropping positions alone would look like it had
    worked and then put the books back: the continue row falls back to the furthest
    mark when a device has no position of its own, so a half-clear is a clear that
    undoes itself on the next load.
    """
    where, args = "reader_id=?", [reader_id]
    if book_id:
        where += " AND book_id=?"
        args.append(book_id)
    n = db.run(f"DELETE FROM positions WHERE {where}", tuple(args)).rowcount
    db.run(f"DELETE FROM furthest WHERE {where}", tuple(args))
    note_cleared(db, reader_id, book_id)
    return n


def note_cleared(db, reader_id, book_id=None, when=None):
    """Write the watermark that lets this clear reach the other devices.

    Deleting alone does not stick: the phone keeps its own copy of its own rows
    and pushes them back at the next sync, so the row returns and the clear looks
    like it half-worked. Only ever moves forward, so a stale copy of an old clear
    arriving late cannot undo a newer one.
    """
    db.run("INSERT INTO cleared(reader_id,book_id,cleared_at) VALUES(?,?,?) "
           "ON CONFLICT(reader_id,book_id) DO UPDATE SET cleared_at=excluded.cleared_at "
           "WHERE excluded.cleared_at>cleared.cleared_at",
           (reader_id, book_id or "", when or now()))


def clears_for(db, reader_id):
    """{book_id: when}, with '' for the clears that covered every book."""
    return {r["book_id"]: r["cleared_at"]
            for r in db.q("SELECT * FROM cleared WHERE reader_id=?", (reader_id,))}


def barred(clears, book_id, updated):
    """Is this place older than a clear that covers it, and so already forgotten?

    `<=` and not `<`: a row saved in the same second as the clear is the row the
    clear was for. The cost of the boundary falling this way is re-reading one
    page; the cost of the other way is the clear not sticking, which is the whole
    defect.
    """
    at = max(clears.get("", ""), clears.get(book_id, ""))
    return bool(at) and bool(updated) and updated <= at


def apply_clears(db, reader_id, rows):
    """Make clears from another device true here as well.

    Each one deletes what it covers and is then kept, so that this device can
    pass it on in turn -- and so that a row arriving later from a device that has
    not heard yet is barred rather than welcomed back.
    """
    gone = 0
    for r in rows or []:
        when = str(r.get("at", ""))
        if not when:
            continue
        book = str(r.get("book", "")) or None
        note_cleared(db, reader_id, book, when)
        where, args = "reader_id=? AND updated<=?", [reader_id, when]
        if book:
            where += " AND book_id=?"
            args.append(book)
        gone += db.run(f"DELETE FROM positions WHERE {where}", tuple(args)).rowcount
        db.run(f"DELETE FROM furthest WHERE {where}", tuple(args))
    return gone


class Db:
    """Thread-local connections; one SQLite file, WAL so readers never block the writer."""

    def __init__(self, path):
        self.path = path
        self._tl = threading.local()
        # Every connection handed out, so close() can actually release the file. Windows
        # keeps an open SQLite file locked, which otherwise leaks handles in tests and
        # blocks the daily backup from replacing anything.
        self._all = []
        self._all_lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        c = self.conn()
        # Before the DDL pass, not after: on a database written before readers existed,
        # `bookmarks` has no reader_id yet, so CREATE INDEX over that column is an
        # error rather than a no-op and the whole open fails. What the file holds
        # decides whether anything happens here, never the schema number beside it.
        self.migrated = migrate(c)
        c.executescript(DDL)
        # Written every time, not only when absent. The DDL above is idempotent and
        # migrate() decides by the columns on disk, so this number is a record rather
        # than a trigger -- and a record that is only ever written once stops being
        # true at the first release that adds a table, which version 3 does.
        c.execute("INSERT INTO meta(key,value) VALUES('schema',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(SCHEMA),))
        # Here, not on the first request that happens to want one. Minting it lazily
        # made "a database always has at least one reader" a claim rather than a fact:
        # whichever route asked first created it, so a POST that added a second reader
        # before anything had read the list made that the ONLY reader -- and the next
        # browser then adopted a stranger's name because there was exactly one.
        ensure_reader(self)
        c.commit()

    def conn(self):
        c = getattr(self._tl, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._tl.c = c
            with self._all_lock:
                self._all.append(c)
        return c

    def close(self):
        with self._all_lock:
            conns, self._all = self._all, []
        for c in conns:
            try:
                c.close()
            except sqlite3.Error:
                pass
        self._tl = threading.local()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def q(self, sql, args=()):
        return self.conn().execute(sql, args).fetchall()

    def one(self, sql, args=()):
        return self.conn().execute(sql, args).fetchone()

    def run(self, sql, args=()):
        return self.conn().execute(sql, args)

    # ---- book identity ------------------------------------------------------

    def identify(self, rel_path, dc_identifier, file_hash, file_bytes):
        """A stable id for a book, surviving renames and re-conversions.

        Path first; then the book's own dc:identifier; then the file fingerprint. A
        re-match updates the stored path and is reported, because silently re-pointing an
        id is how reading positions end up attached to the wrong book.
        """
        t = now()
        row = self.one("SELECT * FROM books WHERE rel_path=?", (rel_path,))
        if row:
            self.run("UPDATE books SET last_seen=?, dc_identifier=?, file_hash=?,"
                     " file_bytes=? WHERE id=?",
                     (t, dc_identifier, file_hash, file_bytes, row["id"]))
            return row["id"], None
        for field, val in (("dc_identifier", dc_identifier), ("file_hash", file_hash)):
            if not val:
                continue
            row = self.one(f"SELECT * FROM books WHERE {field}=? AND rel_path!=?",
                           (val, rel_path))
            if row:
                self.run("UPDATE books SET rel_path=?, last_seen=?, file_hash=?,"
                         " file_bytes=? WHERE id=?",
                         (rel_path, t, file_hash, file_bytes, row["id"]))
                return row["id"], f"rematched by {field}: {row['rel_path']} -> {rel_path}"
        bid = uuid.uuid4().hex[:16]
        self.run("INSERT INTO books(id,rel_path,dc_identifier,file_hash,file_bytes,"
                 "first_seen,last_seen) VALUES(?,?,?,?,?,?,?)",
                 (bid, rel_path, dc_identifier, file_hash, file_bytes, t, t))
        return bid, None

    # ---- devices -----------------------------------------------------------

    def touch_device(self, device_id, user_agent="", name=""):
        t = now()
        if self.one("SELECT 1 FROM devices WHERE id=?", (device_id,)):
            self.run("UPDATE devices SET last_seen=?, user_agent=? WHERE id=?",
                     (t, user_agent, device_id))
        else:
            self.run("INSERT INTO devices(id,name,user_agent,first_seen,last_seen)"
                     " VALUES(?,?,?,?,?)", (device_id, name, user_agent, t, t))

    def device_name(self, device_id):
        r = self.one("SELECT name FROM devices WHERE id=?", (device_id,))
        return (r["name"] if r else "") or "this device"


DONE_AT = 98.0      # percent at which a book stops counting as "in progress"


def recent_reading(db, device_id, reader_id, limit=12, done_at=DONE_AT):
    """Books THIS READER is part-way through, most recently read first.

    Ordered by their latest save from ANY of their devices, so a book started at the
    desk turns up on the phone -- that is the whole point of the row. The percent shown
    is this device's if it has one, and the furthest they reached otherwise.

    Every query is scoped to the reader, and the first one is NOT redundant even
    though the two below it would drop a foreign book anyway (no `mine`, no `far`, so
    `continue`). It carries the ORDER and the `updated` each row reports: unscoped,
    MAX(updated) is the latest save by ANYBODY, so this reader's row would be sorted
    by, and would show, a time at which they were not reading. The `continue` branch is
    what makes a foreign book invisible, so that branch is tested in its own right --
    deleting this scope would transfer the whole invariant onto it.

    "Finished" is decided on that same effective percent, never on `furthest` alone.
    Deciding it on `furthest` would hide a re-read: the furthest mark stays at the end
    of the book for ever, so opening it again at chapter one would file it as finished
    and the row would quietly refuse to show the book you are actually reading.
    """
    rows = db.q("SELECT book_id, MAX(updated) AS updated FROM positions "
                "WHERE reader_id=? GROUP BY book_id ORDER BY updated DESC",
                (reader_id,))
    if not rows:
        return []
    mine = {r["book_id"]: r for r in db.q(
        "SELECT book_id, percent FROM positions WHERE device_id=? AND reader_id=?",
        (device_id, reader_id))}
    far = {r["book_id"]: r for r in db.q(
        "SELECT book_id, percent, device_id FROM furthest WHERE reader_id=?",
        (reader_id,))}
    # The RAW name, not db.device_name(), whose empty-name fallback is "this device" --
    # true only from that device's own point of view. Said on the phone about the desk
    # it reads as a plain lie, so an unnamed device returns "" and the interface decides
    # what to call someone else's.
    names = {r["id"]: (r["name"] or "") for r in db.q("SELECT id, name FROM devices")}
    out = []
    for r in rows:
        bid = r["book_id"]
        m, f = mine.get(bid), far.get(bid)
        if m is not None:
            pct, here = float(m["percent"] or 0), True
        elif f is not None:
            pct, here = float(f["percent"] or 0), False
        else:
            continue
        if pct >= done_at:
            continue
        out.append({
            "id": bid,
            "percent": pct,
            "updated": r["updated"],
            "on_this_device": here,
            "device": "" if here or f is None else names.get(f["device_id"], ""),
        })
        if len(out) >= limit:
            break
    return out


def prune_devices(db, older_than_days=1):
    """Forget devices that left no trace.

    Every request without a cookie mints a device id, so scripts, probes and link
    previews accumulate rows. A device that has never saved a position, a setting or a
    bookmark is not a device you read on, and the handoff prompt names devices by name --
    "a phone you have never heard of reached 64%" is worse than useless.
    """
    cur = db.run(
        "DELETE FROM devices WHERE id NOT IN (SELECT device_id FROM positions) "
        "AND id NOT IN (SELECT device_id FROM furthest) "
        "AND id NOT IN (SELECT device_id FROM settings) "
        "AND id NOT IN (SELECT device_id FROM history) "
        "AND (name IS NULL OR name='') "
        "AND julianday('now') - julianday(first_seen) > ?", (older_than_days,))
    return cur.rowcount


def backup(db_path, backups_dir, keep=7):
    """One copy a day, seven kept. The only irreplaceable data in the system."""
    if not os.path.isfile(db_path):
        return None
    os.makedirs(backups_dir, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d")
    dest = os.path.join(backups_dir, f"reader-{stamp}.db")
    if os.path.exists(dest):
        return None
    src = sqlite3.connect(db_path)
    try:
        out = sqlite3.connect(dest)
        with out:
            src.backup(out)        # consistent even with WAL mid-write
        out.close()
    finally:
        src.close()
    old = sorted(f for f in os.listdir(backups_dir)
                 if f.startswith("reader-") and f.endswith(".db"))
    for f in old[:-keep]:
        try:
            os.remove(os.path.join(backups_dir, f))
        except OSError:
            pass
    return dest
