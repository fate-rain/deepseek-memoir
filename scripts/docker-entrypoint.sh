#!/bin/sh
# 容器启动钩子：开箱即用 demo seed（O3-1 之后追加）。
#
# 目的：开源用户 clone 后仅靠 `docker compose up` 就能看到带预烘焙数据的可用页面，
# 无需先跑 `make demo`。镜像里 /app/examples/baked/demo 是 git 内附的预蒸馏产物，
# bind mount 的 /app/data 在 clone 后是空的，这里在启动时把产物复制进去。
#
# 幂等保证：
# - sentinel 文件 /app/data/.demo_seeded 一旦写下，后续启动不再 seed
#   （用户日后故意删 demo 也不会被重新塞回）
# - 仅当 data/personas/demo 不存在时才拷贝，绝不覆盖用户自有 persona 数据
set -e

SEED_SRC=/app/examples/baked/demo
DEMO_DIR=/app/data/personas/demo
SENTINEL=/app/data/.demo_seeded

if [ -d "$SEED_SRC" ] && [ ! -e "$SENTINEL" ] && [ ! -d "$DEMO_DIR" ]; then
    mkdir -p /app/data/personas /app/data/raws/demo
    cp -a "$SEED_SRC" "$DEMO_DIR"
    # 用显式 [ ! -f ] 判断而非 `cp -n`：后者在 BSD cp 跳过时返回非零，叠加 set -e 会误中断
    if [ -f /app/examples/demo-conversation.jsonl ] && [ ! -f /app/data/raws/demo/full_demo.jsonl ]; then
        cp /app/examples/demo-conversation.jsonl /app/data/raws/demo/full_demo.jsonl
    fi
    touch "$SENTINEL"
    echo "[entrypoint] 预烘焙 demo 已 seed 到 data/personas/demo"
fi

exec "$@"
