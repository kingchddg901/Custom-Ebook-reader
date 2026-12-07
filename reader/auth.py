"""Who may read the library once it is on the network.

On loopback there is nothing to protect: you are sitting at the machine. The moment the
server binds 0.0.0.0 so a phone can reach it, everything on the wifi can reach it too,
and a shared passcode is the least that is honest.

What this is and is not:

  * The passcode is exchanged ONCE for a cookie signed with a secret generated at first
    run and kept out of the repository. The cookie cannot be forged without that secret
    and it carries its own expiry, so a stolen one does not last for ever.
  * Attempts are rate-limited per address. A four-digit passcode with no limit falls in
    seconds to anything on your network; with one it does not.
  * It is HTTP, not HTTPS. A self-signed certificate on Android is a warning screen you
    would learn to click through, which is worse than no certificate. So the passcode
    crosses your own wifi in clear text. This keeps out a guest's phone. It does not keep
    out someone running a packet capture on your network -- if that ever matters, the
    answer is Tailscale, not a certificate here.
"""
import hashlib
import hmac
import ipaddress
import threading
import time

COOKIE = "rauth"
LIFETIME = 60 * 60 * 24 * 90        # 90 days
# Deliberately strict: a handful of tries a minute is plenty for typing a passcode and
# far too few for guessing one.
MAX_TRIES = 6
WINDOW = 60.0
LOCKOUT = 300.0

_lock = threading.Lock()
_tries = {}          # addr -> [timestamps]
_locked = {}         # addr -> until


def is_local(addr):
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def required(cfg, addr):
    """Loopback never needs a passcode; you are at the keyboard."""
    if not cfg.get("lan"):
        return False
    if is_local(addr) and not cfg.get("lock_local"):
        return False
    return bool(cfg.get("passcode"))


def should_mint(cfg):
    """Should a LAN start generate a passcode and write it into the config?

    An empty passcode on the wifi means "mint one", NOT "no gate": going onto the
    network unprotected ought to be a deliberate act rather than an oversight. The
    consequence is the part worth knowing -- clearing `passcode` is not an off
    switch, because the next start fills it back in. It measures as a success
    until you restart. `no_passcode` is the off switch.

    The flag chooses between minting and going open. It never overrules a passcode
    that is actually set; required() still gates on that.

    Deliberately apart from required(): that one answers a question about a single
    request, this one a question asked once at start-up, and splitting them is what
    lets the start-up decision be tested without standing a server up.
    """
    if not cfg.get("lan"):
        return False
    if cfg.get("passcode"):
        return False
    return not cfg.get("no_passcode")


def _sign(secret, device, expires):
    msg = f"{device}:{expires}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def issue(cfg, device):
    expires = int(time.time()) + LIFETIME
    return f"{device}.{expires}.{_sign(cfg['secret'], device, expires)}"


def valid(cfg, token, device):
    """Constant-time check of a token against this device."""
    if not token or token.count(".") != 2:
        return False
    dev, exp, sig = token.split(".")
    if dev != device:
        return False
    try:
        if int(exp) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sig, _sign(cfg["secret"], dev, exp))


def check_passcode(cfg, given):
    stored = str(cfg.get("passcode") or "")
    if not stored:
        return False
    return hmac.compare_digest(str(given or "").strip(), stored)


def throttle(addr):
    """-> (allowed, seconds_to_wait)."""
    now = time.time()
    with _lock:
        until = _locked.get(addr, 0)
        if until > now:
            return False, int(until - now) + 1
        hits = [t for t in _tries.get(addr, []) if now - t < WINDOW]
        _tries[addr] = hits
        if len(hits) >= MAX_TRIES:
            _locked[addr] = now + LOCKOUT
            _tries[addr] = []
            return False, int(LOCKOUT)
        return True, 0


def record_failure(addr):
    with _lock:
        _tries.setdefault(addr, []).append(time.time())


def clear(addr):
    with _lock:
        _tries.pop(addr, None)
        _locked.pop(addr, None)
