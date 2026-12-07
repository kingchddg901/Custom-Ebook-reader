"""The HTTP server.

Binds 127.0.0.1 by default, so nothing on the network can see it. LAN mode and the
passcode arrive in step 6; the hook is here and fails closed.

Threaded, because a shelf asks for many covers at once. epub.open_epub shares parsed
structure across threads and always reopens the file for byte reads, since one ZipFile
object is not safe for concurrent reads.
"""
import http.server
import json
import mimetypes
import os
import posixpath
import socket
import sys
import threading
import time
import urllib.parse

from . import (auth, candidates, config, covers, db as dbmod, epub, intake, library,
               strings, surfaces)

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/webp", ".webp")

RESOURCE_REV = "2"   # bump when the serving logic for book resources changes
STATE = {}          # cfg, db, index, lock


def log(msg):
    print(msg, flush=True)


def access_log(msg):
    """Record something a client on the network did.

    Loopback is you at the keyboard and stays silent -- one line per cover request is
    exactly the noise that made me switch request logging off to begin with. A client
    from anywhere else is rare and interesting, so it goes to a file as well as the
    console. When a phone cannot connect, the only question worth answering first is
    whether its packets ever arrived, and that question cannot be answered after the
    fact unless something wrote it down.
    """
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        p = (STATE.get("cfg") or {}).get("_paths", {}).get("state")
        if p:
            with open(os.path.join(p, "access.log"), "a", encoding="utf-8") as fh:
                print(line, file=fh)
    except OSError:
        pass        # a diagnostic that can break the server is worse than no diagnostic


def _utf8_console():
    """The Windows console defaults to a legacy code page, which turns the report's
    separators into question marks. Harmless, but a log you cannot read is a log you
    stop reading."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def lan_ip():
    """The address other devices would use. No packet leaves the machine: connecting a
    UDP socket only picks a route."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def rescan():
    cfg, db = STATE["cfg"], STATE["db"]
    t0 = time.time()
    idx = library.scan(cfg, db)
    idx["by_id"] = {b["id"]: b for b in idx["books"]}
    idx["scanned_in"] = round(time.time() - t0, 2)
    idx["scanned_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    STATE["index"] = idx
    return idx


def intake_roots(cfg):
    """Folders the intake page may list books from. -> [existing absolute path, ...]

    A short, explicit list rather than the whole disk. The picking route is a read of
    someone's filesystem over HTTP, and even on a personal machine the honest shape of
    that is a few named places. Downloads is the default because that is where books
    arrive. Non-existent entries are dropped rather than reported: a configured folder
    that is not there is not a problem to solve, it is just not a place to look.
    """
    raw = cfg.get("intake_roots") or []
    if isinstance(raw, str):
        raw = [raw]
    out = []
    for r in raw:
        p = os.path.abspath(os.path.expanduser(os.path.expandvars(str(r))))
        if os.path.isdir(p) and p not in out:
            out.append(p)
    return out


def safe_static(root, rel):
    """A file under root, or None. Rejects anything that resolves outside it."""
    rel = urllib.parse.unquote(rel).lstrip("/")
    if not rel or "\x00" in rel:
        return None
    p = os.path.normpath(os.path.join(root, rel.replace("/", os.sep)))
    if os.path.commonpath([os.path.abspath(p), os.path.abspath(root)]) != \
            os.path.abspath(root):
        return None
    return p if os.path.isfile(p) else None


def book_payload(book, e):
    """Everything the reader needs to open a book: the spine in reading order, and a
    chapter list (synthesised from the spine when the book has no usable NCX).

    A module-level function rather than part of the handler because the phone build
    cannot run this server and has to be handed the same answer, precomputed. There
    is no Kotlin port of Epub.chapters() and there should never be one -- it is four
    hundred lines of heuristics earned against real books -- so the desktop works it
    out once and tools/export_catalogue.py writes it down. That only holds while
    there is ONE definition of the answer: two would agree on the day they were
    written and quietly stop agreeing afterwards, and the symptom would be a chapter
    menu that is right on the desk and wrong in your hand.
    """
    base = "/book/%s/res/" % book["id"]
    chapters, from_ncx = e.chapters()
    return {
        "id": book["id"],
        "title": book["title"], "author": book["author"],
        "series": book["series"], "order": book["order"],
        # The revision rides in the URL, not only the ETag. A no-cache header makes
        # the browser revalidate, but an iframe pointed at a URL already in the TAB'S
        # MEMORY CACHE can reuse it without asking the server at all -- which is how
        # a fixed chapter kept rendering blank from a copy served under the old
        # content type. A different URL cannot be answered from the old entry.
        # Each document's hash travels with it. A saved position carries the hash
        # of the document it was taken in, so a book that has been re-converted or
        # had its watermarks stripped is DETECTED rather than silently restoring you
        # to a character offset that now lands in the wrong chapter.
        # `type` is here for the phone, which cannot work it out. media_type() reads
        # the OPF's declared media-type AND tests the body for well-formed XML, and
        # neither is knowable from the file extension: these books' chapters are
        # named .html and are served as application/xhtml+xml. Guessing from the
        # extension instead sent them as text/html, and with no DOCTYPE that is
        # QUIRKS MODE, where documentElement.scrollLeft silently does nothing while
        # scrollWidth still reports -- the page counter advanced and the text never
        # moved. media_type's own docstring records the worse half: 19% of documents
        # carry a self-closing tag the HTML parser misreads into a blank chapter.
        "spine": [{"i": i, "url": f"{base}{n}?r={RESOURCE_REV}",
                   "hash": e.doc_hash(i), "type": e.media_type(n)}
                  for i, n in enumerate(e.spine)],
        # The fragment travels to the client: several chapters can share one
        # document, and without the anchor they would all open at its top.
        "chapters": [{"label": c["label"] or f"Part {c['spine'] + 1}",
                      "spine": c["spine"], "frag": c["frag"],
                      "depth": c["depth"], "i": i}
                     for i, c in enumerate(chapters)],
        "chapters_from_toc": from_ncx,
        "cover": book["cover"],
    }


def report_payload(index):
    """What GET /api/report answers: the scan's own report, plus `lines`.

    Module-level for the same reason book_payload is, and the lesson arrived twice.
    The front page does `rep.lines[0]` without a guard, so a report WITHOUT that key
    throws inside the one try/catch that wraps the whole boot -- and the page then
    says "Could not reach the server", which is false and points at the network.

    tools/export_catalogue.py wrote `index["report"]` straight out, which is the
    report's raw form and not this endpoint's answer. On the phone that read as the
    server being down, in an app that has no server to be down. Exporting the INPUT
    to an endpoint instead of its OUTPUT is the whole class of fault; one definition
    per answer is the whole defence.
    """
    rep = dict(index["report"])
    rep["lines"] = library.report_lines(index["report"])
    return rep


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "BookReader"
    protocol_version = "HTTP/1.1"

    # ---- plumbing -----------------------------------------------------------

    def log_message(self, fmt, *args):
        # Loopback stays silent: one line per cover is noise. Anything that reached us
        # across the network is recorded, including the malformed-request lines that
        # BaseHTTPRequestHandler.log_error routes through here.
        if not auth.is_local(self.client_address[0]):
            access_log("  " + self.client_address[0] + " " + (fmt % args))

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        for c in ([self._set_cookie] if isinstance(getattr(self, "_set_cookie", None), str)
                  else (getattr(self, "_set_cookie", None) or [])):
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200, headers=None):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", headers)

    def _cookies(self):
        raw = self.headers.get("Cookie") or ""
        out = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    def _cookie(self, value):
        """Queue a Set-Cookie. Appends, because a response may carry more than one.

        Assigning to _set_cookie was enough while only device() ever set one. It is not
        now: unlocking from a browser that has no rdev yet sets the device cookie and
        then the auth token in the same response, and the second assignment dropped the
        first -- so that browser came back as a different device and left its settings
        behind on one that would never be seen again.
        """
        cur = getattr(self, "_set_cookie", None)
        self._set_cookie = ([cur] if isinstance(cur, str) else list(cur or [])) + [value]

    def device(self):
        """A per-browser id, so reading positions are per device. Set once, then kept."""
        import uuid
        c = self._cookies()
        did = c.get("rdev")
        if not did or len(did) != 32 or not all(ch in "0123456789abcdef" for ch in did):
            did = uuid.uuid4().hex
            self._cookie(f"rdev={did}; Path=/; Max-Age=63072000; "
                         "SameSite=Lax; HttpOnly")
        STATE["db"].touch_device(did, self.headers.get("User-Agent", "")[:300])
        return did

    def reader(self):
        """Who is reading, as against what they are reading on.

        A cookie like the device id, but CHOSEN rather than minted: `rwho` holds the id
        of a row in `readers`, put there by the picker. That distinction is the point of
        readers at all -- a device id is a cookie jar, and this box has minted 452 of
        them, a fresh one every time the server was reached on a different address or in
        a private window. A person is not any of those things.

        Returns None when there is more than one reader and this browser has not said
        which, because then there is no answer to guess at and guessing would file
        someone's place under someone else's name. The interface asks instead; every
        route that needs a reader treats None as "ask", never as "the first one".
        """
        db = STATE["db"]
        want = self._cookies().get("rwho", "")
        if want and db.one("SELECT 1 FROM readers WHERE id=?", (want,)):
            return want
        rid = dbmod.ensure_reader(db)
        if rid:
            self._cookie(f"rwho={rid}; Path=/; Max-Age=63072000; "
                         "SameSite=Lax; HttpOnly")
        return rid

    # ---- routing ------------------------------------------------------------

    def do_GET(self):
        self._set_cookie = None
        try:
            self.route()
        except BrokenPipeError:
            pass
        except Exception as ex:
            log(f"! {self.path}: {type(ex).__name__}: {ex}")
            try:
                self._send(500, f"{type(ex).__name__}: {ex}")
            except OSError:
                pass

    do_HEAD = do_GET

    def client(self):
        return self.client_address[0] if self.client_address else ""

    def locked_out(self, path):
        """True when this request must be turned away at the door.

        Loopback is never challenged -- you are at the keyboard. The unlock page and the
        two files it needs are always served, or there would be no way in.
        """
        cfg = STATE["cfg"]
        if not auth.required(cfg, self.client()):
            return False
        if path in ("/unlock", "/api/unlock", "/static/app.css", "/static/strings.js"):
            return False
        return not auth.valid(cfg, self._cookies().get(auth.COOKIE, ""), self.device())

    def cross_site(self):
        """True when a mutating request was driven from another site.

        The passcode answers "may this device be here at all". It cannot answer this:
        a browser that holds a valid cookie sends it on a request another page caused,
        so a page open in any tab could post to this server and be obeyed. Nothing
        stopped that -- no token, no header requirement -- and because the upload
        endpoints take a raw body with any content type, such a post is a SIMPLE
        cross-origin request that needs no preflight to go through.

        Positive evidence only. A browser cannot omit `Origin` on a cross-origin fetch,
        nor `Sec-Fetch-Site` in any current browser, so their absence is not a browser
        at all -- it is curl, or one of the tools in tools/, which are expected to work
        and are kept out by the passcode gate instead. That fail-open is deliberate and
        is only safe BECAUSE of the pairing: this check alone keeps nobody out.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site:
            # same-origin, same-site and none (you typed the address) are all this site.
            return site == "cross-site"
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin.lower() == "null":
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        try:
            netloc = urllib.parse.urlsplit(origin).netloc.lower()
        except ValueError:
            return True
        return netloc != host

    def route(self):
        u = urllib.parse.urlsplit(self.path)
        path = posixpath.normpath(urllib.parse.unquote(u.path))
        self.device()

        if self.locked_out(path):
            if path.startswith("/api/"):
                return self._json({"ok": False, "locked": True}, 401)
            nxt = urllib.parse.quote(self.path, safe="")
            return self._send(302, b"", "text/plain",
                              {"Location": "/unlock?next=" + nxt})
        if path in ("/unlock", "/unlock/"):
            return self._file(os.path.join(config.WEB_DIR, "unlock.html"),
                              cache="no-store")

        if path in ("/", "/index.html", "/."):
            f = os.path.join(config.WEB_DIR, "index.html")
            return self._file(f, cache="no-store")
        if path.startswith("/static/"):
            f = safe_static(config.WEB_DIR, path[len("/static/"):])
            return self._file(f, cache="no-store") if f else self._send(404, strings.NOT_FOUND)
        if path.startswith("/fonts/"):
            f = safe_static(config.FONTS_DIR, path[len("/fonts/"):])
            return self._file(f, cache="public, max-age=31536000, immutable") if f \
                else self._send(404, strings.NOT_FOUND)
        if path in ("/covers", "/covers/"):
            return self._file(os.path.join(config.WEB_DIR, "covers.html"),
                              cache="no-store")
        if path in ("/intake", "/intake/"):
            return self._file(os.path.join(config.WEB_DIR, "intake.html"),
                              cache="no-store")
        if path in ("/read", "/read/"):
            return self._file(os.path.join(config.WEB_DIR, "read.html"),
                              cache="no-store")
        if path in ("/shelf", "/shelf/"):
            return self._file(os.path.join(config.WEB_DIR, "shelf.html"),
                              cache="no-store")
        if path == "/api/surfaces":
            return self._json(surfaces.summary(STATE["cfg"], STATE["index"]["books"]),
                              headers={"Cache-Control": "no-store"})
        if path.startswith("/surface/"):
            return self.api_surface(path[len("/surface/"):])
        if path.startswith("/api/book/"):
            return self.api_book(path[len("/api/book/"):])
        if path.startswith("/book/"):
            rest = path[len("/book/"):]
            book_id, _, inner = rest.partition("/res/")
            return self.api_resource(book_id, inner)
        if path == "/api/library":
            return self.api_library()
        if path == "/api/continue":
            return self.api_continue()
        if path == "/api/readers":
            return self.api_readers()
        if path == "/api/sync":
            return self.api_sync_get()
        if path == "/api/report":
            return self.api_report()
        if path.startswith("/api/position/"):
            return self.api_get_position(path[len("/api/position/"):])
        if path.startswith("/api/bookmarks/"):
            return self.api_get_bookmarks(path[len("/api/bookmarks/"):])
        if path == "/api/settings":
            did, rid = self.device(), self.reader()
            rows = STATE["db"].q(
                "SELECT key,value FROM settings WHERE device_id=? AND reader_id=?",
                (did, rid or ""))
            return self._json({r["key"]: json.loads(r["value"]) for r in rows},
                              headers={"Cache-Control": "no-store"})
        if path == "/api/candidates":
            return self._json(candidates.load(STATE["cfg"]),
                              headers={"Cache-Control": "no-store"})
        if path == "/api/intake":
            return self.api_intake()
        if path == "/api/intake/browse":
            return self.api_intake_browse(
                urllib.parse.parse_qs(u.query).get("dir", [""])[0])
        if path.startswith("/api/intake/") and path.endswith("/cover"):
            return self.api_intake_cover(path.split("/")[3])
        if path.startswith("/api/candidate/"):
            return self.api_candidate(path[len("/api/candidate/"):])
        if path.startswith("/api/embedded/"):
            return self.api_cover(path[len("/api/embedded/"):], any_size=True)
        if path.startswith("/api/cover/"):
            return self.api_cover(path[len("/api/cover/"):])
        return self._send(404, strings.NOT_FOUND)

    def do_POST(self):
        self._set_cookie = None
        try:
            u = urllib.parse.urlsplit(self.path)
            path = posixpath.normpath(urllib.parse.unquote(u.path))
            self.device()
            parts = path.strip("/").split("/")

            # The mutating side was never gated. locked_out() was called from route()
            # only, which serves GET and HEAD, so every POST here -- covers, verdicts,
            # candidate decisions, settings, positions, bookmarks, rescan -- answered
            # any device on the wifi without the passcode. The read side has always
            # been shut, which is what made it invisible: the shelf asked for a
            # passcode and the writes did not.
            #
            # locked_out() already exempts /api/unlock, or there would be no way to
            # hand over the passcode and no way back in.
            if self.locked_out(path):
                return self._json({"ok": False, "locked": True}, 401)
            if self.cross_site():
                return self._json({"ok": False, "reason": "cross-site"}, 403)

            if path == "/api/unlock":
                addr = self.client()
                ok, wait = auth.throttle(addr)
                if not ok:
                    log(f"! too many unlock attempts from {addr}; waiting {wait}s")
                    return self._json({"ok": False, "wait": wait}, 429)
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4096:
                    return self._send(413, strings.BAD_REQUEST)
                given = json.loads(self.rfile.read(n) or b"{}").get("passcode", "")
                if not auth.check_passcode(STATE["cfg"], given):
                    auth.record_failure(addr)
                    log(f"! wrong passcode from {addr}")
                    return self._json({"ok": False}, 403)
                auth.clear(addr)
                did = self.device()
                tok = auth.issue(STATE["cfg"], did)
                log(f"unlocked by {addr}")
                self._cookie(f"{auth.COOKIE}={tok}; Path=/; "
                             f"Max-Age={auth.LIFETIME}; SameSite=Lax; HttpOnly")
                return self._json({"ok": True})

            if len(parts) == 3 and parts[0] == "api" and parts[1] == "readers":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4096:
                    return self._send(413, strings.BAD_REQUEST)
                return self._readers_post(
                    parts[2], json.loads(self.rfile.read(n) or b"{}"))

            if path == "/api/continue/clear":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4096:
                    return self._send(413, strings.BAD_REQUEST)
                return self.api_forget_reading(
                    json.loads(self.rfile.read(n) or b"{}"))

            # Bigger than any other body here: a phone coming back onto the wifi after
            # a fortnight away pushes every place it saved while it was gone.
            if path == "/api/sync":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4 * 1024 * 1024:
                    return self._send(413, strings.BAD_REQUEST)
                return self.api_sync_post(json.loads(self.rfile.read(n) or b"{}"))

            # Position saves arrive constantly, including from sendBeacon as a tab is
            # being killed, so they are cheap and never block.
            if path.startswith("/api/position/"):
                book_id = path[len("/api/position/"):]
                if book_id not in STATE["index"]["by_id"]:
                    return self._send(404, strings.UNKNOWN_BOOK)
                n = int(self.headers.get("Content-Length") or 0)
                if n > 8192:
                    return self._send(413, strings.BAD_REQUEST)
                return self._json(self._save_position(book_id, self.rfile.read(n)))

            if path.startswith("/api/bookmarks/"):
                book_id = path[len("/api/bookmarks/"):]
                if book_id not in STATE["index"]["by_id"]:
                    return self._send(404, strings.UNKNOWN_BOOK)
                n = int(self.headers.get("Content-Length") or 0)
                if n > 16384:
                    return self._send(413, strings.BAD_REQUEST)
                d = json.loads(self.rfile.read(n) or b"{}")
                rid = self.reader()
                if rid is None:
                    return self._json({"ok": False, "pick": True})
                cur = STATE["db"].run(
                    "INSERT INTO bookmarks(book_id,reader_id,spine_index,char_offset,"
                    "doc_hash,snippet,note,created) VALUES(?,?,?,?,?,?,?,?)",
                    (book_id, rid,
                     int(d.get("spine", 0)), max(0, int(d.get("offset", 0))),
                     str(d.get("hash", ""))[:32], str(d.get("snippet", ""))[:300],
                     str(d.get("note", ""))[:500], dbmod.now()))
                return self._json({"ok": True, "id": cur.lastrowid})

            if len(parts) == 4 and parts[0] == "api" and parts[1] == "bookmark"                     and parts[3] == "delete":
                # Scoped to the reader: a bookmark is private to the person who made
                # it, so being able to read only your own and delete anyone's would be
                # a gap you could not even see from the interface.
                cur = STATE["db"].run(
                    "DELETE FROM bookmarks WHERE id=? AND reader_id=?",
                    (int(parts[2]), self.reader() or ""))
                return self._json({"ok": cur.rowcount > 0})

            # A tool can write covers straight into the overrides folder, and books can
            # appear in the library, without this process knowing. Rescanning beats
            # restarting: reading positions and settings live in the database, but the
            # index is in memory and would otherwise be stale until the next launch.
            if path == "/api/rescan":
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                before = dict(__import__("collections").Counter(
                    b["cover"] for b in STATE["index"]["books"]))
                idx = rescan()
                after = dict(__import__("collections").Counter(
                    b["cover"] for b in idx["books"]))
                log(f"rescanned: {len(idx['books'])} books, covers {after}")
                return self._json({"ok": True, "books": len(idx["books"]),
                                   "before": before, "after": after,
                                   "seconds": idx["scanned_in"]})

            # Staging a book for import. None of this writes to the library: the file
            # goes under %LOCALAPPDATA%, a manifest is written beside it, and
            # tools/import_books.py still does the moving. That division is the reason
            # the read-only promise survives a feature that adds books.
            if path == "/api/intake/upload":
                n = int(self.headers.get("Content-Length") or 0)
                if n > intake.MAX_INTAKE:
                    return self._json({"ok": False, "reason": "too big"}, 413)
                # The browser cannot put a filename in a raw body, and it is wanted:
                # import_books.py records the catalogue's source_file from it, so
                # keeping it is what stops the provenance reading as a staging name.
                raw = self.headers.get("X-Intake-Filename") or ""
                name = urllib.parse.unquote(raw) or "book.epub"
                ok, info = intake.stage(STATE["cfg"], self.rfile.read(n) if n else b"",
                                        name)
                return self._json({"ok": ok, **({"item": info} if ok
                                                else {"reason": info})},
                                  200 if ok else 400)

            if path == "/api/intake/adopt":
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4096:
                    return self._send(413, strings.BAD_REQUEST)
                want = json.loads(self.rfile.read(n) or b"{}").get("path", "")
                # Confined to the configured roots, exactly as the browse route is.
                # Without this the body of a POST would be an arbitrary file read.
                roots = intake_roots(STATE["cfg"])
                p = os.path.normpath(str(want))
                if not any(os.path.commonpath([os.path.abspath(p),
                                               os.path.abspath(r)])
                           == os.path.abspath(r) for r in roots):
                    return self._json({"ok": False,
                                       "reason": "not a file you can take from "
                                                 "here"}, 403)
                ok, info = intake.adopt(STATE["cfg"], p)
                return self._json({"ok": ok, **({"item": info} if ok
                                                else {"reason": info})},
                                  200 if ok else 400)

            if path == "/api/intake/manifest":
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                q = [it for it in intake.queue(STATE["cfg"]) if not it["problems"]]
                if not q:
                    return self._json({"ok": False,
                                       "reason": "nothing in the queue is ready"}, 400)
                p, man = intake.write_manifest(STATE["cfg"], q,
                                               renumber=body.get("renumber"))
                return self._json({"ok": True, "path": p, "books": len(man["books"]),
                                   "renumber": len(man["renumber"]),
                                   "command": 'python tools/import_books.py "%s" '
                                              '--write' % p})

            if len(parts) == 4 and parts[0] == "api" and parts[1] == "intake":
                token, what = parts[2], parts[3]
                if not intake.item_dir(STATE["cfg"], token):
                    return self._json({"ok": False,
                                       "reason": "that book is not in the queue"}, 404)
                n = int(self.headers.get("Content-Length") or 0)
                if what == "fields":
                    if n > 8192:
                        return self._send(413, strings.BAD_REQUEST)
                    ok, info = intake.set_fields(
                        STATE["cfg"], token, json.loads(self.rfile.read(n) or b"{}"))
                    return self._json({"ok": ok, **({"item": info} if ok
                                                    else {"reason": info})},
                                      200 if ok else 400)
                if what == "cover":
                    if n > candidates.MAX_UPLOAD:
                        return self._json({"ok": False, "reason": "too big"}, 413)
                    ok, info = intake.stage_cover(STATE["cfg"], token,
                                                  self.rfile.read(n) if n else b"")
                    return self._json({"ok": ok, **(info if ok
                                                    else {"reason": info})},
                                      200 if ok else 400)
                if what == "discard":
                    if n:
                        self.rfile.read(n)
                    return self._json({"ok": intake.discard(STATE["cfg"], token)})
                if what == "finish":
                    if n:
                        self.rfile.read(n)
                    return self.api_intake_finish(token)

            # Typography and theme live on the server, not in browser storage, so a new
            # device inherits your settings instead of starting at defaults.
            if path == "/api/settings":
                did, rid = self.device(), self.reader()
                n = int(self.headers.get("Content-Length") or 0)
                if n > 65536:
                    return self._send(413, strings.BAD_REQUEST)
                patch = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(patch, dict):
                    return self._send(400, strings.BAD_REQUEST)
                if isinstance(patch.get("device_name"), str):
                    STATE["db"].run("UPDATE devices SET name=? WHERE id=?",
                                    (patch.pop("device_name")[:40], did))
                for k, v in list(patch.items())[:80]:
                    STATE["db"].run(
                        "INSERT INTO settings(reader_id,device_id,key,value)"
                        " VALUES(?,?,?,?) ON CONFLICT(reader_id,device_id,key)"
                        " DO UPDATE SET value=excluded.value",
                        (rid or "", did, str(k)[:64], json.dumps(v)))
                return self._json({"ok": True, "saved": len(patch)})

            # /api/cover/<id>/verdict - your judgement on an embedded cover
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "cover"                     and parts[3] == "verdict":
                book_id = parts[2]
                book = STATE["index"]["by_id"].get(book_id)
                if not book:
                    return self._send(404, strings.UNKNOWN_BOOK)
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n) or b"{}") if n else {}
                v = d.get("verdict")
                if v not in ("bad", "ok", ""):
                    return self._send(400, strings.BAD_REQUEST)
                if v:
                    STATE["db"].run(
                        "INSERT INTO cover_verdict(book_id,verdict,decided)"
                        " VALUES(?,?,datetime('now')) ON CONFLICT(book_id)"
                        " DO UPDATE SET verdict=excluded.verdict, decided=excluded.decided",
                        (book_id, v))
                else:
                    STATE["db"].run("DELETE FROM cover_verdict WHERE book_id=?", (book_id,))
                book["verdict"] = v
                c = self._refresh_cover(book)
                return self._json({"ok": True, "verdict": v, "cover": c["kind"],
                                   "cover_v": book["cover_v"]})

            # /api/cover/<id>/upload - raw image bytes in the body
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "cover" \
                    and parts[3] in ("upload", "remove"):
                book_id = parts[2]
                book = STATE["index"]["by_id"].get(book_id)
                if not book:
                    return self._send(404, strings.UNKNOWN_BOOK)
                n = int(self.headers.get("Content-Length") or 0)
                if n > candidates.MAX_UPLOAD:
                    return self._json({"ok": False, "reason": "too big"}, 413)
                blob = self.rfile.read(n) if n else b""
                if parts[3] == "remove":
                    candidates.remove_cover(STATE["cfg"], book_id)
                    c = self._refresh_cover(book)
                    return self._json({"ok": True, "cover": c["kind"],
                                       "cover_v": book["cover_v"]})
                ok, info = candidates.install_upload(STATE["cfg"], book_id, blob)
                if not ok:
                    return self._json({"ok": False, "reason": info}, 400)
                self._refresh_cover(book)
                return self._json({"ok": True, "cover": book["cover"],
                                   "cover_v": book["cover_v"], **info})

            # /api/candidate/<id>/accept | reject
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "candidate" \
                    and parts[3] in ("accept", "reject"):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                book_id = parts[2]
                if book_id not in STATE["index"]["by_id"]:
                    return self._send(404, strings.UNKNOWN_BOOK)
                status = candidates.decide(STATE["cfg"], book_id,
                                           parts[3] == "accept")
                # Keep the live index in step, so the shelf reflects the decision
                # without a rescan. Measured rather than assumed: this used to write
                # "tile" on a rejection, and a rejection only moves the candidate out
                # of the overrides folder -- the book then falls back to its own
                # embedded cover, which is frequently a perfectly good one. Saying
                # "tile" put a placeholder on the shelf for a book that had art.
                b = STATE["index"]["by_id"][book_id]
                self._refresh_cover(b)
                return self._json({"id": book_id, "status": status,
                                   "cover": b["cover"], "cover_v": b["cover_v"]})
            return self._send(404, strings.NOT_FOUND)
        except BrokenPipeError:
            pass
        except Exception as ex:
            log(f"! POST {self.path}: {type(ex).__name__}: {ex}")
            try:
                self._send(500, f"{type(ex).__name__}: {ex}")
            except OSError:
                pass

    def api_book(self, book_id):
        book = STATE["index"]["by_id"].get(book_id)
        if not book:
            return self._send(404, strings.UNKNOWN_BOOK)
        e = epub.open_epub(os.path.join(STATE["cfg"]["library"], book["rel"]))
        self._json(book_payload(book, e), headers={"Cache-Control": "no-store"})

    def api_resource(self, book_id, inner):
        """A file from inside the epub, at its real internal path.

        Serving the book's innards at their own paths is what makes relative URLs inside
        it resolve by themselves -- its CSS, images and fonts work untouched, with no
        rewriting and no inlining.

        The name is only ever looked up in the zip's own namelist. Nothing from the
        request is joined onto a filesystem path, so there is no traversal to defend
        against: a name that is not in the archive simply is not found.
        """
        book = STATE["index"]["by_id"].get(book_id)
        if not book:
            return self._send(404, strings.UNKNOWN_BOOK)
        name = posixpath.normpath(urllib.parse.unquote(inner)).lstrip("/")
        e = epub.open_epub(os.path.join(STATE["cfg"]["library"], book["rel"]))
        if name not in e.names:
            return self._send(404, strings.NOT_FOUND)
        body = e.read(name)
        if body is None:
            return self._send(404, strings.NOT_FOUND)
        ctype = e.media_type(name, body)
        # RESOURCE_REV is part of the tag so a change to the SERVING LOGIC invalidates
        # caches, not just a change to the bytes.
        etag = f'"{RESOURCE_REV}-{book_id}-{abs(hash(name)) & 0xffffffff:x}"'
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", ctype, {"ETag": etag,
                                                "Cache-Control": self._cache_for(ctype)})
        self._send(200, body, ctype, {
            "ETag": etag, "Cache-Control": self._cache_for(ctype),
            # Belt and braces behind the iframe sandbox: nothing from a book is ever
            # treated as a top-level document with privileges.
            "Content-Security-Policy": "sandbox allow-same-origin;",
        })

    @staticmethod
    def _cache_for(ctype):
        """Images, fonts and stylesheets inside a book never change, so they cache hard.

        The text documents revalidate every time. Their CONTENT never changes either, but
        the content type they are served under is a server decision that can change, and
        a stored copy with max-age ignores the server entirely -- a fixed chapter would
        keep rendering broken in an already-open book until the cache expired. A 304 on
        localhost costs nothing, and one round trip over wifi is cheaper than a chapter
        that will not come right.
        """
        if ctype.startswith(("application/xhtml", "text/html")):
            return "private, no-cache, must-revalidate"
        return "private, max-age=604800"

    # ---- reading position and bookmarks ----

    def api_get_position(self, book_id):
        """Your place on THIS device, plus the furthest any device has reached.

        Both are returned rather than merged. Last-write-wins would silently discard
        whichever session happened to end second; showing both lets the reader ask.
        """
        did, rid = self.device(), self.reader()
        db = STATE["db"]
        if book_id not in STATE["index"]["by_id"]:
            return self._send(404, strings.UNKNOWN_BOOK)
        if rid is None:
            return self._json({"mine": None, "furthest": None, "pick": True},
                              headers={"Cache-Control": "no-store"})
        mine = db.one("SELECT * FROM positions WHERE book_id=? AND reader_id=?"
                      " AND device_id=?", (book_id, rid, did))
        far = db.one("SELECT * FROM furthest WHERE book_id=? AND reader_id=?",
                     (book_id, rid))
        def row(r):
            return None if r is None else {
                "spine": r["spine_index"], "offset": r["char_offset"],
                "hash": r["doc_hash"], "percent": r["percent"],
                "updated": r["updated"],
                "device": db.device_name(r["device_id"]) if "device_id" in r.keys() else "",
                "is_this_device": ("device_id" in r.keys() and r["device_id"] == did),
            }
        self._json({"mine": row(mine), "furthest": row(far)},
                   headers={"Cache-Control": "no-store"})

    def api_get_bookmarks(self, book_id):
        rid = self.reader()
        rows = STATE["db"].q(
            "SELECT * FROM bookmarks WHERE book_id=? AND reader_id=? "
            "ORDER BY spine_index, char_offset", (book_id, rid or ""))
        self._json([{"id": r["id"], "spine": r["spine_index"],
                     "offset": r["char_offset"], "hash": r["doc_hash"],
                     "snippet": r["snippet"], "note": r["note"],
                     "created": r["created"]} for r in rows],
                   headers={"Cache-Control": "no-store"})

    def _save_position(self, book_id, body):
        did, rid = self.device(), self.reader()
        db = STATE["db"]
        if rid is None:
            # Nobody has said who is reading, so there is no one to file this under.
            # Dropping it is right: inventing a reader here would attach a stranger's
            # page turn to whoever happens to be first in the list.
            return {"ok": False, "pick": True}
        d = json.loads(body or b"{}")
        spine = int(d.get("spine", 0))
        off = max(0, int(d.get("offset", 0)))
        h = str(d.get("hash", ""))[:32]
        pct = float(d.get("percent", 0))
        t = dbmod.now()
        db.run("INSERT INTO positions(book_id,reader_id,device_id,spine_index,"
               "char_offset,doc_hash,percent,updated) VALUES(?,?,?,?,?,?,?,?) "
               "ON CONFLICT(book_id,reader_id,device_id) DO UPDATE SET "
               "spine_index=excluded.spine_index,"
               "char_offset=excluded.char_offset,doc_hash=excluded.doc_hash,"
               "percent=excluded.percent,updated=excluded.updated",
               (book_id, rid, did, spine, off, h, pct, t))
        # "Furthest" is by position in the book, not by clock: re-reading an earlier
        # chapter must not erase the fact that you once got to the end.
        far = db.one("SELECT * FROM furthest WHERE book_id=? AND reader_id=?",
                     (book_id, rid))
        ahead = far is None or (spine, off) > (far["spine_index"], far["char_offset"])
        if ahead:
            db.run("INSERT INTO furthest(book_id,reader_id,device_id,spine_index,"
                   "char_offset,doc_hash,percent,updated) VALUES(?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(book_id,reader_id) DO UPDATE SET "
                   "device_id=excluded.device_id,"
                   "spine_index=excluded.spine_index,char_offset=excluded.char_offset,"
                   "doc_hash=excluded.doc_hash,percent=excluded.percent,"
                   "updated=excluded.updated",
                   (book_id, rid, did, spine, off, h, pct, t))
        return {"ok": True, "furthest_advanced": bool(ahead)}

    def api_candidate(self, book_id):
        p = candidates.candidate_file(STATE["cfg"], book_id)
        if not p:
            return self._send(404, strings.NOT_FOUND)
        return self._file(p, cache="no-store")

    # ---- endpoints ----------------------------------------------------------

    def _file(self, path, cache="no-store"):
        with open(path, "rb") as fh:
            b = fh.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
            ctype += "; charset=utf-8"
        etag = f'"{len(b):x}-{int(os.path.getmtime(path)):x}"'
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", ctype, {"ETag": etag, "Cache-Control": cache})
        self._send(200, b, ctype, {"ETag": etag, "Cache-Control": cache})

    def api_surface(self, rest):
        """One face of one book: /surface/<kind>/<name>.

        Answered `immutable`, which is safe only because the build revision is in
        the URL the shelf asks for. A rebuild changes the revision, so a warm
        browser asks again rather than showing last week's binding -- the mistake
        cover_v made, where a replaced cover went on being served for a week.
        """
        kind, _, name = rest.partition("/")
        name = name.split("?")[0]
        if name.endswith(".webp"):
            name = name[:-5]
        p = surfaces.face_path(STATE["cfg"], kind, name)
        if not p:
            return self._send(404, strings.NOT_FOUND)
        self._file(p, cache="private, max-age=31536000, immutable")

    def api_library(self):
        idx = STATE["index"]
        payload = {
            "books": idx["books"],
            "series": idx["series"],
            "genres": idx["genres"],
            "counts": {
                "books": len(idx["books"]),
                "series": len(idx["series"]),
                "genres": len(idx["genres"]),
                # From the rows, never from report["covers"]: flagging a cover
                # rewrites book["cover"] on the live index and nothing updates
                # that build-time Counter.
                "covers": library.cover_tally(idx["books"]),
            },
            "scanned_at": idx["scanned_at"],
            "scanned_in": idx["scanned_in"],
        }
        self._json(payload, headers={"Cache-Control": "no-store"})

    def _refresh_cover(self, book):
        """Re-answer every cover question about one book on the live index. -> the kind.

        One function for all four callers -- verdict, upload, remove and a candidate
        decision -- because they had drifted apart in two ways that mattered.

        **cover_v was never recomputed by any of them.** That is the token the shelf
        puts in the <img> URL, and /api/cover answers `private, max-age=604800`, so a
        browser that has already seen a book's cover will not ask again for a week.
        The review page hid this behind its own `?t=Date.now()`; the shelf has no such
        fallback and went on showing the cover you had just replaced.

        **And the upload path assigned a cover_why of its own**, "your own cover",
        where the other three stored `covers.resolve`'s raw "override file". A rescan
        stores the raw one (library.py:308) and reader/strings.py:33 is what turns it
        into the friendly phrase, so the hardcoded string was a second copy of a
        translation that already existed -- and one that made the live index disagree
        with a rescan of the same book.
        """
        cfg = STATE["cfg"]
        full = os.path.join(cfg["library"], book["rel"])
        c = covers.resolve(cfg, STATE["db"], book, full)
        book["cover"], book["cover_why"] = c["kind"], c["why"]
        book["cover_w"], book["cover_h"] = c["w"], c["h"]
        book["cover_v"] = library.cover_token(cfg, book, full)
        return c

    # ---- intake --------------------------------------------------------------

    def _shelves(self):
        """-> {series: [orders, ...]} from the live index.

        The staging module is not allowed to know where the library is -- a test
        asserts no writer also reaches for the library path -- so everything
        library-side is read here and handed over.
        """
        out = {}
        for b in STATE["index"]["books"]:
            out.setdefault(b["series"], []).append(b["order"])
        for k in out:
            out[k] = sorted(x for x in out[k] if x)
        return out

    def _renumber_for(self, shelves, series, order):
        """-> [{"series", "from", "to"}, ...] freeing `order` on `series`.

        The minimal shift, not a blanket one. A shelf holding 1,2,3,5,6 with a book
        going in at 3 needs 3->4 and nothing else: 4 is free, so moving 5 and 6 would
        rename two files for no reason, and every rename is a chance for a reading
        position to come unstuck. So the run that moves is the one from `order` up to
        the first gap.

        Returned highest-first, which is also the order import_books.py executes in,
        so no rename lands on a name still in use.

        NOTE this is about tidiness, not necessity. The command refuses a collision on
        the exact FILENAME, and a new book at slot 3 is `03 - Its Title - Its Author`,
        which does not collide with `03 - Something Else - Someone`. Two books can sit
        at the same number quite happily; they just read as a muddle on the shelf.
        """
        taken = sorted(int(x) for x in shelves.get(series, []) if x.isdigit())
        if not order.isdigit() or int(order) not in taken:
            return []
        n = int(order)
        run = []
        while n in taken:
            run.append(n)
            n += 1
        return [{"series": series, "from": x, "to": x + 1} for x in reversed(run)]

    def _next_slot(self, shelves, series):
        """The first free reading-order slot on a shelf, as a padded string.

        Offered, not imposed. A gap in the middle of a shelf is usually a book he does
        not have yet rather than a slot to fill, so this returns one past the end.
        """
        taken = [int(x) for x in shelves.get(series, []) if x.isdigit()]
        return "%02d" % ((max(taken) + 1) if taken else 1)

    def api_intake(self):
        cfg = STATE["cfg"]
        shelves = self._shelves()
        q = intake.queue(cfg)
        lib = cfg["library"]
        for it in q:
            dest = it.get("destination") or ""
            # Whether the destination is already taken is a library question, so it is
            # answered here. The command refuses a collision rather than overwriting,
            # and learning that before you run it is the whole point of this page.
            it["occupied"] = bool(dest) and os.path.exists(os.path.join(lib, dest))
            ser = it["fields"].get("series") or ""
            order = it["fields"].get("order") or ""
            it["suggested_order"] = self._next_slot(shelves, ser) if ser else ""
            it["new_shelf"] = bool(ser) and ser not in shelves
            # Who already sits in that slot, and what it would take to make room. The
            # renumber array is the hardest part of the manifest to write by hand and
            # the easiest thing here to derive, because the shelf is already in memory.
            it["slot_taken_by"] = next(
                (b["title"] for b in STATE["index"]["books"]
                 if b["series"] == ser and b["order"] == order), "") if order else ""
            it["renumber"] = self._renumber_for(shelves, ser, order) if ser else []
        self._json({"queue": q,
                    "shelves": {k: v for k, v in sorted(shelves.items())},
                    "roots": intake_roots(cfg),
                    "max_bytes": intake.MAX_INTAKE,
                    "text_floor": intake.TEXT_FLOOR},
                   headers={"Cache-Control": "no-store"})

    def api_intake_cover(self, token):
        """The art held for a staged book, so the card can show it.

        `no-store`, unlike the shelf's covers: this one is replaced as often as you
        change your mind about it, and there is no version token to bust a cache with
        because the book has no id yet.
        """
        blob = intake.cover_bytes(STATE["cfg"], token)
        if not blob:
            return self._send(404, strings.NOT_FOUND)
        from . import imgsize
        fmt = imgsize.dims(blob)[2]
        self._send(200, blob, "image/%s" % ("jpeg" if fmt == "jpeg" else fmt),
                   {"Cache-Control": "no-store"})

    def api_intake_finish(self, token):
        """After the import command has run: find the book and attach its art.

        This is the second of the two UI moments, and it exists because of one fact
        about ids. A cover override is stored as `<book_id>.<ext>`, and a book's id is
        `uuid.uuid4().hex[:16]` minted the first time a scan sees the file
        (reader/db.py:217). It is not derived from the path or the bytes, so there is
        no id to stage the art under until the book is actually in the library. Rescan,
        then look it up, then install -- the same ordering
        tools/install_from_folder.py uses.

        Matched on the relative path the manifest already decided, never on the title.
        reader/library.py:64 records what a title match costs here: ~300 false
        positives when this library was built, because a book's embedded title and its
        filename legitimately differ.
        """
        cfg = STATE["cfg"]
        d = intake.item_dir(cfg, token)
        if not d:
            return self._json({"ok": False,
                               "reason": "that book is not in the queue"}, 404)
        item = next((i for i in intake.queue(cfg) if i["token"] == token), None)
        if not item or item["problems"]:
            return self._json({"ok": False,
                               "reason": "it still needs: "
                                         + "; ".join(item["problems"] if item
                                                     else ["a look"])}, 400)
        rel = item["destination"]
        # Rescan first: without it a book copied in a moment ago has no id at all, and
        # the lookup below would report it missing for the one reason that is not a
        # problem.
        idx = rescan()
        want = os.path.normcase(rel)
        book = next((b for b in idx["books"]
                     if os.path.normcase(b["rel"]) == want), None)
        if not book:
            return self._json({
                "ok": False, "rel": rel, "scanned": len(idx["books"]),
                "reason": "the book is not in the library yet, so the import command "
                          "has not run. Nothing has been lost -- it is still staged."})
        out = {"ok": True, "rel": rel, "id": book["id"], "title": book["title"],
               "cover": book["cover"], "outstanding": []}
        blob = intake.cover_bytes(cfg, token)
        if blob:
            good, info = candidates.install_upload(cfg, book["id"], blob)
            if not good:
                out["cover_error"] = info
            else:
                self._refresh_cover(book)
                out["cover"] = book["cover"]
                out["cover_v"] = book["cover_v"]
                out["cover_note"] = info.get("note") or ""
        # What this cannot do for you, named rather than implied. genres.csv lives in
        # the repository and is yours to edit; make_thumbnails needs Pillow and is
        # deliberately not in the server.
        # From the scan's own reconciliation, not from idx["genres"]: that one is a
        # sorted list of genre NAMES, so testing a series against it is true for every
        # shelf ever and would have reported this on every single import.
        if book["series"] in (idx["report"].get("ungenred") or []):
            out["outstanding"].append(
                "the %r shelf has no row in data/genres.csv, so every book on it reads "
                "as Unclassified" % book["series"])
        if blob:
            out["outstanding"].append(
                "run tools/make_thumbnails.py -- until then the shelf is served the "
                "full-size art, which is correct but heavy")
        return self._json(out)

    def api_intake_browse(self, where):
        """The epubs in one folder on this machine, for picking rather than uploading.

        Confined to the configured roots with the same containment check `safe_static`
        uses, and it lists only directories and `.epub` files. A folder is not a
        download: nothing here reads a book's bytes.
        """
        cfg = STATE["cfg"]
        roots = intake_roots(cfg)
        if not roots:
            return self._json({"dir": "", "roots": [], "dirs": [], "files": []},
                              headers={"Cache-Control": "no-store"})
        # With nowhere asked for, open the first root rather than listing the roots as
        # if they were somewhere else: the page draws them as breadcrumbs already, so
        # returning them as contents too showed Downloads inside Downloads.
        where = where or roots[0]
        p = os.path.normpath(where)
        inside = next((r for r in roots
                       if os.path.commonpath([os.path.abspath(p), os.path.abspath(r)])
                       == os.path.abspath(r)), None)
        if not inside or not os.path.isdir(p):
            return self._json({"ok": False, "reason": "not a folder you can read "
                                                      "from here"}, 403)
        dirs, files = [], []
        try:
            for name in sorted(os.listdir(p)):
                full = os.path.join(p, name)
                if os.path.isdir(full):
                    dirs.append(full)
                elif name.lower().endswith(".epub"):
                    files.append({"path": full, "name": name,
                                  "bytes": os.path.getsize(full)})
        except OSError as ex:
            return self._json({"ok": False, "reason": type(ex).__name__}, 403)
        self._json({"dir": p, "roots": roots, "dirs": dirs, "files": files},
                   headers={"Cache-Control": "no-store"})

    # ---- readers -----------------------------------------------------------

    def api_readers(self):
        """Who there is to be, and who this browser currently is.

        `current` is null when there is more than one reader and this browser has not
        chosen -- the signal the picker waits for. The count beside each name is books
        on the go, which is what makes a list of names mean anything a month later.
        """
        db = STATE["db"]
        # Who first: reading the list before asking is how this route once answered
        # with an empty list and a current reader that was not in it.
        current = self.reader()
        counts = {r["reader_id"]: r["n"] for r in db.q(
            "SELECT reader_id, COUNT(*) AS n FROM positions GROUP BY reader_id")}
        out = [dict(r, books=counts.get(r["id"], 0)) for r in dbmod.readers(db)]
        self._json({"readers": out, "current": current},
                   headers={"Cache-Control": "no-store"})

    def _readers_post(self, what, d):
        db = STATE["db"]
        if what == "add":
            name = str(d.get("name", "")).strip()[:40]
            if not name:
                return self._json({"ok": False, "reason": "no name"}, 400)
            if db.one("SELECT 1 FROM readers WHERE name=?", (name,)):
                return self._json({"ok": False, "reason": "already someone"}, 409)
            rid = dbmod.add_reader(db, name)
            # Become them straight away: adding a reader is something you do in order
            # to be them, and making it two steps is how a reader ends up with
            # somebody else's first chapter saved against it.
            self._cookie(f"rwho={rid}; Path=/; Max-Age=63072000; "
                         "SameSite=Lax; HttpOnly")
            return self._json({"ok": True, "id": rid, "name": name})
        rid = str(d.get("id", ""))
        if not db.one("SELECT 1 FROM readers WHERE id=?", (rid,)):
            return self._json({"ok": False, "reason": "no such reader"}, 404)
        if what == "choose":
            self._cookie(f"rwho={rid}; Path=/; Max-Age=63072000; "
                         "SameSite=Lax; HttpOnly")
            return self._json({"ok": True, "id": rid,
                               "name": dbmod.reader_name(db, rid)})
        if what == "rename":
            name = str(d.get("name", "")).strip()[:40]
            if not name:
                return self._json({"ok": False, "reason": "no name"}, 400)
            db.run("UPDATE readers SET name=? WHERE id=?", (name, rid))
            return self._json({"ok": True, "id": rid, "name": name})
        if what == "remove":
            # Never the last one. A library with no readers has nowhere to put a page
            # turn, and the next request would mint "Reader 1" and look like a reset.
            if len(dbmod.readers(db)) < 2:
                return self._json({"ok": False, "reason": "the only reader"}, 409)
            n = dbmod.forget_reading(db, rid)
            for t in ("bookmarks", "settings"):
                db.run(f"DELETE FROM {t} WHERE reader_id=?", (rid,))
            db.run("DELETE FROM readers WHERE id=?", (rid,))
            if self._cookies().get("rwho", "") == rid:
                self._cookie("rwho=; Path=/; Max-Age=0; SameSite=Lax; HttpOnly")
            return self._json({"ok": True, "forgot": n})
        return self._send(404, strings.NOT_FOUND)

    def api_forget_reading(self, d):
        """Clear this reader's saved places -- one book, or the lot.

        What the shelf calls history IS the saved places: there is no separate log of
        what was opened, so forgetting where you were is forgetting that you read it.
        Scoped to the reader and never to the device, because the row it clears is not
        scoped to the device either -- a device-only clear would drop the rows you can
        see and leave the continue row to rebuild itself from the furthest marks, which
        looks exactly like the clear having silently failed.
        """
        rid = self.reader()
        if rid is None:
            return self._json({"ok": False, "pick": True})
        book = str(d.get("book", "")) or None
        if book and book not in STATE["index"]["by_id"]:
            return self._send(404, strings.UNKNOWN_BOOK)
        n = dbmod.forget_reading(STATE["db"], rid, book)
        log(f"forgot {n} saved place(s) for {dbmod.reader_name(STATE['db'], rid)!r}"
            + (f" in {book}" if book else ""))
        return self._json({"ok": True, "forgot": n})

    # ---- sync --------------------------------------------------------------

    def api_sync_get(self):
        """Everything this reader has, for a client that keeps its own copy.

        Positions from every one of their devices, including the asking device's own
        row -- it costs nothing and it is what lets a phone that was restored from a
        backup notice it is behind. Settings are deliberately absent: they are keyed on
        the device as well as the reader, so the phone's and the desk's are different
        rows that never needed reconciling.
        """
        rid = self.reader()
        if rid is None:
            return self._json({"ok": False, "pick": True})
        db = STATE["db"]
        def rows(table):
            return [{"book": r["book_id"], "device": r["device_id"],
                     "spine": r["spine_index"], "offset": r["char_offset"],
                     "hash": r["doc_hash"], "percent": r["percent"],
                     "updated": r["updated"]}
                    for r in db.q(f"SELECT * FROM {table} WHERE reader_id=?", (rid,))]
        marks = [{"book": r["book_id"], "spine": r["spine_index"],
                  "offset": r["char_offset"], "hash": r["doc_hash"],
                  "snippet": r["snippet"], "note": r["note"],
                  "created": r["created"]}
                 for r in db.q("SELECT * FROM bookmarks WHERE reader_id=?", (rid,))]
        cleared = [{"book": r["book_id"], "at": r["cleared_at"]}
                   for r in db.q("SELECT * FROM cleared WHERE reader_id=?", (rid,))]
        self._json({"ok": True, "reader": rid,
                    "name": dbmod.reader_name(db, rid),
                    "device": self.device(),
                    "positions": rows("positions"), "furthest": rows("furthest"),
                    "bookmarks": marks, "cleared": cleared, "at": dbmod.now()},
                   headers={"Cache-Control": "no-store"})

    def api_sync_post(self, d):
        """Take a client's own rows.

        A client is the authority on the device it IS and on nothing else, so an
        incoming position is accepted only for its own device id -- which is what makes
        this safe without a merge rule: the phone's row and the desk's row are
        different rows by construction and cannot contend. The `updated` guard is for
        the one case that is not the clock's fault, a client restored from an old
        backup pushing a place it has already moved past.

        Furthest advances by position in the book, never by clock, exactly as a local
        save does. Bookmarks are additive and deduped on where they point; deleting
        one does not travel, because a missing row and a row the other side has not
        seen yet look exactly alike.

        CLEARING does travel, because it is recorded rather than inferred: a clear
        writes a watermark in `cleared`, the watermark crosses in both directions,
        and a place at or older than one is refused instead of welcomed back. It had
        to -- a clear on the desk deleted 39 places and the phone returned the 6 it
        owned at the next sync, so the row filled up again with books that device had
        never read.
        """
        rid, did = self.reader(), self.device()
        if rid is None:
            return self._json({"ok": False, "pick": True})
        db, by_id = STATE["db"], STATE["index"]["by_id"]
        took = {"positions": 0, "furthest": 0, "bookmarks": 0, "skipped": 0,
                "cleared": 0, "barred": 0}
        # Their clears first, so that a clear pressed on the phone empties this side
        # too -- and so the watermarks are in hand before any row is weighed against
        # them. A row in the same payload that is NEWER than the clear still lands,
        # which is why this is a watermark and not a refusal to listen.
        took["cleared"] = dbmod.apply_clears(db, rid, d.get("cleared"))
        clears = dbmod.clears_for(db, rid)
        for r in (d.get("positions") or [])[:4000]:
            book = str(r.get("book", ""))
            if book not in by_id:
                took["skipped"] += 1
                continue
            spine, off = int(r.get("spine", 0)), max(0, int(r.get("offset", 0)))
            args = (book, rid, did, spine, off, str(r.get("hash", ""))[:32],
                    float(r.get("percent", 0)), str(r.get("updated", "")) or dbmod.now())
            if dbmod.barred(clears, book, args[7]):
                # Pushed back by a device that had not heard about the clear yet.
                took["barred"] += 1
                continue
            cur = db.run(
                "INSERT INTO positions(book_id,reader_id,device_id,spine_index,"
                "char_offset,doc_hash,percent,updated) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id,reader_id,device_id) DO UPDATE SET "
                "spine_index=excluded.spine_index,char_offset=excluded.char_offset,"
                "doc_hash=excluded.doc_hash,percent=excluded.percent,"
                "updated=excluded.updated WHERE excluded.updated>=positions.updated",
                args)
            took["positions"] += cur.rowcount
            far = db.one("SELECT * FROM furthest WHERE book_id=? AND reader_id=?",
                         (book, rid))
            if far is None or (spine, off) > (far["spine_index"], far["char_offset"]):
                db.run(
                    "INSERT INTO furthest(book_id,reader_id,device_id,spine_index,"
                    "char_offset,doc_hash,percent,updated) VALUES(?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(book_id,reader_id) DO UPDATE SET "
                    "device_id=excluded.device_id,spine_index=excluded.spine_index,"
                    "char_offset=excluded.char_offset,doc_hash=excluded.doc_hash,"
                    "percent=excluded.percent,updated=excluded.updated", args)
                took["furthest"] += 1
        for r in (d.get("bookmarks") or [])[:2000]:
            book = str(r.get("book", ""))
            if book not in by_id:
                took["skipped"] += 1
                continue
            spine, off = int(r.get("spine", 0)), max(0, int(r.get("offset", 0)))
            if db.one("SELECT 1 FROM bookmarks WHERE book_id=? AND reader_id=? "
                      "AND spine_index=? AND char_offset=?", (book, rid, spine, off)):
                continue
            db.run("INSERT INTO bookmarks(book_id,reader_id,spine_index,char_offset,"
                   "doc_hash,snippet,note,created) VALUES(?,?,?,?,?,?,?,?)",
                   (book, rid, spine, off, str(r.get("hash", ""))[:32],
                    str(r.get("snippet", ""))[:300], str(r.get("note", ""))[:500],
                    str(r.get("created", "")) or dbmod.now()))
            took["bookmarks"] += 1
        log(f"sync from {did[:8]}: {took}")
        return self._json({"ok": True, "took": took})

    def api_continue(self):
        """The "continue reading" row: books you are part-way through.

        Kept out of /api/library on purpose. That payload is the same for every device
        and changes only on a rescan, which is what lets it be cached; this one is
        per-device and moves every time you close a book.

        A book that has left the library since you read it is dropped rather than sent
        with a missing title, because the row renders from the shelf index and a card
        with no book behind it is a card that cannot be opened.
        """
        did, rid = self.device(), self.reader()
        if rid is None:
            return self._json([], headers={"Cache-Control": "no-store"})
        by_id = STATE["index"]["by_id"]
        out = [dict(r) for r in dbmod.recent_reading(STATE["db"], did, rid)
               if r["id"] in by_id]
        self._json(out, headers={"Cache-Control": "no-store"})

    def api_report(self):
        self._json(report_payload(STATE["index"]), headers={"Cache-Control": "no-store"})

    def _thumb_path(self, book_id):
        """The shelf thumbnail to serve, or None to send the full image instead.

        A thumbnail older than the art it was built from is refused rather than served:
        covers.fresh_thumb holds that rule, and library.cover_token reads the same
        answer, so the URL the shelf asks for and the bytes it gets cannot disagree.
        """
        cfg = STATE["cfg"]
        book = STATE["index"]["by_id"].get(book_id)
        if not book:
            return None
        return covers.fresh_thumb(cfg, book, os.path.join(cfg["library"], book["rel"]))

    def api_cover(self, book_id, any_size=False):
        """Serves the SHELF-SIZED thumbnail by default; ?full=1 gets the original.

        The shelf draws 706 covers at 150px. Sending the full image for each meant
        115 MB in flight and 689 of 706 still loading after eight seconds -- which ends
        with the page's own error handler replacing them with drawn tiles, so a shelf
        full of art looks like a shelf that lost it. Thumbnails are built offline by
        tools/make_thumbnails.py; if one is missing the full image is served, so a new
        book is never invisible.
        """
        if not any_size and "full=1" not in (urllib.parse.urlsplit(self.path).query or ""):
            t = self._thumb_path(book_id)
            if t:
                return self._file(t, cache="private, max-age=604800")
        return self._api_cover_full(book_id, any_size)

    def _api_cover_full(self, book_id, any_size=False):
        """any_size serves the embedded cover whatever its size, for the review page's
        before-and-after. The shelf's own endpoint keeps refusing undersized ones, so a
        tile is never quietly replaced by the thumbnail it was drawn to avoid."""
        idx, cfg, db = STATE["index"], STATE["cfg"], STATE["db"]
        book = idx["by_id"].get(book_id)
        if not book:
            return self._send(404, strings.UNKNOWN_BOOK)
        if any_size:
            full = os.path.join(cfg["library"], book["rel"])
            c = epub.open_epub(full).cover()
            if not c:
                return self._send(404, strings.NO_COVER)
            from . import imgsize
            etag = f'"emb-{book_id}-{len(c["bytes"]):x}"'
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", imgsize.mime(c["fmt"]), {"ETag": etag})
            return self._send(200, c["bytes"], imgsize.mime(c["fmt"]),
                              {"ETag": etag, "Cache-Control": "private, max-age=604800"})
        if book.get("cover") == "tile":
            # Not an error: the shelf draws these itself. 404 keeps <img> fallbacks honest.
            return self._send(404, strings.NO_COVER)
        full = os.path.join(cfg["library"], book["rel"])
        b, ctype = covers.read(cfg, db, book, full)
        if not b:
            return self._send(404, strings.NO_COVER)
        etag = f'"{book_id}-{len(b):x}"'
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", ctype, {"ETag": etag})
        self._send(200, b, ctype,
                   {"ETag": etag, "Cache-Control": "private, max-age=604800"})


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # socketserver defaults this to 5. A shelf asks for many covers at once and a phone
    # opens several connections to do it; when the accept queue is full Windows answers
    # a new connection with a reset, which a browser reports as "connection refused" --
    # indistinguishable from nothing listening at all.
    request_queue_size = 64
    # Deliberately NOT allow_reuse_address. On Windows that lets a second instance bind
    # the same port and sit silently behind the first, so you edit the code, restart,
    # and keep being served by the old process. "Port already in use" is information.
    allow_reuse_address = False

    def verify_request(self, request, client_address):
        """Every accepted connection, before a byte of HTTP is read.

        Deliberately separate from log_message, which needs a parsable request line:
        a TLS handshake sent to a plain-HTTP port, or a client that connects and then
        says nothing, would leave no trace there. This records the TCP fact itself,
        which is the one that distinguishes "the phone never reached us" from "the
        phone reached us and we answered badly".
        """
        if not auth.is_local(client_address[0]):
            access_log("connection from %s:%s" % client_address[:2])
        return True


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    _utf8_console()
    cfg, created = config.load()
    if "--lan" in argv:
        cfg["lan"] = True
    p = cfg["_paths"]
    log(f"{strings.APP_NAME} {__import__('reader').__version__} — {strings.STARTING}")
    if created:
        log(f"wrote a fresh config at {p['config']}")

    if not os.path.isdir(cfg["library"]):
        log(strings.LIBRARY_MISSING.format(path=cfg["library"], config=p["config"]))
        return 2

    bk = dbmod.backup(p["db"], p["backups"])
    STATE["cfg"] = cfg
    STATE["db"] = dbmod.Db(p["db"])
    if bk:
        log(strings.BACKED_UP.format(path=bk))
    # Said out loud. A migration that moves every reading position in the file is not
    # something to do silently, and the backup above is the copy to go back to -- taken
    # before the database is opened, which is the only order in which it is any use.
    for line in STATE["db"].migrated:
        log("  readers: " + line)

    gone = dbmod.prune_devices(STATE["db"])
    if gone:
        log(f"forgot {gone} devices that never saved anything")

    log(strings.SCANNING)
    idx = rescan()
    for line in library.report_lines(idx["report"]):
        log("  " + line)
    log(f"  scanned in {idx['scanned_in']}s")
    if not idx["books"]:
        log(strings.NOTHING_FOUND.format(path=cfg["library"]))

    host, port = config.bind_host(cfg), int(cfg["port"])
    # Going onto the network without a passcode should take a deliberate act, not an
    # oversight. One is minted and written to the config on the first LAN start.
    # The rule itself lives in auth.should_mint, where it can be tested; inline here
    # it had no test, and tidying the line would have resumed minting silently.
    if auth.should_mint(cfg):
        import secrets as _secrets
        cfg["passcode"] = "".join(_secrets.choice("0123456789") for _ in range(6))
        p_cfg = config.save(cfg)
        log("")
        log("  A passcode was generated for this device: " + cfg["passcode"])
        log("  Enter it on the phone. It is saved in " + p_cfg)
        log("")
    if cfg.get("lan") and not cfg.get("passcode"):
        log(strings.LAN_NO_PASSCODE.format(config=p["config"]))

    try:
        srv = Server((host, port), Handler)
    except OSError as ex:
        log(f"! Could not bind {host}:{port} — {ex}")
        log("  Another copy of the reader is probably already running. "
            "Close it, or set a different \"port\" in " + p["config"] + ".")
        return 3
    url = f"http://127.0.0.1:{port}/"
    if cfg.get("lan"):
        log(strings.READY_LAN.format(url=url, lan_url=f"http://{lan_ip()}:{port}/"))
    else:
        log(strings.READY_LOCAL.format(url=url))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("\n" + strings.STOPPING)
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
