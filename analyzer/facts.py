"""长期事实库：从 L1 蒸馏结果增量抽取结构化事实，按 key 主键存 DuckDB。

P1-5 后每个 persona 单独一份 facts.duckdb（在 data/personas/<id>/ 下），
schema 不再带 persona 列；persona 入参仅用于路由到正确的 DB 文件。

为什么需要：
- L5 是叙事性长文，但有些事实是结构化、可枚举的（生日 / 工作 / 宠物 / 喜恶 / 过敏 等）
- 模型在 L5 文本里硬找事实既慢又容易出错
- 本模块把这些事实抽出来落表，chat 端用 `get_fact` / `list_facts` 工具精确查询

冲突策略（按 confidence promote，全量历史）：
- 同一 key 新 value 与旧 value（归一化后）不同：
  - new_confidence >= old_confidence → **promote**（更新 value/confidence/source/last_updated）
  - 否则 → 保留旧 value
- 不论是否 promote，每次出现都往 history 数组追加一条带 ts 的记录
  （含 promoted 与 previous_value 字段，便于回看演化）

增量：靠 `facts_processed_chunks(chunk_id)` 子表标记已处理的 L1 段，重跑只抽新增。

并发：LLM 抽取走 ThreadPoolExecutor 并发；DuckDB upsert 在主线程串行执行，无需加锁。
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from .client import call_llm_json
from .logging_setup import get_logger, log_progress
from .members import load_members
from .paths import facts_db_path
from .paths import l1_path as _l1_path
from .prompts import FACT_EXTRACT_SYSTEM, FACT_EXTRACT_USER

logger = get_logger("facts")

# 每段 L1 最多抽 N 条事实，避免噪声膨胀（prompt 里也写一遍硬约束）
MAX_FACTS_PER_CHUNK = 8

# 低于此 confidence 直接丢弃，避免污染库
MIN_CONFIDENCE = 0.5


# ============================================================
# 数据结构
# ============================================================


@dataclass
class FactRecord:
    """从 LLM 抽取出的单条事实（尚未入库）。"""

    key: str
    value: str
    confidence: float
    evidence: str  # 原话或事件摘要一句，便于人工核对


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
        path = facts_db_path(persona)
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
    Web/eval 场景下 chat workers 并发调 get_fact 会触发崩溃，
    所以读操作统一在 `_read_lock` 内串行化（与 episodes.py 同一约定）。

    DuckDB 不允许同进程同时持有同一文件的 write + read-only 连接，
    所以这里在打开 read-only 之前**强制关闭**同 persona 的 write con
    （pipeline 路径执行完留下的常驻 _write_cons 会被淘汰）。
    """
    con = _read_cons.get(persona)
    if con is None:
        path = facts_db_path(persona)
        if not path.exists():
            # 文件不存在时先用写连接建表，建完关掉避免锁住文件
            _get_con(persona)
        write_con = _write_cons.pop(persona, None)
        if write_con is not None:
            try:
                write_con.close()
            except Exception:
                pass
        con = duckdb.connect(str(path), read_only=True)
        _read_cons[persona] = con
    return con


def _has_persona_column(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = ? AND column_name = 'persona' LIMIT 1",
        [table],
    ).fetchone()
    return row is not None


def _table_exists(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_name = ? LIMIT 1",
        [table],
    ).fetchone()
    return row is not None


def _migrate_legacy_schema(con: duckdb.DuckDBPyConnection) -> None:
    """P1-5 兼容：旧 facts.duckdb 表带 persona 列（PK = (persona, key)）。

    迁移策略：
    - 若发现 `facts.persona` 存在，按 persona 折叠去重保留 last_updated 最新一行
    - `facts_processed_chunks.persona` 直接丢掉（chunk_id 已唯一）
    - 用 CREATE TABLE … AS … + DROP + RENAME 在事务里完成；崩了原表还在
    - idempotent：第二次跑时 _has_persona_column 返回 False，整段跳过
    """
    if _table_exists(con, "facts") and _has_persona_column(con, "facts"):
        personas = [r[0] for r in con.execute("SELECT DISTINCT persona FROM facts").fetchall()]
        logger.warning(
            "facts 检测到旧 schema（facts.persona 列存在，分区：%s），自动重建为 per-persona 单分区表",
            personas,
        )
        con.execute("BEGIN")
        try:
            # last_updated 最新的行胜出（同 key 跨分区冲突时极少见，但兜底）
            con.execute(
                """
                CREATE TABLE facts_new AS
                SELECT key, value, confidence, source_chunk_id,
                       first_seen, last_updated, history
                FROM (
                    SELECT *,
                           ROW_NUMBER() OVER (
                               PARTITION BY key
                               ORDER BY last_updated DESC NULLS LAST
                           ) AS rn
                    FROM facts
                ) WHERE rn = 1
                """
            )
            con.execute("DROP TABLE facts")
            con.execute("ALTER TABLE facts_new RENAME TO facts")
            con.execute("ALTER TABLE facts ADD PRIMARY KEY (key)")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

    if _table_exists(con, "facts_processed_chunks") and _has_persona_column(
        con, "facts_processed_chunks"
    ):
        logger.warning(
            "facts 检测到旧 schema（facts_processed_chunks.persona 列存在），自动重建为单列 chunk_id PK"
        )
        con.execute("BEGIN")
        try:
            con.execute(
                """
                CREATE TABLE facts_processed_chunks_new AS
                SELECT DISTINCT chunk_id,
                       MIN(processed_at) AS processed_at
                FROM facts_processed_chunks
                GROUP BY chunk_id
                """
            )
            con.execute("DROP TABLE facts_processed_chunks")
            con.execute("ALTER TABLE facts_processed_chunks_new RENAME TO facts_processed_chunks")
            con.execute("ALTER TABLE facts_processed_chunks ADD PRIMARY KEY (chunk_id)")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise


def _ensure_schema(con: duckdb.DuckDBPyConnection) -> None:
    # 旧版本兼容：先就地迁掉带 persona 列的历史表
    _migrate_legacy_schema(con)

    con.execute(
        """
        CREATE TABLE IF NOT EXISTS facts (
            key             VARCHAR PRIMARY KEY,
            value           VARCHAR NOT NULL,
            confidence      DOUBLE,
            source_chunk_id VARCHAR,
            first_seen      TIMESTAMP NOT NULL,
            last_updated    TIMESTAMP NOT NULL,
            history         JSON NOT NULL
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS facts_processed_chunks (
            chunk_id  VARCHAR PRIMARY KEY,
            processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def reset_db(persona: str) -> None:
    """清表（仅供测试 / 重抽场景）。生产路径不调用。"""
    con = _get_con(persona)
    con.execute("DELETE FROM facts")
    con.execute("DELETE FROM facts_processed_chunks")


# ============================================================
# 工具函数
# ============================================================


_WS_RE = re.compile(r"\s+")
_FULLWIDTH_DIGIT_RE = re.compile(r"[０-９]")


def _normalize_value(value: str) -> str:
    """归一化 value 用于冲突判断（不改 value 本身存的字面值）。

    简化版：
    - 去首尾空白 + 折叠中间多空白
    - 全角数字转半角
    - 统一小写（英文场景）
    """
    s = value.strip()
    s = _WS_RE.sub(" ", s)
    s = _FULLWIDTH_DIGIT_RE.sub(lambda m: chr(ord(m.group(0)) - ord("０") + ord("0")), s)
    return s.lower()


def _ts_from_l1(record: dict[str, Any]) -> datetime:
    """从 L1 record 推断事件发生时间，优先 end_ts（秒级 unix 时间戳）。

    L1 jsonl 中 ts 字段为 10 位秒级时间戳（与 preprocess.py 中 msg['ts'] 一致）。
    历史数据若误存为 13 位毫秒，按位数自动适配。
    """
    end_ts = record.get("end_ts")
    if isinstance(end_ts, (int, float)) and end_ts > 0:
        # 10 位是秒，13 位是毫秒（兼容历史数据）
        if end_ts > 10**12:
            return datetime.fromtimestamp(end_ts / 1000)
        return datetime.fromtimestamp(end_ts)
    end_str = record.get("end") or record.get("start") or ""
    try:
        return datetime.strptime(end_str.split()[0], "%Y-%m-%d")
    except (ValueError, IndexError):
        return datetime.now()


# ============================================================
# LLM 抽取
# ============================================================


def _format_l1_for_extract(record: dict[str, Any]) -> str:
    """把 L1 记录的结构化字段渲染成给抽取模型的 user prompt 上下文。

    只用 summary / events / key_quotes / signals，不读原始消息——
    既省 token，又借了 L1 蒸馏的"金句精确度"。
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


def extract_facts_one(
    l1_record: dict[str, Any],
    p1_name: str,
    p2_name: str,
    persona: str,
) -> list[FactRecord]:
    """对单条 L1 record 调一次 LLM 抽事实。

    返回过滤后的 FactRecord 列表（已剔除 confidence 过低 / key 为空的脏数据）。
    """
    user_msg = FACT_EXTRACT_USER.format(
        p1=p1_name,
        p2=p2_name,
        max_facts=MAX_FACTS_PER_CHUNK,
        l1_context=_format_l1_for_extract(l1_record),
    )
    system = FACT_EXTRACT_SYSTEM.format(p1=p1_name, p2=p2_name)

    result = call_llm_json(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.2,
        thinking=False,
        persona=persona,
    )

    raw_facts = result.get("facts") or []
    if not isinstance(raw_facts, list):
        return []

    out: list[FactRecord] = []
    for item in raw_facts:
        if not isinstance(item, dict):
            continue
        key = (item.get("key") or "").strip()
        value = (item.get("value") or "").strip()
        if not key or not value:
            continue
        try:
            conf = float(item.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if conf < MIN_CONFIDENCE:
            continue
        out.append(
            FactRecord(
                key=key,
                value=value,
                confidence=conf,
                evidence=(item.get("evidence") or "").strip(),
            )
        )
        if len(out) >= MAX_FACTS_PER_CHUNK:
            break
    return out


# ============================================================
# Upsert（promote 策略）
# ============================================================


def _upsert_one(
    con: duckdb.DuckDBPyConnection,
    fact: FactRecord,
    chunk_id: str,
    when: datetime,
) -> str:
    """对一条 FactRecord 做 upsert，返回动作类型：'insert' / 'promote' / 'keep'。

    - insert：key 首次出现
    - promote：旧值与新值不同，新 confidence >= 旧 confidence，替换 value
    - keep：旧值与新值不同但新 confidence 低，仅 append history
        （同值 / 同值更新 confidence 也归 keep——不写 history，避免膨胀）

    时间字段语义：
    - `first_seen` = min(此 key 所有出现的事件时间)，反映"最早何时被聊到"
    - `last_updated` = max(此 key 所有出现的事件时间)，反映"最近何时被聊到"
    - 由于抽取走 ThreadPoolExecutor 是无序的，这里显式做 min/max 而非按处理顺序
    """
    row = con.execute(
        """
        SELECT value, confidence, history, first_seen, last_updated
        FROM facts WHERE key = ?
        """,
        [fact.key],
    ).fetchone()

    when_iso = when.isoformat(timespec="seconds")

    if row is None:
        history = [
            {
                "ts": when_iso,
                "chunk_id": chunk_id,
                "asserted_value": fact.value,
                "confidence": fact.confidence,
                "evidence": fact.evidence,
                "promoted": True,
                "previous_value": None,
            }
        ]
        con.execute(
            """
            INSERT INTO facts
                (key, value, confidence, source_chunk_id,
                 first_seen, last_updated, history)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                fact.key,
                fact.value,
                fact.confidence,
                chunk_id,
                when_iso,
                when_iso,
                json.dumps(history, ensure_ascii=False),
            ],
        )
        return "insert"

    old_value, old_conf, old_history_raw, old_first, old_last = row
    old_history = json.loads(old_history_raw) if isinstance(old_history_raw, str) else []

    # first_seen / last_updated 取所有出现的时间 min/max
    new_first = min(old_first, when) if old_first else when
    new_last = max(old_last, when) if old_last else when
    new_first_iso = new_first.isoformat(timespec="seconds")
    new_last_iso = new_last.isoformat(timespec="seconds")

    same_value = _normalize_value(old_value) == _normalize_value(fact.value)

    if same_value:
        new_conf = (
            max(float(old_conf or 0.0), fact.confidence)
            if old_conf is not None
            else fact.confidence
        )
        con.execute(
            """
            UPDATE facts SET confidence = ?, first_seen = ?, last_updated = ?
            WHERE key = ?
            """,
            [new_conf, new_first_iso, new_last_iso, fact.key],
        )
        return "keep"

    promoted = fact.confidence >= (old_conf or 0.0)
    history_entry = {
        "ts": when_iso,
        "chunk_id": chunk_id,
        "asserted_value": fact.value,
        "confidence": fact.confidence,
        "evidence": fact.evidence,
        "promoted": promoted,
        "previous_value": old_value,
    }
    new_history = old_history + [history_entry]

    if promoted:
        con.execute(
            """
            UPDATE facts
            SET value = ?, confidence = ?, source_chunk_id = ?,
                first_seen = ?, last_updated = ?, history = ?
            WHERE key = ?
            """,
            [
                fact.value,
                fact.confidence,
                chunk_id,
                new_first_iso,
                new_last_iso,
                json.dumps(new_history, ensure_ascii=False),
                fact.key,
            ],
        )
        return "promote"

    con.execute(
        """
        UPDATE facts
        SET first_seen = ?, last_updated = ?, history = ?
        WHERE key = ?
        """,
        [
            new_first_iso,
            new_last_iso,
            json.dumps(new_history, ensure_ascii=False),
            fact.key,
        ],
    )
    return "keep"


# ============================================================
# 主入口
# ============================================================


def _read_l1_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _load_processed(persona: str) -> set[str]:
    con = _get_con(persona)
    rows = con.execute("SELECT chunk_id FROM facts_processed_chunks").fetchall()
    return {r[0] for r in rows}


def extract_all_facts(
    persona: str,
    l1_path: str | Path | None = None,
    workers: int = 8,
) -> dict[str, int]:
    """全量 / 增量入口：扫 l1.jsonl，跳过已处理 chunk_id，并发抽取并 upsert。

    返回统计 dict：{processed, skipped, inserted, promoted, kept, failed}
    """
    l1_path = Path(l1_path) if l1_path else _l1_path(persona)
    if not l1_path.exists():
        logger.warning("facts 未找到 %s，请先跑 L1 蒸馏", l1_path)
        return {
            "processed": 0,
            "skipped": 0,
            "inserted": 0,
            "promoted": 0,
            "kept": 0,
            "failed": 0,
        }

    p1, p2 = load_members(persona)
    records = _read_l1_jsonl(l1_path)
    processed = _load_processed(persona)

    todo = [r for r in records if str(r.get("id")) not in processed]
    logger.info(
        "facts persona=%s 总 %d 段 L1，已处理 %d，本次抽取 %d",
        persona,
        len(records),
        len(processed),
        len(todo),
    )

    stats = {
        "processed": 0,
        "skipped": len(processed),
        "inserted": 0,
        "promoted": 0,
        "kept": 0,
        "failed": 0,
    }
    if not todo:
        return stats

    con = _get_con(persona)
    action_to_field = {"insert": "inserted", "promote": "promoted", "keep": "kept"}

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(extract_facts_one, r, p1.name, p2.name, persona): r for r in todo}
        n_todo = len(todo)
        seen = 0
        for fut in concurrent.futures.as_completed(futures):
            rec = futures[fut]
            chunk_id = str(rec.get("id"))
            seen += 1
            log_progress(logger, "facts 抽取", seen, n_todo)
            try:
                facts = fut.result()
            except Exception as e:
                stats["failed"] += 1
                logger.warning("chunk %s 抽取失败：%s", chunk_id, e)
                continue

            when = _ts_from_l1(rec)
            for f in facts:
                action = _upsert_one(con, f, chunk_id, when)
                stats[action_to_field[action]] += 1

            con.execute(
                """
                INSERT OR REPLACE INTO facts_processed_chunks (chunk_id)
                VALUES (?)
                """,
                [chunk_id],
            )
            stats["processed"] += 1

    logger.info(
        "facts 完成：新增 %d / promote %d / keep %d / 失败 %d",
        stats["inserted"],
        stats["promoted"],
        stats["kept"],
        stats["failed"],
    )
    return stats


# ============================================================
# 查询 API（供 chat 工具使用）
# ============================================================


def get_fact(key: str, persona: str) -> dict | None:
    """精确查询单条事实。返回完整记录或 None。"""
    with _read_lock:
        con = _get_read_con(persona)
        row = con.execute(
            """
            SELECT key, value, confidence, source_chunk_id,
                   first_seen, last_updated, history
            FROM facts WHERE key = ?
            """,
            [key],
        ).fetchone()
    if row is None:
        return None
    history = json.loads(row[6]) if isinstance(row[6], str) else []
    return {
        "key": row[0],
        "value": row[1],
        "confidence": row[2],
        "source_chunk_id": row[3],
        "first_seen": str(row[4]) if row[4] else None,
        "last_updated": str(row[5]) if row[5] else None,
        "history": history,
    }


def list_fact_keys(persona: str, prefix: str | None = None) -> list[dict]:
    """列出当前所有 key（带当前 value 简要），便于 chat 端先看有什么可查。"""
    with _read_lock:
        con = _get_read_con(persona)
        if prefix:
            rows = con.execute(
                """
                SELECT key, value, confidence
                FROM facts
                WHERE key LIKE ?
                ORDER BY key
                """,
                [prefix + "%"],
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT key, value, confidence
                FROM facts
                ORDER BY key
                """,
            ).fetchall()
    return [{"key": r[0], "value": r[1], "confidence": r[2]} for r in rows]


def get_fact_history(key: str, persona: str) -> list[dict]:
    """返回某个 key 的完整历史时间线（按 ts 升序）。"""
    fact = get_fact(key, persona)
    if fact is None:
        return []
    return fact["history"]


# ============================================================
# 命令行入口（调试 / 重抽用）
# ============================================================


if __name__ == "__main__":
    import argparse

    from .logging_setup import setup_logging
    from .paths import default_persona

    setup_logging()

    parser = argparse.ArgumentParser(description="长期事实库：从 L1 抽取并入库")
    parser.add_argument("--persona", default=default_persona(), help="persona id")
    parser.add_argument("--workers", type=int, default=8, help="LLM 抽取并发")
    parser.add_argument("--reset", action="store_true", help="清表后重抽（慎用）")
    parser.add_argument(
        "--show",
        nargs="?",
        const="",
        help="只展示当前库内容，不抽取（可加 prefix 过滤）",
    )
    args = parser.parse_args()

    if args.show is not None:
        keys = list_fact_keys(args.persona, args.show or None)
        for k in keys:
            print(f"  {k['key']:<40s} {k['value']}  (conf={k['confidence']})")
        print(f"\n共 {len(keys)} 条")
    else:
        if args.reset:
            reset_db(args.persona)
            logger.info("facts 已清空表")
        extract_all_facts(persona=args.persona, workers=args.workers)
