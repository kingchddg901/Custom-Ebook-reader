"""The house binding: ten settings, and every other number derived from them.

  python tools/house_spec.py                      show the defaults and what they imply
  python tools/house_spec.py --spec mine.json     the same for your own settings
  python tools/house_spec.py --words 95000        what one book of that length becomes
  python tools/house_spec.py --template > mine.json    a spec to edit

WHY THIS FILE EXISTS. The first library bound this way had its geometry spread
across two scripts as module constants: a trim width here, a paper caliper
there, a board overhang in a third place. That works exactly once. Every number
a binding needs falls out of ten settings, and writing them down as settings
rather than as constants is the difference between a house style and one
person's shelf.

The arithmetic was not invented here -- it was recovered from a 1,150-book
library already bound to it, and every formula below reproduces that library's
own manifest exactly: 1,150 of 1,150 on spine width, and the only page-block
dimensions occurring anywhere in it. MAKING-BINDINGS.md has the derivation.

WHAT IS NOT IN HERE. Art. This computes how big a face must be, not what is on
it. It needs no image library and no library of books, which is why it can be
tested on arithmetic alone.

THICKNESS COMES FROM THE TEXT, NOT A CATALOGUE. `words_per_page` turns a word
count into a page count, and the word count is measured out of the book itself.
Real hardback page counts were tried first and abandoned: on one series by one
publisher in one typesetting, a catalogue gave characters-per-page spanning
1,525 to 3,771, with 42% of pairs inverted -- the longer book reporting fewer
pages. One honest setting beats a lookup that is wrong two times in five, and a
shelf shows the difference.
"""
import argparse
import json
import os
import sys

# The ten settings, with the values the first library was bound to. Each one is a
# real quantity you could measure on a physical book, which is the test of
# whether a setting belongs here: `trim_mm` is the width of a board, `leaf_mm` is
# the thickness of a sheet. Nothing here is a fudge factor.
DEFAULTS = {
    # Text to pages.
    "words_per_page": 333.0,   # a standard hardback setting
    "min_pages": 32,           # below this a novel is a pamphlet; keeps a spine drawable

    # Pages to millimetres.
    "leaf_mm": 0.095,          # one sheet of ordinary book paper, two pages to a leaf
    "case_mm": 5.5,            # two boards and the hinge

    # Millimetres to pixels. These two together are the only link between the
    # physical and the authored sizes, and everything else scales with them.
    "trim_mm": 155.0,          # the width of the front board
    "trim_px": 1024,           # the width covers are authored at

    # The authored canvas.
    "page_height_px": 1536,    # the height every face is authored at

    # The case. These are two DIFFERENT measurements and conflating them is easy:
    # the square is how far the board sticks out past the paper, and the board is
    # how thick the board itself is. One sets where the page block sits, the other
    # sets how wide a board reads edge-on on the fore-edge.
    "square_mm": 3.0,          # the board's overhang past the paper, three sides
    "board_mm": 2.5,           # the thickness of the board itself
    "board_px": 14,            # what the board is actually drawn at; see below

    # Art direction, not geometry: how much of the cover's own edge is sampled
    # to pick the binding's colours.
    "edge_fraction": 0.07,
}

# `board_px` is the one setting that is a JUDGEMENT rather than a measurement.
# board_mm x px_per_mm gives 17 px, and 14 px was chosen by eye, because a board
# is judged at shelf size and not in a table. It stays a setting precisely so
# that it is declared rather than hidden -- and `board_px_if_derived` below always
# reports what the arithmetic would have said, so the gap is visible instead of
# forgotten. It is the one value here you should expect to argue with.
#
# The first version of this module derived it from `square_mm` instead, which is
# a different quantity, and so reported 20 px where the record says 17. Two
# measurements that happen to be close are the easiest kind to conflate.
DERIVED_BOARD_PX = "board_mm * px_per_mm"

# Every setting must be a positive number. The pixel ones must be whole: half a
# pixel of board is not a thing you can cut.
WHOLE = ("trim_px", "page_height_px", "min_pages", "board_px")


class SpecError(ValueError):
    """A spec that cannot describe a book. Raised with what is wrong and why."""


def validate(s):
    """Refuse a spec that cannot work, naming the setting rather than failing later.

    Every check here stands for a way the first version could be got wrong by
    someone editing a JSON file, which is the whole audience for this.
    """
    unknown = sorted(set(s) - set(DEFAULTS))
    if unknown:
        raise SpecError("not settings of this spec: %s (known: %s)"
                        % (", ".join(unknown), ", ".join(sorted(DEFAULTS))))
    for k in sorted(DEFAULTS):
        if k not in s:
            raise SpecError("missing setting: %s" % k)
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise SpecError("%s must be a number, got %r" % (k, v))
        if v <= 0:
            raise SpecError("%s must be greater than zero, got %r" % (k, v))
        if k in WHOLE and float(v) != int(v):
            raise SpecError("%s must be a whole number of pixels, got %r" % (k, v))
    if s["edge_fraction"] >= 1:
        raise SpecError("edge_fraction is a fraction of the cover's width, so it "
                        "must be below 1; got %r" % s["edge_fraction"])
    # The square is taken off the trim twice over on the height and once on the
    # width. A square wider than the board leaves no page block to draw.
    if page_block_w(s) <= 0 or page_block_h(s) <= 0:
        raise SpecError("square_mm of %r leaves no page block at trim_mm %r: the "
                        "boards would overhang the paper entirely"
                        % (s["square_mm"], s["trim_mm"]))
    if s["board_px"] * 2 >= s["trim_px"]:
        raise SpecError("board_px of %r is half the trim width or more, which is a "
                        "plank rather than a board" % s["board_px"])
    return s


def load(path=None, **over):
    """A spec from JSON, from keyword overrides, or the defaults. Always validated."""
    s = dict(DEFAULTS)
    if path:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        if not isinstance(got, dict):
            raise SpecError("%s does not hold a JSON object" % path)
        s.update(got)
    s.update({k: v for k, v in over.items() if v is not None})
    return validate(s)


# ---- the derivations -------------------------------------------------------
#
# Each one is a function of the spec alone, so there is no order to get wrong and
# nothing cached. They are small on purpose: a formula you can read is a formula
# somebody else can check against their own books.

def px_per_mm(s):
    """The only bridge between millimetres and pixels."""
    return s["trim_px"] / float(s["trim_mm"])


def trim_height_mm(s):
    """What the authored height means in millimetres. A CONSEQUENCE of the two
    settings above, not a setting -- 1024 px declared to be 155 mm wide makes a
    1536 px face 232.5 mm tall, and that is where that number comes from."""
    return s["page_height_px"] / px_per_mm(s)


def pages(s, words):
    """A word count becomes a page count. The floor is what keeps a short book
    from having a spine too thin to letter."""
    return max(int(s["min_pages"]), int(round((words or 0) / float(s["words_per_page"]))))


def leaves(s, n_pages):
    """Two pages to a leaf, and a half leaf does not exist."""
    return int(n_pages) // 2


def text_block_mm(s, n_pages):
    """The paper alone, with no case."""
    return round(leaves(s, n_pages) * float(s["leaf_mm"]), 2)


def spine_mm(s, n_pages):
    """The paper plus the case. Rounded to the hundredth of a millimetre because
    that is the precision the first library's manifest recorded, and matching it
    is how the arithmetic was checked."""
    return round((int(n_pages) / 2.0) * float(s["leaf_mm"]) + float(s["case_mm"]), 2)


def spine_px(s, n_pages):
    """The width of the spine face, and the only face width that varies."""
    return int(round(spine_mm(s, n_pages) * px_per_mm(s)))


def square_px(s):
    """The board's overhang, in pixels."""
    return s["square_mm"] * px_per_mm(s)


def board_px_if_derived(s):
    """What board_px would be if it were measured rather than judged. Reported
    beside the setting so a deliberate override stays visible as one."""
    return int(round(s["board_mm"] * px_per_mm(s)))


def page_block_h(s):
    """The paper is shorter than the boards by a square at head AND tail."""
    return int(round(s["page_height_px"] - 2 * square_px(s)))


def page_block_w(s):
    """Seen from above, the paper is narrower than the board by one square -- the
    fore-edge one. The spine side has no square: that is where the hinge is."""
    return int(round(s["trim_px"] - square_px(s)))


def faces(s, words):
    """Every face's size for a book of this length, as (w, h) pairs.

    This is the whole output anyone needs: hand these sizes to whoever makes the
    art. `block` is the page thickness in pixels and is the only quantity that
    moves from book to book.
    """
    n = pages(s, words)
    block = spine_px(s, n)
    board = int(s["board_px"])
    return {
        "front": (int(s["trim_px"]), int(s["page_height_px"])),
        "back": (int(s["trim_px"]), int(s["page_height_px"])),
        "spine": (block, int(s["page_height_px"])),
        "fore_edge": (board + block + board, int(s["page_height_px"])),
        "head": (page_block_w(s), block),
        "tail": (page_block_w(s), block),
    }


def house_edition(s, words):
    """The per-book record a spec carries, matching the manifest's own shape."""
    n = pages(s, words)
    return {
        "basis": "words",
        "words": int(words or 0),
        "pages": n,
        "leaves": leaves(s, n),
        "text_block_mm": text_block_mm(s, n),
        "spine_mm": spine_mm(s, n),
        "spine_px": spine_px(s, n),
        "height_px": int(s["page_height_px"]),
    }


def constants(s):
    """What a spec implies, for recording beside the art it produced. A manifest
    that does not say what it was built from cannot be checked later."""
    return {
        "px_per_mm": round(px_per_mm(s), 4),
        "trim_height_mm": round(trim_height_mm(s), 2),
        "page_block_w": page_block_w(s),
        "page_block_h": page_block_h(s),
        "square_px": round(square_px(s), 2),
        "board_px_at_%d" % int(s["page_height_px"]): int(s["board_px"]),
        "board_px_if_derived": board_px_if_derived(s),
    }


# ---- showing it ------------------------------------------------------------

SAMPLE_WORDS = (30000, 60000, 100000, 150000, 250000, 450000)


def report(s, words=None):
    out = []
    out.append("settings")
    for k in sorted(DEFAULTS):
        mark = "" if s[k] == DEFAULTS[k] else "   <- changed"
        out.append("   %-16s %s%s" % (k, s[k], mark))
    out.append("")
    out.append("derived")
    for k, v in constants(s).items():
        out.append("   %-20s %s" % (k, v))
    if board_px_if_derived(s) != int(s["board_px"]):
        out.append("   (board_px is set to %d by eye; board_mm would give %d)"
                   % (int(s["board_px"]), board_px_if_derived(s)))
    out.append("")
    out.append("a book of each length")
    out.append("   %9s %6s %8s %8s  %s"
               % ("words", "pages", "spine mm", "spine px", "fore-edge"))
    for w in ([int(words)] if words else SAMPLE_WORDS):
        f = faces(s, w)
        out.append("   %9s %6d %8.2f %8d  %d x %d"
                   % ("{:,}".format(w), pages(s, w), spine_mm(s, pages(s, w)),
                      spine_px(s, pages(s, w)), f["fore_edge"][0], f["fore_edge"][1]))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--spec", help="a JSON file of settings; anything it omits "
                                   "keeps its default")
    ap.add_argument("--words", type=int, help="one book of this length, instead "
                                              "of the sample range")
    ap.add_argument("--template", action="store_true",
                    help="print a spec holding every default, to edit")
    for k in sorted(DEFAULTS):
        ap.add_argument("--" + k.replace("_", "-"), type=float, default=None,
                        help="override %s (default %s)" % (k, DEFAULTS[k]))
    a = ap.parse_args(argv)

    if a.template:
        print(json.dumps(DEFAULTS, indent=2, sort_keys=True))
        return 0

    over = {k: getattr(a, k) for k in DEFAULTS}
    for k in WHOLE:
        if over.get(k) is not None:
            over[k] = int(over[k])
    try:
        s = load(a.spec, **over)
    except (SpecError, OSError, ValueError) as ex:
        sys.exit("%s: %s" % (type(ex).__name__, ex))
    print(report(s, a.words))
    return 0


if __name__ == "__main__":
    sys.exit(main())
