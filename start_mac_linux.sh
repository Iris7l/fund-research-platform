#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
echo "发展研究中心 · 多源资管数据治理与智能问数平台 启动器"
if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 请先安装 Python 3.10+：https://www.python.org/downloads/"
  exit 1
fi
exec python3 launch_local.py
