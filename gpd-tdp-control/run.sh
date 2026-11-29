#!/usr/bin/env bash
# 开发模式运行（无需安装）。
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
exec python3 -m gpd_tdp "$@"
