package house.bookreader

import org.json.JSONObject

/**
 * What the desktop worked out, read back.
 *
 * Everything in here was computed by tools/export_catalogue.py on the box that has
 * the library, by the same function the server answers /api/book/<id> with. Nothing
 * is recomputed on the phone and nothing should be: the chapter list alone is four
 * hundred lines of heuristics in reader/epub.py, and a second implementation of it
 * would agree on the day it was written and stop agreeing quietly.
 *
 * The three big objects are turned back into text ONCE. Re-serialising a four
 * megabyte JSONObject on every shelf load is a visible pause for an answer that
 * cannot have changed since the file was read.
 */
class Catalogue private constructor(private val root: JSONObject) {

    val format: Int = root.optInt("format", 0)
    val builtAt: String = root.optString("built_at", "")
    val resourceRev: String = root.optString("resource_rev", "")

    /**
     * Where the desktop was when this was exported, if it was on the network.
     *
     * Carried in the catalogue rather than typed into a settings screen, because the
     * catalogue already travels from that machine to this folder and it is the one
     * channel that is certain to be current: re-stage the library and the address
     * comes with it. No discovery protocol, no dialog, and nothing to get wrong on a
     * phone keyboard. Empty when the desktop is not sharing on the wifi, and then
     * there is nothing to sync with and the app simply does not try.
     */
    val server: String = root.optString("server", "")

    val libraryJson: String = root.optJSONObject("library")?.toString() ?: "{}"
    val surfacesJson: String = root.optJSONObject("surfaces")?.toString() ?: "{}"
    val reportJson: String = root.optJSONObject("report")?.toString() ?: "{}"

    private val books: JSONObject = root.optJSONObject("books") ?: JSONObject()

    /** book id -> where its file is, relative to the folder you picked. */
    val relById: Map<String, String>

    /**
     * A back is SHARED -- 283 distinct pictures across 1,150 books -- so the shelf
     * asks for it by the picture's name and not by the book's. Every book carrying
     * that back has an identical copy inside it, so any one of them will answer;
     * this map picks one and remembers it.
     */
    val bookForBack: Map<String, String>

    init {
        val rels = HashMap<String, String>(1400)
        val arr = root.optJSONObject("library")?.optJSONArray("books")
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val b = arr.optJSONObject(i) ?: continue
                val id = b.optString("id", "")
                val rel = b.optString("rel", "")
                if (id.isNotEmpty() && rel.isNotEmpty()) rels[id] = rel
            }
        }
        relById = rels

        val backs = HashMap<String, String>(320)
        val surf = root.optJSONObject("surfaces")?.optJSONObject("books")
        if (surf != null) {
            val keys = surf.keys()
            while (keys.hasNext()) {
                val id = keys.next()
                val back = surf.optJSONObject(id)?.optString("back", "") ?: ""
                if (back.isNotEmpty() && !backs.containsKey(back)) backs[back] = id
            }
        }
        bookForBack = backs
    }

    fun bookJson(id: String): String? = books.optJSONObject(id)?.toString()

    /**
     * The content type to serve one of a book's spine documents as, worked out on
     * the desktop by reader/epub.py:media_type and carried here.
     *
     * It cannot be guessed from the name. These chapters are called .html, carry no
     * DOCTYPE, and are application/xhtml+xml because the OPF says so and the bytes
     * parse as XML. Sent as text/html they land in quirks mode, where the scroller
     * is body rather than documentElement -- so the pager set scrollLeft on an
     * element that ignores it, the page number advanced and the page did not.
     *
     * Built per book on first use and kept: a chapter asks once, its images and
     * stylesheet ask straight after, and re-walking the spine for each is work for
     * an answer that cannot have changed.
     */
    fun spineType(bookId: String, inner: String): String? {
        val map = typeCache.getOrPut(bookId) {
            val out = HashMap<String, String>(48)
            val spine = books.optJSONObject(bookId)?.optJSONArray("spine")
            if (spine != null) {
                for (i in 0 until spine.length()) {
                    val s = spine.optJSONObject(i) ?: continue
                    val t = s.optString("type", "")
                    // The url is "/book/<id>/res/<inner>?r=N"; the inner path is what
                    // a request arrives as.
                    val u = s.optString("url", "")
                    val cut = u.indexOf("/res/")
                    if (t.isEmpty() || cut < 0) continue
                    out[u.substring(cut + 5).substringBefore('?')] = t
                }
            }
            out
        }
        return map[inner]
    }

    private val typeCache = HashMap<String, Map<String, String>>()

    fun knows(id: String): Boolean = relById.containsKey(id)

    val size: Int get() = relById.size

    companion object {
        const val NAME = "catalogue.json"

        /** The shape this app understands. A file from a newer exporter says so
         *  rather than half-working, which is the failure that wastes an evening. */
        const val SUPPORTED_FORMAT = 1

        fun parse(text: String): Catalogue = Catalogue(JSONObject(text))
    }
}
