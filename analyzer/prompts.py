"""五层蒸馏的 Prompt 模板。

P1-2 起 prompt 内容外置到 `prompts/{version}/*.md`：
- 旧的 `L1_SYSTEM` / `L2_USER` / ... 模块属性 API 保持不变，通过 `__getattr__`
  懒加载从对应 .md 文件读取；调用方（distill.py / aggregate_cache.py）无需改 import
- 切版本：设置 env `WEFLOW_PROMPT_VERSION=v2`，整个进程一致地读 `prompts/v2/`

为什么 rstrip('\\n')：
- 历史的 Python 三引号字符串没有尾部换行（例如 L1_SYSTEM 以"不要附加任何说明文字"结束）
- 而 markdown 文件按惯例尾部有换行
- 保留旧行为以避免改动 LLM 缓存键 / 输出格式

P2-1 起新增 episode 抽取（时序关系四元组）：
- `EPISODE_EXTRACT_SYSTEM` / `EPISODE_EXTRACT_USER` 走同一外置机制
- `EPISODE_PREDICATES` 是受控谓词词表，禁止 LLM 自由扩展（保证 query_relation 工具
  的 SQL 检索可枚举）；新增谓词必须先在这里登记，再改 prompt 模板对应说明
- `EPISODE_EXTRACT_SCHEMA` 是 LLM 输出 JSON 的形态契约，便于在测试 / 抽取代码里 cross-check
"""

from __future__ import annotations

from .prompt_loader import load_prompt

_NAMES: dict[str, str] = {
    "L1_SYSTEM": "l1_system",
    "L1_USER": "l1_user",
    "L2_SYSTEM": "l2_system",
    "L2_USER": "l2_user",
    "L3_SYSTEM": "l3_system",
    "L3_USER": "l3_user",
    "L4_SYSTEM": "l4_system",
    "L4_USER": "l4_user",
    "L5_SYSTEM": "l5_system",
    "L5_USER": "l5_user",
    "L5_CORE_USER": "l5_core_user",
    "L5_DYNAMIC_USER": "l5_dynamic_user",
    "FACT_EXTRACT_SYSTEM": "fact_extract_system",
    "FACT_EXTRACT_USER": "fact_extract_user",
    "EPISODE_EXTRACT_SYSTEM": "episode_extract_system",
    "EPISODE_EXTRACT_USER": "episode_extract_user",
}


# P2-1：episode 受控谓词词表（subject -[predicate]-> object @ time）
# 谨慎扩张：新增前先在 evals/golden.jsonl 找到至少 1 道用得上的题，否则不加。
# 同时改 prompts/v1/episode_extract_system.md 的『谓词清单』段同步说明。
EPISODE_PREDICATES: tuple[str, ...] = (
    "expressed_attitude_toward",  # 对某话题/对象表态（必带 polarity）
    "expressed_emotion",  # 表达某情绪（喜/悲/焦虑/愤怒等，object 是情绪/触发物）
    "made_plan",  # 提出计划（object 是 event:xxx）
    "cancelled_plan",
    "completed_plan",
    "mentioned",  # 提及某话题/人/事（中性，仅记录提及频率）
    "recalled",  # 回忆过往（与 mentioned 区别：明确指向历史时点）
    "had_conflict_with",  # 与 X 起冲突（object 是 p1/p2/person:xxx）
    "reconciled_with",  # 与 X 和解
    "committed_to",  # 承诺做某事（object 是 event:xxx 或 topic:xxx）
    "broke_commitment",  # 违背承诺
    "transferred_money_to",  # 转账/借钱给 X（intensity = 金额量级 0-1）
    "received_money_from",
    "met_offline_with",  # 线下见面（object 是 p1/p2，evidence 含地点）
)


# P2-1：episode 抽取 LLM 输出 JSON schema（与 prompts/v1/episode_extract_*.md 同步）
# 仅供 episodes.py / 单测 cross-check 字段；真正的 prompt 文本 in markdown。
EPISODE_EXTRACT_SCHEMA: dict = {
    "episodes": [
        {
            "subject": "p1|p2|topic:xxx|event:xxx|place:xxx|person:xxx",
            "predicate": "受控词表，见 EPISODE_PREDICATES",
            "object": "p1|p2|topic:xxx|event:xxx|place:xxx|person:xxx",
            "polarity": "positive|negative|neutral|mixed",
            "intensity": "0.0-1.0",
            "evidence": "一句话原文或事件描述",
            "confidence": "0.0-1.0",
        }
    ]
}


def __getattr__(name: str) -> str:
    if name in _NAMES:
        return load_prompt(_NAMES[name]).rstrip("\n")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
