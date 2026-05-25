"""L2/L3/L4 业务级增量缓存的通用工具。

每层维护一个独立 cache 文件（data/l{2,3,4}_cache.json），结构对称：

    {
      "version": 1,
      "prompt_version": "<sha256(prompt 模板 + p1/p2 真名)>",
      "entries": {
        "<period key, 如 '2026-W19'>": {
          "input_key":   "<sha256 of 输入指纹列表>",
          "result_hash": "<sha256 of result JSON>",
          "result":      { ... 原蒸馏结果 dict ... }
        }
      }
    }

传播方式（自下而上）：
- L2 input = 本周 L1 业务指纹列表
- L3 input = 本月每周的 (week, L2 result_hash)
- L4 input = 本季每月的 (month, L3 result_hash)

任一层 prompt_version 不匹配 → 该层 cache 全弃 → result_hash 变化 → 上层自动失效。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .storage import atomic_write_json

CACHE_SCHEMA_VERSION = 1


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def compute_input_key(items: list[str]) -> str:
    """对输入指纹列表算稳定 hash。items 内部顺序不敏感（自动 sort）。"""
    canonical = "\n".join(sorted(items))
    return _sha256(canonical)


def compute_result_hash(result: dict) -> str:
    """对蒸馏结果 dict 算稳定 hash（sort_keys 保证序列化确定）。"""
    canonical = json.dumps(result, ensure_ascii=False, sort_keys=True)
    return _sha256(canonical)


def compute_prompt_version(*parts: str) -> str:
    """把 prompt 模板 / format 函数源码 / 真名等拼起来算指纹。

    任一组成部分变了，prompt_version 即变 → 该层 cache 全弃。
    """
    canonical = "\0".join(parts)
    return _sha256(canonical)


def load_cache(path: Path) -> dict[str, Any]:
    """文件不存在或损坏时返回空骨架。"""
    if not path.exists():
        return {"version": CACHE_SCHEMA_VERSION, "prompt_version": "", "entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "entries" not in data:
            return {"version": CACHE_SCHEMA_VERSION, "prompt_version": "", "entries": {}}
        return data
    except (json.JSONDecodeError, OSError):
        return {"version": CACHE_SCHEMA_VERSION, "prompt_version": "", "entries": {}}


def save_cache(path: Path, prompt_version: str, entries: dict[str, dict]) -> None:
    payload = {
        "version": CACHE_SCHEMA_VERSION,
        "prompt_version": prompt_version,
        "entries": entries,
    }
    atomic_write_json(path, payload)
