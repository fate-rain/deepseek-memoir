# syntax=docker/dockerfile:1.7
# deepseek-memoir 多阶段镜像：web 构建 → python 同步 + bge-m3 预下 → 最小 runtime。
# 一键 build:  docker compose build
# 体积预估: ~1.5GB（torch CPU + bge-m3 600MB + python 全套）。
# 国内 hf 网络受限时：build 前 `export HF_ENDPOINT=https://hf-mirror.com`。

# ============================================================
# Stage 1: web-build （vite + tsc）
# ============================================================
FROM node:20-slim AS web-build
WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run build

# ============================================================
# Stage 2: python-build （uv sync + bge-m3 预下）
# ============================================================
FROM python:3.11-slim AS python-build

# 装 uv（pin 版本避免漂），同时保留 git/curl 给后续 hf 下载用
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.10.6

WORKDIR /app

# 先拷依赖描述文件，最大化 docker layer cache
COPY pyproject.toml uv.lock README.md ./

# 不装 dev extras（pytest / ruff / mypy 这些 runtime 不需要）
# UV_LINK_MODE=copy 避免 hard link 跨设备问题
ENV UV_LINK_MODE=copy
RUN uv sync --frozen --no-dev

# 预下 bge-m3 进镜像（约 600MB），避免容器首次启动等下载
ENV HF_HOME=/opt/hf_cache
RUN mkdir -p "$HF_HOME" \
    && uv run python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-m3')"

# ============================================================
# Stage 3: runtime （只带最终需要的产物）
# ============================================================
FROM python:3.11-slim

# 装运行时最少依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Python venv + HF 模型缓存（来自 Stage 2）
COPY --from=python-build /app/.venv /app/.venv
COPY --from=python-build /opt/hf_cache /opt/hf_cache

# 前端产物（来自 Stage 1）
COPY --from=web-build /app/web/dist /app/web/dist

# 应用代码 + 配置（按依赖关系排，频繁变的放后面）
COPY analyzer/ analyzer/
COPY server/ server/
COPY scripts/ scripts/
COPY config/ config/
COPY prompts/ prompts/
COPY run_pipeline.py LICENSE COPYRIGHT ./

# 默认 runtime env
ENV PATH=/app/.venv/bin:$PATH \
    HF_HOME=/opt/hf_cache \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    WEFLOW_BIND_HOST=0.0.0.0 \
    WEFLOW_BIND_PORT=8787 \
    WEFLOW_DEV=0 \
    PYTHONUNBUFFERED=1

EXPOSE 8787

# tini 处理 PID 1 信号 / zombie reaping（uvicorn 优雅 shutdown 必备）
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "server.run"]
