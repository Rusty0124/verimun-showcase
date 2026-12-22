"""A source tree checked against a pinned sums file before anything is built.

The sums file has one entry per line, in sorted path order:
  <sha256>  <relative path>             a regular file
  link  <relative path>  <target>       a symbolic link, with its target as text (never followed)
Every regular file and every link under the root must be listed, and every listed path must exist with the same kind
and the same sha256 or target. Directories are not listed. Nothing is followed through a link."""
import hashlib
import os
import pathlib


def tree_entries(root):
    """{relative path: ("file", sha256) | ("link", target)} for every regular file and link under root, links not
    followed. Anything else (a fifo, a socket, a device) is ("other", "")."""
    root = pathlib.Path(root)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = pathlib.Path(dirpath)
        for name in sorted(dirnames):
            p = d / name
            if p.is_symlink():      # os.walk lists a link to a directory as a directory; it is a link here
                out[str(p.relative_to(root))] = ("link", os.readlink(p))
        for name in filenames:
            p = d / name
            rel = str(p.relative_to(root))
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_file():
                out[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
            else:
                out[rel] = ("other", "")
    return out


def format_sums(entries):
    lines = []
    for rel in sorted(entries):
        kind, v = entries[rel]
        if kind == "file":
            lines.append(f"{v}  {rel}")
        elif kind == "link":
            lines.append(f"link  {rel}  {v}")
        else:
            raise ValueError(f"{rel}: neither a regular file nor a link")
    return "".join(l + "\n" for l in lines)


def read_sums(path):
    """{relative path: ("file", sha256) | ("link", target)} from a sums file. ValueError on a malformed line."""
    want = {}
    for n, line in enumerate(pathlib.Path(path).read_text().splitlines(), 1):
        if line.startswith("link  "):
            parts = line[len("link  "):].split("  ", 1)
            if len(parts) != 2 or not parts[0] or not parts[1]:
                raise ValueError(f"sums line {n} is malformed")
            want[parts[0]] = ("link", parts[1])
        else:
            h, sep, rel = line.partition("  ")
            if not sep or len(h) != 64 or any(c not in "0123456789abcdef" for c in h) or not rel:
                raise ValueError(f"sums line {n} is malformed")
            want[rel] = ("file", h)
    return want


def differences(root, sums_path):
    """The ways the tree under root differs from the sums file, as short sorted strings; [] when it matches."""
    want, got = read_sums(sums_path), tree_entries(root)
    out = []
    for rel in sorted(set(want) | set(got)):
        w, g = want.get(rel), got.get(rel)
        if g is None:
            out.append(f"{rel}: missing")
        elif w is None:
            out.append(f"{rel}: not in the pinned sums")
        elif w[0] != g[0]:
            out.append(f"{rel}: a {g[0]}, pinned as a {w[0]}")
        elif w[1] != g[1]:
            out.append(f"{rel}: {'points elsewhere' if w[0] == 'link' else 'differs'}")
    return out


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
