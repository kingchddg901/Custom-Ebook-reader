"""Candidate covers awaiting your judgement.

A fetched cover is a CANDIDATE, never a cover. It is matched by title and author against
a public catalogue, and this library has 26 Jedi Apprentice books whose titles differ by
two words. So nothing is installed until it is accepted by eye.

  covers-candidates\\   fetched, unjudged
  covers\\              accepted - the override the shelf actually uses
  covers-rejected\\     refused, kept rather than deleted so a rerun does not re-offer
                        the same wrong picture
"""
import json
import os
import shutil

MANIFEST = "candidates.json"


def dirs(cfg):
    s = cfg["_paths"]["state"]
    d = {
        "candidates": os.path.join(s, "covers-candidates"),
        "accepted": cfg["_paths"]["covers"],
        "rejected": os.path.join(s, "covers-rejected"),
    }
    for p in d.values():
        os.makedirs(p, exist_ok=True)
    return d


def load(cfg):
    """-> [row, ...] with a live 'status' of pending/accepted/rejected/gone."""
    d = dirs(cfg)
    p = os.path.join(d["candidates"], MANIFEST)
    if not os.path.isfile(p):
        return []
    with open(p, encoding="utf-8") as fh:
        rows = json.load(fh)
    out = []
    for r in rows:
        if not r.get("found"):
            continue
        bid = r["id"]
        r = dict(r)
        if _find(d["accepted"], bid):
            r["status"] = "accepted"
        elif _find(d["rejected"], bid):
            r["status"] = "rejected"
        elif _find(d["candidates"], bid):
            r["status"] = "pending"
        else:
            r["status"] = "gone"
        out.append(r)
    return out


def _find(folder, book_id):
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        p = os.path.join(folder, book_id + ext)
        if os.path.isfile(p):
            return p
    return None


def candidate_file(cfg, book_id):
    d = dirs(cfg)
    return _find(d["candidates"], book_id) or _find(d["rejected"], book_id)


MAX_UPLOAD = 12 * 1024 * 1024


def install_upload(cfg, book_id, blob):
    """Save a cover you supplied yourself. -> (ok, info-or-reason).

    Only hard-rejects things that cannot be a cover: not an image, or absurdly large.
    Size and shape are reported back rather than enforced -- if you picked it on purpose,
    a 260px cover of the right edition beats a drawn tile, and that is your call.
    """
    from . import imgsize
    if not blob:
        return False, "nothing arrived"
    if len(blob) > MAX_UPLOAD:
        return False, f"too big ({len(blob) // 1048576} MB; the limit is 12 MB)"
    w, h, fmt = imgsize.dims(blob)
    if fmt not in ("jpeg", "png", "webp", "gif"):
        return False, "that is not an image file"
    d = dirs(cfg)
    for folder in (d["accepted"], d["candidates"], d["rejected"]):
        old = _find(folder, book_id)
        if old:
            os.remove(old)
    ext = {"jpeg": "jpg"}.get(fmt, fmt)
    dest = os.path.join(d["accepted"], f"{book_id}.{ext}")
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)
    note = ""
    if h and not (0.45 <= w / h <= 0.95):
        note = "that is not shaped like a cover, but it is installed"
    elif w < 300:
        note = f"only {w}px wide, so it will look soft"
    return True, {"w": w, "h": h, "fmt": fmt, "bytes": len(blob), "note": note}


def remove_cover(cfg, book_id):
    """Drop a cover you installed, falling back to whatever the book itself has."""
    d = dirs(cfg)
    p = _find(d["accepted"], book_id)
    if not p:
        return False
    os.remove(p)
    return True


def decide(cfg, book_id, accept):
    """Move a candidate into accepted or rejected. Returns the new status.

    A move, not a copy: a file is in exactly one place, so the status on disk and the
    status in the interface cannot drift apart.
    """
    d = dirs(cfg)
    src = _find(d["candidates"], book_id) or _find(d["rejected"], book_id) \
        or _find(d["accepted"], book_id)
    if not src:
        return "gone"
    dest_dir = d["accepted"] if accept else d["rejected"]
    # Clear any previous decision so the two folders never both hold this book.
    for folder in (d["accepted"], d["rejected"], d["candidates"]):
        if folder == dest_dir:
            continue
        old = _find(folder, book_id)
        if old and os.path.abspath(old) != os.path.abspath(src):
            os.remove(old)
    dest = os.path.join(dest_dir, os.path.basename(src))
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.move(src, dest)
    return "accepted" if accept else "rejected"
