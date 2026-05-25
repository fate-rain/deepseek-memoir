# deepseek-memoir

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Docker](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![status](https://img.shields.io/badge/status-alpha-yellow.svg)](https://github.com/fate-rain/deepseek-memoir)

基于 DeepSeek 的大规模聊天记录全景分析工具。通过"全量离线蒸馏 + 在线按需取证"的双层架构，让 AI 对完整聊天历史形成全局认知，再基于此给出有依据的建议。

> **本地优先**——所有聊天数据物理留在本机，LLM 调用走 LiteLLM 抽象层（默认 DeepSeek，可换 OpenAI / Anthropic / Gemini）。当前处于 alpha 阶段。

## 核心思路

直接把几十万条聊天塞进 LLM 上下文窗口物理上不可行。本工具采用方案 E：

1. **离线阶段**：将所有消息逐级蒸馏成 5 层档案（L1 会话摘要 → L2 周报 → L3 月度画像 → L4 季度聚合 → L5 全景档案）
2. **在线阶段**：把 L5 全景档案永久挂载在 system prompt，让 DeepSeek 拥有全局视野；同时通过 Tool Use 按需检索原始消息核实细节

## 项目结构

```
deepseek-memoir/
├── data/raws/<persona>/          原始 jsonl（P0-6 起；已 gitignore，永不上云）
│   ├── full_<日期>.jsonl         唯一参与 pipeline 的全量
│   ├── test_<日期>.jsonl         仅 --allow-test 才读
│   └── archive/                  被 merge 替换掉的旧 full + 历次增量
├── requirements.txt
├── data/                         运行时产物（已 gitignore）
│   ├── chunks.json               切片后的会话
│   ├── l1.jsonl                  L1 会话摘要
│   ├── l2.json l3.json l4.json l5.md  逐级聚合
│   ├── chat.duckdb               原始消息表（SQL）
│   ├── l1_vec.duckdb             L1 向量索引（DuckDB VSS）
│   └── llm_cache/                LLM 调用磁盘缓存
├── analyzer/
│   ├── client.py                 DeepSeek 客户端 + 重试 + 缓存
│   ├── preprocess.py             清洗 + 会话切片
│   ├── prompts.py                L1/L2/L3/L4/L5 prompt 模板
│   ├── distill.py                各层蒸馏
│   ├── store.py                  DuckDB（msgs）+ DuckDB VSS（L1 向量）
│   └── agent.py                  headless 对话内核（事件生成器，被 server 复用）
├── server/                       FastAPI Web 后端
│   ├── app.py                    /api/chat (SSE) + /api/meta
│   └── run.py                    uvicorn 启动入口
├── web/                          Vite + React + TS + Tailwind + @assistant-ui
└── run_pipeline.py               一键离线流水线
```

## 快速开始

### 零配置：Docker 一键启动（推荐）

```bash
git clone https://github.com/fate-rain/deepseek-memoir.git
cd deepseek-memoir
cp .env.example .env                     # 编辑填入 DEEPSEEK_API_KEY
make up                                  # 或者 docker compose up -d
# 浏览器打开 http://localhost:8787
```

预烘焙的 demo 数据集见 `examples/`（PR3 落地后），`make demo` 跳过 LLM key
也能看主界面。镜像约 1.5GB（torch CPU + bge-m3 600MB + python 全套）。

### 从源码跑

依赖：Python ≥3.11、Node ≥20（仅一体化构建/开发模式用）、可选 `uv`（推荐）。

```bash
# 装依赖（任选其一）
uv sync --extra dev                                    # 推荐
pip install -e ".[dev]"                                # 备选

# 准备数据：把 WeFlow 导出的 jsonl 放到 data/raws/<persona>/full_*.jsonl
# 然后跑离线流水线（默认 persona=demo）
python run_pipeline.py --persona <你的 persona>
```

服务端有两种部署形态：

### 一体化（推荐 · 生产 / docker / launchd 部署用这种）

前端 build 进 `web/dist`，FastAPI 同时 serve API + 静态文件，单进程一个端口。

```bash
bash scripts/build_web.sh              # 一次性 build 前端 → web/dist
python -m server.run                   # 默认 0.0.0.0:8787（env: WEFLOW_BIND_HOST/PORT）
# 浏览器打开 http://localhost:8787
```

### 开发模式（双进程 hot-reload）

前后端各自跑，API 8787、Vite dev server 5173 走 proxy。

```bash
WEFLOW_DEV=1 python -m server.run      # 8787，编辑 server/ analyzer/ 自动 reload
cd web && npm install && npm run dev   # 5173
# 浏览器打开 http://localhost:5173
```

环境变量（详见 `.env.local.example`）：

- `DEEPSEEK_API_KEY`（必填）/ `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY`
- `WEFLOW_BIND_HOST`（默认 `0.0.0.0`）/ `WEFLOW_BIND_PORT`（默认 `8787`）
- `WEFLOW_DEV`（默认 `0`）：=1 时开 uvicorn `--reload`
- `WEFLOW_DATA_DIR`（默认 `data`）/ `WEFLOW_AUTH_ENABLED`（默认 `0`）

UI 行为：

- 顶部气泡显示用户消息 / 助手回复，思考内容折叠在 "思考过程"
- 工具调用展示参数与结果摘要（如 `DuckDB · SQL 已完成` → 展开看返回行）
- 顶部视角切换器（p1 / p2 / objective）+ "清空对话" 按钮立刻开启新会话
- 服务端不存任何会话状态，刷新即重置；DeepSeek 思考模式所需的
  `reasoning_content` 由前端 ref 维护并随每轮请求回传



## 评估与回归

任何改 prompt / 架构的 PR 必须附评估对比。评估集落在 `evals/golden.jsonl`（40 道金标准题，覆盖事实查询 / 时间锚定 / 关系判断 / 反事实四类），跑出准确率 / 工具召回率 / 幻觉率三项指标。

```bash
# 跑全量，结果写到 evals/runs/<时间戳>.json
python scripts/eval.py

# 覆写当前基线
python scripts/eval.py --baseline

# 仅复用历史 answer 重跑 judge（题面或评分规则调整时省钱）
python scripts/eval.py --baseline --rejudge evals/baseline.json

# 调试用
python scripts/eval.py --id fact-001
python scripts/eval.py --category time --limit 3
```

`evals/baseline.json` 即当前 master 基线，PR 前后跑同一份题做对比；评估走 deepseek-v4-pro 作为 judge，对 `expected_facts / forbidden_claims` 做语义判定。

## 模型分工

- L1 / L2 / L3 蒸馏：`deepseek-v4-flash`（便宜 5x，质量够用）
- L5 终极档案 + 在线对话：`deepseek-v4-pro` + 思考模式
- Embedding：本地 `BAAI/bge-m3`（隐私、SOTA 中文）

## 设计要点

- **会话切片**：按对话间隙 > 30 分钟切，单段 ≤80 条 / 4000 字双兜底
- **磁盘缓存**：所有 LLM 调用按内容哈希缓存，断点续跑零成本
- **JSON Mode**：L1/L2/L3 强制结构化输出，避免后续解析失败
- **L5 注入 system prompt**：命中 DeepSeek 上下文硬盘缓存，对话边际成本约 ¥0.05~0.2/次
- **Agent 工具**：`search_l1`（语义检索）/ `query_sql`（DuckDB 统计）/ `get_window`（拉原始消息上下文）

## 成本预估（20 万条）

| 阶段 | 调用次数 | 模型 | 成本 |
|---|---|---|---|
| L1 蒸馏 | ~3000 | v4-flash | ¥10-20 |
| L2/L3 聚合 | ~70 | v4-flash | ¥1-2 |
| L5 终极 | 1 | v4-pro+thinking | ¥1-2 |
| **离线总计** | | | **¥15-25** |
| 每次对话 | (L5 缓存命中) | v4-pro | ¥0.05-0.2 |
