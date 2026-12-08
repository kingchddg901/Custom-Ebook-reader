# Something to start with

Two things, so the reader and the binding tools can both be tried without
first going and finding material.

## `White Fang - Jack London.epub`

Jack London, 1906. Public domain in the United States and wherever copyright
runs to life plus seventy years; London died in 1916.

Copy it into a folder, point `library` in `config.json` at that folder, and you
have a working library. It is a good first book deliberately: **five parts and
twenty-five chapters**, two levels deep, so the chapter menu has something real
to show rather than the flat list a synthetic fixture produces.

187 KB, and all of that is prose and markup. It came from Project Gutenberg via
a Feedbooks edition of 2008 and was stripped before it was admitted — the
promotional pages, the logo images, the stylesheets only those pages used and
two stray `.DS_Store` files are gone, along with the cover and the binding
faces. Its attribution was deliberately kept; `NOTICE.md` explains why.

## `binding/`

One book's binding art and a manifest, so the pipeline in `MAKING-BINDINGS.md`
is something you run rather than only read:

```
python tools/build_surfaces.py --manifest example/binding/assembly.json
```

That writes six faces — front, spine, fore-edge, head, tail, back — plus a page
leaf, into `%LOCALAPPDATA%\BookReader\surfaces`. It needs Pillow. 727 KB of art
in, 249 KB of faces out.

`assembly.json` is also a worked example of the manifest format, and a test
checks that every key it uses is one `MAKING-BINDINGS.md` documents and that
every picture it names exists at the size it claims.

**The art is a work in progress.** The front is approved; the spine and the back
are stand-ins awaiting their finished design, so **take the geometry as the
example and not the look**.

Concretely, so you are not left wondering whether you have made a mistake:

- **The back is a flat leather field with a plain rule frame**, and it carries
  none of the front's motifs. A finished back in this house style is a
  composition — the same frame vocabulary as the front, corner fittings, and the
  book's own emblem centred on the board.
- **There is front artwork bleeding down the right edge of it.** That is an
  artefact of how the stand-in was made, not something you have done. Measured:
  the last ninth of the width varies 2.9 times as much as the rest of the field,
  and is more than twice as bright. It is left as it is because the binding is
  going to be redone, and editing somebody's art to tidy a placeholder is not a
  thing a repository should do quietly.
- **The spine is lettered but plain** — raised bands, title and author, and
  nothing else. A finished spine carries the fittings, the emblem at the head
  and a volume plate at the foot.

The geometry, which is what this pack is here to teach, is correct throughout:
the widths, the board, the page block and the inset are all exactly what the
settings produce. The pictures are also WebP re-encodings of the PNG
masters at the same pixel sizes — 727 KB rather than 6.3 MB — which costs
almost nothing visible, because the builder downscales to 768 px and re-encodes
regardless: 249 KB of output against 263 KB from the masters.

There is no page leaf or pastedown in the pack. The builder says so, falls back
to widening the fore-edge paper, and tells you the result is a placeholder —
which is worth seeing once, because it is exactly what the absence of an asset
looks like in this pipeline.

## Licences

The book is public domain. The art is **CC0 1.0**, along with the rest of the
generated pictures here; see `NOTICE.md`. Nothing in this folder asks anything
of you.
