# Book reader — standards

Decisions, with the reason each one was made that way. Overrule any line; the reason is there so you can see what it costs.

Library: `%USERPROFILE%\Downloads\Library`, 706 epubs, 105 top-level series folders, 0.82 GB. Measured from a 12-book random sample: every book is EPUB 2.0 with an NCX table of contents and a `<meta name="cover">` cover image. Spines run 21–84 documents. So chapter navigation is available for the whole library, uniformly — no per-book special cases.

Measured across all 706, not sampled:

| | |
|---|---|
| cover image present | 704 (687 via EPUB2 `meta name="cover"`, 17 by manifest naming) |
| no cover at all | 2 — Wheel of Time 11 and 12 |
| format | 703 JPEG, 1 PNG |
| median cover | 607 × 1007 |
| **under 400px wide** | **126** — too small for a shelf tile |
| of those, under 200px | 62, mostly web thumbnails around 160 × 240 |
| not book-shaped | 2 — Jim Baen's Universe magazine banners, 382 × 162 |
| aspect ratios 0.5–0.8 | 99.7%, which is the positive check that the header parse is real |

So the cover job is **128 books**, not two. Worst-hit: Star Wars (38), Sword of Truth (12), Pern (6), RCN (6).

---

## 1. What it is

A local HTTP server on the Windows box and a browser front-end. Desktop reads it at `localhost`; the phone reads the same pages over wifi, with no install and nothing to manage, and position sync between devices comes free because the server holds the state — for as long as both devices can see the server.

**And an Android app, which is true of none of that**, because reading over wifi stops working the moment you leave the house. It is an install, it keeps its own copy of the books, and its sync has to be built rather than inherited. That price was weighed and paid; `android/README.md` holds the detail.

**What the two clients share is the DATA, not the presentation.** `catalogue.json` and the books are the contract. The pages and the behaviour come from `web/` so there is one pager, one position index and one chapter list — two of those would agree the day they were written and drift quietly afterwards. But a 375px screen and a 1600px one want different layouts, and pretending otherwise only pushed phone concerns into the desktop's stylesheet; so every page links `/static/device.css` last, empty here and the app's own there. Width-driven layout stays in the shared `@media` blocks, because a narrow desktop window deserves it too. Device-driven layout — finger-sized targets, safe-area insets, no hover states — is the app's.

**The app cannot be fed what the desktop serves.** Chapters go to it as `text/html` rather than `application/xhtml+xml`, because the Android WebView will not render that type at all — it offers it as a download, and inside a sandboxed iframe that is a blank page. That has a cost, and it is paid rather than carried: `reader/epub.py:media_type` chose XHTML because the HTML parser ignores self-closing syntax and a `<script/>` swallows the rest of a document. Its own figure of 19% is the wrong one for this question — it counts every non-void self-closing tag, and almost all of those merely misnest with every word intact. The kind that EATS the file is the raw-text elements alone: measured here, 1,837 documents in 47 books, 3,518 tags, worst case 315,562 characters swallowed, and a real one yielding 0 characters of text in Chromium against 1,822 after repair. So `Routes.kt` closes those nine elements in transit, only where the type had to be downgraded, writing nothing back to any book. A self-closing `<div/>` is left alone: the parser misnests it and the text still arrives.

**Non-goals for v1**, stated so they don't creep in: highlights and annotations, in-book full-text search, searching book *bodies* library-wide, OPDS, dictionary lookup, read-aloud, PDF reading, and the import pipeline.

---

## 2. Who it runs as, and what can reach it

**Process.** Python 3.14.2, standard library only — `http.server`, `zipfile`, `sqlite3`. No pip packages. A reader that stops working because a dependency moved is worse than no reader.

**Identity.** A normal user process running as you. Not a Windows service in v1.

**Started by hand**, from a `.cmd` you double-click or pin. Not the Startup folder yet. Reason: a reader you start when you want to read is honest about what is running; a forgotten background service quietly serving your library to the network is not. Promote it to a Startup-folder shortcut once it has earned that, which is a one-line change.

**Binding.** `127.0.0.1:8787` by default — nothing on the network can see it. One config flag switches it to `0.0.0.0:8787` for the phone.

## The furniture detector was calling prose furniture

`tools/find_running_headers.py` proposes books whose text carries page furniture. Its
guard against markup leftovers was `len(WORDY.findall(t)) >= 2` with
`WORDY = [A-Za-z]`: two LETTERS, not two words. So "The" counted as a line of language,
and a pronoun repeats on every page of every book.

It reported **382 counts of "The"** as page furniture in one Star Wars novel, and named
**22 books** as needing their text edited. Not one of them did. What the 22 actually
repeat is prose:

- Safehold's scene datelines - *Kingdom of Old Charis*, *City of Manchyr,*
- Balefires' bibliography entries
- *"Aye, aye, sir."* in Insurrection, which is dialogue
- *Lyrics: Mercedes Lackey* in Arrow's Fall, a song credit
- `* * *` scene breaks, 114 of them, in a Valdemar anthology

Editing any of that out would have cut genuine text from the library.

Fixed by counting words (`[A-Za-z]{2,}`, at least three) and adding a length floor of 12
characters, since a short line repeats for ordinary reasons. The library went from
7 heavy / 15 some / 684 clean to **0 heavy / 2 some / 704 clean**, and the two remaining
are the scene breaks and the bibliography, both correctly left alone.

**The detector never had the power to damage anything**, and that is the part worth
keeping. It only proposes; `tools/strip_running_headers.py` decides, on a far stricter
rule - a block is removed only when its ENTIRE text is the book's own title or author.
Run across all 706 books while the detector was still claiming 22 were affected, that
tool found nothing to do. The safety was in the narrow rule, not in the survey.

The detector still over-reports: `"Aye, aye, sir."` is four words and twelve characters
and is caught by the bite test deliberately, as a reminder that this produces candidates
for a person to judge and never a list to act on.

## A page's running header is not a chapter name

When a book's NCX names no chapters, the shelf falls back to labelling each spine
document by its own first heading. Roc and a Hard Place is 160 page-documents, every
one headed "2 PIERS ANTHONY", "6 PIERS ANTHONY" - so the chapter menu was a list of the
author's name with page numbers.

The distinctness test already guarding this could not see it. It compares the raw
strings, and the page number makes every running header unique, so 160 identical
headers read as 160 distinct chapter names.

**The number is not what separates furniture from a heading, and assuming it was nearly
shipped a disaster.** The obvious fix - compare with the digits removed - was measured
across the library before being written, and it would have blanked "Chapter 1",
"Chapter 2" in **155 books**, because those collapse to "Chapter" exactly the same way.
A quarter of the shelf would have lost its chapter menu to fix three books.

What separates them is the CONSTANT TEXT. A running header repeats the book's own author
or title; a chapter heading repeats a structural word. So a dominant repeated label is
treated as furniture only when its words match this book's own author, title or
filename. Measured with that condition: 3 books affected, all 155 "Chapter N" books
untouched.

Blanked one label at a time, not all at once, because a book can carry both: Night Mare
has real chapter titles on some pages and a running header on the rest, and an
all-or-nothing rule throws the real ones away with the furniture.

What this does NOT fix, and will not be made to:

- **Geis of the Gargoyle** has headings, but they are in-text fragments - "WHEN PASSING
  THIS BOG BEWARE", "IRIS" - varied rather than repeated, so the rule correctly does not
  fire. Improving it would mean guessing which fragments are chapter openings, and a
  guess that is wrong is worse than a label that is plainly generic.

Five ablations hold it, each proven to go red: blank nothing, drop the author/title
condition (the blunt version), compare raw labels so the page number hides the repeat,
blank the whole book instead of each label, or accept a minority repeat.

**Correction, measured 2026-11-22.** This section used to also list *By Heresies
Distressed* as beyond help, on the grounds that it "has one NCX entry and no headings
anywhere in its 88 documents". The one NCX entry is right; the rest is not. The book
carries headings in **76 of its 88 documents** - `.I.`, `II.`, `.IV.` for the sections,
and place names like "Kingdom of Charis" and "Markovian Sea" between them. It was being
left generic by the distinctness test below, not by an absence of structure, and it is
one of the 20 books the next section repairs.

## A heading that repeats is not thereby furniture

The rule above blanks the labels that repeat THE BOOK'S OWN NAME. A second test then
required 80% of whatever survived to be unique, and threw the whole set away otherwise.
That test was written before the furniture rule existed and the two no longer mean the
same thing: after the furniture is gone, what is still repeating is the book's shape.

Measured across the shelf, 47 books are rejected by that test alone, and in every one
the repetition is structural:

| book | repeating label | headings |
|---|---|---|
| To End in Fire | "Mesa System" x19, "Sol System" x17 | 144 of 211 |
| Off Armageddon Reef | ".I." x15, ".II." x15 | 88 of 110 |
| Warheart | "CHAPTER" x59 | 84 of 89 |
| Fireships | "BETAPORT, VENUS" x12 | 56 of 56 |

So To End in Fire was discarding 144 place names to offer "Part 1...211", and Fireships
discarded a heading on *every single document*.

**Repeats are now numbered instead of discarded**, and how depends on whether the label
IS the structure or is merely duplicated - two different things:

- **The dominant label**, meaning one string that is at least half of everything the
  headings say, carries no identity of its own. Warheart heads 59 of its 84 documents
  "CHAPTER" and nothing else, so the occurrence *is* the chapter number: "CHAPTER 1"
  ... "CHAPTER 59".
- **Any other repeat** is an accident, nearly always a contents page carrying the same
  text as the chapter, so only the later ones are marked: "Chapter 32", "Chapter 32 (2)".

Testing "does the label already end in a digit" instead was tried first and measured
wrong on the real shelf: "CHAPTER ONE" and "PROLOGUE" appear exactly twice in The City
Who Fought and came out "CHAPTER ONE 1", "PROLOGUE 1". Half of all headings is not an
arbitrary bar - it is where a word stops naming a chapter and starts being the word the
book uses for every chapter.

A label with no letters AND no digits is blanked rather than numbered: "***" heads eight
documents of Grantville Gazette VI, and "*** 1" is worse than the "Part 3" it replaces.
The guard checks for digits too, because Lord of the Isles numbers its sections "10",
"11", "12" with no word at all, and a letters-only test would blank real chapter numbers.

**Measured on the library, old reader against new:** 864 books, 844 identical, **20
changed, every one of them losing generic labels and none gaining any**. Across the
shelf, generic "Part N" entries fall from 4,605 to 3,008. No book's entry COUNT changes,
so no reading position moves - a position is a spine index and an offset, and the menu
addresses the same destinations either way.

Four ablations hold it, each proven to go red against the new tests: never number
anything (the old behaviour), drop the dominance branch, treat every repeat as dominant,
or keep labels that have no letters or digits. A fifth - removing the furniture call so
running headers get numbered instead of blanked - is NOT caught by those tests, because
they exercise the two steps directly; it is caught by
`test_the_real_book_no_longer_shows_the_authors_name`, measured against the whole suite
rather than assumed.

### A heading is not always an `<h1>`

The label scan read `<h1>`-`<h6>` only, and a converter that marks its chapters with a
styled paragraph instead got nothing. Six Tales of Alvin Maker novels and Songmaster
arrived with menus of "Part 1".."Part 32" although every document IS a chapter:
Seventh Son writes `<p><span class="bold">Chapter One -- Bloody Mary</span></p>` and
Songmaster `<p class="P-h"><span class="S-T2">Prologue</span></p>`.
`tools/rebuild_nav.py` was right to refuse them - "only N documents carry a heading" -
because the gap was in the reader, not the books.

So a document with no usable heading now gets `_paragraph_label`: the paragraphs at the
very start of the body, stopping at the first that is not heading-shaped, up to two of
them joined with " - " because a part name and a chapter number are often consecutive
(Songmaster's third document opens "ESSTE" then "1").

**Heading-shaped is deliberately hard to satisfy**, and that is the whole design. Only
three forms qualify: a structural word (chapter, part, book, prologue, epilogue,
interlude, foreword, afterword, preface, introduction), an all-capitals line, or a bare
number or roman numeral. Accepting any short first paragraph would label a heading-less
novel with forty lines of opening dialogue - which READS like a chapter menu and is
worse than "Part 1", because "Part 1" is visibly a placeholder and a line of dialogue is
not. The scan also strips `<head>` first: its `<title>` is a running header repeated in
every document of the book, "The Lord of the Rings" on all 89 of them.

One bound differs from the heading path. A `<h1>` label must be longer than one
character, because a single character there is usually a dropped cap; a paragraph label
need only be non-empty, because on that path it can only be a chapter number - and
Songmaster's chapters are numbered "1".."9".

**Measured on the library, old reader against new:** 1,119 books, **46 menus changed,
45 of them losing placeholders and none gaining any**. Generic "Part N" entries fall
from 3,494 to 3,092; books that were entirely placeholders fall from 106 to 92. **No
book's entry count changed and no entry's target changed** - navigation is identical and
only the labels moved, which is what makes this safe to apply to a shelf already in use.
It repaired 39 books beyond the seven it was written for, among them four Xanth volumes
and The Masterharper of Pern, whose NCX has no navPoints at all.

The forty-sixth book is The Magic Fart, which looks neutral and is not: its four
placeholders became "Part 1: Challenge" .. "Part 4: Fart Off", the book's own part
titles. A count of labels beginning "Part " cannot tell those from placeholders, which
is worth remembering before trusting that number anywhere else.

Three ablations hold it, each proven red: return no paragraph label at all (the old
behaviour, 4 of 8 red), restore the `1 < len` bound (3 red), or accept any paragraph
under 80 characters (2 red). The third caught a hole in the tests themselves - it was
green until a SHORT line of prose was added as a fixture, because the long prose fixture
was refused on length whatever the shape rule said.

**What this does NOT reach: a book whose OWN table of contents says "CHAPTER" 72 times.**
All of the above is the SPINE fallback, which only runs when the TOC is unusable. The
Cole Protocol has a perfectly navigable NCX whose entries read "PROLOGUE", "PART I",
then "CHAPTER" seventy-two times over - 72 of its 77 entries, every one a distinct and
correct destination with an undistinguished name. The menu is therefore built from the
TOC and never reaches the numbering above. Measured across the shelf, **2 books are in
that state, both Halo: The Cole Protocol (72 of 77) and Ghosts of Onyx (41 of 48).**

It is deliberately left alone. Numbering a real TOC means overwriting what the book
itself says its chapters are called, and the same code would renumber a book that
legitimately repeats a section name. Two books is not worth that risk, and the entries
do navigate - they are dull, not broken. Recorded here so a later walk of the data
finds the ruling instead of rediscovering the symptom and assuming the fix above failed.

## A thread is written down, not guessed

Star Wars names its sub-series in its own titles, so a rule can find them. The 1632
books do not: they are written in storyline threads -- Mainline, Germany, Russia, Italy
and the Papal States -- and nothing in "1636: The Kremlin Games" says which one it
belongs to. The threads come from the series' own publisher at
author.1632magazine.com, so they are recorded in `data/subseries.csv` as data rather
than inferred.

- **The mapping is keyed on the FILENAME, not the shelf title.** The title comes from
  the book's embedded metadata, which on a file from a sharing site is whatever the
  uploader typed -- "1636_The Vatican Sanction", "1636: The Saxon Uprising-ARC". The
  filename follows this library's own convention and is the dependable one.
- **A written-down thread beats a guessed prefix.** Otherwise a stray colon in a title
  could quietly overrule the publisher's structure.
- **The same "at least two books" rule applies to both.** India holds one book until
  *Mission to the Mughals* arrives, so it stays loose rather than becoming a heading
  with a single book under it, and appears by itself once its second lands.
- **`series` is still never rewritten**, so genres, accent colours and the catalogue are
  untouched. Nothing moved on disk.

The result: Mainline 8, Germany 6, Italy and the Papal States 4, Russia 3, and three
books loose -- the *Ring of Fire* anthology, *Music and Murder*, and *Peacock Throne*
waiting for its thread-mate.

One test had to be re-aimed rather than relaxed. "Sub-series grouping fires only inside
Star Wars" was true when it was written and stopped being true the moment 1632 was
mapped on purpose. The invariant worth keeping is about the GUESS -- a title-prefix
sub-series outside Star Wars still fails the test; a mapped one does not. A test whose
premise the design has outgrown should be re-pointed at what still holds, not deleted
and not weakened until it passes.

Five ablations hold it, each proven to go red: ignore the mapping, match the title
instead of the filename, let a one-book thread make a heading, let the guess beat the
mapping, or stop loading the file at all.

## A reference page that admits it is incomplete is not a canon

The gap check compares the shelf against a pinned list of what was published. For seven
series that list came off Wikipedia. For 1632 it should never have: the page carries
maintenance tags, and its own Ring of Fire Press section says it is "not exhaustive"
and mentions about fifty further titles it does not name. A gap count taken from it is
a floor wearing a total's clothes, and the report said so in a `low` confidence note
that was easy to read past.

The publisher keeps the real list. `author.1632magazine.com` has a page of every title
by publication date and a second page that sorts them into storyline threads. Read on
2026-11-20, the two together give **107 titles against Wikipedia's 36**, and the shelf
holds 30 of them.

- **A list is only as good as what it says about itself.** The publisher's page still
  excludes two things by its own statement: the individual magazine issues — 102
  *Grantville Gazette* issues between 2004 and 2022, plus the *Eric Flint's 1632 &
  Beyond* run — as against the nine numbered *Gazette* anthologies, and the Baen eARCs.
  Both exclusions are recorded in the note the report prints. Confidence went from `low`
  to `high` because the source changed, not because the number got bigger.
- **Out of print is not the same as missing.** Fourteen titles sit under the site's own
  "Not Currently Available" and "No Longer Available" headings. They belong to the
  series and cannot be bought, so they are grouped apart from the storyline threads
  rather than mixed into them; in a thread group they read as a shopping list. A test
  fails if one of them is ever filed under a thread.
- **Two titles appear on both sides.** *Fire on the Rio Grande* and *No Ship for
  Tranquebar* are listed as no longer available **and** as 2026 republications. The
  later date wins. *Second Chance Bird* is left out entirely because the site says
  *Saving the Dodo* replaced it — one book under two names, and counting both would
  invent a gap.
- **The two publisher pages disagree with each other.** The storyline page says *1637:
  The Transylvanian Decision* was published in 2023; the publication-date page puts it
  at November 2022. It also lists *1635: The Weaver's Code* in a thread while the
  publication-date page does not list it at all, so it is pinned with no year and the
  disagreement written beside it.
- **The matcher was checked in the direction that cannot be seen.** Walking the canon
  and asking "is this on the shelf?" only ever finds books you lack. A shelf book that
  matched *nothing* is the quiet failure, because it means either the matcher is broken
  — so a book already owned is on the shopping list — or the publisher's list omits
  something. Walking it the other way: 29 of 29 books in the 1632 folders matched
  exactly one canon title each, none matched two, and no canon title was claimed by two
  books. *Time Spike* matched and was reported as shelved under `Assiti Shards`, which
  is where it is.
- **Three of the new tests passed their own ablation.** Each was carried by the shelf
  title rather than the route its docstring named, so the thing it claimed to pin could
  have been deleted with the test still green. Re-aimed with fixtures whose embedded
  title genuinely cannot match on its own — the real shapes off this shelf,
  `1636_The Vatican Sanction` and `1636: The Saxon Uprising-ARC`. Eight ablations, eight
  red.
- **The subtitle rule runs one way only.** A shelf title may extend a canon title with a
  subtitle, because *Grantville Gazette* and *Grantville Gazette Volume I* are one book
  and five volumes read as missing without it. The reverse must never match, and that is
  what keeps *Time Spike* from ticking off *Time Spike: The Mysterious Mesa* and *Time
  Spike: The First Cavalry of the Cretaceous*, both published in 2026 and neither owned.
  Making the rule symmetric is the obvious-looking tidy-up and hands you both sequels as
  owned.
- **No thread mapping changed.** The richer thread list covers books not on the shelf.
  Of the four 1632 books still without a heading, *Ring of Fire* is in no thread group on
  the publisher's page at all, *1635: Music and Murder* is the only "Humorous and misc."
  book here, and *1637: The Peacock Throne* is still waiting for *Mission to the
  Mughals*; the *Gazette* volumes are their own shelf. One book under a heading is worse
  than no heading, so three of the four stay loose by the same rule as before, and
  *Ring of Fire* stays loose because the page does not say where it goes.

## Importing books

45 books arrived as PDFs on 2026-11-20 and went in through `tools/convert_batch.py`
(calibre, the same route the library's existing "converted from pdf" books came by) and
`tools/import_books.py`, from a manifest kept in `data/`.

The import tool writes to the library, which nothing else here does except the cover
embedder, so it is built to be boring: dry run by default, every source opened and
required to parse and carry text BEFORE anything is copied, a refusal rather than an
overwrite on any collision, renames performed highest-number-first so one never lands on
a name still in use, and the catalogue rewritten once at the end with the row count
checked against the file count.

### Adding a book without writing the JSON

Everything above still happens, and `tools/import_books.py` is **unchanged** — but the
manifest no longer has to be typed. `/intake` takes the decisions and leaves one command
to run.

The division is the design. The page stages the file under
`%LOCALAPPDATA%\BookReader\intake\<token>\` and writes a manifest beside it; the command
still does the moving. So the promise in section 2 survives a feature whose whole purpose
is adding books, and nothing joined the list of things that write to the shelf.

**Why there are two moments with a command between them.** A cover override is stored as
`<book_id>.<ext>`, and a book's id is `uuid.uuid4().hex[:16]`, minted the first time a
scan sees the file (`reader/db.py:217`). It is not derived from the path or the bytes, so
there is no id to stage art under until the book is actually in the library. You drop the
art during the import; **Finish** installs it afterwards, rescanning first and then
finding the book by the relative path the manifest already decided. Never by title —
`reader/library.py:64` records what a title match costs here: ~300 false positives when
this library was built, because a book's embedded title and its filename legitimately
differ.

**What it refuses, and what it only mentions.** Refused: nothing arrived, over 64 MB, not
a zip, will not parse, no spine. Those five were measured against all 1125 books on the
shelf and refuse none of them. Everything else is reported, and that line was drawn from
the measurement rather than from taste — a `mimetype` entry that is not first in the
archive would have rejected three books already here (*Earth Awakens*, *The Hive*, *We Can
Remember It for You Wholesale*), and the 20,000-character floor the command applies would
have rejected a Star Wars short story of 3,430. A guard that rejects what the library
already holds is a defect introduced, not a standard upheld. The thin-book note says what
the command will do about it, so you learn before running it rather than after.

**Three things the page checks that the command cannot.**

- **The order is zero-padded.** `import_books.py` uses the value verbatim, so a `7`
  produces `7 - Title - Author.epub` and a shelf that sorts wrong; nothing there catches
  it.
- **No `" - "` in the title or author.** `library._parse_filename` splits on the last one,
  so such a name reads back with a different author. Refused rather than noted — the
  filename is the book's identity on disk.
- **What the shelf will actually display.** The shelf prefers a book's own `dc:title` and
  `dc:creator` over the catalogue, so a field that disagrees with the file is a row that
  disagrees with the screen. Both are shown and the difference flagged. No command-line
  run tells you this.

**The uploaded filename is kept**, sanitised. Not cosmetic: the catalogue's `source_file`
comes from `basename(src)`, so a staging name invents a provenance that has to be
corrected by hand afterwards — exactly what the seven-book Harry Potter import needed. Two
guards protect the staging folder from a name out of a browser and only one is
load-bearing: the illegal-character strip removes both separators outright, so the split
above it cannot be ablated into a failure. What the split buys is the last *segment*
rather than a mashed-together name, and it has its own test for that.

**Inserting at an occupied slot** is the arithmetic worth handing to a machine. The
renumber array is the hardest part of a manifest to write by hand, and the page derives it
from the shelf already in memory — minimally: the run from your slot up to the first gap,
highest-first. A shelf of 1,2,3,5,6 taking a book at 3 moves only book 3. Every rename is
a chance for a reading position to come unstuck, so two bought for nothing are two too
many. They do not in fact come unstuck — `db.identify` falls back to the book's
`dc:identifier` and then to a size-plus-ends fingerprint, so a renumbered book keeps its
id and everything hanging off it — but that is asserted in a test rather than assumed,
because it is the reason the offer is safe to make.

**Picking a book already on this machine** is confined to `intake_roots` in the config,
`~\Downloads` by default. That route is a read of your filesystem over HTTP, and the
honest shape of it is a few places you chose. The confinement applies to the POST that
stages one as well as the GET that lists them — a gap found by ablating rather than by
reading, because removing it turned nothing red at the time.

Things worth knowing for next time:

- **A download site stamps itself into the text.** 29 of the 45 carried the site's
  own domain as a standalone block, 1,081 times between them — the name is not written
  out here, because the tool does not need it written down: it arrives through a new
  `--extra` option, one string per run. The rule is still whole-block exact match, so a
  sentence that merely mentions a site is untouched.
- **The embedded title is whoever uploaded the file.** The shelf prefers a book's own
  metadata over the catalogue, which is right in general and wrong for a shared file:
  one arrived as "Manticore Ascendent 04 A Call to Insurrection", typo included.
  Corrected with calibre's `ebook-meta` on the ten that were genuinely wrong. The
  Valdemar anthologies were left alone -- their short titles are the real published
  ones, merely shorter than the catalogue's.
- **Three are advance copies**, labelled "(ARC)" or "(eARC)" the way the library already
  labels *Mission of Honor (ARC)*. An ARC is not the published text and should not
  pretend to be.
- **44 of the 45 arrived with a generated placeholder cover.** Calibre has at least two
  templates: a plain gradient scoring ~0.95 on the row-uniformity check and an
  ornate-framed one scoring only ~0.68, because the decorative border adds variation.
  Both were confirmed by eye. The sole genuine cover in the set scored 0.212, so a 0.50
  cut was safe here -- but 0.70 would have missed two, which is the detection floor of
  that check showing itself.
- **A title containing " - " breaks a filename parser that splits on " - ".** The 1632
  books are filed as "14 - 1635 - The Papal Stakes - Eric Flint", so taking the first
  segment yields "1635" and the gap report called a book missing while it sat on the
  shelf. The canon matcher now drops the leading number and the trailing author instead,
  which leaves the title whole however many dashes are inside it.

## A series may have a level below it

Star Wars is 268 books in seven era folders. An era is where a book sits on disk, not
how it is read, so "Rise of the Empire Era, 107 books" is a heading you scroll past
rather than one you use. The titles already carry the finer grouping -- *Jedi
Apprentice: The Rising Force*, *X-Wing: Rogue Squadron* -- so the shelf can offer it
with nothing moving on disk and no change to the library at all.

- **The rule is not a Star Wars rule.** Any title of the form `Prefix: Title` names a
  sub-series, and the prefix must be shared by at least two books in the same series.
  Measured across the whole library before it was written, it fires in Star Wars and
  nowhere else: 31 groups over 184 books, 0 books in any other series. A rule that needs
  no exception is worth more than a special case somebody has to maintain, and a test
  fails if it ever starts reshaping another series.
- **`series` is never rewritten.** It keys `genres.csv` and the accent colour, so
  folding the sub-series into it would unclassify every Star Wars book and repaint the
  shelf, silently and at startup. `subseries` is a separate field the grid groups by and
  nothing else reads. The series count stayed at 111 and the genre check stayed clean
  through the change, which is how we know.
- **A prefix only one book uses is dropped.** A heading with a single book under it is
  worse than no heading.
- **Books with no sub-series keep the bare series as their key**, which sorts before the
  longer ones. So each era opens with its loose novels and then its named runs, which is
  the order you would read the shelf in anyway.
- **Every book gets the field**, empty when it has no sub-series, because the grid reads
  it unconditionally.

Four ablations hold it, each proven to go red: allow one-book groups, count prefixes
library-wide instead of per series, fold the sub-series into `series`, or leave the
field off an unprefixed book.

## Continue reading

A strip at the top of the shelf holding the books you are part-way through, most recent
first, capped at twelve.

- **Ordered by the latest save from any device**, not by this device's own position. A
  book begun at the desk has to appear on the phone or the row has missed its point.
- **The percent shown is this device's if it has one, and the furthest any device
  reached otherwise.** "Finished" is decided on that same effective percent and never on
  `furthest` alone: the furthest mark stays at the end of a book for ever, so a re-read
  opened at chapter one would be filed as finished and the row would quietly refuse to
  show the book actually being read. The cut-off is 98%.
- **Under one percent reads "just started"**, not "0% in". The real values are things
  like 0.11%, and rounding them to zero tells you nothing and looks like a fault.
- **Not filtered by genre, group or the tie-in toggle.** This row is what you were
  reading; a shortcut that hides the book you want because a filter is set elsewhere is
  worse than no shortcut. It does hide while you are searching, since then you are
  hunting for something specific. It is drawn before the empty-state return, so a filter
  matching nothing still leaves you your book.
- **A card opens the book directly**, not the detail sheet. The sheet is for deciding;
  this row is for resuming.
- **Its own endpoint, `/api/continue`.** `/api/library` is identical for every device
  and changes only on a rescan, which is what lets it be cached. This one is per-device
  and moves every time a book is closed, so folding it in would make the big payload
  unstable. It fails quietly on the client: a shelf that will not draw because this row
  could not be fetched is a worse shelf than one without the row.
- **Device names are read raw, not through `device_name()`**, whose empty-name fallback
  is "this device" -- true only from that device's own point of view, and read on the
  phone about the desk it is simply a lie. An unnamed device returns empty and the
  interface decides what to call someone else's.

## Reflow is a way to read the book, not one chapter of it

Scroll mode existed, but only auto-scroll could finish a book in it. Turning the page by
hand scrolled 0.9 of a viewport and then stopped dead at the foot of every chapter,
because nothing checked for the end of the document the way the glide always had. So the
machine could read the book through and you could not.

- **`goEdge(which)` is the twin of `show(p)`.** `show` only ever moves the viewport
  sideways, so in scroll mode it painted and saved without going anywhere. That is also
  why the land-at-the-end flag did nothing when reflowed: arriving from the next chapter
  dropped you at the top of the previous one rather than at its end.
- **`nextPage` crosses a document boundary when there is nothing below**, and `prevPage`
  crosses back when there is nothing above, landing at the end of what it arrives in.
  Going back a page should put you where you just were.
- **Home and End work in both modes.** They were `show(0)` and `show(pages - 1)`, which
  reflowed meant nothing at all.
- **Switching layout keeps your place.** The offset is read the way the page is still
  laid out -- `st.mode` has already changed by the time the handler runs, and this is a
  two-way switch, so "the other one" is exact rather than a guess -- and the character is
  re-found in the new layout. Page numbers do not survive the switch and should not be
  asked to: the two layouts do not agree on what page anything is on.

Seven ablations hold this, each proven to go red. One of them did not at first: the
assertion that `prevPage` crosses backwards passed with the scroll branch deleted,
because the PAGED branch of the same function crosses backwards too. The test now reads
only the `st.mode !== "paged"` block. A test scoped to a whole function, when both
branches do similar things, is a test that cannot fail for the thing it names.

## The reading view has to fit the screen it is on

Found while checking reflow at 375px, and it was never about reflow.

The reading view is a grid whose column was implicit. An implicit `auto` track takes its
minimum from the widest item's **min-content** contribution, and the top bar full of
chips does not go below about 489px. So on a 375px phone the grid came out 489px wide,
`#stage` and the `#page` iframe were stretched to match, and the right **quarter of every
page sat off the screen** -- in paged mode as much as reflowed, because the pager sizes
its columns from the iframe it is handed.

The column is now `minmax(0, 1fr)` and the bar carries `min-width: 0`, so the bar shrinks
and the title ellipsises, which is what its `text-overflow` was always for. Measured
after: 375 of 375 in both modes, pitch 375, drift 0.

Worth naming how long this survived: nothing errored, and at 1200px there is nothing
whatever to see. A desktop-sized check cannot find it, and the earlier phone pass looked
at the shelf rather than the reading view.

A smaller lesson, from the ablation that refused to bite: **a source ratchet must strip
comments first.** The comment explaining this fix contains the string `minmax(0,`, so the
check passed with the declaration deleted -- reading the prose about the code instead of
the code. A claim a comment can satisfy is not a claim.

## The pager's geometry is not negotiable by the book

Paged mode lays the text out in CSS columns and scrolls by one column pitch per page.
That only works while the pitch the pager steps by is the pitch the browser actually
used, and for a while it was not.

Calibre writes a body tagged `class="calibre"` and its stylesheet sets `padding-left`,
`padding-right` and a 5pt margin on that class. A class selector beats a bare `body`
selector, and the reader's injected padding and margin carried no `!important` -- unlike
its colours and font sizes, which did. So the book won: padding went to 0 and a 5pt
margin took its place. The column box then measured *(viewport - 13px)* instead of
*(viewport - 2 x margin)*, making the real pitch 75px wider than the step. Nothing
errored. The error simply accumulated, and by page four you were reading one column and
a sliver of its neighbour.

Two changes, because one of them is not enough:

- **Every declaration the pager depends on is `!important`** -- margin, padding,
  box-sizing, width, max-width, column-width, column-gap, column-fill. A book may style
  its text however it likes; it may not move the frame that text is paginated in.
- **The step is measured, not assumed.** `pageGeom()` reads the column box and gap off
  the laid-out page every time. The old arithmetic was correct and still silently wrong,
  because it depended on a condition it never checked. Measuring costs one
  `getComputedStyle` per layout and cannot fail in the same quiet way. Note `clientWidth`
  includes padding, so the padding comes back off to get the column box itself.

Four ablations hold this in place, each proven to go red: drop the `!important` from
padding or from column-width, point a pagination helper back at `frame.clientWidth`, or
stop deriving the step.

Two smaller lessons from the same afternoon, both cheap to repeat:

- **A comment inside a JS template literal is not a comment.** Prose about CSS written
  between the backticks is string content, and a backtick in it ends the string. The file
  still passed `node --check` and failed to load in a browser. Explanations of the
  stylesheet live in JS, outside the literal.
- **Do not reuse a class name that the shared stylesheet already owns.** The progress
  track was called `.bar`, which is the shelf's control bar; `.cont .bar` won on height
  and inherited 9px of vertical padding, holding a 3px track at 18px. It is `.prog` now.
  A more specific selector does not protect you from the properties you did not think to
  override.

**When it is on the LAN**, three things are true and worth saying plainly:

- **The firewall is not the gate on this machine.** Measured 2026-11-19: Defender Firewall is disabled on all three profiles (Domain, Private, Public), so the first LAN start pops no prompt and an inbound allow rule changes nothing. Should it ever be switched back on, scope a rule to TCP 8787 + Private rather than allowing `python.exe` wholesale. Worth knowing for diagnosis: a firewall **block drops the packet silently**, so the client waits and reports a timeout. A client that reports *connection refused* received a TCP reset, which means something answered -- so a refusal is evidence against the firewall, not for it.
- Access is gated by **one shared passcode**, exchanged once for a cookie signed with a secret generated at first run and kept out of the repository. The cookie is tied to the device that earned it, carries its own 90-day expiry, and cannot be forged without the secret.
- **Loopback is never challenged.** You are at the keyboard; locking yourself out of your own desktop helps nobody. `lock_local` turns that off for testing.
- **Writing is gated too, which it was not until 2026-12-04.** `locked_out()` was called from exactly one place — `route()`, which serves GET and HEAD. `do_POST` never called it, so with a passcode set and the reader on the wifi, every mutating endpoint answered any device on the network without it: cover upload and remove, verdicts, candidate decisions, settings, positions, bookmarks, rescan. The read side had always been shut, which is precisely what made it invisible — the shelf asked for a passcode and the writes did not. Found while adding the intake endpoints, which would have been a far worse thing to leave open: they accept a file. The gate now sits at the top of `do_POST`, above the dispatch, and `locked_out()` exempts `/api/unlock` or there would be no way to hand the passcode over. Asserted against a real server on a real socket, table-driven over every mutating route, with `lock_local` on so loopback is challenged — a static test that the source mentions the right function would have been green from the moment the call was typed, and this is a lock, where only the door counts.
- **A cross-site POST is refused.** The passcode answers *may this device be here*; it cannot answer *did this page ask for this*. A browser holding a valid cookie sends it on a request another page caused, and because the upload endpoints take a raw body with any content type, such a post is a **simple** cross-origin request needing no preflight. `cross_site()` refuses on positive evidence only — `Sec-Fetch-Site: cross-site`, or an `Origin` whose host is not ours. A request carrying **neither** header is allowed through, deliberately: that is curl and everything in `tools/`, which are expected to work and are kept out by the passcode gate instead. The ablation is the argument — make absence a refusal and six tests go red, including `/api/unlock` itself, because the test harness posts the way curl does. So this check carries none of the lock on its own, and the pairing is the point.
- A passcode is **minted on the first LAN start** and printed in the console, so going onto the network without one takes a deliberate act rather than an oversight.
- The unlock endpoint is **rate-limited per address**: six tries a minute, then a five-minute lockout. Without that a six-digit passcode falls in minutes to anything on the wifi.
- **Network clients are logged; loopback is not.** `log_message` was originally `pass`, on the reasoning that one line per cover request is noise. That was right about loopback and wrong about the network: the first time the phone could not connect, the single question worth answering -- did its packets ever arrive? -- was unanswerable, because nothing had written it down. Now every accepted connection from a non-loopback address is recorded to `access.log` in the state folder, and so is every request and malformed-request line from one. The accept is logged separately from the request, in `Server.verify_request`, because `log_message` needs a parsable request line: a TLS handshake sent to this plain-HTTP port, or a client that connects and says nothing, would otherwise leave no trace. That distinction is what separates *the phone never reached us* from *the phone reached us and we answered badly*.
- **The accept queue is 64, not the socketserver default of 5.** A shelf asks for many covers at once and a phone opens several connections to do it. When the accept queue fills, Windows answers the next connection with a reset -- which a browser reports as "connection refused", indistinguishable from nothing listening at all.
- It is **HTTP, not HTTPS**. A self-signed certificate on Android is a warning screen you would learn to click through, which is worse than no certificate. So the passcode crosses your own wifi in cleartext. It protects you from a guest's phone, not from someone running a packet capture on your network. If that ever matters, the answer is Tailscale, not TLS here.

**The server never writes to the library, enforced rather than promised.** Every read of a library file goes through one function that opens `rb`; there is no write path to `Downloads\Library` anywhere in the server package. `LibraryIsReadOnly` asserts it, and the tests are named here rather than counted — the count is what goes stale, and this passage said "two" for a while after there were four. `test_only_named_modules_write_files` lists the modules allowed to open a file for writing at all; `test_no_writer_builds_a_path_from_the_library` says that none of those may also reach for the library path; `test_installing_a_cover_leaves_the_library_alone` and `test_a_book_staged_for_import_leaves_the_library_alone` run the real upload and the real staging flow and prove not a byte moved; `test_a_full_scan_changes_nothing_on_disk` does the same around a bare scan.

`MAY_WRITE` holds three modules: `config.py` writes `config.json`, `candidates.py` writes cover files, and `intake.py` writes books staged for import — all three under `%LOCALAPPDATA%`. Joining that list has a sharp edge worth knowing before you add a fourth: the no-library-path test immediately applies to the new file, so it may not contain `cfg["library"]`. `intake.py` satisfies that by construction rather than by evasion — it never needs the library root, because everything library-side is read by the handler and passed in.

**Two tools are the exception, and both say so.** They are named here rather than counted, because the count is what goes stale. `tools/embed_covers.py` writes the chosen covers into the epubs themselves, so they travel with the books instead of living only in this reader's override folder. It replaces the bytes of one file inside the zip — the image the book already declares as its cover — and makes one metadata edit beside it: two `<meta>` elements, `bookreader:cover-source` and `bookreader:cover-evidence`, recording where that cover art came from. Nothing structural changes — no manifest edit, no spine change. Each rewritten file is verified before it replaces the original: the archive tests clean, `mimetype` is still first and still stored, the OPF still parses at the same path, the spine is the same length, **every content document is byte-identical**, and the provenance tag is there if one was meant to be written. A file failing any check is discarded and the original left alone. Back the library up first; it rewrites real books. Books whose cover is already the chosen art are skipped, so the tag reaches a book when its cover is installed; `--force` re-embeds regardless and is therefore also how a backfill over already-embedded books would happen.

`tools/set_credits.py` is the second. It replaces the `dc:creator` elements in one named book's package document with the catalogue's author column, and nothing else — it reuses embed_covers' rewrite and verify rather than keeping a second copy of them, so the same proofs apply: archive clean, `mimetype` first and stored, OPF parsing at the same path, spine unchanged, every content document byte-identical. On top of those, the new names must be present in the rewritten package document and the removed ones absent.

**It takes explicit paths and has no `--all`, deliberately.** The reader prefers a book's own `dc:creator` over the catalogue, so the two records drift, and the drift is not one-directional: measured 2026-11-28, of 1042 books (one is excluded by path) 995 agree byte-for-byte, 17 name the same people with a different separator, order or middle initial (`Eric Flint, Gorg Huff & Paula Goodlett` against `Eric Flint & Gorg Huff & Paula Goodlett`; `Ryk E. Spoor` against `Ryk Spoor`), and 30 name genuinely different people — and among those 30 the better record is sometimes the catalogue (*The Danish Scheme*, where the epub says Eric Flint and the catalogue says Herb Sakalaucks), sometimes the epub (*Legends II*, where the epub names all twelve contributors and the catalogue says "edited by Robert Silverberg"), and sometimes neither. A tool that could reconcile them in bulk would rewrite real books on the strength of formatting, or propagate whichever record happened to be wrong. A test asserts the absence of `--all`.

**Why the tag is there.** Nothing on disk used to say whether a cover was art made for this library or a stand-in. `candidates.install_upload` writes the blob and records no provenance, so the distinction lived only in a `cover_source` column of `CATALOGUE.csv` — one file, maintained by hand, and filled in by eye. `tools/sync_cover_source.py` reads the tags back and brings that column into line with them, refusing to let a tag that was itself copied out of the column overwrite it. The tag puts the answer in the book, where it survives a catalogue rebuild and travels with the file.

It is written **only when something can actually say**, and `cover-evidence` records which: `c2pa-openai` from the file's own signed manifest, `itxt-painting-method` from a bespoke `Painting method` or `Painting brief` iTXt chunk, `asserted` from an explicit `--cover-source` for a batch, or `catalogue-by-eye` from the CSV. That last value is the point of having the field at all: a judgement must not read as a measurement. When nothing can say, **no tag is written** — an absent tag reads as unknown, where a guessed one would read as fact.

Measured across the 427 overrides on 2026-11-28: 27 carry a C2PA manifest signed by OpenAI's media service, 13 carry a bespoke iTXt key, and 386 carry nothing at all — as do all 238 source composites, because the compositing step strips provenance. So nothing upstream will ever answer this question, which is why the tool has to. All 41 files that do carry their own evidence were independently classified as generated art by eye, with no disagreement.

---

## 3. How it saves your position

The part worth getting right. "Where you were" in a reflowable book is genuinely hard: change the font size and every pixel offset is a lie.

**A position is: spine document index + character offset into that document's text.**

Four options were on the table:

| | survives font change | survives device change | cost |
|---|---|---|---|
| pixel scroll offset | no | no | trivial |
| percent through document | yes | yes | trivial, but coarse — 1% of a 40k-char chapter is a page and a half |
| EPUB CFI (the standard) | yes | yes | a lot of spec, correctly |
| **character offset** | **yes** | **yes** | **~20 lines with a TreeWalker** |

Character offset wins. CFI's only advantage over it is interoperating with other readers' bookmarks, and we are not interoperating with anyone. Offset is exact to the word, survives every reflow, and restores by walking text nodes until the count is reached.

**Stored alongside each position: a hash of that spine document.** If a book file changes — a re-conversion, another watermark pass — the hash mismatches, and the reader falls back to the percentage position *and says so on screen*, instead of silently dropping you in the wrong chapter. That check has a named failing input, so I can prove it fires rather than assume it: re-convert one book and the restore must degrade and announce it.

**Save cadence.** Debounced on page turn and scroll-settle (~1s), plus unconditionally on `visibilitychange` and `pagehide` — phone browsers get killed without warning, and a reader that loses your place when Android reclaims memory is a reader you stop trusting.

**Two readers, two devices, one book.** A position belongs to a **(book, reader, device)** and a "furthest reached" record to a **(book, reader)**. Open a book on the desktop when the phone got further and it asks — *Phone reached 64%, jump there?* — rather than deciding for you. Last-write-wins would silently throw away whichever session ended second.

**Why a reader at all, when there was already a device.** A device id is a cookie jar, and this box minted 452 of them: a fresh one every time the server was reached on a different address, in a private window, or after clearing the browser. `localhost:8787` and `192.168.4.70:8787` are separate jars, so the same browser on the same machine was ten devices by the time anyone counted. A person is none of those things. `readers` is a name and an id, chosen from a picker and kept in an `rwho` cookie beside `rdev`, and it is what a reading position actually belongs to.

Names, no passwords. The passcode at the door answers *may this device be here at all*; inside the house nothing is worth a second gate, and a per-reader PIN would be a lock whose key is written on the database next to it. Anyone who can reach the shelf can be anyone — including clearing their places, which is why that asks first.

**Keeping the device in the key is what makes sync safe.** Reader alone would make a page turn on the phone and a save from the sleeping desk the same row, and then something has to decide which is real. With both, the phone's row and the desk's row are different rows by construction: a client pushes the rows for the device it *is*, pulls everyone else's, and there is no merge rule that could pick wrong. Furthest advances by position in the book and never by clock, on both sides, so a re-read cannot erase having reached the end.

**With more than one reader and no choice made, nothing is guessed.** A browser that has never said who it is gets `current: null`, the continue row comes back empty, and a position save is REFUSED rather than filed under whoever happens to be first in the list. The picker comes up on its own. With exactly one reader there is nothing to ask, so it is adopted silently and the whole mechanism is invisible — which is the state this library has been in since it was built, and the state it stays in unless somebody else picks up a phone.

**Forgetting.** What the shelf calls history *is* the saved places: there is no separate log of what was opened, so forgetting where you were is forgetting that you read it. The Clear key on the continue row drops this reader's positions **and** their furthest marks together — positions alone would look like it worked and then put the books back on the next load, because the row falls back to the furthest mark when a device has no position of its own.

Clearing is the one deletion that travels. Everything else here is additive, so a missing row and a row the other side has not seen yet look exactly alike — but a clear that only emptied the device it was pressed on would not be a clear at all. Pressed on the desk, it deleted 39 places and the phone handed back the 6 belonging to its own device at the next sync, filling the row with books that device had never read; the phone's own row was never touched. So a clear writes a **watermark** — one row per book, and an empty book id for all of them — the watermark crosses in both directions, and a place at or older than one is refused instead of welcomed back. A place read *after* the clear still arrives, which is what makes it a watermark rather than a block, and the one belonging to every reader has to survive the orphan pruner, which otherwise reads a row that names no book as a row about a book that has gone.

**Verified, not assumed.** Opened a book at a known sentence, reopened it, then changed the type size 19px → 27px → 14px and resized the window. The page count went 43 → 91 → 26 while the first words on screen stayed *"We have a single ship, ladies and gentlemen…"* at every step. That is the whole point of counting characters rather than pixels.

The stale-document check was ablated too: planting a position with a wrong `doc_hash` makes the reader fall back to the proportional place **and say so on screen**, instead of silently landing in the wrong scene. The first attempt at that ablation failed because navigating away fires `pagehide`, which beacons the correct position and overwrites the planted one — the probe was wrong, not the code.

**Storage: SQLite** at `%LOCALAPPDATA%\BookReader\reader.db`, with a daily copy kept for a week.

- SQLite, not JSON files: writes land on every page turn from possibly two devices, and read-modify-write on a JSON blob is a corruption waiting to happen. `sqlite3` is stdlib, so this costs nothing. It also makes "continue reading" and history a query instead of a scan.
- Outside the code folder: your reading positions are the one irreplaceable thing in this system. Books can be re-converted from the PDFs; 706 bookmarks cannot be re-derived from anything. Nothing I do to the code tree can reach them.

**Book identity** has to survive renames and re-conversions, because both have already happened to this library. The database mints a stable id on first sight and records three things beside it: the file path, the OPF's `dc:identifier`, and the file hash. On a path miss it re-matches by `dc:identifier`, then by title + author, and logs that it did so. Identity is traced, not assumed.

### Bookmarks

A bookmark is the same primitive as a position — spine index + character offset — plus the first ~80 characters of text at that point, and when it was made. The snippet matters: a list of bookmarks reading "Chapter 14, 38%" is useless a month later, and a list showing the actual sentence you marked is not. Bookmarks are per book, unlimited, shared across a reader's devices and private to them (unlike reading position, which is per device as well), and survive the content-hash check the same way — on a mismatch they show with a warning rather than jumping you somewhere wrong.

---

## 4. What counts as "in the library"

**The filesystem is the source of truth for what exists. The catalogue enriches it.**

Not the other way round, and this is from experience in building that catalogue: it wrongly listed two Starfire novels as missing, and one cleanup script skipped 54 books because it trusted the catalogue's row list instead of walking the disk.

So at every startup the server walks the library, joins `CATALOGUE.csv` on the relative path, and prints a reconciliation line:

```
706 epubs on disk · 706 catalogued · 0 uncatalogued · 0 catalogued-but-missing
```

A book on disk with no catalogue row still appears, flagged **uncatalogued** — it never becomes invisible. A catalogue row with no file appears as **missing** rather than being quietly dropped. The reconciliation that caught two lost Star Wars books is built in as a permanent startup check, not a one-off probe.

**Metadata precedence: embedded epub metadata → catalogue → filename.** The embedded series and reading-order tags were written deliberately, with calibre, for exactly this purpose, so they lead. Filenames come last, having lied in every batch.

---

### Page furniture from the PDF conversions

A PDF prints the title and author at the top of every page, and a converter reading the
page as text pulls those into the prose. Ten books carried it: Question Quest 316 times,
Isle of View 299, Heaven Cent 273, down to Robot Adept 15 -- 1,415 repeated lines in all,
every one a Piers Anthony conversion. `tools/find_running_headers.py` finds them,
`tools/strip_running_headers.py` removes them.

**The detector was wrong three times before it was right**, and each error inflated the
problem: it counted `<style>` content, so 570 CSS closing braces made Death Star look 39%
furniture; it counted the `<title>` in every document's `<head>`, so a book appeared to
repeat its own name 115 times in text that never contains it; and it counted lines with no
letters. The first answer -- 220 books affected -- was an artefact of the probe. The real
answer is ten.

**The removal rule is narrow on purpose**, tightened after looking at what a looser one
would have deleted:

- Never the **author alone**: in an anthology that is a story byline. *Mountain Magic*
  would have lost "Manly Wade Wellman" from the head of each story.
- Never a **one-word title**: it is as likely to be a character. *Tinker* would have lost
  the spoken line "Tinker?".
- A multi-word title alone must repeat at least 15 times; a title combined with the author
  is unambiguous at any count.

That costs one real case. *Jumper Cable* repeats "Piers Anthony" 142 times and is almost
certainly furniture, but author-alone is exactly the pattern that eats bylines.

**Every rewrite is verified against the backup by diff**: each deleted chunk must be a
complete block whose text is page furniture, and there must be no insertion or replacement
anywhere. An earlier version of that check compared the bytes lost against the length of
the bare phrase rather than of the whole element, and rejected seven correct rewrites --
wrong, but failing closed, which is the direction to fail in.

## 5. Rendering a book

**Serve the epub's innards as real HTTP resources** straight out of the zip, at their real internal paths. Then relative URLs inside the book resolve by themselves, and the book's own CSS, images and fonts just work — no rewriting, no inlining.

**Content documents are resolved from the OPF manifest's `media-type`, never the file extension.** One book in this library (White Fang, from Feedbooks) names its XHTML files `*.xml`, and an extension-based reader shows it as empty.

**Chapters are ordered by spine position, not by the NCX's own order.** Measured: **92 of 706 books list their chapters out of reading order** — Xanth 01 gives 10, 12, 14, 16, 2, 3, an alphabetical sort of the chapter numbers baked into the file, and *Wind and Truth* has 1,711 inverted pairs across 196 entries. The spine is reading order by definition, so deriving the menu from it is right where the two disagree and identical where they agree. One book (Pern 15) has an NCX with no entries at all and falls back to the spine.

**Chapters are served as `application/xhtml+xml` when the document is well-formed XML**, falling back to `text/html` only when it is not — which is the opposite of the obvious choice. `text/html` looks like the lenient, forgiving option, but the HTML parser ignores XML self-closing syntax, so a `<script .../>` in the head opens an element that swallows the rest of the file and the chapter renders blank. Measured: 19% of documents in 28% of books carry such a tag, and forcing everything to `text/html` leaves **114 documents rendering blank**. Meanwhile 98.7% of the library's 26,755 spine documents are well-formed XML. The lenient parser is the one that loses whole chapters.

**Chapter documents revalidate; everything else caches hard.** Their bytes never change, but the content type they go out under is a server decision that can change — and a stored copy with a long `max-age` never asks the server again, so a fixed chapter keeps rendering broken in an already-open book. The serving revision also rides in the URL, not just the ETag, because an iframe pointed at a URL already in the tab's memory cache can reuse it without revalidating at all.

**Each spine document loads in an `<iframe sandbox="allow-same-origin">`** — same-origin, so the app can inject the theme and measure the layout; `allow-scripts` deliberately omitted, so no script inside a book ever runs. 124 of these books came from PDF downloads off the open web; they get to supply text, not behaviour.

### Three reading modes

**Paged.** CSS multi-column — the text reflows into page-width columns and a page turn moves one column. Real pages, no scrolling, identical behaviour on desktop and phone. This is the default. Turn by click/tap zone at either edge, arrow and space keys, or swipe on the phone.

**Scroll.** One continuous column. Useful when a chapter has a wide table or an image a page break would cut.

**Auto-scroll**, with a speed setting. Two honest implementations, because the right one depends on mode:
- In scroll mode, a `requestAnimationFrame` loop advancing sub-pixel per frame, so it glides rather than stepping. Pixel-per-second is the wrong unit to show you, though — it means nothing at one font size and something else at another.
- In paged mode, auto-advance the page on a timer.

Measured on a real chapter: a page holds 805 characters, or 146 words, so 220 wpm gives 39.9 seconds a page. In scroll mode the glide works out at 13.7 px/sec at 220 wpm — and computing that a second way, from the 23.1px line height and 34 characters per line, also gives 13.7. Those two agree only while the page height tracks its text, so a chapter full of images would separate them; it is a cross-check, not an identity.

So **speed is set in words per minute**, and the app converts: it knows the character count of the text actually on screen, so it can derive px/sec or seconds-per-page from a WPM you chose. 150–400 wpm is the useful range, and the setting persists. Any key, tap or wheel pauses it immediately, inside the frame as well as outside — events in an iframe never reach the parent, so without listeners in both, touching the text itself would not stop it. It also pauses when the page is hidden: scrolling on while you are looking elsewhere loses your place.

**Typography** — size, family, line height, letter and word spacing, margin, column width, and a light/sepia/dark theme — is per reader **and** per device, not per book, but stored server-side, so a new device inherits your settings instead of starting at defaults. Both keys, because type size belongs to the screen you are looking at as much as to the person looking: 19px at the desk and 16px on the phone, and two people sharing one screen do not fight over the font.

---

## 6. OpenDyslexic

Bundled and self-hosted, not loaded from a CDN — this reader has to work with no internet, and a font that fails to load silently falls back to something else, which is the one failure mode that matters here.

**Licence: SIL Open Font License 1.1.** Copyright (c) 2019-07-29 Abbie Gonzalez, with Reserved Font Name "OpenDyslexic", plus an earlier notice covering 12/2012–2019. What that obliges us to do: ship `OFL.txt` alongside the font files, which the app serves at `/fonts/OFL.txt` and links from its own settings panel. Two further conditions, neither of which constrains us — the font may not be sold on its own, and a *modified* build may not keep the name "OpenDyslexic". We bundle it unmodified, so the reserved name is fine.

**Source.** The forge repository's `compiled/` directory, rebuilt 2025-11-29, which ships woff2 for all four faces — `OpenDyslexic-Regular`, `-Bold`, `-Italic`, `-BoldItalic`. Worth recording because the GitHub repository everyone links to is **archived and read-only since August 2025**, and its newest release is a 2019 pre-release. Taking the obvious link would have shipped a font three years stale.

**Making it actually win.** This is the part that goes wrong. Books carry their own stylesheets, and plenty of these declare `font-family` on `body`, on `p`, and inline on individual spans — so simply setting a font on the iframe's root gets overridden by the book. The override has to be an injected stylesheet with `font-family: OpenDyslexic !important` matched against `*`, with `@font-face` declared inside the iframe document (a parent-document `@font-face` does not reach into a child frame). Monospace runs are exempted so code and ASCII tables do not collapse.

Done properly this is **verifiable, not assumed**: after injection, `getComputedStyle` on a sample of text nodes must report OpenDyslexic, and `document.fonts.check()` must confirm the face actually loaded rather than silently falling back. That check runs on a book known to fight back — one with inline `font-family` spans — and it has to be able to report failure, so the test asserts it goes red when the `!important` is removed.

Alongside it: **letter spacing, word spacing and line height** as first-class controls rather than buried ones, since those do as much work as the typeface, and a **column width cap** so lines do not run too long to track.

## 7. Strings and spelling

All user-facing text lives in one `strings` module, one locale, no framework. The seam, not the machinery: a reader with literals scattered through its markup cannot be translated later without re-reading every file, and that seam costs nothing to leave open now.

British spelling throughout — colour, grey, centre, behaviour.

---

## 8. Browsing, sorting and covers

Sortable and groupable by **genre, series, author, title, reading order**, and by date added and last read.

**Genre is new data — it did not exist.** The catalogue has no such column, and nothing in the epubs carries a usable one. So it is assigned **per series, not per book**: 111 decisions instead of 706, in `data/genres.csv`, which you can edit directly. A startup check verifies every series has exactly one genre row and every genre row matches a real series — a key matching nothing would silently read as "unclassified" on the shelf, indistinguishable from a deliberate choice. That check is ablated, so its passing means something.

15 genres as drafted, and the distribution says something you should know before relying on genre sort:

```
Space opera        284     Alternate history   35
Military SF        100     Hard SF             11
Epic fantasy        63     Urban fantasy        8
Humorous            55     Historical fantasy   7
Heroic fantasy      47     Thriller             6
Science fiction     46     Horror & pulp        2
Science fantasy     39     Adult                2
                           Classic              1
```

**Space opera is 40% of the library and 268 of those 284 books are Star Wars.** Genre browsing is drowned by tie-ins unless they can be excluded, which is what the `tie-in` tag is for — a toggle, not a separate genre, since they *are* space opera. Same mechanism carries `anthology`, `collection`, `omnibus` and `magazine`.

**Covers.** The acceptance width is **300px, revised down from the 400 first guessed**. Measured afterwards: of the 128 books a 400 bar rejected, 60 had covers of 300–399px, and Open Library's largest size tops out near 330×500 — so that bar was discarding 60 correct publisher covers to replace them with nothing better. At 300 the shelf draws 70 tiles, not 128.

That leaves **68 books genuinely needing a cover**: 2 with none at all, 62 with web thumbnails under 200px, 4 between 200 and 300. Three mechanisms, in precedence order:

1. **An override folder**, `%LOCALAPPDATA%\BookReader\covers\<book-id>.jpg`, which wins over the embedded image. This is how better covers get added, now or in a year, **without ever writing into the library** — the same invariant the collections have held throughout. Sourcing them (Open Library and Google Books both serve cover art by title/author) is its own job, not a blocker.
2. **The embedded cover**, when it is at least 400px wide.
3. **A generated tile** otherwise — series accent colour, title and author set in OpenDyslexic. So the shelf is coherent on day one with zero sourcing work, and an undersized embedded cover is never stretched into a blurry mess.

Covers are served resized and cached, not shipped at full size: 191 of them are over 1100px wide, and a shelf of 706 full-size JPEGs over wifi to a phone is a slow shelf.

### Sourcing covers

**Open Library only.** Google Books returns HTTP 429 from this address without an API key, persistently — not a transient limit. It stays in the code, disabled for a whole run after the first 429 rather than asked 128 more times, because a rate limit that gets swallowed into `None` reads exactly like "this book has no cover anywhere".

**A fetched cover is a candidate, never a cover.** It is matched on title and author against a public catalogue, and this library has 26 Jedi Apprentice books whose titles differ by two words. So candidates land in `covers-candidates\` and only reach `covers\` when accepted by eye at `/covers`, which shows the existing cover and the found one side by side with the match confidence. The first card in the queue makes the case: *Time Traders* matched at title similarity 1.0 with the author confirmed, and the image is a different edition entirely — the existing 139px cover is the right art, merely small. No scoring function can make that call.

Three checks on anything fetched, each with a named failing input:
- **Shape.** A cover is portrait. Open Library served a 500×386 landscape image for *Knife of Dreams* that matched title and author perfectly.
- **`default=false`** on the covers API. Without it, a missing cover returns a blank placeholder with HTTP 200, which passes every other check.
- **Not a downgrade.** A candidate is only offered where the existing cover is under 300px. 52 of the 93 found were the same width or narrower than what the book already had.

Result: 41 candidates worth a decision, 29 books with no candidate from any source — almost all Baen reissues, omnibuses and single-author collections that Open Library does not hold, and not one of them carries an ISBN to search on.

**Goodreads is not an option**, checked rather than assumed: the API endpoint answers **401** (retired, no new keys issued), and `robots.txt` carries **`Disallow: /search`** under `User-agent: *`. So that door is shut both ways.

**So the last 29 are supplied by hand**, and the page makes that cheap rather than clerical. The *Needs art* tab lists them worst-first, each card showing the thin cover the book actually has, search links to Google Images, Open Library, ISFDB and Baen, and three ways to install one: drag a file on, choose a file, or — the quick one — copy an image in a browser, click the card and press Ctrl+V. `data/covers-wanted.md` holds the same list as a table, for working offline.

An upload hard-rejects only what cannot be a cover: not an image, empty, or over 12 MB. Shape and size are **reported, not enforced** — a landscape image installs with a warning, and so does a 260px one, because a deliberately chosen cover of the right edition beats a drawn tile and that judgement is not the program's to make.

### A cache token nobody updated

Same family as the section below, found the same way — by looking at what the live index
says after a handler has touched it.

Four handlers rewrite a book's cover on the live index: the verdict, the upload, the
remove, and a candidate decision. **Not one of them recomputed `cover_v`.** That is the
token the shelf puts in the `<img>` URL, and `/api/cover` answers
`private, max-age=604800` — so a browser that had already seen a book went on showing
the cover you had just replaced, for up to a week. The review page never revealed it
because it busts its own URL with `?t=Date.now()`; the shelf has no such fallback, and
the shelf is where you look.

Two smaller drifts came out with it. The upload path wrote its own `cover_why` of
"your own cover" where the other three stored `covers.resolve`'s raw `"override file"` —
and a rescan stores the raw one, with `reader/strings.py:33` doing the translating, so
the live index disagreed with a rescan of the same book. And a candidate *rejection*
assigned `"tile"` outright, when rejecting only moves the candidate out of the overrides
folder: the book then falls back to its own embedded cover, which is frequently a good
one. That put a placeholder on the shelf for a book that had art.

All four now go through `Handler._refresh_cover`, which re-runs `covers.resolve` and
`library.cover_token` together. Checked through `/api/library`, which is what the shelf
actually reads — comparing `covers.resolve`'s output with itself would have been green
throughout.

### A summary of the rows must be derived from the rows

Found while re-reading the shelf counts to quote them: `/api/library` served
`embedded 436 · tile 56` while the book rows in the very same response said
`embedded 435 · tile 57`. Not a race — six reads in a row, identical, both numbers
stable and wrong about each other.

The tally was a `Counter` filled once while the index was built. Three handlers rewrite
`book["cover"]` on the live index afterwards — cover verdict, cover upload, cover remove
— and none of them touched that `Counter`. So every cover flagged since the server
started pushed the summary one further from the thing it summarised, and nothing in the
output revealed it: both numbers look like counts of 752 books, and the drift is a
handful either way.

`library.cover_tally(books)` now counts the rows, and the serve path calls it instead of
reading the stored dict. Derived rather than replicated, so there is nothing left to
drift. The build-time number stays for the startup log, where it is correct by
construction.

What made this one worth writing down is that **no single test can see it**:

- A unit test on `cover_tally` is green either way. The function was never wrong; the
  serve path read a different object.
- The live check — ask the server and compare its summary against its own rows — is
  green on a freshly started server, because nothing has been flagged yet. That is the
  shape of a sample that cannot contain the effect.

So the regression test is two tests. One reads `api_library`'s source and fails if it
goes back to the stored dict, which fires cold. The other flags a cover through the real
handler, asserts the summary both moved and still matches its rows, and clears the
verdict in a `finally`. Ablated by putting the bug back **and restarting the reader on
it**: the live test went red against a genuinely buggy running server, which is the only
evidence that counts.

**The same lesson, outside the server: the covers-to-make list.** The work list handed to whoever makes the art — `Genned Covers\COVERS-TO-MAKE.md` — was typed by hand from a snapshot of the catalogue, and its first line is a count of books and shelves. Measured on 2026-12-04, nineteen hours after it was written, it claimed **76 books across 23 shelves** when the answer was **59 across 20**: four whole shelves had been finished in between, and three of its five placeholder tiles were gone. A stale count reads exactly like a correct one, and appending a newly imported shelf by hand would have left every one of those finished books on the list as work still to do. `tools/covers_to_make.py` derives the body on every run, so the header cannot disagree with the rows beneath it — it is `len()` of them.

Two things in it are worth more than the formatting. **The instrument is `library.scan`**, the same path the shelf draws from, so `tile` in that file means a tile is on screen right now rather than that a cover looks small to the tool — which is the only way the list can include a generated cover you have marked as not the real artwork, a book the catalogue still records as `generated`. And **nothing comes off the list on the strength of a column**: every book a run would drop is named from the set difference against the file on disk, then resolved through `covers.override_path` and its bytes read, because `cover_source` is a column and art is a file. A drop with nothing behind it stops the run.

The catalogue is cross-read against the shelf per book rather than as a tally, which is the one part of this that is not obvious: a column that has run ahead for one book and behind for another cancels exactly, so counting `generated` against `override` reports a clean library while both books are wrong. Twenty tests, each ablated: thirteen substitutions, each going red on exactly the tests named for it and nowhere else.

## 9. Where things live

```
%USERPROFILE%\Downloads\BookReader\     code, git-tracked
  data\genres.csv                        genre per series — yours to edit
  fonts\                                 OpenDyslexic woff2 + OFL.txt
%USERPROFILE%\Downloads\Library\        the books — read-only, never written
%USERPROFILE%\Downloads\Genned Covers\  the art handoff; COVERS-TO-MAKE.md is
                                         written here by tools/covers_to_make.py
%LOCALAPPDATA%\BookReader\
  reader.db                              positions, bookmarks, settings, history
  covers\                                cover overrides, highest precedence
  intake\                                books staged for import, and the manifest
                                         the command reads — never the library
  surfaces\                              the physical bindings, cut for serving by
                                         tools/build_surfaces.py; 4,883 WebP, 85 MB
  backups\                               daily copy of reader.db, 7 kept
```

**Git from 2026-12-04, not from the beginning — and the difference matters.** This
document claimed "Git from the first commit" for some time while there was no
repository at all, which is a bad thing for a design document to be wrong about:
it invites exactly the archaeology it cannot support. Everything before `955ddff`
has no history. A question of the form "was this ever wired up?" or "when did this
stop being used?" is answerable only back to that commit, and an empty `git log -S`
across it means *not present at 955ddff*, never *never existed*.

So provenance still lives in the commits from here on, and for anything older it
lives where it always did: in the comments, in this document, and in the tests that
say why they exist.

What is deliberately **not** tracked, because it is either irreplaceable or not
ours: the books themselves, which sit outside this tree at `Downloads\Library`;
everything under `%LOCALAPPDATA%\BookReader` — positions, bookmarks, cover
overrides, thumbnails, and the generated config holding the cookie-signing secret;
and the cover art, 3.1 GB of it, made elsewhere. `.gitignore` refuses epubs as well,
not because the library could drift in on its own but because a carve or an import
can leave a stray copy in the tree, and that is the version of this mistake that
actually happens.

`.gitattributes` pins the line endings of the data files whose contract includes
them. `GenreMapping` asserts `data/genres.csv` is CRLF with a byte-order mark, and
on this machine that survives a round trip only because `core.autocrlf` is true — a
checkout anywhere else would hand it LF endings and the failure would read as a data
problem rather than a checkout one.

---

## The shelf: a book as an object

Every book in the library has been rendered as a physical thing — a front, a back, a
spine, and three paper edges — against a house binding spec held outside this tree.
`/shelf` draws them: 1,150 spines standing on planks, one plank per series, each at
its **true relative width**, so a 900-page book is three times the thickness of a
200-page one because it is. Click a spine and the book turns in 3D; click the cover
and it swings open on its spine hinge to a title page.

**Three pieces, and the split is the whole design.**

`tools/build_surfaces.py` is the only thing that reads the assembly manifest. It
needs Pillow, to composite a fore-edge out of three layers and to rotate a head out
of a shared paper texture, and it runs offline and once — the same arrangement as
`make_thumbnails.py`, for the same reason. It also *downscales*, which is not an
optimisation but the feature: a spine PNG is a median 329 KB for a strip 130 px
wide, because the textures are noise and PNG cannot compress noise, and the 1,150 of
them come to 357 MB. A shelf that fetched those would behave exactly as the shelf did
before thumbnails existed — everything in flight at once, everything timing out, and
an error handler quietly drawing a blank where the art should be. The whole library
becomes 4,883 WebP at 85 MB.

`reader/surfaces.py` only ever reads, so it is **not** in `MAY_WRITE` and the
read-only promise is untouched. `web/shelf.html` draws. The server never opens the
manifest, never needs the folder to exist, and has no image library.

**The front is not built.** `/api/cover/<id>` already serves the installed override,
which is the same 1024 × 1536 picture the binding was designed around. Taking it from
anywhere else — above all from inside the epub, which `embed_covers.py` caps at
1000 px — gives a front 36 px short of every other face, and the mismatch shows only
at assembly time.

**The title page is live type over one shared leaf**, not 1,150 rendered pages. It
stays crisp at any zoom, it is selectable and readable to a screen reader, and it is
one file instead of one per book.

**An open book does not rotate.** A spread is a single plane with no thickness, so
turning it slides the fore-edge and the head out from behind the leaves as a loose
slab. Closed, the object is a solid and every angle is honest; open, only front-on
is. Rotation is locked while open and returns on close.

### The cache token is the build, not the format

Surfaces are served `immutable` for a year, which is only safe because the build
revision is in the URL the shelf asks for. That revision is **derived from the build
time**, not a constant someone bumps. It started as a constant and was forgotten
within the hour: new art cut for the page leaf, a reload, and the old leaf came
straight back out of the year-long cache. That is `cover_v`'s mistake one layer up —
see *A cache token nobody updated* — and the fix is the same shape, in the one place
every build goes through. Deriving it from the clock means a build always
invalidates; the worst case is re-fetching art that happens to be unchanged, which is
the safe direction to be wrong in.

### What refuses a name, and what actually refuses traversal

`/surface/<kind>/<name>` resolves a book id or one of a few named shared faces, and
nothing else: kinds are a list, book ids and back names must be hex, shared faces
must be named exactly.

It is worth recording which guard does what, because the tests first claimed the
wrong one. Traversal is killed by `route()`'s `posixpath.normpath`, before dispatch.
The hex whitelist is the second line, and the one case it alone refuses is a name
holding a path separator — `spine/sub/thing.webp`. The first version of the refusal
test pointed only at `config.json`, which the handler's appended `.webp` was already
turning into a file that does not exist; ablating the whitelist out left that test
green. A refusal test whose targets are absent measures the filesystem, so the
fixture now puts real files at both `spine/sub/thing.webp` and `page/secret.webp`,
and the killer got its own behavioural test rather than living on unexamined behind
a line it had made redundant.

---

## 10. Build order

Each step ends in something you can look at and react to, and each is useful on its own.

1. **Server + library index.** No interface. Startup prints the reconciliation line and the genre check. Done when it reads 706/706 and 111/111.
2. **The shelf.** Covers, with generated tiles for the 128, and every sort axis live. Early and ugly — the first thing worth your reaction.
3. **Reading.** Paged mode, chapter navigation, OpenDyslexic proven to win against books that fight it.
4. **Position and bookmarks.** Character-offset save/restore. Proven, not assumed: close at a known sentence, change the font size, resize the window, reopen — same word.
5. **Auto-scroll, themes, the full typography panel.**
6. **The phone.** LAN binding, passcode, a real test on your actual phone, cross-device handoff.
7. **Continue reading**, and sourcing the 128 covers.
8. **The six faces**, embedded in every book: front, spine, fore-edge, head, tail and back, STORED so they read by byte range. 259.6 MB across 1,150 books, which took the library 1,483 MB to 1,744.
9. **The Android app.** A Kotlin route table answering the reader's own URLs out of a folder on the phone, with `tools/export_catalogue.py` writing down what it cannot compute.

Steps 1–5 are desktop-only and expose nothing to the network. Nothing needs deciding about the phone until step 6.

10. **Readers, and sync.** A reading position stops belonging to a cookie jar and starts belonging to a person, and the phone reconciles with the desktop whenever it can see it.

**Still open at step 10**: nothing. Sync is built and the app no longer keeps a place of its own that nobody else can reach.

A sandboxed frame fires no scroll events at all — not on its document, its window, its documentElement or its body — so everything that hung off that event was dead: the footer percentage, the continuous position save, and later the end-of-document page-turn zones. `web/read.js` polls instead, repainting only when the position has actually moved, and says in the code that it is polling and why.

---

## Nothing here deletes a book, so retiring one leaves a trail

`import_books.py` only adds. When a book is genuinely retired by hand -- an omnibus
replaced by the novels split out of it, a file that turned out to be a sample rather
than the book -- removing the epub and its catalogue row leaves its `books` row, its
rows in seven child tables, and its override cover and thumbnail, all keyed on a book
id that now refers to nothing.

None of it shows on the shelf, because the index is built by walking the library. That
is exactly why it accumulates unnoticed: two retired omnibuses left 1.35 MB of cover
files and four stale rows that no check would ever have reported.

`tools/prune_orphans.py` sweeps it, and is built around one asymmetry. Failing to clean
costs clutter. Cleaning too much costs reading positions and the cover verdicts, which
are the only judgements on this shelf made by a person looking at the picture. So it
copies the database and integrity-checks the copy before deleting anything, counts
every live book's child rows before and after and requires them identical, and refuses
outright if more than `--max-dead` books look retired at once.

That last guard is the one that matters. A library path resolving to nothing makes every
book look dead simultaneously, and a tool that trusted its own survey would take the
entire reading history with it. Its test suite pins that case by calling main() against
a library that is not there -- replacing an assertion that read
`assertLess(2, main.__defaults__ and 26 or 26)`, which reduces to `assertLess(2, 26)`
and tested nothing while appearing to cover exactly this.

## Closed, by decision

A ruling takes titles out of SCOPE, not off the TABLE. The distinction matters
because every fresh walk of the data resurrects what was already settled, and the
only defence against that is remembering, which is not one. So a closure is recorded
where the tool that would otherwise re-raise it can see it -- `CLOSED` in
tools/canon_gaps.py -- with its date and the words that authorised it.

- **1632 / Ring of Fire, closed 2026-11-20.** 30 of 107. The complete main line, all
  eight, plus the Italian and Russian threads whole; what is left is breadth, not
  spine. The canon list is NOT pruned and the count stays in the header, so the
  closure is reviewable and the have-of-total line stays honest. The 77 are reported
  as excluded by the ruling, named as 63 buyable and 14 the publisher lists as out of
  print, and `--show-closed` still prints every one.

Two things a closure must never become:

- **"Nothing missing."** That is the one rendering in which 77 excluded titles and a
  complete shelf look identical. A test fails if the closed branch ever reaches it.
- **Have-of-have.** Showing 30 of 30 instead of 30 of 107 turns a boundary into a
  claim of completeness. Also tested, also ablated red.

And a closure is Chris's to make, never mine: the recorded reason has to quote what he
actually asked, so a test on the stored ruling fails if it stops doing so. That test
began as a check that the reason ran past 80 characters, and the ablation walked
straight through it -- deleting the sentence naming whose decision it was left 300
characters of perfectly good prose behind and the test stayed green. Length was never
the property worth having.

**Closing 1632 decides 1632.** Sword of Truth stays open at 12 of 26 and is the one
series here whose total is a soft floor: its Wikipedia page was truncated when it was
read, so 26 is what that page showed, not what Goodkind published. The
publisher-grade re-read that fixed 1632 was offered and declined on 2026-11-20 --
declining the check is not closing the series, and the report says so under
"What is still open" rather than leaving it to be inferred.
## Open, deliberately

- **Bookmarks live only in this reader.** Character offsets are not EPUB CFI, so Moon+ Reader or Calibre could never read them. Choosing CFI instead is cheap now and expensive later — flagged, not decided.
- **Sourcing the 128 covers** is a job of its own, deferred to step 7. The generated tiles mean it never blocks anything.
- **Import** stays out. Limbo in January is a script, not a button.
- **Genre assignments** are my draft from series knowledge, not from a bibliographic source. Pern as *Science fantasy* and Darkness as *Epic fantasy* are the two most arguable.
- **The 3D object does not close up, and the gap is board that nothing draws.** Measured across all 1,150 books: the fore-edge face is 7–10 px narrower than the box depth and the head and tail are 36–37 px shallower, because `spine_px` includes the case while the fore-edge is `board + block + board` and the page block is narrower than both. All three numbers are *physically right* — a real book seen from above shows a rim of board either side of the paper. What is missing is that nothing paints that rim, so the head face sits centred in depth and leaves roughly 18 px uncovered at the front and 18 px at the back, top and bottom. The front cover also sits 1 px proud of the spine and fore-edge. At an angle those read as hard light-and-dark lines along the top of the cover, and they are the "tiny assembly issues" in the object proofs. **Fixable without any new art** — the board strips the fore-edge is built from are already in the manifest — but deferred while the backs are being redone, because it is geometry in `web/shelf.html` and touching it mid-batch would confuse one job with the other. What is *not* fixable this way, and is the real ceiling on six flat faces: a rounded page block, the groove along the joint, and headbands.
