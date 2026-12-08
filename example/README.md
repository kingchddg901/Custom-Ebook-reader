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

**The front is finished art; the spine and the back are stand-ins.** That is how
a library of this size gets bound — every book gets a binding first, and the
faces are brought up one at a time when a book warrants it. So **take the
geometry as the example and not the look.**

What you are looking at, so none of it reads as something you broke: the back is
a plain leather field rather than a composition, and carries a strip of the
front's artwork down its right edge; the spine has its bands and lettering and
none of the furniture a finished one gets. All of that is upstream of this
repository and is left exactly as it arrived.

The geometry is the part that is already right, and it is the part this pack
exists to teach: the widths, the board, the page block and the inset are all
precisely what the settings in `tools/house_spec.py` produce. The pictures are also WebP re-encodings of the PNG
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
