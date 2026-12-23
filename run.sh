#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "[1/2] 创建虚拟环境..."
  python3 -m venv .venv
  echo "[2/2] 安装依赖..."
  .venv/bin/pip install -r requirements.txt
fi

exec .venv/bin/python main.py
