"""Running one worker (or build step) and classifying how it ended (the compare rule's section 0, item 6)."""
import os
import signal
import subprocess
import threading
import time

SANITIZER_MARKS = (b"ERROR: AddressSanitizer", b"ERROR: LeakSanitizer", b"runtime error:", b"SUMMARY: UndefinedBehaviorSanitizer")


TAIL = 1 << 20      # the bytes of stderr (and of a worker's stdout) kept: the last 1 MiB
DRAIN_WAIT = 60     # seconds to wait for a stream's end after the process has gone


class _Drain(threading.Thread):
    """Reads one pipe to its end. cap None: every byte goes to the file as it comes. cap n: only the last n bytes are
    kept, in memory, and the count of the rest (pre-audit A04: a worker's output costs at most n bytes of memory and
    disk, and is never read back whole)."""

    def __init__(self, pipe, path, cap):
        super().__init__(daemon=True)
        self.pipe, self.path, self.cap = pipe, path, cap
        self.tail, self.dropped = bytearray(), 0
        self.file = open(path, "wb") if cap is None else None

    def run(self):
        try:
            while True:
                b = self.pipe.read1(1 << 16)
                if not b:
                    break
                if self.file is not None:
                    self.file.write(b)
                    continue
                self.tail += b
                if len(self.tail) > self.cap:
                    over = len(self.tail) - self.cap
                    self.dropped += over
                    del self.tail[:over]
        finally:
            if self.file is not None:
                self.file.close()

    def finish(self):
        """After the join: the kept tail, also written to the file (capped streams only), with a first line saying how
        much was dropped, if anything was."""
        if not self.is_alive():
            self.pipe.close()
        tail = bytes(self.tail)
        if self.file is None:
            with open(self.path, "wb") as f:
                if self.dropped:
                    f.write(b"[verimun-check: the first %d bytes of this output were dropped; the last %d are kept]\n"
                            % (self.dropped, len(tail)))
                f.write(tail)
        return tail


def run(argv, timeout, stdout_path, stderr_path, stdin_fd=None, pass_fds=(), stdout_cap=None):
    """Runs argv in its own session, killing the whole group at the timeout. Returns a dict: outcome
    (returned / crashed / timed out / sanitizer), exit code or signal, and wall seconds.
    stderr: only its last TAIL bytes are kept (in stderr_path) and searched for a sanitizer's mark. stdout: every
    byte goes to stdout_path, unless stdout_cap is given (the workers: the last TAIL bytes)."""
    t0 = time.monotonic()
    p = subprocess.Popen(argv, stdin=stdin_fd if stdin_fd is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, start_new_session=True, pass_fds=pass_fds, close_fds=True)
    drains = [_Drain(p.stdout, stdout_path, stdout_cap), _Drain(p.stderr, stderr_path, TAIL)]
    for d in drains:
        d.start()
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
    for d in drains:
        d.join(DRAIN_WAIT)
    wall = time.monotonic() - t0
    drains[0].finish()
    tail = drains[1].finish()
    if timed_out:
        outcome = "timed out"
    elif any(m in tail for m in SANITIZER_MARKS):
        outcome = "sanitizer"
    elif rc < 0 or rc >= 128:
        outcome = "crashed"
    else:
        outcome = "returned"
    return {"outcome": outcome, "exit": rc, "wall": round(wall, 3)}
