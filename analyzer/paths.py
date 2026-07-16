"""统一的数据目录解析 + persona 命名空间路径函数（P1-5）。

数据布局约定：

    data/
    ├── personas/<persona_id>/                   # 全部 per-persona 产物
    │   ├── chunks.json
    │   ├── l1.jsonl
    │   ├── l2.json  l3.json  l4.json
    │   ├── l5.md  l5_core.md  l5_dynamic.md
    │   ├── l2_cache.json  l3_cache.json  l4_cache.json
    │   ├── chat.duckdb  l1_vec.duckdb
    │   ├── members.json
    │   ├── facts.duckdb
    │   ├── episodes.duckdb
    │   ├── llm_cache.duckdb  llm_cache/
    │   └── llm_calls.sqlite
    └── raws/<persona_id>/full_*.jsonl           # 原始 jsonl 输入（P0-6）

env：
- `WEFLOW_DATA_DIR`：覆盖默认 `data/`（测试隔离用，参见 P0-5）；
  实际读取走 [`analyzer.config.settings`](config.py)，本模块仅在 import 期 capture 一次

persona 列表与默认值来自可写 registry `data/personas.sqlite`（见 personas_store.py，
已废弃 config/personas.yaml）；由 admin 后台增删改查、上传语料登记。本模块下面 5 个
读函数（load_personas / default_persona / weflow_talker / weflow_sessions /
require_persona）统一转发到 personas_store，上层调用不感知存储介质变化。
"""

from __future__ import annotations

from pathlib import Path

from . import personas_store
from .config import settings

DATA_DIR = settings.data_dir


# ============================================================
# persona registry（转发到 personas_store）
# ============================================================


def load_personas() -> dict[str, dict]:
    """返回 {persona_id: {display_name, self_*, peer_*}}，永远至少 1 条（空库兜底 demo）。"""
    return personas_store.list_all()


def default_persona() -> str:
    """default persona id（registry 空库时兜底 'demo'）。"""
    return personas_store.get_default()


def hidden_personas() -> set[str]:
    """`WEFLOW_HIDDEN_PERSONAS` 逗号分隔集合；prod 用它藏掉 demo（示例对象）。

    只影响列表展示 + default 回退 + 管理员选中校验，不删数据、不改 registry。
    """
    raw = settings.hidden_personas or ""
    return {s.strip() for s in raw.split(",") if s.strip()}


def require_persona(persona_id: str) -> str:
    """校验 persona 存在；不存在时抛清晰错误（含可用列表）。"""
    personas = load_personas()
    if persona_id not in personas:
        raise ValueError(
            f"未知 persona {persona_id!r}（可用：{sorted(personas)}）。请在管理后台「档案」tab 登记"
        )
    return persona_id


def weflow_talker(persona_id: str) -> str | None:
    """读该 persona 的对方 wxid（registry 的 peer_wxid），作为 WeFlow 同步的 talker。

    未配置返回 None（该 persona 不参与实时同步）。函数名保留 talker 领域语义，
    底层字段已由 weflow_talker 列改名为 peer_wxid。
    """
    return (load_personas().get(persona_id) or {}).get("peer_wxid")


def weflow_sessions() -> list[tuple[str, str, str]]:
    """列出所有配置了对方 wxid（peer_wxid）的 persona，作为多会话仪表盘的会话集合。

    返回 [(persona_id, talker, display_name), ...]，按 persona_id 排序。
    没配 peer_wxid 的 persona（无 L5 实时档案）不入列。
    """
    out: list[tuple[str, str, str]] = []
    for pid, cfg in sorted(load_personas().items()):
        cfg = cfg or {}
        talker = cfg.get("peer_wxid")
        if talker:
            out.append((pid, talker, cfg.get("display_name") or pid))
    return out


def reply_enabled_sessions() -> list[tuple[str, str, str]]:
    """回复助手白名单：只列 `reply_enabled=1` 且配了 `peer_wxid` 的会话。

    与 weflow_sessions() 的区别：后者供增量蒸馏（scheduler）全量消费，本函数供回复
    助手，额外叠加白名单过滤。返回结构一致 [(persona_id, talker, display_name), ...]。
    """
    out: list[tuple[str, str, str]] = []
    for pid, cfg in sorted(load_personas().items()):
        cfg = cfg or {}
        talker = cfg.get("peer_wxid")
        if talker and cfg.get("reply_enabled"):
            out.append((pid, talker, cfg.get("display_name") or pid))
    return out


def sync_enabled_sessions() -> list[tuple[str, str, str]]:
    """定时增量蒸馏白名单：只列 `sync_enabled=1` 且配了 `peer_wxid` 的会话。

    与 weflow_sessions() 的区别：后者是"全量"（手动 sync 反查仍用它），本函数专供
    scheduler 定时循环，额外叠加白名单过滤。返回结构一致 [(persona_id, talker, display_name), ...]。
    """
    out: list[tuple[str, str, str]] = []
    for pid, cfg in sorted(load_personas().items()):
        cfg = cfg or {}
        talker = cfg.get("peer_wxid")
        if talker and cfg.get("sync_enabled"):
            out.append((pid, talker, cfg.get("display_name") or pid))
    return out


# ============================================================
# 路径函数（全部 per-persona，data/ 根只剩 personas/ 和 raws/）
# ============================================================


def persona_dir(persona_id: str, *, create: bool = False) -> Path:
    """`data/personas/<persona_id>/`，默认**不 mkdir**。

    - 读路径（`/api/meta` / health_check / chat 工具）→ 走默认，避免无端创建空目录污染 `list_existing_personas()`
    - 写路径（preprocess / distill / store / facts / client 等需要落盘的）→ 显式 `create=True`
    """
    p = DATA_DIR / "personas" / persona_id
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


# --- L1-L5 产物 ---
def chunks_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "chunks.json"


def l1_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l1.jsonl"


def l2_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l2.json"


def l3_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l3.json"


def l4_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l4.json"


def l5_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l5.md"


def l5_core_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l5_core.md"


def l5_dynamic_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l5_dynamic.md"


def l2_cache_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l2_cache.json"


def l3_cache_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l3_cache.json"


def l4_cache_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l4_cache.json"


# --- DuckDB / sqlite ---
def duckdb_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "chat.duckdb"


def l1_vec_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "l1_vec.duckdb"


def embed_cache_path(persona_id: str) -> Path:
    """embedding 向量缓存（按 model+文本 复用，支持切回模型/增量只编码新增）。"""
    return persona_dir(persona_id) / "embed_cache.duckdb"


def members_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "members.json"


def facts_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "facts.duckdb"


def episodes_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "episodes.duckdb"


def llm_cache_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "llm_cache.duckdb"


def llm_cache_dir(persona_id: str) -> Path:
    return persona_dir(persona_id) / "llm_cache"


def llm_calls_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "llm_calls.sqlite"


def reply_session_path(persona_id: str) -> Path:
    """data/personas/<id>/reply_session.json：回复助手会话态（军师主线 + 轮次号）。

    运行时态（与 .weflow_sync.json 同族）：易失、可丢弃、不进快照、不纳入 health_check。
    损坏 / 缺失时调用方自愈当空，不报警。
    """
    return persona_dir(persona_id) / "reply_session.json"


def pipeline_runs_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "pipeline_runs.sqlite"


def reply_history_db_path(persona_id: str) -> Path:
    """data/personas/<id>/reply_history.sqlite：回复助手逐轮历史归档。

    持久态、不可重建（不记就永远没有）；缺失自愈当空、不纳入 health_check、不进快照。
    """
    return persona_dir(persona_id) / "reply_history.sqlite"


def chat_history_db_path(persona_id: str) -> Path:
    """data/personas/<id>/chat_threads.sqlite：关系全景顾问多会话历史。

    持久态、不可重建（不记就永远没有）；缺失自愈当空、不纳入 health_check、不进快照。
    """
    return persona_dir(persona_id) / "chat_threads.sqlite"


# --- raws ---
def raws_dir(persona_id: str) -> Path:
    return DATA_DIR / "raws" / persona_id


def weflow_sync_path(persona_id: str) -> Path:
    """data/raws/<persona>/.weflow_sync.json：WeFlow 增量同步水位（已被 data/ gitignore）。"""
    return raws_dir(persona_id) / ".weflow_sync.json"


# --- 顶级（跨 persona）---
def auth_db_path() -> Path:
    """`data/auth.sqlite`：链接 token 认证 + 用户/角色管理（P3-1）。

    **不进** `personas/<id>/`：账号系统跨 persona（一个 host 可能管多份私聊；
    删某个 persona 不应连带删账号）。
    """
    return DATA_DIR / "auth.sqlite"


# ============================================================
# 工具：列出所有"实际有产物"的 persona（health_check / 清理脚本用）
# ============================================================


def list_existing_personas() -> list[str]:
    """扫描 data/personas/*/ 返回当前有目录的 persona id 列表。"""
    root = DATA_DIR / "personas"
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir())
