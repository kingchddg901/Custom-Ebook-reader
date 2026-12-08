# The licence, and third-party components

`SPDX-License-Identifier: 0BSD`

## What the licence is for

The intent is the simplest one there is: take this and use it. Nothing is
wanted back — not credit, not notice, not a copy of your changes, not a mention
anywhere. 0BSD is how that is said in a form courts and companies already
recognise: the MIT licence with the attribution requirement removed, and as
permissive as a software licence gets while still being an accepted open source
licence.

This is written here rather than in `LICENSE` for a practical reason worth
recording. It was in `LICENSE`, below the licence text, and **GitHub then
reported the repository as having no licence at all** — its detector matches
the file against the known texts, and a thousand words of commentary pushed the
similarity below the threshold. A licence nobody's tooling recognises is a
licence that does not do its job, so `LICENSE` is now the canonical text and
nothing else.

Two things in it are deliberate and neither is a reservation. **The copyright
line** exists because a grant has to come from somebody: you cannot give away
rights without first being the person who holds them, and a licence signed by
nobody is weaker to rely on than one with a name on it. **The warranty
disclaimer** is kept because dropping it would not be generosity — it would
transfer risk from everyone who uses this onto one person who gave it away for
free. Every permissive licence keeps one for the same reason.

Dedicating this to the public domain instead was considered and is not an
improvement. CC0 is well drafted but expressly grants no patent rights, and
some projects decline it for code on that basis; the Unlicense attracts
drafting criticism and some organisations will not accept it. Both would make
this harder to adopt while changing nothing about what you may do with it,
which is already everything.

## What it covers

Everything in this repository that originated here: all the Python, Kotlin,
HTML, CSS and JavaScript, and the documentation.

It does not cover the books. Nothing in this repository is a book, and the
reader is pointed at a library you already have.

The 22 pictures and the two third-party pieces are each described below.

# Third-party components, and what each one asks for

Measured against the tree rather than remembered: this is what is actually here
or actually fetched at build time. **Nothing in it restricts the licence on the
rest** — every component below is permissive, and none is copyleft. `LICENSE`
is 0BSD on that basis.

A derived test keeps this honest. `WhatThePublicRepoPromises` reads
`android/gradle/libs.versions.toml` and the tracked binaries and asserts that
every one is named in this file, so adding a dependency without recording it
here turns red rather than passing quietly.

## In the repository

| what | licence | obligation |
| --- | --- | --- |
| `fonts/OpenDyslexic-*.woff2` (4 files) | SIL Open Font Licence 1.1 | ships with `fonts/OFL.txt`, which is required and present |
| `android/gradle/wrapper/gradle-wrapper.jar` | Apache Licence 2.0 | none beyond the licence itself |
| `example/White Fang - Jack London.epub` | public domain | none |

**The example book** is Jack London's *White Fang*, published 1906; London died
in 1916, so the text is public domain in the United States and wherever
copyright runs to life plus seventy years. It is here so the reader can be tried
without first going and finding an epub.

It came from Project Gutenberg via a Feedbooks edition of 2008, and it was
stripped before it was admitted: the About and Recommendations pages, the two
Feedbooks logo images, the stylesheets only those pages used, and two stray
`.DS_Store` files are gone, along with the generated cover and the embedded
binding faces. 1,006 KB became 192 KB, and all 30 prose documents were untouched
— the branding had been confined to four files, none of them prose.

**The attribution was deliberately kept.** `publisher: Feedbooks` and the source
URL are still in the metadata, and the title page says where the text came from.
Removing someone's credit while keeping their typesetting would be worse than
leaving their logos in; the logos are branding, the credit is not.

**The fonts** are copyright Abbie Gonzalez, with **Reserved Font Name
"OpenDyslexic"**. The OFL permits bundling them with software, including
software that is sold, provided the licence travels with them — it does, as
`fonts/OFL.txt`. Two things it asks: do not sell the fonts *on their own*, and
do not release a **modified** font under the OpenDyslexic name. Neither is done
here; the four files are unmodified upstream releases, served as-is at
`/fonts/`. The OFL covers the font files only. It is not copyleft over software
that uses them.

**The Gradle wrapper jar** is committed because that is how a Gradle wrapper
works — it is what bootstraps the build on a machine with no Gradle installed.
It is Gradle's own binary, unmodified.

## The pictures: CC0, which is as far as this goes

There are 22 picture files in this repository and they all sit under
`android/app/src/main/` — the launcher icons at five densities in `res/`, and
the page leaf and the inside-board pastedown in `assets/`. Nothing else here is
a picture; `.gitignore` refuses `*.png` and `*.webp` outright, so these exist as
deliberate force-added files rather than as things that drifted in.

**They were generated by Google's Gemini image generator from prompts the author
wrote and tuned**, and they are dedicated to the public domain under
**[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)**:
`SPDX-License-Identifier: CC0-1.0`.

Do what you like with them. Use them, change them, sell them, credit nobody.

Three things make that the right instrument rather than a loose gesture.

- **Nothing is owed upstream.** Google's Terms of Service say that where a
  service lets you generate original content, Google will not claim ownership
  over it. No attribution is required by anyone's terms.
- **The author claims them to the extent that tuned prompts confer anything, and
  gives that away.** Whether prompting produces a copyrightable work is
  unsettled — the usual position is that output with no human creative input
  cannot be registered, and a prompt has generally not been treated as enough on
  its own. CC0 does not need that question answered: it hands over whatever
  rights exist, and where none exist it changes nothing. Either way nobody
  downstream has anything to comply with, which is the only outcome that matters
  here.
- **There is nothing more permissive to move to.** A public-domain dedication is
  the ceiling; past it there is no instrument, only silence, and silence is worse
  because it leaves a reader guessing.

**Why CC0 here and 0BSD for the code, when `LICENSE` explains that CC0 was
rejected?** Because the objection to it was specific: CC0 expressly grants no
patent rights, which matters for software and is irrelevant to a picture. Using
the right instrument for each is not a reversal — picking one licence for both
and calling it consistency would have been the mistake.

The icons are not pasted in by hand, which is why this is checkable rather than
remembered: `tools/make_app_icon.py` cuts all five densities and both mask
shapes from one source picture, and the crop is written down in the tool.

## Fetched at build time, not in the repository

All Apache Licence 2.0, none vendored, each resolved by Gradle from the version
pinned in `android/gradle/libs.versions.toml`:

| group | why it is here |
| --- | --- |
| `androidx.core` | `core-ktx` |
| `androidx.appcompat` | `AlertDialog`, for the WebView's dialogs |
| `androidx.activity` | `activity-ktx` |
| `androidx.webkit` | `WebViewAssetLoader`, the https virtual origin the reading view depends on |
| `androidx.documentfile` | the Storage Access Framework folder the books live in |
| `org.apache.commons` | `commons-compress` — Java's own `ZipFile` cannot open a file descriptor, and SAF hands out nothing else; this one takes a `SeekableByteChannel`, so a 1.7 GB library is read in place rather than copied into the app |

Plus the Kotlin standard library, the Android Gradle Plugin and Gradle itself,
all Apache 2.0.

**If you ever distribute a built APK**, Apache 2.0 asks that its notice travel
with the binary — the usual answer is an attributions screen or a bundled
`NOTICE`. It asks nothing of the source tree, which is all this repository is.

## Used if present, never linked

| what | licence | how |
| --- | --- | --- |
| Calibre (`ebook-convert.exe`) | GPL-3.0 | `tools/convert_batch.py` runs it with `subprocess.run` |
| Pillow | MIT-CMU | imported by nine of the files in `tools/`, never by `reader/` |

**Calibre is a GPL program, and that is not a problem**, because nothing here
links against it or ships it. `convert_batch.py` invokes a separate executable
the way a shell script would, for formats the hand-rolled converter does not
handle. If Calibre is not installed, that one tool says so and stops. MOBI and
PRC need it least of all — `tools/mobi_to_epub.py` does those with nothing but
the Python standard library.

**Pillow is optional and build-time only.** The server imports it nowhere: it
serves pictures that already exist. Only the cover and binding tools need it,
and the test suite skips the tests that reach them when it is absent rather
than erroring.

## What the repository deliberately does not contain

No books, no cover art, no bindings, and no reading state. The library lives
outside the tree, the art is made elsewhere, and positions, bookmarks and the
server's signing secret live under `%LOCALAPPDATA%` and are generated per
install. See `README.md`.
