"""Running one worker (or build step) and classifying how it ended (the compare rule's section 0, item 6)."""
import os
import signal
import subprocess
import time

SANITIZER_MARKS = (b"ERROR: AddressSanitizer", b"ERROR: LeakSanitizer", b"runtime error:", b"SUMMARY: UndefinedBehaviorSanitizer")


def run(argv, timeout, stdout_path, stderr_path, stdin_fd=None, pass_fds=()):
    """Runs argv in its own session, killing the whole group at the timeout. Returns a dict: outcome
    (returned / crashed / timed out / sanitizer), exit code or signal, and wall seconds."""
    t0 = time.monotonic()
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        p = subprocess.Popen(argv, stdin=stdin_fd if stdin_fd is not None else subprocess.DEVNULL, stdout=out,
                             stderr=err, start_new_session=True, pass_fds=pass_fds, close_fds=True)
        try:
            rc = p.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            rc = p.wait()
    wall = time.monotonic() - t0
    with open(stderr_path, "rb") as f:
        tail = f.read()[-(1 << 20):]
    if timed_out:
        outcome = "timed out"
    elif any(m in tail for m in SANITIZER_MARKS):
        outcome = "sanitizer"
    elif rc < 0 or rc >= 128:
        outcome = "crashed"
    else:
        outcome = "returned"
    return {"outcome": outcome, "exit": rc, "wall": round(wall, 3)}
