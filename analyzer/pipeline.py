"""Pipeline 库函数：把 run_pipeline.py 的 step 编排抽出来，事件流通过 on_event 暴露。

设计目的：
- CLI（run_pipeline.py）和 admin 后台（server/admin.py）都能调，行为一致
- step 边界 / 进度更新通过 on_event 回调推出，CLI 端用一个 observer 还原 banner 行为
- distill_l1/l2/l3/l4 等已加 on_progress 钩子，本模块负责把 (done,total,cache_hit) 翻成 step_progress 事件

事件协议（参考 analyzer/agent.py:stream_chat 形态）：
- step_start    : {step}
- step_progress : {step, done, total, cache_hit}      # 仅 L1/L2/L3/L4 发
- step_done     : {step, duration_ms, stats?}
- step_failed   : {step, error}                        # 抛出后中断后续 step
- done          : {duration_ms, succeeded, failed_step?}

线程安全：on_event 在主线程同步调用（distill_l1 在 ThreadPool 主线程的 as_completed 循环里发回调）。
调用方（server）若要跨线程消费，自己做队列。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .distill import (
    distill_l1_all,
    distill_l2,
    distill_l3,
    distill_l4,
    distill_l5,
)
from .episodes import extract_all_episodes
from .facts import extract_all_facts
from .logging_setup import get_logger
from .paths import DATA_DIR
from .paths import chunks_path as _chunks_path
from .preprocess import build_chunks
from .store import build_duckdb, build_l1_vss

logger = get_logger("pipeline")

StepName = Literal[
    # pull / merge 仅用于 WeFlow 增量同步的前置事件（由 server/admin.py 编排层发），
    # 不在 STEPS_ORDER 内、不由 run_pipeline 跑。
    "pull",
    "merge",
    "preprocess",
    "l1",
    "facts",
    "episodes",
    "l2",
    "l3",
    "l4",
    "l5",
    "duckdb",
    "vector",
]

STEPS_ORDER: tuple[StepName, ...] = (
    "preprocess",
    "l1",
    "facts",
    "episodes",
    "l2",
    "l3",
    "l4",
    "l5",
    "duckdb",
    "vector",
)

# step → 在终端 banner 中的显示标题（保持与历史 run_pipeline.py 输出一致）
# pull / merge 仅 WeFlow 增量同步用，由 admin 编排层发事件，不参与 CLI banner 编号。
STEP_BANNERS: dict[StepName, str] = {
    "pull": "拉取 WeFlow 增量",
    "merge": "合并增量入库",
    "preprocess": "Step 1/10: 预处理（清洗 + 会话切片）",
    "l1": "Step 2/10: L1 蒸馏（每段会话 → 结构化摘要）",
    "facts": "Step 3/10: 长期事实库抽取（upsert 到 facts.duckdb，per-persona）",
    "episodes": (
        "Step 4/10: 时序关系图谱抽取（episodes.duckdb，per-persona，"
        "P2-1 query_relation 工具数据源）"
    ),
    "l2": "Step 5/10: L2 周聚合",
    "l3": "Step 6/10: L3 月聚合",
    "l4": "Step 7/10: L4 季度聚合（压缩长跨度，避免 L5 上下文超限）",
    "l5": "Step 8/10: L5 终极全景档案（v4-pro + thinking · core+dynamic 双层）",
    "duckdb": "Step 9/10: 建 DuckDB 索引（原始消息 SQL 表）",
    "vector": "Step 10/10: 建 L1 向量索引（embedding 模型 + DuckDB VSS）",
}


@dataclass
class PipelineEvent:
    """事件对象。

    payload 字段约定：
    - step_start    : {}
    - step_progress : {done: int, total: int, cache_hit: int}
    - step_done     : {duration_ms: int, stats: dict?}    # stats 可选
    - step_failed   : {error: str}
    - done          : {duration_ms: int, succeeded: bool, failed_step: str?}
    """

    type: Literal["step_start", "step_progress", "step_done", "step_failed", "done"]
    step: StepName | None
    ts: float
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "step": self.step,
            "ts": self.ts,
            "payload": dict(self.payload),
        }


EventCallback = Callable[[PipelineEvent], None]
CancelCheck = Callable[[], bool]


class PipelineCancelled(Exception):
    """协作式取消信号：`should_cancel()` 返回 True 时在 step 边界 / 进度回调处抛出。

    调用方（server/admin.py）据此把 run finalize 成 `cancelled` 而非 `failed`。
    因为每个 step 内部都是原子写入 + 指纹/业务缓存可断点续传，半途取消不会留下
    脏产物，下次重跑会自动补齐。
    """


def _emit(on_event: EventCallback | None, ev: PipelineEvent) -> None:
    if on_event is None:
        return
    try:
        on_event(ev)
    except Exception as e:
        # observer 出错不能拖垮主流程
        logger.warning("pipeline on_event 回调异常（已忽略）：%s", e)


def _make_progress_emitter(
    on_event: EventCallback | None,
    step: StepName,
    should_cancel: CancelCheck | None = None,
) -> Callable[[int, int, int], None]:
    """工厂：把 distill 的 (done,total,cache_hit) 翻成 step_progress 事件。

    每次进度回调后顺便检查取消信号——L1/L2/L3/L4 是耗时大头，借进度节拍把取消
    粒度细化到「一段会话 / 一周 / 一月 / 一季」，而非死等整个 step 跑完。
    """

    def cb(done: int, total: int, cache_hit: int) -> None:
        _emit(
            on_event,
            PipelineEvent(
                type="step_progress",
                step=step,
                ts=time.time(),
                payload={"done": done, "total": total, "cache_hit": cache_hit},
            ),
        )
        if should_cancel is not None and should_cancel():
            raise PipelineCancelled()

    return cb


def run_pipeline(
    persona: str,
    jsonl: list[str],
    *,
    from_step: StepName = "preprocess",
    workers: int = 8,
    skip_vector: bool = False,
    rebuild_l5_core: bool = False,
    force_rebuild: bool = False,
    on_event: EventCallback | None = None,
    should_cancel: CancelCheck | None = None,
) -> None:
    """同步阻塞跑完整条 pipeline；on_event 在每个 step 边界 / 进度更新时回调。

    Args:
        persona: persona id（必须在 personas.yaml 里）
        jsonl: 原始 jsonl 文件路径（preprocess / duckdb 步骤会用到）
        from_step: 从哪一步开始（断点续传）
        workers: L1 / facts / episodes 的并发数
        skip_vector: 跳过 vector 步骤
        rebuild_l5_core: 强制重建 L5 core 层
        force_rebuild: 跳过 L2/L3/L4 业务级缓存
        on_event: 每个事件回调一次；None 表示静默运行
        should_cancel: 协作式取消回调；返回 True 时在 step 边界 / 进度节拍处
            抛 `PipelineCancelled`。None 表示不可取消。

    Note:
        - 调用方负责数据骤减预检 / persona 校验 / jsonl 路径校验
        - 任一 step 抛出会发 step_failed + done(succeeded=False) 后再 reraise
        - 取消时发 done(succeeded=False, cancelled=True) 后 reraise PipelineCancelled
    """
    if from_step not in STEPS_ORDER:
        raise ValueError(f"未知 from_step={from_step!r}（合法：{STEPS_ORDER}）")
    if not jsonl:
        raise ValueError("jsonl 列表为空")

    start_idx = STEPS_ORDER.index(from_step)
    enabled = set(STEPS_ORDER[start_idx:])
    if skip_vector:
        enabled.discard("vector")

    t0 = time.time()
    failed_step: StepName | None = None

    try:
        for step in STEPS_ORDER:
            if step not in enabled:
                continue
            if should_cancel is not None and should_cancel():
                raise PipelineCancelled()
            _run_one_step(
                step,
                persona=persona,
                jsonl=jsonl,
                workers=workers,
                rebuild_l5_core=rebuild_l5_core,
                force_rebuild=force_rebuild,
                on_event=on_event,
                should_cancel=should_cancel,
            )
    except PipelineCancelled:
        _emit(
            on_event,
            PipelineEvent(
                type="done",
                step=None,
                ts=time.time(),
                payload={
                    "duration_ms": int((time.time() - t0) * 1000),
                    "succeeded": False,
                    "cancelled": True,
                },
            ),
        )
        raise
    except Exception as e:
        failed_step = _current_step_from_exc(e) or None
        # _run_one_step 内部已发 step_failed
        _emit(
            on_event,
            PipelineEvent(
                type="done",
                step=None,
                ts=time.time(),
                payload={
                    "duration_ms": int((time.time() - t0) * 1000),
                    "succeeded": False,
                    "failed_step": failed_step,
                    "error": f"{type(e).__name__}: {e}",
                },
            ),
        )
        raise

    _emit(
        on_event,
        PipelineEvent(
            type="done",
            step=None,
            ts=time.time(),
            payload={
                "duration_ms": int((time.time() - t0) * 1000),
                "succeeded": True,
            },
        ),
    )


def _current_step_from_exc(_exc: BaseException) -> StepName | None:
    """占位：当前实现里 step_failed 已带 step 字段，done 用 None 也可。"""
    return None


# ============================================================
# 单步 dispatcher
# ============================================================


def _run_one_step(
    step: StepName,
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    """跑一个 step：发 step_start → 调真实函数 → 发 step_done / step_failed。"""
    _emit(
        on_event,
        PipelineEvent(type="step_start", step=step, ts=time.time(), payload={}),
    )
    t0 = time.time()
    try:
        stats = _STEP_RUNNERS[step](
            persona=persona,
            jsonl=jsonl,
            workers=workers,
            rebuild_l5_core=rebuild_l5_core,
            force_rebuild=force_rebuild,
            on_event=on_event,
            should_cancel=should_cancel,
        )
    except PipelineCancelled:
        # 取消不是失败：不发 step_failed，交给 run_pipeline 顶层统一发 done(cancelled)
        raise
    except Exception as e:
        _emit(
            on_event,
            PipelineEvent(
                type="step_failed",
                step=step,
                ts=time.time(),
                payload={"error": f"{type(e).__name__}: {e}"},
            ),
        )
        raise

    payload: dict[str, Any] = {"duration_ms": int((time.time() - t0) * 1000)}
    if stats is not None:
        payload["stats"] = stats
    _emit(
        on_event,
        PipelineEvent(type="step_done", step=step, ts=time.time(), payload=payload),
    )


# ============================================================
# 各 step 的薄包装：调原函数，返回可被序列化的 stats 或 None
# ============================================================


def _step_preprocess(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> dict[str, Any]:
    chunks = build_chunks(*jsonl, persona=persona)
    return {"n_chunks": len(chunks)}


def _step_l1(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    distill_l1_all(
        persona,
        workers=workers,
        on_progress=_make_progress_emitter(on_event, "l1", should_cancel),
    )
    return None


def _step_facts(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> dict[str, Any]:
    return extract_all_facts(persona=persona, workers=workers)


def _step_episodes(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> dict[str, Any]:
    return extract_all_episodes(persona=persona, workers=workers)


def _step_l2(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    distill_l2(
        persona,
        force_rebuild=force_rebuild,
        on_progress=_make_progress_emitter(on_event, "l2", should_cancel),
    )
    return None


def _step_l3(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    distill_l3(
        persona,
        force_rebuild=force_rebuild,
        on_progress=_make_progress_emitter(on_event, "l3", should_cancel),
    )
    return None


def _step_l4(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    distill_l4(
        persona,
        force_rebuild=force_rebuild,
        on_progress=_make_progress_emitter(on_event, "l4", should_cancel),
    )
    return None


def _step_l5(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    distill_l5(persona, rebuild_core=rebuild_l5_core)
    return None


def _step_duckdb(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    build_duckdb(*jsonl, persona=persona)
    return None


def _step_vector(
    *,
    persona: str,
    jsonl: list[str],
    workers: int,
    rebuild_l5_core: bool,
    force_rebuild: bool,
    on_event: EventCallback | None,
    should_cancel: CancelCheck | None = None,
) -> None:
    build_l1_vss(persona)
    return None


_STEP_RUNNERS: dict[StepName, Callable[..., Any]] = {
    "preprocess": _step_preprocess,
    "l1": _step_l1,
    "facts": _step_facts,
    "episodes": _step_episodes,
    "l2": _step_l2,
    "l3": _step_l3,
    "l4": _step_l4,
    "l5": _step_l5,
    "duckdb": _step_duckdb,
    "vector": _step_vector,
}


# ============================================================
# 工具：用于 CLI 端读旧 chunks 行数（数据骤减预检由调用方做）
# ============================================================


def existing_chunks_count(persona: str) -> int:
    """读 data/personas/<persona>/chunks.json 的条目数，缺失或解析失败返 0。"""
    import json

    p = _chunks_path(persona)
    if not p.exists():
        return 0
    try:
        return len(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return 0


# ============================================================
# raws 输入定位（CLI 与 admin 都用）
# ============================================================


class RawsInputError(Exception):
    """raws 目录解析失败。message 已携带可读错误，调用方直接展示给用户。"""


def resolve_persona_inputs(persona: str, *, allow_test: bool = False) -> list[str]:
    """从 `data/raws/<persona>/` 自动定位输入 jsonl。

    - 默认找 `full_*.jsonl`，有且仅有 1 份；多于 1 份 / 0 份抛 RawsInputError
    - `allow_test=True` 时改找 `test_*.jsonl`，规则相同
    """
    raws_dir = DATA_DIR / "raws" / persona
    if not raws_dir.exists():
        raise RawsInputError(
            f"找不到 persona 目录 {raws_dir}；首次运行请把导出的 jsonl 放到 "
            f"data/raws/{persona}/full_<日期>.jsonl"
        )

    pattern = "test_*.jsonl" if allow_test else "full_*.jsonl"
    kind = "test" if allow_test else "full"
    matches = sorted(raws_dir.glob(pattern))
    if not matches:
        raise RawsInputError(f"在 {raws_dir} 找不到 {pattern}（persona={persona}, kind={kind}）")
    if len(matches) > 1:
        rels = ", ".join(str(p) for p in matches)
        raise RawsInputError(
            f"检出 {len(matches)} 份 {kind}_*.jsonl，请整理（约定每个 persona 仅一份）： {rels}"
        )
    return [str(matches[0])]
