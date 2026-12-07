# The phone build

The same reader, with no server behind it. A Kotlin route table answers the URLs
the reader's own pages ask for, out of a folder of books on the phone.

**What the two clients share is the DATA, not the presentation.** `catalogue.json`
and the books are the contract; the pages and the behaviour come from `web/` so
there is only ever one pager, one position index and one chapter list. But a 375px
screen and a 1600px one want different layouts, and pretending otherwise meant
phone concerns living inside the desktop's stylesheet.

So every page links `/static/device.css` last. On the desktop that file is empty;
the app serves its own `phone.css` for that path. Layout that is really about
WIDTH — the folded filter bar, the stacked Type panel — stays in the shared
`@media (max-width: 560px)` blocks, because a narrow desktop window deserves it
too. What is about the DEVICE — finger-sized targets, safe-area insets, no hover
states — is the app's own.

That one file aside, `web/` ships into the APK unchanged and nothing is rewritten
in transit.

## Why it is shaped this way

`web/read.js` loads each chapter into `<iframe sandbox="allow-same-origin">` and then
reaches into its `contentDocument`. Under `file://` every document gets an opaque
origin, `contentDocument` comes back null, and the reading view does not work at
all. So the WebView loads `https://appassets.androidplatform.net/shelf` — a host
that never resolves on the network — and every request for it is answered in
`shouldInterceptRequest`. The virtual https origin is not tidiness; it is the only
arrangement in which the existing reader runs.

Everything the desktop computes per request is precomputed instead, by
`tools/export_catalogue.py`, using the same `book_payload()` the server answers
`/api/book/<id>` with. The chapter list alone is four hundred lines of heuristics in
`reader/epub.py`; there is no Kotlin port of it and there should never be one.

## Putting a library on the phone

1. `python tools/export_catalogue.py <folder>` — writes `catalogue.json`. With no
   folder it goes to `%LOCALAPPDATA%\BookReader\phone\`.
2. Copy the library and that `catalogue.json` into one folder on the phone. The
   catalogue sits at the top, beside the shelf folders.
3. Open the app and choose that folder. The grant is persisted, so it is asked once.

The books carry their own binding — front, spine, fore-edge, head, tail and back,
embedded by `tools/embed_surfaces.py` and STORED so they read by byte range. There
is no second pack of art to keep in step.

## Building it

Needs a JDK 17+ and the Android SDK. Android Studio's bundled runtime is both:

```
set JAVA_HOME=C:\Program Files\Android\Android Studio\jbr
gradlew assembleDebug
```

The APK lands in `app/build/outputs/apk/debug/app-debug.apk`, about 5.5 MB.
`local.properties` points at the SDK and is not committed; recreate it with
`sdk.dir=` if you build on another machine.

Install over USB with `adb install -r app/build/outputs/apk/debug/app-debug.apk`,
or copy the APK across and open it.

## Two things worth knowing before changing anything

**AGP 9 compiles Kotlin itself.** Applying `org.jetbrains.kotlin.android` alongside
it fails at apply time with "Cannot add extension with name 'kotlin'". The Kotlin
plugin is deliberately not in `libs.versions.toml`'s plugin list.

**`shouldInterceptRequest` is handed no request body.** There is no method on
`WebResourceRequest` that exposes one. A small shim, injected at document start in
`MainActivity`, moves a POST body into the query string, and `Routes.post` reads it
back from there. Without it every saved position, bookmark and setting is silently
empty — the reader would look like it was working.

## Sync

The app reconciles reading places with the desktop whenever it can see it: on
launch, on resume (throttled to once a minute), and immediately after you say who
you are, which is the one moment it is certainly wanted.

**The address is not typed in.** `tools/export_catalogue.py` writes the desktop's
LAN address into `catalogue.json`, so it arrives in the same file as the books and
is current by construction — re-stage the library and the address comes with it.
Empty when the reader is not sharing on the wifi, and then the app does not try.

**It is a native client, not `fetch()` from the pages**, for two reasons that are
each decisive on their own. The pages are served from an `https` virtual origin and
the reader is `http`, so the WebView blocks the call as mixed content. And
`cross_site()` in `reader/server.py` refuses a POST carrying an `Origin` that is not
its own. A native client sends neither header, and `cross_site()` fails open on
that — deliberately, so `curl` and `tools/` keep working, with the passcode as the
pairing. `Sync.kt` carries two cookies and nothing else: `rdev` for the device,
`rwho` for the reader.

**Why it needs no merge rule.** A position is keyed on (book, reader, device). A
client is the authority on the device it *is* and on no other, so it pushes its own
rows and pulls everyone else's, and two devices' rows cannot contend. The server
accepts an incoming position only for the caller's own device id whatever the body
claims, and only when it is not older than what is already there. Furthest marks
advance by position in the book and never by clock, on both sides. Bookmarks are
additive and deduped on where they point; deleting one does not travel, because a
missing row and a row the other side has not seen yet look exactly alike.

**Clearing does travel**, because it is recorded instead of inferred. A clear
writes a row in `cleared` — one per book, and the empty book id for all of them —
the watermarks cross in both directions, and a place at or older than one is
refused rather than welcomed back. It had to: a clear pressed on the desk deleted
39 places and the phone handed back the 6 belonging to its own device at the next
sync, so the row filled up again with books that device had never read, and the
phone's own row was never cleared at all. A place read *after* the clear still
arrives, which is the whole reason it is a watermark and not a block.

**Readers.** The desktop's list is the truth about who there is, because the ids
have to match or nothing can be filed against the right person. A phone that synced
before anybody added a second reader keeps its rows: they are moved onto the
matching desktop reader when the *names* agree exactly, which is unambiguous because
the server refuses two readers with one name. When they do not agree the local
reader is kept alongside and the picker decides — a guess there would attach your
reading to somebody else.

**One permission.** `INTERNET`, and `res/xml/network_security_config.xml` permits
cleartext because the reader is a plain HTTP server on a home network. That file
cannot say what it means — a domain-config takes hostnames and this is a LAN IP on a
lease — so `Sync.onTheWifi` refuses any address outside the private ranges before
opening a connection. That is the whole of the app's networking.

## Verified on a phone

Galaxy S23 Ultra, Android 17, driven over wireless adb, 2026-12-06.

The first launch of the sync build crashed, and crashed again every launch after:
`onUpgrade` asked who the version 1 rows belonged to before it had created
`readers`, so `SELECT id FROM readers` threw. The rows came through it untouched —
`SQLiteOpenHelper` holds a transaction around `onUpgrade`, so a half-done upgrade
rolls back whole, which is the failure to want. `createReaderTables` now runs first
and on every path; three tests in `tests/test_invariants.py` go red on the source
that crashed. `reader/db.py` had the same bug pointing the other way, and nothing
in the suite had executed the upgrade path — only the shape `onCreate` produces.

What was then measured on the device rather than argued from the source:

- the database came up at `user_version` 2, with `meta`, `readers` and **both**
  indexes present, so the index-survives-a-RENAME trap was really dodged;
- the phone's own reader was remapped onto the desktop's id by name, so its four
  saved places stayed its own rather than being stranded under a second Reader 1;
- its four rows reached the desktop, which went from 33 positions to 37;
- the desktop's 33 came back the other way, leaving both sides holding 37 positions
  and 28 furthest marks;
- one book sits twice in `positions` under two device ids, which is the whole
  reason the device is in the key.

Then the reading view itself, the same evening. `contentDocument` comes back
non-null, which is the one property the whole arrangement rests on. Page turning
writes `scrollLeft` on `BODY` — the spine documents are in quirks mode, so
`documentElement` would have been written to nothing — and the counter agrees
with the scroll arithmetic rather than merely moving: page 5 of 7 at `scrollLeft`
1440, which is 4 × 360. Turning past the last page of a document advances to the
next spine item. Reading carries on with the server stopped.

That run found two faults, neither of them visible from the desktop:

- **The save made when the app is put down wrote zeros.** It goes by
  `sendBeacon`, and the shim wrapped `fetch` alone, so it arrived carrying no
  body and `?: "{}"` read as spine 0, offset 0. A place at spine 3, offset 1643
  became spine 0 every time the app was backgrounded, and the zeroed row then
  synced to the desk. `furthest` only ever advances, so the book still reopened
  in roughly the right place and nothing looked wrong. The beacon now carries a
  string, which the shim can move into the query string before it has to answer,
  and a POST that arrives with no body is refused rather than guessed at.
- **The first launch after an update crashed.** `onDestroy` shuts the background
  pool down, and a catalogue callback already sitting on the main queue submitted
  to it afterwards. An update always destroys and recreates the activity, so this
  would have greeted every upgrade.
- **Five actions did nothing at all**, reported as two. A WebView answers no
  dialogs until the app says how: with no `WebChromeClient`, `alert` draws
  nothing, `confirm` returns false and `prompt` returns null, all three at once.
  So renaming a reader, adding one, removing one, clearing the continue row and
  clearing a single card each stopped at their first line — and the `alert` calls
  that would have reported a failure were silent in the same way, which is why it
  looked like two. "choose" worked, being the one reader action with no dialog in
  front of it. The pages were not the place to fix it; `AnswersTheDialogs` in
  `MainActivity` is.

## Still not run

`Sync.onTheWifi`'s refusal path, the only address it has ever been handed being a
private one. Bookmarks across the wire, there being none yet to carry. And a
second reader on the phone: the picker has only been exercised with the one
reader the desktop already had.
