# edama-nx

[edama-petit-0.1-31b-a3b](https://huggingface.co/third-intelligence/edama-petit-0.1-31b-a3b) (Third Intelligence,
31.2B total / 3.2B active hybrid Mamba-2 + Attention + MoE, `NemotronHForCausalLM`) on a Jetson Xavier NX cluster
(JetPack 5.1 / L4T R35, CUDA 11.4, SM72), running unmodified official and community GGUF quantizations on the same
pinned `llama.cpp` commit as `mistral-nx` with zero model-specific patches.

- **Host node** runs `llama-server` with its local GPU (last layers and output head).
- **Worker nodes** (3 or 5 nodes) run `ggml-rpc-server`; layers are split across all active GPUs (`--split-mode layer`).
- **Coordinator** (any Linux host with ssh access, or one of the cluster nodes) distributes images, starts/stops
  services, and forwards the API.

## Benchmark (2026-12-21, 4-6 nodes)

Decode speed, 4 prompts x 2 repetitions x 128 generated tokens, temperature 0, ctx 16384 (plus 65536 for `Q5_K_M`),
nodes in `MODE_20W_2CORE`, median of llama-server `predicted_per_second` (`scripts/bench.sh`).

| config | quant | size | nodes | ctx | tok/s | 15K prefill / decode | power (6-node) |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `edama` (recommended, highest quality) | official `Q5_K_M` | 25.7 GB | 6 | 16k | **14.2** | 87.8 / 13.0 tok/s | 36.3 W (2.57 J/tok) |
| `edama/q5km-64k` | official `Q5_K_M` | 25.7 GB | 6 | 64k | **14.2** | — | — |
| `edama/q4km` | official `Q4_K_M` | 24.2 GB | 6 | 16k | 14.3 | 84.3 / 13.0 tok/s | 36.5 W (2.57 J/tok) |
| `edama/q4_0` | official `Q4_0` | 17.8 GB | 6 | 16k | 15.3 | 93.8 / 13.9 tok/s | 35.2 W (2.31 J/tok) |
| `edama/q4_0-4n` (recommended, fastest official) | official `Q4_0` | 17.8 GB | 4 | 16k | **16.2** | — | — |
| `edama/nvfp4` | official `NVFP4` | 19.6 GB | 6 | 16k | 9.5 | 63.0 / 8.9 tok/s | 35.4 W (3.74 J/tok) |
| `edama/gaym` | community `IQ4_NL-Q2_0` | 14.9 GB | 6 | 16k | 16.8 | 89.5 / 15.1 tok/s | 35.2 W (2.11 J/tok) |
| `edama/gaym-4n` | community `IQ4_NL-Q2_0` | 14.9 GB | 4 | 16k | **17.9** | — | — |
| official `Q8_0` | official `Q8_0` | 33.2 GB | 6 | 16k | OOM | — | — |

All 5 working quantizations passed full validation in `val/` (quality **20/20** with thinking enabled, Japanese chat
and 3 reasoning samples all `finish=stop`, 15,360-token input, continuous generation, memory and power on all 6 nodes:
no OOM, no swap). Official `Q8_0` (33.2 GB) OOMs during RPC tensor load on 8 GB boards.
Details: `models/edama/results/`; notes for AI agents (architecture analysis, quant breakdown, full validation and
power tables, pitfalls): [AGENTS.md](AGENTS.md).

## Layout

```
llama.commit          llama.cpp commit the patches apply to (same as mistral-nx)
common/patches/       shared RPC, scheduler, and CUDA SM72 MMVQ patches
models/edama/         edama-petit-0.1-31b-a3b: model.env (Q5_K_M), variants/, hf-sha256.txt, results/
config/               cuda.env (runtime switches, all containers)
docker/               Dockerfile (on-device build), builder/runtime Dockerfiles, cross/ (x86_64 -> aarch64 cross-build)
scripts/              cluster management (setup, image, rpc workers, server, bench)
bench/                decode benchmark (4 prompts x 2 x 128 tokens, temperature 0)
val/                  validation: quality 20 (thinking on/off), Japanese chat + 3 reasoning samples, 15K input, endurance, memory/power monitors
host/systemd/         coordinator API forward, low-latency eth0 coalescing
tools/                GGUF per-layer byte sizes and balanced tensor-split solver
```

## Patches (applied to llama.cpp `d106dbe71754139eb02cee17317ee915e8ffc0cd`)

No model-specific patches are required: `llama.cpp` `d106dbe71754` natively supports `nemotron_h_moe` (Mamba-2 +
Attention + MoE) and all tested quantization formats (`Q5_1`, `Q5_0`, `Q8_0`, `Q4_0`, `Q4_1`, `IQ4_NL`, `Q2_0`,
`NVFP4`). If you already built the `mistral-nx` image, you can reuse it directly by setting `IMAGE` in `.env`.

| patch | content | runtime switch |
| --- | --- | --- |
| common/0001 | RPC: send each small request (header + payload) in one write; graph cache limit from the environment (the default 1024 cached graphs exhausts RAM on 8 GB boards) | `GGML_RPC_BATCH_REQUEST=1`, `GGML_RPC_GRAPH_CACHE_MAX=32` (same value on client and servers) |
| common/0002 | scheduler: upload the inputs of single-split backends at graph start so they overlap earlier splits; optional split profiler | `GGML_SCHED_EARLY_INPUTS=1`, `GGML_SCHED_PROFILE` (off by default) |
| common/0003 | CUDA SM72 MMVQ: `MMVQ_PARAMETERS_XAVIER`, dense-rows and IQ small-K paths, 4 rows/block tuning | `GGML_CUDA_SM72_DENSE_ROWS=1`, `GGML_CUDA_SM72_IQ_SMALL_K=1`, `GGML_CUDA_SM72_MOE_RPB=4`, `GGML_CUDA_SM72_NCOLS2_RPB4=1` |

## Usage

All commands run on the coordinator from this directory. Site-specific settings live in `.env`
(git-ignored; template `.env.example`); another file can be selected with `ENV_FILE=/path`.

```bash
cp .env.example .env                       # node user/hostnames, paths, ports
scripts/setup-nodes.sh                     # power mode, jetson_clocks, eth0 coalescing (next boot)
scripts/build-image.sh                     # on-device docker build (-j2; slow) -- or see docker/cross/build-cross.sh (~5 min on x86_64)
scripts/push-image.sh                      # docker save | ssh docker load on all 6 nodes
scripts/fetch-model.sh edama               # download official Q5_K_M GGUF + verify sha256 on the host node
scripts/rpc-workers.sh up                  # ggml-rpc-server on the 5 workers (pass 3 for 4-node variants)
scripts/server.sh start edama --restart unless-stopped
scripts/setup-coordinator.sh               # ssh forward 127.0.0.1:8080 -> host node
scripts/bench.sh edama                     # decode benchmark -> results/<date>/ (git-ignored; keep under models/edama/results/)
VAL_MODEL=edama-petit-0.1-31b-a3b-q5_k_m val/validate.sh <label> 5    # full validation against 127.0.0.1:8080
VAL_MODEL=edama-petit-0.1-31b-a3b-q5_k_m val/power_bench.sh <label>   # power (sudo tegrastats) during idle / 15K prefill / decode
```

A model name is `models/<name>/model.env`; `<name>/<variant>` selects `models/<name>/variants/<variant>.env`
(e.g. `scripts/server.sh start edama/q5km-64k` or `scripts/server.sh start edama/q4_0-4n`).

### Cross-building on an x86_64 host (recommended)

Compiling CUDA kernels with `-j2` on an 8 GB Xavier NX takes hours. `docker/cross/build-cross.sh` cross-compiles
for L4T R35 / CUDA 11.4 / SM72 on any x86_64 Docker host in ~5 minutes (16 cores):

```bash
git clone https://github.com/ggml-org/llama.cpp.git /tmp/llama-edama
git -C /tmp/llama-edama checkout "$(cat llama.commit)"
for p in common/patches/*.patch; do git -C /tmp/llama-edama apply "$PWD/$p"; done
docker/cross/build-cross.sh /tmp/llama-edama
# Copy /tmp/llama-edama/build/bin to a Jetson and run:
#   docker build -t xavier-llama:edama-nx -f docker/runtime.Dockerfile /path/to/bin
```

## Notes

- **Use `Q5_K_M` (`edama`) on 6 nodes** for maximum accuracy: `Q4_K_M` and `Q5_K_M` run at essentially the same speed
  (14.3 vs 14.2 tok/s) because the model's expert widths (2,688 / 1,856) are not multiples of 256, causing `llama.cpp`
  to store both presets as 32-element blocks (`Q5_0`/`Q5_1` + `Q8_0`). `Q5_K_M` also fits the official 64K context
  (`edama/q5km-64k`) with >= 547 MiB free per node and no decode slowdown.
- **Use `Q4_0` (`edama/q4_0-4n` or `edama/q4_0`)** when speed, power efficiency (2.31 J/tok), or fewer nodes (4 nodes,
  16.2 tok/s) matter most.
- **Avoid `NVFP4` on SM72**: its dense layers (`ssm_in`/`ssm_out`/`attn`/`output`/`token_embd`, 2.64 GiB total) remain
  in BF16, nearly doubling active weight traffic (3.24 GiB/tok) and hitting Volta SM72's slow BF16 mat-vec path
  (9.5 tok/s, 3.74 J/tok).
- **Keep thinking enabled (`--jinja`, default)**: `edama-petit` is a reasoning model. Quality drops to 10-13/20 with
  `enable_thinking=False`, whereas thinking enabled achieves **20/20** across all 5 working quantizations with concise
  reasoning (~32-38 tokens/question).
- `--ctx-checkpoints 0 --cache-ram 0` keeps Mamba-2 recurrent state overhead flat (~48 MiB total across 23 Mamba-2
  layers); with only 6 Attention layers (2 KV heads each), even 64K FP16 KV + SSM state totals only ~432 MiB across
  the entire cluster.
- `edama-petit-0.1-31b-a3b` has no MTP layers (`num_nextn_predict_layers=0`), so speculative MTP drafting is not
  available.
- Build with `-j2` at most on an 8 GB Xavier NX without swap; `-j4` hard-hangs the board.
- `MODE_20W_2CORE` is faster than the 6-core mode: per-token host CPU work (graph build, RPC) is serial.
- `host/systemd/eth-lowlatency.service` lowers eth0 interrupt coalescing (ping RTT 0.62 -> 0.13 ms).
