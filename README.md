A reader for a library you already have
A local HTTP server and a browser front-end for reading epubs off your own disk, plus an Android app that reads the same pages with nothing to connect to. No accounts, no cloud, no catalogue service, and no copy of your books anywhere but where you put them.

The server is the Python standard library and nothing else — http.server, zipfile, sqlite3. There is no requirements.txt for it on purpose: a reader that stops working because a dependency moved is worse than no reader. Pillow is needed only by the cover and binding tools, at ten import sites in nine of the thirty-three files in tools/, and never by anything that serves a page.

run.cmd            reading at http://127.0.0.1:8787
run.cmd --lan      also reachable from the phone over wifi
It points at a folder of epubs. reader/config.py holds the default path, which is a Windows path on the machine this was written on — change that line, or set library in the generated config.json, and it reads your folder instead.

What is not in this repository
No books. Not one, and .gitignore refuses *.epub so a stray staging copy cannot sneak in. The library lives outside the tree; its location, not that rule, is what keeps it out.

No cover art, and no bindings. The pictures are large, they are made elsewhere, and most of them are somebody else's. What ships is the specification and the tools that build a binding out of whatever cover you already have.

No reading state. Your positions, bookmarks, settings and the server's signing secret live under %LOCALAPPDATA%\BookReader, generated per install.

A book describes its own appearance
This is the part worth reading even if you never run any of it.

The shelf draws your library as physical objects — spines on planks at their true relative widths, click one and it turns, click the cover and it opens on its spine hinge. That needs six pictures per book, and the question of where they live turned out to decide the whole design.

They live inside the epub, under bookreader/, STORED rather than deflated so a phone reads a face by byte range with nothing to decompress:

member	what it is	addressed by
bookreader/front.webp	the cover	book id
bookreader/spine.webp	the spine, lettered	book id
bookreader/edge.webp	the fore-edge: board │ page block │ board	book id
bookreader/head.webp	the top of the page block	book id
bookreader/tail.webp	the bottom of it	book id
bookreader/back.webp	the back board	a hash
All six are built 768 px tall, so no one surface is softer than the rest, and the board is a constant 14 px at 1536 — only the page block varies, because the block is what carries a book's thickness. The back is addressed by hash rather than by id because a back is shared: across the 1,150-book library this was built against there are 283 distinct backs, and there is no reason to describe the same board twice.

Two faces are not embedded at all — the page leaf and the inside-board pastedown, one pair of pictures shared by every book, which belong in the app rather than in a thousand copies of themselves.

The consequence is the whole point: copy an epub to a phone and its binding goes with it. No second pack of art to keep in step, no manifest to regenerate, nothing to re-derive when the library moves. One metadata tag inside the book records which build embedded it, so re-running is incremental.

tools/build_surfaces.py — builds the faces from an assembly manifest (needs Pillow)
tools/embed_surfaces.py — writes them into each epub
tools/verify_surfaces_embed.py — checks a whole library afterwards by reading central-directory CRCs only, so it can verify a book without opening it
MAKING-BINDINGS.md is how you do this for your own library. The house geometry with the two formulas that held for all 1,150 books, the complete assembly-manifest format the builder reads, what to share between books and why that is most of the work, and the commands in order. Making the art needs an image generator and a house style and so is not in here; everything downstream of the art is.

The phone
android/ is an Android app that serves the reader's own URLs to its own WebView, so web/ ships into it byte for byte and there is one pager, one position index and one chapter list rather than two that agree the day they are written. android/README.md has the detail, including the two findings that shaped it: the WebView will not render application/xhtml+xml at all, and a file:// origin would have made the reading view impossible.

Sync between the phone and the desktop is built rather than free. Positions are keyed on book, reader and device, so a client is simply the authority on the device it is, and the furthest point reached is resolved by position in the book, never by clock.

Converting
tools/mobi_to_epub.py turns MOBI and PRC files into epubs with nothing but the standard library — Palm database, PalmDOC LZ77, EXTH metadata, filepos anchors planted before decoding, and an HTML 4 payload re-emitted as well-formed XHTML. It refuses HUFF/CDIC compression by name rather than producing something broken. tools/convert_batch.py still hands other formats to Calibre if it is installed.

Tests
python -m unittest tests.test_invariants
425 tests, standard-library unittest, no pytest. All 425 are collected whether or not a library is present; 402 of them run with no library on the machine at all, and nothing fails or errors — 389 if Pillow is absent too. The rest skip through explicit guards, and one class-level skip stands in for 23 tests at once, which is why the number printed on this machine is higher without any test having appeared or vanished. Each test is written so it can actually fail, and most carry a note saying what makes it red.

Licence
0BSD — as permissive as open source gets: the MIT licence with the attribution requirement taken out. Use it, change it, ship it, sell it, credit nobody. The warranty disclaimer stays, because the alternative is personal exposure rather than generosity.

Nothing it depends on restricts that. Everything third-party here is permissive and none of it is copyleft: the four OpenDyslexic weights in fonts/ are under the SIL Open Font Licence 1.1 with their own fonts/OFL.txt alongside them, the committed Gradle wrapper jar and every Android dependency are Apache 2.0, and Calibre — which is GPL — is run as a separate process by one optional tool rather than linked. NOTICE.md lists all of it with what each one actually asks for, and a test derives that list from the build file so a new dependency cannot slip in unrecorded.

Where the reasoning is
There is a book in the repository to try it on: example/ holds Jack London's White Fang, 1906, public domain, 187 KB of prose and markup with no art. Five parts and twenty-five chapters, so the chapter menu has something real to show. example/binding/ holds one book's binding art and a manifest, so the art pipeline can be run rather than only read — the art there is a work in progress, so take the geometry as the example and not the look.

GETTING-STARTED.md is how you point this at your own library. The folder layout that becomes a shelf, the three optional data files and what each one buys, and what a first run prints. Measured against a library the reader had never seen: it works with one line of configuration changed.

DESIGN.md is the long document: what the pager's geometry is and why it is not negotiable by the book, why a repeated heading is not furniture, what counts as being in the library, and two standing lists — "Closed, by decision" and "Open, deliberately". PUBLISHING.md records what had to be true before any of this could be published, and what is still open.

Looking for a more turnkey experience?
If you like the concept of this project but would prefer a polished, ready-to-use application without managing your own server or artwork pipeline, I recommend taking a look at Biblio.

It is an independently developed ebook library and reader with an impressive 3D bookshelf, interactive book rendering and optional cloud synchronization.

I've personally tested it with some exceptionally large EPUBs, including a nearly six-million-word novel, and its 3D reading experience handled them remarkably well.

Our projects have different priorities. This project emphasizes self-hosting, accessibility, embedded artwork, content-driven book geometry and extensive customization. Biblio offers a more polished and approachable experience for readers who don't want to manage the underlying infrastructure.

I have no affiliation with Biblio. I simply think their work deserves recognition.

