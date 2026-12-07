"""Which books try to set the geometry the pager depends on?

The pager scrolls by one column pitch per page, so anything a book's own stylesheet does
to the body's padding, margin, width or column properties can move the real pitch away
from the step. One Calibre book did exactly that and drifted 75px a page.

The reader now forces those declarations with !important, so this does not report bugs.
It reports the SIZE OF THE CLASS the fix has to cover, and it is the cheap axis: every
book, in seconds, from the stylesheets themselves. Loading each one in a browser would
be direct evidence about twenty books; this is indirect evidence about all of them.

Read-only. Never writes to the library.

    python tools/audit_body_geometry.py [--verbose]
"""
import os
import re
import sys
import zipfile
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reader import config  # noqa: E402

# The properties that can move the column pitch, plus the ones that change how text
# fills a column. font-size and line-height are listed because they alter how much
# lands on a page, which is not a defect but is worth seeing.
GEOMETRY = ("padding", "padding-left", "padding-right", "padding-top", "padding-bottom",
            "margin", "margin-left", "margin-right",
            "width", "max-width", "min-width",
            "column-width", "column-gap", "column-count", "columns", "column-fill",
            "white-space", "overflow", "float", "position", "transform", "zoom")

RULE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)
BODY_CLASS = re.compile(rb"<body[^>]*class\s*=\s*[\"']([^\"']+)[\"']", re.I)


def body_classes(z, names):
    """Classes the book actually puts on <body>, which is what makes a .foo rule bite."""
    out = set()
    docs = [n for n in names if n.lower().endswith((".html", ".xhtml", ".htm"))]
    for n in docs[:4]:
        try:
            m = BODY_CLASS.search(z.read(n))
        except Exception:
            continue
        if m:
            out.update(m.group(1).decode("utf-8", "replace").split())
    return out


def declarations_hitting_body(css, classes):
    """Geometry declarations from rules that reach <body>."""
    hits = []
    for sel, body in RULE.findall(css):
        sel = sel.strip()
        if sel.startswith("@"):
            continue
        reaches = False
        for part in sel.split(","):
            p = part.strip()
            if p == "body" or p == "html" or p == "*":
                reaches = True
            elif p.startswith(".") and p[1:].split(":")[0] in classes:
                reaches = True
            elif p.startswith("body"):
                reaches = True
            if reaches:
                break
        if not reaches:
            continue
        for decl in body.split(";"):
            if ":" not in decl:
                continue
            prop = decl.split(":", 1)[0].strip().lower()
            if prop in GEOMETRY:
                hits.append((prop, sel, decl.strip()))
    return hits


def main(argv):
    verbose = "--verbose" in argv
    lib = config.DEFAULTS["library"]
    books = []
    for root, _dirs, files in os.walk(lib):
        for f in files:
            if f.lower().endswith(".epub"):
                books.append(os.path.join(root, f))
    books.sort()

    prop_books = Counter()        # property -> how many books declare it at body
    affected = []                 # books with at least one geometry declaration
    unreadable = []
    shapes = Counter()            # the distinct (sorted property set) seen

    for path in books:
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                css = []
                for n in names:
                    if n.lower().endswith(".css"):
                        try:
                            css.append(z.read(n).decode("utf-8", "replace"))
                        except Exception:
                            pass
                if not css:
                    continue
                classes = body_classes(z, names)
                hits = declarations_hitting_body("\n".join(css), classes)
        except Exception as ex:
            unreadable.append((os.path.basename(path), str(ex)[:60]))
            continue
        if not hits:
            continue
        props = sorted({p for p, _s, _d in hits})
        for p in props:
            prop_books[p] += 1
        shapes[", ".join(props)] += 1
        affected.append((os.path.relpath(path, lib), props, hits))

    print("library            : %s" % lib)
    print("epubs scanned      : %d" % len(books))
    print("unreadable         : %d" % len(unreadable))
    print("books declaring body geometry in their own CSS: %d (%.1f%%)"
          % (len(affected), 100.0 * len(affected) / max(1, len(books))))
    print()
    print("%-16s %s" % ("property", "books"))
    print("-" * 30)
    for prop, n in prop_books.most_common():
        print("%-16s %d" % (prop, n))
    print()
    print("distinct shapes (property sets), most common first:")
    for shape, n in shapes.most_common(12):
        print("  %4d  %s" % (n, shape))
    if verbose:
        print()
        for rel, props, hits in affected[:40]:
            print("--", rel)
            for p, sel, decl in hits[:6]:
                print("     %-14s %s { %s }" % (p, sel[:40], decl[:50]))
    if unreadable:
        print()
        print("unreadable:")
        for name, why in unreadable[:10]:
            print("  ", name, "-", why)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
