"""B4: the bundle's API description checked against the buyer's header (RD4-3: as types, not as text).

Each `[[export]]` prototype in the bundle's harness/description/api.toml (read without following anything, capped) is
compiled, in BV1's box with the buyer's compiler and flags, as a redeclaration after `#include` of the buyer's header,
together with a reference to the function. The C compiler then decides: an undeclared name, or a prototype whose type is
not compatible with the header's (C's own rule: the same canonical types, top-level parameter qualifiers aside), fails to
compile, and is a named FAIL. The bundle's description is read as data only; nothing in it is run.
"""
import pathlib
import re
import tomllib

from . import box, engine, runner, safe_read

CAP = 1 << 20
NAME = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def described_exports(bundle):
    """The `proto` strings of the description's [[export]] entries, or (None, reason) when there is no description."""
    try:
        with safe_read.Root(bundle) as r:
            raw = r.read("harness/description/api.toml", CAP)
    except safe_read.Refused as e:
        if e.kind == "missing":
            return None, "no API description in the bundle"
        return None, f"FAIL [B9] {e.path}: {e.kind}"
    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return None, f"FAIL [B4] the API description is not valid TOML ({str(e)[:100]})"
    protos = [e.get("proto") for e in doc.get("export", []) if isinstance(e, dict)]
    return [p for p in protos if isinstance(p, str)], None


def check(bundle, c_dir, header, cflags, work, private):
    """Named FAIL lines for the description's exports against the buyer's header (empty: all agree)."""
    protos, why = described_exports(bundle)
    if protos is None:
        return [why] if why.startswith("FAIL") else []
    work = pathlib.Path(work)
    work.mkdir(parents=True, exist_ok=True)
    fails = []
    for k, proto in enumerate(protos):
        names = NAME.findall(proto)
        if not names or len(proto) > 1000 or any(c in proto for c in ";{}#\n"):
            fails.append(f"FAIL [B4] a described prototype that is not one declaration: {proto[:80]!r}")
            continue
        name = names[0]
        src = work / f"b4_{k}.c"
        # the reference comes first, so the name must already be declared by the header; then the redeclaration
        src.write_text(f'#include "{header}"\nvoid *vmc_b4_ref(void) {{ return (void *)&{name}; }}\n{proto};\n')
        argv = [engine._cc(), *engine.C_FLAGS, *cflags, "-Werror=implicit-function-declaration", f"-I{c_dir}",
                "-fsyntax-only", str(src)]
        r = runner.run(box.command(private, work, argv, {"PATH": engine.PATH, "LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp"},
                                   writable=[work], readonly=[c_dir]), 120, work / f"b4_{k}.out", work / f"b4_{k}.err")
        if r["exit"] != 0:
            err = (work / f"b4_{k}.err").read_text(errors="replace")
            kind = ("not declared in your header" if "undeclared" in err or "implicit" in err
                    else "a type that differs from your header's" if "conflicting types" in err else "does not compile")
            fails.append(f"FAIL [B4] the bundle's description gives {name} {kind}: {proto[:120]}")
    return fails
