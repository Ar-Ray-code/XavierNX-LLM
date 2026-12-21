#!/bin/bash
# Prepare the Mistral 5 Nano files for models/m5n/model.env and copy them to MODEL_DIR on the host node.
# usage: models/m5n/prepare-model.sh <work-dir> <llama-quantize-bin>
#   Needs ~35 GB free in <work-dir> (run on a Linux host with llama-quantize from llama.commit).
#   1. download the pinned unsloth UD-IQ2_XXS model, BF16 MTP sidecar, and imatrix; check SHA-256 (hf-sha256.txt)
#   2. quantize the BF16 MTP sidecar to mtp-NemoChonk-Q2K.gguf (2.0 GiB total; ~1.15 GiB GPU) via tools/quantize_mtp.sh
#   3. copy the unmodified UD-IQ2_XXS base model and mtp-NemoChonk-Q2K.gguf to HOST_NODE:MODEL_DIR
source "$(dirname "$0")/../../scripts/lib.sh"
set -euo pipefail
W=${1:?work dir}
Q=${2:?path to llama-quantize binary}
here=$(cd -- "$(dirname -- "$0")" && pwd)
REV=230bd63684ec5070de38c6feecec8ce2767de429
BASE_URL="https://huggingface.co/unsloth/NemoChonk-Nano-95B-A7B-Preview-GGUF/resolve/$REV"
mkdir -p "$W"; cd "$W"

download_and_check() {
    local remote=$1 local_name=$2
    if [ ! -f "$local_name" ]; then
        log "downloading $local_name"
        wget -q --tries=8 -c -O "$local_name.part" "$BASE_URL/$remote"
        mv "$local_name.part" "$local_name"
    fi
    awk -v f="$local_name" '$2 == f {print $1 "  " $2}' "$here/hf-sha256.txt" | sha256sum -c - \
        || die "sha256 mismatch: $local_name"
}

download_and_check "NemoChonk-Nano-95B-A7B-Preview-UD-IQ2_XXS.gguf" "NemoChonk-Nano-95B-A7B-Preview-UD-IQ2_XXS.gguf"
download_and_check "mtp/mtp-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf" "mtp-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf"
download_and_check "imatrix_unsloth.gguf_file" "imatrix_unsloth.gguf_file"

if [ ! -f mtp-NemoChonk-Q2K.gguf ]; then
    log "quantizing MTP sidecar -> mtp-NemoChonk-Q2K.gguf"
    bash "$here/tools/quantize_mtp.sh" "$Q" \
        mtp-NemoChonk-Nano-95B-A7B-Preview-BF16.gguf \
        imatrix_unsloth.gguf_file \
        mtp-NemoChonk-Q2K.gguf "$(nproc)"
fi

load_model m5n
on "$HOST_NODE" "mkdir -p $MODEL_DIR"
for f in NemoChonk-Nano-95B-A7B-Preview-UD-IQ2_XXS.gguf mtp-NemoChonk-Q2K.gguf; do
    log "copying $f to $HOST_NODE:$MODEL_DIR"
    scp -q "${SSH_OPTS[@]}" "$f" "$HOST_NODE:$MODEL_DIR/"
done
