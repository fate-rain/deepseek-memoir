"""Headless 对话内核：把 chat_once 重写为事件生成器，CLI 与 Web 都消费同一份事件流。

事件协议（每个事件都是 dict）：
- {"type": "reasoning_delta", "text": str}        # 思考增量（仅在 thinking 模式下出现）
- {"type": "text_delta", "text": str}             # 助手 content 增量
- {"type": "assistant_message", "message": dict}  # 一轮 LLM 结束后完整 assistant dict（含 tool_calls/reasoning_content）
- {"type": "tool_call", "id": str, "name": str, "args": dict}    # 工具调用（参数已完整解析）
- {"type": "tool_result", "id": str, "name": str, "result": str} # 工具执行返回（已截断）
- {"type": "tool_message", "message": dict}       # 完整 tool role 消息（用于回传下一轮）
- {"type": "plan", "id": str, "goal": str, "steps": list[dict]}   # P1-4 make_plan 解析结果
- {"type": "reflection", "id": str, "ok": bool, "advice": str}    # P1-4 self_check 解析结果
- {"type": "done"}                                # 自然结束（无 tool_calls）
- {"type": "suggestions", "items": [str]}         # 每轮回答后的追问建议（由 server 层补发，见 suggest_followups）
- {"type": "max_rounds_exceeded"}                 # 工具调用次数超限
- {"type": "error", "message": str}               # 异常

stream_chat 直接 mutate 传入的 messages list（追加 assistant / tool 消息），
调用方既可以靠事件流增量渲染，也可以在结束后从 messages 拿到完整对话。

P1-5 后所有公共入口都以 `persona_id` 作为必传参数；
模块级单例已改成 `dict[persona_id, resource]` 懒加载。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Generator, Iterator
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import duckdb
import litellm
from litellm.llms.custom_httpx.http_handler import HTTPHandler

from .client import MODEL_PRO, _try_parse_json, call_llm_json
from .config import settings
from .episodes import query_episodes as episodes_query
from .facts import get_fact as facts_get_fact
from .facts import list_fact_keys as facts_list_keys
from .logging_setup import get_logger
from .members import load_members
from .paths import duckdb_path, l1_vec_path, l2_path, l3_path, l5_core_path, l5_path
from .prompt_loader import load_prompt
from .prompts import EPISODE_PREDICATES
from .store import _has_complete_local_model as _model_cached
from .store import (
    embedding_model_label,
    embedding_query_prefix,
    embedding_total_bytes,
    get_encoder,
    model_download_bytes,
)

logger = get_logger("agent")

MAX_TOOL_RESULT_CHARS = 8000
# P1-3 后增加了 get_fact / list_facts 两个工具，模型经常需要"list → get → 验证"
# 三连，再叠加 search_l1 / get_window 等，原来的 8 轮容易被截断成空回答
MAX_TOOL_ROUNDS = 15

Viewpoint = Literal["p1", "p2", "objective"]
VIEWPOINTS: tuple[Viewpoint, ...] = ("p1", "p2", "objective")
DEFAULT_VIEWPOINT: Viewpoint = "objective"


# ============================================================
# 单例资源（按 persona 懒加载）
# ============================================================

_l1_vec_cons: dict[str, duckdb.DuckDBPyConnection] = {}
_duckdb_cons: dict[str, duckdb.DuckDBPyConnection] = {}
_l3_caches: dict[str, dict] = {}
_l2_caches: dict[str, dict] = {}

# DuckDB 单连接对象不允许被多线程同时 execute / fetch（游标会互相踩，
# 表现为乱序结果或 InternalException）。eval --workers > 1 / Web 多用户都会
# 触发并发。统一在此锁内串行化所有 search_l1 / query_sql / get_window 的查询。
# 与 facts.py / episodes.py 的 `_read_lock` 同一约定（每个模块自己一份）。
_read_lock = threading.Lock()

# LiteLLM 全局缓存 OpenAI / HTTPHandler 实例，多线程并发 stream=True 时
# 共享底层 httpx.Client + connection pool，跨线程关 socket 触发
# `MidStreamFallbackError: APIConnectionError [Errno 9] Bad file descriptor`。
# 修复：每线程独立一份 HTTPHandler（含独立 httpx.Client + 连接池），
# 通过 litellm.completion(client=...) 显式传入，绕开 LiteLLM 的全局缓存。
_thread_local_llm = threading.local()


def _per_thread_http_client() -> HTTPHandler:
    """返回当前线程独占的 LiteLLM HTTPHandler。"""
    h = getattr(_thread_local_llm, "http_handler", None)
    if h is None:
        h = HTTPHandler()
        _thread_local_llm.http_handler = h
    return h


def _vec_con(persona: str) -> duckdb.DuckDBPyConnection:
    """L1 向量库的只读单例连接（DuckDB VSS），按 persona 索引。"""
    con = _l1_vec_cons.get(persona)
    if con is None:
        con = duckdb.connect(str(l1_vec_path(persona)), read_only=True)
        con.execute("INSTALL vss; LOAD vss;")
        _l1_vec_cons[persona] = con
    return con


def _con(persona: str) -> duckdb.DuckDBPyConnection:
    """原始消息 DuckDB 的只读单例连接，按 persona 索引。"""
    con = _duckdb_cons.get(persona)
    if con is None:
        con = duckdb.connect(str(duckdb_path(persona)), read_only=True)
        _duckdb_cons[persona] = con
    return con


def release_db_connections(persona: str) -> None:
    """关闭并淘汰本模块缓存的 persona 只读 DuckDB 连接（chat.duckdb / l1_vec.duckdb）。

    背景：DuckDB 禁止同进程对同一 DB 文件同时持有 `read_only=True` 与 `read_only=False`
    连接（报 `Can't open a connection to same database file with a different
    configuration than existing connections`）。

    pipeline（`store.build_duckdb` / `store.build_l1_vss`）以写模式重建这两个文件前，
    必须先调用本函数撤掉 chat 侧的常驻只读单例；下次 chat 工具调用会按需重建。

    通过 `_read_lock` 串行化，避免与正在执行的 search_l1 / query_sql / get_window 抢游标。
    """
    with _read_lock:
        for cache in (_duckdb_cons, _l1_vec_cons):
            con = cache.pop(persona, None)
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass


def _truncate(s: str, n: int = MAX_TOOL_RESULT_CHARS) -> str:
    if len(s) <= n:
        return s
    return s[:n] + f"\n...[结果被截断，原长 {len(s)} 字符]"


def _rows_to_dicts(cursor, limit: int | None = None) -> list[dict]:
    columns = [d[0] for d in cursor.description] if cursor.description else []
    rows_raw = cursor.fetchmany(limit) if limit else cursor.fetchall()
    return [dict(zip(columns, r)) for r in rows_raw]


# ============================================================
# 工具实现（全部按 persona 路由）
# ============================================================


def search_l1(query: str, top_k: int = 8, *, persona: str) -> str:
    """语义检索 L1 摘要：返回最相关的 top_k 个会话片段。"""
    vec = (
        get_encoder()
        .encode([embedding_query_prefix() + query], normalize_embeddings=True)[0]
        .tolist()
    )
    with _read_lock:
        rows = (
            _vec_con(persona)
            .execute(
                # 维度跟随当前模型（切换 embedding 后须重建向量库），不再写死 1024
                f"""
            SELECT payload,
                   array_cosine_distance(vec, ?::FLOAT[{len(vec)}]) AS d
            FROM l1_vec
            ORDER BY d
            LIMIT ?
            """,
                [vec, top_k],
            )
            .fetchall()
        )

    out = []
    for payload_json, d in rows:
        p = json.loads(payload_json) if isinstance(payload_json, str) else (payload_json or {})
        out.append(
            {
                "score": round(1.0 - float(d), 3),
                "time": f"{p.get('start')} ~ {p.get('end')}",
                "n_msg": p.get("n_msg"),
                "summary": p.get("summary"),
                "topics": p.get("topics", []),
                "events": p.get("events", []),
                "key_quotes": p.get("key_quotes", []),
                "signals": p.get("signals", []),
                "unresolved": p.get("unresolved", []),
            }
        )
    return json.dumps(out, ensure_ascii=False)


def query_sql(sql: str, *, persona: str) -> str:
    """对 msgs 表执行 DuckDB SQL，返回前 200 行 JSON。"""
    try:
        with _read_lock:
            cursor = _con(persona).execute(sql)
            rows = _rows_to_dicts(cursor, limit=200)
        return json.dumps({"rows": rows, "n": len(rows)}, ensure_ascii=False, default=str)
    except Exception as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


def _load_l3_index(persona: str) -> dict:
    cache = _l3_caches.get(persona)
    if cache is None:
        path = l3_path(persona)
        if not path.exists():
            cache = {}
        else:
            items = json.loads(path.read_text(encoding="utf-8"))
            cache = {it.get("month"): it for it in items if it.get("month")}
        _l3_caches[persona] = cache
    return cache


def _load_l2_index(persona: str) -> dict:
    cache = _l2_caches.get(persona)
    if cache is None:
        path = l2_path(persona)
        if not path.exists():
            cache = {}
        else:
            items = json.loads(path.read_text(encoding="utf-8"))
            cache = {it.get("week"): it for it in items if it.get("week")}
        _l2_caches[persona] = cache
    return cache


def get_month_profile(month: str, *, persona: str) -> str:
    """返回某月份的完整 L3 月度画像 JSON。"""
    idx = _load_l3_index(persona)
    if not idx:
        return json.dumps(
            {"error": f"L3 月度数据不可用，{l3_path(persona)} 不存在"},
            ensure_ascii=False,
        )
    target = idx.get(month)
    if target is None:
        available = sorted(idx.keys())
        hint = (
            f"可用月份范围：{available[0]} ~ {available[-1]}（共 {len(available)} 个）"
            if available
            else "无任何月度记录"
        )
        return json.dumps({"error": f"未找到月份 {month}", "hint": hint}, ensure_ascii=False)
    return json.dumps(target, ensure_ascii=False)


def get_week_profile(week: str, *, persona: str) -> str:
    """返回某 ISO 周的完整 L2 周报 JSON。"""
    idx = _load_l2_index(persona)
    if not idx:
        return json.dumps(
            {"error": f"L2 周报数据不可用，{l2_path(persona)} 不存在"},
            ensure_ascii=False,
        )
    target = idx.get(week)
    if target is None:
        available = sorted(idx.keys())
        hint = (
            f"可用周范围：{available[0]} ~ {available[-1]}（共 {len(available)} 个）"
            if available
            else "无任何周报记录"
        )
        return json.dumps({"error": f"未找到周 {week}", "hint": hint}, ensure_ascii=False)
    return json.dumps(target, ensure_ascii=False)


def get_fact(key: str, *, persona: str) -> str:
    """精确查询单条事实。"""
    fact = facts_get_fact(key, persona=persona)
    if fact is None:
        # 查询不到时返回邻近 key 的提示，引导模型 list_facts 看可用 key
        candidates = facts_list_keys(persona=persona)
        prefix = key.split(":", 1)[0].split(".", 1)[0]
        hints = [k["key"] for k in candidates if k["key"].startswith(prefix)][:8]
        return json.dumps(
            {
                "error": f"未找到 key={key!r}",
                "hint_same_prefix": hints,
                "hint": "可调用 list_facts() 列出全部可用 key",
            },
            ensure_ascii=False,
        )
    return json.dumps(fact, ensure_ascii=False, default=str)


def list_facts(prefix: str | None = None, *, persona: str) -> str:
    """列出所有事实 key 及当前 value 概要，可按 prefix 过滤。"""
    rows = facts_list_keys(persona=persona, prefix=prefix)
    return json.dumps({"n": len(rows), "facts": rows}, ensure_ascii=False, default=str)


def query_relation(
    subject: str,
    predicate: str | None = None,
    object: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 30,
    *,
    persona: str,
) -> str:
    """P2-1：查询时序关系图谱（episodes.duckdb）。

    按 (subject, predicate?, object?, since?, until?) 检索 episode 时间线，
    按 `valid_from` 升序返回。subject 必传，其它可选。

    返回 JSON：{"n": int, "subject": str, "episodes": [...]}；
    每条 episode 带 polarity / intensity / evidence / chunk_id（可配合 search_l1 回溯原文）。
    subject / object 不在受控前缀（p1, p2, topic:*, event:*, place:*, person:*）时
    返回空 episode 列表。
    """
    rows = episodes_query(
        persona,
        subject=subject,
        predicate=predicate,
        object=object,
        since=since,
        until=until,
        limit=limit,
    )
    return json.dumps(
        {
            "n": len(rows),
            "subject": subject,
            "predicate": predicate,
            "object": object,
            "since": since,
            "until": until,
            "episodes": rows,
        },
        ensure_ascii=False,
        default=str,
    )


def get_window(date: str, before: int = 15, after: int = 15, *, persona: str) -> str:
    """获取某时刻前后的原始消息。"""
    try:
        sql = f"""
        WITH anchor AS (
            SELECT ts FROM msgs WHERE dt >= '{date}' ORDER BY ts LIMIT 1
        ),
        before_part AS (
            SELECT * FROM msgs
            WHERE ts < (SELECT ts FROM anchor)
            ORDER BY ts DESC LIMIT {before}
        ),
        after_part AS (
            SELECT * FROM msgs
            WHERE ts >= (SELECT ts FROM anchor)
            ORDER BY ts ASC LIMIT {after}
        )
        SELECT * FROM (
            SELECT * FROM before_part
            UNION ALL
            SELECT * FROM after_part
        ) ORDER BY ts
        """
        with _read_lock:
            cursor = _con(persona).execute(sql)
            rows = _rows_to_dicts(cursor)
        return json.dumps(
            {"anchor_date": date, "rows": rows},
            ensure_ascii=False,
            default=str,
        )
    except Exception as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


def make_plan(goal: str, steps: list[dict], *, persona: str) -> str:
    """P1-4 思考类工具：记录一次"先 plan 后执行"的检索计划。

    不查任何数据，仅作为结构化的 thinking artifact：
    - goal: 本轮要回答的核心问题（一句话）
    - steps: [{tool, why}]，2-3 步即可

    存在的意义是让 LLM 把多步检索意图显性化，便于事后 review；
    返回值只是给模型一个 ack，让它继续按 steps 调真正的数据工具。
    """
    _ = persona  # 仅为 dispatcher 一致性接受 persona 入参，本工具不用数据
    n = len(steps) if isinstance(steps, list) else 0
    return json.dumps(
        {
            "ok": True,
            "n_steps": n,
            "next": "计划已记录，请按 steps 逐步调用真实的数据工具",
        },
        ensure_ascii=False,
    )


def self_check(evidence_cited: bool, missing_info: str = "", *, persona: str) -> str:
    """P1-4 思考类工具：在给出最终回答之前做一次自检。

    - evidence_cited: 我打算回答的内容是否有具体证据（原话/工具结果）支撑
    - missing_info: 若仍缺关键证据，说明缺什么（非空则模型应继续补一轮工具调用）

    返回 JSON：
    - {"ok": True, "next": "可以给出最终回答"} 当且仅当 evidence_cited=True 且 missing_info 空
    - 否则 {"ok": False, "advice": missing_info or 默认提示} 引导继续调用工具
    """
    _ = persona  # 同 make_plan
    if evidence_cited and not (missing_info or "").strip():
        return json.dumps(
            {"ok": True, "next": "证据充分，可以给出最终回答"},
            ensure_ascii=False,
        )
    advice = (missing_info or "").strip() or "请先调用对应数据工具补齐证据再回答"
    return json.dumps({"ok": False, "advice": advice}, ensure_ascii=False)


TOOL_FNS = {
    "search_l1": search_l1,
    "query_sql": query_sql,
    "get_window": get_window,
    "get_month_profile": get_month_profile,
    "get_week_profile": get_week_profile,
    "get_fact": get_fact,
    "list_facts": list_facts,
    "query_relation": query_relation,
    "make_plan": make_plan,
    "self_check": self_check,
}

PLANNER_TOOL_NAMES = {"make_plan", "self_check"}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_l1",
            "description": (
                "语义检索相关的对话片段摘要（L1 层）。"
                "当你需要查证某个话题/事件的具体细节、寻找相关的历史对话时使用。"
                "返回包含时间、摘要、事件、原话金句、信号等结构化信息。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "中文查询语句，越具体越好"},
                    "top_k": {"type": "integer", "default": 8, "description": "返回数量，3-15"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_sql",
            "description": (
                "对原始消息表 msgs 执行 DuckDB SQL。"
                "表结构：msgs(ts BIGINT, dt TIMESTAMP, who VARCHAR, type INT, text VARCHAR, msg_id VARCHAR, reply_to VARCHAR)。"
                "type 含义：0=文本, 1=图片, 7=表情, 25=引用, 80=系统消息。"
                "用于精确统计、按时间/用户筛选、计算回复时长等数值问题。最多返回 200 行。"
            ),
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "完整 SQL 语句"}},
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_window",
            "description": (
                "获取某个日期前后的原始聊天上下文（用于看完整对话流、核实细节）。"
                "适合当你想知道'那一天到底聊了啥'时使用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "锚定时刻，格式 YYYY-MM-DD HH:MM 或 YYYY-MM-DD",
                    },
                    "before": {"type": "integer", "default": 15, "description": "锚点前条数"},
                    "after": {"type": "integer", "default": 15, "description": "锚点后条数"},
                },
                "required": ["date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_month_profile",
            "description": (
                "获取某个月份的完整月度画像（L3 层）：阶段判断、主线、里程碑、双方画像、互动指标、情感曲线、月末未解决议题等。"
                "适合追问'某月发生了什么 / 某段时期他俩怎么样'这类时间锚定的问题——尤其当 L5 全景档案对该月份只有季度概览时，用这个工具补全月度细节。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "month": {
                        "type": "string",
                        "description": "月份，格式 YYYY-MM，如 '2024-08'",
                    }
                },
                "required": ["month"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_week_profile",
            "description": (
                "获取某个 ISO 周的完整周报（L2 层）：主线话题、关键事件（含日期）、情绪曲线、亮点原话、警示信号、延续话题、周总结。"
                "粒度比 get_month_profile 更细，适合追问'上周/某周到底聊了什么、那一周关系突变在哪天'这类时间精度更高的问题。"
                "L5 档案中标注 [周度高分辨率] 的最近期段落已包含周报，但要查更早或档案中没含的周时调用本工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "week": {
                        "type": "string",
                        "description": "ISO 周，格式 YYYY-WNN（两位周数，周一为周首），如 '2026-W19'",
                    }
                },
                "required": ["week"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_fact",
            "description": (
                "精确查询长期事实库中某个 key 的当前值（如生日、工作地、过敏、宠物、喜恶等结构化事实）。"
                "适合枚举型事实问题（'她生日是哪天 / 她对香菜什么态度 / 她有什么过敏'），比在 L5 文本里硬搜准确得多。"
                "返回包含 value（当前最可信值）、confidence、first_seen、last_updated 以及完整 history 时间线（含 promoted 标志）。"
                "不知道有哪些 key 时，先调 list_facts 看一眼。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": (
                            "事实 key，使用点分命名空间：basic.* / work.* / family.* / "
                            "preference.like:{topic} / preference.dislike:{topic} / "
                            "health.allergy:{物} / anniversary:{name} / contact.* 等。"
                            "self.* 前缀指 p1 自身的事实。"
                        ),
                    }
                },
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_facts",
            "description": (
                "列出长期事实库中所有可用的 key + 当前 value 概要，可按 prefix 前缀过滤。"
                "适合在不确定该用什么 key 查时先看清单（如先 list_facts('preference.dislike') 找喜恶相关）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prefix": {
                        "type": "string",
                        "description": (
                            "key 前缀，如 'basic.' / 'work.' / 'preference.dislike'；不传则返回全部"
                        ),
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_relation",
            "description": (
                "查询时序关系图谱（episodes 库）：某主体随时间发生的关系事件序列。"
                "适合追问『她对 X 话题的态度怎么变 / 他们关于 X 计划最早最晚分别怎么提 / "
                "X 表白过几次』这类**带时间窗的多元关系问题**。"
                "返回按 valid_from 升序排序的 episode 列表，每条带 "
                "polarity（positive/negative/neutral/mixed）、intensity（0-1）、"
                "evidence、chunk_id（可配合 search_l1 用 chunk_id 回溯原文）。"
                "比 search_l1 + 人工总结准、比 get_fact 多了时间序列与多元谓词。"
                "单一枚举型事实（生日、欠款总额）请用 get_fact，不要用本工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {
                        "type": "string",
                        "description": (
                            "主体，必填。受控前缀：p1 / p2 / topic:xxx / "
                            "event:xxx / place:xxx / person:xxx"
                        ),
                    },
                    "predicate": {
                        "type": "string",
                        "description": (
                            "谓词，可选。受控词表："
                            + " / ".join(EPISODE_PREDICATES)
                            + "。不传则匹配全部谓词。"
                        ),
                    },
                    "object": {
                        "type": "string",
                        "description": ("客体，可选。同 subject 受控前缀；不传则匹配全部。"),
                    },
                    "since": {
                        "type": "string",
                        "description": "起始边界，YYYY-MM 或 YYYY-MM-DD",
                    },
                    "until": {
                        "type": "string",
                        "description": "结束边界，YYYY-MM 或 YYYY-MM-DD",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 30,
                        "description": "返回上限，1-200",
                    },
                },
                "required": ["subject"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "make_plan",
            "description": (
                "【思考类工具，不查数据】当问题需要 ≥2 类证据（如原话 + 统计、多个时间段对照、"
                "facts + 事件证据组合）时，先调用本工具输出 2-3 步检索计划，再按 steps 调真实工具。"
                "单一枚举型问题（生日、专业等可一击 get_fact 解决）不要 plan，直接查。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {
                        "type": "string",
                        "description": "用一句中文概括本轮要回答的核心问题",
                    },
                    "steps": {
                        "type": "array",
                        "description": "2-3 步检索计划，按执行顺序排列",
                        "items": {
                            "type": "object",
                            "properties": {
                                "tool": {
                                    "type": "string",
                                    "description": (
                                        "拟调用的真实工具名（search_l1 / query_sql / "
                                        "get_window / get_month_profile / get_week_profile / "
                                        "get_fact / list_facts）"
                                    ),
                                },
                                "why": {
                                    "type": "string",
                                    "description": "这一步要查什么、为什么需要它",
                                },
                            },
                            "required": ["tool", "why"],
                        },
                    },
                },
                "required": ["goal", "steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "self_check",
            "description": (
                "【思考类工具，不查数据；可选，默认不调】仅在多源复合题（需 ≥ 2 类证据对照）且你担心证据不全时，"
                "在给出最终回答前调用 **一次**。单一枚举型 fact 问题（生日、专业、欠款金额、昵称列举等）"
                "**禁止**调用本工具——已查到核心答案就直接回答，禁止 cross-validate。"
                "若返回 ok=false，至多再调 1 轮真实工具就必须给最终回答；**不要**第二次调用本工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "evidence_cited": {
                        "type": "boolean",
                        "description": "我打算给出的回答是否有具体证据（工具结果 / 原话）支撑",
                    },
                    "missing_info": {
                        "type": "string",
                        "description": (
                            "若仍缺关键证据，说明缺什么（如'还缺 2024-08 借款金额，需 search_l1'）；"
                            "证据已充分则留空"
                        ),
                        "default": "",
                    },
                },
                "required": ["evidence_cited"],
            },
        },
    },
]


# ============================================================
# System Prompt 构造
# ============================================================


def build_system_prompt(
    self_id: Viewpoint = DEFAULT_VIEWPOINT,
    *,
    persona: str,
) -> str:
    if self_id not in VIEWPOINTS:
        raise ValueError(f"未知视角：{self_id!r}，需 ∈ {VIEWPOINTS}")
    l5 = l5_path(persona)
    if not l5.exists():
        raise FileNotFoundError(
            f"未找到 {l5}，请先运行 `python run_pipeline.py --persona {persona}` 生成全景档案"
        )
    p1, p2 = load_members(persona)
    l5_text = l5.read_text(encoding="utf-8")

    if self_id == "objective":
        header = load_prompt("chat_objective").format(p1=p1.name, p2=p2.name)
    elif self_id == "p1":
        header = load_prompt("chat_self").format(self_name=p1.name, other_name=p2.name)
    else:  # p2
        header = load_prompt("chat_self").format(self_name=p2.name, other_name=p1.name)

    facts_hint = """
==================== 工具使用提示 ====================
遇到「枚举型 / 结构化」事实问题（生日、工作、家乡、宠物、过敏、喜恶、纪念日等），
**优先**调用 `get_fact(key)` 或 `list_facts(prefix?)`，不要在下方 L5 长文里硬搜。
- 不确定该用什么 key 时，先 `list_facts(prefix)` 看清单
- key 命名空间：basic.* / work.* / family.* / preference.{like,dislike}:{topic} /
  health.* / anniversary:{name} / contact.* / self.*（self 前缀指我自己）
- 返回的 history 是完整时间线（含 promoted 标志），可看事实演化

遇到「关系演化 / 态度变化 / 反复提及频率」类问题（"她对 X 话题态度怎么变 /
她表白过几次 / 这件事在过去一年怎么演化"），**优先**调用 `query_relation`
（subject 必填，predicate / since / until 可选）。
- subject / object 用受控前缀：p1 / p2 / topic:xxx / event:xxx / person:xxx / place:xxx
- 谓词词表见工具描述；不传 predicate 即可拿到该 subject 的全部 episode
- 返回每条 episode 都带 chunk_id，需要原文细节时用 search_l1 / get_window 二次检索
- 单一枚举型事实（"她生日"）仍用 get_fact，不要用 query_relation
======================================================
"""

    return f"""{header}{facts_hint}
==================== 关系全景档案 ====================
{l5_text}
======================================================"""


# ============================================================
# 追问建议（每轮回答后由 server 层补发，独立于 stream_chat 主循环）
# ============================================================


def _followups_persp(self_id: Viewpoint, persona: str) -> str:
    """按视角构造一段「措辞原则」，注入 chat_followups.md 的 {persp}。

    与 build_system_prompt 同款：objective 用真名第三人称，p1/p2 用「你/对方」+ 真名。
    """
    p1, p2 = load_members(persona)
    if self_id == "objective":
        return (
            f"视角：客观第三方。提问者身份未定，问题用中立措辞，"
            f"必要时点名 {p1.name} 或 {p2.name}，不要用「你 / 我 / 对方」。"
        )
    if self_id == "p1":
        me, other = p1.name, p2.name
    else:  # p2
        me, other = p2.name, p1.name
    return (
        f"视角：用户是 {me}，对方是 {other}。问题用第一人称「我」「我们」，"
        f"用「{other}」或「对方」称呼另一方。"
    )


def suggest_followups(
    messages: list[dict[str, Any]],
    *,
    persona: str,
    self_id: Viewpoint = DEFAULT_VIEWPOINT,
    max_items: int = 3,
) -> list[str]:
    """基于刚结束的对话生成追问建议（fast 档轻量调用）。

    - 只取最近若干轮 user/assistant 文本，不重复塞 L5 全文省 token
    - 走 client.call_llm_json（model=None 即 fast 档；thinking=False 省钱）
    - 任何异常 / 解析失败都返回 []（绝不抛，避免拖垮主对话链）
    """
    if self_id not in VIEWPOINTS:
        self_id = DEFAULT_VIEWPOINT
    convo = [
        {"role": m["role"], "content": m["content"]}
        for m in messages
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()
    ]
    if not convo:
        return []
    tail = convo[-4:]

    try:
        header = load_prompt("chat_followups").format(
            persp=_followups_persp(self_id, persona),
            n=max_items,
        )
    except Exception:
        return []

    try:
        data = call_llm_json(
            [
                {"role": "system", "content": header},
                {"role": "user", "content": json.dumps(tail, ensure_ascii=False)},
            ],
            persona=persona,
            model=None,  # fast 档
            thinking=False,
            temperature=0.7,
        )
    except Exception:
        return []

    items = data.get("suggestions")
    if not isinstance(items, list):
        return []
    cleaned = [str(x).strip() for x in items if str(x).strip()]
    return cleaned[:max_items]


def suggest_openers(
    *,
    persona: str,
    self_id: Viewpoint = DEFAULT_VIEWPOINT,
    max_items: int = 4,
) -> list[str]:
    """进入聊天页（尚无对话）时，基于 L5 档案 + 视角生成开场问题。

    - 输入 L5 全文，走 fast 档；call_llm_json 按内容哈希缓存，
      同一 persona + 视角 + L5 不变时后续命中缓存近乎零成本
    - L5 缺失 / 任何异常都返回 []（前端回退静态 PROBES）
    """
    if self_id not in VIEWPOINTS:
        self_id = DEFAULT_VIEWPOINT
    l5p = l5_path(persona)
    if not l5p.exists():
        return []
    try:
        l5_text = l5p.read_text(encoding="utf-8")
    except Exception:
        return []

    try:
        header = load_prompt("chat_openers").format(
            persp=_followups_persp(self_id, persona),
            n=max_items,
        )
    except Exception:
        return []

    try:
        data = call_llm_json(
            [
                {"role": "system", "content": header},
                {"role": "user", "content": l5_text},
            ],
            persona=persona,
            model=None,  # fast 档
            thinking=False,
            temperature=0.7,
        )
    except Exception:
        return []

    items = data.get("suggestions")
    if not isinstance(items, list):
        return []
    cleaned = [str(x).strip() for x in items if str(x).strip()]
    return cleaned[:max_items]


# ============================================================
# 回复助手：根据实时消息生成候选回复（快路径，复用 followups/openers 范式）
# ============================================================

REPLY_DEPTHS = ("l5", "facts", "tools")


def _reply_l5_path(persona: str):
    """回复助手优先用 l5_core（稳定画像，更省 token）；缺失回退完整 l5（兼容老 persona）。

    近期关系动态由实时窗口提供，故不必每次塞完整 l5（含 dynamic）进 prompt。
    """
    core = l5_core_path(persona)
    return core if core.exists() else l5_path(persona)


def _scene_l5_path(persona: str):
    """深度分析用完整 l5（含 l5_dynamic 近期动态）作基座；缺失回退 l5_core。

    与 _reply_l5_path 相反：深度分析不再依赖实时窗口提供近期感，改由完整 l5 承接，
    故优先用全量档案，缺失才退稳定画像。
    """
    full = l5_path(persona)
    return full if full.exists() else l5_core_path(persona)


_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _display_tz() -> ZoneInfo | None:
    """渲染对话时间用的时区；非法/缺失时区数据则回退机器本地时区（返回 None）。"""
    try:
        return ZoneInfo(settings.display_tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _local(ts: float) -> datetime:
    """把 epoch 秒按展示时区转 datetime（容器默认 UTC，故必须显式套时区）。"""
    return datetime.fromtimestamp(ts, _display_tz())


def _humanize_gap(seconds: float) -> str:
    """把秒数转成口语化间隔：刚刚 / X分钟 / X小时[Y分钟] / X天[Y小时]（最多两段）。"""
    s = int(seconds)
    if s < 60:
        return "刚刚"
    if s < 3600:
        return f"{s // 60}分钟"
    if s < 86400:
        h, m = s // 3600, (s % 3600) // 60
        return f"{h}小时" if m == 0 else f"{h}小时{m}分钟"
    d, h = s // 86400, (s % 86400) // 3600
    return f"{d}天" if h == 0 else f"{d}天{h}小时"


def _now_clock(now: float | None = None) -> str:
    """当前时刻文案：YYYY-MM-DD 周X HH:MM（展示时区，默认 Asia/Shanghai）。"""
    dt = _local(now if now is not None else time.time())
    return f"{dt:%Y-%m-%d} {_WEEKDAYS[dt.weekday()]} {dt:%H:%M}"


def _format_reply_window(
    rows: list[dict[str, Any]], owner_id: str | None, *, now: float | None = None
) -> str:
    """把最近窗口拼成带时间戳的「我方/对方」对话文本（仅 text/reply，已在上游过滤）。

    非空时顶部加一行「当前时刻 + 距最后一条间隔」，每条前缀 [月-日 时:分]，让模型有时间感。
    空窗口（无任何有效内容）仍返回 ""，保住上游各路径的判空 guard。
    """
    # 先定位「最后一条我方且有内容」的下标，渲染时标显著＝我当前已表的态。
    last_self = -1
    for i, r in enumerate(rows):
        if owner_id and r.get("sender") == owner_id and (r.get("content") or "").strip():
            last_self = i

    lines = []
    last_ts: float | None = None
    for i, r in enumerate(rows):
        text = (r.get("content") or "").strip()
        if not text:
            continue
        is_self = bool(owner_id and r.get("sender") == owner_id)
        who = ("我方(最近)" if i == last_self else "我方") if is_self else "对方"
        ts = r.get("timestamp")
        stamp = ""
        if isinstance(ts, (int, float)):
            stamp = f"[{_local(ts):%m-%d %H:%M}] "
            last_ts = ts
        lines.append(f"{stamp}{who}：{text}")
    if not lines:
        return ""
    now_ts = now if now is not None else time.time()
    gap = _humanize_gap(now_ts - last_ts) if last_ts is not None else "未知"
    head = f"【当前时刻】{_now_clock(now_ts)}（距最后一条消息已过 {gap}）"
    return head + "\n" + "\n".join(lines)


def _facts_summary(persona: str, limit: int = 30) -> str:
    """取长期事实库 key+value 概要，拼成给 LLM 的一段摘要；空 / 异常返回空串。"""
    try:
        rows = facts_list_keys(persona=persona)
    except Exception:
        return ""
    lines = [f"- {r.get('key')}: {r.get('value')}" for r in rows[:limit] if r.get("key")]
    if not lines:
        return ""
    return "【长期事实摘要】\n" + "\n".join(lines)


def _sanitize_bubbles(raw: Any, cap: int = 4) -> list[str]:
    """连发气泡：取非空字符串、strip、截断到 cap；非 list 返回 []。"""
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for b in raw:
        s = str(b or "").strip()
        if s:
            out.append(s)
        if len(out) >= cap:
            break
    return out


def _coerce_reply_item(it: Any) -> dict[str, Any] | None:
    """把模型输出的单条候选归一成 {text, tone, why, bubbles?}；非法 / 空 text → None。"""
    if not isinstance(it, dict):
        return None
    text = str(it.get("text") or "").strip()
    if not text:
        return None
    item: dict[str, Any] = {
        "text": text,
        "tone": str(it.get("tone") or "").strip(),
        "why": str(it.get("why") or "").strip(),
    }
    bubbles = _sanitize_bubbles(it.get("bubbles"))
    if len(bubbles) >= 2:  # 单条没必要当连发
        item["bubbles"] = bubbles
    return item


def _parse_reply_items(data: dict, max_items: int) -> list[dict[str, Any]]:
    items = data.get("suggestions")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items:
        item = _coerce_reply_item(it)
        if item is None:
            continue
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def _parse_reply_result(data: dict, max_items: int) -> dict[str, Any]:
    """解析模型输出为 {coach: 军师建议, items: [候选]}；字段缺失安全降级。"""
    return {
        "coach": str(data.get("coach") or "").strip(),
        "items": _parse_reply_items(data, max_items),
    }


def _empty_reply_result() -> dict[str, Any]:
    """空/异常时的统一返回（与正常返回同形，避免调用方分支判断）。"""
    return {"coach": "", "items": []}


def _with_route(system_content: str, route_directive: str) -> str:
    """把选定的聊天路线指令追加到 system 消息；为空则原样返回。"""
    rd = route_directive.strip()
    if not rd:
        return system_content
    return f"{system_content}\n\n【你的作战指令】（接下来所有候选与判读都顺这个走，别跑偏）\n{rd}"


def _with_scene_goal(system_content: str, goal: str) -> str:
    """把用户长期目标追加到场景分析 system 消息；为空则原样返回。"""
    g = (goal or "").strip()
    if not g:
        return system_content
    return f"{system_content}\n\n【我的长期目标】{g}"


# few-shot 本人原话为空时的占位文案（回退到档案里的风格描述）。
_NO_STYLE_SAMPLES = "（暂无历史样本，依据下方档案里的风格描述）"

# prior_thread 为空（首轮）时的占位文案。
_NO_PREV_THREAD = "（首轮，暂无主线）"


def _self_style_samples(
    persona: str,
    *,
    self_name: str,
    owner_id: str | None,
    window: list[dict[str, Any]],
    limit: int,
) -> list[str]:
    """采样本人真实原话给回复助手做 few-shot；去重、截断到 limit、绝不抛。

    两级来源：
    1. 优先查 chat.duckdb 的 msgs（who 存的是 accountName，故按 `who = self_name` 查）；
       仅取文本/引用消息（type 0/25），过滤空串，不做长度上限（本人长消息也是语感）。
    2. chat.duckdb 缺失 / 异常 → 兜底用当前窗口里 `sender == owner_id` 的我方消息。
    3. limit<=0 → []。
    """
    if limit <= 0:
        return []
    out: list[str] = []
    seen: set[str] = set()
    # 1) chat.duckdb 历史采样（who = accountName）
    try:
        with _read_lock:
            rows = (
                _con(persona)
                .execute(
                    "SELECT text FROM msgs WHERE who = ? AND type IN (0, 25) "
                    "AND length(text) >= 1 ORDER BY ts DESC LIMIT ?",
                    [self_name, limit * 3],
                )
                .fetchall()
            )
        for (t,) in rows:
            t = (t or "").strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
            if len(out) >= limit:
                return out
    except Exception:
        pass
    # 2) 兜底：当前窗口里的我方消息
    if owner_id:
        for r in window:
            if r.get("sender") == owner_id:
                t = (r.get("content") or "").strip()
                if t and t not in seen:
                    seen.add(t)
                    out.append(t)
            if len(out) >= limit:
                break
    return out[:limit]


def suggest_replies(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    depth: str = "l5",
    prior_thread: str = "",
    route_directive: str = "",
) -> dict[str, Any]:
    """基于最近窗口 + L5（+按 depth 加事实摘要）+ p1 我方视角，生成军师建议 + N 条候选回复。

    depth: 'l5'（仅 L5）/ 'facts'（额外注入长期事实摘要）；其它值（含 'tools'）回退 'l5'。
    返回 {coach: 军师建议, items: [{text, tone, why}]}；窗口为空 / 无 L5 / 任何异常都返回
    {coach:'', items:[]}（绝不抛）。视角固定 p1（host 我方回对方）。pro 档 thinking 关，temperature 0.8。
    """
    convo = _format_reply_window(window, owner_id)
    if not convo.strip():
        return _empty_reply_result()
    l5p = _reply_l5_path(persona)
    if not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_reply_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    user_content = convo
    if depth == "facts":
        fs = _facts_summary(persona)
        if fs:
            user_content = f"{fs}\n\n【最近对话】\n{convo}"

    try:
        data = call_llm_json(
            [
                {
                    "role": "system",
                    "content": _with_route(
                        f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive
                    ),
                },
                {"role": "user", "content": user_content},
            ],
            persona=persona,
            model=MODEL_PRO,
            thinking=False,
            temperature=0.8,
        )
    except Exception:
        return _empty_reply_result()

    return _parse_reply_result(data, max_items)


def suggest_proactive_openers(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> dict[str, Any]:
    """对方暂无新消息时，帮 self 主动起个话头 / 接续。复用 reply 的拟人化机制。

    与 suggest_replies 的关键区别：**不要求窗口非空、不因『最后一条是我方』短路**
    （主动发起本就常发生在窗口空 / 我方收尾之后）。无 L5 / 任何异常 → {coach:'', items:[]}。
    """
    l5p = _reply_l5_path(persona)
    if not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_opener_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    convo = _format_reply_window(window, owner_id)
    user_content = (
        f"【最近对话（可能已隔了一阵）】\n{convo}"
        if convo.strip()
        else f"【当前时刻】{_now_clock()}\n（暂无最近对话，请基于关系档案冷启动，帮我起个自然的话头）"
    )
    try:
        data = call_llm_json(
            [
                {
                    "role": "system",
                    "content": _with_route(
                        f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive
                    ),
                },
                {"role": "user", "content": user_content},
            ],
            persona=persona,
            model=MODEL_PRO,
            thinking=False,
            temperature=0.85,
        )
    except Exception:
        return _empty_reply_result()

    return _parse_reply_result(data, max_items)


MAX_REPLY_TOOL_ROUNDS = 3
_REPLY_TOOL_NAMES = ("search_l1", "get_fact", "list_facts")
REPLY_TOOLS = [t for t in TOOLS if t["function"]["name"] in _REPLY_TOOL_NAMES]

# 深度分析（全场景军师）用全量档案作基座，额外放开 get_window 让模型主动翻最近原始消息，
# 「侧重近期」由 l5_dynamic（进 system）+ get_window + prompt 承接，不再依赖实时窗口。
_SCENE_TOOL_NAMES = ("search_l1", "get_fact", "list_facts", "get_window")
SCENE_TOOLS = [t for t in TOOLS if t["function"]["name"] in _SCENE_TOOL_NAMES]


def _loads_loose(s: str | None) -> dict:
    """宽松解析模型可能裹在文本里的 JSON（截到第一个 { 到最后一个 }）。"""
    if not s:
        return {}
    try:
        return json.loads(s)
    except Exception:
        i, j = s.find("{"), s.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(s[i : j + 1])
            except Exception:
                return {}
        return {}


def suggest_replies_with_tools(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> dict[str, Any]:
    """tools 档：非流式、白名单工具、≤MAX_REPLY_TOOL_ROUNDS 轮，最后产出军师建议 + 候选 JSON。

    模型先按需调 search_l1 / get_fact / list_facts，再产出 {coach, suggestions} JSON。
    异常 / 超轮 / 无 L5 / 空窗口都返回 {coach:'', items:[]}（绝不抛）。视角固定 p1。
    """
    convo = _format_reply_window(window, owner_id)
    l5p = _reply_l5_path(persona)
    if not convo.strip() or not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_reply_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": _with_route(f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive),
        },
        {"role": "user", "content": convo},
    ]
    try:
        for _ in range(MAX_REPLY_TOOL_ROUNDS):
            resp = litellm.completion(
                model=MODEL_PRO,
                messages=messages,
                tools=REPLY_TOOLS,
                temperature=0.8,
                client=_per_thread_http_client(),
            )
            msg = resp.choices[0].message
            tcs = getattr(msg, "tool_calls", None)
            if not tcs:
                # 无工具调用 → 当作最终 JSON
                return _parse_reply_result(_loads_loose(getattr(msg, "content", None)), max_items)
            messages.append(msg.model_dump() if hasattr(msg, "model_dump") else dict(msg))
            for tc in tcs:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                # 用模块 global 取工具实现（便于测试 monkeypatch），仅白名单内可调
                fn = globals().get(name) if name in _REPLY_TOOL_NAMES else None
                if fn is None:
                    result = json.dumps({"error": f"tool {name} not allowed"}, ensure_ascii=False)
                else:
                    try:
                        result = fn(**args, persona=persona)
                    except Exception as e:
                        result = json.dumps({"error": str(e)}, ensure_ascii=False)
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": _truncate(result)}
                )
    except Exception:
        return _empty_reply_result()
    return _empty_reply_result()  # 超轮兜底


def _empty_scene_result() -> dict[str, Any]:
    return {"analysis": {"read": "", "signals": [], "pitfalls": []}, "routes": []}


_NO_RECENT_WINDOW = (
    "【近期实时片段】暂无（最近窗口内没有聊天记录）。请基于关系全景档案分析，"
    "需要最近对话细节时用 get_window 工具按日期主动检索。"
)


def _scene_user_content(window: list[dict[str, Any]], owner_id: str | None) -> str:
    """深度分析的 user 消息：有近期窗口就作「近期实时片段」附上，没有则给占位提示。

    窗口不再是必需入口——空窗口也照常分析，近期由 l5_dynamic + get_window 承接。
    """
    convo = _format_reply_window(window, owner_id)
    if not convo.strip():
        return _NO_RECENT_WINDOW
    return f"【近期实时片段】\n{convo}"


def _parse_scene_result(data: dict, max_routes: int = 3) -> dict[str, Any]:
    """解析全场景分析输出为 {analysis:{read,signals,pitfalls}, routes:[…]}；字段缺失安全降级。"""
    raw_a = data.get("analysis")
    a = raw_a if isinstance(raw_a, dict) else {}

    def _strlist(v: Any) -> list[str]:
        if not isinstance(v, list):
            return []
        return [str(x).strip() for x in v if str(x).strip()][:6]

    routes_out: list[dict[str, Any]] = []
    raw = data.get("routes")
    if isinstance(raw, list):
        for r in raw[:max_routes]:
            if not isinstance(r, dict):
                continue
            title = str(r.get("title") or "").strip()
            direction = str(r.get("direction") or "").strip()
            if not title and not direction:
                continue
            route: dict[str, Any] = {
                "id": "r" + hashlib.sha1(f"{title}|{direction}".encode()).hexdigest()[:8],
                "title": title,
                "direction": direction,
                "why": str(r.get("why") or "").strip(),
                "risk": str(r.get("risk") or "").strip(),
            }
            sample = str(r.get("sample") or "").strip()
            if sample:
                route["sample"] = sample
            routes_out.append(route)
    return {
        "analysis": {
            "read": str(a.get("read") or "").strip(),
            "signals": _strlist(a.get("signals")),
            "pitfalls": _strlist(a.get("pitfalls")),
        },
        "routes": routes_out,
    }


def analyze_scene(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_routes: int = 3,
    goal: str = "",
) -> dict[str, Any]:
    """全场景深度分析：取证工具循环 + 思考模式，产出 {analysis, routes}。

    复用 suggest_replies_with_tools 的工具循环；开 thinking。无 L5 / 超轮 /
    任何异常 → _empty_scene_result()（绝不抛）。视角固定 p1。
    以完整 l5（含近期动态）作基座、放开 get_window 工具；实时窗口降为可选提示，
    空窗口也照常分析（不再空返回）。
    goal 非空 → 把它作为北极星注入 system，分析围绕它而非给中立菜单。
    """
    l5p = _scene_l5_path(persona)
    if not l5p.exists():
        return _empty_scene_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_scene_analyze").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_routes,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
        )
    except Exception:
        return _empty_scene_result()

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": _with_scene_goal(f"{header}\n\n【关系全景档案】\n{l5_text}", goal),
        },
        {"role": "user", "content": _scene_user_content(window, owner_id)},
    ]
    try:
        for _ in range(MAX_REPLY_TOOL_ROUNDS):
            resp = litellm.completion(
                model=MODEL_PRO,
                messages=messages,
                tools=SCENE_TOOLS,
                temperature=0.7,
                extra_body={"thinking": {"type": "enabled"}},
                client=_per_thread_http_client(),
            )
            msg = resp.choices[0].message
            tcs = getattr(msg, "tool_calls", None)
            if not tcs:
                return _parse_scene_result(_loads_loose(getattr(msg, "content", None)), max_routes)
            messages.append(msg.model_dump() if hasattr(msg, "model_dump") else dict(msg))
            for tc in tcs:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                fn = globals().get(name) if name in _SCENE_TOOL_NAMES else None
                if fn is None:
                    result = json.dumps({"error": f"tool {name} not allowed"}, ensure_ascii=False)
                else:
                    try:
                        result = fn(**args, persona=persona)
                    except Exception as e:
                        result = json.dumps({"error": str(e)}, ensure_ascii=False)
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": _truncate(result)}
                )
        # 轮数耗尽仍在调工具 → 强制再要一次「不带 tools」的最终 JSON（逼模型基于已取证据收尾）。
        # thinking 关掉：取证与推理已在前几轮完成，末轮只做 JSON 合成，省时且更稳。
        messages.append(
            {
                "role": "user",
                "content": "现在不要再调用工具了，请基于以上已掌握的信息，直接输出最终 JSON"
                "（包含 analysis 与 routes），不要任何多余文字。",
            }
        )
        resp = litellm.completion(
            model=MODEL_PRO,
            messages=messages,
            temperature=0.7,
            client=_per_thread_http_client(),
        )
        final = resp.choices[0].message
        return _parse_scene_result(_loads_loose(getattr(final, "content", None)), max_routes)
    except Exception:
        return _empty_scene_result()


# ============================================================
# 回复助手：流式版本（把思考 + 取证执行过程透出，供 /assist 渲染）
# ============================================================
#
# 与上面阻塞版的关系：阻塞版保留（eval / 其它调用方仍用）；这里新增 stream_ 版
# 生成器，逐 token / 逐工具 yield 过程事件，最后 `return` 最终结构化结果
# （{items,coach} / {analysis,routes}），供上层 record_turn + 存 thread。
#
# 事件（回复助手侧，talker/turn_id 由 server 层多路复用时补打）：
# - {"type": "reasoning_delta", "text": str}       # 思考增量（仅 thinking 开时）
# - {"type": "tool_call", "id": str, "name": str, "args": dict}
# - {"type": "tool_result", "id": str, "name": str, "result": str}
# - {"type": "reply_item", "item": {text,tone,why,bubbles?}}  # 候选渐进冒出
# - {"type": "coach", "text": str}                  # 军师主线解析完
# 不 yield text_delta：候选/分析是结构化 JSON，正文不直接展示（避免刷 JSON 原文）。


def _scan_json_string(s: str, i: int) -> int:
    """s[i] 为起始双引号；返回闭合引号之后的下标，字符串未闭合返回 -1。"""
    n = len(s)
    j = i + 1
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == '"':
            return j + 1
        j += 1
    return -1


def _scan_object_end(s: str, i: int) -> int:
    """s[i] 为 '{'；括号/字符串感知地扫到配平的 '}'，返回其后下标；未闭合返回 -1。"""
    n = len(s)
    depth = 0
    in_str = False
    j = i
    while j < n:
        c = s[j]
        if in_str:
            if c == "\\":
                j += 2
                continue
            if c == '"':
                in_str = False
            j += 1
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return -1


class _StreamingReplyExtractor:
    """从增量累积的 `{coach, suggestions:[...]}` JSON 文本里，尽早抽出 coach 字符串
    与 suggestions 数组里已闭合的对象元素。

    仅做括号 / 字符串感知的浅层扫描，不是通用流式解析器；抽取失败不影响上层的
    最终整体解析兜底（末尾一次性出全部）。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._coach_done = False
        self._arr_start = -1  # suggestions 的 '[' 下标，-1=未定位
        self._scan_from = -1  # 下一个待扫描元素的起点

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        """喂入增量文本，返回本次新抽出的事件（coach / reply_item）。"""
        self._buf += chunk
        out: list[dict[str, Any]] = []
        if not self._coach_done:
            ev = self._try_coach()
            if ev is not None:
                out.append(ev)
        out.extend(self._try_items())
        return out

    def _try_coach(self) -> dict[str, Any] | None:
        s = self._buf
        k = s.find('"coach"')
        if k < 0:
            return None
        c = s.find(":", k + 7)
        if c < 0:
            return None
        i = c + 1
        n = len(s)
        while i < n and s[i] in " \t\r\n":
            i += 1
        if i >= n or s[i] != '"':
            return None
        end = _scan_json_string(s, i)
        if end < 0:
            return None
        try:
            val = json.loads(s[i:end])
        except (ValueError, TypeError):
            return None
        self._coach_done = True
        return {"type": "coach", "text": str(val)}

    def _try_items(self) -> list[dict[str, Any]]:
        s = self._buf
        out: list[dict[str, Any]] = []
        if self._arr_start < 0:
            k = s.find('"suggestions"')
            if k < 0:
                return out
            b = s.find("[", k + len('"suggestions"'))
            if b < 0:
                return out
            self._arr_start = b
            self._scan_from = b + 1
        n = len(s)
        i = self._scan_from
        while True:
            while i < n and s[i] in " \t\r\n,":
                i += 1
            if i >= n or s[i] == "]":
                self._scan_from = i
                break
            if s[i] != "{":
                break  # 非预期结构，停止增量抽取（末尾整体解析兜底）
            end = _scan_object_end(s, i)
            if end < 0:
                break  # 对象未闭合，等更多文本
            frag = s[i:end]
            i = end
            self._scan_from = i
            try:
                obj = json.loads(frag)
            except (ValueError, TypeError):
                continue
            item = _coerce_reply_item(obj)
            if item is not None:
                out.append({"type": "reply_item", "item": item})
        return out


def _stream_json_reply(
    messages: list[dict[str, Any]],
    *,
    thinking: bool,
    temperature: float,
) -> Generator[dict[str, Any], None, str]:
    """流式跑一次「产出 {coach, suggestions} JSON」的补全（无工具）。

    thinking=True → 透出 reasoning_delta；边收 content 边增量 yield reply_item + coach。
    返回最终完整 content 字符串（供上层做权威解析）。
    """
    extractor = _StreamingReplyExtractor()
    content_buf = ""
    stream = litellm.completion(
        model=MODEL_PRO,
        messages=messages,
        temperature=temperature,
        stream=True,
        response_format={"type": "json_object"},
        extra_body={"thinking": {"type": "enabled" if thinking else "disabled"}},
        client=_per_thread_http_client(),
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        rc = getattr(delta, "reasoning_content", None)
        if rc:
            yield {"type": "reasoning_delta", "text": rc}
        if delta.content:
            content_buf += delta.content
            yield from extractor.feed(delta.content)
    return content_buf


def _stream_tool_loop(
    messages: list[dict[str, Any]],
    *,
    thinking: bool,
    persona: str,
    temperature: float,
    max_rounds: int = MAX_REPLY_TOOL_ROUNDS,
    tools: list[dict[str, Any]] = REPLY_TOOLS,
    tool_names: tuple[str, ...] = _REPLY_TOOL_NAMES,
) -> Generator[dict[str, Any], None, str]:
    """回复助手侧的流式工具循环（默认白名单 REPLY_TOOLS）。

    逐 token yield reasoning_delta，逐工具 yield tool_call / tool_result；原地 mutate
    messages。返回最终一轮的 assistant content 字符串（无 tool_calls 那轮，或强制收尾轮）。
    不 yield text_delta：最终产物是结构化 JSON，由上层解析而非直接展示。
    tools / tool_names 可传入以放开工具集（深度分析用 SCENE_TOOLS，含 get_window）。
    """
    for _ in range(max_rounds):
        content_buf = ""
        reasoning_buf = ""
        tool_calls_acc: dict[int, dict[str, Any]] = {}
        stream = litellm.completion(
            model=MODEL_PRO,
            messages=messages,
            tools=tools,
            temperature=temperature,
            extra_body={"thinking": {"type": "enabled" if thinking else "disabled"}},
            stream=True,
            client=_per_thread_http_client(),
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            rc = getattr(delta, "reasoning_content", None)
            if rc:
                reasoning_buf += rc
                yield {"type": "reasoning_delta", "text": rc}
            if delta.content:
                content_buf += delta.content
            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index if tc.index is not None else 0
                    slot = tool_calls_acc.setdefault(
                        idx,
                        {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function:
                        if tc.function.name:
                            slot["function"]["name"] += tc.function.name
                        if tc.function.arguments:
                            slot["function"]["arguments"] += tc.function.arguments

        msg_dict: dict[str, Any] = {"role": "assistant", "content": content_buf}
        if reasoning_buf:
            msg_dict["reasoning_content"] = reasoning_buf
        if tool_calls_acc:
            msg_dict["tool_calls"] = [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]
        messages.append(msg_dict)

        if not tool_calls_acc:
            return content_buf

        for tc in [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]:
            name = tc["function"]["name"]
            tc_id = tc["id"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            yield {"type": "tool_call", "id": tc_id, "name": name, "args": args}
            fn = globals().get(name) if name in tool_names else None
            if fn is None:
                result = json.dumps({"error": f"tool {name} not allowed"}, ensure_ascii=False)
            else:
                try:
                    result = fn(**args, persona=persona)
                except Exception as e:
                    result = json.dumps({"error": str(e)}, ensure_ascii=False)
            truncated = _truncate(result)
            yield {"type": "tool_result", "id": tc_id, "name": name, "result": truncated}
            messages.append({"role": "tool", "tool_call_id": tc_id, "content": truncated})

    # 轮数耗尽仍在调工具 → 强制再要一次「不带 tools」的最终 JSON（thinking 关，只做合成）
    messages.append(
        {
            "role": "user",
            "content": "现在不要再调用工具了，请基于以上已掌握的信息，直接输出最终 JSON，不要任何多余文字。",
        }
    )
    final_buf = ""
    stream = litellm.completion(
        model=MODEL_PRO,
        messages=messages,
        temperature=temperature,
        stream=True,
        client=_per_thread_http_client(),
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if delta.content:
            final_buf += delta.content
    return final_buf


def stream_suggest_replies(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    depth: str = "l5",
    prior_thread: str = "",
    route_directive: str = "",
) -> Iterator[dict[str, Any]]:
    """流式版 suggest_replies（快/准档，thinking 关）：边解析边冒候选。返回 {coach, items}。"""
    convo = _format_reply_window(window, owner_id)
    l5p = _reply_l5_path(persona)
    if not convo.strip() or not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_reply_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    user_content = convo
    if depth == "facts":
        fs = _facts_summary(persona)
        if fs:
            user_content = f"{fs}\n\n【最近对话】\n{convo}"

    messages = [
        {
            "role": "system",
            "content": _with_route(f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive),
        },
        {"role": "user", "content": user_content},
    ]
    try:
        content = yield from _stream_json_reply(messages, thinking=False, temperature=0.8)
    except Exception:
        return _empty_reply_result()
    return _parse_reply_result(_try_parse_json(content) or {}, max_items)


def stream_suggest_proactive_openers(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> Iterator[dict[str, Any]]:
    """流式版 suggest_proactive_openers（起话头，thinking 开、无工具）。返回 {coach, items}。"""
    l5p = _reply_l5_path(persona)
    if not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_opener_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    convo = _format_reply_window(window, owner_id)
    user_content = (
        f"【最近对话（可能已隔了一阵）】\n{convo}"
        if convo.strip()
        else f"【当前时刻】{_now_clock()}\n（暂无最近对话，请基于关系档案冷启动，帮我起个自然的话头）"
    )
    messages = [
        {
            "role": "system",
            "content": _with_route(f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive),
        },
        {"role": "user", "content": user_content},
    ]
    try:
        content = yield from _stream_json_reply(messages, thinking=True, temperature=0.85)
    except Exception:
        return _empty_reply_result()
    return _parse_reply_result(_try_parse_json(content) or {}, max_items)


def stream_suggest_replies_with_tools(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> Iterator[dict[str, Any]]:
    """流式版 suggest_replies_with_tools（最准档，thinking 开 + 白名单工具）。返回 {coach, items}。"""
    convo = _format_reply_window(window, owner_id)
    l5p = _reply_l5_path(persona)
    if not convo.strip() or not l5p.exists():
        return _empty_reply_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_reply_suggest").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_items,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
            prev_thread=prior_thread.strip() or _NO_PREV_THREAD,
        )
    except Exception:
        return _empty_reply_result()

    messages = [
        {
            "role": "system",
            "content": _with_route(f"{header}\n\n【关系全景档案】\n{l5_text}", route_directive),
        },
        {"role": "user", "content": convo},
    ]
    try:
        content = yield from _stream_tool_loop(
            messages, thinking=True, persona=persona, temperature=0.8
        )
    except Exception:
        return _empty_reply_result()
    return _parse_reply_result(_try_parse_json(content) or {}, max_items)


def stream_analyze_scene(
    window: list[dict[str, Any]],
    *,
    owner_id: str | None,
    persona: str,
    max_routes: int = 3,
    goal: str = "",
) -> Iterator[dict[str, Any]]:
    """流式版 analyze_scene（深度分析，thinking 开 + 工具循环）。返回 {analysis, routes}。

    以完整 l5（含近期动态）作基座、放开 get_window 工具；实时窗口降为可选提示，
    拿不到也照常分析（不再空返回），无 l5 才空返回。
    """
    l5p = _scene_l5_path(persona)
    if not l5p.exists():
        return _empty_scene_result()
    try:
        l5_text = l5p.read_text(encoding="utf-8")
        p1, p2 = load_members(persona)
        samples = _self_style_samples(
            persona,
            self_name=p1.name,
            owner_id=owner_id,
            window=window,
            limit=settings.reply_style_samples,
        )
        self_samples = "\n".join(f"- {s}" for s in samples) or _NO_STYLE_SAMPLES
        header = load_prompt("chat_scene_analyze").format(
            self_name=p1.name,
            other_name=p2.name,
            n=max_routes,
            persp=_followups_persp("p1", persona),
            self_samples=self_samples,
        )
    except Exception:
        return _empty_scene_result()

    messages = [
        {
            "role": "system",
            "content": _with_scene_goal(f"{header}\n\n【关系全景档案】\n{l5_text}", goal),
        },
        {"role": "user", "content": _scene_user_content(window, owner_id)},
    ]
    try:
        content = yield from _stream_tool_loop(
            messages,
            thinking=True,
            persona=persona,
            temperature=0.7,
            tools=SCENE_TOOLS,
            tool_names=_SCENE_TOOL_NAMES,
        )
    except Exception:
        return _empty_scene_result()
    return _parse_scene_result(_try_parse_json(content) or {}, max_routes)


# ============================================================
# 事件生成器
# ============================================================


def _warmup_encoder_events() -> Generator[dict[str, Any], None, bool]:
    """首次语义检索前预热 embedding 模型：已缓存立即返回；未缓存则后台线程下载，
    本生成器轮询已落盘字节并以 `model_progress` 事件上报进度，供前端渲染进度条。

    返回值（供 `yield from` 捕获）：下载/加载成功 True，失败 False。
    失败时不抛、不发 `error` 事件，让上层把本次 search_l1 记为工具错误、
    模型仍可基于 L5 上下文作答。
    """
    if _model_cached():
        return True

    label = embedding_model_label()
    err: list[BaseException] = []

    def _run() -> None:
        try:
            get_encoder()
        except BaseException as e:
            err.append(e)

    th = threading.Thread(target=_run, name="embedding-warmup", daemon=True)
    th.start()

    total = embedding_total_bytes()
    while th.is_alive():
        downloaded = model_download_bytes()
        pct = max(0, min(99, int(downloaded / total * 100))) if total else 0
        yield {
            "type": "model_progress",
            "pct": pct,
            "downloaded_mb": round(downloaded / 1_000_000, 1),
            "total_mb": round(total / 1_000_000),
            "message": f"正在下载向量模型 {label}（仅首次）",
        }
        time.sleep(1.5)

    th.join()
    if err:
        e = err[0]
        logger.warning("%s 预热失败 → %s: %s", label, type(e).__name__, str(e)[:300])
        yield {
            "type": "model_progress",
            "pct": max(0, min(99, int(model_download_bytes() / total * 100))) if total else 0,
            "failed": True,
            "message": "向量模型下载失败，本次回答将不使用语义检索",
        }
        return False

    yield {
        "type": "model_progress",
        "pct": 100,
        "downloaded_mb": round(model_download_bytes() / 1_000_000, 1),
        "total_mb": round(total / 1_000_000),
        "done": True,
        "message": "向量模型已就绪",
    }
    return True


def stream_chat(
    messages: list[dict[str, Any]],
    *,
    persona: str,
) -> Iterator[dict[str, Any]]:
    """流式对话主循环。

    - 内部 mutate `messages`：每轮追加 assistant 与 tool 消息
    - 通过 yield 事件供调用方实时渲染
    - 触发 stop / max_rounds 时退出
    """
    for _ in range(MAX_TOOL_ROUNDS):
        content_buf = ""
        reasoning_buf = ""
        tool_calls_acc: dict[int, dict[str, Any]] = {}
        finish_reason: str | None = None

        try:
            stream = litellm.completion(
                model=MODEL_PRO,
                messages=messages,
                tools=TOOLS,
                temperature=0.5,
                extra_body={"thinking": {"type": "enabled"}},
                reasoning_effort="high",
                stream=True,
                client=_per_thread_http_client(),
            )
        except Exception as e:
            err_type = type(e).__name__
            err_msg = str(e)[:300]
            logger.error("stream_chat LLM 调用失败 → %s: %s", err_type, err_msg)
            # 缺 / 无效 API key 是开箱即用场景最常见的失败，给友好中文提示而非裸异常。
            # 注意：缺 key 走 AuthenticationError；占位符/无效 key 部分 provider 走
            # BadRequestError，文案是 "api key ... is invalid"（空格），故一并匹配。
            low = err_msg.lower()
            if (
                isinstance(e, litellm.exceptions.AuthenticationError)
                or "api_key" in low
                or "api key" in low
                or "authentication" in low
            ):
                friendly = (
                    "未配置或无效的 LLM API key：请在 .env 填入 DEEPSEEK_API_KEY 后重启容器"
                    "（demo 数据可正常浏览，仅 chat 需要 key）。"
                )
                yield {"type": "error", "message": friendly}
            else:
                yield {"type": "error", "message": f"LLM 调用失败：{err_type}: {err_msg}"}
            return

        try:
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if chunk.choices[0].finish_reason:
                    finish_reason = chunk.choices[0].finish_reason

                rc = getattr(delta, "reasoning_content", None)
                if rc:
                    reasoning_buf += rc
                    yield {"type": "reasoning_delta", "text": rc}

                if delta.content:
                    content_buf += delta.content
                    yield {"type": "text_delta", "text": delta.content}

                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index if tc.index is not None else 0
                        slot = tool_calls_acc.setdefault(
                            idx,
                            {
                                "id": "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function:
                            if tc.function.name:
                                slot["function"]["name"] += tc.function.name
                            if tc.function.arguments:
                                slot["function"]["arguments"] += tc.function.arguments
        except Exception as e:
            err_type = type(e).__name__
            err_msg = str(e)[:300]
            logger.error("stream_chat 流式接收失败 → %s: %s", err_type, err_msg)
            yield {"type": "error", "message": f"流式接收失败：{err_type}: {err_msg}"}
            return

        # 累积完整 assistant message 并回传
        msg_dict: dict[str, Any] = {"role": "assistant", "content": content_buf}
        if reasoning_buf:
            msg_dict["reasoning_content"] = reasoning_buf
        if tool_calls_acc:
            msg_dict["tool_calls"] = [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]
        messages.append(msg_dict)
        yield {"type": "assistant_message", "message": msg_dict}

        if not tool_calls_acc:
            yield {"type": "done"}
            return

        # 执行工具
        for tc in [tool_calls_acc[i] for i in sorted(tool_calls_acc.keys())]:
            name = tc["function"]["name"]
            tc_id = tc["id"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}

            yield {"type": "tool_call", "id": tc_id, "name": name, "args": args}

            fn = TOOL_FNS.get(name)
            if fn is None:
                result = json.dumps({"error": f"unknown tool {name}"}, ensure_ascii=False)
            else:
                # search_l1 首次会同步触发 embedding 模型下载（体积随模型，见 store.EMBEDDING_PROFILES）：
                # 先以进度事件预热，避免静默阻塞；失败则跳过检索、记为工具错误。
                warmup_ok = True
                if name == "search_l1":
                    warmup_ok = yield from _warmup_encoder_events()
                if warmup_ok is False:
                    result = json.dumps(
                        {"error": "向量模型下载失败，暂时无法语义检索"},
                        ensure_ascii=False,
                    )
                else:
                    try:
                        result = fn(**args, persona=persona)
                    except Exception as e:
                        result = json.dumps({"error": str(e)}, ensure_ascii=False)

            truncated = _truncate(result)
            yield {"type": "tool_result", "id": tc_id, "name": name, "result": truncated}

            # P1-4：思考类工具额外上报结构化事件，便于 UI 区分渲染、eval 抽样统计
            if name == "make_plan":
                yield {
                    "type": "plan",
                    "id": tc_id,
                    "goal": str(args.get("goal", "")),
                    "steps": args.get("steps") if isinstance(args.get("steps"), list) else [],
                }
            elif name == "self_check":
                try:
                    parsed = json.loads(result)
                except json.JSONDecodeError:
                    parsed = {}
                yield {
                    "type": "reflection",
                    "id": tc_id,
                    "ok": bool(parsed.get("ok", False)),
                    "advice": str(parsed.get("advice") or parsed.get("next") or ""),
                }

            tool_msg = {
                "role": "tool",
                "tool_call_id": tc_id,
                "content": truncated,
            }
            messages.append(tool_msg)
            yield {"type": "tool_message", "message": tool_msg}

    yield {"type": "max_rounds_exceeded"}
