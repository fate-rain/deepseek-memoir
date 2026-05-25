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
- `WEFLOW_DATA_DIR`：覆盖默认 `data/`（测试隔离用，参见 P0-5）

persona 列表与默认值来自 `config/personas.yaml`：

    personas:
      demo:
        display_name: 示例对象
    default: demo
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

DATA_DIR = Path(os.environ.get("WEFLOW_DATA_DIR", "data"))

_PERSONAS_CFG_PATH = Path(__file__).resolve().parent.parent / "config" / "personas.yaml"


# ============================================================
# personas.yaml
# ============================================================


@lru_cache(maxsize=1)
def _load_personas_cfg() -> dict:
    if not _PERSONAS_CFG_PATH.exists():
        # 兜底：缺 yaml 时按 demo 单 persona 跑（首次跑会自动报「请准备 data/raws/demo/full_*.jsonl」）
        return {"personas": {"demo": {"display_name": "示例对象"}}, "default": "demo"}
    data = yaml.safe_load(_PERSONAS_CFG_PATH.read_text(encoding="utf-8")) or {}
    personas = data.get("personas") or {}
    if not isinstance(personas, dict) or not personas:
        raise ValueError(f"{_PERSONAS_CFG_PATH} 缺 personas 段或为空，至少需要 1 个 persona")
    default = data.get("default") or next(iter(personas.keys()))
    if default not in personas:
        raise ValueError(
            f"{_PERSONAS_CFG_PATH} default={default!r} 不在 personas={list(personas)} 里"
        )
    return {"personas": personas, "default": default}


def load_personas() -> dict[str, dict]:
    """返回 {persona_id: {display_name: ...}}，永远至少 1 条。"""
    return dict(_load_personas_cfg()["personas"])


def default_persona() -> str:
    """`config/personas.yaml:default`；缺 yaml 时退回到 'weiwei'。"""
    return _load_personas_cfg()["default"]


def require_persona(persona_id: str) -> str:
    """校验 persona 存在；不存在时抛清晰错误（含可用列表）。"""
    personas = load_personas()
    if persona_id not in personas:
        raise ValueError(
            f"未知 persona {persona_id!r}（可用：{sorted(personas)}）。"
            f"请在 {_PERSONAS_CFG_PATH.relative_to(_PERSONAS_CFG_PATH.parent.parent)} 添加"
        )
    return persona_id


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


def pipeline_runs_db_path(persona_id: str) -> Path:
    return persona_dir(persona_id) / "pipeline_runs.sqlite"


# --- raws ---
def raws_dir(persona_id: str) -> Path:
    return DATA_DIR / "raws" / persona_id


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
