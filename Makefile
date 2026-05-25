# deepseek-memoir 部署快捷指令（O3-1）。
# 依赖：docker + docker compose v2。

.DEFAULT_GOAL := help
.PHONY: help demo warm up down build logs clean reset

help: ## 列出所有可用命令
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

demo: ## 一键 demo：复制预烘焙数据 + 启动容器（无需 LLM key 即可看页面）
	@test -d examples/baked/demo || (echo "[ERR] 缺 examples/baked/demo 目录（PR3 才会附上）"; exit 1)
	@test -f .env || cp .env.example .env
	@mkdir -p data/personas data/raws/demo
	@test -d data/personas/demo || cp -r examples/baked/demo data/personas/demo
	@test -f data/raws/demo/full_demo.jsonl || cp examples/demo-conversation.jsonl data/raws/demo/full_demo.jsonl
	docker compose up -d --build
	@echo "→ open http://localhost:8787"
	@echo "  首次 chat 触发 search_l1 时会从 HuggingFace lazy 下载 bge-m3 (~2GB, 5-10 分钟)。"
	@echo "  想避免阻塞用户体验，先跑 \`make warm\` 在后台预热模型缓存。"

warm: ## 预热 bge-m3 模型（首启前可选；下载到 hf_cache volume 后所有后续启动复用）
	@echo "→ 拉取 bge-m3 到 hf_cache volume（~2GB 从 HuggingFace，国内 5-10 分钟）..."
	docker compose run --rm app python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-m3'); print('[warm] bge-m3 已就位')"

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
	rm -rf data/personas/demo data/raws/demo

reset: ## 彻底重置（含 volume + 容器，慎用）
	docker compose down -v
	rm -rf data/personas/demo data/raws/demo
