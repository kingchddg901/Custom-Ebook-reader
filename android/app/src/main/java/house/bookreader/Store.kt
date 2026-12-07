package house.bookreader

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID

/**
 * Where your place in a book is kept on this phone.
 *
 * THE COLUMN NAMES ARE THE DESKTOP'S, deliberately -- readers, positions, furthest,
 * bookmarks and settings are spelled exactly as reader/db.py spells them. Sync is
 * then a reconcile of like with like rather than a translation layer, and a
 * translation layer is the thing that would quietly drop a field.
 *
 * `device_id` is kept even though this app is one device, and `reader_id` sits
 * beside it. Those two columns are what make sync safe without a merge rule: the
 * phone's row and the desk's row are different rows by construction, so a page turn
 * here and a page turn there cannot contend, and neither side ever has to decide
 * which of two places is the real one.
 */
class Store(ctx: Context) : SQLiteOpenHelper(ctx, "reader.db", null, VERSION) {

    companion object {
        const val VERSION = 3
        const val FIRST_READER = "Reader 1"
        private const val ASIDE = "_pre_readers"
        private val READER_TABLES = arrayOf("positions", "furthest", "bookmarks", "settings")

        /** 98% in, the desktop's DONE_AT: past this a book stops being in progress. */
        private const val DONE_AT = 98.0
    }

    override fun onCreate(db: SQLiteDatabase) {
        create(db)
        seedReader(db)
    }

    /**
     * `meta` and `readers` alone. The upgrade needs them standing before it can ask
     * who the old rows belong to, and both are new in version 2, so on no path is
     * there an older table of either name to collide with.
     *
     * The rest of the DDL cannot come that early. `positions` and its siblings are
     * still present in their version 1 shape at that point, and
     * `CREATE TABLE IF NOT EXISTS` would quietly leave them exactly as they are.
     */
    private fun createReaderTables(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS meta (
                 key TEXT PRIMARY KEY, value TEXT)"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS readers (
                 id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT NOT NULL)"""
        )
    }

    private fun create(db: SQLiteDatabase) {
        createReaderTables(db)
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS positions (
                 book_id TEXT NOT NULL, reader_id TEXT NOT NULL, device_id TEXT NOT NULL,
                 spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
                 doc_hash TEXT DEFAULT '', percent REAL DEFAULT 0,
                 updated TEXT NOT NULL, PRIMARY KEY (book_id, reader_id, device_id))"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS furthest (
                 book_id TEXT NOT NULL, reader_id TEXT NOT NULL, device_id TEXT NOT NULL,
                 spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
                 doc_hash TEXT DEFAULT '', percent REAL DEFAULT 0,
                 updated TEXT NOT NULL, PRIMARY KEY (book_id, reader_id))"""
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS bookmarks (
                 id INTEGER PRIMARY KEY AUTOINCREMENT, book_id TEXT NOT NULL,
                 reader_id TEXT NOT NULL DEFAULT '',
                 spine_index INTEGER NOT NULL, char_offset INTEGER NOT NULL,
                 doc_hash TEXT DEFAULT '', snippet TEXT DEFAULT '',
                 note TEXT DEFAULT '', created TEXT NOT NULL)"""
        )
        db.execSQL("CREATE INDEX IF NOT EXISTS bookmarks_book ON bookmarks(book_id)")
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS bookmarks_reader ON bookmarks(reader_id, book_id)"
        )
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS settings (
                 reader_id TEXT NOT NULL DEFAULT '', device_id TEXT NOT NULL,
                 key TEXT NOT NULL, value TEXT,
                 PRIMARY KEY (reader_id, device_id, key))"""
        )
        // When a reader last cleared, so the clear can travel. Deleting a row does
        // not: this device keeps its own copies and pushes them back at the next
        // sync, so the desk filled up again with six books it had never read. One
        // row per book, and book_id '' for every book of that reader's.
        db.execSQL(
            """CREATE TABLE IF NOT EXISTS cleared (
                 reader_id TEXT NOT NULL, book_id TEXT NOT NULL DEFAULT '',
                 cleared_at TEXT NOT NULL, PRIMARY KEY (reader_id, book_id))"""
        )
    }

    /**
     * Bring a database written before readers forward, keeping every row.
     *
     * SQLiteOpenHelper already has a transaction open around this, so an interrupted
     * upgrade rolls back whole rather than stranding the rows in a renamed table --
     * which would be indistinguishable from the phone having forgotten everything.
     *
     * The old indexes are dropped BY NAME before the new tables are made. An index
     * travels with its table under RENAME, so `CREATE INDEX IF NOT EXISTS` would find
     * the name taken and skip it, and the rebuilt table would come out unindexed with
     * nothing to say so.
     */
    override fun onUpgrade(db: SQLiteDatabase, old: Int, new: Int) {
        // First, and before any path below here can reach a reader. Asking who the
        // old rows belonged to before this crashed on a real phone with "no such
        // table: readers", and crashed on every launch, because sync opens the
        // database as soon as the app does. The rows came through only because
        // SQLiteOpenHelper holds a transaction around this method.
        createReaderTables(db)
        if (old >= 2) {
            // Version 3 only adds `cleared`. Every statement in create() is
            // IF NOT EXISTS, so the tables that are already the right shape are
            // left exactly as they are and the new one appears.
            create(db)
            return
        }
        val present = READER_TABLES.filter { hasTable(db, it) && !hasReader(db, it) }
        if (present.isEmpty()) {
            create(db); seedReader(db); return
        }
        val rid = soleReaderId(db) ?: mintReader(db, FIRST_READER)
        val counts = present.associateWith { count(db, it) }
        db.execSQL("DROP INDEX IF EXISTS bookmarks_book")
        db.execSQL("DROP INDEX IF EXISTS bookmarks_reader")
        present.forEach { db.execSQL("ALTER TABLE $it RENAME TO $it$ASIDE") }
        create(db)
        for (t in present) {
            val shared = columns(db, t).filter { it in columns(db, t + ASIDE) }
            val cols = shared.joinToString(",")
            db.execSQL(
                "INSERT INTO $t($cols,reader_id) SELECT $cols,'$rid' FROM $t$ASIDE"
            )
            val moved = count(db, t)
            // Before the drop, while the rows are still there to be rescued. Throwing
            // rolls the helper's transaction back and the phone keeps its old shape.
            check(moved == counts[t]) { "$t: ${counts[t]} rows in, $moved out" }
        }
        present.forEach { db.execSQL("DROP TABLE $it$ASIDE") }
        seedReader(db)
    }

    private fun hasTable(db: SQLiteDatabase, name: String): Boolean =
        db.rawQuery(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", arrayOf(name)
        ).use { it.moveToFirst() }

    private fun hasReader(db: SQLiteDatabase, table: String) =
        "reader_id" in columns(db, table)

    private fun columns(db: SQLiteDatabase, table: String): List<String> =
        db.rawQuery("PRAGMA table_info($table)", null).use { c ->
            val out = ArrayList<String>()
            while (c.moveToNext()) out.add(c.getString(1))
            out
        }

    private fun count(db: SQLiteDatabase, table: String): Int =
        db.rawQuery("SELECT COUNT(*) FROM $table", null).use {
            if (it.moveToFirst()) it.getInt(0) else 0
        }

    // ---- readers ---------------------------------------------------------------

    private fun mintReader(db: SQLiteDatabase, name: String): String {
        // Sixteen hex characters, which is what reader/db.py's add_reader mints, so an
        // id made here and an id made there are the same kind of thing.
        val id = UUID.randomUUID().toString().replace("-", "").substring(0, 16)
        db.execSQL(
            "INSERT INTO readers(id,name,created) VALUES(?,?,?)",
            arrayOf(id, name, stamp())
        )
        return id
    }

    private fun soleReaderId(db: SQLiteDatabase): String? =
        db.rawQuery("SELECT id FROM readers ORDER BY created, id", null).use { c ->
            if (c.count == 1 && c.moveToFirst()) c.getString(0) else null
        }

    /** A database always has somebody to be, from the moment it is opened. */
    private fun seedReader(db: SQLiteDatabase) {
        val any = db.rawQuery("SELECT id FROM readers LIMIT 1", null)
            .use { it.moveToFirst() }
        if (!any) {
            val id = mintReader(db, FIRST_READER)
            db.execSQL("INSERT OR REPLACE INTO meta VALUES('reader',?)", arrayOf(id))
        }
    }

    fun currentReader(): String {
        val db = writableDatabase
        val want = db.rawQuery("SELECT value FROM meta WHERE key='reader'", null)
            .use { if (it.moveToFirst()) it.getString(0) else null }
        if (want != null && db.rawQuery(
                "SELECT 1 FROM readers WHERE id=?", arrayOf(want)
            ).use { it.moveToFirst() }
        ) return want
        // No choice recorded, or one pointing at somebody who has gone. The lone
        // reader is adopted; with several there is no answer to guess at, so the
        // oldest stands in until the picker says otherwise -- unlike the desktop,
        // which can ask before anything is saved. Here a page turn may arrive while
        // the phone is in a pocket, and dropping it would be the worse answer.
        val id = soleReaderId(db) ?: db.rawQuery(
            "SELECT id FROM readers ORDER BY created, id LIMIT 1", null
        ).use { if (it.moveToFirst()) it.getString(0) else mintReader(db, FIRST_READER) }
        db.execSQL("INSERT OR REPLACE INTO meta VALUES('reader',?)", arrayOf(id))
        return id
    }

    fun readerName(id: String): String =
        readableDatabase.rawQuery("SELECT name FROM readers WHERE id=?", arrayOf(id))
            .use { if (it.moveToFirst()) it.getString(0) ?: "" else "" }

    fun readers(): List<Pair<String, String>> =
        readableDatabase.rawQuery(
            "SELECT id, name FROM readers ORDER BY created, id", null
        ).use { c ->
            val out = ArrayList<Pair<String, String>>()
            while (c.moveToNext()) out.add(c.getString(0) to c.getString(1))
            out
        }

    /** The shape reader/server.py's /api/readers returns, so the picker is unchanged. */
    fun readersJson(): String {
        val counts = HashMap<String, Int>()
        readableDatabase.rawQuery(
            "SELECT reader_id, COUNT(*) FROM positions GROUP BY reader_id", null
        ).use { c -> while (c.moveToNext()) counts[c.getString(0)] = c.getInt(1) }
        val current = currentReader()
        val arr = JSONArray()
        readableDatabase.rawQuery(
            "SELECT id,name,created FROM readers ORDER BY created, id", null
        ).use { c ->
            while (c.moveToNext()) {
                arr.put(
                    JSONObject()
                        .put("id", c.getString(0)).put("name", c.getString(1))
                        .put("created", c.getString(2))
                        .put("books", counts[c.getString(0)] ?: 0)
                )
            }
        }
        return JSONObject().put("readers", arr).put("current", current).toString()
    }

    fun readersPost(what: String, body: JSONObject): String {
        val db = writableDatabase
        val name = body.optString("name", "").trim().take(40)
        if (what == "add") {
            if (name.isEmpty()) return fail("no name")
            if (db.rawQuery("SELECT 1 FROM readers WHERE name=?", arrayOf(name))
                    .use { it.moveToFirst() }
            ) return fail("already someone")
            val id = mintReader(db, name)
            db.execSQL("INSERT OR REPLACE INTO meta VALUES('reader',?)", arrayOf(id))
            return JSONObject().put("ok", true).put("id", id).put("name", name).toString()
        }
        val id = body.optString("id", "")
        if (!db.rawQuery("SELECT 1 FROM readers WHERE id=?", arrayOf(id))
                .use { it.moveToFirst() }
        ) return fail("no such reader")
        when (what) {
            "choose" -> {
                db.execSQL("INSERT OR REPLACE INTO meta VALUES('reader',?)", arrayOf(id))
                return JSONObject().put("ok", true).put("id", id)
                    .put("name", readerName(id)).toString()
            }
            "rename" -> {
                if (name.isEmpty()) return fail("no name")
                db.execSQL("UPDATE readers SET name=? WHERE id=?", arrayOf(name, id))
                return JSONObject().put("ok", true).put("id", id).put("name", name)
                    .toString()
            }
            "remove" -> {
                if (readers().size < 2) return fail("the only reader")
                val n = forgetReading(id, null)
                db.delete("bookmarks", "reader_id=?", arrayOf(id))
                db.delete("settings", "reader_id=?", arrayOf(id))
                db.delete("readers", "id=?", arrayOf(id))
                if (currentReaderRaw() == id) {
                    db.execSQL("DELETE FROM meta WHERE key='reader'")
                }
                return JSONObject().put("ok", true).put("forgot", n).toString()
            }
        }
        return fail("no such action")
    }

    private fun currentReaderRaw(): String? =
        readableDatabase.rawQuery("SELECT value FROM meta WHERE key='reader'", null)
            .use { if (it.moveToFirst()) it.getString(0) else null }

    private fun fail(why: String) =
        JSONObject().put("ok", false).put("reason", why).toString()

    /**
     * Take the desktop's list of readers as the truth about who there is.
     *
     * The ids have to be the desktop's or nothing can be filed against the right
     * person, and a phone that has never synced minted its own. Rows already saved
     * here are moved onto the matching desktop reader when the NAMES agree exactly --
     * which is unambiguous, because the desktop refuses two readers with one name,
     * and it covers the ordinary case where both sides still say "Reader 1".
     *
     * When they do not agree the local reader is kept alongside the desktop's rather
     * than guessed at, and the picker shows both. Returns a line to say so, or null
     * when there was nothing to say.
     */
    fun adoptReaders(theirs: List<Pair<String, String>>): String? {
        if (theirs.isEmpty()) return null
        val db = writableDatabase
        db.beginTransaction()
        try {
            val byName = theirs.associate { (id, name) -> name to id }
            val mine = readers()
            var note: String? = null
            for ((localId, localName) in mine) {
                if (theirs.any { it.first == localId }) continue   // already theirs
                val target = byName[localName] ?: continue
                for (t in READER_TABLES) {
                    db.execSQL(
                        "UPDATE OR REPLACE $t SET reader_id=? WHERE reader_id=?",
                        arrayOf(target, localId)
                    )
                }
                db.execSQL("DELETE FROM readers WHERE id=?", arrayOf(localId))
                if (currentReaderRaw() == localId) {
                    db.execSQL(
                        "INSERT OR REPLACE INTO meta VALUES('reader',?)", arrayOf(target)
                    )
                }
                note = "paired as $localName"
            }
            for ((id, name) in theirs) {
                db.execSQL(
                    "INSERT OR REPLACE INTO readers(id,name,created) VALUES(?,?,?)",
                    arrayOf(id, name, stamp())
                )
            }
            val left = readers().count { r -> theirs.none { it.first == r.first } }
            if (left > 0 && note == null) {
                note = "this phone has $left reader(s) the desktop does not know"
            }
            db.setTransactionSuccessful()
            return note
        } finally {
            db.endTransaction()
        }
    }

    // ---- positions ------------------------------------------------------------

    fun position(bookId: String, device: String): String {
        val rid = currentReader()
        val mine = one(
            "positions", "book_id=? AND reader_id=? AND device_id=?",
            arrayOf(bookId, rid, device)
        )
        val far = one("furthest", "book_id=? AND reader_id=?", arrayOf(bookId, rid))
        return JSONObject()
            .put("mine", mine?.put("is_this_device", true) ?: JSONObject.NULL)
            .put(
                "furthest",
                far?.put("is_this_device", far.optString("device") == device)
                    ?: JSONObject.NULL
            )
            .toString()
    }

    private fun one(table: String, where: String, args: Array<String>): JSONObject? {
        readableDatabase.query(table, null, where, args, null, null, null, "1").use { c ->
            if (!c.moveToFirst()) return null
            return JSONObject()
                .put("spine", c.getInt(c.getColumnIndexOrThrow("spine_index")))
                .put("offset", c.getInt(c.getColumnIndexOrThrow("char_offset")))
                .put("hash", c.getString(c.getColumnIndexOrThrow("doc_hash")) ?: "")
                .put("percent", c.getDouble(c.getColumnIndexOrThrow("percent")))
                .put("updated", c.getString(c.getColumnIndexOrThrow("updated")) ?: "")
                .put("device", c.getString(c.getColumnIndexOrThrow("device_id")) ?: "")
        }
    }

    /**
     * Save a place. The furthest row only ever moves FORWARD, which is what makes
     * the handoff prompt honest: re-reading a book from the start must not erase
     * the fact that you once reached the end of it.
     */
    fun savePosition(bookId: String, device: String, body: JSONObject): String =
        writePosition(
            bookId, currentReader(), device, body.optInt("spine", 0),
            body.optInt("offset", 0), body.optString("hash", ""),
            body.optDouble("percent", 0.0), stamp(), guardUpdated = false
        )

    private fun writePosition(
        bookId: String, rid: String, device: String, spine: Int, offset: Int,
        hash: String, percent: Double, now: String, guardUpdated: Boolean,
    ): String {
        val db = writableDatabase
        val v = ContentValues().apply {
            put("book_id", bookId); put("reader_id", rid); put("device_id", device)
            put("spine_index", spine); put("char_offset", offset)
            put("doc_hash", hash); put("percent", percent); put("updated", now)
        }
        var wrote = true
        if (guardUpdated) {
            val older = readableDatabase.query(
                "positions", arrayOf("updated"),
                "book_id=? AND reader_id=? AND device_id=?", arrayOf(bookId, rid, device),
                null, null, null, "1"
            ).use { c -> if (c.moveToFirst()) c.getString(0) else null }
            if (older != null && older > now) wrote = false
        }
        if (wrote) {
            db.insertWithOnConflict("positions", null, v, SQLiteDatabase.CONFLICT_REPLACE)
        }
        var ahead = true
        readableDatabase.query(
            "furthest", arrayOf("spine_index", "char_offset"),
            "book_id=? AND reader_id=?", arrayOf(bookId, rid), null, null, null, "1"
        ).use { c ->
            if (c.moveToFirst()) {
                val s = c.getInt(0); val o = c.getInt(1)
                ahead = spine > s || (spine == s && offset >= o)
            }
        }
        if (ahead) {
            db.insertWithOnConflict("furthest", null, v, SQLiteDatabase.CONFLICT_REPLACE)
        }
        return JSONObject().put("ok", wrote).put("furthest_moved", ahead).toString()
    }

    /**
     * Books this reader is part-way through, most recently read first.
     *
     * The phone's own answer to /api/continue, which until sync landed was an empty
     * list because one device's positions are not the library's. Now that the desk's
     * rows arrive here, they are exactly what this row is for: a book started at the
     * desk should be the first thing on the phone's shelf.
     */
    fun continueJson(known: (String) -> Boolean, thisDevice: String, limit: Int = 12): String {
        val rid = currentReader()
        val mine = HashMap<String, Double>()
        readableDatabase.rawQuery(
            "SELECT book_id, percent FROM positions WHERE reader_id=? AND device_id=?",
            arrayOf(rid, thisDevice)
        ).use { c -> while (c.moveToNext()) mine[c.getString(0)] = c.getDouble(1) }
        val far = HashMap<String, Double>()
        readableDatabase.rawQuery(
            "SELECT book_id, percent FROM furthest WHERE reader_id=?", arrayOf(rid)
        ).use { c -> while (c.moveToNext()) far[c.getString(0)] = c.getDouble(1) }
        val out = JSONArray()
        readableDatabase.rawQuery(
            "SELECT book_id, MAX(updated) FROM positions WHERE reader_id=? " +
                "GROUP BY book_id ORDER BY 2 DESC", arrayOf(rid)
        ).use { c ->
            while (c.moveToNext() && out.length() < limit) {
                val id = c.getString(0)
                if (!known(id)) continue
                val here = mine.containsKey(id)
                val pct = mine[id] ?: far[id] ?: continue
                // Finished is decided on the percent in hand, never on the furthest
                // mark alone: that mark stays at the end of the book for ever, so a
                // re-read would be filed as finished and vanish from the row.
                if (pct >= DONE_AT) continue
                out.put(
                    JSONObject().put("id", id).put("percent", pct)
                        .put("updated", c.getString(1))
                        .put("on_this_device", here)
                        // No device NAMES on this side, so the page says "another
                        // device" rather than naming one it cannot know.
                        .put("device", "")
                )
            }
        }
        return out.toString()
    }

    /**
     * Forget this reader's saved places -- one book's, or every one of them.
     *
     * Positions AND furthest together. Dropping positions alone would look like it
     * worked and then put the books back, because the row above falls back to the
     * furthest mark when this device has no position of its own.
     */
    fun forgetReading(rid: String, bookId: String?): Int {
        val db = writableDatabase
        val where = if (bookId == null) "reader_id=?" else "reader_id=? AND book_id=?"
        val args = if (bookId == null) arrayOf(rid) else arrayOf(rid, bookId)
        val n = db.delete("positions", where, args)
        db.delete("furthest", where, args)
        noteCleared(rid, bookId, stamp())
        return n
    }

    /**
     * Write the watermark that lets this clear reach the desk.
     *
     * Deleting alone does not stick: this device keeps its own rows and pushes
     * them back at the next sync, so a clear pressed on the desk came undone for
     * every book this phone had open. Only ever moves forward, so an old clear
     * arriving late cannot undo a newer one.
     */
    fun noteCleared(rid: String, bookId: String?, at: String) {
        writableDatabase.execSQL(
            "INSERT INTO cleared(reader_id,book_id,cleared_at) VALUES(?,?,?) " +
                "ON CONFLICT(reader_id,book_id) DO UPDATE SET " +
                "cleared_at=excluded.cleared_at WHERE excluded.cleared_at>" +
                "cleared.cleared_at",
            arrayOf(rid, bookId ?: "", at)
        )
    }

    /** {book: when}, with "" for the clears that covered every book. */
    private fun clearsFor(rid: String): Map<String, String> {
        val out = HashMap<String, String>()
        readableDatabase.query(
            "cleared", null, "reader_id=?", arrayOf(rid), null, null, null
        ).use { c ->
            while (c.moveToNext()) {
                out[c.getString(c.getColumnIndexOrThrow("book_id")) ?: ""] =
                    c.getString(c.getColumnIndexOrThrow("cleared_at")) ?: ""
            }
        }
        return out
    }

    /**
     * Is this place at or older than a clear that covers it, and so already gone?
     *
     * `<=` and not `<`: a row saved in the same second as the clear is the row the
     * clear was for. Falling this way costs a re-read of one page; falling the
     * other way costs the clear, which is the defect being fixed.
     */
    private fun barred(clears: Map<String, String>, book: String, updated: String):
        Boolean {
        val at = maxOf(clears[""] ?: "", clears[book] ?: "")
        return at.isNotEmpty() && updated.isNotEmpty() && updated <= at
    }

    /** Take the desk's clears and make them true here too. */
    private fun applyClears(rid: String, rows: JSONArray?): Int {
        var gone = 0
        val db = writableDatabase
        for (i in 0 until (rows?.length() ?: 0)) {
            val r = rows!!.getJSONObject(i)
            val at = r.optString("at", "")
            if (at.isEmpty()) continue
            val book = r.optString("book", "").ifEmpty { null }
            noteCleared(rid, book, at)
            val where = if (book == null) "reader_id=? AND updated<=?"
                        else "reader_id=? AND updated<=? AND book_id=?"
            val args = if (book == null) arrayOf(rid, at) else arrayOf(rid, at, book)
            gone += db.delete("positions", where, args)
            db.delete("furthest", where, args)
        }
        return gone
    }

    fun forget(body: JSONObject): String {
        val book = body.optString("book", "").ifEmpty { null }
        return JSONObject().put("ok", true)
            .put("forgot", forgetReading(currentReader(), book)).toString()
    }

    // ---- bookmarks --------------------------------------------------------------

    fun bookmarks(bookId: String): String {
        val out = JSONArray()
        readableDatabase.query(
            "bookmarks", null, "book_id=? AND reader_id=?",
            arrayOf(bookId, currentReader()), null, null, "spine_index, char_offset"
        ).use { c ->
            while (c.moveToNext()) {
                out.put(
                    JSONObject()
                        .put("id", c.getInt(c.getColumnIndexOrThrow("id")))
                        .put("spine", c.getInt(c.getColumnIndexOrThrow("spine_index")))
                        .put("offset", c.getInt(c.getColumnIndexOrThrow("char_offset")))
                        .put("hash", c.getString(c.getColumnIndexOrThrow("doc_hash")) ?: "")
                        .put("snippet", c.getString(c.getColumnIndexOrThrow("snippet")) ?: "")
                        .put("note", c.getString(c.getColumnIndexOrThrow("note")) ?: "")
                        .put("created", c.getString(c.getColumnIndexOrThrow("created")) ?: "")
                )
            }
        }
        return out.toString()
    }

    fun addBookmark(bookId: String, body: JSONObject): String {
        val id = writeBookmark(
            bookId, currentReader(), body.optInt("spine", 0), body.optInt("offset", 0),
            body.optString("hash", ""), body.optString("snippet", ""),
            body.optString("note", ""), stamp()
        )
        return JSONObject().put("ok", id > 0).put("id", id).toString()
    }

    private fun writeBookmark(
        bookId: String, rid: String, spine: Int, offset: Int, hash: String,
        snippet: String, note: String, created: String,
    ): Long {
        val v = ContentValues().apply {
            put("book_id", bookId); put("reader_id", rid)
            put("spine_index", spine); put("char_offset", offset)
            put("doc_hash", hash); put("snippet", snippet); put("note", note)
            put("created", created)
        }
        return writableDatabase.insert("bookmarks", null, v)
    }

    fun deleteBookmark(id: String): String {
        val n = writableDatabase.delete(
            "bookmarks", "id=? AND reader_id=?", arrayOf(id, currentReader())
        )
        return JSONObject().put("ok", n > 0).toString()
    }

    // ---- settings ---------------------------------------------------------------

    fun settings(device: String): String {
        val out = JSONObject()
        readableDatabase.query(
            "settings", arrayOf("key", "value"), "device_id=? AND reader_id=?",
            arrayOf(device, currentReader()), null, null, null
        ).use { c ->
            while (c.moveToNext()) {
                val raw = c.getString(1) ?: continue
                out.put(c.getString(0), runCatching { JSONObject.wrap(parse(raw)) }
                    .getOrDefault(raw))
            }
        }
        return out.toString()
    }

    private fun parse(raw: String): Any? = when {
        raw == "true" -> true
        raw == "false" -> false
        raw == "null" -> null
        raw.startsWith("{") -> JSONObject(raw)
        raw.startsWith("[") -> JSONArray(raw)
        raw.startsWith("\"") -> JSONArray("[$raw]").get(0)
        else -> raw.toDoubleOrNull() ?: raw
    }

    fun saveSettings(device: String, patch: JSONObject): String {
        val rid = currentReader()
        val keys = patch.keys()
        val db = writableDatabase
        db.beginTransaction()
        try {
            while (keys.hasNext()) {
                val k = keys.next()
                val v = ContentValues().apply {
                    put("reader_id", rid); put("device_id", device); put("key", k)
                    put("value", asJsonText(patch.get(k)))
                }
                db.insertWithOnConflict(
                    "settings", null, v, SQLiteDatabase.CONFLICT_REPLACE
                )
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return JSONObject().put("ok", true).toString()
    }

    /** The desktop stores each setting as a JSON scalar: `19` round-trips as a
     *  number and `paged` is stored WITH its quotes, because reader/server.py reads
     *  the column back through json.loads. Store it unquoted and that call raises,
     *  and the setting is not wrong so much as absent. Matching the spelling is what
     *  lets a settings row cross between the two untouched. */
    private fun asJsonText(v: Any?): String = when (v) {
        null, JSONObject.NULL -> "null"
        is String -> JSONObject.quote(v)
        else -> v.toString()
    }

    // ---- sync --------------------------------------------------------------------

    /** This device's own rows, which are the only ones it is the authority on. */
    fun toPush(device: String): JSONObject {
        val rid = currentReader()
        // Clears go up as well as down. Without this a clear pressed HERE would be
        // undone by the desk's own copy coming back, which is the same defect
        // pointing the other way.
        val cleared = JSONArray()
        readableDatabase.query(
            "cleared", null, "reader_id=?", arrayOf(rid), null, null, null
        ).use { c ->
            while (c.moveToNext()) {
                cleared.put(
                    JSONObject()
                        .put("book", c.getString(c.getColumnIndexOrThrow("book_id")) ?: "")
                        .put("at", c.getString(c.getColumnIndexOrThrow("cleared_at")))
                )
            }
        }
        val positions = JSONArray()
        readableDatabase.query(
            "positions", null, "reader_id=? AND device_id=?", arrayOf(rid, device),
            null, null, null
        ).use { c ->
            while (c.moveToNext()) {
                positions.put(
                    JSONObject()
                        .put("book", c.getString(c.getColumnIndexOrThrow("book_id")))
                        .put("spine", c.getInt(c.getColumnIndexOrThrow("spine_index")))
                        .put("offset", c.getInt(c.getColumnIndexOrThrow("char_offset")))
                        .put("hash", c.getString(c.getColumnIndexOrThrow("doc_hash")) ?: "")
                        .put("percent", c.getDouble(c.getColumnIndexOrThrow("percent")))
                        .put("updated", c.getString(c.getColumnIndexOrThrow("updated")))
                )
            }
        }
        val marks = JSONArray()
        readableDatabase.query(
            "bookmarks", null, "reader_id=?", arrayOf(rid), null, null, null
        ).use { c ->
            while (c.moveToNext()) {
                marks.put(
                    JSONObject()
                        .put("book", c.getString(c.getColumnIndexOrThrow("book_id")))
                        .put("spine", c.getInt(c.getColumnIndexOrThrow("spine_index")))
                        .put("offset", c.getInt(c.getColumnIndexOrThrow("char_offset")))
                        .put("hash", c.getString(c.getColumnIndexOrThrow("doc_hash")) ?: "")
                        .put("snippet", c.getString(c.getColumnIndexOrThrow("snippet")) ?: "")
                        .put("note", c.getString(c.getColumnIndexOrThrow("note")) ?: "")
                        .put("created", c.getString(c.getColumnIndexOrThrow("created")))
                )
            }
        }
        return JSONObject().put("positions", positions).put("bookmarks", marks)
            .put("cleared", cleared)
    }

    /**
     * Take what the desktop sent. Returns how many rows moved.
     *
     * Rows for OTHER devices are written as they arrive -- this phone is not the
     * authority on them and has nothing to weigh them against. The row for this
     * phone's own id is written through the same `updated` guard the desktop uses,
     * so a stale copy of our own place cannot overwrite a newer one.
     */
    fun applyPull(payload: JSONObject, thisDevice: String): Int {
        val rid = currentReader()
        val db = writableDatabase
        var moved = 0
        db.beginTransaction()
        try {
            // Their clears first, so a clear pressed on the desk empties this side
            // as well -- and so every watermark is in hand before any row below is
            // weighed against one. A row NEWER than the clear still lands, which is
            // what makes this a watermark rather than a wall.
            moved += applyClears(rid, payload.optJSONArray("cleared"))
            val clears = clearsFor(rid)
            val pos = payload.optJSONArray("positions") ?: JSONArray()
            for (i in 0 until pos.length()) {
                val r = pos.getJSONObject(i)
                val device = r.optString("device", "")
                if (device.isEmpty()) continue
                val stampedAt = r.optString("updated")
                if (barred(clears, r.optString("book"), stampedAt)) {
                    // Sent by a device that had not heard about the clear yet.
                    continue
                }
                writePosition(
                    r.optString("book"), rid, device, r.optInt("spine"),
                    r.optInt("offset"), r.optString("hash"), r.optDouble("percent", 0.0),
                    r.optString("updated").ifEmpty { stamp() },
                    guardUpdated = device == thisDevice
                )
                moved++
            }
            val marks = payload.optJSONArray("bookmarks") ?: JSONArray()
            for (i in 0 until marks.length()) {
                val r = marks.getJSONObject(i)
                val have = db.rawQuery(
                    "SELECT 1 FROM bookmarks WHERE book_id=? AND reader_id=? " +
                        "AND spine_index=? AND char_offset=?",
                    arrayOf(
                        r.optString("book"), rid, r.optInt("spine").toString(),
                        r.optInt("offset").toString()
                    )
                ).use { it.moveToFirst() }
                if (have) continue
                writeBookmark(
                    r.optString("book"), rid, r.optInt("spine"), r.optInt("offset"),
                    r.optString("hash"), r.optString("snippet"), r.optString("note"),
                    r.optString("created").ifEmpty { stamp() }
                )
                moved++
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return moved
    }

    private fun stamp(): String {
        val f = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.UK)
        f.timeZone = TimeZone.getDefault()
        return f.format(Date())
    }
}
