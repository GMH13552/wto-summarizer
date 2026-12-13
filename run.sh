#!/bin/bash
# WTO 摘要生成系统 —— 启动脚本（Linux / macOS）
cd "$(dirname "$0")" || exit 1

export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
export HF_HOME="${HF_HOME:-$PWD/.hf}"
PORT="${PORT:-8000}"

echo "=========================================="
echo " WTO 摘要生成系统"
echo " 端口: $PORT    模型缓存: $HF_HOME"
echo " 首次运行会下载 bart-large-cnn (约 3.1GB)"
echo "=========================================="

exec python -m uvicorn app.server:app --host 0.0.0.0 --port "$PORT"
