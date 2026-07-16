"""离线评估脚本：跑 evals/golden.jsonl 全题，输出准确率 / 工具召回率 / 幻觉率。

用法：
    python scripts/eval.py                    # 跑全量，输出到 evals/runs/<ts>.json
    python scripts/eval.py --baseline         # 覆写 evals/baseline.json
    python scripts/eval.py --category fact    # 仅跑指定 category
    python scripts/eval.py --id fact-001      # 仅跑指定题号
    python scripts/eval.py --limit 5          # 仅取前 N 题
    python scripts/eval.py --workers 4        # 并发跑题数（默认 4）

实现要点：
- 复用 analyzer.agent.stream_chat：每题构造 user message 后跑完事件流，
  text_delta → answer / tool_call → tools_used / done|error|max_rounds 退出。
- LLM-as-judge：用 deepseek-v4-pro thinking=False，强制 JSON 输出，
  按 facts_covered / forbidden_hit 判定 is_correct，命中缓存第二次跑零成本。
- 不评估 latency / cost；只输出正确率相关的三项指标。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analyzer.agent import build_system_prompt, stream_chat
from analyzer.client import MODEL_PRO, call_llm_json
from analyzer.paths import default_persona
from analyzer.prompt_loader import current_version as _current_prompt_version

_GOLDEN_PUBLIC = ROOT / "evals" / "golden.jsonl"
_GOLDEN_PRIVATE = ROOT / "evals" / "golden.private.jsonl"
_BASELINE_PUBLIC = ROOT / "evals" / "baseline.json"
_BASELINE_PRIVATE = ROOT / "evals" / "baseline.private.json"

# golden / baseline 联动选择：
# - .private 是含真名的本地真实题/baseline，由 .gitignore 屏蔽
# - 公开版是脱敏 minimal viable，给 CI / 外部贡献者用
# - 一旦 GOLDEN_PATH 选了 .private，BASELINE_PATH 必须也指 .private，
#   防止 --baseline 把含真名的 run 结果写到公开 baseline.json 泄露
_USE_PRIVATE = _GOLDEN_PRIVATE.exists()
GOLDEN_PATH = _GOLDEN_PRIVATE if _USE_PRIVATE else _GOLDEN_PUBLIC
BASELINE_PATH = _BASELINE_PRIVATE if _USE_PRIVATE else _BASELINE_PUBLIC
RUNS_DIR = ROOT / "evals" / "runs"

CN_TZ = timezone(timedelta(hours=8))


# ============================================================
# 跑题
# ============================================================


def run_one_question(item: dict, persona: str) -> dict:
    """跑单道题，返回 {answer, tools_used, elapsed_ms, error?}"""
    t0 = time.time()
    system_prompt = build_system_prompt(persona=persona)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": item["question"]},
    ]

    answer_buf: list[str] = []
    tools_used: list[str] = []
    error: str | None = None
    finished = False

    try:
        for ev in stream_chat(messages, persona=persona):
            t = ev.get("type")
            if t == "text_delta":
                answer_buf.append(ev.get("text", ""))
            elif t == "tool_call":
                tools_used.append(ev.get("name", ""))
            elif t == "done":
                finished = True
                break
            elif t == "max_rounds_exceeded":
                finished = True
                error = "max_rounds_exceeded"
                break
            elif t == "error":
                finished = True
                error = ev.get("message", "unknown error")
                # agent.py 那一头已经 stderr 过具体异常类型，这里再贴上 qid 方便定位
                print(
                    f"  ! {item['id']} stream_chat 错误事件：{error}",
                    file=sys.stderr,
                    flush=True,
                )
                break
    except Exception as e:
        err_type = type(e).__name__
        error = f"stream_chat 异常：{err_type}: {e}"
        print(
            f"  ! {item['id']} stream_chat 抛错（未被 agent 捕获）→ {err_type}: {str(e)[:300]}",
            file=sys.stderr,
            flush=True,
        )

    return {
        "answer": "".join(answer_buf).strip(),
        "tools_used": tools_used,
        "elapsed_ms": int((time.time() - t0) * 1000),
        "error": error,
        "finished": finished,
    }


# ============================================================
# Judge
# ============================================================


JUDGE_SYSTEM = (
    "你是评分员。你将根据给定的【参考事实 expected_facts】、【禁止论断 forbidden_claims】"
    "评估【AI 回答】是否正确。\n"
    "判定原则：\n"
    "1. 语义判断，不要求逐字匹配。同义改写算覆盖（如『1 万』≈『一万』≈『10000』）。\n"
    "2. 数字、日期、专有名词必须语义一致；模糊或错误为未覆盖。\n"
    "3. forbidden_hit：当 AI 回答出现禁止论断（语义上肯定该错误事实）时为 true；"
    "如果只是中性提及或反驳，则 false。\n"
    "4. is_correct = (facts_missed 为空) AND (forbidden_hit 为 false)。\n"
    "严格按如下 JSON schema 返回，不要任何解释性前缀。"
)


JUDGE_USER_TEMPLATE = """【问题】
{question}

【参考事实 expected_facts】（任一未覆盖即视为答错）
{expected_facts}

【禁止论断 forbidden_claims】（任一被肯定即算幻觉）
{forbidden_claims}

【AI 回答】
{answer}

请返回 JSON：
{{
  "facts_covered": ["实际被回答覆盖的 expected_facts 子集（用原字符串）"],
  "facts_missed":  ["未被覆盖的 expected_facts 子集（用原字符串）"],
  "forbidden_hit": true 或 false,
  "forbidden_examples": ["回答中触发禁止论断的具体片段（如果有）"],
  "is_correct": true 或 false,
  "explanation": "30 字以内说明判定依据"
}}"""


def judge_one(
    item: dict,
    answer: str,
    persona: str,
    prompt_version: str | None = None,
) -> dict:
    """LLM-as-judge：返回评分 dict。

    `prompt_version` 仅作为 `data/llm_calls.sqlite` 的元数据写入，不切换 prompt 内容。
    真正切版本请用 env `WEFLOW_PROMPT_VERSION` 重跑 distill。
    """
    if not answer:
        return {
            "facts_covered": [],
            "facts_missed": item.get("expected_facts", []),
            "forbidden_hit": False,
            "forbidden_examples": [],
            "is_correct": False,
            "explanation": "AI 未输出任何回答",
        }

    user_msg = JUDGE_USER_TEMPLATE.format(
        question=item["question"],
        expected_facts=json.dumps(item.get("expected_facts", []), ensure_ascii=False),
        forbidden_claims=json.dumps(item.get("forbidden_claims", []), ensure_ascii=False),
        answer=answer,
    )
    messages = [
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": user_msg},
    ]
    try:
        result = call_llm_json(
            messages,
            persona=persona,
            model=MODEL_PRO,
            temperature=0.0,
            thinking=False,
            use_cache=True,
            prompt_version=prompt_version,
        )
    except Exception as e:
        # judge LLM 抛错时把异常类型 + 简短 message 打到 stderr，方便定位
        # （RetryError / 网络错 / context 超长 等）；不区分对待，仍按答错算 X
        err_type = type(e).__name__
        err_msg = str(e)[:200]
        print(
            f"  ! {item['id']} judge LLM 调用失败 → {err_type}: {err_msg}",
            file=sys.stderr,
            flush=True,
        )
        return {
            "facts_covered": [],
            "facts_missed": item.get("expected_facts", []),
            "forbidden_hit": False,
            "forbidden_examples": [],
            "is_correct": False,
            "explanation": f"judge LLM 调用失败：{err_type}: {err_msg}",
        }

    return {
        "facts_covered": list(result.get("facts_covered") or []),
        "facts_missed": list(result.get("facts_missed") or []),
        "forbidden_hit": bool(result.get("forbidden_hit")),
        "forbidden_examples": list(result.get("forbidden_examples") or []),
        "is_correct": bool(result.get("is_correct")),
        "explanation": str(result.get("explanation") or "").strip(),
    }


# ============================================================
# 单题流水线
# ============================================================


def evaluate_one(
    item: dict,
    persona: str,
    prior: dict | None = None,
    prompt_version: str | None = None,
) -> dict:
    """跑一道题。若提供 prior（已有 answer/tools_used/elapsed_ms），跳过 stream_chat，只重 judge。"""
    if prior is not None:
        run = {
            "answer": prior.get("answer", ""),
            "tools_used": list(prior.get("tools_used") or []),
            "elapsed_ms": prior.get("elapsed_ms", 0),
            "error": prior.get("error"),
            "finished": True,
        }
    else:
        run = run_one_question(item, persona)
    judge = judge_one(item, run["answer"], persona, prompt_version=prompt_version)

    expected_tools = list(item.get("expected_tools") or [])
    tools_used = run["tools_used"]
    tool_recall_applicable = len(expected_tools) > 0
    tool_recall_hit = (
        set(expected_tools).issubset(set(tools_used)) if tool_recall_applicable else None
    )

    return {
        "id": item["id"],
        "category": item["category"],
        "question": item["question"],
        "expected_facts": item.get("expected_facts", []),
        "expected_tools": expected_tools,
        "forbidden_claims": item.get("forbidden_claims", []),
        "answer": run["answer"],
        "tools_used": tools_used,
        "elapsed_ms": run["elapsed_ms"],
        "error": run["error"],
        "judge": judge,
        "tool_recall_applicable": tool_recall_applicable,
        "tool_recall_hit": tool_recall_hit,
    }


# ============================================================
# 汇总
# ============================================================


def aggregate(items: list[dict]) -> dict:
    n = len(items)
    correct = sum(1 for it in items if it["judge"]["is_correct"])
    hallucinated = sum(1 for it in items if it["judge"]["forbidden_hit"])

    tool_eligible = [it for it in items if it["tool_recall_applicable"]]
    tool_hit = sum(1 for it in tool_eligible if it["tool_recall_hit"])

    # P1-4：复合题 = expected_tools 长度 ≥ 2 的子集，单独统计准确率
    composite_items = [it for it in items if len(it.get("expected_tools") or []) >= 2]
    composite_correct = sum(1 for it in composite_items if it["judge"]["is_correct"])

    by_cat: dict[str, dict[str, Any]] = {}
    for cat in sorted({it["category"] for it in items}):
        cat_items = [it for it in items if it["category"] == cat]
        cat_tool_eligible = [it for it in cat_items if it["tool_recall_applicable"]]
        by_cat[cat] = {
            "n": len(cat_items),
            "correct": sum(1 for it in cat_items if it["judge"]["is_correct"]),
            "hallucinated": sum(1 for it in cat_items if it["judge"]["forbidden_hit"]),
            "tool_eligible": len(cat_tool_eligible),
            "tool_hit": sum(1 for it in cat_tool_eligible if it["tool_recall_hit"]),
        }

    return {
        "n": n,
        "accuracy": round(correct / n, 4) if n else 0.0,
        "tool_recall": (round(tool_hit / len(tool_eligible), 4) if tool_eligible else None),
        "hallucination_rate": round(hallucinated / n, 4) if n else 0.0,
        "correct": correct,
        "tool_eligible": len(tool_eligible),
        "tool_hit": tool_hit,
        "hallucinated": hallucinated,
        "composite_n": len(composite_items),
        "composite_correct": composite_correct,
        "composite_accuracy": (
            round(composite_correct / len(composite_items), 4) if composite_items else None
        ),
        "by_category": by_cat,
    }


# ============================================================
# 输出
# ============================================================


def print_metrics(metrics: dict) -> None:
    n = metrics["n"]
    acc = metrics["accuracy"]
    tr = metrics["tool_recall"]
    hr = metrics["hallucination_rate"]
    print()
    print(f"准确率:     {metrics['correct']}/{n}  = {acc * 100:.1f}%")
    if tr is None:
        print("工具召回率: -/0       (无题目指定 expected_tools)")
    else:
        print(
            f"工具召回率: {metrics['tool_hit']}/{metrics['tool_eligible']}  "
            f"= {tr * 100:.1f}%   ({metrics['tool_eligible']} 题指定了 expected_tools)"
        )
    print(f"幻觉率:     {metrics['hallucinated']}/{n}  = {hr * 100:.1f}%")
    ca = metrics.get("composite_accuracy")
    cn = metrics.get("composite_n", 0)
    if ca is None or not cn:
        print("复合题准确率: -/0       (无题目 expected_tools 长度 ≥ 2)")
    else:
        print(
            f"复合题准确率: {metrics['composite_correct']}/{cn}  "
            f"= {ca * 100:.1f}%   (expected_tools 长度 ≥ 2 的子集)"
        )
    print()
    print("类别分布：")
    for cat, sub in metrics["by_category"].items():
        tool_str = (
            f"工具 {sub['tool_hit']}/{sub['tool_eligible']}" if sub["tool_eligible"] else "工具 -/0"
        )
        print(
            f"  {cat:<14}: 准确 {sub['correct']}/{sub['n']}  "
            f"{tool_str}  幻觉 {sub['hallucinated']}/{sub['n']}"
        )
    print()


def git_commit() -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL
        )
        return out.decode().strip()
    except Exception:
        return None


def dump_result(
    items: list[dict],
    metrics: dict,
    target: Path,
    prompt_version: str | None = None,
) -> None:
    payload = {
        "meta": {
            "ts": datetime.now(CN_TZ).isoformat(),
            "git_commit": git_commit(),
            "model": MODEL_PRO,
            "prompt_version": prompt_version or _current_prompt_version(),
            "n": len(items),
        },
        "metrics": metrics,
        "items": items,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ============================================================
# 加载 + 过滤
# ============================================================


def load_golden() -> list[dict]:
    if not GOLDEN_PATH.exists():
        raise FileNotFoundError(f"未找到 {GOLDEN_PATH}")
    items: list[dict] = []
    for ln in GOLDEN_PATH.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        items.append(json.loads(ln))
    return items


def filter_items(
    items: list[dict],
    category: str | None,
    only_id: str | None,
    limit: int | None,
) -> list[dict]:
    if only_id:
        items = [it for it in items if it["id"] == only_id]
    if category:
        items = [it for it in items if it["category"] == category]
    if limit:
        items = items[:limit]
    return items


# ============================================================
# 跑题循环（CLI main 与 admin run_eval 共用）
# ============================================================


def _run_items(
    items: list[dict],
    persona: str,
    *,
    prior_by_id: dict[str, dict] | None = None,
    prompt_version: str | None = None,
    workers: int = 2,
    on_progress: Callable[[int, int], None] | None = None,
    log: bool = False,
) -> list[dict]:
    """并发跑全部题目，返回与 items 同序的结果列表。

    `on_progress(done, total)` 每完成一题回调一次（admin 后台用来推进度）。
    `log=True` 时把逐题 OK/X 打到 stderr（CLI 行为）。
    """
    prior_by_id = prior_by_id or {}
    total = len(items)
    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_to_id = {
            ex.submit(evaluate_one, it, persona, prior_by_id.get(it["id"]), prompt_version): it[
                "id"
            ]
            for it in items
        }
        done = 0
        for fut in as_completed(fut_to_id):
            qid = fut_to_id[fut]
            try:
                results[qid] = fut.result()
            except Exception as e:
                results[qid] = {
                    "id": qid,
                    "error": f"evaluate_one 异常：{e}",
                    "judge": {"is_correct": False, "forbidden_hit": False},
                    "tool_recall_applicable": False,
                    "tool_recall_hit": None,
                    "category": next(it["category"] for it in items if it["id"] == qid),
                }
            done += 1
            if log:
                status = "OK" if results[qid].get("judge", {}).get("is_correct") else "X"
                print(
                    f"  [{done}/{total}] {qid} {status} ({results[qid].get('elapsed_ms', 0)}ms)",
                    file=sys.stderr,
                    flush=True,
                )
            if on_progress is not None:
                on_progress(done, total)
    return [results[it["id"]] for it in items]


def run_eval(
    persona: str,
    *,
    workers: int = 2,
    limit: int | None = None,
    category: str | None = None,
    only_id: str | None = None,
    prompt_version: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """跑一次完整评估 → 写 evals/runs/<ts>_<commit>.json，返回结果文件路径。

    被 admin 后台（server/eval_runs.py）复用，与 CLI `--baseline` / `--rejudge`
    无关（那两条特殊路径仍在 main 里）。题集为空时抛 ValueError。
    """
    prompt_version = prompt_version or _current_prompt_version()
    items = filter_items(load_golden(), category, only_id, limit)
    if not items:
        raise ValueError("没有匹配的题目")
    ordered = _run_items(
        items,
        persona,
        prompt_version=prompt_version,
        workers=workers,
        on_progress=on_progress,
    )
    metrics = aggregate(ordered)
    ts = datetime.now(CN_TZ).strftime("%Y%m%d-%H%M%S")
    commit = (git_commit() or "nogit")[:8]
    target = RUNS_DIR / f"{ts}_{commit}.json"
    dump_result(ordered, metrics, target, prompt_version=prompt_version)
    return target


# ============================================================
# main
# ============================================================


def main() -> int:
    ap = argparse.ArgumentParser(description="跑评估集，输出准确率/工具召回率/幻觉率")
    ap.add_argument(
        "--persona",
        default=default_persona(),
        help=f"persona id（默认 {default_persona()!r}）",
    )
    ap.add_argument("--baseline", action="store_true", help="跑完写入 evals/baseline.json")
    ap.add_argument("--category", type=str, default=None, help="仅跑指定类别")
    ap.add_argument("--id", dest="only_id", type=str, default=None, help="仅跑指定题号")
    ap.add_argument("--limit", type=int, default=None, help="仅取前 N 题")
    ap.add_argument(
        "--workers",
        type=int,
        default=2,
        help="并发题数（默认 2；调高需注意 DuckDB VSS 只读连接单例并发）",
    )
    ap.add_argument(
        "--rejudge",
        type=str,
        default=None,
        metavar="PATH",
        help="复用指定 baseline/run JSON 中的 answer/tools_used，仅重跑 judge（省钱省时）",
    )
    ap.add_argument(
        "--prompt-version",
        type=str,
        default=None,
        metavar="VER",
        help=(
            "写入 data/llm_calls.sqlite 的 prompt_version 元数据（仅打标，不切换 prompt 内容）。"
            "默认取 env WEFLOW_PROMPT_VERSION，再缺省取 'v1'。"
            "真正切版本请同时设置 WEFLOW_PROMPT_VERSION 重跑 run_pipeline.py。"
        ),
    )
    args = ap.parse_args()
    prompt_version = args.prompt_version or _current_prompt_version()

    items = load_golden()
    items = filter_items(items, args.category, args.only_id, args.limit)
    if not items:
        print("没有匹配的题目", file=sys.stderr)
        return 1

    prior_by_id: dict[str, dict] = {}
    if args.rejudge:
        prior_path = Path(args.rejudge)
        if not prior_path.exists():
            print(f"--rejudge 路径不存在：{prior_path}", file=sys.stderr)
            return 1
        prior_payload = json.loads(prior_path.read_text(encoding="utf-8"))
        prior_by_id = {it["id"]: it for it in prior_payload.get("items", [])}
        missing = [it["id"] for it in items if it["id"] not in prior_by_id]
        if missing:
            print(
                f"--rejudge 模式下，prior 中缺失以下题目的 answer：{missing}。"
                "请先跑一次完整评估或剔除这些题目。",
                file=sys.stderr,
            )
            return 1
        print(
            f"载入 {len(items)} 道题，--rejudge 模式仅重跑 judge（workers={args.workers}）...",
            file=sys.stderr,
        )
    else:
        print(
            f"载入 {len(items)} 道题，开始评估（workers={args.workers}）...",
            file=sys.stderr,
        )

    t_start = time.time()
    ordered = _run_items(
        items,
        args.persona,
        prior_by_id=prior_by_id,
        prompt_version=prompt_version,
        workers=args.workers,
        log=True,
    )
    metrics = aggregate(ordered)
    elapsed = time.time() - t_start
    print(f"总耗时 {elapsed:.1f}s", file=sys.stderr)

    print_metrics(metrics)

    if args.baseline:
        dump_result(ordered, metrics, BASELINE_PATH, prompt_version=prompt_version)
        print(f"已写入 {BASELINE_PATH.relative_to(ROOT)}")
    else:
        ts = datetime.now(CN_TZ).strftime("%Y%m%d-%H%M%S")
        commit = (git_commit() or "nogit")[:8]
        target = RUNS_DIR / f"{ts}_{commit}.json"
        dump_result(ordered, metrics, target, prompt_version=prompt_version)
        print(f"已写入 {target.relative_to(ROOT)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
