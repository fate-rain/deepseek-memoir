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
- {"type": "max_rounds_exceeded"}                 # 工具调用次数超限
- {"type": "error", "message": str}               # 异常

stream_chat 直接 mutate 传入的 messages list（追加 assistant / tool 消息），
调用方既可以靠事件流增量渲染，也可以在结束后从 messages 拿到完整对话。

P1-5 后所有公共入口都以 `persona_id` 作为必传参数；
模块级单例已改成 `dict[persona_id, resource]` 懒加载。
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Iterator
from typing import Any, Literal

import duckdb
import litellm
from litellm.llms.custom_httpx.http_handler import HTTPHandler

from .client import MODEL_PRO
from .episodes import query_episodes as episodes_query
from .facts import get_fact as facts_get_fact
from .facts import list_fact_keys as facts_list_keys
from .members import load_members
from .paths import duckdb_path, l1_vec_path, l2_path, l3_path, l5_path
from .prompt_loader import load_prompt
from .prompts import EPISODE_PREDICATES
from .store import get_encoder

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
    vec = get_encoder().encode([query], normalize_embeddings=True)[0].tolist()
    with _read_lock:
        rows = (
            _vec_con(persona)
            .execute(
                """
            SELECT payload,
                   array_cosine_distance(vec, ?::FLOAT[1024]) AS d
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
# 事件生成器
# ============================================================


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
            print(
                f"  ! stream_chat LLM 调用失败 → {err_type}: {err_msg}",
                file=sys.stderr,
                flush=True,
            )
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
            print(
                f"  ! stream_chat 流式接收失败 → {err_type}: {err_msg}",
                file=sys.stderr,
                flush=True,
            )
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
