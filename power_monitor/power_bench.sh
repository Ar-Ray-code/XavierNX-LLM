#!/bin/bash
# power_bench.sh <label> : measure power on the coordinator + VAL_NODES while the running server does
#   idle (30 s) -> prefill of a 15,360-token prompt (val/long_context.py) -> decode bench (bench/decode_bench.py)
# VAL_MODEL = model alias, VAL_URL (default http://127.0.0.1:8080), VAL_OUT = results root.
set -euo pipefail
label=$1
v=$(cd -- "$(dirname -- "$0")" && pwd)
source "$v/config.sh"
: "${VAL_MODEL:?set VAL_MODEL to the server model alias}"
export VAL_MODEL VAL_OUT=${VAL_OUT:-$v/results}
o=$VAL_OUT/power-$label; mkdir -p "$o"; : > "$o/phases.txt"
ENV_FILE=/dev/null "$v/monitor-power.sh" "$o" 100 & mon=$!
trap 'kill -TERM $mon 2>/dev/null; wait $mon 2>/dev/null || true' EXIT
sleep 5
phase() { local n=$1; shift; local s; s=$(date +%s.%N); "$@"; echo "$n $s $(date +%s.%N)" >> "$o/phases.txt"; }
phase idle sleep 30
phase prefill-15k python3 "$v/../llm_bench/qwen-nx/val/long_context.py" "$o/long" > "$o/long.log" 2>&1
phase decode python3 "$v/../llm_bench/qwen-nx/bench/decode_bench.py" --url "${VAL_URL:-http://127.0.0.1:8080}" --model "$VAL_MODEL" --out "$o/decode.json" > "$o/decode.log" 2>&1
kill -TERM $mon; wait $mon 2>/dev/null || true; trap - EXIT
python3 "$v/power_summary.py" "$o" --phases "$o/phases.txt"
