package house.bookreader

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.WebChromeClient
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.io.BufferedReader
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException

class MainActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private lateinit var splash: LinearLayout
    private lateinit var note: TextView
    private lateinit var store: Store
    private lateinit var routes: Routes

    private var shelf: Shelf? = null
    private var catalogue: Catalogue? = null

    private val io = Executors.newSingleThreadExecutor()
    private val prefs by lazy { getSharedPreferences("bookreader", Context.MODE_PRIVATE) }

    private val pick = registerForActivityResult(
        ActivityResultContracts.OpenDocumentTree()
    ) { uri -> if (uri != null) adopt(uri) }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        store = Store(this)
        buildUi()

        routes = Routes(assets, { catalogue }, { shelf }, store, deviceId())
        routes.onReadersChanged = { syncIfItCan(forced = true) }

        web.webChromeClient = AnswersTheDialogs()

        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(
                view: WebView, request: WebResourceRequest,
            ): WebResourceResponse? = routes.handle(request)

            override fun onPageFinished(view: WebView, url: String) {
                splash.visibility = View.GONE
                web.visibility = View.VISIBLE
            }
        }

        val remembered = prefs.getString("tree", null)
        if (remembered != null) open(Uri.parse(remembered))
        else say(getString(R.string.no_folder))
    }

    // ---- the folder --------------------------------------------------------

    private fun adopt(uri: Uri) {
        // Without taking the grant persistably, the folder is forgotten the moment
        // the process dies -- and being asked to find your library again on every
        // cold start is the kind of thing that makes an app not worth opening.
        runCatching {
            contentResolver.takePersistableUriPermission(
                uri, Intent.FLAG_GRANT_READ_URI_PERMISSION
            )
        }
        prefs.edit().putString("tree", uri.toString()).remove("files").apply()
        open(uri)
    }

    private fun open(uri: Uri) {
        say("Opening the folder…")
        offTheMainThread {
            val s = Shelf(this, uri)
            // The walk is the only slow thing here, so the map is kept between
            // launches. Whether it is still TRUE is checked below, against the
            // catalogue, rather than assumed.
            val cached = prefs.getString("files", null)
            val restored = cached?.let { runCatching { decodeMap(it) }.getOrNull() }
            var walked = false
            if (restored != null && restored.isNotEmpty()) {
                s.restore(restored)
            } else {
                walk(s)
                walked = true
            }

            val text = readCatalogue(s)
            if (text == null) {
                runOnUiThread { say(getString(R.string.no_catalogue)) }
                return@offTheMainThread
            }
            val cat = runCatching { Catalogue.parse(text) }.getOrNull()
            if (cat == null) {
                runOnUiThread { say("catalogue.json is there but could not be read.") }
                return@offTheMainThread
            }
            if (cat.format != Catalogue.SUPPORTED_FORMAT) {
                runOnUiThread {
                    say("That catalogue.json is format ${cat.format}; this app reads " +
                        "${Catalogue.SUPPORTED_FORMAT}. Export it again, or update the app.")
                }
                return@offTheMainThread
            }
            // THE KEPT MAP CAN BE A LIE, and this is how it showed: the folder was
            // filled with the whole library while the app was pointed at it, so it
            // was never re-picked and never re-walked. The catalogue said 1,150
            // books and the shelf drew 1,150 spines -- the geometry all comes from
            // the catalogue -- but only the six files the old map knew about could
            // be opened, so every other spine was blank. Nothing errored.
            //
            // The catalogue is the authority on what should be there, so ask it. A
            // map that cannot find a book the catalogue names is stale, and the
            // answer is to walk again, once.
            var missing = cat.relById.count { !s.has(it.value) }
            if (missing > 0 && !walked) {
                runOnUiThread { say("$missing books are not where they were. Looking again…") }
                walk(s)
                missing = cat.relById.count { !s.has(it.value) }
            }

            shelf = s
            catalogue = cat
            runOnUiThread {
                // Most of them absent is not a stale map, it is the wrong folder,
                // and a shelf of blank spines is a worse answer than saying so.
                if (missing > cat.size / 2) {
                    say("Only ${cat.size - missing} of ${cat.size} books are in this " +
                        "folder. It looks like the wrong one — choose the folder " +
                        "that has catalogue.json beside the shelves.")
                    return@runOnUiThread
                }
                say("${cat.size} books, ${s.count} files in the folder" +
                    if (missing > 0) ", $missing not found" else "")
                web.loadUrl(Routes.START)
                // Now that there is a catalogue there is an address in it. First
                // run of the day is the one that matters: it is where the phone
                // learns who the readers are, before anything has been saved
                // against a reader the desktop has never heard of.
                syncIfItCan(forced = false)
            }
        }
    }

    /** Walk the folder and keep the result. The only slow thing the app does. */
    private fun walk(s: Shelf) {
        runOnUiThread { say("Looking through the folder…") }
        s.scan { n -> runOnUiThread { say("Found $n files…") } }
        prefs.edit().putString("files", encodeMap(s.snapshot())).apply()
    }

    /** catalogue.json sits beside the books, at the top of the folder you picked. */
    private fun readCatalogue(s: Shelf): String? {
        val uri = s.uriFor(Catalogue.NAME) ?: return null
        return runCatching {
            contentResolver.openInputStream(uri)?.use { ins ->
                BufferedReader(ins.reader(Charsets.UTF_8)).readText()
            }
        }.getOrNull()
    }

    private fun encodeMap(m: Map<String, Uri>): String {
        val o = JSONObject()
        m.forEach { (k, v) -> o.put(k, v.toString()) }
        return o.toString()
    }

    private fun decodeMap(s: String): Map<String, Uri> {
        val o = JSONObject(s)
        val out = HashMap<String, Uri>(o.length())
        val keys = o.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            out[k] = Uri.parse(o.getString(k))
        }
        return out
    }

    /**
     * This app's own device id, minted once.
     *
     * Thirty-two hex characters, because that is what reader/server.py's device()
     * accepts as a cookie -- so when sync arrives the desktop files these positions
     * under a device of their own rather than minting a new one every launch.
     */
    private fun deviceId(): String {
        prefs.getString("device", null)?.let { return it }
        val id = UUID.randomUUID().toString().replace("-", "")
        prefs.edit().putString("device", id).apply()
        return id
    }

    // ---- the window --------------------------------------------------------

    private fun buildUi() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(getColor(R.color.page_bg))
        }

        splash = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 96, 48, 48)
        }
        note = TextView(this).apply {
            setTextColor(getColor(R.color.ink))
            textSize = 16f
        }
        val button = Button(this).apply {
            text = getString(R.string.pick_folder)
            setOnClickListener { pick.launch(null) }
        }
        splash.addView(note)
        splash.addView(button)

        web = WebView(this).apply {
            visibility = View.GONE
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            // Nothing here reads a file: URL, and saying so removes the one way a
            // book's own markup could reach outside the archive it came in.
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.setSupportMultipleWindows(false)
            settings.mediaPlaybackRequiresUserGesture = true
            setBackgroundColor(getColor(R.color.page_bg))
        }
        installPostShim()

        root.addView(splash, ViewGroup.LayoutParams(-1, -2))
        root.addView(web, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(root)
        fitBetweenTheSystemBars(root)
        WebView.setWebContentsDebuggingEnabled(true)
    }


    override fun onResume() {
        super.onResume()
        // Coming back to the app is exactly when the desk may have moved on without
        // us. Throttled, because switching apps is not a request to sync.
        if (catalogue != null) syncIfItCan(forced = false)
    }

    /**
     * Reconcile with the desktop, if there is one and it can be seen.
     *
     * Silent on failure, by design. Being off the wifi is the condition this app was
     * built for -- it is the whole reason the books are in the folder rather than on
     * the other end of a cable -- so "could not reach the desktop" is not news and
     * saying it on every launch would train you to ignore the one time it matters.
     * Arriving places are worth a word; so is a reader the desktop does not know,
     * because that one will not fix itself.
     */
    private fun syncIfItCan(forced: Boolean) {
        val base = catalogue?.server.orEmpty()
        if (base.isEmpty()) return
        val now = System.currentTimeMillis()
        val last = prefs.getLong("synced", 0L)
        if (!forced && now - last < SYNC_EVERY_MS) return
        prefs.edit().putLong("synced", now).apply()
        offTheMainThread {
            val r = Sync.run(base, store, deviceId())
            runOnUiThread {
                r.note?.let { toast(it) }
                if (!r.ok) {
                    // Only the answers that are about THIS setup, never "not
                    // reachable": that one is the ordinary case.
                    r.why?.takeIf { it != "not reachable" }?.let { toast(it) }
                    return@runOnUiThread
                }
                if (r.pulled > 0) {
                    toast("${r.pulled} place(s) arrived from the desktop")
                    // Only the shelf, and only when it is what is on screen. A
                    // reload in the middle of a chapter would throw away the page
                    // you are looking at to tell you about one you are not.
                    val here = web.url.orEmpty()
                    if (here.endsWith("/shelf") || here.endsWith("/")) web.reload()
                }
            }
        }
    }

    /**
     * Answer the three dialogs the pages open, because a WebView does not.
     *
     * With no WebChromeClient, `alert` is silent, `confirm` returns false and
     * `prompt` returns null -- straight away, with nothing drawn. Every action the
     * pages put behind one therefore did nothing at all on the phone: renaming a
     * reader, adding one, removing one, clearing the whole continue row and
     * clearing a single card. Five of them, and `alert` being silent too meant
     * even the failures said nothing. Only "choose" worked, being the one reader
     * action with no dialog in front of it.
     *
     * The pages are not the place to fix this. `web/` ships into the APK
     * unchanged so that there is one reader and not two, and the desktop's
     * dialogs work; what is missing is on this side.
     *
     * Every path must reach `confirm` or `cancel` on the result, including the
     * back button and a tap outside -- the JavaScript that called is blocked
     * until one of them arrives, so a dismissal that answers neither hangs the
     * page for good.
     */
    private inner class AnswersTheDialogs : WebChromeClient() {

        override fun onJsAlert(
            view: WebView?, url: String?, message: String?, result: JsResult,
        ): Boolean {
            AlertDialog.Builder(this@MainActivity)
                .setMessage(message.orEmpty())
                .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
                .setOnCancelListener { result.cancel() }
                .show()
            return true
        }

        override fun onJsConfirm(
            view: WebView?, url: String?, message: String?, result: JsResult,
        ): Boolean {
            AlertDialog.Builder(this@MainActivity)
                .setMessage(message.orEmpty())
                .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
                .setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
                .setOnCancelListener { result.cancel() }
                .show()
            return true
        }

        override fun onJsPrompt(
            view: WebView?, url: String?, message: String?, defaultValue: String?,
            result: JsPromptResult,
        ): Boolean {
            val field = EditText(this@MainActivity).apply {
                setText(defaultValue.orEmpty())
                setSelection(text.length)
            }
            AlertDialog.Builder(this@MainActivity)
                .setMessage(message.orEmpty())
                .setView(field)
                .setPositiveButton(android.R.string.ok) { _, _ ->
                    result.confirm(field.text.toString())
                }
                .setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
                .setOnCancelListener { result.cancel() }
                .show()
            return true
        }
    }

    /**
     * Hand work to the background thread, or drop it if there is no longer one.
     *
     * onDestroy shuts the pool down, and work is handed to it from four places:
     * opening the folder, onResume, the catalogue finishing its walk -- a
     * callback that can already be sitting on the main queue when the activity
     * goes away -- and a readers POST, which arrives on the WebView's own
     * thread. So whether the pool is alive cannot be *asked* safely from all of
     * them, only answered. Submitting to a dead one throws, and that took the
     * app down on the first launch after an update: the launch that destroys
     * and recreates the activity.
     *
     * Dropping the work is right rather than merely safe. Nothing submitted
     * here outlives the activity usefully -- a sync runs again next launch, and
     * a folder walk has no shelf left to draw.
     */
    private fun offTheMainThread(job: Runnable): Boolean =
        try {
            io.execute(job)
            true
        } catch (gone: RejectedExecutionException) {
            false
        }

    private fun toast(msg: String) =
        Toast.makeText(this, msg, Toast.LENGTH_LONG).show()

    override fun onDestroy() {
        shelf?.closeAll()
        io.shutdownNow()
        super.onDestroy()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web.visibility == View.VISIBLE && web.canGoBack()) web.goBack()
        else @Suppress("DEPRECATION") super.onBackPressed()
    }

    private fun say(msg: String) {
        note.text = msg
        splash.visibility = View.VISIBLE
    }

    /**
     * Keep the reader out from under the status bar and the gesture bar.
     *
     * targetSdk 36 means the window is edge-to-edge whether you ask for it or not --
     * android:fitsSystemWindows and the old statusBarColor attribute are both
     * ignored -- so a view that does nothing about insets is drawn BEHIND the system
     * bars. The top chip row was sliced in half by the clock, and the footer's page
     * count sat under the gesture pill.
     *
     * The padding goes on the root rather than the WebView so the dark background
     * still fills the bars' strips: content clear of them, colour behind them. The
     * display cutout is included, because a notch is the same problem in a different
     * place and a phone with one is not an edge case.
     */
    private fun fitBetweenTheSystemBars(root: View) {
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            // Consumed: nothing below needs them, and passing them on means the
            // WebView pads itself as well and the gap is counted twice.
            WindowInsetsCompat.CONSUMED
        }
        ViewCompat.requestApplyInsets(root)
    }

    /**
     * Teach fetch() to carry a POST body where this app can read it.
     *
     * shouldInterceptRequest is handed a request with NO BODY. There is no method
     * on WebResourceRequest that exposes one and there never has been, so a POST
     * from the pages arrives as a path and a method and nothing else -- every saved
     * position, bookmark and setting silently empty. That is the single sharpest
     * edge in running the desktop's own pages unchanged, and it is worth naming
     * because the failure is quiet: the reader would look like it was working.
     *
     * So the body is appended to the URL on the way out and read back off it in
     * Routes.post. The method stays POST, which keeps the two sides' route tables
     * the same shape. Injected from here rather than written into web/, because
     * web/ belongs to the desktop and the claim this whole app rests on is that it
     * runs those bytes and not a copy of them.
     *
     * Scoped to this app's own origin, so it cannot touch a page from anywhere else.
     */
    private fun installPostShim() {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            // Pre-2021 WebViews. Reading still works; saving a position does not,
            // and saying so beats a reader that quietly forgets your place.
            say("This phone's WebView is too old to save your place. Update " +
                "Android System WebView and reopen.")
            return
        }
        WebViewCompat.addDocumentStartJavaScript(web, SHIM, setOf(Routes.ORIGIN))
    }

    companion object {
        /** Switching apps is not a request to sync; coming back after a while is. */
        private const val SYNC_EVERY_MS = 60_000L

        private val SHIM = """
            (function () {
              function ours(url) {
                return typeof url === "string" && url.indexOf("/api/") === 0;
              }
              function moved(url, body) {
                var sep = url.indexOf("?") < 0 ? "?" : "&";
                return url + sep + "body=" + encodeURIComponent(body == null ? "{}" : body);
              }
              var real = window.fetch;
              window.fetch = function (input, init) {
                try {
                  var url = (typeof input === "string") ? input : (input && input.url);
                  var opts = init || {};
                  var method = (opts.method ||
                                (typeof input !== "string" && input && input.method) ||
                                "GET").toUpperCase();
                  var body = opts.body;
                  if (method === "POST" && ours(url) &&
                      (body == null || typeof body === "string")) {
                    return real.call(this, moved(url, body), opts);
                  }
                } catch (e) { /* fall through to the real one */ }
                return real.apply(this, arguments);
              };

              // The page saves immediately on pagehide and when the app goes to the
              // background, and it sends those with sendBeacon because a fetch from
              // those handlers can be cancelled. That send did not pass through the
              // wrapper above, so it reached the route table carrying no body at all
              // and the position was stored as spine 0, offset 0 -- zeros written
              // over a real place, every time the app was put down. The payload is a
              // string rather than a Blob exactly so this can rewrite the URL before
              // sendBeacon returns; a Blob cannot be read synchronously.
              var beacon = navigator.sendBeacon &&
                           navigator.sendBeacon.bind(navigator);
              if (beacon) {
                navigator.sendBeacon = function (url, data) {
                  try {
                    if (ours(url)) {
                      if (data == null || typeof data === "string") {
                        return beacon(moved(url, data), null);
                      }
                      if (data && typeof data.text === "function") {
                        // Readable, but not before we must answer. Send it the long
                        // way rather than let it arrive empty; `real` and not the
                        // wrapper, which would append a second body parameter.
                        data.text().then(function (s) {
                          real.call(window, moved(url, s),
                                    { method: "POST", keepalive: true });
                        });
                        return true;
                      }
                    }
                  } catch (e) { /* fall through to the real one */ }
                  return beacon.apply(navigator, arguments);
                };
              }
            })();
        """.trimIndent()
    }
}
