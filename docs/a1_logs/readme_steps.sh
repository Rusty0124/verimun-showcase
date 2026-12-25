#!/bin/bash
# The README's "Before you start" steps, verbatim, then the two scripts. Run as the container's ordinary user.
# Only step 3 differs: the repository is cloned from a git bundle of branch a1-first-run (mounted at /acc), not GitHub.
# MODE=full: steps 1-4, break-it.sh, check-sample.sh. MODE=breakit: steps 1-4, break-it.sh. MODE=missing: as breakit, but step 2 skips llvm-tools.
set -u
ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
run() { echo; echo "[$(ts)] \$ $*"; local t0=$(date +%s); eval "$@"; local rc=$?; echo "[$(ts)] exit $rc after $(( $(date +%s) - t0 )) s: $*"; return $rc; }
cd "$HOME"
echo "[$(ts)] MODE=$MODE; user $(id -un); $(. /etc/os-release; echo "$PRETTY_NAME"); $(nproc) CPUs; $(awk '/MemTotal/{printf "%.1f GiB", $2/1048576}' /proc/meminfo)"
# step 1
run "sudo apt update" > /dev/null
run "sudo apt install -y git curl ca-certificates python3 bubblewrap util-linux binutils gcc clang libclang-rt-18-dev llvm" | grep -v "^\(Get\|Selecting\|Preparing\|Unpacking\|Setting up\|Processing\|Reading\|Building\|Fetched\|  \)" 
# step 2
run "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y" 2>&1 | grep -v "^\s*$" | tail -5
run '. "$HOME/.cargo/env"'
if [ "$MODE" != missing ]; then run "rustup component add llvm-tools"; else echo "[$(ts)] (MODE=missing: rustup component add llvm-tools is skipped)"; fi
# step 3
run "git clone --branch a1-first-run /acc/a1.bundle verimun-showcase"
run "cd verimun-showcase"
run "git log --oneline -1"
echo "[$(ts)] versions: $(rustc -V); $(cargo -V); $(clang --version | head -1); $(gcc --version | head -1); $(bwrap --version); $(python3 -V)"
# step 4
run "tools/preflight.sh"
echo "PREFLIGHT_EXIT=$?"
run "./break-it.sh" > "$HOME/break-it.out" 2>&1
echo "BREAK_IT_EXIT=$(grep -o 'exit [0-9]* after [0-9]* s: ./break-it.sh' "$HOME/break-it.out" | head -1)"
cat "$HOME/break-it.out"
if [ "$MODE" = full ]; then
  run "./check-sample.sh" > "$HOME/check-sample.out" 2>&1
  cat "$HOME/check-sample.out"
fi
echo "[$(ts)] done"
