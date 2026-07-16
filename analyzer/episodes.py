"""时序关系图谱：从 L1 蒸馏结果抽取四元组 episode (s,p,o,t) 入 DuckDB。

P2-1 的核心数据层。和 `facts.py` 互补但语义不同：
- `facts.duckdb` 存"她不吃香菜"这种**单值快照**（key→value，按 confidence promote）
- `episodes.duckdb` 存"她在 2023-05 表达对结婚的焦虑"这种**带时间窗的关系事件**
  - 同一 (subject, predicate, object) 允许多条记录，每条带自己的 `valid_from / valid_to`
  - **不**做 promote/keep 冲突合并 —— 时序图谱的价值就是保留所有时点

去重：靠 `id = sha256(subject, predicate, object, chunk_id)[:16]`。
重跑同一 chunk 不会膨胀；切片策略变化导致 chunk_id 变化时会自然产生新 id（与 L1 指纹复用一致）。

增量：`episodes_processed_chunks(chunk_id)` 子表标记已处理的 L1 段，重跑只抽新增。

并发：LLM 抽取走 ThreadPoolExecutor；DuckDB upsert 在主线程串行，无需加锁。

每个 persona 独立一份 `episodes.duckdb`（在 `data/personas/<id>/` 下），
schema 不带 persona 列；persona 入参仅用于路由到正确的 DB 文件。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from .client import call_llm_json
from .logging_setup import get_logger, log_progress
from .members import load_members
from .paths import episodes_db_path
from .paths import l1_path as _l1_path
from .prompts import (
    EPISODE_EXTRACT_SYSTEM,
    EPISODE_EXTRACT_USER,
    EPISODE_PREDICATES,
)

logger = get_logger("episodes")

# 单段 L1 最多抽 N 条 episode，避免噪声膨胀（prompt 里也写一遍硬约束）
MAX_EPISODES_PER_CHUNK = 6

# 低于此 confidence 直接丢弃，避免污染图谱
MIN_CONFIDENCE = 0.5

# 受控词表加速校验
_PREDICATE_SET: frozenset[str] = frozenset(EPISODE_PREDICATES)

# subject / object 允许的前缀（带 ":" 的为前缀型，p1/p2 为字面量）
_NODE_LITERALS: frozenset[str] = frozenset({"p1", "p2"})
_NODE_PREFIXES: tuple[str, ...] = ("topic:", "event:", "place:", "person:")

# 允许的 polarity 值（与 prompt 同步）
_POLARITIES: frozenset[str] = frozenset({"positive", "negative", "neutral", "mixed"})


# ============================================================
# 数据结构
# ============================================================


@dataclass
class Episode:
    """从 LLM 抽取出的单条 episode（尚未入库）。"""

    subject: str
    predicate: str
    object: str
    polarity: str  # positive / negative / neutral / mixed
    intensity: float  # 0.0-1.0
    evidence: str
    confidence: float


# ============================================================
# 连接 + Schema（per-persona）
# ============================================================


# persona → 写连接（pipeline upsert 路径用，主线程独占）
_write_cons: dict[str, duckdb.DuckDBPyConnection] = {}

# persona → 只读连接（chat 工具用，必须配合 _read_lock）
_read_cons: dict[str, duckdb.DuckDBPyConnection] = {}
_read_lock = threading.Lock()


def _get_con(persona: str) -> duckdb.DuckDBPyConnection:
    """获取写连接（pipeline upsert 路径用，主线程独占）。

    抽取流程的 upsert 全部串行在主线程，DuckDB 写连接独占文件。
    DuckDB 不允许同进程同时持有同一文件的 read-only + read-write 连接，
    所以在打开写连接前必须**关闭** chat 侧可能已缓存的同 persona 只读连接。
    """
    con = _write_cons.get(persona)
    if con is None:
        path = episodes_db_path(persona)
        path.parent.mkdir(parents=True, exist_ok=True)
        read_con = _read_cons.pop(persona, None)
        if read_con is not None:
            try:
                read_con.close()
            except Exception:
                pass
        con = duckdb.connect(str(path))
        _ensure_schema(con)
        _write_cons[persona] = con
    return con


def _get_read_con(persona: str) -> duckdb.DuckDBPyConnection:
    """获取只读连接单例（chat 工具用，dict 按 persona 索引）。

    必须配合 `_read_lock` 使用：DuckDB 单连接不允许多线程并发，
    Web/eval 场景下 chat workers 并发调 query_episodes 会触发崩溃，
    所以读操作统一在 `_read_lock` 内串行化（与 facts.py 同一套约定）。

    DuckDB 不允许同进程同时持有同一文件的 write + read-only 连接，
    所以这里在打开 read-only 之前**强制关闭**同 persona 的 write con
    （仅 chat 路径会经过本函数；pipeline 路径直接走 `_get_con`，
    不会反向触发关闭）。
    """
    con = _read_cons.get(persona)
    if con is None:
        path = episodes_db_path(persona)
        if not path.exists():
            # 文件不存在时先用写连接建表，建完关掉避免锁住文件
            _get_con(persona)
        write_con = _write_cons.pop(persona, None)
        if write_con is not None:
            write_con.close()
        con = duckdb.connect(str(path), read_only=True)
        _read_cons[persona] = con
    return con


def _ensure_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS episodes (
            id              VARCHAR PRIMARY KEY,
            subject         VARCHAR NOT NULL,
            predicate       VARCHAR NOT NULL,
            object          VARCHAR NOT NULL,
            polarity        VARCHAR,
            intensity       DOUBLE,
            valid_from      TIMESTAMP NOT NULL,
            valid_to        TIMESTAMP NOT NULL,
            chunk_id        VARCHAR NOT NULL,
            evidence        VARCHAR,
            confidence      DOUBLE,
            created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    # SPO 三列 + 时间列各建索引：query_relation 的两类典型查询（按主体筛 / 按时间排）都吃得上
    con.execute("CREATE INDEX IF NOT EXISTS idx_ep_spo ON episodes(subject, predicate, object)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ep_time ON episodes(valid_from)")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS episodes_processed_chunks (
            chunk_id     VARCHAR PRIMARY KEY,
            processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def reset_db(persona: str) -> None:
    """清表（仅供测试 / 重抽场景）。生产路径不调用。"""
    con = _get_con(persona)
    con.execute("DELETE FROM episodes")
    con.execute("DELETE FROM episodes_processed_chunks")


# ============================================================
# 工具函数
# ============================================================


def _is_valid_node(s: str) -> bool:
    """subject / object 必须是 p1/p2 或带受控前缀的字符串。"""
    if not s:
        return False
    if s in _NODE_LITERALS:
        return True
    return any(s.startswith(p) and len(s) > len(p) for p in _NODE_PREFIXES)


def _episode_id(subject: str, predicate: str, obj: str, chunk_id: str) -> str:
    """同 (s,p,o,chunk_id) 在重跑时折叠为同一行。"""
    raw = f"{subject}\x1f{predicate}\x1f{obj}\x1f{chunk_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _ts_from_l1(record: dict[str, Any]) -> tuple[datetime, datetime]:
    """从 L1 record 推断 episode 的 [valid_from, valid_to]。

    L1 jsonl 中 `start_ts` / `end_ts` 是 10 位秒级 unix 时间戳；
    历史数据若误存为 13 位毫秒，按位数自动适配（与 facts.py 对齐）。
    """

    def _norm(ts: Any) -> datetime | None:
        if isinstance(ts, (int, float)) and ts > 0:
            if ts > 10**12:
                return datetime.fromtimestamp(ts / 1000)
            return datetime.fromtimestamp(ts)
        return None

    start = _norm(record.get("start_ts"))
    end = _norm(record.get("end_ts"))

    if start is None:
        try:
            start = datetime.strptime(str(record.get("start", "")).split()[0], "%Y-%m-%d")
        except (ValueError, IndexError):
            start = datetime.now()
    if end is None:
        end = start
    return start, end


# ============================================================
# LLM 抽取
# ============================================================


def _format_l1_for_extract(record: dict[str, Any]) -> str:
    """把 L1 记录的结构化字段渲染成给抽取模型的 user prompt 上下文。

    复用 facts._format_l1_for_extract 的思路（只读 summary/events/quotes/signals，
    不读原文），但单独写一份避免跨模块耦合。
    """
    events = record.get("events", []) or []
    quotes = record.get("key_quotes", []) or []
    signals = record.get("signals", []) or []

    events_text = (
        "\n".join(f"  - [{e.get('type', '')}] {e.get('desc', '')}" for e in events) or "  （无）"
    )
    quotes_text = (
        "\n".join(
            f"  - {q.get('who', '')}: 「{q.get('text', '')}」 ({q.get('why', '')})" for q in quotes
        )
        or "  （无）"
    )
    signals_text = "\n".join(f"  - {s}" for s in signals) or "  （无）"

    return (
        f"时间：{record.get('start', '?')} ~ {record.get('end', '?')}\n"
        f"摘要：{record.get('summary', '')}\n"
        f"事件：\n{events_text}\n"
        f"金句：\n{quotes_text}\n"
        f"信号：\n{signals_text}"
    )


def _coerce_float(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def extract_episodes_one(
    l1_record: dict[str, Any],
    p1_name: str,
    p2_name: str,
    persona: str,
) -> list[Episode]:
    """对单条 L1 record 调一次 LLM 抽 episode。

    返回过滤后的 Episode 列表（已剔除 confidence 过低 / 谓词不在受控词表 /
    subject/object 不规范的脏数据）。
    """
    user_msg = EPISODE_EXTRACT_USER.format(
        p1=p1_name,
        p2=p2_name,
        max_episodes=MAX_EPISODES_PER_CHUNK,
        l1_context=_format_l1_for_extract(l1_record),
    )
    system = EPISODE_EXTRACT_SYSTEM.format(p1=p1_name, p2=p2_name)

    result = call_llm_json(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.2,
        thinking=False,
        persona=persona,
    )

    raw = result.get("episodes") or []
    if not isinstance(raw, list):
        return []

    out: list[Episode] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        subject = (item.get("subject") or "").strip()
        predicate = (item.get("predicate") or "").strip()
        obj = (item.get("object") or "").strip()
        if predicate not in _PREDICATE_SET:
            continue
        if not _is_valid_node(subject) or not _is_valid_node(obj):
            continue
        conf = _coerce_float(item.get("confidence"), 0.0)
        if conf < MIN_CONFIDENCE:
            continue
        polarity = (item.get("polarity") or "neutral").strip()
        if polarity not in _POLARITIES:
            polarity = "neutral"
        intensity = max(0.0, min(1.0, _coerce_float(item.get("intensity"), 0.5)))
        out.append(
            Episode(
                subject=subject,
                predicate=predicate,
                object=obj,
                polarity=polarity,
                intensity=intensity,
                evidence=(item.get("evidence") or "").strip(),
                confidence=conf,
            )
        )
        if len(out) >= MAX_EPISODES_PER_CHUNK:
            break
    return out


# ============================================================
# Upsert（按 hash 去重，无冲突合并）
# ============================================================


def _upsert_one(
    con: duckdb.DuckDBPyConnection,
    ep: Episode,
    chunk_id: str,
    valid_from: datetime,
    valid_to: datetime,
) -> str:
    """插入或更新一条 episode。返回 'insert' / 'update' / 'skip'。

    去重策略：以 hash(subject, predicate, object, chunk_id) 为主键。
    - 新 id → insert
    - 相同 id（同一 chunk 重跑）→ update（用最新结果覆盖，confidence/intensity 可能调整）
    """
    eid = _episode_id(ep.subject, ep.predicate, ep.object, chunk_id)
    valid_from_iso = valid_from.isoformat(timespec="seconds")
    valid_to_iso = valid_to.isoformat(timespec="seconds")

    existing = con.execute("SELECT 1 FROM episodes WHERE id = ?", [eid]).fetchone()

    if existing is None:
        con.execute(
            """
            INSERT INTO episodes
                (id, subject, predicate, object, polarity, intensity,
                 valid_from, valid_to, chunk_id, evidence, confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                eid,
                ep.subject,
                ep.predicate,
                ep.object,
                ep.polarity,
                ep.intensity,
                valid_from_iso,
                valid_to_iso,
                chunk_id,
                ep.evidence,
                ep.confidence,
            ],
        )
        return "insert"

    con.execute(
        """
        UPDATE episodes
        SET polarity = ?, intensity = ?, valid_from = ?, valid_to = ?,
            evidence = ?, confidence = ?
        WHERE id = ?
        """,
        [
            ep.polarity,
            ep.intensity,
            valid_from_iso,
            valid_to_iso,
            ep.evidence,
            ep.confidence,
            eid,
        ],
    )
    return "update"


# ============================================================
# 主入口（与 facts.extract_all_facts 对齐）
# ============================================================


def _read_l1_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _load_processed(persona: str) -> set[str]:
    con = _get_con(persona)
    rows = con.execute("SELECT chunk_id FROM episodes_processed_chunks").fetchall()
    return {r[0] for r in rows}


def extract_all_episodes(
    persona: str,
    l1_path: str | Path | None = None,
    workers: int = 8,
) -> dict[str, int]:
    """全量 / 增量入口：扫 l1.jsonl，跳过已处理 chunk_id，并发抽取并 upsert。

    返回统计 dict：{processed, skipped, inserted, updated, failed}
    """
    l1_path = Path(l1_path) if l1_path else _l1_path(persona)
    if not l1_path.exists():
        logger.warning("episodes 未找到 %s，请先跑 L1 蒸馏", l1_path)
        return {
            "processed": 0,
            "skipped": 0,
            "inserted": 0,
            "updated": 0,
            "failed": 0,
        }

    p1, p2 = load_members(persona)
    records = _read_l1_jsonl(l1_path)
    processed = _load_processed(persona)

    todo = [r for r in records if str(r.get("id")) not in processed]
    logger.info(
        "episodes persona=%s 总 %d 段 L1，已处理 %d，本次抽取 %d",
        persona,
        len(records),
        len(processed),
        len(todo),
    )

    stats = {
        "processed": 0,
        "skipped": len(processed),
        "inserted": 0,
        "updated": 0,
        "failed": 0,
    }
    if not todo:
        return stats

    con = _get_con(persona)
    action_to_field = {"insert": "inserted", "update": "updated"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(extract_episodes_one, r, p1.name, p2.name, persona): r for r in todo}
        n_todo = len(todo)
        seen = 0
        for fut in concurrent.futures.as_completed(futures):
            rec = futures[fut]
            chunk_id = str(rec.get("id"))
            seen += 1
            log_progress(logger, "episodes 抽取", seen, n_todo)
            try:
                eps = fut.result()
            except Exception as e:
                stats["failed"] += 1
                logger.warning("chunk %s 抽取失败：%s", chunk_id, e)
                continue

            valid_from, valid_to = _ts_from_l1(rec)
            for ep in eps:
                action = _upsert_one(con, ep, chunk_id, valid_from, valid_to)
                if action in action_to_field:
                    stats[action_to_field[action]] += 1

            con.execute(
                """
                INSERT OR REPLACE INTO episodes_processed_chunks (chunk_id)
                VALUES (?)
                """,
                [chunk_id],
            )
            stats["processed"] += 1

    logger.info(
        "episodes 完成：新增 %d / 更新 %d / 失败 %d",
        stats["inserted"],
        stats["updated"],
        stats["failed"],
    )
    return stats


# ============================================================
# 查询 API（供 chat 工具 query_relation 使用）
# ============================================================


_DATE_FORMATS = ("%Y-%m-%d", "%Y-%m")


def _parse_bound(s: str | None, *, end: bool) -> datetime | None:
    """解析 since/until 边界。

    - YYYY-MM-DD：精确到日（end=True 时取 23:59:59，避免漏当天）
    - YYYY-MM：取月初；end=True 时取下月月初（半开右区间，简单不出错）
    - 解析失败返回 None（视为不限制）
    """
    if not s:
        return None
    s = s.strip()
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if not end:
            return dt
        if fmt == "%Y-%m-%d":
            return dt.replace(hour=23, minute=59, second=59)
        # YYYY-MM end → 下月月初（半开右）
        if dt.month == 12:
            return dt.replace(year=dt.year + 1, month=1)
        return dt.replace(month=dt.month + 1)
    return None


def query_episodes(
    persona: str,
    *,
    subject: str,
    predicate: str | None = None,
    object: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 30,
) -> list[dict]:
    """按 subject + 可选过滤条件查 episode 时间线，按 valid_from 升序返回。

    `subject` 必传（受控词表，p1 / p2 / topic:* / event:* / person:* / place:*）。
    `since` / `until` 接受 YYYY-MM 或 YYYY-MM-DD；解析失败的边界按"不限"处理。
    """
    if not _is_valid_node(subject):
        return []

    sql = (
        "SELECT id, subject, predicate, object, polarity, intensity, "
        "valid_from, valid_to, chunk_id, evidence, confidence "
        "FROM episodes WHERE subject = ?"
    )
    params: list[Any] = [subject]
    if predicate:
        sql += " AND predicate = ?"
        params.append(predicate)
    if object:
        sql += " AND object = ?"
        params.append(object)

    since_dt = _parse_bound(since, end=False)
    until_dt = _parse_bound(until, end=True)
    if since_dt is not None:
        sql += " AND valid_to >= ?"
        params.append(since_dt.isoformat(timespec="seconds"))
    if until_dt is not None:
        sql += " AND valid_from <= ?"
        params.append(until_dt.isoformat(timespec="seconds"))

    sql += " ORDER BY valid_from ASC LIMIT ?"
    params.append(max(1, min(int(limit), 200)))

    with _read_lock:
        con = _get_read_con(persona)
        rows = con.execute(sql, params).fetchall()

    out = []
    for r in rows:
        out.append(
            {
                "id": r[0],
                "subject": r[1],
                "predicate": r[2],
                "object": r[3],
                "polarity": r[4],
                "intensity": r[5],
                "valid_from": str(r[6]) if r[6] else None,
                "valid_to": str(r[7]) if r[7] else None,
                "chunk_id": r[8],
                "evidence": r[9],
                "confidence": r[10],
            }
        )
    return out


def list_predicates() -> list[str]:
    """返回受控谓词词表（chat 工具初始化 / 调试用）。"""
    return list(EPISODE_PREDICATES)


# ============================================================
# 命令行入口（调试 / 重抽用）
# ============================================================


if __name__ == "__main__":
    import argparse

    from .logging_setup import setup_logging
    from .paths import default_persona

    setup_logging()

    parser = argparse.ArgumentParser(
        description="时序关系图谱：从 L1 抽 episode 入 episodes.duckdb"
    )
    parser.add_argument("--persona", default=default_persona(), help="persona id")
    parser.add_argument("--workers", type=int, default=8, help="LLM 抽取并发")
    parser.add_argument("--reset", action="store_true", help="清表后重抽（慎用）")
    parser.add_argument(
        "--show",
        nargs="?",
        const="",
        help="只展示当前 episode 数量与 predicate 分布，不抽取（可加 subject 过滤）",
    )
    args = parser.parse_args()

    if args.show is not None:
        with _read_lock:
            con = _get_read_con(args.persona)
            if args.show:
                rows = con.execute(
                    "SELECT predicate, COUNT(*) FROM episodes "
                    "WHERE subject = ? GROUP BY predicate ORDER BY 2 DESC",
                    [args.show],
                ).fetchall()
                print(f"subject={args.show!r} 的谓词分布：")
            else:
                rows = con.execute(
                    "SELECT predicate, COUNT(*) FROM episodes GROUP BY predicate ORDER BY 2 DESC"
                ).fetchall()
                print("全部 episode 谓词分布：")
            total = 0
            for p, n in rows:
                print(f"  {p:<32s} {n}")
                total += n
            print(f"\n共 {total} 条")
    else:
        if args.reset:
            reset_db(args.persona)
            logger.info("episodes 已清空表")
        extract_all_episodes(persona=args.persona, workers=args.workers)
