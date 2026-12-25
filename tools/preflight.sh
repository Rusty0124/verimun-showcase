#!/usr/bin/env bash
# The preflight: checks every tool and version verimun-check's cJSON check needs (check-sample.sh, break-it.sh), and
# for each one that is missing prints the command that installs it on Ubuntu 24.04. It changes nothing.
# Exit 0 when everything is there, 4 when something is missing (an environment problem, not a result).
set -u
cd "$(dirname "$0")/.."
if ! command -v python3 >/dev/null 2>&1; then
  echo "preflight: MISSING Python 3"
  echo "  fix: sudo apt install python3"
  echo "preflight: 1 missing; environment problem, not a result. Install the above, then run again."
  exit 4
fi
exec python3 -I verimun-check/bin/verimun-check preflight
