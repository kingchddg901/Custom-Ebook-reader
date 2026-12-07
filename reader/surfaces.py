"""The physical surfaces of a book: front, spine, fore-edge, head, tail, back.

Read-only, like covers.py. The pictures are built offline by
tools/build_surfaces.py out of an assembly manifest that lives outside this
repository; nothing here composites, resizes or writes. If the builder has not
been run there are simply no surfaces, and the shelf falls back to flat covers.

WHY THE INDEX IS CACHED BY MTIME. 1,150 books is a 200 KB JSON, read once per
process and re-read only when the file underneath it changes. Rebuilding
surfaces while the server is up therefore takes effect on the next request
instead of needing a restart -- the thing that went wrong with cover_v, where a
warm browser kept a week-old picture because nothing told it the art had moved.
"""
import json
import os
import threading

_lock = threading.Lock()
# Keyed by (path, mtime), not mtime alone. The state folder is a config value, so
# two of them can exist in one process -- the test suite runs the server over a
# temporary library beside the real one -- and a cache that remembered only the
# time would hand one library's index to the other.
_cache = {"key": None, "data": None}

# Every kind that can be served. `front` joined this set when the phone build made
# a book have to describe its own cover: the desktop reads a front from
# /api/cover/<id>, which has an override folder behind it, and the phone has
# neither. tools/build_surfaces.py:KINDS is the same set without `back`, which is
# shared and so is not built per book.
KINDS = ("front", "spine", "edge", "head", "tail", "back")
# Faces that are one shared picture rather than one per book, and so are named
# rather than keyed by a book id. Listed explicitly: the name check below is a
# whitelist, and a kind whose names are words needs its words known.
SHARED = {"page": ("leaf", "pastedown")}


def root(cfg):
    return os.path.join(cfg["_paths"]["state"], "surfaces")


def index_path(cfg):
    return os.path.join(root(cfg), "surfaces.json")


def load(cfg):
    """The surfaces index, or None when none has been built."""
    p = index_path(cfg)
    try:
        key = (p, os.path.getmtime(p), os.path.getsize(p))
    except OSError:
        with _lock:
            _cache["key"], _cache["data"] = None, None
        return None
    with _lock:
        if _cache["key"] == key and _cache["data"] is not None:
            return _cache["data"]
    try:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    with _lock:
        _cache["key"], _cache["data"] = key, data
    return data


def face_path(cfg, kind, name):
    """The file for one face, or None. `name` is a book id, a back's name, or
    one of the named shared faces."""
    if kind in SHARED:
        if name not in SHARED[kind]:
            return None
    elif kind not in KINDS:
        return None
    # A book id is hex and a back's name is hex; anything else is not ours to
    # serve. This is a whitelist rather than a traversal check because these
    # names are never user-supplied and never need to be anything else.
    elif not name or len(name) > 64 or not all(c in "0123456789abcdef" for c in name):
        return None
    p = os.path.join(root(cfg), kind, name + ".webp")
    return p if os.path.isfile(p) else None


def summary(cfg, books):
    """What the shelf needs to draw the library as objects.

    Only books the shelf actually holds are included, so a manifest built before
    a book was removed does not put a spine on the shelf for a book that is gone.
    """
    idx = load(cfg)
    if not idx:
        return {"have": False, "rev": None, "height": None, "books": {}}
    have = idx.get("books") or {}
    out = {}
    for b in books:
        rec = have.get(b["id"])
        if rec:
            out[b["id"]] = rec
    return {
        "have": True,
        "rev": idx.get("rev"),
        "height": idx.get("height"),
        "board_px_at_1536": idx.get("board_px_at_1536"),
        # Whether a real pastedown was built. The shelf asks because the fallback
        # -- the page leaf, darkened -- is not a thing it can detect by fetching.
        "pastedown": bool(idx.get("pastedown")),
        "counts": {"in_library": len(books), "with_surfaces": len(out),
                   "in_index": len(have)},
        "books": out,
    }
