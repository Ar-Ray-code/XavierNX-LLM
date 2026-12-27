#!/bin/bash
# monitor-power.sh <out-dir> [interval-ms] : record Jetson power rails (sudo tegrastats) on the coordinator and on
# VAL_NODES until interrupted (Ctrl-C / SIGTERM). One log per node, each line prefixed with the epoch time.
# Summarize with: python3 power_monitor/power_summary.py <out-dir>
# Needs passwordless sudo for tegrastats on every node. VAL_NODES defaults to WORKER_NODES + HOST_NODE from .env.
set -euo pipefail
o=$1; ms=${2:-100}
v=$(cd -- "$(dirname -- "$0")" && pwd)
source "$v/config.sh"
read -r -a nodes <<< "$VAL_NODES"
mkdir -p "$o"
# tegrastats prints one line per interval; prefix each with the node's epoch time (the built-in stamp has 1 s resolution)
[[ $ms =~ ^[1-9][0-9]*$ ]] || exit 2
record() {
  "$@" > >(while IFS= read -r line; do
    printf '%s %s\n' "$(date +%s.%N)" "$line"
  done > "$o/power-$id.log") 2> "$o/stderr-$id.log" &
  pids+=($!)
}
pids=()
stop() {
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
  wait
}
trap 'stop; exit 0' INT TERM
if command -v tegrastats >/dev/null; then
  id=00
  record sudo -n tegrastats --interval "$ms"
fi
for i in "${!nodes[@]}"; do
  printf -v id '%02d' "$((i+1))"
  # Closing this SSH session hangs up only its own remote pseudo-terminal.
  record ssh -n -tt -o BatchMode=yes "${nodes[$i]}" "exec sudo -n tegrastats --interval $ms"
  echo "$id ${nodes[$i]}" >> "$o/nodes.txt"
done
echo "recording power to $o (interval ${ms} ms); Ctrl-C to stop" >&2
wait
