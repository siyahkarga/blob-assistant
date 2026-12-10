#!/usr/bin/env bash
# OpenAudio S1-mini (3.61 GB) download helper for the optional Fish Speech voice engine.
# The model is gated on Hugging Face:
#   1. Accept the license at https://huggingface.co/fishaudio/openaudio-s1-mini
#   2. Run: HF_TOKEN=hf_xxx ./scripts/download_openaudio_s1_mini.sh
set -euo pipefail

if [ -z "${HF_TOKEN:-}" ]; then
    echo "❌ Set your Hugging Face token first:  HF_TOKEN=hf_... $0"
    exit 1
fi

CACHE_DIR="${MY_ASSISTANT_CACHE_DIR:-$HOME/.my_assistant/cache}"
export TMPDIR="${TMPDIR:-$HOME/.my_assistant/tmp}"
export HF_HOME="${HF_HOME:-$CACHE_DIR/hf}"
DEST="$CACHE_DIR/fish-speech/checkpoints/openaudio-s1-mini"
FISH_PY="${FISH_PYTHON:-$CACHE_DIR/fish_venv/bin/python}"
mkdir -p "$TMPDIR" "$HF_HOME" "$DEST"

"$FISH_PY" -c "
import os
from huggingface_hub import snapshot_download
p = snapshot_download('fishaudio/openaudio-s1-mini', local_dir='$DEST', token=os.environ['HF_TOKEN'])
print('✅ OpenAudio S1-mini ready:', p)
"
