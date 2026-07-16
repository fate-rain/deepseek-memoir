"""env 配置单点收口（O3-2 / O4 落地）。

> 历史散落点：`analyzer/paths.py` / `prompt_loader.py` / `auth_store.py` /
> `client.py` / `server/{app,auth,run}.py` 各自 `os.environ.get(...)`，
> 外部用户不知道哪些 env 可调，文档（`docs/CONFIG.md`）与代码长期漂移。

收口策略：

1. 项目 env（`WEFLOW_*` 与各家 LLM provider key）全部声明在 `Settings`，
   由 [pydantic-settings](https://docs.pydantic.dev/latest/usage/pydantic_settings/)
   自动从 shell env + 仓库根 `.env.local` 加载（前者优先）
2. 业务模块统一 `from analyzer.config import settings` 读取，禁止再写 `os.environ`
3. 模块级单例（`get_settings`）+ 模块级 `__getattr__`：
   - `from analyzer.config import settings` 触发懒加载
   - 测试可 `reload_settings()` 强制重读 env

例外（**不**进 Settings，保留 `os.environ`）：

- **HuggingFace 框架约定**（`HF_HOME` / `HF_HUB_OFFLINE` / `TRANSFORMERS_OFFLINE`）：
  这些是 `sentence-transformers` / `transformers` 自身直接读取的标准变量，
  跨项目共用语义；写在 `analyzer/store.py` 内并配 explanatory comment
- **LiteLLM provider 自动读 env**：`litellm` 按 provider 前缀
  （`DEEPSEEK_API_KEY` / `OPENAI_API_KEY` ...）自动从 `os.environ` 读 key，
  Settings 只**声明**这些字段（让 `.env.local` 能加载到 `os.environ`），
  不主动注入 `litellm.api_key`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """所有 `WEFLOW_*` env + LLM provider key 的单点声明。

    加载顺序（pydantic-settings 默认）：
    1. shell 已 export 的环境变量（最高优先）
    2. 仓库根 `.env.local`
    3. 字段 `default` 值
    """

    model_config = SettingsConfigDict(
        env_file=str(_REPO_ROOT / ".env.local"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- 路径与运行时 ----
    data_dir: Path = Field(default=Path("data"), alias="WEFLOW_DATA_DIR")
    prompt_version: str = Field(default="v1", alias="WEFLOW_PROMPT_VERSION")
    # 构建期由 Dockerfile 烘入的镜像版本（git describe）；本地直跑缺省 dev。
    # 仅用于 /api/meta 回显，便于确认线上跑的是哪版。
    version: str = Field(default="dev", alias="WEFLOW_VERSION")
    # chat 每轮回答结束后是否额外生成「追问建议」（fast 档轻量调用）；置 0 关闭
    followups: bool = Field(default=True, alias="WEFLOW_FOLLOWUPS")
    # 渲染对话时间给 LLM 时用的时区（IANA 名）。容器默认 UTC 会把北京 12:47 显示成 04:47，
    # 故显式固定，不依赖容器本地时区。非法值在渲染处回退到机器本地时区。
    display_tz: str = Field(default="Asia/Shanghai", alias="WEFLOW_TZ")

    # ---- HTTP / 启动 ----
    bind_host: str = Field(default="0.0.0.0", alias="WEFLOW_BIND_HOST")
    bind_port: int = Field(default=8787, alias="WEFLOW_BIND_PORT")
    cors_origins: str = Field(default="", alias="WEFLOW_CORS_ORIGINS")
    dev: bool = Field(default=False, alias="WEFLOW_DEV")
    base_url: str | None = Field(default=None, alias="WEFLOW_BASE_URL")

    # ---- WeFlow 数据源（方向 A：实时数据通道）----
    # 容器内默认经 host.docker.internal 访问宿主机 WeFlow；本机直跑改成 127.0.0.1。
    weflow_api_base: str = Field(
        default="http://host.docker.internal:5031", alias="WEFLOW_API_BASE"
    )
    # 绑 0.0.0.0 时这是唯一的承重墙；pull/watch 启动会校验非空。
    weflow_api_token: str | None = Field(default=None, alias="WEFLOW_API_TOKEN")
    # 定时增量蒸馏间隔（分钟）：0=关闭（默认）；>0 时 server 起后台任务每隔这么久
    # 对所有配了 weflow_talker 的 persona 串行跑一次 sync_once。
    weflow_sync_interval_minutes: int = Field(default=0, alias="WEFLOW_SYNC_INTERVAL_MINUTES")

    # ---- WeFlow 回复助手（快路径：动态回复建议）----
    # 总开关；关闭后 /api/reply-suggest/stream 直接报错，不订阅 WeFlow。
    reply_suggest: bool = Field(default=True, alias="WEFLOW_REPLY_SUGGEST")
    # 对方连发多条时的静默防抖秒数：最后一条之后静默这么久才生成一次建议。
    reply_idle_seconds: float = Field(default=10.0, alias="WEFLOW_REPLY_IDLE_SECONDS")
    # 近期上下文窗口时长（小时）：轻量 pull「近 X 小时」内的消息喂给 LLM。可经 ?hours= 覆盖。
    reply_window_hours: float = Field(default=24.0, alias="WEFLOW_REPLY_WINDOW_HOURS")
    # 上下文窗口条数封顶（安全上限，仅防误传超大值/极端热聊；正常 24h 内不设实际约束）。
    reply_window_limit: int = Field(default=500, alias="WEFLOW_REPLY_WINDOW_LIMIT")
    # 蒸馏产物用多深：l5（仅 L5，最快）/ facts（L5+事实摘要）/ tools（L5+工具循环，最准最慢）。
    # 非法值在 suggest_replies / resolve_depth 内回退 l5；请求 ?depth= 可临时覆盖。
    reply_depth: str = Field(default="l5", alias="WEFLOW_REPLY_DEPTH")
    # 每次生成的候选回复条数；请求 ?n= 可临时覆盖（clamp 见 resolve_max_items）。
    reply_max_items: int = Field(default=5, alias="WEFLOW_REPLY_MAX_ITEMS")
    # few-shot 本人真实原话的采样条数（0 关闭 few-shot，回退档案风格描述）。
    reply_style_samples: int = Field(default=24, alias="WEFLOW_REPLY_STYLE_SAMPLES")

    # ---- 认证 ----
    auth_enabled: bool = Field(default=False, alias="WEFLOW_AUTH_ENABLED")
    cookie_secure: bool = Field(default=False, alias="WEFLOW_COOKIE_SECURE")
    secret_key: str | None = Field(default=None, alias="WEFLOW_SECRET_KEY")
    # 公开演示站只读：禁用 /api/admin、/api/pipeline 的写操作（建/删用户、发吊销链接、
    # 触发流水线），放行 chat/login。与 auth_enabled 正交——本地 dev 关 auth 仍可写。
    demo_readonly: bool = Field(default=False, alias="WEFLOW_DEMO_READONLY")
    # 隐藏 persona 名单（逗号分隔）：prod 用它藏掉 demo（示例对象）。
    # 只影响列表展示 + default 回退 + 管理员选中校验，不删数据、不改 personas.yaml。
    # 分享链接绑定的 persona 即便在名单里也照常放行（显式授权，不受此影响）。
    hidden_personas: str = Field(default="", alias="WEFLOW_HIDDEN_PERSONAS")

    # ---- LLM provider key ----
    # 字段在此声明，主要为了：
    # (a) `.env.local` 被 pydantic-settings 加载时同步注入 os.environ，让 LiteLLM 能读到
    # (b) docs/CONFIG.md 有单一事实源
    # 业务代码不直接读这几个字段——LiteLLM 按 provider 前缀自动取。
    deepseek_api_key: str | None = Field(default=None, alias="DEEPSEEK_API_KEY")
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")

    @property
    def cors_origins_list(self) -> list[str]:
        """`WEFLOW_CORS_ORIGINS` 逗号分隔字符串 → trim 后的非空列表。"""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


# ============================================================
# 单例 + 模块级懒加载
# ============================================================

_settings: Settings | None = None


def get_settings() -> Settings:
    """单例 `Settings`；首次调用时实例化并缓存。"""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reload_settings() -> Settings:
    """强制重新加载 env（测试隔离用）。"""
    global _settings
    _settings = Settings()
    return _settings


def __getattr__(name: str) -> Any:
    """模块级懒加载：`from analyzer.config import settings`。"""
    if name == "settings":
        return get_settings()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
