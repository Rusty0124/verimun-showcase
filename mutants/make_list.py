"""Makes mutants/cjson-core.json: every mutant cargo-mutants makes of sample/cjson-core/rust/core/src/lib.rs, as a diff.
You need this only to remake the list. mutants.sh reads the list and does not need cargo-mutants.

It copies the core to a temporary directory with a minimal Cargo.toml, runs `cargo mutants --list --diff --json`
there (it builds nothing), applies each diff with mutants/run.py's apply_diff, checks that result against GNU patch's,
and writes the list with each mutated file's sha256. Needs cargo-mutants and patch.
"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run import CORE, LIST, apply_diff  # noqa: E402

CARGO_TOML = """[package]
name = "cjson-core"
version = "0.1.0"
edition = "2021"

[lib]
path = "src/lib.rs"

[dependencies]
"""


def main():
    lib = CORE / "rust" / "core" / "src" / "lib.rs"
    text = lib.read_text()
    tool = subprocess.run(["cargo", "mutants", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="verimun-make-list.") as t:
        t = pathlib.Path(t)
        (t / "src").mkdir()
        shutil.copyfile(lib, t / "src" / "lib.rs")
        (t / "Cargo.toml").write_text(CARGO_TOML)
        raw = subprocess.run(["cargo", "mutants", "--list", "--diff", "--json"], cwd=t, capture_output=True, text=True,
                             check=True).stdout
        out = []
        for m in json.loads(raw):
            new = apply_diff(text, m["diff"])
            (t / "m.diff").write_text(m["diff"])
            subprocess.run(["patch", "-s", "-o", str(t / "patched.rs"), str(t / "src" / "lib.rs"), str(t / "m.diff")],
                           check=True)
            if (t / "patched.rs").read_text() != new:
                raise SystemExit(f"make_list: apply_diff and patch disagree on {m['name']}")
            out.append({"name": m["name"], "genre": m["genre"],
                        "function": (m.get("function") or {}).get("function_name"),
                        "diff": m["diff"], "mutated_sha256": hashlib.sha256(new.encode()).hexdigest()})
    data = {"tool": tool, "core": "sample/cjson-core/rust/core/src/lib.rs",
            "core_sha256": hashlib.sha256(lib.read_bytes()).hexdigest(), "count": len(out), "mutants": out}
    LIST.write_text(json.dumps(data, indent=1) + "\n")
    print(f"{LIST}: {len(out)} mutants ({tool})")


if __name__ == "__main__":
    main()
