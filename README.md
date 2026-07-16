# deepseek-memoir

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Docker](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![status](https://img.shields.io/badge/status-alpha-yellow.svg)](https://github.com/fate-rain/deepseek-memoir)
[![live demo](https://img.shields.io/badge/在线体验-demo.fate--rain.com-brightgreen.svg)](https://demo.fate-rain.com)

> **DeepSeek 驱动的本地化关系档案系统** —— 把几十万条聊天蒸馏成结构化档案，让 AI 拥有全局视野后再对话；数据物理留在本机，不进任何云端 vector DB。

> 🌐 **在线体验**：[demo.fate-rain.com](https://demo.fate-rain.com) —— 免登录浏览预烘焙的示例档案并直接对话（示例数据为虚构人物，仅供体验）。

<!-- TODO：补 30 秒 demo GIF / 截图 -->

```bash
git clone https://github.com/fate-rain/deepseek-memoir.git
cd deepseek-memoir
docker compose up -d   # 开箱即用：容器首启自动 seed 预烘焙 demo 数据
# → 浏览器打开 http://localhost:8787
```

## 目录

- [核心特性](#核心特性)
- [架构](#架构)
- [快速开始](#快速开始)
- [模型分工](#模型分工)
- [隐私边界](#隐私边界)
- [成本预估](#成本预估)
- [文档](#文档)
- [贡献](#贡献)
- [License](#license)

## 核心特性

- **离线五层蒸馏（L1→L5）** —— 几十万条聊天逐级聚合成结构化关系档案；三视角中立蒸馏（我方 / 对方 / 客观）+ L5 core/dynamic 双层（稳定画像 + 近期动态分离）。
- **在线关系顾问** —— L5 档案常驻 system prompt，DeepSeek-V4-Pro 思考模式 + **10 个 Tool Use 工具**按需取证对话，避免空谈。
- **实时回复助手**（`/assist`）—— 接 WeFlow 消息流，对方来消息即静默防抖，拉近窗口后生成多条可直接复制的候选回复 + 军师点评。限部署者本人，与分享体系隔离。
- **定时增量蒸馏** —— 按 persona 白名单，后台定时自动「拉取新消息 → 语音转写 → 增量重跑流水线」，档案持续保鲜。
- **本地优先 / 隐私封锁** —— 原始 jsonl、所有蒸馏产物、DuckDB、SQLite 全部留在 `data/`（被 `.gitignore` 永久封锁）；仅 LLM 推理走外部 API，切到本地模型即可完全离线。

## 架构

同一份 L5 档案在对话期按请求参数 `self` 切换为「我方 / 对方 / 客观」立场，避免单一视角偏置。三条产品线共享这份档案：

```mermaid
flowchart LR
    raws["聊天 jsonl<br/>data/raws/"] --> offline["① 离线五层蒸馏<br/>L1→L5（run_pipeline.py）"]
    offline --> l5["L5 全景档案"]
    l5 --> online["② 在线关系顾问<br/>10 工具取证对话"]
    l5 --> realtime["③ 实时回复助手<br/>候选回复 + 军师点评"]
```

10 个在线工具（定义在 `analyzer/agent.py:TOOLS`）：

- **取证 7**：`search_l1`（L1 语义检索）、`query_sql`（原始消息统计）、`get_window`（拉指定日期前后 N 条）、`get_month_profile`（L3 月度画像）、`get_week_profile`（L2 周报）、`get_fact`（按 key 取长期事实）、`list_facts`（按前缀列事实 key）
- **关系 1**：`query_relation`（时序关系图谱）
- **思考 2**：`make_plan`、`self_check`（不查数据，用于规划与自检）

> 完整分层架构图（离线 / 在线 / 实时三子图）见 [架构文档](docs/architecture/agent-tools.md)。

## 快速开始

### 1. Docker 一键（推荐）

```bash
docker compose up -d   # → http://localhost:8787
```

容器首次启动会把 `examples/baked/demo/` 的预烘焙产物幂等 seed 到 `data/personas/demo/`，**无需 LLM key 即可浏览主界面与 demo 档案**（`WEFLOW_AUTH_ENABLED` 默认关，不需登录）。

要真正 chat，先填 key 再起服务：

```bash
cp .env.example .env   # 填入 DEEPSEEK_API_KEY
docker compose up -d
```

> 首次 chat 触发 `search_l1` 时会从 HuggingFace lazy 下载向量模型（默认 `BAAI/bge-base-zh-v1.5`，约 409MB，国内可 `export HF_ENDPOINT=https://hf-mirror.com` 加速）。镜像约 1.7GB。

### 2. 从源码跑

```bash
# 装依赖（推荐 uv）
uv sync --extra dev

# 准备数据：把 WeFlow 导出的 jsonl 放到 data/raws/<persona>/full_*.jsonl
uv run python run_pipeline.py --persona <你的 persona>

# 一体化生产模式：单进程 serve API + 静态前端
bash scripts/build_web.sh
uv run python -m server.run            # → http://localhost:8787
```

开发模式（前后端分离 hot-reload）：

```bash
WEFLOW_DEV=1 uv run python -m server.run   # 8787，编辑 server/ analyzer/ 自动 reload
cd web && npm install && npm run dev       # 5173
```

### 3. 实时回复助手 / 定时增量（可选）

接 WeFlow 实时消息流后，可在 `/assist` 页对进行中的对话获取候选回复，也可让 server 后台定时增量蒸馏：

- 在 `.env` 填 `WEFLOW_API_TOKEN`，并在管理后台「档案」tab 给要接管的 persona 配上对方 wxid
- 回复助手默认开（`WEFLOW_REPLY_SUGGEST=1`），访问 `/assist`（限管理员）
- 定时增量默认关，设 `WEFLOW_SYNC_INTERVAL_MINUTES=<分钟>` 开启

详见 [配置参考](docs/CONFIG.md) 与 [回复助手文档](docs/architecture/reply-assist.md)。

## 模型分工

| 用途 | 模型 | 说明 |
|---|---|---|
| L1 / L2 / L3 / L4 蒸馏 | `deepseek-v4-flash` | 便宜 5x，结构化输出够用 |
| L5 档案 + 在线对话 + 回复助手 | `deepseek-v4-pro` + 思考模式 | 少量、关键、需推理 |
| Embedding | 本地 `BAAI/bge-base-zh-v1.5` | 中文专精，409MB CPU 跑得动 |

切换模型只需改 [`config/models.yaml`](config/models.yaml) 的 `fast` / `pro` 字段（LiteLLM provider 前缀，例如 `openai/gpt-4o-mini`）。

## 隐私边界

> **导入任何聊天前，必须取得对方知情同意**。本工具不为你处理法律责任。

- 原始 jsonl / 所有蒸馏产物 / DuckDB / SQLite 全部留 `data/`，被 `.gitignore` 永久封锁
- 仅 LLM 推理走外部 API；切到本地模型（`ollama/...`、`vllm/...`）即可完全离线
- 多人共享部署请开启 `WEFLOW_AUTH_ENABLED=1` 并跑 `scripts/init_admin.py` 铸管理员令牌；分享体系与管理员体系完全独立，分享链接（`?s=`）只绑 persona + 允许视角白名单
- 安全披露请走 [`SECURITY.md`](SECURITY.md)；issue / PR 严禁贴未脱敏的真实聊天片段

## 成本预估

以 20 万条聊天为例：

| 阶段 | 调用次数 | 模型 | 成本 |
|---|---|---|---|
| L1 蒸馏 | ~3000 | v4-flash | ¥10-20 |
| L2/L3/L4 聚合 | ~70 | v4-flash | ¥1-2 |
| L5 终极 | 1 | v4-pro + thinking | ¥1-2 |
| **离线总计** | | | **¥15-25** |
| 每次对话 | L5 命中 DeepSeek 缓存 | v4-pro | ¥0.05-0.2 |

## 文档

完整文档见 [文档站](docs/index.md)：

- [5 分钟跑通](docs/concepts/quickstart.md) · [五层蒸馏白皮书](docs/concepts/five-layer-distillation.md) · [常见问题](docs/concepts/faq.md)
- [配置参考](docs/CONFIG.md) · [persona 管理](docs/usage/persona.md) · [导入数据](docs/usage/importers.md) · [评估集](docs/usage/evals.md)
- [Agent 工具](docs/architecture/agent-tools.md) · [回复助手](docs/architecture/reply-assist.md) · [Prompt 版本](docs/architecture/prompt-versioning.md)
- [Docker 部署](docs/ops/deploy.md) · [快照备份](docs/ops/backup.md)

## 贡献

欢迎参与，动手前请先读 [贡献指南](CONTRIBUTING.md) 与 [行为准则](CODE_OF_CONDUCT.md)。

改 prompt / 架构的 PR 必须附 `evals/baseline.json` 前后对比：

```bash
uv run python scripts/eval.py --baseline --rejudge evals/baseline.json
```

## License

[AGPL-3.0-or-later](LICENSE) · Copyright (C) 2026 fate-rain
