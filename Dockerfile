# syntax=docker/dockerfile:1.7
# deepseek-memoir 多阶段镜像：web 构建 → python 同步 → 最小 runtime。
# 一键 build:  docker compose build
# 体积预估: ~1.5GB（torch CPU + python 全套；向量模型按需 lazy 下载，不进镜像）。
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
# Stage 2: python-build （uv sync）
# ============================================================
FROM python:3.11-slim AS python-build

# 可选构建期换源（默认空=走上游，不改默认行为/不影响 CI）。
# 国内构建可传 APT_MIRROR=mirrors.aliyun.com、PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
# 以避开 Fastly（deb.debian.org / files.pythonhosted.org）在部分网络下的丢包路径。
ARG APT_MIRROR=
ARG PIP_INDEX_URL=

# 装 uv（pin 版本避免漂），同时保留 git/curl 给后续 hf 下载用
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" \
            /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir ${PIP_INDEX_URL:+-i $PIP_INDEX_URL} uv==0.10.6

WORKDIR /app

# 先拷依赖描述文件，最大化 docker layer cache
COPY pyproject.toml uv.lock README.md ./

# 不装 dev extras（pytest / ruff / mypy 这些 runtime 不需要）
# UV_LINK_MODE=copy 避免 hard link 跨设备问题
# UV_LINK_MODE=copy 避免跨设备 hard link；UV_HTTP_TIMEOUT 放宽，避免弱网/大包
# 下载时个别小包因 30s 空闲被误判超时。
ENV UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300
# torch 仍走 pyproject 里 pin 的 pytorch-cpu 命名 index；--default-index 只改普通 PyPI 包。
# 挂 uv build cache：网络抖动重试时不必重下 torch 等大包。
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev ${PIP_INDEX_URL:+--default-index $PIP_INDEX_URL}

# 删除 runtime 不需要的 PyTorch 测试套件（~90MB）。其他包的 tests 加起来
# 才 2-3MB，性价比低，不动。
RUN rm -rf /app/.venv/lib/python3.11/site-packages/torch/test

# 向量模型不进镜像。容器首次启动 chat 触发 search_l1 时由
# analyzer/store.py:get_encoder() 按 config/models.yaml 的 embedding 字段
# lazy 下载到 HF_HOME（默认 bge-base-zh-v1.5 约 409MB；docker-compose 已把
# /opt/hf_cache 挂为 named volume，下次启动复用）。
# 用户也可以提前 `make warm` 显式预热，避免首次 chat 阻塞。
ENV HF_HOME=/opt/hf_cache

# ============================================================
# Stage 3: runtime （只带最终需要的产物）
# ============================================================
FROM python:3.11-slim

# 可选构建期换源（默认空=走上游）；同 python-build 阶段。
ARG APT_MIRROR=

# 装运行时最少依赖
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" \
            /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

# ---- 版本元信息（make release 传入；本地 build 缺省 dev）----
ARG APP_VERSION=dev
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown

LABEL org.opencontainers.image.title="deepseek-memoir" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_DATE}"

WORKDIR /app

# Python venv（来自 Stage 2）；hf_cache 不再随镜像复制，由 named volume 提供
COPY --from=python-build /app/.venv /app/.venv

# 前端产物（来自 Stage 1）
COPY --from=web-build /app/web/dist /app/web/dist

# 应用代码 + 配置（按依赖关系排，频繁变的放后面）
COPY analyzer/ analyzer/
COPY server/ server/
COPY scripts/ scripts/
COPY config/ config/
COPY prompts/ prompts/
COPY run_pipeline.py LICENSE COPYRIGHT ./

# 预烘焙 demo 产物（~7.3MB）：放在 /app/examples（不被 data volume 遮盖），
# 由 docker-entrypoint.sh 在启动时幂等 seed 到 data/personas/demo，
# 让开源用户 `docker compose up` 即开箱即用，无需先跑 `make demo`。
COPY examples/baked/ /app/examples/baked/
COPY examples/demo-conversation.jsonl /app/examples/

# entrypoint seed 脚本可执行位（git COPY 保留权限，这里兜底确保）
RUN chmod +x /app/scripts/docker-entrypoint.sh

# 默认 runtime env。
# 注意：不要在这里硬编码 HF_HUB_OFFLINE=1 / TRANSFORMERS_OFFLINE=1 —— 让
# analyzer/store.py:get_encoder() 自己根据 hf_cache 里是否有完整模型动态
# setdefault offline 模式；硬编码 1 会让 lazy 下载被拦截、容器永远启不来。
ENV PATH=/app/.venv/bin:$PATH \
    HF_HOME=/opt/hf_cache \
    WEFLOW_VERSION=${APP_VERSION} \
    WEFLOW_BIND_HOST=0.0.0.0 \
    WEFLOW_BIND_PORT=8787 \
    WEFLOW_DEV=0 \
    PYTHONUNBUFFERED=1

EXPOSE 8787

# tini 处理 PID 1 信号 / zombie reaping（uvicorn 优雅 shutdown 必备）；
# docker-entrypoint.sh 先做幂等 demo seed，再 exec CMD。
ENTRYPOINT ["tini", "--", "/app/scripts/docker-entrypoint.sh"]
CMD ["python", "-m", "server.run"]
