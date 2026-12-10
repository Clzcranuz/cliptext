#!/bin/bash
set -euo pipefail
CLIP_ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$CLIP_ROOT"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
export HF_HOME="$CLIP_ROOT/.cache/huggingface"
export HF_HUB_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
if [ ! -x .venv/bin/python ] || [ ! -f data/models/whisper-small/config.json ] || [ ! -f data/models/whisper-small/weights.npz ] || [ ! -x build/vision ]; then
  echo '尚未完成安裝。請在此資料夾執行：bash scripts/setup.sh'
  exit 1
fi
exec .venv/bin/python -m cliptext.launch
