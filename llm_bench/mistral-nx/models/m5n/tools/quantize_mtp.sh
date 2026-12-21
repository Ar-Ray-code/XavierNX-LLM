#!/bin/bash
# Quantize NemoChonk MTP BF16 sidecar into compact local-CUDA0 Q2_K draft model (2.0 GiB total; ~1.05 GiB blk.40 on GPU).
# Usage: bash quantize_mtp.sh <llama-quantize-bin> <mtp-BF16.gguf> <imatrix.gguf> <out-Q2K.gguf> [threads]
set -euo pipefail
Q=${1:?llama-quantize path}
IN=${2:?mtp BF16 gguf}
IMAT=${3:?imatrix file}
OUT=${4:?output gguf}
THREADS=${5:-16}
"$Q" --allow-requantize --imatrix "$IMAT" \
  --output-tensor-type q5_K --token-embedding-type q4_K \
  --tensor-type 'blk\.40\.ffn_(up|down)_exps=q2_K' \
  "$IN" "$OUT" Q4_K_M "$THREADS"
