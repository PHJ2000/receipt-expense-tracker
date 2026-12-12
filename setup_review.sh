#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
uv venv --allow-existing --python 3.12 .venv
uv pip install --python .venv/bin/python 'flask==3.1.3' 'Pillow==13.0.0' 'tesserocr==2.13.0' 'waitress==3.0.2'
mkdir -p .local-review/tessdata
cd .local-review/tessdata
for lang in eng kor; do
  if [[ ! -s "$lang.traineddata" ]]; then
    curl -fsSL "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/$lang.traineddata" -o "$lang.tmp"
    mv "$lang.tmp" "$lang.traineddata"
  fi
done
sha256sum -c <<'HASHES'
7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2  eng.traineddata
6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2  kor.traineddata
HASHES
