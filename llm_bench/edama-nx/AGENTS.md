# Notes for AI agents (edama-nx)

State as of 2026-12-21. Read README.md first for layout and usage.

## Design

- Base commit: `llama.commit` (`d106dbe71754139eb02cee17317ee915e8ffc0cd`, llama.cpp b13564) — identical to
  `mistral-nx`, and strictly newer than both the commit Third Intelligence used to build the official GGUFs
  (`a10292098`) and the commit Gaym tested (`7e9975545`). No model-specific patches are needed; the `mistral-nx`
  container image runs `edama-nx` directly without rebuilding.
- **Model architecture (`NemotronHForCausalLM` / `nemotron_h_moe`)**: 31.2B total / ~3.2B active parameters, 52
  layers (23 Mamba-2 SSM, 23 MoE, 6 Attention), `hidden_size=2688`, `moe_intermediate_size=1856`,
  `moe_shared_expert_intermediate_size=3712`, 128 routed experts (top-6) + 1 shared expert, `relu2` (non-gated
  2-matrix FFN), 32 Q heads / 2 KV heads (`head_dim=128`), 64 Mamba heads (`head_dim=64`, `d_state=128`, `d_conv=4`,
  `n_groups=8`, FP32 state), vocab 65,280 (CALM3-22B base), `num_nextn_predict_layers=0` (no MTP).
- **Extremely small hybrid cache**:
  - Attention KV cache (FP16, 6 layers x 2 KV heads x 128): 6 KiB/token -> 96 MiB at 16K, 192 MiB at 32K, **384 MiB
    at 64K** across the whole cluster.
  - Mamba-2 recurrent state (FP32, 23 layers): constant **~47.6 MiB** regardless of context length.
  - Combined 64K hybrid cache is ~432 MiB total (with `--ctx-checkpoints 0`), allowing official `Q5_K_M` to run at
    64K context on 6x 8 GB Xavier NX with >= 547 MiB free per node.
- **Why official `Q4_K_M` (24.2 GB) and `Q5_K_M` (25.7 GB) are larger than typical 31B K-quant GGUFs**:
  expert dimensions 2,688 (`10.5 x 256`) and 1,856 (`7.25 x 256`) are not divisible by the 256-element K-quant block.
  `llama.cpp` therefore stores expert weights in 32-element blocks:
  - `Q4_K_M`: `Q5_0` (15.5 GiB) + `Q8_0` (7.4 GiB) + `Q4_K` (171 MiB) -> **2.16 GiB/tok** active read.
  - `Q5_K_M`: `Q5_1` (16.9 GiB) + `Q8_0` (7.4 GiB) + `Q5_K` (209 MiB) -> **2.32 GiB/tok** active read.
  - `Q4_0`: `Q4_0` (16.0 GiB) + `Q4_1` (773 MiB) + `Q8_0` (178 MiB) -> **1.71 GiB/tok** active read.
  - `NVFP4`: `NVFP4` (16.0 GiB) + **`BF16` (2.64 GiB)** -> **3.24 GiB/tok** active read.
  - `Gaym IQ4_NL-Q2_0`: `IQ4_NL` (9.6 GiB) + `Q2_0` (2.7 GiB) + `Q4_0`/`Q4_1` (1.7 GiB) -> **1.59 GiB/tok** active read.
- **Uneven layer sizes require balanced `--tensor-split`**: each MoE layer is 526-1,316 MiB while Mamba-2 (21-39 MiB)
  and Attention (13-24 MiB) layers are tiny. `tools/split.py` finds the contiguous layer split minimizing peak per-node
  bytes (`9,9,10,9,9,7` for 6-node official GGUFs; `14,14,13,12` for 4-node `Q4_0`).
- **Mamba-2 prefill on SM72**: in `ggml-cuda/ssm-scan.cu`, the chunked SSD matmul fast path is gated behind
  `cc >= GGML_CUDA_CC_TURING`, so Volta SM72 (`cc=720`) falls back to `ssm_scan_f32_cuda` (`d_state=128`). Even with
  the scan fallback, 15,360-token prefill reaches **84.3-93.8 tok/s** (faster than Qwen4's 74.5 tok/s and Mistral 5
  Nano's 47.3 tok/s) because only 6 layers run full attention.

## Performance (decode bench, median tok/s; raw JSON in `models/edama/results/2026-12-21/`)

| config | quant | nodes | ctx | median | mean | min-max | notes |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `edama` | official `Q5_K_M` | 6 | 16k | **14.21** | 14.20 | 14.14-14.23 | highest quality that fits 6x 8 GB |
| `edama/q5km-64k` | official `Q5_K_M` | 6 | 64k | **14.21** | 14.13 | 13.84-14.26 | reps=1; 0% decode slowdown vs 16k |
| `edama/q4km` | official `Q4_K_M` | 6 | 16k | 14.26 | 14.26 | 14.24-14.30 | <0.5% faster than `Q5_K_M`; `Q5_K_M` strictly preferred on 6 nodes |
| `edama/q4_0` | official `Q4_0` | 6 | 16k | 15.33 | 15.32 | 15.30-15.34 | 2,041 MiB min free RAM; 2.31 J/tok |
| `edama/q4_0-4n` | official `Q4_0` | 4 | 16k | **16.16** | 16.13 | 15.92-16.20 | +5.4% over 6 nodes (2 fewer RPC hops); min 509 MiB free |
| `edama/nvfp4` | official `NVFP4` | 6 | 16k | 9.51 | 9.51 | 9.48-9.52 | 2.64 GiB BF16 dense layers hit SM72 slow BF16 GEMV |
| `edama/gaym` | community `IQ4_NL-Q2_0` | 6 | 16k | 16.81 | 16.81 | 16.77-16.87 | `Q2_0` in `ffn_up_exps` reduces thinking-off score to 10/20 |
| `edama/gaym-4n` | community `IQ4_NL-Q2_0` | 4 | 16k | **17.90** | 17.85 | 17.60-17.94 | fastest tested; min 1,042 MiB free |

### Unfeasible quantization tested

- **Official `Q8_0` (33.21 GB / 30.92 GiB, 6 nodes, `9,9,10,9,9,7`)**: OOM during initial tensor load. Each of the
  5 RPC workers allocates a **5,444-5,468 MiB** CUDA model buffer, and receiving a single 639 MiB MoE expert tensor
  over RPC adds a transient host staging buffer, pushing peak RAM past the 6,854 MiB Linux usable limit and triggering
  OOM-kill on the coordinator/RPC worker. `Q5_K_M` (25.72 GB) is therefore confirmed as the largest official
  quantization that runs on 6x 8 GB Xavier NX.

## Validation (2026-12-21, 6 nodes, ctx 16384; logs are git-ignored, numbers below are the record)

| item | `edama` (`Q5_K_M`) | `edama/q4km` (`Q4_K_M`) | `edama/q4_0` (`Q4_0`) | `edama/nvfp4` (`NVFP4`) | `edama/gaym` (`IQ4_NL-Q2_0`) |
| --- | --- | --- | --- | --- | --- |
| quality (20, thinking ON, max 2048) | **20/20** (avg 34.2 tok) | **20/20** (avg 35.8 tok) | **20/20** (avg 32.0 tok) | **20/20** (avg 31.6 tok) | **20/20** (avg 38.2 tok) |
| quality (20, thinking OFF, max 1024) | 11/20 | 11/20 | 13/20 | 12/20 | 10/20 |
| Japanese chat (`jp_bench.py`, med / mean) | **14.27** / 14.24 | **14.33** / 14.34 | **15.41** / 15.37 | 9.53 / 9.52 | **16.90** / 16.89 |
| Japanese samples (3q, `jp_sample.py`, max 1500) | 3/3 stop, 14.26-14.28 | 3/3 stop, 14.32-14.35 | 3/3 stop, 15.35-15.42 | 3/3 stop, 9.53-9.54 | 3/3 stop, 16.89-16.92 |
| 15,360-tok prefill / decode after | **87.79** (175s) / **13.01** | **84.27** (182s) / **13.00** | **93.80** (164s) / **13.91** | 62.96 (244s) / 8.92 | **89.48** (172s) / **15.11** |
| endurance (599-tok prefill / decode med) | 95.5 / **14.13** (5m, 20 req) | 90.9 / **14.20** (5m, 20 req) | 102.7 / **15.22** (5m, 22 req) | 64.9 / 9.47 (3m, 8 req) | 97.5 / **16.71** (5m, 22 req) |
| endurance 1st half / 2nd half tok/s | 14.12 / 14.13 | 14.20 / 14.20 | 15.23 / 15.22 | 9.47 / 9.47 | 16.72 / 16.70 |
| OOM / swap on all 6 nodes | **0 / 0** | **0 / 0** | **0 / 0** | **0 / 0** | **0 / 0** |
| min available RAM across 6 nodes | **655 MiB** (64K: 547 MiB) | **849 MiB** | **2,041 MiB** (4n: 509 MiB) | **1,733 MiB** | **2,182 MiB** (4n: 1,042 MiB) |

## Power (2026-12-21, `tegrastats` 1 s interval, VDD_IN = module input, all 6 nodes)

| phase | `edama` (`Q5_K_M`) | `edama/q4km` (`Q4_K_M`) | `edama/q4_0` (`Q4_0`) | `edama/nvfp4` (`NVFP4`) | `edama/gaym` (`IQ4_NL-Q2_0`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| idle (6-node total) | 24.6 W | 24.6 W | 24.6 W | 24.6 W | 24.6 W |
| endurance (6-node total) | 36.3 W | 36.5 W | 35.2 W | 35.4 W | 35.2 W |
| energy per generated token | **2.57 J/token** | 2.57 J/token | **2.31 J/token** | 3.74 J/token | **2.11 J/token** |
| max module temperature (6 nodes) | 41.5 C (coord), 30-32 C | 42.0 C (coord), 29-32 C | 40.0 C (coord), 28-30.5 C | 41.5 C (coord), 29-32 C | 39.5 C (coord), 27.5-30.5 C |

- VDD_IN excludes carrier boards (NVMe, fan, Ethernet PHY) and PSU losses; measure at the wall for a power budget.
- Note: on 4-node variants (`q4_0-4n`, `gaym-4n`), the two idle boards still draw ~4.1 W each unless powered down.

## Pitfalls

- **Always pass `--jinja`** to `llama-server` (built into `scripts/server.sh`) so `edama-petit`'s embedded Jinja
  template handles `<think>` parsing into `reasoning_content` and honors per-request `enable_thinking`.
- **Always pass `--ctx-checkpoints 0`** (built into `scripts/server.sh`) alongside `--cache-ram 0` so Mamba-2
  recurrent checkpoints do not multiply state memory across turns.
- **Keep thinking enabled for structured/reasoning tasks**: forcing `enable_thinking=False` causes format violations
  and empty answers on `val/quality.py` (10-13/20 vs **20/20** with thinking enabled). On hard open-ended problems,
  the model card notes that reasoning can occasionally fail to terminate; enforce a client-side thinking budget if
  needed.
- **Avoid `NVFP4` on SM72**: although 19.6 GB fits comfortably in memory, the 2.64 GiB of BF16 dense tensors make
  decode 33-38% slower and 45-62% less energy-efficient than `Q5_K_M` / `Q4_0`.
- **Future SM72 optimization headroom**: `common/0003` (`GGML_CUDA_SM72_DENSE_ROWS=1`) currently accelerates `Q8_0`
  (`output.weight`) and `Q4_K`/`Q5_K` (`ssm_out`/`attn_output`), but does not cover `Q4_0`, `Q5_0`, `Q5_1`, or
  `IQ4_NL`. Extending SM72 MMVQ small-K / `MOE_RPB` tuning to 32-element block types is the main remaining decode
  optimization lever.
- `GGML_RPC_GRAPH_CACHE_MAX` must be identical on the client and all RPC servers (32 in `config/cuda.env`).
- Build with `-j2` at most on an 8 GB Xavier NX without swap; `-j4` hard-hangs the board. Prefer
  `docker/cross/build-cross.sh` on an x86_64 Docker host (~5 min with 16 cores).
- Keep site-specific strings (users, hostnames, IPs, local paths) out of the repo; they belong in `.env` only.
