"""The box (B5, QB8): bwrap with no network, read-only system dirs, the home hidden, a private /tmp.

The mount and namespace arguments are a copy of the verify.sh box rules at commit d8e069b (BOX_BASE and BOX_TAIL,
tools/bundle/verify.sh:97-113 there), so that one rule set is used for both; a test outside this package checks that
the two still give equal arguments. It is a copy, not a shared module (B-U2).

The environment is not copied from the caller (B8, RD4-11): every box starts from --clearenv, and only names from
FIXED_ENV_NAMES may be set, by BV1's own code. No name or value is ever read from bundle content.
"""
import os
import pathlib
import shutil
import subprocess

# B8: the only environment variable names BV1 ever sets inside a box
FIXED_ENV_NAMES = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR",
    "CARGO_HOME", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "CARGO_TARGET_DIR", "RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS",
    "CARGO_INCREMENTAL", "CARGO_NET_OFFLINE", "CC", "CFLAGS", "LLVM_PROFILE_FILE",
    "ASAN_OPTIONS", "UBSAN_OPTIONS", "LSAN_OPTIONS", "VMC_LOCALE", "VMC_HEAP_SHIFT", "VMC_PROBE",
    "VMC_OBSERVE",      # BV1-I1: the observed coverage run (the coverage worker only)
})


def base_args(home=None, cargo_home=None, rustup_home=None, uid=None):
    """BOX_BASE as verify.sh builds it at d8e069b."""
    home = os.environ.get("HOME", "/") if home is None else home
    uid = os.getuid() if uid is None else uid
    a = ["bwrap", "--ro-bind", "/usr", "/usr"]
    for d in ("/bin", "/lib", "/lib64", "/sbin"):
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            a += ["--ro-bind", d, d]
    a += ["--dir", "/etc", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/dev/shm"]
    # the home rule: HOME is hidden (an empty tmpfs) unless it is "/", does not exist, or is not owned by the running uid
    hb = os.path.realpath(home or "/")
    if hb != "/" and os.path.isdir(hb) and os.stat(hb).st_uid == uid:
        a += ["--tmpfs", hb]
    # toolchain dirs: read-only, with cargo's registry tokens hidden behind /dev/null
    ch = cargo_home if cargo_home is not None else os.environ.get("CARGO_HOME") or os.path.join(home, ".cargo")
    rh = rustup_home if rustup_home is not None else os.environ.get("RUSTUP_HOME") or os.path.join(home, ".rustup")
    for d in (ch, rh):
        if os.path.isdir(d):
            a += ["--ro-bind", d, d]
    for f in (os.path.join(ch, "credentials.toml"), os.path.join(ch, "credentials")):
        if os.path.lexists(f):
            a += ["--ro-bind", "/dev/null", f]
    return a


def tail_args(private):
    """BOX_TAIL as verify.sh builds it at d8e069b (private: the dir hidden from the box)."""
    return ["--tmpfs", str(private), "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--new-session", "--die-with-parent"]


class BoxError(Exception):
    pass


def available():
    return shutil.which("bwrap") is not None


# verify.sh's BOX_BASE also ends with `--ro-bind $WORK $WORK` and, given --c, the buyer's C dir read-only (RT5 R17 (c)).
# BV1 passes its own work dir and the buyer's C through `readonly`, in that order, right after base_args().
def command(private, cwd, argv, env, writable=(), readonly=(), home=None, binds=()):
    """The full bwrap argv for one boxed command.
    private: BV1's private dir (hidden); cwd: the working dir inside the box; env: {name: value}, names in
    FIXED_ENV_NAMES only; writable: dirs bound read-write; readonly: dirs or files bound read-only."""
    bad = sorted(set(env) - FIXED_ENV_NAMES)
    if bad:
        raise BoxError(f"environment names outside BV1's fixed list: {bad}")
    a = base_args(home=home)
    for r in readonly:
        a += ["--ro-bind", str(r), str(r)]
    for w in writable:
        pathlib.Path(w).mkdir(parents=True, exist_ok=True)
        a += ["--bind", str(w), str(w)]
    for src, dst in binds:      # a writable dir seen at a fixed path inside the box (a build that must not see its path)
        a += ["--bind", str(src), str(dst)]
    a += tail_args(private)
    a += ["--clearenv"]
    for k in sorted(env):
        a += ["--setenv", k, str(env[k])]
    a += ["--chdir", str(cwd)]
    return a + [str(x) for x in argv]


def probe(private):
    """True when a box can start here (bwrap present and allowed)."""
    if not available():
        return False
    try:
        return subprocess.run(command(private, "/", ["true"], {"PATH": "/usr/bin:/bin"}), capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
