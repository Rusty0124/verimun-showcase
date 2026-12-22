#!/usr/bin/env bash
# stb_image zlib + PNG: the run of record (tools/stb/stb_run_of_record.py; the run-of-record script text r2 and the
# amendment r3, accepted). Usage: tools/stb/stb_run_of_record.sh <new run dir> <core.tar> <core_SHA256SUMS> <blind patch> [--dry] [--rehearsal <test commitment file>]
cd "$(dirname "$0")/../.." || exit 2
exec python3 -I -B tools/stb/stb_run_of_record.py "$@"
