# mistral-nx

Mistral 5 Nano (`NemoChonk-Nano-95B-A7B-Preview`, unsloth `UD-IQ2_XXS`) on a 6x Jetson Xavier NX cluster
(JetPack 5.1 / L4T R35, CUDA 11.4, SM72), built from one pinned llama.cpp commit with SM72/NemoChonk kernel
optimizations and a host-local quantized MTP draft model.

- **Host node** runs `llama-server` with its local GPU (last layers, output head, and 100% local MTP draft model).
- **Worker nodes** (5 nodes) run `ggml-rpc-server`; layers are split across all 6 GPUs (`--split-mode layer`).
- **Coordinator** (any Linux host with ssh access, or one of the 6 nodes placed in the 5-layer `RPC2` slot)
  distributes images, starts/stops services, and forwards the API.

## Benchmark (2026-12-21, 6 nodes)

Decode speed, 4 prompts x 2 repetitions x 128 generated tokens, temperature 0, ctx 16384, 6 nodes in
`MODE_20W_2CORE`, median of llama-server `predicted_per_second` (`scripts/bench.sh`).

| model (`UD-IQ2_XXS`, unmodified) | config | tok/s | before |
| --- | --- | ---: | ---: |
| Mistral 5 Nano (`m5n`) | local Q2_K MTP draft 1, 49K draft vocab, SM72/GDN kernels | **10.4** | 7.2 (llama.cpp `6a72ead81` + RPC 0001 only) |
| Mistral 5 Nano (`m5n/nomtp`) | SM72/GDN kernels, no MTP | 8.2 | 7.2 |

`m5n` passed the full validation in `val/` (quality 20/20, Japanese chat, 15,360-token input, 10-minute continuous
generation at 11.32 tok/s median, memory and power on all 6 nodes: no OOM, no swap, 3.14 J/token).
Details: `models/m5n/results/`; notes for AI agents (design, ablations, runtime comparison, pitfalls, full numbers):
[AGENTS.md](AGENTS.md).

## Layout

```
llama.commit          llama.cpp commit the patches apply to
common/patches/       shared RPC, scheduler, CUDA SM72/GDN, and MTP helper patches
models/m5n/           Mistral 5 Nano: patches/, model.env, variants/, prepare-model.sh, hf-sha256.txt, tools/, results/
config/               cuda.env (runtime switches, all containers), mtp-draft-vocab-nemochonk-48k.txt (49,152 token IDs)
docker/               Dockerfile (on-device build), builder/runtime Dockerfiles, cross/ (x86_64 -> aarch64 cross-build)
scripts/              cluster management (setup, image, rpc workers, server, bench)
bench/                decode benchmark (4 prompts x 2 x 128 tokens, temperature 0)
val/                  validation: quality 20, Japanese chat 12 + 3 reasoning samples, 15K input, endurance, memory/power monitors
host/systemd/         coordinator API forward, low-latency eth0 coalescing
tools/                GGUF per-layer byte sizes and balanced tensor-split solver
```

## Patches (applied to llama.cpp `d106dbe71754139eb02cee17317ee915e8ffc0cd`)

| patch | content | runtime switch |
| --- | --- | --- |
| common/0001 | RPC: send each small request (header + payload) in one write; graph cache limit from the environment (the default 1024 cached graphs exhausts RAM on 8 GB boards) | `GGML_RPC_BATCH_REQUEST=1`, `GGML_RPC_GRAPH_CACHE_MAX=32` (same value on client and servers) |
| common/0002 | scheduler: upload the inputs of single-split backends at graph start so they overlap earlier splits; optional split profiler | `GGML_SCHED_EARLY_INPUTS=1`, `GGML_SCHED_PROFILE` (off by default) |
| common/0003 | upstream PR #35314: CUDA `mul_mat` path for very small K (`K <= 8`, accelerates NemoChonk's 3-stream hyper-connection mixing) | |
| common/0004 | upstream PR #35124: CUDA vectorized `float4` loads and stores in `gated_delta_net_cuda` | |
| common/0005 | CUDA GDN: skip zero-padded V columns (`64..127` in NemoChonk's 32 GDP layers), halving state traffic and compute bit-identically | `GGML_CUDA_GDN_V_ACTIVE=64` (also auto-detects `PAD 64->128`) |
| common/0006 | CUDA SM72 MMVQ: `MMVQ_PARAMETERS_XAVIER` (`nwarps=2` for K-quants at `ncols_dst=2` + weight-unpack reuse loop), dense-rows and IQ small-K paths, 4 rows/block for MoE IQ1/IQ2 and K-quant `ncols_dst=2` | `GGML_CUDA_SM72_DENSE_ROWS=1`, `GGML_CUDA_SM72_IQ_SMALL_K=1`, `GGML_CUDA_SM72_MOE_RPB=4`, `GGML_CUDA_SM72_NCOLS2_RPB4=1` |
| common/0007 | `src/models/mtp-draft-vocab.h`: MTP draft head restricted to a token-id list (other draft logits are -inf; the target still verifies with the full vocabulary), optionally on another device | `LLAMA_MTP_DRAFT_VOCAB`, `LLAMA_MTP_DRAFT_VOCAB_DEVICE` |
| models/m5n/0001 | upstream PR #35176: pass `indexer_top_k` as `n_kv_max` for NemoChonk's 8 sparse DSA attention layers | |
| models/m5n/0002 | nemochonk: use the reduced-vocab draft head; emit the 6 GDP input projections consecutively for `q8_1` activation reuse | |

## Usage

All commands run on the coordinator from this directory. Site-specific settings live in `.env`
(git-ignored; template `.env.example`); another file can be selected with `ENV_FILE=/path`.

```bash
cp .env.example .env                       # node user/hostnames, paths, ports
scripts/setup-nodes.sh                     # power mode, jetson_clocks, eth0 coalescing (next boot)
scripts/build-image.sh                     # on-device docker build (-j2; slow) -- or see docker/cross/build-cross.sh (~5 min on x86_64)
scripts/push-image.sh                      # docker save | ssh docker load on all 6 nodes
models/m5n/prepare-model.sh /path/to/work /path/to/llama-quantize   # download UD-IQ2_XXS + BF16 MTP, quantize MTP -> Q2_K, copy to host node
scripts/rpc-workers.sh up                  # ggml-rpc-server on the 5 workers
scripts/server.sh start m5n --restart unless-stopped
scripts/setup-coordinator.sh               # ssh forward 127.0.0.1:8080 -> host node
scripts/bench.sh m5n                       # decode benchmark -> results/<date>/ (git-ignored; keep under models/m5n/results/)
VAL_MODEL=mistral-5-nano-iq2_xxs val/validate.sh <label> 10   # full validation against 127.0.0.1:8080
VAL_MODEL=mistral-5-nano-iq2_xxs val/power_bench.sh <label>   # power (sudo tegrastats) during idle / 15K prefill / decode
```

A model name is `models/<name>/model.env`; `<name>/<variant>` selects `models/<name>/variants/<variant>.env`
(e.g. `scripts/server.sh start m5n/nomtp`).

### Cross-building on an x86_64 host (recommended)

Compiling CUDA kernels with `-j2` on an 8 GB Xavier NX takes hours. `docker/cross/build-cross.sh` cross-compiles
for L4T R35 / CUDA 11.4 / SM72 on any x86_64 Docker host in ~5 minutes (16 cores):

```bash
git clone https://github.com/ggml-org/llama.cpp.git /tmp/llama-m5n
git -C /tmp/llama-m5n checkout "$(cat llama.commit)"
for p in common/patches/*.patch models/m5n/patches/*.patch; do git -C /tmp/llama-m5n apply "$PWD/$p"; done
docker/cross/build-cross.sh /tmp/llama-m5n
# Copy /tmp/llama-m5n/build/bin to a Jetson and run:
#   docker build -t xavier-llama:mistral-nx -f docker/runtime.Dockerfile /path/to/bin
```

## Notes

- All 6 nodes (8 GB each) are required: `UD-IQ2_XXS` (24.9 GiB) does not fit on 5 nodes, and smaller `IQ1_S`
  quantizations drop `[THINK]` formatting and loop on Japanese prompts.
- Build with `-j2` at most on an 8 GB Xavier NX without swap; `-j4` hard-hangs the board.
- `MODE_20W_2CORE` is faster than the 6-core mode: the host's per-token CPU work (graph build, RPC, MTP) is serial.
- `host/systemd/eth-lowlatency.service` lowers eth0 interrupt coalescing (ping RTT 0.62 -> 0.13 ms).
- `--load-mode mmap --lazy-mode on` is required with the quantized MTP sidecar; without it the host allocates
  ~967 MiB of draft `output.weight` / `token_embd.weight` in pinned host memory and OOMs.
- Mistral 5 Nano emits reasoning tokens even at `--reasoning-effort low`; set `QUALITY_MAX_TOKENS=1024` (default in
  `val/quality.py`) and server `--timeout 1800` for 15K-token prompts.
