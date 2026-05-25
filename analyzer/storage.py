"""产物原子写入 + 启动自检。

为什么需要：
- `data/` 下产物多是全量覆盖（chunks.json / l2-l4.json / l5*.md），
  pipeline 跑到一半 ctrl-c 会留下半截 JSON，下次启动直接解析失败
- 历史上踩过 `l5_core.md` 被 mock 覆盖的坑（详见 ROADMAP P0-5 第 1 项）
- L1 jsonl 出现过 id 重复（P0-4 备忘第 1 条），需要启动时就发现

本模块提供：
- `atomic_write_text/json/bytes`：写 .tmp + os.replace，全量覆盖永不半截
- `health_check`：server 启动 + pipeline L5 入口都调，发现问题立刻报警
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .paths import (
    chunks_path,
    l1_path,
    l2_path,
    l3_path,
    l4_path,
    l5_core_path,
    l5_path,
    list_existing_personas,
    persona_dir,
)

MOCK_MARKER = "MOCK_CORE_CONTENT"
L5_CORE_MIN_BYTES = 200


def atomic_write_text(
    path: str | Path,
    content: str,
    encoding: str = "utf-8",
) -> None:
    """原子写文本：tmp + os.replace，自动 mkdir parent。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding=encoding)
    os.replace(tmp, path)


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def atomic_write_json(
    path: str | Path,
    obj: Any,
    indent: int | None = 2,
    ensure_ascii: bool = False,
) -> None:
    """原子写 JSON。"""
    text = json.dumps(obj, indent=indent, ensure_ascii=ensure_ascii)
    atomic_write_text(path, text)


# ============================================================
# 启动自检
# ============================================================


def _l5_core_is_mock(path: Path) -> bool:
    """l5_core 是否为 mock（体积过小 或 含 MOCK_CORE_CONTENT 标记）。"""
    if not path.exists():
        return False
    try:
        size = path.stat().st_size
        if size < L5_CORE_MIN_BYTES:
            return True
        # 体积大但可能内嵌 mock 标记
        sample = path.read_text(encoding="utf-8", errors="ignore")
        return MOCK_MARKER in sample
    except OSError:
        return False


def _check_json_parseable(path: Path) -> str | None:
    """返回错误消息或 None。"""
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return f"JSON 解析失败：{e.msg} (line {e.lineno} col {e.colno})"
    except OSError as e:
        return f"读取失败：{e}"
    return None


def _check_l1_id_uniqueness(path: Path) -> tuple[int, dict[int, int]]:
    """返回 (总条数, {id: 出现次数} 仅含重复的)。"""
    counts: dict[int, int] = {}
    total = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        total += 1
        rid = r.get("id")
        if rid is None:
            continue
        counts[rid] = counts.get(rid, 0) + 1
    dups = {k: v for k, v in counts.items() if v > 1}
    return total, dups


def _check_persona(persona: str) -> list[str]:
    """单 persona 自检，返回 warnings。"""
    warnings: list[str] = []
    base = persona_dir(persona)

    l5_core = l5_core_path(persona)
    if _l5_core_is_mock(l5_core):
        warnings.append(
            f"[health][{persona}] {l5_core} 疑似 mock 内容（体积 < {L5_CORE_MIN_BYTES} 字节或含 "
            f"{MOCK_MARKER!r} 标记）→ 跑 pipeline 时建议 --rebuild-l5-core"
        )

    expected = [
        (chunks_path(persona), "json"),
        (l1_path(persona), "jsonl"),
        (l2_path(persona), "json"),
        (l3_path(persona), "json"),
        (l4_path(persona), "json"),
        (l5_path(persona), "md"),
    ]
    for p, kind in expected:
        if not p.exists():
            warnings.append(
                f"[health][{persona}] 缺失产物：{p}（先跑 "
                f"`python run_pipeline.py --persona {persona}`）"
            )
            continue
        if kind == "json":
            err = _check_json_parseable(p)
            if err is not None:
                warnings.append(f"[health][{persona}] {p} {err}")

    l1 = l1_path(persona)
    if l1.exists():
        try:
            total, dups = _check_l1_id_uniqueness(l1)
            if dups:
                sample = ", ".join(f"id={k}×{v}" for k, v in list(dups.items())[:5])
                warnings.append(
                    f"[health][{persona}] {l1} 检出 {len(dups)} 个重复 id（共 {total} 条），"
                    f"样例：{sample}{'...' if len(dups) > 5 else ''}"
                    f" → DuckDB VSS 已用 INSERT OR REPLACE 兜底，但建议手动清理"
                )
        except OSError as e:
            warnings.append(f"[health][{persona}] {l1} 读取失败：{e}")

    # base 路径仅用于触发 mkdir / 占位，避免被 lint 标为未使用
    _ = base
    return warnings


def health_check(persona: str | None = None) -> list[str]:
    """检查 data/personas/<id>/ 产物健康度，返回 warning 列表（永远不抛错）。

    被检查项（per-persona）：
    - l5_core.md 是否 mock
    - chunks.json / l1.jsonl / l{2,3,4}.json / l5.md 存在性
    - .json 文件可解析
    - l1.jsonl 的 id 字段唯一性（P0-4 备忘第 1 条留尾）

    `persona=None` 时遍历 `data/personas/*/` 全检；空目录返回 []（首次部署不报警）。
    """
    if persona is not None:
        return _check_persona(persona)
    personas = list_existing_personas()
    if not personas:
        return []
    warnings: list[str] = []
    for p in personas:
        warnings.extend(_check_persona(p))
    return warnings


def l5_core_is_mock(persona: str) -> bool:
    """供 distill_l5 入口判断是否要自动 rebuild_core。"""
    return _l5_core_is_mock(l5_core_path(persona))
