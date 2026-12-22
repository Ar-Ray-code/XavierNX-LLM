# llm_bench

LLM inference setups and benchmarks for Jetson clusters.

| directory | content |
| --- | --- |
| [qwen-nx](qwen-nx/) | Qwen3.6-35B-A3B and Qwen4-35B-A3B on 5x Jetson Xavier NX (llama.cpp RPC, layer split, MTP), shared llama.cpp patch set |
| [mistral-nx](mistral-nx/) | Mistral 5 Nano (`NemoChonk-Nano-95B-A7B-Preview`, `UD-IQ2_XXS`) on 6x Jetson Xavier NX (llama.cpp RPC, SM72/GDN kernels, host-local Q2_K MTP) |
| [edama-nx](edama-nx/) | `edama-petit-0.1-31b-a3b` (Third Intelligence, Mamba-2 + Attention + MoE) on 4-6x Jetson Xavier NX (llama.cpp RPC, all GGUF quantizations evaluated, 64K ctx supported) |

## Best configurations

| model | weights | nodes | MTP draft | decode (tok/s) | prefill ~550 tok (tok/s) | prefill 15K tok (tok/s) | config |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Qwen3.6-35B-A3B | Q4_K_M | 5 | 2 | 18.9 | 87.7 | 96.9 | [q36](qwen-nx/models/q36/model.env) |
| Qwen4-35B-A3B | Q4_K_M, `hc_*` Q8_0 | 5 | 1 | 13.3 | 69.1 | 74.5 | [q40](qwen-nx/models/q40/model.env) |
| Mistral 5 Nano (95B-A7B) | `UD-IQ2_XXS` (unmodified) | 6 | 1 | 10.4 | 43.2 | 47.3 | [m5n](mistral-nx/models/m5n/model.env) |
| edama-petit-0.1-31b-a3b | `Q5_K_M` (official) | 6 | — | 14.2 | 95.5 | 87.8 | [edama](edama-nx/models/edama/model.env) |
| edama-petit-0.1-31b-a3b | `Q4_0` (official) | 4 | — | 16.2 | 102.7* | 93.8* | [edama/q4_0-4n](edama-nx/models/edama/variants/q4_0-4n.env) |

- Jetson Xavier NX 8 GB (`MODE_20W_2CORE`), ctx 16384, `ggml-rpc` layer split + host GPU.
  - `qwen-nx` (2026-12-08): 5 nodes (4 RPC workers + host), llama.cpp `59b716523f1b` + [qwen-nx patches](qwen-nx/), 41K reduced-vocab MTP draft head. Qwen4 also needs `--load-mode mmap --lazy-mode on` (13 GiB n-gram table stays on disk).
  - `mistral-nx` (2026-12-21): 6 nodes (5 RPC workers + host), llama.cpp `d106dbe71754` + [mistral-nx patches](mistral-nx/), host-local Q2_K MTP sidecar + 49K reduced-vocab draft head, `--load-mode mmap --lazy-mode on`.
  - `edama-nx` (2026-12-21): 4-6 nodes (3-5 RPC workers + host), llama.cpp `d106dbe71754` + [edama-nx patches](edama-nx/) (zero model patches; reuses the `mistral-nx` image), `--jinja --ctx-checkpoints 0`. `Q5_K_M` also runs at ctx 65536 (14.2 tok/s). *`Q4_0` prefill numbers were measured on 6 nodes (decode 15.3 tok/s).
- Decode: median of 4 prompts x 2 x 128 tokens, temperature 0. With MTP the speed depends on the text (draft acceptance);
  sustained runs on other prompts gave 19.5 / 15.0 / 11.3 tok/s (`edama-nx` without MTP: 14.1 / 15.2 tok/s).
- Prefill: llama-server `prompt_per_second`, prompt cache off (~599 tokens for `edama-nx`). After a 15K-token prompt, decode drops to 15.2 / 10.2 / 9.4 / 13.0 / 13.9 tok/s.
- Decode raw data: `qwen-nx/models/{q36,q40}/results/2026-12-08/`, `mistral-nx/models/m5n/results/2026-12-21/`, and `edama-nx/models/edama/results/2026-12-21/`. Prefill and validation numbers come from local validation logs (not in git); see [qwen-nx/AGENTS.md](qwen-nx/AGENTS.md), [mistral-nx/AGENTS.md](mistral-nx/AGENTS.md), and [edama-nx/AGENTS.md](edama-nx/AGENTS.md).
