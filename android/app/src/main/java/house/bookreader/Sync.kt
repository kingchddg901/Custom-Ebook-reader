package house.bookreader

import org.json.JSONObject
import java.io.BufferedReader
import java.net.HttpURLConnection
import java.net.URL

/**
 * Reconciling this phone's places with the desktop's, when it can see it.
 *
 * NOT fetch() from the pages, for two reasons that are each decisive on their own:
 * the pages are served from an https origin and the desktop is http, so the WebView
 * blocks the call as mixed content; and reader/server.py's cross_site() refuses a
 * POST carrying an Origin that is not its own. A native client has neither problem,
 * and it is the cleaner answer anyway -- cross_site() fails OPEN when neither Origin
 * nor Sec-Fetch-Site is present, deliberately, so that curl and the tools keep
 * working, with the passcode as the pairing. This sends neither.
 *
 * It carries two cookies and no more. `rdev` is this app's own device id, so the
 * desktop files these positions under a device of their own rather than minting a
 * new one on every call; `rwho` says which reader they belong to. Those two strings
 * are the whole protocol.
 *
 * Everything here is one-shot and short-timeout. Being off the wifi is the condition
 * this app was built for, so failing to reach the desktop is not an error, it is
 * Tuesday: it returns a Result and says nothing.
 */
object Sync {

    /** Short on purpose. A phone in a pocket on a train must not hang on this. */
    private const val CONNECT_MS = 2500
    private const val READ_MS = 8000

    data class Result(
        val ok: Boolean,
        val pulled: Int = 0,
        val pushed: Int = 0,
        val note: String? = null,
        val why: String? = null,
    )

    /**
     * One round: learn who there is, pull, push.
     *
     * The order matters. Readers first, because a push filed under an id the desktop
     * has never heard of would land in a reader of one -- real rows, attached to
     * nobody, invisible from either end. Pull before push for the same reason it is
     * harmless: the two sides' rows are keyed by device and cannot contend, so there
     * is no race to lose here, only an ordering that makes the first run tidy.
     */
    fun run(base: String, store: Store, device: String): Result {
        val root = base.trimEnd('/')
        if (root.isEmpty()) return Result(false, why = "no address")
        if (!onTheWifi(root)) return Result(false, why = "that address is not local")
        val reader = store.currentReader()

        val theirs = get(root, "/api/readers", device, reader)
            ?: return Result(false, why = "not reachable")
        if (theirs.optBoolean("locked")) {
            return Result(false, why = "the desktop is asking for its passcode")
        }
        val list = ArrayList<Pair<String, String>>()
        theirs.optJSONArray("readers")?.let { arr ->
            for (i in 0 until arr.length()) {
                val r = arr.getJSONObject(i)
                list.add(r.optString("id") to r.optString("name"))
            }
        }
        val note = store.adoptReaders(list)
        // Adopting may have moved us onto one of the desktop's ids, so ask again
        // rather than reusing the one fetched above.
        val rid = store.currentReader()
        if (list.none { it.first == rid }) {
            return Result(
                false,
                note = note,
                why = "the desktop does not know \"${store.readerName(rid)}\" — " +
                    "add that reader there, or choose one it has"
            )
        }

        val down = get(root, "/api/sync", device, rid)
            ?: return Result(false, note = note, why = "not reachable")
        if (!down.optBoolean("ok")) {
            return Result(false, note = note, why = down.optString("reason", "refused"))
        }
        val pulled = store.applyPull(down, device)

        val up = post(root, "/api/sync", device, rid, store.toPush(device).toString())
            ?: return Result(false, pulled, note = note, why = "not reachable")
        val took = up.optJSONObject("took")
        val pushed = (took?.optInt("positions") ?: 0) + (took?.optInt("bookmarks") ?: 0)
        return Result(true, pulled, pushed, note)
    }

    /**
     * Is this an address on the local network?
     *
     * The narrowing that res/xml/network_security_config.xml cannot express. That
     * file has to permit cleartext outright -- a domain-config takes hostnames and
     * this is a LAN IP on a router's lease -- so the actual rule lives here, where
     * it can be read and ablated.
     *
     * It is worth having. The address comes out of catalogue.json, which is a file
     * in a folder on the phone; the app reads it and posts this reader's places to
     * it. That file is written by the desktop and nothing else should be writing it,
     * but "should" is not a mechanism, and the one that costs ten lines is this.
     *
     * The ranges are RFC 1918 plus loopback and link-local. No DNS lookup: a NAME
     * would have to be resolved to be judged, and resolving it is already the
     * request going out.
     */
    fun onTheWifi(url: String): Boolean {
        val host = runCatching { URL(url).host }.getOrNull().orEmpty().lowercase()
        if (host.isEmpty()) return false
        if (host == "localhost") return true
        val n = host.split(".")
        if (n.size != 4) return false
        val b = n.map { it.toIntOrNull() ?: return false }
        if (b.any { it < 0 || it > 255 }) return false
        return when {
            b[0] == 10 -> true
            b[0] == 127 -> true
            b[0] == 192 && b[1] == 168 -> true
            b[0] == 172 && b[1] in 16..31 -> true
            b[0] == 169 && b[1] == 254 -> true          // link-local
            else -> false
        }
    }

    // ---- plumbing ----------------------------------------------------------

    private fun get(root: String, path: String, device: String, reader: String) =
        call(root + path, "GET", device, reader, null)

    private fun post(
        root: String, path: String, device: String, reader: String, body: String,
    ) = call(root + path, "POST", device, reader, body)

    private fun call(
        url: String, method: String, device: String, reader: String, body: String?,
    ): JSONObject? = runCatching {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.requestMethod = method
            c.connectTimeout = CONNECT_MS
            c.readTimeout = READ_MS
            c.instanceFollowRedirects = false
            c.setRequestProperty("Cookie", "rdev=$device; rwho=$reader")
            c.setRequestProperty("Accept", "application/json")
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            // A 401 carries a JSON body saying so, which is worth reading: being
            // locked out is a different answer from being off the wifi, and only
            // one of them is worth telling anybody about.
            val stream = if (c.responseCode in 200..299) c.inputStream else c.errorStream
            val text = stream?.use { BufferedReader(it.reader(Charsets.UTF_8)).readText() }
            if (text.isNullOrBlank()) null else JSONObject(text)
        } finally {
            c.disconnect()
        }
    }.getOrNull()
}
