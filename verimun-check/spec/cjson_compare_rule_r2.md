DRAFT r1 (2026-12-05), for the reviewer. Not committed. No code, no runs. This is the "field rule" that the
reviewer's QB4 recommendation asks to have in writing before any BV1 code, and the per-library input spec of QB2
option (a). It is written only from the buyer-side upstream sources: `vendor-src/cjson/cJSON.h`, `cJSON.c` and
`README.md` (cJSON 1.7.19). No seller file (api.toml, abi.json, adapter.h, tree_abi.py, harness) was read for it.
Line references are to `vendor-src/cjson/cJSON.c` unless marked `h:` (cJSON.h) or `README:`.
Anything not settled is marked **OPEN**, with a recommendation where there is one.

# BV1: when did cJSON (C) and a replacement behave the SAME for one call?

## 0. Scope and model

**Two sides.** Side C is the buyer's cJSON built from the buyer's source. Side R is the replacement: either a whole
library exporting the same C ABI, or the B3 hybrid (the buyer's C with some functions replaced by the bundle's shim).
Both are called only through the prototypes in the buyer's `cJSON.h`.

**One process per side (recommended).** Both sides export the same symbol names, so they cannot share a process
without symbol interposition tricks. BV1 runs one worker process per side. Each worker links one side plus BV1's
own driver and BV1's own walker (section 2), executes the same call script, and emits a canonical, pointer-free
*observation record* after every call. The verifier compares records, never raw memory across processes.
This also keeps allocators apart (section 3) and turns a wild pointer in R into a crash of R's worker, which is
itself an observation.

**A "call" is a step in a script, not an isolated function call.** cJSON has global state (the error position,
`global_error`, :89-92; the allocator hooks, `global_hooks`, :186) and most of its API mutates trees the caller
holds. So a test case is a script: a sequence of API calls on *handles* (trees, buffers and strings the driver
holds). "The same for one call" means: given the two sides were in the same canonical state before step k,
the observation of step k is identical. A script stops at its first divergence.

**Observation of a step** (both sides, compared field by field):
1. the return value, canonicalised (section 1, pointer classes in 2.4);
2. every out-parameter written (`return_parse_end`);
3. the canonical snapshot of every live handle the driver holds (all roots, after the call), so mutations of
   argument trees are seen;
4. the bytes of every caller buffer the call may write (`cJSON_Minify`, `cJSON_PrintPreallocated`), plus guard
   bytes around them;
5. the global error position, read by the driver through `cJSON_GetErrorPtr` right after every Parse-family call
   (section 1.1), canonicalised as an offset;
6. the outcome class: returned / crashed (signal) / timed out / sanitizer report.

**Verdicts per step:** SAME; DIFFERENT (with the first differing field path); OUT_OF_DOMAIN (side C crashed, hung or
tripped ASan/UBSan on this input: the input is outside the C's defined behaviour and is excluded, not graded,
but counted and reported); INCONCLUSIVE (the BV1 worker itself failed). R crashing or timing out where C returned
is DIFFERENT. **OPEN:** the timeout for R relative to C (proposal: max(10 x C's time, 1 s) per step).

**Environment fixed by BV1 for both workers:** single thread; the "C" locale (the driver never calls `setlocale`);
the same hook state (default, or the same BV1 counting hooks); the same script and seed. The build flags of side C
are recorded (notably whether `ENABLE_LOCALES` is defined: on by default with CMake, CMakeLists.txt:273, absent in
the plain Makefile; and `CJSON_NESTING_LIMIT` / `CJSON_CIRCULAR_LIMIT`, h:136-144).

**Macros are not tested as functions.** `cJSON_SetIntValue`, `cJSON_SetNumberValue`, `cJSON_SetBoolValue` and
`cJSON_ArrayForEach` (h:281-296) compile into the caller. Only `cJSON_SetNumberHelper`, which
`cJSON_SetNumberValue` calls, is part of the ABI.

**Exported but undeclared:** side C also exports `cJSON_Duplicate_rec` (:2767 and :2774, non-static, no `CJSON_PUBLIC`,
not in the header). It is not part of the compared API. For B4 it is neither required of R nor a FAIL if R lacks it.
**OPEN:** should B4 list it as "C-only export, ignored"?

## 1. Observable result, per function

Notation: `bool` = `cJSON_bool` (an `int`). Every C function that returns `cJSON_bool` returns exactly 0 or 1
(the `true` macro is `(cJSON_bool)1`, :65; predicates return a comparison). **Rule:** `int` and `cJSON_bool`
returns compare as full `int` values (so R returning 2 for "true" is DIFFERENT). "Tree" = the canonical snapshot
of section 2. "Ptr class" = section 2.4.

### 1.1 Parsing

| Function | Observable result |
|---|---|
| `cJSON_Parse(value)` | returned tree or NULL; error offset afterwards |
| `cJSON_ParseWithLength(value, len)` | same |
| `cJSON_ParseWithOpts(value, &end, req_nul)` | tree or NULL; `*end` (if `end` non-NULL) as offset from `value`, or "not written"; error offset |
| `cJSON_ParseWithLengthOpts(value, len, &end, req_nul)` | same |
| `cJSON_GetErrorPtr()` | NULL, or an offset into the input of the last parse that set it |

Details the comparison relies on (all from :1126-1230):
- The error position is reset to NULL at the start of `ParseWithLengthOpts` (:1148-1149), so after a successful
  parse `cJSON_GetErrorPtr()` returns NULL (`NULL + 0`, :96).
- On failure with a non-NULL `value`, it is `value + position` where position is the parse offset, clamped to
  `length - 1` (:1196-1207). `*return_parse_end` gets the same pointer (:1209-1212).
- **`cJSON_Parse(NULL)` and `cJSON_ParseWithOpts(NULL, ...)` return before the reset** (:1130-1133). The error
  position keeps its previous value, and `*end` is not written. `ParseWithLength(NULL, n)` does reset it (to NULL).
  So GetErrorPtr is history-dependent; the script model above makes that comparable.
- `ParseWithLengthOpts(non-NULL, 0, ...)` fails with position 0: error = `value`, `*end = value` (:1151, :1196-1212).
- On success `*end` is set to the current offset, which may be `length - 1` rather than `length`
  (`buffer_skip_whitespace` steps back at the end, :1102-1105).
- **Canonical form of these pointers:** `("input", call_id, offset)` where offset = pointer minus the base of the
  input buffer that the driver passed in call `call_id` (each worker computes this from its own copy). NULL is
  `NULL`. "Not written" is detected by pre-filling `end` with a sentinel. A pointer outside every input the driver
  passed is `UNMAPPED` and is DIFFERENT. **OPEN:** whether the driver should call GetErrorPtr after every step
  (strongest) or only after parse steps (cheaper; recommended).

### 1.2 Printing

| Function | Observable result |
|---|---|
| `cJSON_Print(item)` | NULL, or the bytes of the returned C string up to its NUL |
| `cJSON_PrintUnformatted(item)` | same |
| `cJSON_PrintBuffered(item, prebuffer, fmt)` | same |
| `cJSON_PrintPreallocated(item, buf, len, fmt)` | the `int` return, and all bytes `buf[0..len)`, and the guard bytes after `buf[len-1]` (must be unchanged) |

Also observed: `item`'s tree is unchanged (printing takes `const cJSON*` except PrintPreallocated, which still must
not change it). The capacity of the returned allocation (PrintBuffered returns its whole working buffer, :1338,
not shrunk) is **not** compared.

### 1.3 Deleting and freeing

| Function | Observable result |
|---|---|
| `cJSON_Delete(item)` | no return. The handle is gone; with BV1's counting hooks installed, every block the tree owned was released through `free_fn`, and nothing it did not own was (section 3). Without hooks: no crash, and (under ASan/LSan in a separate leak run) no leak and no double free |
| `cJSON_free(ptr)` | as above for one block; `cJSON_free(NULL)` is a no-op |
| `cJSON_malloc(size)` | NULL vs non-NULL only; contents are uninitialised and not compared. With counting hooks: the block came from `malloc_fn` |

**OPEN:** `cJSON_malloc(0)`: glibc `malloc(0)` returns a unique non-NULL pointer; R might return NULL. Recommend:
compare NULL-ness strictly, with size 0 in the domain.

### 1.4 Read-only accessors and predicates

| Function | Observable result |
|---|---|
| `cJSON_Version()` | the bytes of the returned string (C: `"1.7.19"`, :124-130). Pointer not compared |
| `cJSON_GetArraySize(array)` | `int` (count of the `child`/`next` chain; also works on objects; NULL gives 0) |
| `cJSON_GetArrayItem(array, index)` | ptr class: NULL or the node at path `array/child[index]` |
| `cJSON_GetObjectItem(obj, key)` / `...CaseSensitive` | ptr class: NULL or the matching child node |
| `cJSON_HasObjectItem(obj, key)` | `int` |
| `cJSON_GetStringValue(item)` | NULL, or a pointer that must equal that side's `item->valuestring` (ptr class "field valuestring of node X") |
| `cJSON_GetNumberValue(item)` | `double`, compared as 64-bit pattern (section 2.2). Non-number gives C's `NAN` |
| `cJSON_IsInvalid/IsFalse/IsTrue/IsBool/IsNull/IsNumber/IsString/IsArray/IsObject/IsRaw(item)` | `int` |
| `cJSON_Compare(a, b, case_sensitive)` | `int` |

All of these must also leave every handle unchanged (the snapshot after the step equals the one before).

### 1.5 Constructors (all return a new tree owned by the caller, or NULL)

`cJSON_CreateNull`, `CreateTrue`, `CreateFalse`, `CreateBool(b)`, `CreateNumber(d)`, `CreateString(s)`,
`CreateRaw(s)`, `CreateArray`, `CreateObject`, `CreateStringReference(s)`, `CreateObjectReference(child)`,
`CreateArrayReference(child)`, `CreateIntArray(nums, n)`, `CreateFloatArray(nums, n)`, `CreateDoubleArray(nums, n)`,
`CreateStringArray(strs, n)`, `cJSON_Duplicate(item, recurse)`.

Observable: the returned tree (full field rule), including pointer classes for reference fields:
- `CreateStringReference(s)`: `valuestring` must be ptr class `("arg", step, 0)`, i.e. exactly `s` (:2533-2543).
- `CreateObjectReference(c)` / `CreateArrayReference(c)`: `child` must be exactly `c` (a known handle node), and the
  type has `cJSON_IsReference` (256) set (:2545-2564). The referenced tree is not walked through the reference
  (2.5) and must be unchanged.
- `CreateString(s)` / `CreateRaw(s)`: `valuestring` must be a fresh copy (ptr class "owned"), not `s`.
- `Duplicate`: the copy's root has `next`/`prev` NULL (h:258). The copy drops `cJSON_IsReference` but **keeps
  `cJSON_StringIsConst` and then shares the key pointer** (:2793-2806), so the copy's `string` is ptr class equal to
  the original's `string` when that bit is set, and "owned" otherwise. The source must be unchanged.

### 1.6 Tree mutators

For every function below, the observable is the return value **plus the snapshot of every live handle after the
call**, including the argument trees and any item that the call took ownership of or detached.

| Function | Return | Ownership after (C behaviour) |
|---|---|---|
| `cJSON_AddItemToArray(arr, item)` | `int` | 1: `arr` owns `item`. 0: caller keeps `item` |
| `cJSON_AddItemToObject(obj, key, item)` | `int` | as above; key copied, `StringIsConst` cleared (:2083-2091) |
| `cJSON_AddItemToObjectCS(obj, key, item)` | `int` | as above; key is `key` itself (ptr class "arg"), `StringIsConst` set |
| `cJSON_AddItemReferenceToArray(arr, item)` | `int` | a new reference node (memcpy of `item`, `string` NULL, `IsReference` set, :1991-2010) is owned by `arr`; `item` stays the caller's |
| `cJSON_AddItemReferenceToObject(obj, key, item)` | `int` | as above, with a copied key |
| `cJSON_Add{Null,True,False,Bool,Number,String,Raw,Object,Array}ToObject(obj, name[, v])` | ptr class: NULL or the new last child of `obj` | owned by `obj` |
| `cJSON_DetachItemViaPointer(parent, item)` | ptr class: NULL or `item` | caller owns the returned node; its `next`/`prev` are NULL (:2272-2274) |
| `cJSON_DetachItemFromArray(arr, i)` | ptr class | as above |
| `cJSON_DetachItemFromObject(obj, key)` / `...CaseSensitive` | ptr class | as above (non-CS uses case-insensitive lookup) |
| `cJSON_DeleteItemFromArray(arr, i)`, `DeleteItemFromObject(obj, key)`, `...CaseSensitive` | none | detached node freed |
| `cJSON_InsertItemInArray(arr, i, item)` | `int` | 1: `arr` owns `item`. Index past the end appends (:2329-2333) |
| `cJSON_ReplaceItemViaPointer(parent, item, repl)` | `int` | 1: `item` freed, `parent` owns `repl`; `repl == item` returns 1 and changes nothing (:2360-2363) |
| `cJSON_ReplaceItemInArray(arr, i, repl)` | `int` | as above |
| `cJSON_ReplaceItemInObject(obj, key, repl)` / `...CaseSensitive` | `int` | as above. **On failure `repl` is still modified**: its key is replaced by a copy of `key` and `StringIsConst` cleared before the lookup (:2412-2433). The snapshot of `repl` after a 0 return is compared |
| `cJSON_SetValuestring(obj, s)` | NULL, or a pointer that must equal that side's `obj->valuestring` after the call | old string freed if a new one was allocated. In-place vs new buffer is **not** compared (allocation strategy) |
| `cJSON_SetNumberHelper(obj, d)` | `double` (bit pattern) | `obj->valuedouble` and `valueint` updated (:411-428) |

### 1.7 Global configuration and in-place text

| Function | Observable result |
|---|---|
| `cJSON_InitHooks(hooks)` | no return. Afterwards: every allocation of a later call goes through `hooks->malloc_fn` (or `malloc` if NULL), every release through `free_fn` (or `free`), and no block is released that did not come from the active allocator. `InitHooks(NULL)` restores malloc/free/realloc (:209-239) |
| `cJSON_Minify(json)` | no return. The bytes `json[0..n]` where `n = strlen(original)` (the result is NUL-terminated at or before `n`; bytes between the new NUL and `n` keep their old values and **are compared**), plus guard bytes after `n` (unchanged) |

Allocation *counts and sizes* are not compared (they are an implementation strategy: e.g. C uses `realloc` only
when both hooks are the defaults, :233-238, and copies otherwise). Only the hook *discipline* above is.

## 2. The tree field rule (for every `cJSON*` the comparison reads)

### 2.1 Layout

The walker reads `struct cJSON` with the layout from the buyer's header (h:103-123), computed by the compiler that
builds BV1's driver against that header (`offsetof`, not hard-coded). On LP64: `next` 0, `prev` 8, `child` 16,
`type` 24, `valuestring` 32, `valueint` 40, `valuedouble` 48, `string` 56, size 64. Padding bytes (28-31, 44-47)
are **not** compared.

### 2.2 Per node, compared

| Field | Rule | Why |
|---|---|---|
| `type` | the full `int`, all bits: the low byte (type tag), `cJSON_IsReference` (256), `cJSON_StringIsConst` (512), and any other bit | the flag bits change `cJSON_Delete`'s behaviour (:257-271) and which pointers a caller may free or write; the low byte drives every `Is*` and the printer |
| `valuestring` | NULL vs non-NULL; if non-NULL, the bytes up to and including the first NUL; plus its ptr class | strings are NUL-terminated in the API (README: Zero Character); bytes after the NUL are unreachable through any public function and the allocation size is unknown |
| `valueint` | exact `int`, for **every** node type | public field; e.g. parsing `true` sets `valueint = 1` (:1389) but `cJSON_CreateTrue` leaves 0 (:2457-2466). A replacement must match both |
| `valuedouble` | exact 64-bit pattern (`memcpy` to `uint64_t`), for every node type. `-0.0` differs from `+0.0`. NaN compares by its bits, sign and payload included | there is no tolerance in the struct: a value that prints the same but has a different bit pattern is a different value (and `cJSON_Compare` would notice at its own tolerance). See 2.6 and OPEN-N1 |
| `string` (key) | NULL vs non-NULL; bytes up to the NUL; plus ptr class | as for `valuestring`; `StringIsConst` keys must alias the caller's string |
| `child` | NULL vs non-NULL; if non-NULL and the node is not a reference, recurse; if `IsReference`, its ptr class only (2.5) | |
| sibling order | the `child -> next -> next ...` chain is compared as an ordered list, position by position, including duplicate keys | order is observable through GetArrayItem, printing and duplicate-key lookup ("first match", README: Duplicate Object Members) |
| `next` of the last sibling | must be NULL | end of chain |
| `prev` | compared **structurally**, as a ptr class (2.4): for the first child, it must be the last sibling (or itself when it is the only child); for every other child, the previous sibling; for a root or a detached/duplicated node, NULL unless C has otherwise | `prev` is not dead data: `add_item_to_array` appends at `child->prev` (:2031-2039), Detach and Replace read and rewrite it (:2243-2400). A replacement that leaves `prev` wrong passes a single read-back but diverges on the next append. Comparing it as a position, not as a value, makes it comparable across processes |
| `next`/`prev` of a returned root | ptr class (usually NULL) | e.g. `Detach` must clear both |

### 2.3 Not compared

- Raw pointer values of any field (addresses differ between processes and allocators).
- Padding bytes; bytes past the first NUL of `valuestring`/`string`; allocation capacities.
- Whether a string or node was reused in place or reallocated (e.g. `cJSON_SetValuestring`'s in-place path,
  :447-455), except where the contract names the pointer (references, `StringIsConst` keys, GetStringValue).
- Allocation counts, sizes and order.

### 2.4 Pointer classes (how a pointer is compared across processes)

Every pointer the walker meets, or a function returns, is mapped to one of:
- `NULL`;
- `node(root_id, path)`: a node reachable from a live handle by a `child`/`next` path, or `self`, or
  `sibling(i)` within the current chain (used for `prev`);
- `arg(step, arg_index, offset)`: inside a buffer or string the driver passed as an argument at some step
  (references, `StringIsConst` keys, parse end/error pointers);
- `field(node, valuestring|string)`: equal to that node's own string field (GetStringValue, SetValuestring);
- `owned`: a heap pointer not equal to any of the above (fresh copies; their bytes are compared, not the address);
- `UNMAPPED`: none of the above where the rule requires one of the named classes.

Two pointers compare equal iff their classes and class parameters are equal. `UNMAPPED` on either side is DIFFERENT.
**OPEN:** for `valuestring`/`string` of non-reference, non-const nodes, the rule is "class `owned` and bytes
equal". If R shared one buffer between two nodes (both `owned`, same address), C never does; detect by checking that
every `owned` pointer in a snapshot is distinct? Recommend yes (it is cheap and catches a double-free in waiting).

### 2.5 Walking safely

- **References are not walked through.** A node with `IsReference` has its `child` (and `valuestring`) compared
  by ptr class only. Reason: references are how legal cJSON trees get sharing and cycles
  (`cJSON_AddItemReferenceToArray(a, a)` makes a node whose `child` is `a->child`); the referenced tree is compared
  where it is owned.
- **Visited set:** every node address is recorded per snapshot. Meeting an address twice through owning links
  (non-reference `child`/`next`) is a cycle and is recorded as the observation `CYCLE(path)`. On side C that makes the
  script OUT_OF_DOMAIN (only API misuse produces it); on side R alone it is DIFFERENT.
- **Bounds:** depth limit `CJSON_CIRCULAR_LIMIT + 1` (10001), node budget per snapshot (OPEN, proposal 1,000,000),
  string read limit per field (OPEN, proposal 16 MiB, read with a bounded `strnlen`). Exceeding a bound is the
  observation `BOUND(path)`; DIFFERENT unless both sides hit the same bound at the same path.
- **Wild pointers:** the walker runs in the side's own worker; a fault is that side's crash (section 0).
  **OPEN:** whether the walker should first check each pointer against the worker's known heap ranges (via the
  counting hooks) to report "pointer not from the allocator" instead of a crash. Recommend yes when hooks are on.
- **Recursion:** the walker iterates with an explicit stack, so a 10,000-deep legal tree cannot overflow it.

### 2.6 Numbers in trees: why bits, not a tolerance

Both sides receive identical inputs, and cJSON's number paths are deterministic functions of them: `strtod` of the
same digits (:378), saturating `int` conversion (:395-407, :2490-2514), straight copies (Duplicate :2789-2790).
A tolerance would hide a real translation bug (e.g. R using a different decimal-to-binary routine that is off by one
ulp on some inputs). So `valuedouble` is compared by bits. The only tolerance in cJSON is inside the C itself
(`compare_double`, :584-589, used by the printer and `cJSON_Compare`), and R must reproduce that, since its effects
show up in printed bytes and in `cJSON_Compare`'s return.

## 3. Ownership, lifetime, and how BV1 frees

Who owns what (from h:152, h:212-218, h:256-258, README:225-272 and the code cited in 1.6):
- Trees returned by Parse*, Create*, Duplicate, Detach*: caller; free with `cJSON_Delete`.
- Strings returned by Print, PrintUnformatted, PrintBuffered: caller; free with `cJSON_free` (or `free`/`free_fn`,
  h:152).
- PrintPreallocated, Minify: the caller's own buffer; nothing allocated.
- Borrowed, never freed by the caller: GetArrayItem, GetObjectItem*, GetStringValue, Version, GetErrorPtr, and the
  return of Add*ToObject and SetValuestring.
- On a 0/NULL return from Add*/Insert/Replace*, ownership of the item stays with the caller (C frees nothing it was
  given, except Add*ToObject's own temporary item, :2135-2241).
- On success of Replace*, the replaced item is freed by the library (:2395-2397): its handle becomes invalid.
- `cJSON_Delete` never frees what a reference points to, nor a `StringIsConst` key (:257-271). So the driver keeps
  every buffer passed to `CreateStringReference`, `AddItemToObjectCS`, and every tree passed to `Create*Reference`
  / `AddItemReference*`, alive until all reference nodes to it are deleted. The driver allocates such strings in an
  arena it frees at the end of the script.

How BV1 frees, without mixing allocators:
- Each worker frees its side's results only with **its own side's** `cJSON_Delete` / `cJSON_free`, in its own
  process. Nothing allocated by one side is ever passed to the other (they are separate processes; the observation
  records hold no pointers).
- After a Replace/Delete/ownership transfer, the driver drops the affected handles; it never touches a freed node.
- At script end, the driver deletes every handle it still owns, then frees its arenas. With counting hooks on, the
  balance (blocks allocated through `malloc_fn` minus released through `free_fn`) must be zero on R wherever it is
  zero on C. A difference is DIFFERENT (a leak or an extra free). With hooks off, a separate ASan+LSan run of R's
  worker reports leaks and double frees.
- **Allocator contract check (OPEN, recommend yes, as its own small test):** with default hooks, h:152 allows the
  caller to free Print results with plain `free`. So a test frees R's Print/PrintUnformatted/PrintBuffered results
  with libc `free`, and checks (under ASan) that it is valid. Likewise, with BV1's hooks installed, every block R
  hands back must have come from `malloc_fn`.
- **Hybrid caveat (OPEN, important for B3):** in the hybrid, C and R functions share one process. Then a tree made by
  an R function is freed by C's `cJSON_Delete` (or the reverse) unless Delete is also R. This is correct only if R
  allocates through the C's active hooks (the same `malloc`/`free`, or `cJSON_malloc`). BV1 should test it rather
  than assume: the hybrid worker runs the scripts unchanged, and ASan catches a mismatched free. See also 5.9 on the
  split of global state.

## 4. Input domains (from the header and the C, independent of any seller description)

General rules for every function:
- `const char*` parameters are NUL-terminated strings unless stated. The driver owns them, places them in arenas with
  guard bytes, and never passes read-only memory to a function that writes.
- `cJSON*` parameters are NULL or a handle the driver holds (a root, or a node reached from a root by the API, e.g.
  GetArrayItem). Never a freed node, never a node from the other side.
- Trees are built only through the API (no hand-written struct fields), so the invariants of 2.2 hold on entry.
  Excluded as misuse (UB or corruption in C): adding an item that is already in a list, adding a node to its own
  descendant, passing to Detach/ReplaceViaPointer an `item` that is not a child of `parent`, mixing hook states
  across a tree's lifetime (create under one allocator, delete under another).
- Every NULL pointer argument is in the domain where the C checks it (listed below); elsewhere NULL is excluded.

| Function(s) | Domain |
|---|---|
| `Parse(value)`, `ParseWithOpts(value, end, req)` | `value`: NULL or a NUL-terminated byte string, any bytes (invalid UTF-8, BOM, control bytes, deep nesting up to and past 1000). `end`: NULL or a driver out-slot. `req`: `int`, 0, 1 and other values (C tests only non-zero) |
| `ParseWithLength(value, len)`, `ParseWithLengthOpts(value, len, end, req)` | `value`: NULL or a buffer of at least `len` readable bytes, **not necessarily NUL-terminated** (the driver allocates exactly `len` bytes followed by an unreadable guard page, to catch over-reads). `len`: `size_t`, including 0 and lengths that cut a token |
| `GetErrorPtr()` | none |
| `Print`, `PrintUnformatted(item)` | NULL or a handle (any type, including `Raw` with arbitrary text, strings with control bytes and bytes >= 0x80, numbers incl. NaN, +-inf, -0.0, subnormals, values near INT_MIN/INT_MAX) |
| `PrintBuffered(item, prebuffer, fmt)` | `prebuffer`: `int`, negative (C returns NULL, :1316), 0, small, large (bounded by memory; OPEN cap); `fmt`: `int` |
| `PrintPreallocated(item, buf, len, fmt)` | `buf`: NULL or a writable buffer of exactly `len` bytes plus guards, pre-filled with a canary; `len`: `int`, negative, 0, and every length around the exact printed size (size-2 ... size+6) |
| `Delete(item)` | NULL or an owned root handle (or a detached node) |
| `GetArraySize(a)` | NULL or any handle (arrays, objects, scalars) |
| `GetArrayItem(a, i)` | NULL or handle; `i`: `int`, negative, in range, size, past the end |
| `GetObjectItem*`, `HasObjectItem(o, k)` | `o`: NULL or handle (objects, arrays, scalars); `k`: NULL or string, including case variants, non-ASCII bytes, and duplicate keys |
| `GetStringValue`, `GetNumberValue`, all `Is*` | NULL or any handle |
| `CreateNull/True/False/Array/Object()` | none |
| `CreateBool(b)` | `int`, 0, 1, other |
| `CreateNumber(d)` | any `double` bit pattern incl. NaN (see OPEN-N1), +-inf, +-0, subnormals, +-2^31 boundaries |
| `CreateString(s)`, `CreateRaw(s)` | NULL (C: `strdup` gives NULL, returns NULL, :2516-2531) or a string |
| `CreateStringReference(s)` | NULL or a string the driver keeps alive |
| `CreateObjectReference(c)`, `CreateArrayReference(c)` | NULL or a handle node (kept alive); note C does not check the type of `c` |
| `CreateIntArray/FloatArray/DoubleArray(nums, n)` | `nums`: NULL or an array of at least `n` elements; `n`: `int`, negative, 0, positive (h:221: `n` must not exceed the array) |
| `CreateStringArray(strs, n)` | `strs`: NULL or `n` string pointers; elements NULL are in the domain (C: CreateString(NULL) fails, the whole array is deleted, returns NULL) |
| `AddItemToArray(a, it)`, `InsertItemInArray(a, i, it)` | `a`, `it`: NULL or handles, `it` a free root (not in any list); `a == it` allowed (C returns 0); `i` negative, in range, past the end |
| `AddItemToObject*(o, k, it)`, `AddItemReference*` | as above; `k` NULL or string (CS: kept alive); `it` may already have a key (C replaces it, frees the old unless const) |
| `Add<T>ToObject(o, name[, v])` | `o`: NULL or handle (C does not check that `o` is an object); `name`: NULL or string; `v` per type |
| `DetachItemViaPointer(p, it)` | `p`: NULL or handle; `it`: NULL or a child of `p` |
| `DetachItemFromArray / DeleteItemFromArray(a, i)` | `a`: NULL or handle; `i` any `int` |
| `Detach/DeleteItemFromObject*(o, k)` | `o`: NULL or handle; `k`: NULL or string |
| `ReplaceItemViaPointer(p, it, r)` | `p` NULL or handle; `it` NULL or a child of `p`; `r` NULL, a free root, or `it` itself |
| `ReplaceItemInArray(a, i, r)`, `ReplaceItemInObject*(o, k, r)` | as above with index or key; `r` free root or NULL |
| `Duplicate(item, recurse)` | NULL or handle (incl. references and const keys); `recurse`: `int` |
| `Compare(a, b, cs)` | each NULL or handle; `a == b` allowed; `cs`: `int` |
| `Minify(json)` | NULL or a writable NUL-terminated buffer with guards (comments, strings with escapes, unterminated strings/comments) |
| `SetValuestring(o, s)` | `o`: NULL or handle (strings, references, other types); `s`: NULL, shorter, equal, longer, and overlapping `o->valuestring` (C rejects overlap when not longer, :447-451) |
| `SetNumberHelper(o, d)` | `o`: a handle (C does not check NULL; NULL is excluded); `d` as for CreateNumber |
| `InitHooks(h)` | NULL, or BV1's own hooks struct with each of `malloc_fn`/`free_fn` NULL or BV1's counting functions. Called only when no cJSON allocation is live |
| `malloc(size)`, `free(p)` | `size`: 0, small, large (OPEN cap); `p`: NULL or a block from `cJSON_malloc` on the same side |
| `Version()` | none |

## 5. C behaviours the comparison must treat carefully

**5.1 Printing doubles** (`print_number`, :591-659). In order: NaN or +-inf prints `null`; if
`d == (double)valueint` it prints `"%d"` of `valueint` (so `-0.0` prints `0`, and `1e9` prints `1000000000`);
otherwise `"%1.15g"`, then `sscanf("%lg")` back, and if `compare_double` (relative `DBL_EPSILON`) fails,
`"%1.17g"`. Consequences: the 15-digit form is accepted even when it does not round-trip exactly (within about
one or two ulp), so the printed text is not a function of the value alone "rounded correctly"; R must reproduce
glibc's `%g` exactly (exponent form `1e+300`, at least two exponent digits, trailing-zero removal) and that
tolerance. The printed bytes are compared exactly; a 15- vs 17-digit difference is DIFFERENT.

**5.2 Locale.** With `ENABLE_LOCALES` (CMake default), both parse and print use `localeconv()->decimal_point`
(:279-287, :372-382, :640-650), and case-insensitive lookup uses `tolower` (:145). BV1 runs only in the "C" locale.
**OPEN:** test a non-"C" locale (e.g. `de_DE`, decimal comma)? Recommend not in v1; record the flag.

**5.3 Parse leniencies R must copy** (each is a C behaviour, not a bug for BV1 to judge): any byte <= 0x20 is
whitespace (:1097); a UTF-8 BOM is skipped only if at least 5 bytes are readable (:1118); numbers start only with
`-` or a digit, then whatever `strtod` accepts from the run of `[0-9+-eE.]` (leading zeros, `1.`, `1e5`; :329-390);
`\u` with non-hex digits decodes as code point 0 (`parse_hex4` returns 0, :681-684) and `\u0000` embeds a NUL that
truncates the visible string; raw control bytes inside strings are accepted; invalid UTF-8 passes through; lone low
surrogates fail, lone high surrogates fail (:717-747); nesting depth over `CJSON_NESTING_LIMIT` fails (:1497, :1657).
The C's `README` says number literals are limited to 63 characters; this version allocates the temporary
dynamically (:357) and has no such limit. The code governs.

**5.4 Error position values** are part of the result (1.1), including the clamp to `length - 1` and the
`Parse(NULL)` no-reset quirk.

**5.5 `cJSON_Minify` is in place** (:2909-2955): never writes past the original NUL; leaves the old bytes between
the new NUL and the old end; drops a lone `/` that does not start a comment; skips `//...\n` (newline included) and
`/*...*/` (unterminated: to the end); inside strings it treats `\"` as escaped even after an escaped backslash
(`"a\\"` keeps the string open). The whole original extent is compared (1.7).

**5.6 Buffer-size APIs.** `PrintPreallocated` needs more than the exact size: `ensure` requires
`offset + needed + 1 <= length` (:507-511) and several callers ask one byte more than they write, hence h:168's
"allocate 5 bytes more". The exact failure boundary is part of the contract; BV1 sweeps `len` around the printed
size. On failure the buffer may hold partial output. **OPEN:** compare partial output on a 0 return strictly
(recommended, the bytes are visible to the caller), or only the return value? `PrintBuffered` with
`prebuffer` 0 calls `malloc(0)` then grows (:1319-1324).

**5.7 Number conversions that are UB in C.** `CreateNumber`, `parse_number` and `SetNumberHelper` compute
`(int)number` for values strictly between `INT_MIN` and `INT_MAX`; NaN fails both saturation tests and reaches
`(int)NaN` (:2499-2510, :413-425), which is undefined in C. On x86-64 the C typically yields `INT_MIN`
(`cvttsd2si`), while Rust's `as i32` yields 0. **OPEN-N1:** treat NaN inputs to these three as OUT_OF_DOMAIN for
`valueint` (recommended: compare every other field, and report a `valueint` mismatch on NaN as a separate,
labelled "C UB" class, not a FAIL), or compare against whatever the buyer's C produced. The same class should cover
NaN payloads, which C passes through unchanged; R's moves of `f64` also preserve them on x86-64, so a payload
difference is reported as DIFFERENT. `GetNumberValue` on a non-number returns C's `NAN` (:109-117); its bit pattern
(normally `0x7ff8000000000000` on glibc/x86-64) is compared.

**5.8 `cJSON_Compare` quirks** (:3057-3180): `a == b` returns 1 before comparing values (so a NaN compares equal to
itself but not to another NaN; `inf` vs another `inf` is 0, because `inf - inf` is NaN); numbers use
`compare_double`; objects are compared both ways by key lookup (duplicate keys, case sensitivity per `cs`);
`Invalid` types return 0. BV1 compares the returned `int`; it never uses `cJSON_Compare` as its own equality.

**5.9 Global state and the hybrid.** `global_error` (Parse*, GetErrorPtr) and `global_hooks` (InitHooks, every
allocating function, `cJSON_malloc`/`cJSON_free`, `cJSON_Delete`) are per-library statics. In a whole-library
replacement both live in R. In the B3 hybrid, if Parse is R but GetErrorPtr is C (or InitHooks is C but CreateString
is R), they read different globals and the hybrid fails the error-offset or hook-discipline checks above, which is
correct: the buyer would see the same. **OPEN (for the reviewer and B3):** require that a bundle translates each
coupled group together ({Parse*, GetErrorPtr}; {InitHooks, malloc, free, Delete and every allocator user}), and
report a split group as a named FAIL before running, or just let the scripts find it? Recommend: a named check,
plus the scripts.

**5.10 Lookup quirks.** `GetObjectItemCaseSensitive` stops at the first child whose key is NULL (so on an array it
returns NULL even if a later element has a key); the case-insensitive version skips NULL keys (:1936-1966). Both
return the first match among duplicates. `HasObjectItem` and `DetachItemFromObject` / `DeleteItemFromObject` /
`ReplaceItemInObject` (non-CS) are case-insensitive. `tolower` is ASCII-only in the "C" locale.

**5.11 Silent no-ops on corrupt input.** `add_item_to_array` returns 1 without linking when `child->prev` is NULL
(:2031-2039); `InsertItemInArray` returns 0 on such an item (:2335-2338). Only reachable through hand-built
trees, which are out of the domain (section 4).

**5.12 Recursion limits.** Parse stops at depth 1000; Duplicate fails past depth 10000 (:2821-2823); Print, Delete
and Compare recurse without a limit, so a very deep tree built by the API can overflow C's stack. The domain caps
API-built depth (OPEN: proposal 2,000, above the parse limit and well below stack risk), and a C stack overflow is
OUT_OF_DOMAIN.

**5.13 Allocation failure.** Every function has a NULL-on-OOM path. Testing it means injecting failures at the k-th
allocation, and the k differs legitimately between implementations. **OPEN:** recommend out of scope for v1; at
most, a separate check that with a hook that always fails, every allocating function returns NULL/0 on both sides
without a crash or a leak.

**5.14 Thread safety** is not tested (README: Thread Safety). Single thread only.

## 6. OPEN items, collected

| # | Question | Recommendation |
|---|---|---|
| O1 | R timeout relative to C | max(10 x C, 1 s) per step |
| O2 | GetErrorPtr read after every step or after parse steps only | after parse steps |
| O3 | `cJSON_Duplicate_rec` in B4 | list as "C-only export, ignored" |
| O4 | `cJSON_malloc(0)` NULL-ness | compare strictly |
| O5 | distinct `owned` pointers within a snapshot | check |
| O6 | node budget / string limit / depth cap / size caps | 1,000,000 nodes; 16 MiB; depth 2,000; set from the dev run of QB12 |
| O7 | heap-range check before dereferencing (with hooks) | yes |
| O8 | allocator contract test (free Print results with libc `free`) | yes, separate small test |
| O9 | hybrid cross-allocator frees | let ASan in the hybrid worker find them |
| O10 | non-"C" locale | not in v1 |
| O11 | PrintPreallocated partial output on failure | compare strictly |
| N1 | `valueint` from NaN (C UB) and NaN payloads | separate "C UB" class for `valueint`; payload strict |
| O12 | coupled groups split across C and R in the hybrid | named pre-check plus scripts |
| O13 | allocation-failure testing | out of v1 |

## Amendments (Mopus, 2026-12-05, after Wopus's comments)
- A1 (O10 vs RD4-5): v1 compares under the C locale. In addition, one comma-decimal LC_NUMERIC run (e.g. de_DE.UTF-8,
  if installed; recorded which) is made for every case and recorded only, not graded; a difference is reported in the
  report's "does not cover" section, not as a FAIL. Grading under a non-C locale is a later version.
- A2 (O13): allocation-failure injection is not done in v1. RD4-5's counting hooks only count allocations and frees and
  compare their balance; they never make an allocation fail.
- A3 (O1): the timeout max(10 × C's time, 1 s) applies to each hybrid run separately (RD4-9 runs each case twice).
- A4 (P-G1): a coupled group split between Rust and C gives NOT RUN for that group's functions, and the overall RESULT
  is not PASS (fail-closed).

## r2: every OPEN item decided (Mopus, 2026-12-09, for BV1 r4's commit)
Each item takes the recommendation in section 6, as amended by A1-A4. Nothing in sections 0-5 is reworded; where a
section says **OPEN**, this list is the answer, and the walker implements it:
- O1: R's timeout is max(10 × C's time, 1 s) per step, per hybrid run (A3).
- O2: cJSON_GetErrorPtr is read after Parse-family steps only.
- O3: `cJSON_Duplicate_rec` is listed by B4 as "C-only export, ignored": neither required of R nor a FAIL.
- O4: the NULL-ness of `cJSON_malloc(0)` is compared strictly.
- O5: distinct `owned` pointers within one snapshot are checked; a shared one is DIFFERENT.
- O6: caps are 1,000,000 nodes, 16 MiB per string, depth 2,000; the dev run of QB12 may lower them, never raise
  them, and the values used are written into BV1's text before its commit.
- O7: every pointer is checked against the worker's known heap ranges before the walker dereferences it.
- O8: the allocator contract (Print results freed with libc `free`) is one separate small test.
- O9: cross-allocator frees in the hybrid are left to ASan in the hybrid worker; an ASan report is DIFFERENT.
- O10: graded under the "C" locale only; one comma-decimal run recorded, not graded (A1).
- O11: PrintPreallocated's partial output on a 0 return is compared strictly.
- N1: `valueint` from a NaN is its own "C UB" class (OUT_OF_DOMAIN for that field only); NaN payload bits are
  compared strictly everywhere else.
- O12: a coupled group split between C and R is NOT RUN for its functions, and RESULT is not PASS (A4, P-G1).
- O13: no allocation-failure injection in v1 (A2).
The other inline OPEN lines (section 1's B4 note, section 5's B3 note) are answered by O3 and O12.
