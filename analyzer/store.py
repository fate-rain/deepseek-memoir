"""存储与索引：DuckDB（原始消息 SQL 表）+ DuckDB VSS（L1 向量索引）。

DuckDB：用于按时间/用户/类型的精确统计与窗口查询
DuckDB VSS：用 embedding 模型对 L1 摘要+金句生成向量，HNSW 持久化索引，支持语义检索
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from .logging_setup import get_logger
from .paths import duckdb_path, embed_cache_path, l1_vec_path
from .paths import l1_path as _l1_path

logger = get_logger("store")

# embedding 模型经 config/models.yaml 的 `embedding` 字段切换（默认 bge-base-zh-v1.5）。
# 不同模型在「首次下载体积（进度条分母）」与「检索前缀」上不同，统一收口到 profiles。
_embedding_model: str | None = None


def embedding_model() -> str:
    """当前 embedding 模型 repo id（读 config/models.yaml `embedding`，缺省 bge-base-zh-v1.5）。"""
    global _embedding_model
    if _embedding_model is None:
        from .client import _load_models_cfg

        _embedding_model = _load_models_cfg().get("embedding") or "BAAI/bge-base-zh-v1.5"
    return _embedding_model


# 各 embedding 模型档案：
#   total_bytes  —— 首次 lazy 下载体积，仅作进度条分母（估算偏差不影响，进度夹 0-99）
#   query_prefix —— 检索 query 端前缀（bge-zh 系列要中文前缀；Qwen3 用指令式；bge-m3 无）
#   doc_prefix   —— 被索引 passage 端前缀（当前候选均为空，预留）
EMBEDDING_PROFILES: dict[str, dict[str, Any]] = {
    "BAAI/bge-m3": {"total_bytes": 2_300_000_000, "query_prefix": "", "doc_prefix": ""},
    "BAAI/bge-large-zh-v1.5": {
        "total_bytes": 1_300_000_000,
        "query_prefix": "为这个句子生成表示以用于检索相关文章：",
        "doc_prefix": "",
    },
    "BAAI/bge-base-zh-v1.5": {
        "total_bytes": 410_000_000,
        "query_prefix": "为这个句子生成表示以用于检索相关文章：",
        "doc_prefix": "",
    },
    "BAAI/bge-small-zh-v1.5": {
        "total_bytes": 100_000_000,
        "query_prefix": "为这个句子生成表示以用于检索相关文章：",
        "doc_prefix": "",
    },
    "Qwen/Qwen3-Embedding-0.6B": {
        "total_bytes": 1_200_000_000,
        "query_prefix": "Instruct: Given a web search query, retrieve relevant passages\nQuery: ",
        "doc_prefix": "",
    },
}
# 不在表内的模型：无前缀、按 bge-m3 体积估进度条分母
_DEFAULT_PROFILE: dict[str, Any] = {
    "total_bytes": 2_300_000_000,
    "query_prefix": "",
    "doc_prefix": "",
}


def embedding_profile() -> dict[str, Any]:
    return EMBEDDING_PROFILES.get(embedding_model(), _DEFAULT_PROFILE)


def embedding_query_prefix() -> str:
    return embedding_profile()["query_prefix"]


def embedding_doc_prefix() -> str:
    return embedding_profile()["doc_prefix"]


def embedding_total_bytes() -> int:
    return embedding_profile()["total_bytes"]


def embedding_model_label() -> str:
    """UI/日志用短名，如 'bge-m3'。"""
    return embedding_model().split("/")[-1]


# ============================================================
# DuckDB：原始消息表
# ============================================================


def build_duckdb(
    *jsonl_paths: str | Path,
    persona: str,
    db_path: str | Path | None = None,
) -> None:
    """把原始 jsonl 加载为 persona 对应的 chat.duckdb 中的 msgs 表，建时间索引。

    多文件场景会合并，并按 platformMessageId 去重（DISTINCT ON）。
    """
    if not jsonl_paths:
        # P0-6 后：raws 目录化，由 run_pipeline.py / 调用方显式传入
        raise ValueError(
            "build_duckdb 需要至少一个 jsonl 路径"
            "（请用 run_pipeline.py --persona <id> 或显式传 jsonl）"
        )

    db_path = db_path or duckdb_path(persona)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # 释放 chat 侧的只读单例，避免 DuckDB 报 "same database file with a different
    # configuration"（同进程不允许 read_only / read_write 共存）。懒导入断循环依赖。
    from .agent import release_db_connections

    release_db_connections(persona)
    con = duckdb.connect(str(db_path))

    # DuckDB 的 read_json_auto 接受文件列表
    files_sql = "[" + ", ".join(f"'{p}'" for p in jsonl_paths) + "]"

    # CTAS 到临时表 + ALTER RENAME 切换，中断只丢临时表，旧 msgs 仍可被 chat 查询
    try:
        con.execute("BEGIN TRANSACTION")
        con.execute("DROP TABLE IF EXISTS msgs_new")
        con.execute(
            f"""
            CREATE TABLE msgs_new AS
            WITH raw AS (
                SELECT
                    CAST(timestamp AS BIGINT) AS ts,
                    to_timestamp(CAST(timestamp AS BIGINT)) AS dt,
                    CAST(accountName AS VARCHAR) AS who,
                    CAST(type AS INTEGER) AS type,
                    CAST(content AS VARCHAR) AS text,
                    CAST(platformMessageId AS VARCHAR) AS msg_id,
                    CAST(replyToMessageId AS VARCHAR) AS reply_to,
                    ROW_NUMBER() OVER (
                        PARTITION BY COALESCE(CAST(platformMessageId AS VARCHAR),
                                              CAST(timestamp AS VARCHAR) || '|' ||
                                              COALESCE(CAST(sender AS VARCHAR), '') || '|' ||
                                              COALESCE(CAST(content AS VARCHAR), ''))
                        ORDER BY timestamp
                    ) AS rn
                FROM read_json_auto({files_sql}, format='newline_delimited',
                                    ignore_errors=true, union_by_name=true)
                WHERE _type = 'message'
            )
            SELECT ts, dt, who, type, text, msg_id, reply_to
            FROM raw
            WHERE rn = 1
            ORDER BY ts
            """
        )
        # 切换：保留旧表为 msgs_old 兜底，最后再删
        con.execute("DROP TABLE IF EXISTS msgs_old")
        has_old = con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'msgs'"
        ).fetchone()[0]
        if has_old:
            # DuckDB 不允许 RENAME 有依赖（索引）的表，先 drop 旧索引
            con.execute("DROP INDEX IF EXISTS idx_msgs_ts")
            con.execute("DROP INDEX IF EXISTS idx_msgs_who")
            con.execute("ALTER TABLE msgs RENAME TO msgs_old")
        con.execute("ALTER TABLE msgs_new RENAME TO msgs")
        con.execute("CREATE INDEX IF NOT EXISTS idx_msgs_ts ON msgs(ts)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_msgs_who ON msgs(who)")
        con.execute("DROP TABLE IF EXISTS msgs_old")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise

    n = con.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
    logger.info(
        "DuckDB 已加载 %d 条消息 → %s%s",
        n,
        db_path,
        f"（合并 {len(jsonl_paths)} 个文件去重）" if len(jsonl_paths) > 1 else "",
    )
    con.close()


# ============================================================
# DuckDB VSS：L1 向量索引（HNSW + 持久化）
# ============================================================


_encoder = None
# bge-m3 加载耗时虽小（mmap），但 eval/L1 蒸馏走 ThreadPoolExecutor 并发，
# 无锁下会有多个 worker 同时进 get_encoder()，各跑一次 SentenceTransformer
# 初始化并把 _encoder 互相覆盖。加双重检查锁让权重只加载一次。
_encoder_lock = threading.Lock()


def _hf_local_cache_dir() -> Path:
    """HF Hub 模型本地缓存目录（如 ~/.cache/huggingface/hub/models--BAAI--bge-m3）。

    `HF_HOME` 是 HuggingFace 框架自身约定的环境变量，由 transformers/
    sentence-transformers 直接读取，跨项目语义一致；故**不进** `analyzer/config.py`
    的项目 env 收口范围（见 O3-2 例外说明）。
    """
    base = Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface")))
    return base / "hub" / f"models--{embedding_model().replace('/', '--')}"


def model_download_bytes() -> int:
    """当前 embedding 模型缓存已落盘字节数（用于首次下载进度条）。

    HF Hub 下载时文件先落 `blobs/`（下载中为 `*.incomplete`），完成后在
    `snapshots/` 建软链。递归求和整个模型缓存目录即可覆盖两种状态。
    """
    root = _hf_local_cache_dir()
    if not root.exists():
        return 0
    total = 0
    for p in root.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
        except OSError:
            continue
    return total


def _has_complete_local_model() -> bool:
    """判断本地缓存是否完整（snapshots 下至少有一个含权重文件的快照）。"""
    snap_root = _hf_local_cache_dir() / "snapshots"
    if not snap_root.exists():
        return False
    for snap in snap_root.iterdir():
        if not snap.is_dir():
            continue
        files = {p.name for p in snap.iterdir()}
        # 关键文件齐了即视为完整
        has_weights = any(f in files for f in ("pytorch_model.bin", "model.safetensors"))
        has_config = "config.json" in files
        if has_weights and has_config:
            return True
    return False


def get_encoder():
    """延迟加载 embedding 模型（线程安全，双重检查锁）。

    - 本地缓存完整 → 启用 HF 离线模式，跳过联网检查（免被网络抖动拖延几十秒）
    - 本地缓存缺失 → 正常联网下载（首次按模型体积，见 EMBEDDING_PROFILES）
    """
    global _encoder
    if _encoder is not None:
        return _encoder

    with _encoder_lock:
        if _encoder is not None:
            return _encoder

        model = embedding_model()
        if _has_complete_local_model():
            # HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE 是 HuggingFace 框架自身
            # 约定的环境变量（由 sentence-transformers / transformers 读取），
            # 不在 analyzer/config.py 的项目 env 收口范围内（O3-2 例外）。
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            # print(f"[Embedding] 检测到本地缓存，启用离线模式加载 {model}...")
        else:
            gb = round(embedding_total_bytes() / 1_000_000_000, 1)
            logger.info(
                "Embedding 本地无缓存，从 HuggingFace 下载 %s（~%sGB，仅首次）...", model, gb
            )

        from sentence_transformers import SentenceTransformer

        _encoder = SentenceTransformer(model)
        return _encoder


def _l1_to_text(item: dict[str, Any]) -> str:
    """把一条 L1 摘要拼成检索文本：摘要 + 话题 + 事件 + 金句。"""
    parts: list[str] = [item.get("summary", "")]
    if topics := item.get("topics"):
        parts.append("话题：" + " ".join(topics))
    if events := item.get("events"):
        parts.append("事件：" + " ".join(e.get("desc", "") for e in events if isinstance(e, dict)))
    if quotes := item.get("key_quotes"):
        parts.append("金句：" + " ".join(q.get("text", "") for q in quotes if isinstance(q, dict)))
    if signals := item.get("signals"):
        parts.append("信号：" + " ".join(signals))
    return " ".join(p for p in parts if p)


# ============================================================
# embedding 向量缓存（按 model+文本 复用）
#
# 跨模型的向量无法复用（不同模型 = 不同向量空间），但同一模型的向量可缓存，
# 解决两类重复编码：①切回用过的模型免重跑 ②增量加聊天后只编码新增 chunk。
# key = hash(model + 被索引文本)；与现有 llm_cache / aggregate_cache 同一哲学。
# 改 _l1_to_text 公式会让 key 变 → 旧条目自然失效（成垃圾，需后续 prune）。
# ============================================================


def _embed_cache_key(model: str, text: str) -> str:
    return hashlib.blake2b(f"{model}\x00{text}".encode(), digest_size=16).hexdigest()


def _embed_cache_connect(persona: str) -> duckdb.DuckDBPyConnection:
    p = embed_cache_path(persona)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(p))
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS embed_cache (
            key        VARCHAR PRIMARY KEY,
            model      VARCHAR,
            dim        INTEGER,
            vec        BLOB,
            updated_at TIMESTAMP DEFAULT now()
        )
        """
    )
    return con


def _embed_cache_get(con: duckdb.DuckDBPyConnection, keys: list[str]) -> dict[str, np.ndarray]:
    """按 key 批量取已缓存向量（命中才返回）。"""
    out: dict[str, np.ndarray] = {}
    chunk = 500  # 避免超长 IN 列表
    for i in range(0, len(keys), chunk):
        batch = keys[i : i + chunk]
        ph = ",".join("?" * len(batch))
        for k, blob in con.execute(
            f"SELECT key, vec FROM embed_cache WHERE key IN ({ph})", batch
        ).fetchall():
            out[k] = np.frombuffer(bytes(blob), dtype=np.float32)
    return out


def _embed_cache_put(
    con: duckdb.DuckDBPyConnection, rows: list[tuple[str, str, int, bytes]]
) -> None:
    if rows:
        con.executemany(
            "INSERT OR REPLACE INTO embed_cache (key, model, dim, vec) VALUES (?, ?, ?, ?)",
            rows,
        )


def build_l1_vss(
    persona: str,
    l1_path: str | Path | None = None,
    db_path: str | Path | None = None,
) -> None:
    """对 L1 全部条目生成 embedding，写入独立的 DuckDB VSS 库（HNSW 索引）。

    向量经 embed_cache 复用：命中的不重 encode，仅对未命中的（新增 chunk /
    新模型）批量编码后回写，使切回模型与增量更新无需全量重跑。
    """
    l1_path = l1_path or _l1_path(persona)
    db_path = db_path or l1_vec_path(persona)
    items = [
        json.loads(line)
        for line in Path(l1_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not items:
        logger.info("Vector L1 为空，跳过索引构建")
        return

    model = embedding_model()
    doc_prefix = embedding_doc_prefix()
    texts = [doc_prefix + _l1_to_text(it) for it in items]
    keys = [_embed_cache_key(model, t) for t in texts]

    cache_con = _embed_cache_connect(persona)
    cached = _embed_cache_get(cache_con, keys)
    miss_idx = [i for i, k in enumerate(keys) if k not in cached]
    if miss_idx:
        logger.info(
            "Vector 缓存命中 %d/%d，新编码 %d 条...",
            len(items) - len(miss_idx),
            len(items),
            len(miss_idx),
        )
        fresh = np.asarray(
            get_encoder().encode(
                [texts[i] for i in miss_idx],
                show_progress_bar=True,
                normalize_embeddings=True,
            ),
            dtype=np.float32,
        )
        put_rows: list[tuple[str, str, int, bytes]] = []
        for j, i in enumerate(miss_idx):
            cached[keys[i]] = fresh[j]
            put_rows.append((keys[i], model, int(fresh[j].shape[0]), fresh[j].tobytes()))
        _embed_cache_put(cache_con, put_rows)
    else:
        logger.info("Vector 全部命中缓存 %d 条，跳过编码", len(items))
    cache_con.close()

    # 按原顺序拼回向量（缓存命中 + 本次新编码）
    vectors = [cached[k] for k in keys]
    # 建表维度以实际向量为准（模型可切换），不再写死 1024
    dim = int(vectors[0].shape[0])

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # 同 build_duckdb：释放 chat 侧 _vec_con 缓存，避免读写配置冲突
    from .agent import release_db_connections

    release_db_connections(persona)
    con = duckdb.connect(str(db_path))
    con.execute("INSTALL vss; LOAD vss;")
    # 持久化 HNSW 索引到磁盘需开实验性 flag，否则 CREATE INDEX 会拒绝非内存库
    con.execute("SET hnsw_enable_experimental_persistence = true;")
    con.execute("DROP INDEX IF EXISTS l1_vec_hnsw")
    con.execute("DROP TABLE IF EXISTS l1_vec")
    con.execute(
        f"""
        CREATE TABLE l1_vec (
            id      INTEGER PRIMARY KEY,
            vec     FLOAT[{dim}],
            payload JSON
        )
        """
    )

    rows = []
    for it, vec in zip(items, vectors):
        payload = {
            "id": it["id"],
            "start": it.get("start"),
            "end": it.get("end"),
            "start_ts": it.get("start_ts"),
            "end_ts": it.get("end_ts"),
            "n_msg": it.get("n_msg"),
            "summary": it.get("summary"),
            "topics": it.get("topics", []),
            "events": it.get("events", []),
            "key_quotes": it.get("key_quotes", []),
            "signals": it.get("signals", []),
            "unresolved": it.get("unresolved", []),
        }
        rows.append((int(it["id"]), vec.tolist(), json.dumps(payload, ensure_ascii=False)))

    # OR REPLACE 对齐旧 Qdrant upsert 的"后写覆盖"语义（l1.jsonl 当前实际有重复 id）
    con.executemany("INSERT OR REPLACE INTO l1_vec VALUES (?, ?, ?)", rows)
    con.execute("CREATE INDEX l1_vec_hnsw ON l1_vec USING HNSW (vec) WITH (metric = 'cosine')")
    con.close()
    logger.info("Vector DuckDB VSS 已建：%d 个点 → %s", len(rows), db_path)


# ============================================================
# 入口
# ============================================================


if __name__ == "__main__":
    import sys

    from .paths import default_persona

    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    persona = sys.argv[2] if len(sys.argv) > 2 else default_persona()
    if step in ("duckdb", "all"):
        raise SystemExit(
            "build_duckdb 需要显式 jsonl 路径，请用 "
            "`python run_pipeline.py --persona <id> --from-step duckdb`"
        )
    if step in ("vector", "all"):
        build_l1_vss(persona)
