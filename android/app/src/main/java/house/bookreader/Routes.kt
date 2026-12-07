package house.bookreader

import android.content.res.AssetManager
import android.net.Uri
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.URLDecoder

/**
 * The server, again, in about two hundred lines.
 *
 * Every URL below is one `reader/server.py` already answers, spelled the same way.
 * That is the point of the whole arrangement: `web/` ships into the APK byte for
 * byte, not one fetch in it changes, and what differs is only who replies. A new
 * front end would have been a second thing to keep in step with the first, which is
 * the thing this project keeps refusing to build.
 *
 * WHY THE ORIGIN IS https AND NOT file://. `web/read.js` loads each chapter into
 * `<iframe sandbox="allow-same-origin">` and then reaches into its
 * `contentDocument` -- for the pager, the position index, the click zones, the
 * fonts, twenty-odd places. Under `file://` every document gets an opaque origin,
 * `contentDocument` comes back null, and the reading view does not work at all.
 * A virtual https host is not a tidiness: it is the only arrangement in which the
 * existing reader runs. The host below never resolves on the network -- every
 * request for it is answered here -- and `androidx.webkit` reserves this name for
 * exactly this purpose.
 *
 * The assets are read straight out of the APK rather than through
 * WebViewAssetLoader. Its path handlers strip the prefix before looking a file up,
 * so serving /static/app.css from assets/static/app.css would have meant either a
 * doubled path or a second arrangement of the files; one code path that says where
 * everything is beats a convenience whose rules have to be remembered.
 */
class Routes(
    private val assets: AssetManager,
    private val catalogue: () -> Catalogue?,
    private val shelf: () -> Shelf?,
    private val store: Store,
    private val deviceId: String,
) {

    /** Set by MainActivity. A no-op by default so Routes stays testable alone. */
    var onReadersChanged: () -> Unit = {}

    companion object {
        const val HOST = "appassets.androidplatform.net"
        const val ORIGIN = "https://$HOST"
        const val START = "$ORIGIN/shelf"

        private const val INSIDE = "bookreader/"
        private val PAGE_FACES = setOf("leaf", "pastedown")

        /** No-store on everything the desktop answers no-store to, and a year on
         *  what it caches hard. Copied rather than relaxed: the shelf's surface URLs
         *  carry the build revision precisely so they CAN be cached for a year, and
         *  the chapter documents revalidate because their content type is a server
         *  decision that has changed before. */
        /** The elements whose content the HTML parser reads as RAW TEXT. Written
         *  self-closing, each one swallows the rest of the document. */
        private val SELF_CLOSING = Regex(
            "<(script|style|title|textarea|iframe|noscript|noembed|noframes|xmp)" +
                "((?:\\s[^<>]*?)?)\\s*/>",
            RegexOption.IGNORE_CASE
        )

        private val NO_STORE = mapOf("Cache-Control" to "no-store")
        private val FOREVER = mapOf("Cache-Control" to "private, max-age=31536000, immutable")
    }

    fun handle(request: WebResourceRequest): WebResourceResponse? {
        val url = request.url
        if (url.host != HOST) return null
        val path = url.path ?: return null
        return when (request.method.uppercase()) {
            "GET", "HEAD" -> get(path, url)
            "POST" -> post(path, request)
            else -> null
        }
    }

    // ---- reading side ------------------------------------------------------

    private fun get(path: String, url: Uri): WebResourceResponse? {
        // The pages themselves. The desktop serves these from web/; here they are
        // those same bytes, copied into assets/static/ at build time.
        page(path)?.let { return asset("static/$it", NO_STORE) }

        // The one file where the two clients deliberately part company. The pages
        // all link /static/device.css last; on the desktop that file is empty, and
        // here it is the app's own. Same data, same behaviour, own layout -- rather
        // than the phone's shape living inside the desktop's stylesheet.
        if (path == "/static/device.css") return asset("static/phone.css", NO_STORE)
        if (path.startsWith("/static/")) {
            return asset("static/" + safe(path.removePrefix("/static/")), NO_STORE)
        }
        if (path.startsWith("/fonts/")) {
            return asset("fonts/" + safe(path.removePrefix("/fonts/")), FOREVER)
        }

        val cat = catalogue()
        if (path == "/api/library") return json(cat?.libraryJson ?: "{}")
        if (path == "/api/surfaces") return json(cat?.surfacesJson ?: "{}")
        if (path == "/api/report") return json(cat?.reportJson ?: "{}")
        // No longer empty. One device's positions are not the library's, which is
        // why this was [] before sync -- but the desk's rows arrive here now, and a
        // book started at the desk turning up first on the phone is what the row is
        // for. Filtered through the catalogue, because a card with no book behind it
        // is a card that cannot be opened.
        if (path == "/api/continue") {
            val cat = catalogue()
            return json(store.continueJson({ id -> cat?.relById?.containsKey(id) == true },
                                           deviceId))
        }
        if (path == "/api/readers") return json(store.readersJson())
        if (path == "/api/candidates") return json("[]")
        if (path == "/api/settings") return json(store.settings(deviceId))

        if (path.startsWith("/api/book/")) {
            val id = path.removePrefix("/api/book/")
            return json(cat?.bookJson(id) ?: return notFound())
        }
        if (path.startsWith("/api/position/")) {
            return json(store.position(path.removePrefix("/api/position/"), deviceId))
        }
        if (path.startsWith("/api/bookmarks/")) {
            return json(store.bookmarks(path.removePrefix("/api/bookmarks/")))
        }
        if (path.startsWith("/book/")) {
            return resource(path.removePrefix("/book/"))
        }
        if (path.startsWith("/api/cover/")) {
            return face(path.removePrefix("/api/cover/"), "front")
        }
        if (path.startsWith("/surface/")) {
            return surface(path.removePrefix("/surface/"))
        }
        return notFound()
    }

    private fun page(path: String): String? = when (path) {
        "/", "/index.html" -> "index.html"
        "/shelf", "/shelf/" -> "shelf.html"
        "/read", "/read/" -> "read.html"
        "/covers", "/covers/" -> "covers.html"
        else -> null
    }

    /**
     * A file from inside a book, at its real path inside the archive.
     *
     * Serving the innards at their own paths is what makes a book's relative URLs
     * resolve by themselves -- its CSS, images and fonts work untouched, with no
     * rewriting and no inlining. Nothing from the request is joined onto a
     * filesystem path: the name is only ever looked up in the archive's own
     * directory, so a name that is not in the book simply is not found.
     */
    private fun resource(rest: String): WebResourceResponse? {
        val cut = rest.indexOf("/res/")
        if (cut < 0) return notFound()
        val id = rest.substring(0, cut)
        val inner = decode(rest.substring(cut + "/res/".length))
        val rel = catalogue()?.relById?.get(id) ?: return notFound()
        val body = shelf()?.member(rel, inner) ?: return notFound()
        // The catalogue's answer first, and only fall back to the extension for the
        // things an extension can actually settle -- images, fonts, stylesheets. For
        // a chapter it cannot: see Catalogue.spineType.
        val declared = catalogue()?.spineType(id, inner) ?: mediaType(inner, body)
        val type = renderable(declared)
        val served = if (type !== declared) repairSelfClosing(body) else body
        // The desktop revalidates text documents and caches the rest hard. Here
        // there is nothing to revalidate against, so text is simply not stored --
        // same effect, one fewer thing that can go stale behind a fixed chapter.
        val headers = if (type.startsWith("application/xhtml") || type.startsWith("text/html"))
            NO_STORE else FOREVER
        return reply(served, type, headers)
    }

    /** /surface/<kind>/<name>.webp -- the binding, read out of the book itself. */
    private fun surface(rest: String): WebResourceResponse? {
        val slash = rest.indexOf('/')
        if (slash < 0) return notFound()
        val kind = rest.substring(0, slash)
        val name = rest.substring(slash + 1).substringBefore('?').removeSuffix(".webp")

        if (kind == "page") {
            // The leaf and the pastedown are one pair for the whole library, 13 KB
            // together. They are in the APK rather than copied into 1,150 books.
            if (name !in PAGE_FACES) return notFound()
            return asset("static/surfaces/page/$name.webp", FOREVER)
        }
        if (kind == "back") {
            // Shared: the shelf asks by the picture's name, so find a book holding it.
            val owner = catalogue()?.bookForBack?.get(name) ?: return notFound()
            return face(owner, "back")
        }
        return face(name, kind)
    }

    /** One of the six faces embedded in a book by tools/embed_surfaces.py. */
    private fun face(bookId: String, kind: String): WebResourceResponse? {
        val id = bookId.substringBefore('?')
        val rel = catalogue()?.relById?.get(id) ?: return notFound()
        val body = shelf()?.member(rel, INSIDE + kind + ".webp") ?: return notFound()
        return reply(body, "image/webp", FOREVER)
    }

    // ---- writing side ------------------------------------------------------

    private fun post(path: String, request: WebResourceRequest): WebResourceResponse? {
        // shouldInterceptRequest is given no request body by the WebView -- there is
        // no API that exposes it. So the pages' POSTs carry their payload in the
        // query string instead, put there by the small shim in MainActivity, and
        // what arrives here is already decoded.
        // Absent means the request did not come through the shim, so its payload is
        // gone and nothing here knows what was meant. This used to default to "{}",
        // which for a position reads as spine 0, offset 0, 0% -- zeros written over
        // a real place, with nothing to say it had happened. A save that does not
        // happen can be made again; one that lands wrong cannot be undone.
        val body = request.url.getQueryParameter("body")
            ?: return refused("this POST reached the route table with no body")
        val json = runCatching { JSONObject(body) }.getOrDefault(JSONObject())
        if (path == "/api/settings") return json(store.saveSettings(deviceId, json))
        if (path == "/api/continue/clear") return json(store.forget(json))
        if (path.startsWith("/api/readers/")) {
            val out = store.readersPost(path.removePrefix("/api/readers/"), json)
            // Saying who you are is the one moment a sync is certainly wanted: the
            // reader just changed, so everything the shelf is about to draw belongs
            // to somebody else and the desk may have places for them already.
            if (JSONObject(out).optBoolean("ok")) onReadersChanged()
            return json(out)
        }
        if (path.startsWith("/api/position/")) {
            return json(store.savePosition(
                path.removePrefix("/api/position/"), deviceId, json))
        }
        if (path.startsWith("/api/bookmarks/")) {
            return json(store.addBookmark(path.removePrefix("/api/bookmarks/"), json))
        }
        if (path.startsWith("/api/bookmark/") && path.endsWith("/delete")) {
            val id = path.removePrefix("/api/bookmark/").removeSuffix("/delete")
            return json(store.deleteBookmark(id))
        }
        return notFound()
    }

    // ---- plumbing ----------------------------------------------------------

    private fun decode(s: String): String =
        runCatching { URLDecoder.decode(s, "UTF-8") }.getOrDefault(s)

    /**
     * A type this WebView will actually draw.
     *
     * THE ANDROID WEBVIEW DOES NOT RENDER application/xhtml+xml. Desktop Chrome
     * does; the WebView treats it as a file to download, and inside a sandboxed
     * iframe with no allow-downloads that means nothing happens at all -- a blank
     * frame, an empty footer, and one line in logcat: "Download is disallowed. The
     * frame initiating or instantiating the download is sandboxed."
     *
     * So the desktop's answer cannot be used here, which is a real divergence and
     * worth stating rather than hiding. reader/epub.py chooses XHTML deliberately:
     * the HTML parser does not honour XML self-closing syntax, so a `<script/>` in
     * a head swallows the rest of the document, and that is 19% of documents across
     * 28% of books by its own measurement. Those chapters will render short here
     * and they do not on the desktop. That is a known hole, not a solved problem.
     *
     * The other half of serving text/html is quirks mode, because these documents
     * have no DOCTYPE. That half IS solved: web/read.js asks
     * document.scrollingElement rather than documentElement, which is right either
     * way.
     */
    /**
     * Close the self-closing tags that the HTML parser would choke on.
     *
     * This is the other half of the price of serving text/html, and it is only
     * paid on documents that are really XHTML -- hence the `type !== declared`
     * test at the call site, which is identity on purpose: repair runs exactly
     * when renderable() had to downgrade the type, and never on a document that
     * was HTML to begin with.
     *
     * XML says `<title/>` is an empty element. The HTML parser does not honour
     * that, and for a RAW TEXT element it does the worst possible thing: it opens
     * the element and reads everything after it as text content, to the end of
     * the file. The chapter renders blank.
     *
     * Measured over this library's 43,797 spine documents: 1,837 of them, in 47
     * books, carry one of these. The worst swallows 315,562 characters -- an
     * entire book's text in a single document. The tags that do it are `<title/>`
     * (1,799) and `<script/>` (1,719); the rest of the list is here because they
     * are raw-text elements too and would behave the same way.
     *
     * Only these elements. A self-closing `<div/>` is also wrong, and 17% of
     * documents have one, but the parser merely misnests it and every word still
     * arrives -- so repairing those would be a much larger edit to other people's
     * markup for no gain. Nothing is written back to the book; this is in transit.
     */
    private fun repairSelfClosing(body: ByteArray): ByteArray {
        val text = try {
            String(body, Charsets.UTF_8)
        } catch (_: Exception) {
            return body
        }
        if (!SELF_CLOSING.containsMatchIn(text)) return body
        return SELF_CLOSING.replace(text) { m ->
            "<${m.groupValues[1]}${m.groupValues[2]}></${m.groupValues[1]}>"
        }.toByteArray(Charsets.UTF_8)
    }

    private fun renderable(type: String): String =
        if (type.startsWith("application/xhtml+xml"))
            "text/html" + type.substringAfter("application/xhtml+xml")
        else type

    /**
     * An asset path with no way out of the assets folder.
     *
     * reader/server.py has safe_static for the same reason, and the same reasoning
     * applies here even though the APK is read-only: `..` would reach other assets,
     * and a book's own markup is the one thing in this app that someone else wrote.
     */
    private fun safe(rel: String): String {
        val clean = decode(rel).replace('\\', '/')
        if (clean.isEmpty() || clean.contains('\u0000')) return ""
        val parts = ArrayList<String>()
        for (p in clean.split('/')) {
            when (p) {
                "", "." -> Unit
                ".." -> return ""
                else -> parts.add(p)
            }
        }
        return parts.joinToString("/")
    }

    private fun asset(path: String, headers: Map<String, String>): WebResourceResponse? {
        if (path.endsWith("/")) return notFound()
        val body = runCatching {
            assets.open(path).use { it.readBytes() }
        }.getOrNull() ?: return notFound()
        return reply(body, mediaType(path, body), headers)
    }

    private fun json(text: String) = reply(text.toByteArray(Charsets.UTF_8),
        "application/json", NO_STORE)

    private fun notFound(): WebResourceResponse =
        WebResourceResponse(
            "text/plain", "utf-8", 404, "Not found",
            mapOf("Cache-Control" to "no-store"),
            ByteArrayInputStream(ByteArray(0))
        )

    /** Loud, because the quiet version of this wrote zeros over a saved place. */
    private fun refused(why: String): WebResourceResponse =
        WebResourceResponse(
            "application/json", "utf-8", 400, "Bad request",
            mapOf("Cache-Control" to "no-store"),
            ByteArrayInputStream(
                JSONObject().put("ok", false).put("why", why)
                    .toString().toByteArray(Charsets.UTF_8)
            )
        )

    /**
     * WebResourceResponse wants the MIME type BARE and the charset separately.
     *
     * Hand it "text/html; charset=utf-8" as the type and it matches nothing, so the
     * page arrives as plain text: the chapter rendered as its own markup, tags and
     * all, while the pager happily counted two pages of it. The catalogue carries
     * the desktop's full header value, parameters included, which is right for a
     * header and wrong for this argument -- so the split happens here, once, rather
     * than the catalogue being made to store a shape only Android wants.
     */
    private fun reply(
        body: ByteArray, type: String, headers: Map<String, String>,
    ): WebResourceResponse {
        val mime = type.substringBefore(';').trim().lowercase()
        val declared = type.substringAfter("charset=", "").substringBefore(';').trim()
        val charset = when {
            declared.isNotEmpty() -> declared
            mime.startsWith("text/") || mime.endsWith("+xml") ||
                mime == "application/json" || mime == "application/javascript" -> "utf-8"
            else -> null
        }
        return WebResourceResponse(
            mime, charset, 200, "OK", headers, ByteArrayInputStream(body)
        )
    }

    /**
     * Mirrors reader/epub.py:media_type closely enough for a browser.
     *
     * The xhtml/html distinction is the one that matters and the one that has gone
     * wrong before: a chapter served as the wrong type renders blank, and because
     * the iframe can answer from the tab's own memory cache, it goes on rendering
     * blank after the fault is fixed.
     */
    private fun mediaType(name: String, body: ByteArray): String {
        val n = name.lowercase().substringAfterLast('.', "")
        return when (n) {
            "xhtml", "xht" -> "application/xhtml+xml"
            "html", "htm" -> "text/html"
            "css" -> "text/css"
            "js" -> "application/javascript"
            "json" -> "application/json"
            "xml", "ncx", "opf" -> "application/xml"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "gif" -> "image/gif"
            "svg" -> "image/svg+xml"
            "webp" -> "image/webp"
            "woff" -> "font/woff"
            "woff2" -> "font/woff2"
            "ttf" -> "font/ttf"
            "otf" -> "font/otf"
            "mp3" -> "audio/mpeg"
            "m4a" -> "audio/mp4"
            else -> if (looksLikeText(body)) "text/plain" else "application/octet-stream"
        }
    }

    private fun looksLikeText(body: ByteArray): Boolean {
        val n = minOf(body.size, 512)
        for (i in 0 until n) if (body[i].toInt() == 0) return false
        return true
    }
}
