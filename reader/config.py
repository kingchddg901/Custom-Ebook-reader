"""Configuration, and the one place that knows where anything lives.

Reading state lives outside the code tree on purpose: positions and bookmarks are the only
irreplaceable data here. Books can be re-converted from the PDFs; 706 bookmarks cannot be
re-derived from anything, so nothing done to this repository can reach them.
"""
import json
import os
import secrets

APP = "BookReader"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
WEB_DIR = os.path.join(ROOT, "web")
FONTS_DIR = os.path.join(ROOT, "fonts")
GENRES_CSV = os.path.join(DATA_DIR, "genres.csv")

DEFAULTS = {
    # Built from the home directory rather than written out, so the default is
    # a real folder on whatever machine this runs on instead of a path that can
    # only exist on one. It resolves to the same place it always did here, and
    # config.json still overrides it -- that is the thing to edit.
    "library": os.path.join(os.path.expanduser("~"), "Downloads", "Library"),
    "port": 8787,
    # False: bind 127.0.0.1, invisible to the network. True: bind 0.0.0.0 for the phone,
    # which is when "passcode" starts mattering.
    "lan": False,
    "passcode": "",
    # Say openly that the library is unprotected on the wifi. Needed because an
    # empty "passcode" above does NOT mean "no gate" -- on a LAN start it means
    # "mint one", so emptying that field is undone by the next start. This is the
    # off switch. Declared here so it is visible in config.json rather than being
    # a key you have to already know about; see auth.should_mint.
    "no_passcode": False,
    # Challenge loopback too. Off by default: you are at the keyboard, and
    # locking yourself out of your own desktop helps nobody. On for testing.
    "lock_local": False,
    # Minimum width for an embedded cover to be used as-is; below it, the shelf draws a
    # tile rather than stretching a thumbnail into a blurry mess.
    #
    # 300, not the 400 first guessed. Measured: the shelf draws tiles 150px wide (104 on
    # a phone), so 300 is already past 2x density, and 60 of the 128 books this rejected
    # had covers of 300-399px that no source can beat -- Open Library's largest size tops
    # out near 330x500. A 400 bar threw away 60 correct publisher covers to replace them
    # with nothing better.
    "min_cover_width": 300,
    # Folders the intake page may list epubs from, so a book already on this machine
    # can be picked instead of uploaded. A short, named list and not the whole disk:
    # that route is a read of your filesystem over HTTP, and the honest shape of it is
    # a few places you chose. ~ and %VARS% are expanded, and an entry that does not
    # exist is simply not offered. Uploading does not go through here at all.
    "intake_roots": [r"~\Downloads"],
    # The assembly manifest the physical bindings are built from: spines, backs,
    # board strips, page edges. Read ONLY by tools/build_surfaces.py, offline and
    # once -- the server never opens it, and never needs the folder to exist. The
    # pictures the shelf draws live under %LOCALAPPDATA%\BookReader\surfaces, so
    # the reader keeps working if this folder is moved or reorganised. Empty means
    # no bindings, and the shelf says so rather than failing.
    # Empty by default: there is no sensible guess at where somebody else's art
    # lives, and a default naming one particular machine's folders is worse than
    # none -- it reads as an instruction. Point it at your own manifest, or leave
    # it alone and the shelf draws flat covers. See MAKING-BINDINGS.md.
    "surfaces_manifest": "",
}


def state_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP)


def paths():
    s = state_dir()
    return {
        "state": s,
        "db": os.path.join(s, "reader.db"),
        "covers": os.path.join(s, "covers"),
        "cache": os.path.join(s, "cache"),
        "backups": os.path.join(s, "backups"),
        "config": os.path.join(s, "config.json"),
    }


def load():
    """Read config.json, creating it with defaults on first run. Returns (cfg, created)."""
    p = paths()
    for d in ("state", "covers", "cache", "backups"):
        os.makedirs(p[d], exist_ok=True)
    created = False
    if os.path.isfile(p["config"]):
        with open(p["config"], encoding="utf-8") as fh:
            cfg = json.load(fh)
    else:
        cfg, created = {}, True
    changed = created
    for k, v in DEFAULTS.items():
        if k not in cfg:
            cfg[k], changed = v, True
    if not cfg.get("secret"):
        # Signs the session cookie. Generated here so it never enters the repository.
        cfg["secret"], changed = secrets.token_hex(32), True
    if changed:
        tmp = p["config"] + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
        os.replace(tmp, p["config"])
    cfg["_paths"] = p
    return cfg, created


def save(cfg):
    """Persist the config. The only module allowed to write one, so that the rule
    'the server never writes outside the state folder' stays checkable."""
    keep = {k: v for k, v in cfg.items() if not k.startswith("_")}
    path = cfg["_paths"]["config"]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(keep, fh, indent=2)
    os.replace(tmp, path)
    return path


def bind_host(cfg):
    return "0.0.0.0" if cfg.get("lan") else "127.0.0.1"
