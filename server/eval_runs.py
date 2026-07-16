"""评估任务的后台执行 + 状态跟踪（全局单并发）。

为什么单并发：评估每题都打 LLM（judge + agent），并发跑多个 persona 会互相抢
DeepSeek 限额，也会让 DuckDB VSS 只读连接单例承压；admin 触发的评估天然低频，
一次跑一个足矣。

为什么 in-memory：评估结果本身落 `evals/runs/*.json`（由 scripts/eval.py 负责），
这里只跟踪「当前这一次跑到哪了」的瞬态进度，重启丢掉无所谓——重启后线程也没了。

scripts/ 不是 package，用 importlib 按文件路径加载 scripts/eval.py，复用其
`run_eval` 库函数（与 CLI 同一份实现）。
"""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_EVAL_SCRIPT = _REPO_ROOT / "scripts" / "eval.py"

_eval_mod: ModuleType | None = None
_mod_lock = threading.Lock()


class EvalBusyError(Exception):
    """已有评估在跑时再次触发。"""


def _load_eval_module() -> ModuleType:
    """懒加载 scripts/eval.py 为模块（缓存）。"""
    global _eval_mod
    with _mod_lock:
        if _eval_mod is None:
            spec = importlib.util.spec_from_file_location("weflow_eval_script", _EVAL_SCRIPT)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"无法加载评估脚本 {_EVAL_SCRIPT}")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _eval_mod = mod
        return _eval_mod


# ============================================================
# 任务状态（全局单例）
# ============================================================

_state_lock = threading.Lock()
_state: dict[str, Any] = {
    "status": "idle",  # idle | running | succeeded | failed
    "persona_id": None,
    "done": 0,
    "total": 0,
    "error": None,
    "result_file": None,
    "started_at": None,
    "finished_at": None,
}


def current() -> dict[str, Any]:
    with _state_lock:
        return dict(_state)


def _set(**patch: Any) -> None:
    with _state_lock:
        _state.update(patch)


def start(
    persona: str,
    *,
    workers: int = 2,
    limit: int | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """启动一次后台评估；已有任务在跑则抛 EvalBusyError。返回初始状态快照。"""
    with _state_lock:
        if _state["status"] == "running":
            raise EvalBusyError(
                f"已有评估在跑（persona={_state['persona_id']}, "
                f"{_state['done']}/{_state['total']}），请等其完成"
            )
        _state.update(
            status="running",
            persona_id=persona,
            done=0,
            total=0,
            error=None,
            result_file=None,
            started_at=time.time(),
            finished_at=None,
        )
        snapshot = dict(_state)

    def _on_progress(done: int, total: int) -> None:
        _set(done=done, total=total)

    def _worker() -> None:
        try:
            mod = _load_eval_module()
            target = mod.run_eval(
                persona,
                workers=workers,
                limit=limit,
                category=category,
                on_progress=_on_progress,
            )
            _set(
                status="succeeded",
                result_file=Path(target).name,
                finished_at=time.time(),
            )
        except Exception as e:  # 任何异常都落到状态里给前端看
            _set(
                status="failed",
                error=f"{type(e).__name__}: {e}",
                finished_at=time.time(),
            )

    threading.Thread(target=_worker, name=f"eval-{persona}", daemon=True).start()
    return snapshot


__all__ = ["EvalBusyError", "current", "start"]
