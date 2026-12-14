"""Per-build canaries and the hidden seed (RD4-2, T-B7).

A canary is drawn for each build after the port's material is copied, and is passed only to the engine's record
writer at run time (never placed where the port's build can read it). Seeds are drawn after the build too.
"""
import hashlib
import secrets


def new_canary():
    return secrets.token_hex(16)


def new_seed():
    return secrets.randbits(63)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
