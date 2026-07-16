"""五层蒸馏：L1（并发+断点续传）→ L2（周）→ L3（月）→ L4（季度聚合）→ L5（全景档案）。

每一层的中间产物都落到 data/，方便单独重跑或调试。
"""

from __future__ import annotations

import concurrent.futures
import inspect
import json
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .logging_setup import get_logger, log_progress

logger = get_logger("distill")

# (done, total, cache_hit) → None；线程安全要求由调用方保证（外层主线程同步调用）
ProgressCallback = Callable[[int, int, int], None]

from .aggregate_cache import (
    compute_input_key,
    compute_prompt_version,
    compute_result_hash,
    load_cache,
    save_cache,
)
from .client import MODEL_FAST, MODEL_PRO, call_llm, call_llm_json
from .members import load_members
from .paths import (
    chunks_path as _chunks_path,
)
from .paths import (
    l1_path as _l1_path,
)
from .paths import (
    l2_cache_path,
    l3_cache_path,
    l4_cache_path,
    l5_core_path,
    l5_dynamic_path,
)
from .paths import (
    l2_path as _l2_path,
)
from .paths import (
    l3_path as _l3_path,
)
from .paths import (
    l4_path as _l4_path,
)
from .paths import (
    l5_path as _l5_path,
)
from .prompts import (
    L1_SYSTEM,
    L1_USER,
    L2_SYSTEM,
    L2_USER,
    L3_SYSTEM,
    L3_USER,
    L4_SYSTEM,
    L4_USER,
    L5_CORE_USER,
    L5_DYNAMIC_USER,
    L5_SYSTEM,
)
from .storage import atomic_write_json, atomic_write_text, l5_core_is_mock

# ============================================================
# L1：单段会话摘要（并发 + 断点续传）
# ============================================================


def _participants(chunk: dict) -> tuple[str, str]:
    parts = chunk.get("participants") or []
    if len(parts) >= 2:
        return parts[0], parts[1]
    if len(parts) == 1:
        return parts[0], "对方"
    return "我", "对方"


def distill_l1_one(chunk: dict[str, Any], persona: str) -> dict[str, Any]:
    p1, p2 = _participants(chunk)
    user_msg = L1_USER.format(
        start=chunk["start"],
        end=chunk["end"],
        n_msg=chunk["n_msg"],
        participants="、".join(chunk.get("participants", [])),
        text=chunk["text"],
        p1=p1,
        p2=p2,
    )
    result = call_llm_json(
        [
            {"role": "system", "content": L1_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        model=MODEL_FAST,
        temperature=0.3,
        persona=persona,
    )
    return {
        "id": chunk["id"],
        "start": chunk["start"],
        "end": chunk["end"],
        "start_ts": chunk["start_ts"],
        "end_ts": chunk["end_ts"],
        "n_msg": chunk["n_msg"],
        "participants": chunk.get("participants", []),
        **result,
    }


def _load_validated_l1(
    out_path: Path, chunks_by_fp: dict[str, dict]
) -> tuple[set[str], dict[str, dict]]:
    """加载并校验 L1 jsonl，按业务指纹 (start_ts, end_ts, n_msg) 去重。

    剔除以下条目并就地重写：
    - JSON 解析失败的损坏行
    - 指纹不在当前 chunks 里的过期条目（数据集变化、切片策略改了）
    - 同一指纹出现多次时仅保留最后一条（后写覆盖，对齐 DuckDB VSS
      `INSERT OR REPLACE` 语义；历史上因 append 模式 + 中途 ctrl-c 重跑会留下
      同指纹多条记录，下游 L2 by_week 会把同一段对话双计入）

    返回 (valid_fingerprints, fp_to_l1_record) 两份：
      - valid_fingerprints：已蒸馏过的指纹集合
      - fp_to_l1_record：指纹 → 原 L1 记录（用于补回新 chunks 的 id 字段）
    """
    if not out_path.exists():
        return set(), {}

    # dict 自然按 fp 去重：同 fp 多次写入时最后一次的 line 覆盖前面的
    lines_by_fp: dict[str, str] = {}
    fp_to_record: dict[str, dict] = {}
    discarded = 0
    deduped = 0
    discard_examples: list[str] = []
    dedup_examples: list[str] = []

    for line in out_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            discarded += 1
            continue

        fp = f"{r.get('start_ts')}-{r.get('end_ts')}-{r.get('n_msg')}"
        canonical = chunks_by_fp.get(fp)
        if canonical is None:
            discarded += 1
            if len(discard_examples) < 3:
                discard_examples.append(f"{fp} (chunks 中无此指纹，时间={r.get('start')!r})")
            continue

        # 复用：刷新 id 为新 chunks 中的 id（保持 jsonl 内 id 与 chunks.json 同步）
        if r.get("id") != canonical["id"]:
            r["id"] = canonical["id"]
            line = json.dumps(r, ensure_ascii=False)

        if fp in lines_by_fp:
            deduped += 1
            if len(dedup_examples) < 3:
                dedup_examples.append(f"id={canonical['id']} (指纹 {fp})")
        lines_by_fp[fp] = line
        fp_to_record[fp] = r

    if discarded or deduped:
        body = ("\n".join(lines_by_fp.values()) + "\n") if lines_by_fp else ""
        atomic_write_text(out_path, body)
        msgs: list[str] = []
        if discarded:
            msgs.append(
                f"剔除 {discarded} 条过期/损坏条目"
                + (f"（样例：{'; '.join(discard_examples)}）" if discard_examples else "")
            )
        if deduped:
            msgs.append(
                f"按指纹合并 {deduped} 条重复条目（保留最后一条）"
                + (f"（样例：{'; '.join(dedup_examples)}）" if dedup_examples else "")
            )
        logger.info("L1 校验：%s，剩余 %d 条有效", "，".join(msgs), len(lines_by_fp))

    return set(lines_by_fp.keys()), fp_to_record


def distill_l1_all(
    persona: str,
    chunks_path: str | Path | None = None,
    out_path: str | Path | None = None,
    workers: int = 8,
    on_progress: ProgressCallback | None = None,
) -> list[dict]:
    """L1 蒸馏（增量友好）：按 (start_ts, end_ts, n_msg) 指纹复用已蒸馏内容。

    新增 / 切片变化的 chunks 会被处理；重复 / 已蒸馏的 chunks 复用旧结果。

    `on_progress(done, total, cache_hit)`：每次成功落盘 / 命中指纹复用时回调一次。
    `total` 始终为本 persona 的全部 chunks 数；`cache_hit` 含已复用的指纹数。
    回调在主线程的 `as_completed` 循环里同步调用，无需加锁。
    """
    chunks_path = chunks_path or _chunks_path(persona)
    out_path = Path(out_path) if out_path else _l1_path(persona)
    chunks = json.loads(Path(chunks_path).read_text(encoding="utf-8"))
    out_path.parent.mkdir(parents=True, exist_ok=True)

    chunks_by_fp = {f"{c['start_ts']}-{c['end_ts']}-{c['n_msg']}": c for c in chunks}
    done_fps, _ = _load_validated_l1(out_path, chunks_by_fp)

    todo = [c for c in chunks if f"{c['start_ts']}-{c['end_ts']}-{c['n_msg']}" not in done_fps]
    total = len(chunks)
    cache_hit = len(done_fps)
    logger.info("L1 总 %d 段，已完成 %d（指纹复用），本次处理 %d", total, cache_hit, len(todo))
    # 把已复用的指纹一次性算作"已完成"，先发一次进度，方便前端显示初始位置
    if on_progress is not None:
        on_progress(cache_hit, total, cache_hit)

    if not todo:
        return _read_jsonl(out_path)

    done_count = cache_hit
    failed = 0
    with (
        open(out_path, "a", encoding="utf-8") as fout,
        concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex,
    ):
        futures = {ex.submit(distill_l1_one, c, persona): c for c in todo}
        n_todo = len(todo)
        processed = 0
        for f in concurrent.futures.as_completed(futures):
            try:
                fout.write(json.dumps(f.result(), ensure_ascii=False) + "\n")
                fout.flush()
                done_count += 1
            except Exception as e:
                failed += 1
                cid = futures[f]["id"]
                logger.warning("chunk %s 失败: %s", cid, e)
            processed += 1
            log_progress(logger, "L1 蒸馏", processed, n_todo)
            if on_progress is not None:
                on_progress(done_count, total, cache_hit)
    if failed:
        logger.warning("L1 完成，失败 %d 段（重跑会自动补）", failed)
    return _read_jsonl(out_path)


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# ============================================================
# L2：按 ISO 周聚合
# ============================================================


def _iso_week(date_str: str) -> str:
    d = datetime.strptime(date_str.split()[0], "%Y-%m-%d")
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _date_range_of(items: list[dict]) -> str:
    dates = sorted(i["start"].split()[0] for i in items)
    return f"{dates[0]} ~ {dates[-1]}"


def _participants_from(items: list[dict]) -> tuple[str, str]:
    for i in items:
        p = i.get("participants") or []
        if len(p) >= 2:
            return p[0], p[1]
    return "我", "对方"


def _format_l1_for_l2(items: list[dict]) -> str:
    blocks = []
    for it in items:
        events = it.get("events", [])
        quotes = it.get("key_quotes", [])
        signals = it.get("signals", [])
        unresolved = it.get("unresolved", [])
        block = (
            f"[{it['start']} ~ {it['end']}] "
            f"摘要：{it.get('summary', '')}\n"
            f"  话题：{it.get('topics', [])}\n"
            f"  事件：{events}\n"
            f"  情绪：{it.get('emotions', {})}\n"
            f"  金句：{quotes}\n"
            f"  互动：{it.get('interaction', {})}\n"
            f"  信号：{signals}\n"
            f"  未解决：{unresolved}"
        )
        blocks.append(block)
    return "\n\n".join(blocks)


def _l1_fp(item: dict) -> str:
    return f"{item.get('start_ts')}-{item.get('end_ts')}-{item.get('n_msg')}"


def distill_l2(
    persona: str,
    l1_path: str | Path | None = None,
    out_path: str | Path | None = None,
    force_rebuild: bool = False,
    on_progress: ProgressCallback | None = None,
) -> list[dict]:
    """L2 周聚合。

    `on_progress(done, total, cache_hit)`：每周处理完调一次（cache_hit 累积命中数）。
    """
    l1_path = l1_path or _l1_path(persona)
    out_path = out_path or _l2_path(persona)
    l2_cache_p = l2_cache_path(persona)
    l1_items = _read_jsonl(Path(l1_path))
    by_week: dict[str, list[dict]] = defaultdict(list)
    for r in l1_items:
        by_week[_iso_week(r["start"])].append(r)

    p1, p2 = _participants_from(l1_items)

    prompt_version = compute_prompt_version(
        L2_SYSTEM,
        L2_USER,
        inspect.getsource(_format_l1_for_l2),
        p1,
        p2,
    )
    cache = load_cache(l2_cache_p) if not force_rebuild else {}
    if cache.get("prompt_version") != prompt_version:
        if cache.get("prompt_version"):
            logger.info("L2 prompt 版本变化，弃用旧缓存")
        cache = {"prompt_version": prompt_version, "entries": {}}
    old_entries: dict[str, dict] = cache.get("entries", {})

    new_entries: dict[str, dict] = {}
    weeks: list[dict] = []
    n_hit = n_miss = 0
    week_keys = sorted(by_week.keys())
    total = len(week_keys)
    for idx, wk in enumerate(week_keys, 1):
        items = sorted(by_week[wk], key=lambda x: x["start_ts"])
        input_key = compute_input_key([_l1_fp(i) for i in items])
        old = old_entries.get(wk)
        if old and old.get("input_key") == input_key and "result" in old:
            result = old["result"]
            result_hash = old.get("result_hash") or compute_result_hash(result)
            n_hit += 1
        else:
            user_msg = L2_USER.format(
                week=wk,
                date_range=_date_range_of(items),
                n_chunks=len(items),
                summaries=_format_l1_for_l2(items),
                p1=p1,
                p2=p2,
            )
            result = call_llm_json(
                [
                    {"role": "system", "content": L2_SYSTEM},
                    {"role": "user", "content": user_msg},
                ],
                model=MODEL_FAST,
                temperature=0.3,
                persona=persona,
            )
            result_hash = compute_result_hash(result)
            n_miss += 1
        new_entries[wk] = {
            "input_key": input_key,
            "result_hash": result_hash,
            "result": result,
        }
        weeks.append(result)
        log_progress(logger, "L2 周聚合", idx, total)
        if on_progress is not None:
            on_progress(len(weeks), total, n_hit)

    save_cache(l2_cache_p, prompt_version, new_entries)
    atomic_write_json(out_path, weeks)
    logger.info("L2 完成：%d 周（命中 %d / 重算 %d）", len(weeks), n_hit, n_miss)
    return weeks


# ============================================================
# L3：按月聚合
# ============================================================


def _iso_month(week: str) -> str:
    """从 ISO 周（如 2026-W19）推算所在月。取该周一所在的月份。"""
    year, w = week.split("-W")
    d = datetime.fromisocalendar(int(year), int(w), 1)
    return d.strftime("%Y-%m")


def _format_l2_for_l3(weeks: list[dict]) -> str:
    blocks = []
    for w in weeks:
        block = (
            f"=== {w.get('week', '')} ({w.get('date_range', '')}) ===\n"
            f"主题：{w.get('main_topics', [])}\n"
            f"关键事件：{w.get('key_events', [])}\n"
            f"情绪：{w.get('emotion_summary', {})}\n"
            f"亮点：{w.get('highlights', [])}\n"
            f"警示：{w.get('concerns', [])}\n"
            f"延续话题：{w.get('carry_over', [])}\n"
            f"周总结：{w.get('weekly_summary', '')}"
        )
        blocks.append(block)
    return "\n\n".join(blocks)


def _result_hash_lookup(cache: dict, keys: list[str], layer: str) -> dict[str, str]:
    """从 cache 里查每个 period key 的 result_hash；缺失则用 fallback hash。"""
    entries = cache.get("entries", {})
    missing: list[str] = []
    out: dict[str, str] = {}
    for k in keys:
        entry = entries.get(k)
        if entry and entry.get("result_hash"):
            out[k] = entry["result_hash"]
        else:
            missing.append(k)
            out[k] = "MISSING"
    if missing:
        logger.warning(
            "%s 警告：%d 个下层 period 缺 result_hash（%s%s），本次相关上层会全部重算",
            layer,
            len(missing),
            missing[:3],
            "..." if len(missing) > 3 else "",
        )
    return out


def distill_l3(
    persona: str,
    l2_path: str | Path | None = None,
    l1_path: str | Path | None = None,
    out_path: str | Path | None = None,
    force_rebuild: bool = False,
    on_progress: ProgressCallback | None = None,
) -> list[dict]:
    """L3 月聚合。`on_progress(done, total, cache_hit)` 每月调一次。"""
    l2_path = l2_path or _l2_path(persona)
    l1_path = l1_path or _l1_path(persona)
    out_path = out_path or _l3_path(persona)
    l2_cache_p = l2_cache_path(persona)
    l3_cache_p = l3_cache_path(persona)
    weeks = json.loads(Path(l2_path).read_text(encoding="utf-8"))
    by_month: dict[str, list[dict]] = defaultdict(list)
    for w in weeks:
        m = _iso_month(w.get("week", ""))
        by_month[m].append(w)

    p1, p2 = _participants_from(_read_jsonl(Path(l1_path)))

    l2_cache = load_cache(l2_cache_p)
    all_week_keys = [w.get("week", "") for w in weeks if w.get("week")]
    week_hash = _result_hash_lookup(l2_cache, all_week_keys, "L3")

    prompt_version = compute_prompt_version(
        L3_SYSTEM,
        L3_USER,
        inspect.getsource(_format_l2_for_l3),
        p1,
        p2,
    )
    cache = load_cache(l3_cache_p) if not force_rebuild else {}
    if cache.get("prompt_version") != prompt_version:
        if cache.get("prompt_version"):
            logger.info("L3 prompt 版本变化，弃用旧缓存")
        cache = {"prompt_version": prompt_version, "entries": {}}
    old_entries: dict[str, dict] = cache.get("entries", {})

    new_entries: dict[str, dict] = {}
    months: list[dict] = []
    n_hit = n_miss = 0
    month_keys = sorted(by_month.keys())
    total = len(month_keys)
    for idx, mo in enumerate(month_keys, 1):
        ws = by_month[mo]
        sig_items = [
            f"{wk}:{week_hash.get(wk, 'MISSING')}"
            for wk in sorted(w.get("week", "") for w in ws if w.get("week"))
        ]
        input_key = compute_input_key(sig_items)
        old = old_entries.get(mo)
        if old and old.get("input_key") == input_key and "result" in old:
            result = old["result"]
            result_hash = old.get("result_hash") or compute_result_hash(result)
            n_hit += 1
        else:
            user_msg = L3_USER.format(
                month=mo,
                n_weeks=len(ws),
                weeks=_format_l2_for_l3(ws),
                p1=p1,
                p2=p2,
            )
            result = call_llm_json(
                [
                    {"role": "system", "content": L3_SYSTEM},
                    {"role": "user", "content": user_msg},
                ],
                model=MODEL_FAST,
                temperature=0.3,
                persona=persona,
            )
            result_hash = compute_result_hash(result)
            n_miss += 1
        new_entries[mo] = {
            "input_key": input_key,
            "result_hash": result_hash,
            "result": result,
        }
        months.append(result)
        log_progress(logger, "L3 月聚合", idx, total)
        if on_progress is not None:
            on_progress(len(months), total, n_hit)

    save_cache(l3_cache_p, prompt_version, new_entries)
    atomic_write_json(out_path, months)
    logger.info("L3 完成：%d 个月（命中 %d / 重算 %d）", len(months), n_hit, n_miss)
    return months


# ============================================================
# L4：按季度聚合（用于压缩长跨度数据）
# ============================================================


def _quarter_of(month: str) -> str:
    """'2026-05' → '2026-Q2'。"""
    y, m = month.split("-")
    return f"{y}-Q{(int(m) - 1) // 3 + 1}"


def _quarter_date_range(months: list[dict]) -> str:
    keys = sorted(m.get("month", "") for m in months if m.get("month"))
    return f"{keys[0]} ~ {keys[-1]}" if keys else ""


def _format_l3_for_l4(months: list[dict]) -> str:
    """同构于 _format_l2_for_l3，把月度画像渲染成给 L4 的输入文本。"""
    blocks = []
    for m in months:
        block = (
            f"=== {m.get('month', '')} ===\n"
            f"阶段：{m.get('phase', '')}\n"
            f"阶段证据：{m.get('phase_evidence', '')}\n"
            f"主线：{m.get('main_threads', [])}\n"
            f"里程碑：{m.get('key_milestones', [])}\n"
            f"双方画像：{m.get('person_profiles', {})}\n"
            f"互动指标：{m.get('interaction_metrics', {})}\n"
            f"情感曲线：{m.get('emotional_arc', '')}\n"
            f"本月已解决：{m.get('resolved_in_month', [])}\n"
            f"月末未解决：{m.get('unresolved_at_eom', [])}\n"
            f"月度总结：{m.get('month_summary', '')}"
        )
        blocks.append(block)
    return "\n\n".join(blocks)


def distill_l4(
    persona: str,
    l3_path: str | Path | None = None,
    l1_path: str | Path | None = None,
    out_path: str | Path | None = None,
    force_rebuild: bool = False,
    on_progress: ProgressCallback | None = None,
) -> list[dict]:
    """L4 季度聚合。`on_progress(done, total, cache_hit)` 每季调一次。"""
    l3_path = l3_path or _l3_path(persona)
    l1_path = l1_path or _l1_path(persona)
    out_path = out_path or _l4_path(persona)
    l3_cache_p = l3_cache_path(persona)
    l4_cache_p = l4_cache_path(persona)
    months = json.loads(Path(l3_path).read_text(encoding="utf-8"))
    by_quarter: dict[str, list[dict]] = defaultdict(list)
    for m in months:
        key = m.get("month")
        if not key:
            continue
        by_quarter[_quarter_of(key)].append(m)

    p1, p2 = _participants_from(_read_jsonl(Path(l1_path)))

    l3_cache = load_cache(l3_cache_p)
    all_month_keys = [m.get("month", "") for m in months if m.get("month")]
    month_hash = _result_hash_lookup(l3_cache, all_month_keys, "L4")

    prompt_version = compute_prompt_version(
        L4_SYSTEM,
        L4_USER,
        inspect.getsource(_format_l3_for_l4),
        p1,
        p2,
    )
    cache = load_cache(l4_cache_p) if not force_rebuild else {}
    if cache.get("prompt_version") != prompt_version:
        if cache.get("prompt_version"):
            logger.info("L4 prompt 版本变化，弃用旧缓存")
        cache = {"prompt_version": prompt_version, "entries": {}}
    old_entries: dict[str, dict] = cache.get("entries", {})

    new_entries: dict[str, dict] = {}
    quarters: list[dict] = []
    n_hit = n_miss = 0
    quarter_keys = sorted(by_quarter.keys())
    total = len(quarter_keys)
    for idx, q in enumerate(quarter_keys, 1):
        ms = sorted(by_quarter[q], key=lambda x: x.get("month", ""))
        sig_items = [
            f"{mo}:{month_hash.get(mo, 'MISSING')}"
            for mo in sorted(m.get("month", "") for m in ms if m.get("month"))
        ]
        input_key = compute_input_key(sig_items)
        old = old_entries.get(q)
        if old and old.get("input_key") == input_key and "result" in old:
            result = old["result"]
            result_hash = old.get("result_hash") or compute_result_hash(result)
            n_hit += 1
        else:
            user_msg = L4_USER.format(
                quarter=q,
                date_range=_quarter_date_range(ms),
                n_months=len(ms),
                months=_format_l3_for_l4(ms),
                p1=p1,
                p2=p2,
            )
            result = call_llm_json(
                [
                    {"role": "system", "content": L4_SYSTEM},
                    {"role": "user", "content": user_msg},
                ],
                model=MODEL_FAST,
                temperature=0.3,
                persona=persona,
            )
            result_hash = compute_result_hash(result)
            n_miss += 1
        new_entries[q] = {
            "input_key": input_key,
            "result_hash": result_hash,
            "result": result,
        }
        quarters.append(result)
        log_progress(logger, "L4 季度聚合", idx, total)
        if on_progress is not None:
            on_progress(len(quarters), total, n_hit)

    save_cache(l4_cache_p, prompt_version, new_entries)
    atomic_write_json(out_path, quarters)
    logger.info("L4 完成：%d 个季度（命中 %d / 重算 %d）", len(quarters), n_hit, n_miss)
    return quarters


# ============================================================
# L5：终极全景档案（v4-pro + thinking）
# ============================================================


def _format_l3_for_l5(months: list[dict]) -> str:
    return "\n\n".join(_format_one_month(m) for m in months)


def _format_l4_for_l5(quarters: list[dict]) -> str:
    return "\n\n".join(_format_one_quarter(q) for q in quarters)


def _format_one_quarter(q: dict) -> str:
    return (
        f"=========== {q.get('quarter', '')} ({q.get('date_range', '')}) [季度概览] ===========\n"
        f"阶段：{q.get('phase', '')}\n"
        f"阶段切换：{q.get('phase_shift', '')}\n"
        f"主线弧：{q.get('main_arc', '')}\n"
        f"里程碑：{q.get('key_milestones', [])}\n"
        f"双方演进：{q.get('person_evolutions', {})}\n"
        f"互动总结：{q.get('interaction_summary', {})}\n"
        f"情感弧：{q.get('emotional_trajectory', '')}\n"
        f"金句：{q.get('key_quotes', [])}\n"
        f"本季已解决：{q.get('resolved_in_quarter', [])}\n"
        f"季末未解决：{q.get('unresolved_at_eoq', [])}\n"
        f"季度总结：{q.get('quarter_summary', '')}"
    )


def _format_one_month(m: dict) -> str:
    return (
        f"=========== {m.get('month', '')} [月度细节] ===========\n"
        f"阶段判断：{m.get('phase', '')}\n"
        f"判断依据：{m.get('phase_evidence', '')}\n"
        f"主线：{m.get('main_threads', [])}\n"
        f"里程碑：{m.get('key_milestones', [])}\n"
        f"双方画像：{m.get('person_profiles', {})}\n"
        f"互动指标：{m.get('interaction_metrics', {})}\n"
        f"情感曲线：{m.get('emotional_arc', '')}\n"
        f"本月已解决：{m.get('resolved_in_month', [])}\n"
        f"月末未解决：{m.get('unresolved_at_eom', [])}\n"
        f"月度总结：{m.get('month_summary', '')}"
    )


def _format_one_week(w: dict) -> str:
    return (
        f"=========== {w.get('week', '')} ({w.get('date_range', '')}) [周度高分辨率] ===========\n"
        f"主线话题：{w.get('main_topics', [])}\n"
        f"关键事件：{w.get('key_events', [])}\n"
        f"情绪：{w.get('emotion_summary', {})}\n"
        f"亮点（含原话）：{w.get('highlights', [])}\n"
        f"警示：{w.get('concerns', [])}\n"
        f"延续话题：{w.get('carry_over', [])}\n"
        f"周总结：{w.get('weekly_summary', '')}"
    )


def _iso_week_to_month(week: str) -> str:
    """'2026-W19' → '2026-05'（取该周一所在月份）。

    无效输入返回空字符串，由调用方按字典序处理（空串小于任何有效月份字符串）。
    """
    if not week or "-W" not in week:
        return ""
    try:
        y, w = week.split("-W")
        d = datetime.fromisocalendar(int(y), int(w), 1)
        return d.strftime("%Y-%m")
    except (ValueError, TypeError):
        return ""


# ============================================================
# 动态混合粒度选择器
# ============================================================


def estimate_tokens(text: str) -> int:
    """中文偏保守的 token 估算：char × 0.75。"""
    return int(len(text) * 0.75)


def _format_far_then_recent(far_quarters: list[dict], recent_months: list[dict]) -> str:
    """先按时间序拼接远期季度，再追加近期月度。"""
    parts: list[str] = []
    for q in sorted(far_quarters, key=lambda x: x.get("quarter", "")):
        parts.append(_format_one_quarter(q))
    for m in sorted(recent_months, key=lambda x: x.get("month", "")):
        parts.append(_format_one_month(m))
    return "\n\n".join(parts)


def _select_l5_input_dynamic(
    months: list[dict],
    quarters: list[dict],
    max_tokens: int = 90_000,
    min_recent_months: int = 3,
    prompt_overhead_tokens: int = 4_000,
) -> tuple[list[dict], list[dict], int, str]:
    """从最近月份倒序累加，选最大可行的近期月数 N，使
    sum(近 N 月 L3) + sum(未被 N 月覆盖的远期季度 L4) + 预留 prompt 开销 <= max_tokens。

    返回 (recent_months, far_quarters, total_tokens, summary_text)。
    """
    if not months:
        return [], list(quarters), prompt_overhead_tokens, "无月度数据"

    months_sorted = sorted([m for m in months if m.get("month")], key=lambda x: x["month"])
    quarters_sorted = sorted([q for q in quarters if q.get("quarter")], key=lambda x: x["quarter"])

    budget = max_tokens - prompt_overhead_tokens

    best_n = 0
    best_recent_tokens = 0
    best_far_quarters: list[dict] = list(quarters_sorted)
    best_far_tokens = sum(estimate_tokens(_format_one_quarter(q)) for q in quarters_sorted)

    if best_far_tokens > budget:
        # 极端：连季度全集都装不下；只能截取近期季度（不太可能发生，因为 L4 ~70K）
        kept: list[dict] = []
        running = 0
        for q in reversed(quarters_sorted):
            t = estimate_tokens(_format_one_quarter(q))
            if running + t > budget:
                break
            kept.append(q)
            running += t
        kept.reverse()
        return (
            [],
            kept,
            running + prompt_overhead_tokens,
            (f"季度全量超预算，仅保留最近 {len(kept)} 个季度"),
        )

    # 倒序枚举：把近期 N 个月从季度集合里"挖出来"，贪心扩大 N
    recent_running_tokens = 0
    for n in range(1, len(months_sorted) + 1):
        m = months_sorted[-n]
        recent_running_tokens += estimate_tokens(_format_one_month(m))
        cutoff_quarter = _quarter_of(m["month"])
        far_q = [q for q in quarters_sorted if q.get("quarter", "") < cutoff_quarter]
        far_t = sum(estimate_tokens(_format_one_quarter(q)) for q in far_q)
        if recent_running_tokens + far_t > budget:
            # 当前 N 已超，回退到 N-1（如果 N-1 满足 min）
            if n - 1 >= min_recent_months:
                best_n = n - 1
            else:
                # 强行保留 min_recent_months（即使略超）以保证近期细节
                best_n = min_recent_months
                # 重新算 recent/far
                recent_running_tokens = sum(
                    estimate_tokens(_format_one_month(mm)) for mm in months_sorted[-best_n:]
                )
                cutoff_q = _quarter_of(months_sorted[-best_n]["month"])
                far_q = [q for q in quarters_sorted if q.get("quarter", "") < cutoff_q]
                far_t = sum(estimate_tokens(_format_one_quarter(q)) for q in far_q)
            break
        best_n = n
        best_recent_tokens = recent_running_tokens
        best_far_quarters = far_q
        best_far_tokens = far_t
    else:
        # 全部月份都吃下了：no far quarter
        best_recent_tokens = recent_running_tokens
        best_far_quarters = []
        best_far_tokens = 0

    if best_n == 0:
        # 一个月都装不下，强行保留 min_recent_months
        best_n = min(min_recent_months, len(months_sorted))
        best_recent_tokens = sum(
            estimate_tokens(_format_one_month(m)) for m in months_sorted[-best_n:]
        )
        cutoff_q = _quarter_of(months_sorted[-best_n]["month"])
        best_far_quarters = [q for q in quarters_sorted if q.get("quarter", "") < cutoff_q]
        best_far_tokens = sum(estimate_tokens(_format_one_quarter(q)) for q in best_far_quarters)

    recent_months = months_sorted[-best_n:] if best_n > 0 else []
    total = best_recent_tokens + best_far_tokens + prompt_overhead_tokens

    if recent_months:
        recent_range = f"{recent_months[0]['month']} ~ {recent_months[-1]['month']}"
    else:
        recent_range = "无"
    if best_far_quarters:
        far_range = (
            f"{best_far_quarters[0].get('quarter')} ~ {best_far_quarters[-1].get('quarter')}"
        )
    else:
        far_range = "无"
    summary = (
        f"远期季度 {len(best_far_quarters)} 个 ({far_range}, ~{best_far_tokens} tokens) "
        f"+ 近期月度 {len(recent_months)} 个 ({recent_range}, ~{best_recent_tokens} tokens) "
        f"+ prompt 开销 ~{prompt_overhead_tokens} tokens "
        f"= 合计 ~{total} tokens / 上限 {max_tokens}"
    )
    return recent_months, best_far_quarters, total, summary


# ============================================================
# 三层混合粒度选择器（季度 + 月度 + 周度）
# ============================================================


def _format_far_mid_recent(
    far_quarters: list[dict],
    mid_months: list[dict],
    recent_weeks: list[dict],
) -> str:
    """按时间序拼接：远期季度 → 中期月度 → 近期周度。"""
    parts: list[str] = []
    for q in sorted(far_quarters, key=lambda x: x.get("quarter", "")):
        parts.append(_format_one_quarter(q))
    for m in sorted(mid_months, key=lambda x: x.get("month", "")):
        parts.append(_format_one_month(m))
    for w in sorted(recent_weeks, key=lambda x: x.get("week", "")):
        parts.append(_format_one_week(w))
    return "\n\n".join(parts)


def _select_l5_input_3tier(
    weeks: list[dict],
    months: list[dict],
    quarters: list[dict],
    max_tokens: int = 90_000,
    min_recent_weeks: int = 4,
    min_recent_months: int = 3,
    prompt_overhead_tokens: int = 4_000,
) -> tuple[list[dict], list[dict], list[dict], int, str]:
    """三层贪心选择：远期季度 + 中期月度 + 近期周度，三层时间不重叠。

    流程：
    1) 起始：所有季度入"远期"，月度/周度均为空
    2) 阶段 A：从最近月度倒序"提升"为月度细节，对应季度从远期剔除
    3) 阶段 B：从最近周度倒序"提升"为周度细节，对应月份从中期剔除
    4) 任一阶段超预算即停止扩张，min_recent_weeks/months 兜底保证至少有近期细节

    返回 (recent_weeks, mid_months, far_quarters, total_tokens, summary_text)。
    """
    weeks_sorted = sorted([w for w in weeks if w.get("week")], key=lambda x: x["week"])
    months_sorted = sorted([m for m in months if m.get("month")], key=lambda x: x["month"])
    quarters_sorted = sorted([q for q in quarters if q.get("quarter")], key=lambda x: x["quarter"])

    budget = max_tokens - prompt_overhead_tokens

    # 工具：算各层 tokens
    def cost_q(qs: list[dict]) -> int:
        return sum(estimate_tokens(_format_one_quarter(q)) for q in qs)

    def cost_m(ms: list[dict]) -> int:
        return sum(estimate_tokens(_format_one_month(m)) for m in ms)

    def cost_w(ws: list[dict]) -> int:
        return sum(estimate_tokens(_format_one_week(w)) for w in ws)

    # 初始：所有时间走季度
    far = list(quarters_sorted)
    mid: list[dict] = []
    recent: list[dict] = []

    if cost_q(far) > budget:
        # 极端：连季度全集都装不下，只保留近期季度
        kept: list[dict] = []
        running = 0
        for q in reversed(far):
            t = estimate_tokens(_format_one_quarter(q))
            if running + t > budget:
                break
            kept.append(q)
            running += t
        kept.reverse()
        return (
            [],
            [],
            kept,
            running + prompt_overhead_tokens,
            (f"季度全量超预算，仅保留最近 {len(kept)} 个季度"),
        )

    # 阶段 A：从最新月度倒序扩张为月度细节
    if months_sorted:
        for n in range(1, len(months_sorted) + 1):
            cand_mid = months_sorted[-n:]
            cutoff_q = _quarter_of(cand_mid[0]["month"])
            cand_far = [q for q in quarters_sorted if q.get("quarter", "") < cutoff_q]
            total = cost_m(cand_mid) + cost_q(cand_far)
            if total > budget:
                break
            mid, far = cand_mid, cand_far

        # min_recent_months 兜底（仅当当前 mid 不达标且数据存在）
        if len(mid) < min_recent_months and len(months_sorted) >= min_recent_months:
            cand_mid = months_sorted[-min_recent_months:]
            cutoff_q = _quarter_of(cand_mid[0]["month"])
            cand_far = [q for q in quarters_sorted if q.get("quarter", "") < cutoff_q]
            mid, far = cand_mid, cand_far  # 即使略超预算

    # 阶段 B：从最新周度倒序扩张为周度细节
    if weeks_sorted:
        for n in range(1, len(weeks_sorted) + 1):
            cand_recent = weeks_sorted[-n:]
            cutoff_m = _iso_week_to_month(cand_recent[0]["week"])
            cand_mid_after = [m for m in mid if m.get("month", "") < cutoff_m]
            total = cost_w(cand_recent) + cost_m(cand_mid_after) + cost_q(far)
            if total > budget:
                break
            recent, mid = cand_recent, cand_mid_after

        # min_recent_weeks 兜底
        if len(recent) < min_recent_weeks and len(weeks_sorted) >= min_recent_weeks:
            cand_recent = weeks_sorted[-min_recent_weeks:]
            cutoff_m = _iso_week_to_month(cand_recent[0]["week"])
            cand_mid_after = [m for m in mid if m.get("month", "") < cutoff_m]
            recent, mid = cand_recent, cand_mid_after

    # 计算最终 tokens
    far_t, mid_t, recent_t = cost_q(far), cost_m(mid), cost_w(recent)
    total_tokens = far_t + mid_t + recent_t + prompt_overhead_tokens

    far_range = f"{far[0].get('quarter')} ~ {far[-1].get('quarter')}" if far else "无"
    mid_range = f"{mid[0].get('month')} ~ {mid[-1].get('month')}" if mid else "无"
    recent_range = f"{recent[0].get('week')} ~ {recent[-1].get('week')}" if recent else "无"

    summary = (
        f"远期季度 {len(far)} 个 ({far_range}, ~{far_t} tokens) "
        f"+ 中期月度 {len(mid)} 个 ({mid_range}, ~{mid_t} tokens) "
        f"+ 近期周度 {len(recent)} 个 ({recent_range}, ~{recent_t} tokens) "
        f"+ prompt 开销 ~{prompt_overhead_tokens} tokens "
        f"= 合计 ~{total_tokens} tokens / 上限 {max_tokens}"
    )
    return recent, mid, far, total_tokens, summary


def _resolve_l5_input(
    l2_path: str | Path,
    l4_path: str | Path,
    l3_path: str | Path,
    max_input_tokens: int,
) -> tuple[str, str, str, str, str, int]:
    """选择 L5 的输入：根据 L2/L3/L4 数据可用性走三/二/单层模式。

    返回 (formatted, n_units_label, coverage_note, first_key, last_key, total_tokens)。
    """
    weeks: list[dict] = []
    months: list[dict] = []
    quarters: list[dict] = []
    if Path(l2_path).exists():
        weeks = json.loads(Path(l2_path).read_text(encoding="utf-8"))
    if Path(l3_path).exists():
        months = json.loads(Path(l3_path).read_text(encoding="utf-8"))
    if Path(l4_path).exists():
        quarters = json.loads(Path(l4_path).read_text(encoding="utf-8"))

    if weeks and months and quarters:
        recent_w, mid_m, far_q, total_tokens, coverage = _select_l5_input_3tier(
            weeks, months, quarters, max_tokens=max_input_tokens
        )
        formatted = _format_far_mid_recent(far_q, mid_m, recent_w)
        n_units_label = (
            f"{len(far_q)} 个远期季度 + {len(mid_m)} 个中期月度 + {len(recent_w)} 个近期周度"
        )
        coverage_note = (
            f"本档案采用三层混合粒度：{coverage}。\n"
            "粒度使用指引：\n"
            "- 近期周度（最高分辨率） → 用于【近期信号】【未解决议题】，引用具体周内事件与原话；\n"
            "- 中期月度 → 用于近 1 年趋势判断、典型事件回顾；\n"
            "- 远期季度 → 用于【关系阶段划分】【情感轨迹】等长程章节、整体演进。\n"
            "三层时间不重叠，越近越细。"
        )
        first_key = (
            far_q[0].get("quarter")
            if far_q
            else (mid_m[0].get("month") if mid_m else (recent_w[0].get("week") if recent_w else ""))
        )
        last_key = (
            recent_w[-1].get("week")
            if recent_w
            else (mid_m[-1].get("month") if mid_m else (far_q[-1].get("quarter") if far_q else ""))
        )
    elif months and quarters:
        recent, far, total_tokens, coverage = _select_l5_input_dynamic(
            months, quarters, max_tokens=max_input_tokens
        )
        formatted = _format_far_then_recent(far, recent)
        n_units_label = f"{len(far)} 个远期季度 + {len(recent)} 个近期月度"
        coverage_note = (
            f"本档案采用混合粒度：{coverage}。"
            f"在【近期信号】和【未解决议题】两章请重点引用近期月度细节，"
            f"在【关系阶段划分】【情感轨迹】等长程章节请兼顾远期季度趋势。"
        )
        first_key = far[0].get("quarter") if far else (recent[0].get("month") if recent else "")
        last_key = recent[-1].get("month") if recent else (far[-1].get("quarter") if far else "")
    elif quarters:
        formatted = _format_l4_for_l5(quarters)
        n_units_label = f"{len(quarters)} 个季度"
        coverage_note = "本档案为纯季度粒度（无月度数据）。"
        keys = [q.get("quarter", "") for q in quarters if q.get("quarter")]
        first_key, last_key = (keys[0], keys[-1]) if keys else ("", "")
        total_tokens = estimate_tokens(formatted)
    elif months:
        formatted = _format_l3_for_l5(months)
        n_units_label = f"{len(months)} 个月份"
        coverage_note = "本档案为纯月度粒度。"
        keys = [m.get("month", "") for m in months if m.get("month")]
        first_key, last_key = (keys[0], keys[-1]) if keys else ("", "")
        total_tokens = estimate_tokens(formatted)
    else:
        raise ValueError("L2 / L3 / L4 都为空，无法生成 L5")

    return formatted, n_units_label, coverage_note, first_key, last_key, total_tokens


def distill_l5(
    persona: str,
    l2_path: str | Path | None = None,
    l4_path: str | Path | None = None,
    l3_path: str | Path | None = None,
    out_path: str | Path | None = None,
    max_input_tokens: int = 90_000,
    rebuild_core: bool = False,
) -> str:
    """生成 L5 全景档案 · 双层增量模式。

    - **Core 层**（章节 1+2+5+9：基本信息/双方画像/互动模式/给 AI 提示）
      → 长期稳定，首次生成后复用；只有 rebuild_core=True 或 core 文件不存在时重生成
    - **Dynamic 层**（章节 3+4+6+7+8：时间线/阶段/情感/未解决/近期信号）
      → 每次都重生成，把 core 作为一致性上下文注入

    输入选择沿用现有 3-tier / 2-tier / 单层逻辑（_resolve_l5_input）。

    Args:
        rebuild_core: 强制重建 core 文件（双方画像/互动模式等）
    """
    l2_path = l2_path or _l2_path(persona)
    l4_path = l4_path or _l4_path(persona)
    l3_path = l3_path or _l3_path(persona)
    out_path = out_path or _l5_path(persona)
    core_path = l5_core_path(persona)
    dynamic_path = l5_dynamic_path(persona)

    # 自检：l5_core.md 是 mock 时强制重建（避免 chat 拿着假 core 跑）
    if not rebuild_core and l5_core_is_mock(persona):
        logger.warning("L5 自检：%s 是 mock 内容，自动切到 rebuild_core=True", core_path)
        rebuild_core = True

    formatted, n_units_label, coverage_note, first_key, last_key, total_tokens = _resolve_l5_input(
        l2_path, l4_path, l3_path, max_input_tokens
    )

    p1, p2 = load_members(persona)
    system_prompt = L5_SYSTEM.format(p1=p1.name, p2=p2.name)

    common_kw = dict(
        start=first_key,
        end=last_key,
        n_units=n_units_label,
        unit_label="时间段画像",
        coverage_note=coverage_note,
        monthly=formatted,
        p1=p1.name,
        p2=p2.name,
    )

    logger.info(
        "L5 双层增量模式（v4-pro + thinking），p1=%s / p2=%s\n"
        "      输入：%s，约 %d 字符 / ~%d tokens\n"
        "      覆盖：%s...",
        p1.name,
        p2.name,
        n_units_label,
        len(formatted),
        total_tokens,
        coverage_note[:120],
    )

    # === Core 层：复用或重生成 ===
    if core_path.exists() and not rebuild_core:
        core_content = core_path.read_text(encoding="utf-8")
        logger.info("L5-core 复用现有 core 档案（%d 字符），跳过 v4-pro 调用 ✓", len(core_content))
    else:
        action = "重建" if rebuild_core else "首次生成"
        logger.info("L5-core %s长期稳定层（章节 1+2+5+9）...", action)
        core_content = call_llm(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": L5_CORE_USER.format(**common_kw)},
            ],
            model=MODEL_PRO,
            temperature=0.5,
            thinking=True,
            reasoning_effort="high",
            persona=persona,
        )
        atomic_write_text(core_path, core_content)
        logger.info("L5-core 完成：%s（%d 字符）", core_path, len(core_content))

    # === Dynamic 层：每次都重生成（走 LLM 缓存当输入未变时仍秒过）===
    logger.info("L5-dynamic 生成动态更新层（章节 3+4+6+7+8）...")
    dynamic_content = call_llm(
        [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": L5_DYNAMIC_USER.format(core_content=core_content, **common_kw),
            },
        ],
        model=MODEL_PRO,
        temperature=0.5,
        thinking=True,
        reasoning_effort="high",
        persona=persona,
    )
    atomic_write_text(dynamic_path, dynamic_content)
    logger.info("L5-dynamic 完成：%s（%d 字符）", dynamic_path, len(dynamic_content))

    # === 拼接输出 data/l5.md ===
    content = core_content.rstrip() + "\n\n---\n\n" + dynamic_content.lstrip()
    atomic_write_text(out_path, content)
    logger.info("L5 完成：%s（%d 字符）", out_path, len(content))
    return content


# ============================================================
# 入口
# ============================================================


if __name__ == "__main__":
    import sys

    from .paths import default_persona

    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    persona = sys.argv[2] if len(sys.argv) > 2 else default_persona()
    if step in ("l1", "all"):
        distill_l1_all(persona)
    if step in ("l2", "all"):
        distill_l2(persona)
    if step in ("l3", "all"):
        distill_l3(persona)
    if step in ("l4", "all"):
        distill_l4(persona)
    if step in ("l5", "all"):
        distill_l5(persona)
