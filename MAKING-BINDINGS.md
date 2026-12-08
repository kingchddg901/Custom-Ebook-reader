# Making the bindings

How a book gets its six faces, from nothing to a picture inside the epub.

Every number in this document was measured against a real 1,150-book library and
says so. Where a relationship holds for every book it is written as a formula;
where it does not, it says that too, because a formula that is nearly true is
worse than a sentence.

## What you end up with

Six pictures per book, stored **inside the epub** under `bookreader/`, STORED
rather than deflated so a phone reads one by byte range with nothing to
decompress:

`front`, `spine`, `edge` (the fore-edge), `head`, `tail`, `back`.

Five are keyed by book id. The back is keyed by a hash of its own picture,
because a back is shared — across the library this was built for, **283 distinct
backs serve 1,150 books**. Two further faces, the page `leaf` and the
inside-board `pastedown`, are one shared pair for every book and live in the
app rather than in a thousand copies of themselves.

The authority on which faces exist is `reader/surfaces.py:KINDS`. Three other
modules derive from it rather than repeating it, and a test fails if any of them
disagrees — including this document's own table, in `README.md`.

## Where the art fits

**Making the art is not in this repository, and cannot be.** It needs an image
generator, a house style and somebody's judgement. Everything on either side of
it is here:

```
your books ──► house_spec.py ──► build_spec.py ──►  spec.json
                                                       │
                                                  [ make the art ]   ← not here
                                                       │
                                                       ▼
                              an assembly manifest ──► build_surfaces.py ──► embed_surfaces.py ──► verify_surfaces_embed.py
                              (JSON, written by you)   (WebP, per book)      (into each epub)      (reads CRCs only)
```

Two contracts, and they are the only two things you have to get right.
`spec.json` says **what art is needed** — every face of every book, at an exact
pixel size, from the books' own word counts. The assembly manifest says **where
the art ended up** and how to cut it. Produce those and the rest is mechanical.

The manifest is the one piece you still have to write yourself, because only you
know where your art landed. Its format is below, in full.

## The house geometry

**Every number below is a setting or derived from one.** None is a free choice
made per book and none is a magic constant — which matters if you are binding a
different library, because a mass-market paperback and a quarto want different
numbers and the same arithmetic.

They live in `tools/house_spec.py`, which is where to change them:

```
python tools/house_spec.py                    the defaults and what they imply
python tools/house_spec.py --template > mine.json     a spec to edit
python tools/house_spec.py --spec mine.json --words 95000
```

| setting | here | what it is |
| --- | --- | --- |
| `words_per_page` | 333 | a standard hardback setting |
| `min_pages` | 32 | below this a spine is too thin to letter |
| `leaf_mm` | 0.095 | one sheet of book paper; two pages to a leaf |
| `case_mm` | 5.5 | two boards and the hinge |
| `trim_mm` | 155 | the width of the front board |
| `trim_px` | 1024 | the width the covers are authored at |
| `page_height_px` | 1536 | the height every face is authored at |
| `square_mm` | 3.0 | the board's overhang past the paper, at head, tail and fore-edge |
| `board_mm` | 2.5 | the thickness of the board itself |
| `board_px` | 14 | what a board is actually drawn at; see below |
| `edge_fraction` | 0.07 | how much of the cover's own edge is sampled for its colours |

`square_mm` and `board_mm` are two different measurements and are easy to
conflate — one is how far the board overhangs the paper, the other is how thick
the board is. The first version of `house_spec.py` derived the board width from
the square and so reported 20 px where the record says 17.

Everything else follows:

```
px_per_mm     = trim_px / trim_mm                         = 6.6065
pages         = max(32, round(words / words_per_page))
spine_mm      = round((pages / 2) × leaf_mm + case_mm, 2)
spine_px      = round(spine_mm × px_per_mm)
page_block_h  = round(page_height_px − 2 × square_mm × px_per_mm)   = 1496
page_block_w  = round(trim_px − square_mm × px_per_mm)              = 1004
trim_height   = page_height_px / px_per_mm                          = 232.5 mm
```

So the **232.5 mm trim height is a consequence, not a setting** — it is what a
1536 px face means once a 1024 px cover is declared to be 155 mm wide. Likewise
the 1496 px paper band and the 1004 px head and tail are the square, in pixels,
taken off the trim. Change `trim_mm` and all of them move together.

The one setting that is a **judgement rather than a measurement is `board_px`,
14**. `board_mm × px_per_mm` gives 17, and 14 was chosen by eye, because a board
is judged at shelf size and not in a table. That is allowed — but it has to be
declared, so `house_spec.py` always reports `board_px_if_derived` beside it and
the manifest carries `board_width_px_at_1536`. A deliberate override should never
be indistinguishable from a measurement.

The paragraphs below describe the result for this library.

| face | size | notes |
| --- | --- | --- |
| `front` | 1024 × 1536 | the cover |
| `back` | 1024 × 1536 | shared between books |
| `spine` | `spine_px` × 1536 | the only face whose width varies by book |
| `head` | 1004 × *block* | the top of the page block, seen from above |
| `tail` | 1004 × *block* | the bottom |
| `fore_edge` | (14 + *block* + 14) × 1536 | board, page block, board |

*block* is the thickness of the paper, in pixels, and is the only quantity that
varies: **46 to 531 px** across the library. Everything else is constant.

**The board is 14 px and does not change.** Not 14 px per book — 14 px, full
stop, for every book in the library. A board is a board; only the paper between
them gets thicker. This matters when judging the art: a correct 14 px board
reads as *"6% of the face where 17% is wanted"* the moment the face itself is
too wide, so compare boards in **absolute pixels** and the page block against
its own `fore_edge.w`, never as a fraction of anything.

**The fore-edge is three layers**, and this is exact for all 1,150:

```
w = 14 + block + 14
layer 0   board   14 × 1536   at (0, 0)
layer 1   paper   block × 1496  at (14, 20)     ← inset 20 px top and bottom
layer 2   board   14 × 1536   at (14 + block, 0)
```

The 20 px inset is what makes the paper sit *between* the boards rather than
flush with them, and `recess_color` fills what shows behind it — one dark colour
per book, taken from that book's own palette.

### Where `spine_px` comes from, checked against the library

The arithmetic above was read out of the spec builder. Checked against the
manifest it produced, two relationships hold for **1,150 of 1,150 books**:

```
spine_mm = text_block_mm + 5.50
spine_px = round(spine_mm × 1536 / 232.5)
```

Those are the same two formulas with `case_mm` and the implied trim height
substituted in, which is the point: the spec and the art agree exactly, book by
book, with no exceptions to explain.

**Thickness comes from the book's own text, not from a catalogue.** The word
count is measured out of the epub, and the whole library is then treated as one
imagined reprint in a single binding. Real hardback page counts were tried first
and abandoned on the evidence: on the single best case available — one series,
one publisher, one typesetting — a catalogue gave characters-per-page spanning
1,525 to 3,771, with **42% of pairs inverted**, the longer book reporting fewer
pages. That would have been visible on the shelf as a thin book where a fat one
belongs. One honest setting applied to every book beats a lookup that is wrong
two times in five.

Two quantities in `house_edition` are roundings of the chain above rather than
inputs, and the document says so rather than offering a formula that nearly
works: `text_block_mm` equals `round(leaves × 0.095, 2)` for only 524 of 1,150
and `pages` equals `leaves × 2` for only 572, because `leaves` is stored as a
whole number of sheets and an odd page count loses the half. **Rely on
`spine_px`; treat `pages` and `leaves` as description.**

## The manifest

One JSON file. Every path inside it is relative to **the manifest's own
directory**, except a front's source, which is absolute.

### Top level

| key | read by the builder | what it is |
| --- | --- | --- |
| `books` | **yes** | the list below |
| `paper_texture` | **yes** | the page-edge paper, used as a fallback leaf |
| `spec_sha256` | yes, recorded | which spec produced this, carried into the output |
| `board_width_px_at_1536` | yes, recorded | the board constant, for the record |
| `spec_source` | no | where the spec came from |
| `paper_crop_units` | no | `pixels` |
| `layer_origin` | no | `top left` |
| `rotation` | no | `counterclockwise degrees` |
| `asset_count`, `asset_bytes`, `assets_by_folder` | no | what the art adds up to |
| `errors` | no | anything the spec builder could not resolve; should be empty |

The four it does not read are for whoever is looking at the file. Write them
anyway: `layer_origin` and `rotation` in particular are the two conventions that
silently ruin a head or a tail if a generator assumes the other one.

### Per book

| key | read | what it is |
| --- | --- | --- |
| `id` | **yes** | must match the reader's own book id, or the face serves nothing |
| `title` | **yes** | carried into the index |
| `house_edition` | **yes** | the arithmetic for this book; the fields below |
| `faces` | **yes** | the six below |
| `author`, `series`, `reading_order`, `library_epub` | no | provenance, and worth keeping |

`house_edition` carries what the settings worked out for this one book. Only
`pages` and `spine_px` are read by the builder; the rest is there so the number
can be checked later rather than taken on trust.

| key | what it is |
| --- | --- |
| `spine_px` | the spine's width in pixels — the one value the art must match |
| `pages` | the page count the word count implied |
| `height_px` | the authored height, `page_height_px` from the settings |
| `spine_mm`, `text_block_mm`, `leaves` | the millimetre working, and roundings of it |
| `basis` | what the page count was derived from; `words` here |

### Per face

A face is **one picture** or **a stack of layers**, never both. Both forms carry
`w` and `h`, and the builder resizes to them if the source differs.

- **One picture**: `image`, a path relative to the manifest. Used by `spine` and
  `back`.
- **One picture, with provenance**: `source`, an object of `{image, kind}` whose
  `image` is **absolute**, not relative. Used by `front`, because where a cover
  came from is worth recording beside it — in this library, 851 approved covers
  and 299 reader overrides.
- **Layers**: `layers`, a list, plus optional `recess_color` for whatever shows
  through. Used by `fore_edge`, `head` and `tail`.

### Per layer

| key | required | what it is |
| --- | --- | --- |
| `image` | yes | path relative to the manifest |
| `x`, `y` | yes | where to paste it, origin top left |
| `w`, `h` | yes | the size it ends up; resized if the source differs |
| `crop` | no | `{x, y, w, h}` in pixels, applied before rotation |
| `rotate_deg` | no | counterclockwise, applied after the crop |

Of 5,750 layers in the real manifest, 3,450 carry both `crop` and `rotate_deg` —
exactly the heads, the tails and the fore-edge paper bands, all three of which
are cut out of one shared texture.

### Shared files beside the manifest

`Page - leaf.png` and `Page - pastedown.png`, if present, become the two shared
page faces. The leaf is **cut, never scaled**: a correctly proportioned 2:3
sheet is left at whatever size it arrives, because scaling it up and then back
down magnified the grain for nothing. If there is no leaf the builder falls back
to widening the fore-edge paper, which is a stack of page *edges* — face-on its
striations read as ruled lines, so it looks like a placeholder, because it is
one.

## What to share, and why it is most of the work

Generating one of everything per book is the obvious approach and the wrong one.
Unique art for every face would be **4,383 megapixels**. The real art is
**2,241 files, 685 MB**:

| art | count | shared how |
| --- | --- | --- |
| spines | 1,150 | one per book, but each is a **composite** of its series template with only the lettering band redrawn |
| board strips | 807 | a couple per series |
| backs | 283 | one per series |
| paper texture | 1 | one sheet, cropped per book for the edges |

A spine is 90–94% pixel-identical to its series template. So a series of twenty
books is one back, two board strips, one spine template re-rendered at twenty
widths, and twenty lettering bands — not twenty of everything. On a 75-book
batch that was 4.4 megapixels of real generation against 207 if each book had
its own: a saving of about **98%**.

This is deliberate and it is not a defect to be fixed. A shared back is correct:
an endpaper and a back board are the same material whatever book they are on.

What is *not* shareable is palette assignment, because that is art direction
rather than a rule. One colourway per sub-series, or per narrative thread, or
one book alone in a palette of its own — all legitimate. The only mechanical
check worth making is that a book's back, board and spine stock all come from
the palette it claims.

**Never source a front from inside an epub.** The embedded cover is capped at
1,000 px, so it would arrive 536 px shorter than every other face. Take it from
the cover the binding was designed around.

## Running it

### 1. Decide the house, and see what it does

```
python tools/house_spec.py --template > house.json      edit this
python tools/house_spec.py --spec house.json            check what it implies
```

It prints the settings, everything derived from them, and what a book of each
length becomes — so a change to `words_per_page` or `trim_mm` can be looked at
before any art is made. Changing a setting is free; the art it invalidates is
not.

### 2. Build the spec from your own books

```
python tools/build_spec.py --out spec.json --spec house.json
python tools/build_spec.py --out spec.json --only 20          a look first
python tools/build_spec.py --out spec.json --library D:/books
```

This walks the folder, counts the words in each book's own text, and writes
every book with the exact pixel size of each of its six faces. That file is the
brief for whoever makes the art. It records the settings and the derived
constants beside the books, because art whose spec is not recorded cannot be
checked afterwards.

Two refusals it makes rather than trusting itself: it will not write its output
inside the library, and `--exclude` / `--exclude-from` take relative paths that
are matched **before anything opens the file** — a library can hold a book that
is corrupt, enormous, or simply ruled out. A misspelled exclusion is reported
rather than ignored, because an exclusion that matches nothing looks exactly
like protection.

The defaults reproduce the library this was recovered from exactly: **1,149 of
1,149 spine widths identical** to a manifest produced by a different
implementation before `house_spec.py` existed. (The 1,150th is the excluded
book.)

### Or practise on the one that ships

`example/binding/` holds one book's art and a manifest, so steps 3 and 4 can be
run before you make anything of your own:

```
python tools/build_surfaces.py --manifest example/binding/assembly.json
```

727 KB of art in, 249 KB of faces out, and `assembly.json` is a worked example
of the format specified above. Two honest caveats: the art is a work in
progress — the front is approved, the spine and back are stand-ins awaiting
their finished design, so **take the geometry as the example and not the look**
— and the pictures are WebP re-encodings of the PNG masters rather than the
masters themselves. The pack also deliberately has no page leaf, so you get to
see what a missing asset looks like: the builder says so, falls back to widening
the fore-edge paper, and tells you the result is a placeholder.

### 3. Make the art, then build the faces

`config.json` needs `surfaces_manifest` pointing at the assembly manifest. Then:

```
python tools/build_surfaces.py                 build what is missing
python tools/build_surfaces.py --only 20       the first 20 books, for a look
python tools/build_surfaces.py --rebuild       build everything again
```

Output goes to `%LOCALAPPDATA%\BookReader\surfaces\<kind>\`, as WebP at 768 px
tall and quality 84 — half the authored height, which is still over 1.4× what
the object view draws. On the real library that is **6,035 files and 223.5 MB**,
from 685 MB of PNG. `--height` and `--quality` override both.

**Replacing art is incremental and safe.** A face is rebuilt when any picture
it is cut from is newer than it, so dropping a new back into the manifest's
folder and re-running rebuilds that back and nothing else. This was not always
true: "already there" used to mean "leave it alone", so new art under an old
filename was skipped in silence and the shelf kept showing what had been
replaced. That matters most for backs, which are SHARED -- one stale file is a
whole series still wearing the old cover.

It also writes `surfaces.json`, which is what the shelf reads. Its `rev` is
`1.<unix time>`, so **every build invalidates the browser cache by
construction** — a hand-bumped revision was tried first and forgotten within the
hour, which is how a year-long `immutable` cache served week-old art.

### 4. Put them in the books

```
python tools/embed_surfaces.py                 adds bookreader/ to each epub
python tools/verify_surfaces_embed.py <backup> checks every book against a backup
```

The embedder adds files under `bookreader/` and makes exactly one metadata edit:
a `<meta>` tag naming the build, so a re-run is incremental. The verifier reads
**only the zip's central directory** — per-member CRCs — so it can check a book
without opening it.

Two things that will bite an OPF edit on a real shelf: some books write
`<opf:metadata>` with a namespace prefix, so any text edit has to allow a prefix
on the closing tag; and `verify_against_backup.py` is the **wrong** tool after
an embed, because it expects only the cover to differ.

## What is not here

Said plainly, because the gap is the point of this document.

**The batch checkers are outside this repository.** They check a delivered batch
against the spec — board declared *and* the board PNG measured, block against the text block,
face against `14 + block + 14`, paper at `y = 20`, spine PNG at `spine_px × 1536`,
back at 1024 × 1536, head and tail at `1004 × block`. Everything in that list is
checkable from the numbers in this document, so they are reproducible from it,
but they are not shipped.

**The prompts are not here either**, and they are the part that cannot be
written down as a rule — they are a house style, not a format.

**A derived threshold beats a fixed one.** The one piece of hard-won advice
about checking proofs: derive a gutter threshold from the sheet's own margin. A
fixed one split a dark back panel in two and reported five panels in a
four-panel proof.
