# Publishing this

An assessment, not a plan. It was first measured on 2026-12-06 against the tree
at `30fa534`. **Two of its findings were wrong and are corrected below**, having
been re-measured on 2026-12-07; the corrections are marked where they fall.

## The short answer

The code is closer to publishable than it looks — closer, as it turns out, than
this document first said. On a clean clone with **no library at all**, the suite
collects 411 tests and runs 388 of them: **nothing fails, nothing errors, 29
skip.** With no Pillow either — the worst case a stranger can hand it — 375 run
and it is still clean. The repo contains no books and no cover art, and no
secret has ever been committed.

One thing stands in the way, and it reaches into the history. The rest is
decisions only you can make.

## What cannot go out

**The import manifests name where the books came from.** `data/import-*.json`
records a `src` path per book, and **55 lines across 5 tracked files** read like

    "src": "C:\\Users\\<you>\\Downloads\\1636 Mission to the Mughals (Eric Flint,
            Griffin Barber) (<three download sites, named in full>).epub"

The site names and the user name are redacted here on purpose. A document
explaining the problem should not be the fifty-sixth instance of it; `git grep`
over `data/` finds the real lines when they need finding.

That is a published, searchable record of the provenance of 1,150 in-copyright
novels, attached to a real name.

**Done, for the working tree.** All eleven manifests are untracked and
`data/import-*.json` is in `.gitignore`, with the reason written beside the
rule. The files stay on disk — they are the only record of what was imported
when — and nothing breaks, because nothing reads them by name: they are
arguments to `tools/import_books.py`, written by `reader/intake.py`.

**Not done, and not doable by deleting.** They are in **every commit**, so
publishing this history publishes them. That means either rewriting history or
starting a fresh repository at the current tree with no history at all. Of the
two, the fresh repository is the honest option — a rewrite leaves the old
objects reachable anywhere the repo has already been cloned or backed up, and
this one has never left the machine, so there is nothing to outrun.

Losing the history costs little here. The commit messages are good, but they
describe work on a private library; none of them is load-bearing for someone
reading the code.

**The books and the art.** 1,744 MiB of epubs and 3,206 MB of cover images.
Both already live outside the repo and should stay there. This is not a cleanup
task, it is a property of the design worth stating in the README: the reader
points at a folder you already have.

## What is already right

Worth knowing, because it is the part that usually goes wrong.

- **No secret has ever been committed.** The tree and the 35 commits that
  existed when this was scanned were swept for assignment-shaped secrets;
  nothing. The three added since are a converter, a title fix and this document.
  The server's own `secret` lives in `%LOCALAPPDATA%`, outside the repo, and is
  generated per install.
- **The fonts are licensed and the licence ships with them.** `fonts/OFL.txt`
  alongside the four OpenDyslexic `.woff2` files.
- **The server is pure standard library.** Pillow appears only inside the cover
  and binding tools, at ten import sites in nine of the thirty-three files in
  `tools/` and nowhere in `reader/`, so a reader install needs nothing but
  Python. Re-measured 2026-12-07.
- **The only tracked binaries are two page textures and the launcher icons.**
  `leaf.webp` and `pastedown.webp` are shared by all 1,150 books, which is why
  they are in the APK rather than in the epubs.
- **132 tracked files, 13 KB of data.** It is a small repository, and smaller
  than it was: untracking the import manifests took `data/` from 117 KB to 13.

## What needed building — and mostly did not

Both of the items that stood here were wrong, in the same way: **the probe that
produced them had been run under `python -I`**, which suppresses the user
site-packages and so hides Pillow. The errors it reported belonged to the
instrument.

**Correction 1: the seven errors were not about a missing fixture library.**
They were `SystemExit: Pillow is not installed` — `tools/build_surfaces.py`
exits on import without it, and `TheFaceSetHasOneAuthor` (6) and
`SurfaceGeometryRoundTrip` (1) import it. With Pillow present they pass with no
library anywhere; without Pillow they would have errored on a machine that had
the whole library. The claim that a fixture library would fix them was never
tested, and would not have.

The repo already had the right idiom for this in three other places — `try:
import PIL / except ImportError: raise unittest.SkipTest`, with a comment saying
a `SystemExit` here reads as a broken tool rather than an absent dependency.
Those two classes now use it, so **a stranger who clones this and runs the suite
before installing anything sees skips, not seven errors.**

**Correction 2: no test ever stopped being collected.** The suspicious
"331 collected without a library against 367 with one" was arithmetic, not a
hole. Both conditions collect every test — measured directly, 411 and 411. What
differs is what unittest *counts*: `ReadersAndTheirPlaces` raises
`unittest.SkipTest` in `setUpClass`, and a class-level skip is reported as **one
line standing in for all 23 of its tests**, none of which increments `testsRun`.
388 run + 23 behind that one line = 411. Every other library-gated test is
guarded per method and is counted as a skip in the ordinary way.

So the worry was the right worry — a test that quietly stops being collected
does read exactly like a test that passes — and the answer is that it is not
happening here. A fixture library would still be a nice thing to have. It is not
load-bearing for publishing, and no longer blocks anything.

## The images, which is the part worth documenting

This is the piece that would make the repo interesting rather than merely
useful, and it documents well because the design already explains itself.

Every book carries its own binding **inside the epub**, under `bookreader/`,
STORED rather than deflated so the faces read by byte range with nothing to
decompress. Six faces: front, spine, fore-edge, head, tail and back, all built
at 768px tall so no one surface is softer than the rest. Five of them are
addressed by book id; **backs are addressed by hash**, because a back is shared
between books and there is no reason to store it twice.

The consequence is the thing worth saying out loud: **a book describes its own
appearance.** Copy the epub to a phone and the binding goes with it. There is no
second pack of art to keep in step, no manifest to regenerate, and nothing to
re-derive when the library moves.

What can be published is the specification, the builder (`tools/build_surfaces.py`),
the embedder (`tools/embed_surfaces.py`) and the verifier — which reads
central-directory CRCs only, so it can check a book without opening it. What
cannot be published is the art itself, and that is the right division: the tools
build a binding from whatever cover a reader already has.

**Written up, and that gap is now closed.** `MAKING-BINDINGS.md` is the whole
pipeline: the house geometry with the two relationships that held for 1,150 of
1,150 books, the complete manifest format the builder reads, what is shared
between books and why that is where the saving is, and the commands in order.
Every number in it was measured rather than remembered — which was worth doing,
because one figure carried forward in my head predated the front becoming a
built face and was out by a factor of two and a half. Two derived tests keep it
honest: every manifest key the builder reads must appear in the document, and
the builder's own output height and quality are compared against it rather than
typed twice.

## Decisions that are yours

- **Identity.** Every commit is authored under your own name and **a real
  personal email address — public and permanent once pushed.** It is not written
  out here, for the same reason the receipts are not: `git log -1
  --format=%an %ae` shows it. This is the one thing on the page that is not
  about ownership and so
  is not answered by not wanting any. You have said you want no credit; an
  address in 41 commit headers is not credit, it is a contact detail, and it is
  the usual reason people set a GitHub noreply address before a first push
  rather than after. A fresh repository is the moment to choose it, because the
  first commit is written then.
- **The library notes.** Decided: they stay private. Seven documents —
  `SERIES-GAPS.md`, `CANON-GAPS.md`, `VALDEMAR-MISSING.md` and four
  `COVER-PROMPTS*.md` files — describe one particular collection and what is
  missing from it. Nothing in them is sensitive, but they are about a shelf
  rather than about the software, and they went out in the first public push
  before that was decided. They are now `export-ignore`d in `.gitattributes`,
  so `git archive` leaves them behind by construction, and a test derived from
  the filenames means an eighth note cannot slip out the way the seven did.
  **If you are reading this in the public copy, those files are the reason the
  shelf-notes test skips rather than runs.**
- **A licence.** Settled, and it was the easiest decision here: **0BSD** —
  the most permissive licence still recognised as open source, being MIT with
  the attribution requirement removed. Take it and use it; nothing is wanted
  back. The copyright line names you only because a grant has to come from
  somebody, and a licence signed by nobody is weaker to rely on than one with a
  name on it; it makes the permission effective rather than staking a claim.

  **The expected restriction turned out not to exist.** Every third-party
  component was measured rather than assumed, and none of them is copyleft: the
  fonts are OFL 1.1, which binds the font files and not the software; every
  Android dependency and the committed Gradle wrapper jar are Apache 2.0; Pillow
  is build-time only and never imported by `reader/`; and Calibre, the one GPL
  thing in the picture, is invoked as a separate executable by one optional tool
  and is neither linked nor shipped. `NOTICE.md` records all of it with the
  actual obligation beside each, and a test derives the list from
  `libs.versions.toml` so a new dependency cannot arrive unrecorded.

  **There is nothing further to move to.** A public-domain dedication was
  considered and is not an improvement: CC0 is well drafted but expressly grants
  no patent rights, and some projects decline it for code on that basis, while
  the Unlicense attracts drafting criticism and some organisations will not
  accept it. Either would make this harder for somebody to adopt while changing
  nothing about what they may do with it, which is already everything. 0BSD is
  the floor. Per-file SPDX headers were not added — one line in fifty-odd files
  would bury every real change in the next diff — but `LICENSE` carries its
  SPDX identifier.

## What is now here that was not

- **`README.md`.** There was none. It is the front door: what the thing is, what
  is deliberately absent from the repository, the binding spec in a table, the
  phone, the converter, and how to run the tests. The binding section is the one
  you asked for — a book describing its own appearance is the idea worth
  publishing, and it is the part a stranger cannot infer from the code.
- **`LICENSE`**, above.
- **The import manifests, untracked**, above.
- **Two Pillow guards**, above.
- **`NOTICE.md`**, the third-party inventory, measured against the tree rather
  than remembered.
- **Eighteen tests that hold the front page honest**,
  `WhatThePublicRepoPromises`. A document cannot be caught by a compiler, and
  three of these documents are now places where something else's truth is
  written down a second time: README.md's binding table is checked against
  `reader/surfaces.KINDS`, the two shared page faces are asserted *not* to be
  described as members of every book, `NOTICE.md` is checked against every
  dependency group pinned in `libs.versions.toml` and against the two
  third-party binaries actually in the tree, `fonts/OFL.txt` must still carry
  the reserved-name clause, `LICENSE` must still carry its warranty disclaimer,
  the ignore rule for the import receipts must be present — because the next
  import writes eleven more — and the 22 generated pictures are counted against
  the paragraph that explains where they came from, so a 23rd cannot arrive
  undescribed.

## The pictures: answered, and more interesting than expected

This was the last thing that could have gone wrong quietly, and it is settled.
The 22 pictures in the tree — the launcher icons at five densities, the page
leaf, the pastedown — were **generated in Google's Gemini image generator from
prompts you wrote**. That splits into two questions that are easy to run
together and should not be:

- **Does Google claim anything?** No. Google's Terms of Service say that where a
  service lets you generate original content, Google will not claim ownership
  over it. Nothing is owed upstream, and no terms require attribution.
- **Do you own them?** Unsettled, and now not claimed. The usual position is that
  output produced without human creative input cannot be registered for
  copyright, and a prompt has generally not been treated as sufficient on its
  own.

The documents said "the author's own" before this was known, which was the wrong
description; `LICENSE` and `NOTICE.md` now grant whatever rights exist and claim
no more. For anyone using the repository it changes nothing — 0BSD asks nothing,
and a picture with no copyright is freer than one with — but the repository now
says something true instead of something convenient, and a test counts the
pictures against the paragraph so a 23rd cannot arrive undescribed.

## Open questions I could not answer

- Whether `reader/config.py`'s default library path should become a first-run
  prompt rather than a constant. It is one line, and it is the first thing a
  stranger hits — but it is **not** free: `tests/test_invariants.py` takes
  `HAVE_LIB` from that same constant, so changing the default without a config
  or an environment variable behind it would silently drop this box from 411
  tests run to 388. Worth doing; worth doing deliberately.
