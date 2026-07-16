"""一键离线流水线：预处理 → L1/L2/L3/L4/L5 蒸馏 → DuckDB → 向量索引。

用法：
    python run_pipeline.py                                  # 默认 persona=demo（首次跑会自动提示「请准备 data/raws/demo/full_*.jsonl」）
    python run_pipeline.py --persona <id>                   # 显式指定 persona（如 demo / weiwei / wmx / lzg，对应 config/personas.yaml）
    python run_pipeline.py --persona <id> --allow-test      # 改用 data/raws/<id>/test_*.jsonl
    python run_pipeline.py file1.jsonl                      # 兼容老路径：直接传位置参数
    python run_pipeline.py file1.jsonl file2.jsonl ...      # 增量导入多个文件（合并去重）
    python run_pipeline.py --skip-vector                    # 跳过向量索引
    python run_pipeline.py --from-step l4                   # 从季度聚合开始

raws 目录约定（P0-6）：
- `data/raws/<persona>/full_*.jsonl`：唯一参与 pipeline 的全量，多于 1 份直接报错
- `data/raws/<persona>/test_*.jsonl`：仅 `--allow-test` 才读，用于隔离测试
- `data/raws/<persona>/archive/`：被 merge 替换掉的旧 full + 增量
- 新增量请用 `python scripts/merge_raws.py <persona> incr_*.jsonl --apply` 合并

增量导入特性：
- 多个 jsonl 自动按 platformMessageId 合并去重
- L1 蒸馏按 (start_ts, end_ts, n_msg) 指纹复用，已蒸馏内容不会重新调 LLM
- 新增数据切出新 chunks 后只蒸馏新增部分，已有部分秒过缓存

P2-4 之后：step 编排 / 事件协议都落在 analyzer/pipeline.py，
本文件只负责 argparse、输入解析、数据骤减预检 + 一个把事件翻成统一 logger 日志的 observer。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from analyzer.logging_setup import get_logger
from analyzer.paths import (
    default_persona,
    persona_dir,
    require_persona,
)
from analyzer.pipeline import (
    STEP_BANNERS,
    PipelineEvent,
    RawsInputError,
    existing_chunks_count,
    resolve_persona_inputs,
    run_pipeline,
)

REPO_ROOT = Path(__file__).resolve().parent

logger = get_logger("pipeline")


def _shrink_check(persona: str, jsonl: list[str]) -> None:
    """数据骤减预检：在 build_chunks（会覆盖 chunks.json）之前先 dry-run 估算新 chunks 数。

    新 chunks < 旧版本 50% 时拒绝继续；调用方需要传 `--force-shrink` 显式确认。
    """
    old_n = existing_chunks_count(persona)
    if old_n <= 0:
        return
    from analyzer.preprocess import load_messages, split_sessions

    msgs_preview = load_messages(*jsonl)
    sessions_preview = split_sessions(msgs_preview)
    predicted_n = len(sessions_preview)
    if predicted_n < old_n * 0.5:
        print()
        print("=" * 64)
        print(
            f"⚠️  chunks 即将从 {old_n} 骤减到 ~{predicted_n}（< 50%），"
            "疑似传错 jsonl 或用了小样本。"
        )
        print("    继续会让 L1 校验阶段按指纹清掉旧蒸馏条目，")
        print("    覆盖 L2/L3/L4/L5 全量产物，相当于摧毁 ¥15-25 + 1h 的成本。")
        print()
        print("    若确认要继续（切片策略变了、刻意用 test 样本），加 --force-shrink。")
        print("    若想隔离测试跑（推荐），先：")
        print("      WEFLOW_DATA_DIR=data_test python run_pipeline.py ...")
        print("=" * 64)
        sys.exit(2)


def _make_cli_observer(persona: str):
    """把 PipelineEvent 翻成统一的 logger 日志，保证 CLI 行为零退化。

    每个 step 头 / 全局收尾统一走 `weflow.pipeline` logger，与各 step 内部
    的 `INFO:` 进度行视觉一致（不再用 print 打 ==== banner）。

    - step_start  → INFO 一行 step 标题
    - step_progress → 不打印（distill 内部按 10% 节流打 logging 进度，避免重复）
    - step_done   → preprocess 步骤打印旧 chunks 比对行；其它步骤静默（distill 自己 log 总结）
    - step_failed → ERROR
    - done        → 成功打 INFO（含耗时 + 下一步提示），失败打 ERROR

    `persona` 用于在 preprocess 完成时读旧 chunks 数对比（已在 build_chunks 调用之前预读过，
    但事件内只带 stats={'n_chunks': ...}，仍可独立计算 old_n）。
    """
    # preprocess 之前先记录旧 chunks 数（build_chunks 会覆盖）
    pre_old_n = existing_chunks_count(persona)

    def observer(ev: PipelineEvent) -> None:
        if ev.type == "step_start":
            assert ev.step is not None
            logger.info(STEP_BANNERS[ev.step])
        elif ev.type == "step_done":
            if ev.step == "preprocess":
                stats = ev.payload.get("stats") or {}
                n = stats.get("n_chunks", 0)
                logger.info("预处理完成：切成 %d 个会话片段（旧版本：%d）", n, pre_old_n)
        elif ev.type == "step_failed":
            err = ev.payload.get("error", "未知错误")
            logger.error("step=%s 失败：%s", ev.step, err)
        elif ev.type == "done":
            ok = ev.payload.get("succeeded", False)
            ms = ev.payload.get("duration_ms", 0)
            if ok:
                logger.info("全部完成，耗时 %.1fs", ms / 1000)
                logger.info("下一步：python server/run.py  &&  cd web && npm run dev  打开 Web UI")
            else:
                fs = ev.payload.get("failed_step")
                logger.error("流水线失败（step=%s），耗时 %.1fs", fs, ms / 1000)

    return observer


def main() -> None:
    from analyzer.logging_setup import setup_logging

    setup_logging()
    parser = argparse.ArgumentParser(description="deepseek-memoir 离线流水线")
    parser.add_argument(
        "jsonl",
        nargs="*",
        default=None,
        help=(
            "聊天记录 jsonl 文件路径（兼容老路径，显式传入时不走 --persona 自动定位）。"
            "不指定时按 --persona 自动读 data/raws/<persona>/full_*.jsonl"
        ),
    )
    parser.add_argument(
        "--persona",
        default=default_persona(),
        help=(
            "persona id，决定从 data/raws/<persona>/ 读哪份 jsonl，"
            "并把产物写到 data/personas/<persona>/"
            f"（默认取 config/personas.yaml:default = {default_persona()!r}）"
        ),
    )
    parser.add_argument(
        "--allow-test",
        action="store_true",
        help=(
            "未指定时 test_*.jsonl 被忽略；加此 flag 改用 data/raws/<persona>/test_*.jsonl"
            "（请配合 WEFLOW_DATA_DIR=data_test 隔离产物）"
        ),
    )
    parser.add_argument("--workers", type=int, default=8, help="L1 并发数（默认 8）")
    parser.add_argument("--skip-vector", action="store_true", help="跳过向量索引构建")
    parser.add_argument(
        "--rebuild-l5-core",
        action="store_true",
        help=(
            "强制重建 L5 长期稳定层（双方画像/互动模式/给 AI 提示）。"
            "默认 core 一旦生成就复用，仅当数据集大变化或想刷新人物画像时使用"
        ),
    )
    parser.add_argument(
        "--from-step",
        choices=[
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
        ],
        default="preprocess",
        help="从哪一步开始（断点续传用）",
    )
    parser.add_argument(
        "--force-shrink",
        action="store_true",
        help=(
            "preprocess 后若 chunks 数量比旧版本骤减（< 50%%），默认会拒绝继续以防"
            "误传 test jsonl 覆盖生产数据；加此 flag 显式确认。"
        ),
    )
    parser.add_argument(
        "--force-rebuild",
        action="store_true",
        help=(
            "跳过 L2/L3/L4 业务级增量缓存，强制重算所有周/月/季。"
            "仍走 LLM prompt-level 缓存，因此结果与未启用业务缓存时逐字节一致。"
        ),
    )
    args = parser.parse_args()

    require_persona(args.persona)
    pdir = persona_dir(args.persona)

    if not args.jsonl:
        try:
            args.jsonl = resolve_persona_inputs(args.persona, allow_test=args.allow_test)
        except RawsInputError as e:
            print(f"错误：{e}")
            sys.exit(1)
        kind = "test" if args.allow_test else "full"
        print(f"[输入] persona={args.persona} kind={kind} → {args.jsonl[0]}")
    else:
        missing = [p for p in args.jsonl if not Path(p).exists()]
        if missing:
            print(f"错误：找不到文件 {', '.join(missing)}")
            sys.exit(1)
        if len(args.jsonl) > 1:
            print(f"[输入] 增量导入 {len(args.jsonl)} 个文件（自动合并去重）：")
            for p in args.jsonl:
                print(f"  · {p}")
        else:
            print(f"[输入] {args.jsonl[0]}")

    print(f"[输入] persona 目录：{pdir}（可用 WEFLOW_DATA_DIR 切换根目录）")

    # 数据骤减预检（仅当 from-step=preprocess 时）
    if args.from_step == "preprocess" and not args.force_shrink:
        _shrink_check(args.persona, args.jsonl)

    observer = _make_cli_observer(args.persona)
    run_pipeline(
        args.persona,
        args.jsonl,
        from_step=args.from_step,  # type: ignore[arg-type]
        workers=args.workers,
        skip_vector=args.skip_vector,
        rebuild_l5_core=args.rebuild_l5_core,
        force_rebuild=args.force_rebuild,
        on_event=observer,
    )


if __name__ == "__main__":
    main()
