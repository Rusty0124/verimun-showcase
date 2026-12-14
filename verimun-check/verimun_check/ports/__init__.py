"""The port plug-in interface (BV1 section P).

The engine owns everything that decides a result: the generator, the driver and its record writer, the compare rule,
the coupled-group pre-check, the repeat, and the report. A plug-in provides exactly four things. The compare step
never imports this package, and this package never imports the compare step (T-B13 checks both).
"""


class Built:
    """What `build` returns: the tested artifact, its sha256, the symbols read from the artifact itself (RD4-3),
    an optional coverage-instrumented build (RD4-7), and named FAIL lines (empty when the build is usable)."""

    def __init__(self, artifact, sha256, exports, coverage_artifact=None, fails=()):
        self.artifact, self.sha256, self.exports = artifact, sha256, exports
        self.coverage_artifact, self.fails = coverage_artifact, list(fails)


class PortPlugin:
    """One way to plug a port in. v1 has one: bundle mode."""

    name = None

    def prepare(self, material, work):
        """Take the port's material and apply this mode's intake rules. Returns a list of named FAIL lines (empty when
        the prepared tree in `work` is usable). Nothing is built here."""
        raise NotImplementedError

    def build(self, work, header, cflags, canary, box):
        """In BV1's box, with BV1's fixed environment, build the tested artifact. Returns a Built."""
        raise NotImplementedError

    def link(self, built, worker_src, out, box):
        """Produce the port worker: the engine's worker code run against the artifact, so that the port worker writes
        its records only through the engine's record writer. Returns the worker's argv prefix. The interface assumes
        no C-ABI link; bundle mode links the engine's driver against the staticlib."""
        raise NotImplementedError

    def describe(self, built):
        """The mode's name and the words it adds to RESULT (the tested build, the mode)."""
        raise NotImplementedError
