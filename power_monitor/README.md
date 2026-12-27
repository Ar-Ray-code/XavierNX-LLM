# Jetson power monitor

Run from this directory on the coordinator with Bash, Python 3 and synchronized node clocks.
Copy `.env.example` to `.env` and replace all angle-bracket values. Use space-separated
SSH hosts for the workers. Individual `user@host` entries override NODE_USER.
Only source trusted configuration files. For a forwarded API use `http://127.0.0.1:8080`.

Each remote node needs key-based SSH and passwordless sudo for tegrastats.
The coordinator is recorded as 00 if tegrastats is installed locally.

Use a new output directory or label for every run.

```bash
./monitor-power.sh results/sample 100  # stop with Ctrl-C
python3 power_summary.py results/sample
./power_bench.sh run01
```

The benchmark needs a running llama-server with enough context for a 15,360-token
prompt plus generation. It measures 30 seconds of idle time, then runs the prefill
and decode scripts from [qwen-nx](../llm_bench/qwen-nx). Logs, SSH targets and
phase timestamps stay under `results/power-run01/`. To exclude the coordinator,
pass e.g. `--nodes 01,02,03` to the summary script.
