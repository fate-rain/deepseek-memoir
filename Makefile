# deepseek-memoir 部署快捷指令（O3-1）。
# 依赖：docker + docker compose v2。

.DEFAULT_GOAL := help
.PHONY: help demo warm up down build logs clean reset docs-serve docs-build version release

help: ## 列出所有可用命令
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

demo: ## 一键 demo：构建并启动容器（首启自动 seed 预烘焙数据，无需 LLM key 即可看页面）
	@test -f .env || cp .env.example .env
	docker compose up -d --build
	@echo "→ open http://localhost:8787（demo 数据由容器 entrypoint 自动 seed，auth 默认关）"
	@echo "  chat 需在 .env 填 DEEPSEEK_API_KEY；首次 chat 触发 search_l1 时会从 HuggingFace lazy 下载向量模型（默认 bge-base-zh-v1.5 约 409MB，几十秒）。"
	@echo "  想避免阻塞用户体验，先跑 \`make warm\` 在后台预热模型缓存。"

warm: ## 预热向量模型（首启前可选；下载到 hf_cache volume 后所有后续启动复用，模型由 config/models.yaml 决定）
	@echo "→ 拉取配置中的向量模型到 hf_cache volume（默认 bge-base-zh-v1.5 约 409MB）..."
	docker compose run --rm app python -c "from analyzer.store import get_encoder, embedding_model; get_encoder(); print(f'[warm] {embedding_model()} 已就位')"

up: ## 启动容器（不 rebuild）
	docker compose up -d

down: ## 停止容器
	docker compose down

build: ## 强制 rebuild 镜像
	docker compose build

logs: ## 跟踪容器日志
	docker compose logs -f app

clean: ## 停止容器并清理 demo 数据（不动 .env / 自有数据）
	docker compose down
	rm -rf data/personas/demo data/raws/demo data/.demo_seeded

reset: ## 彻底重置（含 volume + 容器，慎用）
	docker compose down -v
	rm -rf data/personas/demo data/raws/demo data/.demo_seeded

docs-serve: ## mkdocs 本地预览（http://localhost:8000）
	uv run --extra docs mkdocs serve

docs-build: ## mkdocs 严格构建（写到 site/，验收无死链）
	uv run --extra docs mkdocs build --strict

VERSION := $(shell git describe --tags --always --dirty 2>/dev/null || echo dev)
GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
BUILD_DATE := $(shell date -u +%Y-%m-%dT%H:%M:%SZ)

# 可选构建期换源（默认空=走上游）。国内网络对 Fastly 丢包时：
#   make release APT_MIRROR=mirrors.aliyun.com PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
APT_MIRROR ?=
PIP_INDEX_URL ?=

version: ## 打印当前 git describe 版本
	@echo $(VERSION)

release: ## 按 git describe 构建并打不可变镜像标签 deepseek-memoir:<version>
	@echo "→ 构建 deepseek-memoir:$(VERSION)（sha=$(GIT_SHA)）"
	docker build \
		--build-arg APP_VERSION=$(VERSION) \
		--build-arg GIT_SHA=$(GIT_SHA) \
		--build-arg BUILD_DATE=$(BUILD_DATE) \
		$(if $(APT_MIRROR),--build-arg APT_MIRROR=$(APT_MIRROR)) \
		$(if $(PIP_INDEX_URL),--build-arg PIP_INDEX_URL=$(PIP_INDEX_URL)) \
		-t deepseek-memoir:$(VERSION) .
	@echo "→ 完成：deepseek-memoir:$(VERSION)"
	@echo "  部署：IMAGE_TAG=$(VERSION) docker compose -f docker-compose.prod.yml up -d"
