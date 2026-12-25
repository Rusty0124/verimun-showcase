"""The preflight (A1): every tool and version the cJSON check needs, checked before anything is built. For each one
that is missing it prints the command that installs it on Ubuntu 24.04 (Debian-like systems: the same packages).

It runs outside any box and reads nothing from a bundle. It changes nothing. `verimun-check preflight` prints every
line; the check runs it first and stops with exit 4 ("environment problem, not a result") when something is missing.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

from . import box, toolchain

ENV_EXIT = 4      # an environment problem, not a result (no RESULT line is printed)
RUSTUP = "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y && . \"$HOME/.cargo/env\""
USERNS_SYSCTL = "/proc/sys/kernel/apparmor_restrict_unprivileged_userns"
USERNS_FIX = ("sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0\n"
              "       (Ubuntu 23.10 and later, 24.04 included, restrict unprivileged user namespaces through AppArmor, and "
              "bwrap needs one; this lifts it until the next reboot. To keep it, an AppArmor profile that lets "
              "/usr/bin/bwrap make user namespaces: see README, Before you start, step 4)")
NO_USERNS_FIX = ("unprivileged user namespaces are off or not allowed here (check kernel.unprivileged_userns_clone, "
                 "user.max_user_namespaces, or a container's seccomp profile)")


def userns_restricted():
    """True when Ubuntu's AppArmor restriction of unprivileged user namespaces is on (the sysctl reads 1)."""
    try:
        return pathlib.Path(USERNS_SYSCTL).read_text().strip() == "1"
    except OSError:
        return False


def _which(name):
    return shutil.which(name, path=toolchain.SYS_PATH)


def _ok_run(argv, cwd=None):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout).strip()[-300:]


def checks():
    """[(ok, what, fix)] in the order the README installs them. fix is "" when ok, or not installable."""
    out = []

    def add(ok, what, fix):
        out.append((bool(ok), what, "" if ok else fix))

    add(sys.platform.startswith("linux") and os.uname().machine == "x86_64",
        f"Linux on x86-64 (this is {sys.platform} {os.uname().machine})", "the check runs only on Linux x86-64")
    add(sys.version_info >= (3, 10), f"Python 3.10 or later (this is {sys.version.split()[0]})", "sudo apt install python3")
    add(_which("bwrap"), "bwrap (bubblewrap)", "sudo apt install bubblewrap")
    add(box.prlimit_path(), "prlimit under /usr (util-linux)", "sudo apt install util-linux")
    cc = _which(os.environ.get("VMC_CC") or "cc")
    add(cc, f"a C compiler ({os.environ.get('VMC_CC') or 'cc'}, gcc by default)", "sudo apt install gcc")
    add(_which("nm") and _which("objcopy") and _which("objdump"), "nm, objcopy, objdump (binutils)",
        "sudo apt install binutils")
    if _which("bwrap") and box.prlimit_path():
        with tempfile.TemporaryDirectory(prefix="vmc-preflight-") as d:
            restricted = userns_restricted()
            add(box.probe(d), "a box starts (bwrap with unprivileged user namespaces)"
                + ("; kernel.apparmor_restrict_unprivileged_userns is 1" if restricted else ""),
                USERNS_FIX if restricted else NO_USERNS_FIX)
    # clang, its profile runtime and its own profile tools (the C coverage build)
    cl, major = toolchain.clang()
    add(cl and major, f"clang ({cl}, LLVM {major})" if cl else "clang", "sudo apt install clang")
    if cl and major:
        add(_profile_link(cl), f"clang {major}'s profile runtime (libclang_rt.profile)",
            f"sudo apt install libclang-rt-{major}-dev")
        for t in ("llvm-profdata", "llvm-cov"):
            try:
                p = toolchain.llvm(t, "c")
                add(True, f"{t} of LLVM {major}, for clang ({p})", "")
            except RuntimeError:
                add(False, f"{t} of LLVM {major}, for clang", f"sudo apt install llvm-{major}")
    for t in ("llvm-readelf", "llvm-cxxfilt"):
        add(_which(t), t, f"sudo apt install llvm{'-' + str(major) if major else ''}")
    # the Rust toolchain: the real cargo and rustc in its sysroot, and profile tools of rustc's LLVM
    r = toolchain.rust()
    add(r, f"rustc ({r['rustc']}, {r['release']}, LLVM {r['llvm_major']})" if r else "rustc (on PATH or in ~/.cargo/bin)",
        RUSTUP)
    if r:
        cargo = os.path.join(r["bin"], "cargo")
        add(os.path.isfile(cargo) and _ok_run([cargo, "-V"])[0], f"cargo in rustc's sysroot ({cargo})",
            "rustup component add cargo" if r["sysroot"] != "/usr" else "sudo apt install cargo")
        for t in ("llvm-profdata", "llvm-cov"):
            try:
                p = toolchain.llvm(t, "rust")
                add(True, f"{t} of LLVM {r['llvm_major']}, for rustc ({p})", "")
            except RuntimeError:
                add(False, f"{t} of LLVM {r['llvm_major']}, for rustc",
                    "rustup component add llvm-tools" if r["sysroot"] != "/usr" else
                    f"install llvm {r['llvm_major']}'s tools, or use rustup: {RUSTUP}; rustup component add llvm-tools")
        if major and r["llvm_major"] and major != r["llvm_major"]:
            add(toolchain.rust_profiler_rlib(), "rustc's profile runtime (profiler_builtins; clang's LLVM is not rustc's)",
                "rustup toolchain install stable (its standard library ships profiler_builtins)")
    return out


def _profile_link(cl):
    """clang can build and link a program with its profile runtime (what every C coverage worker needs)."""
    with tempfile.TemporaryDirectory(prefix="vmc-preflight-") as d:
        src = pathlib.Path(d) / "p.c"
        src.write_text("int main(void) { return 0; }\n")
        ok, _ = _ok_run([cl, "-fprofile-instr-generate", "-fcoverage-mapping", str(src), "-o", str(pathlib.Path(d) / "p")])
        return ok


def space_and_memory():
    """WARN lines (not failures: the check itself stops when space is short): temp space and memory."""
    warn = []
    tmp = tempfile.gettempdir()
    free = shutil.disk_usage(tmp).free
    if free < 9 * 10**9:
        warn.append(f"WARN {tmp} has {free / 10**9:.1f} GB free; the full check needs about 9 GB (set TMPDIR to a "
                    "folder on a bigger disk)")
    try:
        kb = int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1])
        if kb < 10 * 2**20:
            warn.append(f"WARN {kb / 2**20:.1f} GiB of memory; the full check needs about 10 GB")
    except (OSError, StopIteration, ValueError):
        pass
    return warn


def run(quiet=False, log=print):
    """Prints the result; returns 0 when everything is there, ENV_EXIT otherwise. quiet: only missing items."""
    res = checks()
    bad = [x for x in res if not x[0]]
    for ok, what, fix in res:
        if not ok:
            log(f"preflight: MISSING {what}")
            log(f"  fix: {fix}")
        elif not quiet:
            log(f"preflight: ok      {what}")
    for w in space_and_memory():
        log(f"preflight: {w}")
    if bad:
        log(f"preflight: {len(bad)} missing; environment problem, not a result. Install the above, then run again.")
        return ENV_EXIT
    log("preflight: every tool the check needs is here")
    return 0
