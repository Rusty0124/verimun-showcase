"""The box (B5, QB8): bwrap with no network, read-only system dirs, the home hidden, a private /tmp.

The mount and namespace arguments are a copy of the verify.sh box rules at RT7-M1's final code, commit bc4b42c
(BOX_BASE with --cap-drop ALL, and BOX_TAIL), so that one rule set is used for both; a test outside this package checks
that the two still give equal arguments, and equal resource limits. It is a copy, not a shared module (B-U2).

BV1 amendment HF, HF-M1: every box drops every capability, and the program in it runs under prlimit
with RT7-M1's limits, soft = hard (verify.sh:128-129 at bc4b42c): NPROC 448, FSIZE 93827696 bytes, CPU 600 s,
AS 26999472128 bytes, CORE 0. A box that runs an ASan build drops only AS (RT7-M1 erratum 1). NPROC is counted in the
box's own user namespace, not across all of the real uid's tasks, so a busy host does not trip it. Fail-closed, as
verify.sh: prlimit must resolve under /usr (which the box binds read-only), and limits_ready() must read the limits
back exactly from inside a box before any bundle code runs; otherwise nothing runs.

The environment is not copied from the caller (B8, RD4-11): every box starts from --clearenv, and only names from
FIXED_ENV_NAMES may be set, by BV1's own code. No name or value is ever read from bundle content.
"""
import os
import pathlib
import shutil
import subprocess

from . import toolchain

# B8: the only environment variable names BV1 ever sets inside a box
FIXED_ENV_NAMES = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR",
    "CARGO_HOME", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "CARGO_TARGET_DIR", "RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS",
    "CARGO_INCREMENTAL", "CARGO_NET_OFFLINE", "CC", "CFLAGS", "LLVM_PROFILE_FILE",
    "ASAN_OPTIONS", "UBSAN_OPTIONS", "LSAN_OPTIONS", "VMC_LOCALE", "VMC_HEAP_SHIFT", "VMC_PROBE",
    "VMC_OBSERVE",      # BV1-I1: the observed coverage run (the coverage worker only)
    "VMC_STOP_AFTER",      # HF erratum E2.2: port-side worker runs only; the driver's parent stops after K timeouts
})


def base_args(home=None, cargo_home=None, rustup_home=None, uid=None):
    """BOX_BASE as verify.sh builds it at d8e069b."""
    home = os.environ.get("HOME", "/") if home is None else home
    uid = os.getuid() if uid is None else uid
    a = ["bwrap", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr"]      # HF-M1: RT7-M1 A1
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
    # A1: the Rust sysroot the box PATH names (toolchain.box_path), read-only, when no bind above already holds it
    for d in toolchain.ro_dirs():
        if not any(d == x or d.startswith(x.rstrip("/") + "/") for x in (ch, rh) if os.path.isdir(x)):
            a += ["--ro-bind", d, d]
    return a


def tail_args(private):
    """BOX_TAIL as verify.sh builds it at d8e069b (private: the dir hidden from the box)."""
    return ["--tmpfs", str(private), "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--new-session", "--die-with-parent"]


class BoxError(Exception):
    pass


# HF-M1: RT7-M1's limits (verify.sh:128-129 at bc4b42c), soft = hard; LIM for every step, LIM_NOAS for ASan builds
LIM_NOAS = ("--nproc=448", "--fsize=93827696", "--cpu=600", "--core=0")
LIM = LIM_NOAS + ("--as=26999472128",)
LIM_WANT = {"AS": "26999472128", "CORE": "0", "CPU": "600", "FSIZE": "93827696", "NPROC": "448"}
# HF erratum E1 (the reviewer's ruling (a)): a worker run writes its records inside the box, and an
# honest record is larger than RT7-M1's FSIZE, so worker runs get the same limits except FSIZE, which is the record cap:
# max(RT7-M1's FSIZE, round_up_1e8(4 x B_lib x max(cases per seed, corpus files))). Build steps keep LIM exactly.
FSIZE = 93827696
B_PER_CASE = {"cjson": 299436,      # 898,307,980 bytes at 3,000 cases, check-sample's full setting (E1)
              "toy": 299436}        # cJSON's B, an upper bound, until the toy is measured
RECORD_CAP = FSIZE                  # the cap for worker runs; set per check by set_record_cap()


def record_cap(lib, cases, corpus_files=0):
    """E1's formula for one check."""
    raw = 4 * B_PER_CASE[lib] * max(int(cases or 0), int(corpus_files or 0))
    return max(FSIZE, -(-raw // 100_000_000) * 100_000_000)


def set_record_cap(n):
    global RECORD_CAP
    RECORD_CAP = int(n)


def limits_for(asan=False, worker=False, cpu=None):
    """The prlimit arguments for one box: LIM (or LIM_NOAS for ASan), with FSIZE the record cap for a worker run.
    cpu: a CPU limit in seconds in place of RT7-M1's 600, soft = hard; given only by stb S-E's libFuzzer runs (an operator
    ruling: the rehearsal's runs were killed at 600 CPU s, under their 1800 s).
    Every other box keeps 600."""
    lim = list(LIM_NOAS if asan else LIM)
    if worker:
        lim[lim.index(f"--fsize={FSIZE}")] = f"--fsize={RECORD_CAP}"
    if cpu is not None:
        lim[lim.index("--cpu=600")] = f"--cpu={int(cpu)}"
    return lim


def record_over_cap(path):
    """E1: a record file that reached the worker cap was cut off by FSIZE. Returns the named FAIL line, or None."""
    try:
        n = os.path.getsize(path)
    except OSError:
        return None
    return f"record over the size cap ({RECORD_CAP} bytes)" if n >= RECORD_CAP else None


def space_ok(work):
    """E1's pre-flight: the work dir's filesystem has at least 2 x cap + 1 GB free. Returns (ok, free, need)."""
    free = shutil.disk_usage(work).free
    need = 2 * RECORD_CAP + 1_000_000_000
    return free >= need, free, need


def prlimit_path():
    """prlimit resolved on PATH; its real path must lie under /usr, which every box binds read-only. Else None."""
    p = shutil.which("prlimit")
    if not p:
        return None
    r = os.path.realpath(p)
    return r if r.startswith("/usr/") and os.path.isfile(r) else None


def limits_ready(private):
    """(True, "") when prlimit is usable and a box reads the limits back exactly, soft and hard: RT7-M1's set for a
    build box, and the same with FSIZE = RECORD_CAP for a worker box (E1); else (False, why). Checked once per check,
    before any bundle code runs (verify.sh:136-157's fail-closed rule)."""
    prl = prlimit_path()
    if not prl:
        return False, "prlimit (util-linux) was not found under /usr on PATH"
    for worker in (False, True):
        want = dict(LIM_WANT, FSIZE=str(RECORD_CAP)) if worker else LIM_WANT
        try:
            r = subprocess.run(command(private, "/", [prl, "--raw", "--noheadings", "--output=RESOURCE,SOFT,HARD"],
                                       {"PATH": "/usr/bin:/bin"}, worker=worker), capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired, BoxError) as e:
            return False, f"the limits probe did not run ({e})"
        got = {}
        for line in r.stdout.splitlines():
            f = line.split()
            if len(f) == 3 and f[0] in want:
                if f[1] != f[2]:
                    return False, f"{f[0]} soft {f[1]} != hard {f[2]}"
                got[f[0]] = f[1]
        if r.returncode != 0 or got != want:
            return False, f"the {'worker' if worker else 'build'} limits read back in a box are not the set ones ({got})"
    return True, ""


def user_tasks():
    """The running user's task count (threads included), for the NOTE that diagnoses an NPROC failure on a host
    without user namespaces. None if it cannot be read."""
    uid, n = os.getuid(), 0
    try:
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    if os.stat(f"/proc/{d}").st_uid == uid:
                        n += len(os.listdir(f"/proc/{d}/task"))
                except OSError:
                    pass
    except OSError:
        return None
    return n


def available():
    return shutil.which("bwrap") is not None


# verify.sh's BOX_BASE also ends with `--ro-bind $WORK $WORK` and, given --c, the buyer's C dir read-only (RT5 R17 (c)).
# BV1 passes its own work dir and the buyer's C through `readonly`, in that order, right after base_args().
def command(private, cwd, argv, env, writable=(), readonly=(), home=None, binds=(), asan=False, worker=False,
            cpu=None):
    """The full bwrap argv for one boxed command.
    private: BV1's private dir (hidden); cwd: the working dir inside the box; env: {name: value}, names in
    FIXED_ENV_NAMES only; writable: dirs bound read-write; readonly: dirs or files bound read-only; asan: the program
    runs ASan builds, so RLIMIT_AS is left off (RT7-M1 erratum 1); cpu: see limits_for (stb S-E only). The program runs
    under prlimit (HF-M1); with no usable prlimit, BoxError (nothing runs)."""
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
    prl = prlimit_path()
    if not prl:
        raise BoxError("no resource limits (HF-M1): prlimit (util-linux) was not found under /usr on PATH")
    return a + [prl, *limits_for(asan, worker, cpu), "--"] + [str(x) for x in argv]


def probe(private):
    """True when a box can start here (bwrap present and allowed)."""
    if not available():
        return False
    try:
        return subprocess.run(command(private, "/", ["true"], {"PATH": "/usr/bin:/bin"}), capture_output=True,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
