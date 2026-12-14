"""Reading a port's Rust core as text, without compiling or running it (RD4-1, RD4-4, RD4-9, amendment 1 (2)).

- strip(): the source with comments, string literals, byte strings, raw strings and char literals blanked, so that the
  rules below see only code.
- public_items(): the crate root's public items (pub fn signatures, pub struct/enum/trait/const/static/type/use/mod,
  with the attributes right before them), normalised, for the core-API pin.
- rule_breaches(): the named rules every copied core must pass before it is built.
"""
import re

# the reviewer's ruling on amendment 1 (2025-12-09): identifiers banned anywhere outside comments and strings
BANNED_IDENTS = ("fs", "env", "process", "net", "os", "io", "thread", "time", "extern", "asm", "global_asm",
                 "HashMap", "HashSet", "RandomState", "unsafe", "include", "include_str", "include_bytes", "option_env",
                 "concat_idents", "no_mangle", "export_name", "link_section", "used", "link", "path", "cfg",
                 "cfg_attr", "debug_assertions", "arch", "alloc", "ffi", "rand", "Instant", "SystemTime",
                 "file", "line", "column", "Backtrace", "backtrace")      # the reviewer: build-path and /proc/self/exe routes
BANNED_PATHS = ("std::arch", "core::arch", "std::alloc", "std::ffi")


def strip(src):
    """Blank comments and literals (keeping line breaks), so that nothing inside them is read as code."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif src.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif src.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(re.sub(r"[^\n]", " ", src[i:j]))
            i = j
        elif re.match(r'b?r#*"', src[i:i + 40]):
            m = re.match(r'(b?r)(#*)"', src[i:])
            close = '"' + m.group(2)
            j = src.find(close, i + len(m.group(0)))
            j = n if j < 0 else j + len(close)
            out.append('""' + re.sub(r"[^\n]", " ", src[i + 2:j]))
            i = j
        elif c == '"' or (c == "b" and src.startswith('b"', i)):
            j = i + (2 if c == "b" else 1)
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append('""' + re.sub(r"[^\n]", " ", src[i + 2:j]))
            i = j
        elif c == "'" or (c == "b" and src.startswith("b'", i)):
            m = re.match(r"b?'(\\(x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]{1,6}\}|.)|[^'\\\n])'", src[i:])
            if m:
                out.append("''" + " " * (len(m.group(0)) - 2))
                i += len(m.group(0))
            else:      # a lifetime
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _norm(s):
    return re.sub(r"\s+", " ", s).replace("( ", "(").replace(" )", ")").replace(" ,", ",").replace("< ", "<").replace(" >", ">").strip()


def _anon_params(item):
    """Every `fn` parameter list in the item, with each parameter's name replaced by `_` (types kept; `self` kept):
    the pin compares signatures by types only (the reviewer's ruling)."""
    out, i = [], 0
    for m in re.finditer(r"\bfn\s+[A-Za-z_][A-Za-z0-9_]*\s*(<[^(]*>)?\s*\(", item):
        start = m.end()
        d, j = 1, start
        while j < len(item) and d:
            d += {"(": 1, ")": -1}.get(item[j], 0)
            j += 1
        params = item[start:j - 1]
        parts, depth, cur = [], 0, ""
        for ch in params:
            if ch in "<([":
                depth += 1
            elif ch in ">)]":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        new = []
        for prt in parts:
            mm = re.match(r"\s*(mut\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*:(?!:)(.*)", prt, re.S)
            new.append(f"_:{mm.group(3)}" if mm and mm.group(2) != "self" else prt)
        out.append(item[i:start] + ",".join(new))
        i = j - 1
    out.append(item[i:])
    return "".join(out)


def public_items(src):
    """The crate root's public items, in order, each normalised to one line. Bodies of functions are left out; struct,
    enum and trait bodies are kept whole."""
    s = strip(src)
    items, i, depth, n = [], 0, 0, len(s)
    attrs_start = None
    while i < n:
        c = s[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        if depth == 0 and c == "#" and s.startswith("#[", i):
            if attrs_start is None:
                attrs_start = i
            j = s.find("]", i)
            i = j + 1
            continue
        if depth == 0 and re.match(r"pub(\s*\([^)]*\))?\s", s[i:i + 20]) and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_")):
            start = attrs_start if attrs_start is not None else i
            m = re.match(r"pub(\s*\([^)]*\))?\s+(fn|struct|enum|trait|const|static|type|use|mod|union|impl|unsafe|extern|async)\b", s[i:])
            kind = m.group(2) if m else "?"
            # the item's end: a ';' at depth 0, or the matching '}' of its first '{' (fn: the signature only)
            j, d = i, 0
            while j < n:
                if s[j] == "{":
                    if kind == "fn" and d == 0:
                        break
                    d += 1
                elif s[j] == "}":
                    d -= 1
                    if d == 0:
                        j += 1
                        break
                elif s[j] == ";" and d == 0:
                    j += 1
                    break
                j += 1
            items.append(_norm(_anon_params(s[start:j])))
            if kind == "fn":      # skip the body
                d = 0
                while j < n:
                    if s[j] == "{":
                        d += 1
                    elif s[j] == "}":
                        d -= 1
                        if d == 0:
                            j += 1
                            break
                    j += 1
            i, attrs_start = j, None
            continue
        if depth == 0 and not c.isspace() and c != "#":
            attrs_start = None
        i += 1
    return items


def rule_breaches(files):
    """files: {relative path: source text} of the copied core (src/**.rs only). Returns named FAIL lines."""
    out = []
    root = files.get("src/lib.rs")
    if root is None:
        return ["FAIL [core rules] no src/lib.rs"]
    if not re.match(r"\s*#!\[\s*forbid\s*\(\s*unsafe_code\s*\)\s*\]", strip(root)):
        out.append("FAIL [core rules] src/lib.rs does not begin with #![forbid(unsafe_code)]")
    for path, text in sorted(files.items()):
        s = strip(text)
        toks = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", s))
        for t in BANNED_IDENTS:
            if t in toks:
                ln = next(k + 1 for k, line in enumerate(s.splitlines()) if re.search(r"\b%s\b" % re.escape(t), line))
                out.append(f"FAIL [core rules] {path}:{ln}: the identifier `{t}` is not allowed in a core")
        flat = re.sub(r"\s+", "", s)
        for p in BANNED_PATHS:
            if p in flat:
                out.append(f"FAIL [core rules] {path}: the path `{p}` is not allowed in a core")
        for m in re.finditer(r"\bmod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", s):
            want = {f"src/{m.group(1)}.rs", f"src/{m.group(1)}/mod.rs"} if path == "src/lib.rs" else set()
            if not want & set(files):
                out.append(f"FAIL [core rules] {path}: `mod {m.group(1)};` names no copied file (or is below the root)")
        if re.search(r"#!?\[\s*(macro_use|proc_macro|test|bench|global_allocator|panic_handler|start|lang)\b", s):
            out.append(f"FAIL [core rules] {path}: an attribute that changes how the crate is built or linked")
    return out


def read_pin(path):
    """The pinned items of a core_api.pin file (comment lines start with '# '; an item may start with '#[')."""
    with open(path) as f:
        return [line.rstrip("\n") for line in f if line.strip() and not line.startswith("# ")]


def pin_check(core_root_src, pin):
    """None when the core's public items equal the pin exactly (order included); else the first difference, for
    `FAIL core API is not the one BV1 knows`."""
    got = public_items(core_root_src)
    for k, (a, b) in enumerate(zip(pin, got)):
        if a != b:
            return f"item {k + 1}: expected `{a[:120]}`, found `{b[:120]}`"
    if len(got) > len(pin):
        return f"an extra public item: `{got[len(pin)][:120]}`"
    if len(got) < len(pin):
        return f"a missing public item: `{pin[len(got)][:120]}`"
    return None


def pin_crate(pin_path):
    """The crate name the pin's header names (`# crate: <name> ...`): the copied core is built under it."""
    with open(pin_path) as f:
        for line in f:
            m = re.match(r"# crate: ([A-Za-z_][A-Za-z0-9_]*) ", line)
            if m:
                return m.group(1)
    raise ValueError(f"{pin_path}: no crate line")


def cargo_lib_name(toml_text):
    """[lib] name in a Cargo.toml (the scaffold's): the plain `name = "..."` line after `[lib]`."""
    m = re.search(r"^\[lib\]\s*\n(?:[^\[]*?\n)?name\s*=\s*\"([^\"]+)\"", toml_text, re.M)
    if not m:
        raise ValueError("no [lib] name")
    return m.group(1)
