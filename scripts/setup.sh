#!/bin/bash
set -euo pipefail
CLIP_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$CLIP_ROOT"
export PATH="$HOME/.local/bin:$HOME/Library/Python/3.14/bin:/opt/homebrew/bin:$PATH"
export UV_CACHE_DIR="$CLIP_ROOT/.cache/uv"
if [ "$(uname -m)" != arm64 ] || [ "$(uname -s)" != Darwin ]; then
  echo '請在 Apple Silicon Mac 的原生終端執行安裝。'; exit 1
fi
if ! xcode-select -p >/dev/null 2>&1; then
  echo '需要 Xcode Command Line Tools。請先執行 xcode-select --install。'; exit 1
fi
if ! command -v uv >/dev/null; then
  echo '需要 uv。請先安裝 uv，再重新執行本檔案。'; exit 1
fi
if ! command -v ffmpeg >/dev/null; then
  echo '需要 FFmpeg。可執行 brew install ffmpeg 後再試。'; exit 1
fi
if [ ! -x .venv/bin/python ]; then uv venv --python 3.12 .venv; fi
uv pip install --python .venv/bin/python -r requirements.lock.txt
mkdir -p build .cache/swift
swiftc -O -module-cache-path .cache/swift cliptext/vision.swift -o build/vision

model_dir=data/models/whisper-small
model_url=https://huggingface.co/mlx-community/whisper-small-mlx/resolve/a47d1d23faf7bc4bdd514d2fbf7c885045b20d38
mkdir -p "$model_dir"
for model_file in config.json weights.npz; do
  target="$model_dir/$model_file"
  if [ ! -s "$target" ]; then
    echo "正在下載 Whisper small 的 $model_file …"
    /usr/bin/curl -fL --http1.1 --retry 2 --connect-timeout 20 -C - -o "$target.part" "$model_url/$model_file"
    if [ "$model_file" = weights.npz ]; then
      printf '%s  %s\n' '55b6674c9b339702d486e2b1573839a66f8ec8f821ed2886993ef717a86b09f5' "$target.part" | /usr/bin/shasum -a 256 -c -
    fi
    mv "$target.part" "$target"
  fi
done
echo '安裝完成。請執行 bash ./啟動片語.command。'
