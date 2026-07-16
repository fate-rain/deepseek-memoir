"""Provider-agnostic LLM 客户端：LiteLLM + DuckDB 缓存 + JSON 修复。

P1-1 落地：所有 LLM 调用通过 [LiteLLM](https://github.com/BerriAI/litellm) 路由，
模型选型由 `config/models.yaml` 控制（两档 `fast` / `pro`），按 LiteLLM 的
`provider/model` 形式命名（例如 `deepseek/deepseek-v4-flash`、`gemini/gemini-2.5-pro`）。

- API key：LiteLLM 按 provider 前缀自动从环境变量读取
  （`DEEPSEEK_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` ...）
- API key 加载顺序（前者命中即用，不再 fallback）：
  1. shell 已 export 的环境变量（最高优先；避免 .env.local 误覆盖临时调试用 key）
  2. 仓库根 `.env.local`（gitignore，本地私密 key）
  缺失对应 provider 的 key 时，LiteLLM 在首次调用处直接 raise AuthenticationError
- 缓存：所有调用按 `md5(model + messages + 关键参数)` 哈希缓存到
  `<P>/llm_cache.duckdb`；model 字段含 provider 前缀，换模型自动失效
- thinking / reasoning_effort：原样透传给 LiteLLM，由其按 provider 适配
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import duckdb
import litellm
import yaml
from dotenv import load_dotenv
from tenacity import retry, stop_after_attempt, wait_exponential

from .logging_setup import get_logger
from .paths import llm_cache_db_path, llm_calls_db_path
from .prompt_loader import current_version as _current_prompt_version

logger = get_logger("client")

MODELS_CFG_PATH = Path(__file__).resolve().parent.parent / "config" / "models.yaml"

# 从仓库根 `.env.local` 加载 API key。`override=False` 让 shell 已 export
# 的变量优先（临时换 key 调试场景常用）；只在 env 缺失时填入文件值。
# 不再内置兜底 key——缺失对应 provider 的 KEY 时由 LiteLLM 在调用处直接 raise。
_ENV_LOCAL_PATH = Path(__file__).resolve().parent.parent / ".env.local"
if _ENV_LOCAL_PATH.exists():
    load_dotenv(_ENV_LOCAL_PATH, override=False)

# DuckDB 不支持同进程多写连接，L1 蒸馏的 ThreadPoolExecutor 会并发命中，
# 用单连接 + Lock 串行化读写（操作都是单行 KV，热路径不会成为瓶颈）。
# P1-5 起 cache/calls 都按 persona 路由，dict[persona] → 连接懒加载。
_cache_cons: dict[str, duckdb.DuckDBPyConnection] = {}
_cache_lock = threading.Lock()

# data/personas/<id>/llm_calls.sqlite：每次 LLM 调用追加一行（含 cache 命中），P1-2 要求
_calls_cons: dict[str, sqlite3.Connection] = {}
_calls_lock = threading.Lock()

_models_cfg: dict[str, str] | None = None


def _load_models_cfg() -> dict[str, str]:
    """读取 config/models.yaml；缺文件 / 缺键时退回 DeepSeek 默认值。"""
    global _models_cfg
    if _models_cfg is not None:
        return _models_cfg
    defaults = {
        "fast": "deepseek/deepseek-v4-flash",
        "pro": "deepseek/deepseek-v4-pro",
        "embedding": "BAAI/bge-base-zh-v1.5",
    }
    try:
        with open(MODELS_CFG_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except FileNotFoundError:
        data = {}
    cfg = {**defaults, **{k: str(v) for k, v in data.items() if v}}
    _models_cfg = cfg
    return cfg


def __getattr__(name: str) -> Any:
    """模块级懒加载：`from .client import MODEL_FAST` 时按需读 yaml。

    保留 `MODEL_FAST` / `MODEL_PRO` 这两个历史 API 名，让 distill/eval 无需改动。
    """
    if name == "MODEL_FAST":
        return _load_models_cfg()["fast"]
    if name == "MODEL_PRO":
        return _load_models_cfg()["pro"]
    if name == "MODEL_EMBEDDING":
        return _load_models_cfg()["embedding"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _get_cache_con(persona: str) -> duckdb.DuckDBPyConnection:
    con = _cache_cons.get(persona)
    if con is None:
        path = llm_cache_db_path(persona)
        path.parent.mkdir(parents=True, exist_ok=True)
        con = duckdb.connect(str(path))
        # schema 含 P1-2 预留字段（model / prompt_version / content_hash），现在写空也无害
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_cache (
                key            VARCHAR PRIMARY KEY,
                model          VARCHAR,
                prompt_version VARCHAR,
                content_hash   VARCHAR,
                response       BLOB,
                created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        _cache_cons[persona] = con
    return con


def _cache_get(persona: str, key: str) -> str | None:
    with _cache_lock:
        con = _get_cache_con(persona)
        row = con.execute("SELECT response FROM llm_cache WHERE key = ?", [key]).fetchone()
    if row is None or row[0] is None:
        return None
    return bytes(row[0]).decode("utf-8")


def _cache_put(persona: str, key: str, model: str, content: str) -> None:
    with _cache_lock:
        con = _get_cache_con(persona)
        con.execute(
            "INSERT OR REPLACE INTO llm_cache (key, model, response) VALUES (?, ?, ?)",
            [key, model, content.encode("utf-8")],
        )


def _cache_delete(persona: str, key: str) -> bool:
    with _cache_lock:
        con = _get_cache_con(persona)
        before = con.execute("SELECT COUNT(*) FROM llm_cache WHERE key = ?", [key]).fetchone()[0]
        if not before:
            return False
        con.execute("DELETE FROM llm_cache WHERE key = ?", [key])
    return True


def _get_calls_con(persona: str) -> sqlite3.Connection:
    """单例 sqlite 连接 + schema 自建（按 persona 路由）。

    `check_same_thread=False`：所有写入都通过 `_calls_lock` 串行化，多线程安全。
    schema 不带 persona 字段（已落到独立文件，字段冗余）。
    """
    con = _calls_cons.get(persona)
    if con is None:
        path = llm_calls_db_path(persona)
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), check_same_thread=False)
        # WAL + synchronous=NORMAL：日志库写入频繁，进程被强杀时 WAL 比默认
        # rollback journal 抗损坏能力更强（历史上这里出现过 malformed 损坏）。
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS llm_calls (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                ts                TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                model             TEXT NOT NULL,
                prompt_version    TEXT NOT NULL,
                input_hash        TEXT NOT NULL,
                output_hash       TEXT NOT NULL,
                prompt_tokens     INTEGER,
                completion_tokens INTEGER,
                cost_usd          REAL,
                cache_hit         INTEGER NOT NULL,
                latency_ms        INTEGER
            )
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_llm_calls_ts ON llm_calls(ts)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_llm_calls_pv ON llm_calls(prompt_version)")
        con.commit()
        _calls_cons[persona] = con
    return con


def _log_call(
    *,
    persona: str,
    model: str,
    prompt_version: str,
    input_hash: str,
    output_hash: str,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    cost_usd: float | None,
    cache_hit: bool,
    latency_ms: int,
) -> None:
    """追加一行调用日志；日志写入失败不能拖垮主调用链。"""
    try:
        with _calls_lock:
            con = _get_calls_con(persona)
            con.execute(
                """
                INSERT INTO llm_calls
                    (model, prompt_version, input_hash, output_hash,
                     prompt_tokens, completion_tokens, cost_usd, cache_hit, latency_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    model,
                    prompt_version,
                    input_hash,
                    output_hash,
                    prompt_tokens,
                    completion_tokens,
                    cost_usd,
                    1 if cache_hit else 0,
                    latency_ms,
                ),
            )
            con.commit()
    except Exception as e:
        logger.warning("llm_calls log 写入失败（已忽略）：%s", e)


def _cache_key(model: str, messages: list[dict], extra: dict[str, Any]) -> str:
    payload = json.dumps(
        {"model": model, "messages": messages, "extra": extra},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def _build_extra(
    json_mode: bool,
    temperature: float,
    max_tokens: int | None,
    thinking: bool | None,
    reasoning_effort: str | None,
    tools: list[dict] | None,
    tool_choice: str | dict | None,
) -> dict[str, Any]:
    """构造与 call_llm 内部一致的 extra 字典（用于复算 cache key）。"""
    return {
        "json_mode": json_mode,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "thinking": thinking,
        "reasoning_effort": reasoning_effort,
        "tools": tools,
        "tool_choice": tool_choice,
    }


def _clear_cache(persona: str, model: str, messages: list[dict], extra: dict[str, Any]) -> bool:
    """删除指定 (model, messages, extra) 对应的缓存条目，返回是否删除成功。"""
    return _cache_delete(persona, _cache_key(model, messages, extra))


@retry(stop=stop_after_attempt(5), wait=wait_exponential(min=2, max=30))
def call_llm(
    messages: list[dict],
    *,
    persona: str,
    model: str | None = None,
    json_mode: bool = False,
    use_cache: bool = True,
    temperature: float = 0.3,
    max_tokens: int | None = None,
    thinking: bool | None = False,
    reasoning_effort: str | None = None,
    tools: list[dict] | None = None,
    tool_choice: str | dict | None = None,
    prompt_version: str | None = None,
) -> str:
    """调用 LLM，返回 message.content 字符串。

    - `persona`（必传）：决定写哪个 llm_cache.duckdb / llm_calls.sqlite。
      P1-5 起所有 LLM 缓存与调用日志按 persona 隔离。
    - `model`：LiteLLM 风格 `provider/model`；为 None 时使用 `fast` 档（见 config/models.yaml）
    - `json_mode=True`：开启 response_format=json_object（要求 messages 中提到 JSON）
    - `thinking`：True=启用思考 / False=显式禁用 / None=不传（用 API 默认）
      DeepSeek-V4 系列默认会开启思考模式吃掉大量 tokens，
      L1/L2/L3 这种结构化蒸馏强烈建议 thinking=False 以省钱提速
    - `tools` / `tool_choice`：工具调用相关参数（Agent 模式见 agent.py 的 litellm.completion）
    - `use_cache=True`：按内容哈希命中磁盘缓存（空内容不缓存，避免污染）
    - `prompt_version`：写入 `data/personas/<persona>/llm_calls.sqlite` 的元数据；
      为 None 时取 env `WEFLOW_PROMPT_VERSION`（默认 `v1`）。仅打标，不影响 prompt 内容本身。
    """
    if model is None:
        model = _load_models_cfg()["fast"]
    pv = prompt_version or _current_prompt_version()

    extra = _build_extra(
        json_mode, temperature, max_tokens, thinking, reasoning_effort, tools, tool_choice
    )
    key = _cache_key(model, messages, extra)

    if use_cache:
        t0 = time.perf_counter()
        cached = _cache_get(persona, key)
        if cached:
            _log_call(
                persona=persona,
                model=model,
                prompt_version=pv,
                input_hash=key,
                output_hash=hashlib.md5(cached.encode("utf-8")).hexdigest(),
                prompt_tokens=None,
                completion_tokens=None,
                cost_usd=0.0,
                cache_hit=True,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            return cached

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    if thinking is True:
        kwargs["extra_body"] = {"thinking": {"type": "enabled"}}
    elif thinking is False:
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    if tools is not None:
        kwargs["tools"] = tools
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    t0 = time.perf_counter()
    resp = litellm.completion(**kwargs)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    content = resp.choices[0].message.content or ""

    if content:
        _cache_put(persona, key, model, content)

    usage = getattr(resp, "usage", None)
    prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
    completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
    cost_usd: float | None
    try:
        cost_usd = litellm.completion_cost(completion_response=resp)
    except Exception:
        cost_usd = None

    _log_call(
        persona=persona,
        model=model,
        prompt_version=pv,
        input_hash=key,
        output_hash=hashlib.md5(content.encode("utf-8")).hexdigest(),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost_usd,
        cache_hit=False,
        latency_ms=latency_ms,
    )
    return content


def _try_parse_json(raw: str) -> dict | None:
    """多策略解析 JSON：
    1) 严格 json.loads
    2) 截取首尾 {...} 后再 json.loads
    3) json_repair 修复（处理 LLM 常见的未转义引号/缺逗号/尾随逗号/markdown 包裹等）
    任一策略成功且结果为 dict 即返回，全部失败返回 None。
    """
    if not raw:
        return None

    try:
        v = json.loads(raw)
        if isinstance(v, dict):
            return v
    except json.JSONDecodeError:
        pass

    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        sub = raw[start : end + 1]
        try:
            v = json.loads(sub)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    else:
        sub = raw

    try:
        from json_repair import repair_json

        v = repair_json(sub, return_objects=True)
        if isinstance(v, dict) and v:
            return v
    except Exception:
        pass

    return None


def call_llm_json(
    messages: list[dict],
    *,
    persona: str,
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int | None = None,
    thinking: bool | None = False,
    reasoning_effort: str | None = None,
    use_cache: bool = True,
    max_retries: int = 2,
    prompt_version: str | None = None,
) -> dict:
    """调用 LLM 并解析为 dict，自带 JSON 修复与坏缓存清理。

    流程：
    1) 调 LLM（按需用缓存）→ 多策略解析（json_repair 兜底）
    2) 若解析失败，且当次用了缓存：删除该缓存（很可能是历史坏响应粘住）
    3) 重新调 LLM（不用缓存）再尝试，最多 `max_retries` 次
    4) 全部失败抛 ValueError，由上层 try/except 兜住（distill_l1_all 已有）
    """
    if model is None:
        model = _load_models_cfg()["fast"]

    extra = _build_extra(
        json_mode=True,
        temperature=temperature,
        max_tokens=max_tokens,
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        tools=None,
        tool_choice=None,
    )

    last_raw = ""
    for attempt in range(max_retries + 1):
        attempt_use_cache = use_cache and attempt == 0
        raw = call_llm(
            messages,
            persona=persona,
            model=model,
            json_mode=True,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            use_cache=attempt_use_cache,
            prompt_version=prompt_version,
        )
        last_raw = raw
        parsed = _try_parse_json(raw)
        if parsed is not None:
            return parsed
        if attempt_use_cache:
            _clear_cache(persona, model, messages, extra)

    snippet = (last_raw or "")[:200].replace("\n", "\\n")
    raise ValueError(
        f"JSON 解析失败（已重试 {max_retries} 次 + json_repair 兜底）。原始响应预览: {snippet}..."
    )
