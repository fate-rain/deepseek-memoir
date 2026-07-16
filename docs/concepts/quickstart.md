# 5 分钟跑通

两条路径：**Docker（推荐）** 与 **源码**。

## 路径 1：Docker 一键 demo

无需 LLM key 即可看主界面，预烘焙 demo 数据已附在仓库内。

```bash
git clone https://github.com/fate-rain/deepseek-memoir.git
cd deepseek-memoir

# 复制 env 模板（DEEPSEEK_API_KEY 留空也能看页面，chat 时会报 401）
cp .env.example .env

# 一键启动：复制 examples/baked/demo/ → data/personas/demo/ + docker compose up
make demo

# 浏览器打开 http://localhost:8787
```

**首次 chat** 触发 `search_l1` 时会从 HuggingFace lazy 下载向量模型（默认 `BAAI/bge-base-zh-v1.5`，约 409MB）到 docker named volume `hf_cache`。后续启动复用，约 5 秒。

提前预热：

```bash
make warm   # 后台拉模型，不阻塞首次用户体验
```

完整 Makefile 命令列表：

```bash
make help
```

## 路径 2：从源码跑

适合想改 prompt / 加 importer / 调 agent 工具的开发者。

### 依赖

- Python ≥ 3.11
- Node ≥ 20（仅前端 build / dev 模式需要）
- 推荐 [`uv`](https://github.com/astral-sh/uv)

### 安装

```bash
# 装依赖（含 dev 工具：ruff / mypy / pytest / pre-commit）
uv sync --extra dev

# 装 pre-commit 钩子（强烈推荐）
uv run pre-commit install
```

### 准备数据

把 WeFlow 导出的 `full_*.jsonl` 放到 `data/raws/<persona>/full_*.jsonl`：

```bash
mkdir -p data/raws/myproject
mv ~/Downloads/full_2026-05-26.jsonl data/raws/myproject/
```

### 跑离线流水线

```bash
python run_pipeline.py --persona myproject
```

各 step 可用 `--from-step <step>` 单独重跑。

### 起服务

```bash
# 一体化模式（推荐生产 / docker 部署）
bash scripts/build_web.sh                    # 一次性 build 前端 → web/dist
python -m server.run                          # → http://localhost:8787

# 开发模式（前后端分离 hot-reload）
WEFLOW_DEV=1 python -m server.run             # 8787 端
cd web && npm install && npm run dev          # 5173 端
```

所有 env 见 [配置参考](../CONFIG.md)。
