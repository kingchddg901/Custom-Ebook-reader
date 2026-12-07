package house.bookreader

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import org.apache.commons.compress.archivers.zip.ZipFile
import java.io.Closeable
import java.io.FileInputStream
import java.util.ArrayDeque

/**
 * The folder of books, reached through the Storage Access Framework.
 *
 * WHY SAF AND NOT A PATH. Android will not hand out a filesystem path for a folder
 * you pick; it hands out a document URI and a descriptor. The alternatives were the
 * app's own private folder -- no permission needed and `java.io.File` all the way,
 * but hidden from a PC over USB since Android 11 and deleted when the app is
 * uninstalled, which is a poor way to lose 1.7 GB -- or the legacy storage
 * permission, which depends on which side of the scoped-storage change the phone is
 * on. This way works the same on every version and survives a reinstall.
 *
 * WHY THE ZIP IS NOT COPIED. `java.util.zip.ZipFile` takes a File and nothing else,
 * so the obvious reading of SAF is "copy the book somewhere I can open it". Across
 * 1,150 books that is the whole library again. A descriptor does give a
 * `FileChannel`, which is a `SeekableByteChannel`, which Commons Compress's ZipFile
 * accepts -- so the book is read in place, by byte range, and the six faces inside
 * it are STORED precisely so that costs nothing.
 */
class Shelf(private val ctx: Context, val treeUri: Uri) {

    companion object {
        /** Where tools/embed_surfaces.py puts the six faces inside each book. A
         *  read from here is one small entry from a book nothing else will ask
         *  about again, which is why it does not go through the cache. */
        const val INSIDE = "bookreader/"
    }

    /** Relative path inside the folder, in the catalogue's own spelling, to its URI. */
    private var files: Map<String, Uri> = emptyMap()

    val count: Int get() = files.size

    /**
     * Walk the folder once and remember where everything is.
     *
     * One query per directory rather than DocumentFile.listFiles(), which issues one
     * per FILE and turns a 1,150-book library into thousands of round trips through
     * the content resolver.
     *
     * The result is cached by the caller, because this is the only slow thing the app
     * does and doing it at every launch would be the first thing you noticed.
     */
    fun scan(onProgress: (Int) -> Unit = {}): Int {
        val found = HashMap<String, Uri>(2048)
        val root = DocumentsContract.getTreeDocumentId(treeUri)
        val queue = ArrayDeque<Pair<String, String>>()   // documentId, path so far
        queue.add(root to "")
        val cols = arrayOf(
            DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE,
        )
        while (queue.isNotEmpty()) {
            val (docId, prefix) = queue.removeFirst()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, docId)
            ctx.contentResolver.query(children, cols, null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val id = c.getString(0)
                    val name = c.getString(1) ?: continue
                    val mime = c.getString(2)
                    val path = if (prefix.isEmpty()) name else "$prefix/$name"
                    if (mime == DocumentsContract.Document.MIME_TYPE_DIR) {
                        queue.add(id to path)
                    } else {
                        found[key(path)] =
                            DocumentsContract.buildDocumentUriUsingTree(treeUri, id)
                        if (found.size % 100 == 0) onProgress(found.size)
                    }
                }
            }
        }
        synchronized(this) { files = found }
        onProgress(found.size)
        return found.size
    }

    fun restore(map: Map<String, Uri>) {
        synchronized(this) { files = map }
    }

    fun snapshot(): Map<String, Uri> = synchronized(this) { HashMap(files) }

    fun uriFor(rel: String): Uri? = synchronized(this) { files[key(rel)] }

    fun has(rel: String): Boolean = uriFor(rel) != null

    /**
     * Windows wrote the catalogue, so its `rel` paths carry backslashes; Android's
     * document names never do. Case is folded too: the library lives on NTFS, where
     * two names differing only in case cannot both exist, so folding can lose
     * nothing here and saves a book going missing over a capital letter.
     */
    private fun key(rel: String) = rel.replace('\\', '/').lowercase()

    // ---- reading inside a book ------------------------------------------------

    /** An open book. Close it, or the descriptor leaks. */
    class Open(
        val zip: ZipFile,
        private val stream: FileInputStream,
        private val pfd: android.os.ParcelFileDescriptor,
    ) : Closeable {
        override fun close() {
            runCatching { zip.close() }
            runCatching { stream.close() }
            runCatching { pfd.close() }
        }
    }

    private fun openBook(rel: String): Open? {
        val uri = uriFor(rel) ?: return null
        return try {
            val pfd = ctx.contentResolver.openFileDescriptor(uri, "r") ?: return null
            val stream = FileInputStream(pfd.fileDescriptor)
            val zip = ZipFile.builder().setSeekableByteChannel(stream.channel).get()
            Open(zip, stream, pfd)
        } catch (_: Exception) {
            null
        }
    }

    // Reading one chapter asks for the document, then its stylesheet, then its
    // images -- a dozen requests against the same archive in a second. Re-reading
    // the central directory for each would be the difference between a page turn
    // and a pause, so the last two books stay open. Two, not one: the shelf
    // prefetches faces from books other than the one you are reading.
    private val cache = LinkedHashMap<String, Open>(4, 0.75f, true)
    private val cacheLimit = 2

    private fun <T> withBook(rel: String, body: (ZipFile) -> T?): T? {
        val k = key(rel)
        // Opened OUTSIDE the lock. Doing it inside meant every reader queued behind
        // one descriptor open, and on the shelf that is one queue 1,150 long.
        var open = synchronized(cache) { cache[k] }
        var spare: Open? = null
        if (open == null) {
            val fresh = openBook(rel) ?: return null
            synchronized(cache) {
                val raced = cache[k]
                if (raced != null) {
                    open = raced
                    spare = fresh          // someone else got there first
                } else {
                    cache[k] = fresh
                    open = fresh
                    while (cache.size > cacheLimit) {
                        val oldest = cache.keys.first()
                        if (oldest == k) break
                        spare = cache.remove(oldest)
                    }
                }
            }
            spare?.close()
        }
        val book = open ?: return null
        return synchronized(book) {
            try {
                body(book.zip)
            } catch (_: Exception) {
                null
            }
        }
    }

    /**
     * One member of a book, by its exact name inside the archive.
     *
     * A FACE IS NOT CACHED, and that is the point. The reading view asks the same
     * book for a chapter, then its stylesheet, then its images -- all locality, so
     * keeping it open is worth it. The shelf asks 1,150 DIFFERENT books for one
     * small entry each, where a two-book cache has nothing to hit and does active
     * harm: every arrival evicted somebody, and eviction CLOSES a ZipFile another
     * thread is reading, which throws, which is caught, which is a blank spine. On
     * six books it mostly fitted; on the whole library every spine came out empty
     * and nothing was logged anywhere.
     *
     * Open, read the one entry, close. No shared state, nothing to evict, and the
     * requests run concurrently instead of single file behind a lock.
     */
    fun member(rel: String, name: String): ByteArray? =
        if (name.startsWith(INSIDE)) once(rel, name) else withBook(rel) { zip ->
            val entry = zip.getEntry(name) ?: return@withBook null
            zip.getInputStream(entry).use { it.readBytes() }
        }

    private fun once(rel: String, name: String): ByteArray? {
        val open = openBook(rel) ?: return null
        return try {
            val entry = open.zip.getEntry(name) ?: return null
            open.zip.getInputStream(entry).use { it.readBytes() }
        } catch (_: Exception) {
            null
        } finally {
            open.close()
        }
    }

    fun names(rel: String): List<String>? = withBook(rel) { zip ->
        zip.entries.toList().map { it.name }
    }

    fun closeAll() {
        synchronized(cache) {
            cache.values.forEach { it.close() }
            cache.clear()
        }
    }
}
