# cJSON bundle mode: what BV1's glue takes each pinned core item to mean

BV1 amendment 1 (4). Written before the glue, for review. The glue (ports/bundle/cjson/) implements exactly this.

## The pin

The core's public items must equal BV1's pinned copy (ports/bundle/cjson/core_api.rs) before anything is built. The pin
is copied from the scaffold stub the pipeline makes at commit d8e069b from its cJSON fixture description (api.toml,
sha256 0bc041812871b3bea72d31caa708113a3617f27a0742f5f23f712e4c9b8a8089); that stub's lib.rs has sha256
0980d5696788b11356d6a51006e3607e95e3be644eac8e467163215e90eb9415. BV1 never reads a bundle's evidence/stub_core, its
api.toml or its shim. The doc comments below are the stub's own; where this spec says more, it is BV1's reading, and a
core that reads them otherwise diverges through the glue.

## The build

The copied core (its src/**.rs only) is built under the scaffold's own Cargo.toml, ports/bundle/cjson/core_Cargo.toml,
the stub's byte for byte (package cjson-core, [lib] name cjson_core, edition 2021, no dependencies, unsafe_code
forbidden): never under a BV1-chosen name, so module_path!() and std::any::type_name give exactly what they give in the
seller's build. The glue crate depends on it by path; BV1's fixed profile, empty CARGO_HOME and the buyer's toolchain
are RD4-4's and RD4-11's. The core rules (verimun_check/rust_items.py) run first, and include the reviewer's ban on
file!, line!, column! and Backtrace (the build path and /proc/self/exe routes).

## Types and constants

- `NotTranslated`: the function is not translated. On the probe (amendment 1 (3)) it makes the function unclaimed; during
  the cases the glue aborts the worker (the port crashes where the C returned: DIFFERENT).
- `INVALID` ... `RAW`, `IS_REFERENCE`, `STRING_IS_CONST`, `NESTING_LIMIT`: must equal cJSON.h's values. The glue checks
  them against the buyer's header at build time (a mismatch is a named FAIL before any case).

## The two traits, as the glue implements them over `struct cJSON`

`NodeRead` (`Id` is a `*const cJSON`, never NULL; the glue passes only nodes of the tree the caller gave):
- `child`, `next`, `prev`: the field, `None` for NULL.
- `item_type`: the `type` field, all bits.
- `valuestring`, `string`: the bytes before the first NUL, `None` for NULL. (A string without a NUL in its block is not
  in the domain: the glue reads it with `strlen`, as the C does.)
- `valueint`, `valuedouble`: the fields.

`NodeBuild` (the parse side):
- `new_node`: `cJSON_malloc(sizeof(cJSON))`, zeroed: what the C's static `cJSON_New_Item` does through the same
  `global_hooks.allocate`; `None` when it returns NULL.
- `set_item_type`, `set_valueint`, `set_valuedouble`: the field.
- `set_valuestring`, `set_string`: the field, freeing a string already there with `cJSON_free`.
- `push_child(parent, child)`: appends as the C's list code does: the first child gets `prev` = itself; a later one is
  linked after `parent->child->prev`, and `parent->child->prev` becomes it.
- `str_begin(cap)`: `cJSON_malloc(cap + 1)` (`None` on NULL); `str_push` writes one byte if fewer than `cap` are there;
  `str_finish` writes the NUL.
- Dropping a `Node` the core did not attach: `cJSON_Delete` (the buyer's C). Dropping a `Str`: `cJSON_free`.
- Every allocation and free goes through the buyer's C `cJSON_malloc`/`cJSON_free`, so `global_hooks` stays the C's
  and the hooks group is not split (amendment 1 (3), P-G1).

## The functions: core item, C function, and what the glue does around it

The glue answers NULL arguments itself, as cJSON.c does (the core's functions are documented "for a non-NULL ..."):

| Core | C function(s) | The glue |
|---|---|---|
| `parse_with_length_opts(b, value, req)` | `cJSON_ParseWithLengthOpts(value, len, end, req)` | The error is reset to NULL first (cJSON.c:1147-1149). NULL `value`: `*end` is not written, NULL is returned. Else the core gets `value[0..len)` (an empty slice for `len` 0); `Ok(Parsed{item, end})`: `*end = value + end` if `end` is given, the error stays NULL, the root is returned; `Ok(Err(ParseError{position}))`: the error and `*end` are `value + position` (the core gives the position after cJSON.c:1200-1207's clamp), NULL is returned |
| `parse_with_length(b, value)` | `cJSON_ParseWithLength(value, len)` | as above, with no `end` and `req` off |
| `parse_with_opts(b, value_with_nul, req)` | `cJSON_ParseWithOpts(value, end, req)` | NULL `value`: NULL returned, the error NOT reset and `*end` not written (rule 1.1). Else the bytes `value[0..strlen(value)]` plus the NUL, then as above |
| `parse(b, value_with_nul)` | `cJSON_Parse(value)` | `cJSON_ParseWithOpts(value, NULL, 0)` as above |
| — | `cJSON_GetErrorPtr()` | the glue's own error pointer, set only by the four parse functions above (claimed exactly when they are) |
| `get_array_size(r, a)` | `cJSON_GetArraySize(a)` | NULL: 0 |
| `get_array_item(r, a, i)` | `cJSON_GetArrayItem(a, i)` | NULL `a`: NULL; else the node or NULL |
| `get_object_item(r, o, s)` | `cJSON_GetObjectItem(o, s)` | NULL `o` or `s`: NULL; `s` without its NUL |
| `get_object_item_case_sensitive(r, o, s)` | `cJSON_GetObjectItemCaseSensitive(o, s)` | as above |
| `has_object_item(r, o, s)` | `cJSON_HasObjectItem(o, s)` | NULL `o` or `s`: 0; else 1 or 0 |
| `get_string_value(r, item)` | `cJSON_GetStringValue(item)` | NULL: NULL; `true`: `item->valuestring`; `false`: NULL |
| `get_number_value(r, item)` | `cJSON_GetNumberValue(item)` | NULL: the C's `NAN` (`(double)NAN`, built by the glue the C's way); else the value |
| `type_tests(r, item)` | the ten `cJSON_Is*` | NULL: 0 for all ten. Else bit k of the result for function k: 0 `IsInvalid`, 1 `IsFalse`, 2 `IsTrue`, 3 `IsBool`, 4 `IsNull`, 5 `IsNumber`, 6 `IsString`, 7 `IsArray`, 8 `IsObject`, 9 `IsRaw`; each returns 1 or 0 (`cJSON_bool`). Bits above 9 are ignored |
| `version()` | `cJSON_Version()` | the bytes plus a NUL, in a static buffer the glue owns (the pointer is not compared, rule 1.4) |

The parse functions' `b` is the glue's `NodeBuild`; the read functions' `r` is the glue's `NodeRead`.

## The claimed set (amendment 1 (3))

At most these 23: the 22 C functions in the table with a core function, and `cJSON_GetErrorPtr` with the parse group.
`cJSON_Delete`, `cJSON_free`, `cJSON_malloc` and `cJSON_InitHooks` have no core function and stay the buyer's C; every
other function in cJSON.h stays the buyer's C too. A core function that returns `NotTranslated` on any probe call leaves
its C function(s) to the buyer's C; for `type_tests`, all ten `Is*` functions. The four parse functions and
`GetErrorPtr` share one error global (P-G1's error group): if some but not all four parse functions are claimed, the
group is split, its functions are NOT RUN, and RESULT is not PASS (A4).

## What the glue does not decide

Every value, node, string, count and position comes from the core. The glue adds only: the NULL answers above (the C's
own NULL checks), the pointer arithmetic `value + position`, the conversion of `true`/`false` to 1/0, and the
allocation through the C. A core that computes any of these differently from the C diverges at that call.
