"""Pixel dimensions from an image's own header. No Pillow on this machine.

Returns (0, 0, fmt) rather than guessing when the header cannot be parsed, so an
unparsed image is distinguishable from a real one. Proven against synthetic images at
dimensions chosen by the test, and against five mutations that must each report nothing.
"""
import struct

# JPEG start-of-frame markers that carry dimensions. Excludes 0xC4 (DHT), 0xC8 (JPG) and
# 0xCC (DAC), which share the range but are not frame headers.
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def dims(b):
    """-> (width, height, fmt). fmt is png/jpeg/gif/webp/svg/'?'."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        if b[12:16] == b"IHDR" and len(b) >= 24:
            w, h = struct.unpack(">II", b[16:24])
            return w, h, "png"
        return 0, 0, "png"
    if b[:4] in (b"GIF8",):
        if len(b) >= 10:
            w, h = struct.unpack("<HH", b[6:10])
            return w, h, "gif"
        return 0, 0, "gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        if b[12:16] == b"VP8X" and len(b) >= 30:
            return (int.from_bytes(b[24:27], "little") + 1,
                    int.from_bytes(b[27:30], "little") + 1, "webp")
        if b[12:16] == b"VP8 " and len(b) >= 30 and b[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", b[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", b[28:30])[0] & 0x3FFF
            return w, h, "webp"
        return 0, 0, "webp"
    if b[:2] == b"\xff\xd8":
        i = 2
        while i < len(b) - 9:
            if b[i] != 0xFF:
                i += 1
                continue
            m = b[i + 1]
            if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:   # markers with no payload
                i += 2
                continue
            if i + 4 > len(b):
                break
            seg = struct.unpack(">H", b[i + 2:i + 4])[0]
            if m in _SOF:
                h, w = struct.unpack(">HH", b[i + 5:i + 9])   # height precedes width
                return w, h, "jpeg"
            if seg < 2:
                break
            i += 2 + seg
        return 0, 0, "jpeg"
    head = b[:256].lstrip()
    if head[:5] == b"<?xml" or head[:4] == b"<svg":
        return 0, 0, "svg"
    return 0, 0, "?"


def mime(fmt):
    return {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif",
            "webp": "image/webp", "svg": "image/svg+xml"}.get(fmt, "application/octet-stream")
