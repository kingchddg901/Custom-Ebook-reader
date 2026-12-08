# Pointing this at your own library

Everything here was measured by running the reader against a library it had
never seen, on a machine with no state: a fresh database, a fresh config, three
books in two series. It works with **one line of configuration changed**. This
document is the handful of things that run worked out that nothing told it.

## There is a book in here to try it on

`example/White Fang - Jack London.epub` — Jack London, 1906, public domain.
Copy it into a folder, point the reader at that folder, and you have a working
library in about a minute. It is a good first book on purpose: five parts and
twenty-five chapters, so the chapter menu has something real to show.

It ships with no cover and no binding art, which is deliberate — the art tools
are then something you run rather than something already done. See `NOTICE.md`
for where the text came from and what was stripped out of it.

## The short version

```
run.cmd
```

That generates `%LOCALAPPDATA%\BookReader\config.json`, prints what it found,
and serves the reader at `http://127.0.0.1:8787/`. Then set `library` in that
config file to your folder of epubs and start it again.

Nothing else is required. No catalogue, no cover art, no bindings, no genre
table — the reader degrades rather than failing, and says so at startup. The
rest of this document is what each of those files would add.

## How a folder becomes a shelf

**This is the one thing you have to get right, and it is a folder layout rather
than a file to write.**

```
<your library>\
    Harrow County Chronicles\
        01 - The Weir - Imogen Vance.epub
        02 - The Drowned Mill - Imogen Vance.epub
    Standalones\
        Lantern of the North - Bram Okonjo.epub
```

- **The series is the folder path**, relative to the library root. Nested
  folders become part of it. A book sitting loose at the root gets the series
  `Unfiled`.
- **The filename is `<order> - <title> - <author>`**, and every part is
  optional:

| filename | order | title | author |
| --- | --- | --- | --- |
| `01 - The Weir - Imogen Vance` | `01` | The Weir | Imogen Vance |
| `Lantern of the North - Bram Okonjo` | — | Lantern of the North | Bram Okonjo |
| `12 - A Memory of Light` | `12` | A Memory of Light | — |
| `Dragonflight` | — | Dragonflight | — |
| `1636 - Mission to the Mughals - Eric Flint` | — | 1636 - Mission to the Mughals | Eric Flint |

Two rules make that table work. **The author is the LAST ` - ` segment**, so a
title containing a dash survives. And **a reading order is one to three
digits**, which is why `1636` stays in the title: a year is not a position in a
series, and two books titled by year in one series would otherwise look like
books 1636 and 1637 of something.

**What the file says beats what the filename says.** The order of precedence
for title and author is: the epub's own metadata, then the catalogue, then the
filename. So the filename is a fallback, not an override — if a book shows the
wrong title, the title is wrong inside the book, and `tools/set_credits.py` is
the tool for that.

## The three files you may want, and what each buys

All three are optional. The reader starts without them and tells you which are
missing.

### `data/genres.csv` — which shelf a series lives on

**The copy in this repository describes one particular collection**, and on
anybody else's library it does nothing: the first run against a new library
reported *"180 genre rows matching no series"* and gave every book the genre
`Unclassified`. **Replace it with your own.** It is yours to own, not an
internal table.

```
series,genre,tags,note
Harrow County Chronicles,Fantasy,"gothic,rural",
```

- `series` must match the folder name exactly, and must be unique — a duplicate
  is reported rather than silently winning.
- `tags` is comma-separated inside the one field.
- A row matching no series is reported at startup, because on the shelf that
  looks exactly like a book deliberately left unclassified.

### `data/subseries.csv` — a level below a series

Only needed where one folder holds more than one sequence. Same shape:

```
series,key,subseries,note
Harrow County Chronicles,weir,The Weir Cycle,
```

### `CATALOGUE.csv` — in the library folder, not the repository

This one lives **beside your books**, at the root of the library folder, and it
is the only one that is about your files rather than your taxonomy. Without it
every book reads as "uncatalogued" at startup and `chars` is 0 for all of them,
which costs you length information and nothing else — the books still open and
read.

It is keyed on the `path` column, which is the book's path relative to the
library root. Keyed on path rather than on title deliberately: a reconciliation
by title produced about 300 false matches when this library was built, because
a book's embedded title and its filename-derived title legitimately differ.

The columns are declared in code, in `tools/import_books.py`, as `FIELDS` —
`series`, `reading_order`, `title`, `author`, `format_origin`, `cover_source`,
`body_text_chars`, `file_bytes`, `source_library`, `source_file`, `path`.
`tools/import_books.py` writes the file, so the easiest way to get one is to
let an import create it.

### All three are UTF-8 with a byte-order mark, and CRLF line endings

Not a style preference — it is what makes them open correctly in Excel, and
there are tests asserting it. **A rewrite in an ordinary editor will usually
drop the BOM and turn the suite red**, which is a confusing way to find out. If
you are generating one, write it with `utf-8-sig` and `\r\n`. The reader itself
reads them with `utf-8-sig`, so it does not care either way; only the tests and
Excel do.

## What a first run actually prints

The startup report is the diagnostic. From the fresh-library run:

```
  3 epubs on disk · 0 catalogued · 3 uncatalogued · 0 catalogued-but-missing
  2 series · 180 genre rows · 2 without a genre · 180 genre rows matching no series
  covers: tile 3
    ! CATALOGUE.csv not found in ...
    ! no genre: Harrow County Chronicles
    ! genre row matches no series: ... and 168 more
```

Every one of those lines is a thing you can ignore. None of them stopped the
reader from finding the books, detecting five chapters in each, serving them, or
drawing a shelf.

## Before you import anything

```
python tools/find_duplicates.py --candidates D:/new-books
```

It compares by TEXT, not by title, and reports four buckets: already on the
shelf, holds books you already have, partial overlap, and no meaningful
overlap. Run it before an import and you will not acquire a book twice.

The second bucket is the one worth the trouble. Run against 102 converted
books, matching on title and author said ten omnibuses were new and called an
eleventh a duplicate of a single novel when it held two; the content check
found that **none of the 102 were new** and that those eleven held 27 novels
already on the shelf, at 87 to 100 percent. An omnibus scores LOW on any
similarity measure, because it is three times the length of any one novel in
it, so similarity misses exactly the case worth catching. `--self` asks the
same question of the library about itself.

## Covers

Books with no usable cover draw as a lettered tile — that is what `covers: tile
3` meant above. The reader never invents a cover and never stretches a small one
past `min_cover_width` (300 px, measured rather than guessed; see the comment on
that setting).

If you want art, `/covers` is a page for reviewing and installing it, and the
cover tools in `tools/` need Pillow. None of them is required to read.

## The settings

`config.json` is generated with **every** key present, and each one is
documented where it is defined, in `reader/config.py`. Read that file rather
than a list here, which would be a second copy to keep in step. Two worth
knowing before you start:

- **`lan`** — `false` binds `127.0.0.1` and nothing on the network can see it.
  `true` binds `0.0.0.0` for a phone, and that is when `passcode` starts
  mattering. An empty passcode does **not** mean "no gate": on a LAN start it
  means "mint one". `no_passcode` is the actual off switch.
- **`surfaces_manifest`** — the physical bindings, and the default is a path
  from the machine this was written on. Empty or missing means no bindings and
  the shelf says so. See `MAKING-BINDINGS.md`.

## Where to go next

- `README.md` — what the thing is, and the binding idea in brief
- `MAKING-BINDINGS.md` — giving your books physical covers, spines and edges
- `android/README.md` — the phone app, which reads the same pages offline
- `DESIGN.md` — the long reasoning: the pager's geometry, what counts as being
  in the library, and two standing lists of what is closed and what is open
