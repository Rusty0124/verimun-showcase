"""Reading a port's files without following links (B9, RD4-10).

Every path is opened with openat2(RESOLVE_NO_SYMLINKS | RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS) relative to an
already opened root directory, with O_NOFOLLOW. A file must then be, by fstat, a regular file with one link (no hard
link) and no larger than its cap. Directories are listed through their own descriptor. A symbolic link, FIFO, socket,
device, hard link or oversized file is refused with a reason naming the path and its kind; nothing of it is read,
copied or followed. Linux x86-64 only (openat2 is syscall 437 there).
"""
import ctypes
import errno
import os
import stat

SYS_openat2 = 437
RESOLVE_NO_MAGICLINKS = 0x02
RESOLVE_NO_SYMLINKS = 0x04
RESOLVE_BENEATH = 0x08
RESOLVE = RESOLVE_NO_SYMLINKS | RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS

_libc = ctypes.CDLL(None, use_errno=True)
_libc.syscall.restype = ctypes.c_long


class _OpenHow(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


class Refused(Exception):
    """A path BV1 will not read: .path (relative), .kind (why)."""

    def __init__(self, path, kind):
        super().__init__(f"{path}: {kind}")
        self.path, self.kind = path, kind


def openat2(dirfd, rel, flags):
    how = _OpenHow(flags | os.O_CLOEXEC | os.O_NOFOLLOW, 0, RESOLVE)
    fd = _libc.syscall(ctypes.c_long(SYS_openat2), ctypes.c_int(dirfd), rel.encode(), ctypes.byref(how),
                       ctypes.c_size_t(ctypes.sizeof(how)))
    if fd < 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), rel)
    return fd


def kind_of(mode):
    for test, name in ((stat.S_ISLNK, "a symbolic link"), (stat.S_ISFIFO, "a FIFO"), (stat.S_ISSOCK, "a socket"),
                       (stat.S_ISCHR, "a character device"), (stat.S_ISBLK, "a block device"),
                       (stat.S_ISDIR, "a directory"), (stat.S_ISREG, "a regular file")):
        if test(mode):
            return name
    return "of an unknown kind"


def _open_checked(dirfd, rel, want_dir):
    try:
        st = os.stat(rel, dir_fd=dirfd, follow_symlinks=False)
    except FileNotFoundError:
        raise Refused(rel, "missing")
    if want_dir and not stat.S_ISDIR(st.st_mode):
        raise Refused(rel, f"not a directory ({kind_of(st.st_mode)})")
    if not want_dir and not stat.S_ISREG(st.st_mode):
        raise Refused(rel, f"not a regular file ({kind_of(st.st_mode)})")
    flags = (os.O_RDONLY | os.O_DIRECTORY) if want_dir else (os.O_RDONLY | os.O_NONBLOCK)
    try:
        fd = openat2(dirfd, rel, flags)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.EXDEV):
            raise Refused(rel, "a path through a link or outside the root")
        raise Refused(rel, f"cannot be opened ({e.strerror})")
    st2 = os.fstat(fd)
    if (st2.st_dev, st2.st_ino) != (st.st_dev, st.st_ino) or stat.S_IFMT(st2.st_mode) != stat.S_IFMT(st.st_mode):
        os.close(fd)
        raise Refused(rel, "changed while being opened")
    return fd, st2


class Root:
    """An opened root directory that every read is beneath."""

    def __init__(self, path):
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            raise Refused(str(path), f"the root is not a directory ({kind_of(st.st_mode)})")
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)

    def close(self):
        os.close(self.fd)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def read(self, rel, cap):
        """The bytes of a regular, singly linked file of at most cap bytes, beneath the root."""
        fd, st = _open_checked(self.fd, rel, False)
        try:
            if st.st_nlink != 1:
                raise Refused(rel, f"a hard link ({st.st_nlink} links)")
            if st.st_size > cap:
                raise Refused(rel, f"over {cap} bytes ({st.st_size})")
            out = bytearray()
            while len(out) <= cap:
                b = os.read(fd, min(1 << 20, cap + 1 - len(out)))
                if not b:
                    break
                out += b
            if len(out) > cap:
                raise Refused(rel, f"over {cap} bytes (grew while read)")
            return bytes(out)
        finally:
            os.close(fd)

    def walk(self, rel_dir, max_entries=100000):
        """Every entry beneath rel_dir as (relative path, kind), without following anything. Raises Refused for a
        directory that cannot be opened safely."""
        out, stack = [], [rel_dir.rstrip("/")]
        while stack:
            d = stack.pop()
            fd, _ = _open_checked(self.fd, d, True)
            try:
                names = sorted(os.listdir(fd))
                for n in names:
                    p = f"{d}/{n}"
                    st = os.stat(n, dir_fd=fd, follow_symlinks=False)
                    k = kind_of(st.st_mode)
                    out.append((p, k))
                    if len(out) > max_entries:
                        raise Refused(rel_dir, f"over {max_entries} entries")
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(p)
            finally:
                os.close(fd)
        return sorted(out)
