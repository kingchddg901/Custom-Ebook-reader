"""Build the physical surfaces of every book: front, spine, fore-edge, head, tail, back.

  python tools/build_surfaces.py                 build what is missing
  python tools/build_surfaces.py --rebuild       build everything again
  python tools/build_surfaces.py --only 20       the first 20 books, for a look

WHAT THIS IS. Every book in the library has been rendered as a physical object -- a
front, a back, a spine, and three paper edges -- against a house binding spec. The
art arrives as an assembly manifest: a list of layers, crops and rotations, 685 MB of
PNG, sitting outside this repository. This turns that into something the shelf can
draw, and it is the only place that understands the manifest's format.

WHY IT IS A TOOL AND NOT THE SERVER. The same reason as make_thumbnails.py. Pillow is
needed to composite a fore-edge out of three layers and to rotate a head out of a
shared paper texture; the server has no image library and should not grow one. The
surfaces are built once, offline, and the server only ever serves a file that exists.

WHY IT DOWNSCALES. A spine PNG is a median 329 KB for a strip 130 px wide, because
the paper and cloth textures are noise and PNG cannot compress noise. The 1,150 of
them come to 357 MB. A shelf that fetched those would behave exactly as the shelf did
before thumbnails existed: everything in flight at once, everything timing out, and an
error handler quietly drawing a blank where the art should be. At half height in WebP
a spine is about 20 KB.

THE FRONT IS BUILT HERE, and for a while it was not. The reason it was left out was
sound and is now spent: the shelf already had a front, because /api/cover/<id> serves
the installed override. The phone build has no /api/cover and no override folder --
it has a folder of books -- so the front is the one surface a book could not describe
about itself, and the house spec's sixth face was missing from the five embedded in
every epub.

It is cut from the SAME source the binding was designed around: the manifest's
`faces.front.source.image`, which is 1024x1536 in all 1,150 books (measured, not
assumed -- 851 approved covers and 299 BookReader overrides, every one of them that
size). Not from inside the epub, whose cover is capped at 1000 px and would give a
front 36 px short of every other face.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow is not installed.  pip install Pillow")

from reader import config, surfaces  # noqa: E402

# Half the 1536 px the faces are authored at. The shelf draws a spine about 360 px
# tall and the object view about 520, so 768 is still over 1.4x at the largest.
HEIGHT = 768
QUALITY = 84
# The shape of the output. Bump it when a face's meaning changes, so an old build
# is replaced rather than kept.
REV = "1"

# The faces built one per book -- DERIVED, not spelled again. reader/surfaces.py
# holds the one list of servable kinds, and this is that list without `back`, which
# is SHARED and so built once per distinct picture further down. Spelled out here
# as its own literal it would be a copy that a green run cannot tell is stale: a
# face added to one list and not the other builds nothing and serves nothing, with
# no error anywhere.
KINDS = tuple(k for k in surfaces.KINDS if k != "back")

# What the manifest calls each of them. Only the fore-edge disagrees with the name
# we serve it under. A kind added to surfaces.KINDS and not to this map raises a
# KeyError naming it on the first book, which is the loud failure worth having --
# the alternative was a hand-written list of pairs that simply built one face fewer.
MANIFEST_KEY = {"front": "front", "spine": "spine", "edge": "fore_edge",
                "head": "head", "tail": "tail"}

# One leaf, shared by every book. A page is the same paper in all 1,150 of them,
# and the only thing that differs is the TYPE on it -- which is text the shelf
# already has, set live in the page's own DOM. Rendering 1,150 title pages as
# pictures would be 1,150 files that cannot be re-typeset, cannot be searched,
# and go blurry when you zoom; a shared leaf with live type does none of that.
#
# It is cut from the binding's OWN fore-edge paper rather than invented, so the
# page you see when the book opens is the paper you see stacked at the edge. That
# texture is only 496 px wide, so it is mirrored outward to reach a full 1024.
PAGE_W, PAGE_H = 1024, 1536


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def human(n):
    return f"{n / 1024:.0f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


_mute = []      # non-empty once stdout has gone away


def say(msg, **_):      # **_ swallows a leftover flush=True; say always flushes
    """Print, but never let printing end the run.

    `build_surfaces.py | head -3` kills this process on its fourth line, and the
    index is written LAST -- so the run rewrote the page leaf, died on a progress
    line, and left surfaces.json holding the previous build's revision. The art had
    moved and the cache token had not, which is the exact failure the revision
    exists to prevent. A closed stdout is not a reason to abandon the work.
    """
    if _mute:
        return
    try:
        print(msg, flush=True)
    except Exception:
        # Deliberately broad, and it does NOT close stdout. Closing it was the
        # first attempt and it did not work: the next print then raised
        # ValueError rather than BrokenPipeError, which the guard did not catch,
        # and the run died on the line after the one it had survived.
        _mute.append(True)


# Art that did not arrive at the size the manifest declares. The builder RESIZES
# to fit rather than refusing, which is the right behaviour -- a batch one pixel
# out should still build -- but it was SILENT, and silence is the problem here,
# because squashed art looks like art.
#
# Measured over the library this was written for: 3,450 single-image faces and
# 2,300 uncropped layers, every one matching its declaration. So this has never
# fired. It costs nothing until it does, and when it does it is the only thing
# that would say so.
RESIZED = []


def load_layer(root, lay, cache, label=""):
    """One layer of a face: the whole image, or a crop of it, rotated if it says so."""
    p = os.path.join(root, lay["image"])
    im = cache.get(p)
    if im is None:
        im = cache[p] = Image.open(p).convert("RGB")
    c = lay.get("crop")
    if c:
        im = im.crop((c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]))
    deg = lay.get("rotate_deg") or 0
    if deg:
        im = im.rotate(deg, expand=True)
    if (im.width, im.height) != (lay["w"], lay["h"]):
        # Only worth reporting when nothing else has already changed the size: a
        # crop or a rotation makes the comparison one of geometry rather than of
        # what was delivered, so it would report differences that are not faults.
        if not c and not deg:
            RESIZED.append(("%s layer %s" % (label, os.path.basename(lay["image"])),
                            (im.width, im.height), (lay["w"], lay["h"])))
        im = im.resize((lay["w"], lay["h"]), Image.LANCZOS)
    return im


def face_image(face):
    """The one picture a face is cut from, or None when it is composited of layers.

    Two spellings, because the manifest uses two. The edges and the back carry
    `image` relative to the manifest; the FRONT carries `source: {image, kind}`
    with an absolute path, because a front's provenance -- an approved cover or a
    BookReader override -- is worth recording beside it. An absolute path survives
    os.path.join unchanged, so both go through the same line below, but relying on
    that quietly is how a path bug hides: say which it is.
    """
    if "image" in face:
        return face["image"]
    src = face.get("source") or {}
    return src.get("image")


def sources_of(face):
    """Every picture a face is cut from: one image, or all of its layers."""
    one = face_image(face)
    return [one] if one else [lay["image"] for lay in face["layers"]]


def stale(out_path, root, rels, rebuild):
    """Does this face need building?

    "Already there" used to mean "leave it alone", and that is wrong the moment
    somebody REPLACES a picture. Measured before it was changed: rebuild a face
    after overwriting its source with different art under the same filename and
    the builder reported "0 built, 6 already there" and left the old face on
    disk, byte for byte. Silently -- the shelf would go on showing art that had
    been replaced, and nothing anywhere would say so.

    That matters now because the backs are being redone a series at a time, and
    a back is shared: one stale file is a whole shelf still wearing last
    month's cover. So a face is rebuilt when any picture it is cut from is
    newer than it, which is what "incremental" was always supposed to mean.

    A source that cannot be stat'd is left to fail loudly when it is opened,
    rather than being guessed at here.
    """
    if rebuild or not os.path.exists(out_path):
        return True
    try:
        made = os.path.getmtime(out_path)
    except OSError:
        return True
    for rel in rels:
        p = rel if os.path.isabs(rel) else os.path.join(root, rel)
        try:
            if os.path.getmtime(p) > made:
                return True
        except OSError:
            pass
    return False


def build_face(root, face, cache, label=""):
    one = face_image(face)
    if one:
        p = one if os.path.isabs(one) else os.path.join(root, one)
        im = Image.open(p).convert("RGB")
        if (im.width, im.height) != (face["w"], face["h"]):
            RESIZED.append((label or os.path.basename(p),
                            (im.width, im.height), (face["w"], face["h"])))
            im = im.resize((face["w"], face["h"]), Image.LANCZOS)
        return im
    out = Image.new("RGB", (face["w"], face["h"]), face.get("recess_color") or "#000000")
    for lay in face["layers"]:
        out.paste(load_layer(root, lay, cache, label), (lay["x"], lay["y"]))
    return out


LEAF_ART = "Page - leaf.png"
PASTEDOWN_ART = "Page - pastedown.png"


def build_leaf(root, man):
    """The shared page, seen face-on.

    Prefers a drawn leaf if there is one. Otherwise it falls back to widening the
    binding's own fore-edge paper, which is a PLACEHOLDER and looks like one: that
    texture is a stack of page edges, so spread across a page face its striations
    read as ruled lines. Right paper, wrong direction. See
    `Book Surfaces\\Page leaf - prompt for the opening page.md`.

    The fallback mirrors rather than repeats, because a repeat puts a visible seam
    every 496 px and a mirror puts the seam on itself, and lifts the result: paper
    seen face-on takes more light than paper seen edge-on, and the unlifted crop
    reads as a grey card next to the cover.
    """
    drawn = os.path.join(root, LEAF_ART)
    if os.path.isfile(drawn):
        im = Image.open(drawn).convert("RGB")
        want = PAGE_W / float(PAGE_H)
        got = im.width / float(im.height)
        if abs(got - want) > 0.01:
            print("%s is %dx%d (%.3f), not the leaf's %.3f -- fitting it, which "
                  "will distort" % (LEAF_ART, im.width, im.height, got, want))
            im = im.resize((PAGE_W, PAGE_H), Image.LANCZOS)
        # Otherwise it is left ALONE at whatever size it came in. It only has to
        # be at least the serving height; scaled() never upscales, so a leaf cut
        # at 1:1 from its source stays at 1:1 all the way to the browser. Forcing
        # it up to PAGE_W x PAGE_H first only to shrink it again a step later
        # magnified the grain and cost the detail, for nothing.
        elif im.height < HEIGHT:
            print("%s is only %d px tall; it will be served at %d"
                  % (LEAF_ART, im.height, im.height))
        return im
    print("no %s -- falling back to the fore-edge paper, which is a placeholder"
          % LEAF_ART)
    p = os.path.join(root, man["paper_texture"])
    src = Image.open(p).convert("RGB")
    if src.height != PAGE_H:
        src = src.resize((max(1, round(src.width * PAGE_H / src.height)), PAGE_H),
                         Image.LANCZOS)
    tile = Image.new("RGB", (PAGE_W, PAGE_H))
    x, flip = 0, False
    while x < PAGE_W:
        part = src.transpose(Image.FLIP_LEFT_RIGHT) if flip else src
        tile.paste(part, (x, 0))
        x += src.width
        flip = not flip
    return Image.eval(tile, lambda v: min(255, int(v * 1.14 + 14)))


def scaled(im, height, quality, path):
    """Write im at `height` tall, keeping its proportions, never upscaling."""
    if im.height > height:
        w = max(1, round(im.width * height / im.height))
        im = im.resize((w, height), Image.LANCZOS)
    im.save(path, "WEBP", quality=quality, method=4)
    return im.size


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=None,
                    help="the assembly manifest; defaults to the configured one")
    ap.add_argument("--height", type=int, default=HEIGHT)
    ap.add_argument("--quality", type=int, default=QUALITY)
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--only", type=int, default=0)
    a = ap.parse_args(argv)
    _utf8()

    cfg, _ = config.load()
    man_path = a.manifest or cfg.get("surfaces_manifest") or ""
    man_path = os.path.expanduser(os.path.expandvars(str(man_path)))
    if not man_path or not os.path.isfile(man_path):
        sys.exit("No assembly manifest. Set \"surfaces_manifest\" in config.json, "
                 "or pass --manifest.\n  looked for: %s" % (man_path or "(nothing)"))

    root = os.path.dirname(os.path.abspath(man_path))
    man = json.load(open(man_path, encoding="utf-8"))
    books = man["books"][:a.only] if a.only else man["books"]

    out = os.path.join(cfg["_paths"]["state"], "surfaces")
    for k in KINDS + ("back", "page"):
        os.makedirs(os.path.join(out, k), exist_ok=True)

    leaf_p = os.path.join(out, "page", "leaf.webp")
    if a.rebuild or not os.path.exists(leaf_p):
        leaf_px = scaled(build_leaf(root, man), a.height, a.quality, leaf_p)
        say("leaf %dx%d, %s" % (leaf_px[0], leaf_px[1], human(os.path.getsize(leaf_p))))

    # The pastedown -- the inside of the front board -- is OPTIONAL and the shelf
    # knows it. Without one the left page is the leaf darkened, which reads as a
    # dimmed copy of the right page rather than as the different material it is.
    # With one, the shelf uses it. Built here rather than left to the page so that
    # a missing file is a build-time fact and not a broken image at 2am.
    paste_p = os.path.join(out, "page", "pastedown.webp")
    paste_art = os.path.join(root, PASTEDOWN_ART)
    have_paste = os.path.isfile(paste_art)
    if have_paste and (a.rebuild or not os.path.exists(paste_p)):
        px = scaled(Image.open(paste_art).convert("RGB"), a.height, a.quality, paste_p)
        say("pastedown %dx%d, %s" % (px[0], px[1], human(os.path.getsize(paste_p))))
    elif not have_paste:
        if os.path.exists(paste_p):
            os.remove(paste_p)      # the art went away; do not go on serving it
        say("no %s -- the inside board will be the leaf, darkened" % PASTEDOWN_ART)

    cache = {}
    index = {}
    backs = {}
    built = skipped = 0
    total = 0
    for n, b in enumerate(books, 1):
        bid = b["id"]
        rec = {"pages": b["house_edition"]["pages"],
               "spine_px": b["house_edition"]["spine_px"],
               "title": b["title"]}

        faces = tuple((k, b["faces"][MANIFEST_KEY[k]]) for k in KINDS)
        for kind, face in faces:
            p = os.path.join(out, kind, bid + ".webp")
            if not stale(p, root, sources_of(face), a.rebuild):
                with Image.open(p) as im:
                    rec[kind] = list(im.size)
                skipped += 1
            else:
                rec[kind] = list(scaled(build_face(root, face, cache,
                                                   "%s %s" % (b["title"][:40], kind)),
                                        a.height, a.quality, p))
                built += 1
            total += os.path.getsize(p)

        # Backs are shared -- 283 of them across 1,150 books -- so they are keyed by
        # the source file and built once. Building one per book would be four times
        # the bytes for the same pictures.
        bsrc = b["faces"]["back"]["image"]
        name = backs.get(bsrc)
        if name is None:
            name = backs[bsrc] = os.path.splitext(os.path.basename(bsrc))[0]
            p = os.path.join(out, "back", name + ".webp")
            if not stale(p, root, sources_of(b["faces"]["back"]), a.rebuild):
                skipped += 1
            else:
                scaled(build_face(root, b["faces"]["back"], cache,
                                  "%s back" % b["title"][:40]),
                       a.height, a.quality, p)
                built += 1
            total += os.path.getsize(p)
        rec["back"] = name

        index[bid] = rec
        if n % 100 == 0 or n == len(books):
            say("  %4d/%d  %s" % (n, len(books), human(total)), flush=True)
        # The paper texture and the board strips are reused by every book; the
        # per-image cache is what keeps this from reopening them 1,150 times.
        if len(cache) > 40:
            cache.clear()

    # --only is for looking at a handful, and it must not cost the other 1,148.
    # Written as a REPLACE it did: the index is what the shelf reads, so a two-book
    # trial run left a library of two books with 4,881 files on disk behind them.
    # Merge, and say so, rather than quietly shrinking the shelf.
    if a.only:
        try:
            with open(os.path.join(out, "surfaces.json"), encoding="utf-8") as fh:
                was = json.load(fh).get("books") or {}
        except (OSError, ValueError):
            was = {}
        if was:
            kept = {k: v for k, v in was.items() if k not in index}
            say("--only: keeping %d book(s) already in the index" % len(kept))
            index = dict(was, **index)

    # The cache token the shelf puts in every surface URL, and the whole reason the
    # server can answer `immutable`. It is the BUILD, not the format: a hand-bumped
    # constant is a constant somebody forgets, and I forgot it within the hour --
    # re-cut the page leaf from new art, reloaded, and got the old leaf back out of
    # a year-long cache. Exactly the cover_v mistake, one layer up. Deriving it from
    # the clock means a build always invalidates, which is the safe direction: the
    # worst case is re-fetching art that happens to be unchanged.
    rev = "%s.%d" % (REV, int(time.time()))

    meta = {
        "rev": rev,
        "height": a.height,
        "built_from": man_path,
        "pastedown": bool(have_paste),
        "spec_sha256": man.get("spec_sha256"),
        "board_px_at_1536": man.get("board_width_px_at_1536"),
        "books": index,
    }
    tmp = os.path.join(out, "surfaces.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    os.replace(tmp, os.path.join(out, "surfaces.json"))

    say("\n%d built, %d already there, %d books, %s on disk"
          % (built, skipped, len(index), human(total)))
    say("surfaces in %s" % out)
    if RESIZED:
        say("")
        say("%d faces did not arrive at the size the manifest declares and were "
            "RESIZED to fit. The build is complete and this is not an error, but "
            "squashed art looks like art:" % len(RESIZED))
        for what, got, want in RESIZED[:12]:
            say("   %-52s %dx%d -> %dx%d" % (what, got[0], got[1], want[0], want[1]))
        if len(RESIZED) > 12:
            say("   ... and %d more" % (len(RESIZED) - 12))


if __name__ == "__main__":
    main()
