#!/usr/bin/env bash
# 构建前端到 web/dist，供 server/app.py 一体化部署挂载。
# Dockerfile / make build / 本地一体化模式共用此脚本。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$REPO_ROOT/web"
echo "[build_web] npm ci"
npm ci
echo "[build_web] npm run build"
npm run build
echo "[build_web] 完成: $REPO_ROOT/web/dist"
