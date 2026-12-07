"""Every user-facing string the server produces. One locale, no framework.

The seam, not the machinery: literals scattered through the code cannot be translated
later without re-reading every file, and keeping them here costs nothing now.

British spelling.
"""
APP_NAME = "Book reader"

STARTING = "starting up"
SCANNING = "reading the library"
READY_LOCAL = "Ready. Open {url} in a browser."
READY_LAN = ("Ready on the network. This machine: {url}\n"
             "  Other devices on your wifi: {lan_url}\n"
             "  Windows may ask to allow this through the firewall - allow it on "
             "PRIVATE networks only.")
LAN_NO_PASSCODE = ("! LAN mode is on but no passcode is set, so anything on your wifi "
                   "can read your library. Set \"passcode\" in {config}.")
LIBRARY_MISSING = "! Library folder not found: {path}\n  Fix \"library\" in {config}."
NOTHING_FOUND = "! No epubs found under {path}."
BACKED_UP = "database backed up to {path}"
STOPPING = "stopped"

NOT_FOUND = "Not found"
BAD_REQUEST = "Bad request"
FORBIDDEN = "Not allowed"
NO_COVER = "That book has no cover image; the shelf draws a tile instead."
UNKNOWN_BOOK = "No such book."

# Shelf vocabulary the server sends alongside data, so the two agree on wording.
COVER_TILE_REASON = {
    "no cover in the book": "no cover art in the file",
    "override file": "your own cover",
}
