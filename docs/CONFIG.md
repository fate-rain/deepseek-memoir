# 配置参考

> 所有可调项目环境变量的单一事实源。代码侧由 [`analyzer/config.py:Settings`](../analyzer/config.py) 收口（O3-2 / O4 落地）。

## 加载顺序

1. **shell 已 export 的环境变量**（最高优先；临时调试用 `WEFLOW_DEV=1 python -m server.run` 不会被 `.env.local` 覆盖）
2. **仓库根 `.env.local`**（[`.env.local.example`](../.env.local.example) 是模板，被 `.gitignore` 忽略，专门放 dev 期间的私密 key）
3. **字段 `default` 值**（见下表）

> Docker / 一体化部署用 `.env` 而非 `.env.local`，模板见 [`.env.example`](../.env.example)；compose 通过 `env_file: .env` 注入到容器内。

---

## 项目 env（`WEFLOW_*`）

| env | 默认 | 说明 | 读取位置 |
|---|---|---|---|
| `WEFLOW_DATA_DIR` | `data` | 数据根目录；测试隔离用，容器内由 volume 挂载到默认值 | [`analyzer/paths.py`](../analyzer/paths.py) `DATA_DIR` |
| `WEFLOW_PROMPT_VERSION` | `v1` | prompt 版本目录（`prompts/v1/...`），切版本无需改代码 | [`analyzer/prompt_loader.py`](../analyzer/prompt_loader.py) `current_version()` |
| `WEFLOW_BIND_HOST` | `0.0.0.0` | uvicorn 监听 host；本机 launchd 部署可改 `127.0.0.1` | [`server/run.py`](../server/run.py) |
| `WEFLOW_BIND_PORT` | `8787` | uvicorn 监听端口 | [`server/run.py`](../server/run.py) |
| `WEFLOW_DEV` | `0` | `=1` 开 `uvicorn --reload`，监听 `server/` `analyzer/` | [`server/run.py`](../server/run.py) |
| `WEFLOW_CORS_ORIGINS` | `""` | 额外 CORS 白名单，逗号分隔（默认仅放行本机 dev 正则；同源单容器无需配） | [`server/app.py`](../server/app.py) |
| `WEFLOW_BASE_URL` | `""` | admin 后台生成分享链接（`?s=`）/ `init_admin.py` 打印登录链接（`?k=`）时的 base；缺省用 `request.url` 推 | [`server/admin_shares.py`](../server/admin_shares.py) `_share_link()` |
| `WEFLOW_AUTH_ENABLED` | `0` | `=1` 强制启用管理员令牌 + 分享凭证鉴权；默认关，匿名走 default persona | [`server/auth.py`](../server/auth.py) `auth_enabled()` |
| `WEFLOW_DEMO_READONLY` | `0` | `=1` 公开演示站只读：禁 `/api/admin`、`/api/pipeline` 写操作（建删分享、触发流水线），放行 chat/读。与鉴权正交 | [`server/auth.py`](../server/auth.py) `demo_readonly()` |
| `WEFLOW_HIDDEN_PERSONAS` | `""` | 隐藏 persona 名单（逗号分隔）：正式版藏掉示例对象（`demo`）。切换器/列表不展示、default 不回退到它；数据仍保留、registry 不改。分享链接绑定的 persona 不受影响 | [`analyzer/paths.py`](../analyzer/paths.py) `hidden_personas()` / `visible_personas()` |
| `WEFLOW_COOKIE_SECURE` | `0` | https 生产必开 = `1`；本地 http 开发保持 `0` | [`server/auth.py`](../server/auth.py) `cookie_secure()` |
| `WEFLOW_SECRET_KEY` | `None` | 会话签名 secret；缺省走 `data/auth.sqlite:meta.session_secret` 持久化 | [`analyzer/auth_store.py`](../analyzer/auth_store.py) `get_or_create_secret_key()` |
| `WEFLOW_API_BASE` | `http://host.docker.internal:5031` | WeFlow HTTP API 基址；本机直跑改 `http://127.0.0.1:5031` | [`analyzer/importer_weflow.py`](../analyzer/importer_weflow.py) / [`scripts/pull_weflow.py`](../scripts/pull_weflow.py) |
| `WEFLOW_API_TOKEN` | `None` | WeFlow Access Token；绑 0.0.0.0 时必填，pull/watch 启动会校验非空 | [`scripts/pull_weflow.py`](../scripts/pull_weflow.py) / [`scripts/watch_weflow.py`](../scripts/watch_weflow.py) |
| `WEFLOW_REPLY_SUGGEST` | `1` | 回复助手快路径总开关；置 0 后 `/api/reply-suggest/stream` 直接报错不订阅（完整功能见 [回复助手](architecture/reply-assist.md)） | [`server/reply_suggest.py`](../server/reply_suggest.py) |
| `WEFLOW_REPLY_IDLE_SECONDS` | `10` | 对方连发多条时的静默防抖秒数：最后一条之后静默这么久才生成一次建议 | [`server/reply_suggest.py`](../server/reply_suggest.py) |
| `WEFLOW_REPLY_WINDOW_HOURS` | `24` | 近期上下文窗口时长（小时）：pull「近 X 小时」消息喂 LLM；请求 `?hours=` 可临时覆盖（clamp 0.1~168） | [`server/reply_suggest.py`](../server/reply_suggest.py) |
| `WEFLOW_REPLY_WINDOW_LIMIT` | `500` | 上下文窗口条数封顶（安全上限，仅防误传超大值/极端热聊；正常 24h 内不设实际约束） | [`analyzer/config.py`](../analyzer/config.py) → [`analyzer/importer_weflow.py`](../analyzer/importer_weflow.py) `pull_recent_window` |
| `WEFLOW_REPLY_DEPTH` | `l5` | 蒸馏深度档：`l5`（最快）/ `facts`（L5+事实摘要）/ `tools`（L5+工具检索，最准最慢）；请求 `?depth=` 可临时覆盖 | [`analyzer/agent.py`](../analyzer/agent.py) `suggest_replies` |
| `WEFLOW_REPLY_MAX_ITEMS` | `5` | 每次生成的候选回复条数；请求 `?n=` 可临时覆盖（clamp 1~8） | [`server/reply_suggest.py`](../server/reply_suggest.py) `resolve_max_items` |
| `WEFLOW_REPLY_STYLE_SAMPLES` | `24` | few-shot 注入本人真实原话的采样条数（让候选更像本人随手发的微信）；`0` 关闭 few-shot，回退档案里的风格描述 | [`analyzer/agent.py`](../analyzer/agent.py) `_self_style_samples` |

## LLM provider key

下列 env 由 [LiteLLM](https://github.com/BerriAI/litellm) 按 provider 前缀**自动从 `os.environ` 读取**，`Settings` 中的字段声明用于让 `pydantic-settings` 把 `.env.local` 加载到进程 `os.environ`（供 LiteLLM 后续取用），同时给本文档提供事实源。

| env | 何时需要 |
|---|---|
| `DEEPSEEK_API_KEY` | 默认 `fast` / `pro` 档（[`config/models.yaml`](../config/models.yaml)）必填 |
| `OPENAI_API_KEY` | 切到 `openai/*` 模型时 |
| `ANTHROPIC_API_KEY` | 切到 `anthropic/*` 模型时 |
| `GEMINI_API_KEY` | 切到 `gemini/*` 模型时 |

---

## 例外：框架级 env（**不**进 `Settings`）

部分环境变量是上游框架的标准约定，跨项目语义统一，由框架自身直接 `os.environ.get(...)` 读取，故保留在原读取处而不收口到 `analyzer/config.py`：

| env | 框架 | 位置 | 作用 |
|---|---|---|---|
| `HF_HOME` | HuggingFace | [`analyzer/store.py`](../analyzer/store.py) `_hf_local_cache_dir()` | 向量模型缓存目录 |
| `HF_HUB_OFFLINE` | HuggingFace | [`analyzer/store.py`](../analyzer/store.py) `get_encoder()` | 强制离线模式（仅在本地缓存完整时由代码 `setdefault`） |
| `TRANSFORMERS_OFFLINE` | transformers | [`analyzer/store.py`](../analyzer/store.py) `get_encoder()` | 同上 |

---

## 开发者：新增 env 该怎么做

1. 在 [`analyzer/config.py:Settings`](../analyzer/config.py) 加一个字段 + alias + default
2. 业务模块 `from analyzer.config import settings` 后 `settings.<field>` 读取，**不**写 `os.environ.get(...)`
3. 本文档表格补一行
4. 视情况更新 [`.env.example`](../.env.example) / [`.env.local.example`](../.env.local.example) 模板
5. 跑 `rg "os\.environ" analyzer/ server/`，确认仅 `analyzer/config.py` 与 `analyzer/store.py`（HF 例外）出现
