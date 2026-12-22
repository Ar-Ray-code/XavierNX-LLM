#!/bin/bash
# monitor-power.sh <out-dir> [interval-ms] : record Jetson power rails (sudo tegrastats) on the coordinator and on
# VAL_NODES until interrupted (Ctrl-C / SIGTERM). One log per node, each line prefixed with the epoch time.
# Summarize with: python3 val/power_summary.py <out-dir>
# Needs passwordless sudo for tegrastats on every node. VAL_NODES defaults to WORKER_NODES + HOST_NODE from .env.
set -euo pipefail
o=$1; ms=${2:-100}
v=$(cd -- "$(dirname -- "$0")" && pwd)
if [ -z "${VAL_NODES:-}" ]; then
  env_file=${ENV_FILE:-$v/../.env}
  [ -f "$env_file" ] || { echo "set VAL_NODES or create $env_file" >&2; exit 1; }
  # shellcheck source=/dev/null
  VAL_NODES=$(source "$env_file"; for n in $WORKER_NODES $HOST_NODE; do case $n in *@*) printf '%s ' "$n" ;; *) printf '%s@%s ' "$NODE_USER" "$n" ;; esac; done)
fi
read -r -a nodes <<< "$VAL_NODES"
mkdir -p "$o"
# tegrastats prints one line per interval; prefix each with the node's epoch time (the built-in stamp has 1 s resolution)
rec="sudo -n tegrastats --interval $ms | while IFS= read -r l; do printf '%s %s\n' \"\$(date +%s.%N)\" \"\$l\"; done"
pids=()
if command -v tegrastats >/dev/null; then bash -c "$rec" > "$o/power-00.log" 2>&1 & pids+=($!); fi
for i in "${!nodes[@]}"; do
  ssh -tt -o BatchMode=yes "${nodes[$i]}" "$rec" > "$o/power-0$((i+1)).log" 2>&1 < /dev/null & pids+=($!)
  echo "0$((i+1)) ${nodes[$i]}" >> "$o/nodes.txt"
done
stop() {
  for n in "${nodes[@]}"; do ssh -n -o BatchMode=yes "$n" 'sudo -n pkill -x tegrastats' 2>/dev/null || true; done
  command -v tegrastats >/dev/null && sudo -n pkill -x tegrastats 2>/dev/null || true
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
}
trap 'stop; exit 0' INT TERM
echo "recording power to $o (interval ${ms} ms); Ctrl-C to stop" >&2
wait
