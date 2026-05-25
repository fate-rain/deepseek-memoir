# deepseek-memoir 部署快捷指令（O3-1）。
# 依赖：docker + docker compose v2。

.DEFAULT_GOAL := help
.PHONY: help demo up down build logs clean reset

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
