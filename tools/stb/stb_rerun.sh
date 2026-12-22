#!/usr/bin/env bash
# stb_image zlib + PNG: a rerun of the check from the client bundle, never of record (tools/stb/stb_rerun.py).
# Usage: tools/stb/stb_rerun.sh <new run dir> <bundle dir> [--dry]
exec python3 -I -B "$(dirname "$0")/stb_rerun.py" "$@"
