# 五层蒸馏白皮书

> 直接把几十万条聊天塞进 LLM 上下文窗口物理上不可行。本工具采用**离线五层蒸馏 + 在线按需取证**双层架构。

## 总体流程

```mermaid
flowchart TB
    raws["原始 jsonl<br/>data/raws/persona/full_*.jsonl"] --> chunks["切片 chunks.json<br/>≤80 条 / 4000 字"]
    chunks --> L1["L1 会话摘要<br/>每段 1 个 JSON 对象"]
    L1 --> L2["L2 周报"]
    L2 --> L3["L3 月度画像"]
    L3 --> L4["L4 季度聚合"]
    L4 --> L5["L5 全景档案<br/>core + dynamic"]
    L1 -.向量索引.-> vec["l1_vec.duckdb<br/>HNSW + bge-base-zh-v1.5"]
    L1 -.事实抽取.-> facts["facts.duckdb<br/>长期事实库"]
```

实现入口：[`run_pipeline.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/run_pipeline.py) / 核心库 [`analyzer/distill.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/distill.py)。

## 各层 schema

| 层 | 模型 | 输出位置 | 关键字段 |
|---|---|---|---|
| L1 会话摘要 | `fast`（`deepseek-v4-flash` + JSON mode） | `data/personas/<id>/l1.jsonl` | `summary` / `topics` / `events` / `key_quotes` / `signals` / `unresolved` |
| L2 周报 | `fast` | `data/personas/<id>/l2.json` | `summary` / `topics` / `events` / `signals` / `unresolved` |
| L3 月度画像 | `fast` | `data/personas/<id>/l3.json` | 同上 + `phase_evidence` |
| L4 季度聚合 | `fast` | `data/personas/<id>/l4.json` | 同 L3 + 季度跨度 |
| L5 全景档案 | `pro`（`deepseek-v4-pro` + 思考模式） | `data/personas/<id>/l5_core.md` + `l5_dynamic.md` | markdown 章节 1-9 |

完整字段 schema 见 [`analyzer/prompts.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/prompts.py)。

## L5 core / dynamic 双层

L5 物理拆成两份 markdown：

- **`l5_core.md`**：基本信息 / 双方画像 / 互动模式 / AI 提示（章节 1+2+5+9），**长期稳定**，仅 `--rebuild-l5-core` 触发时重生成
- **`l5_dynamic.md`**：时间线 / 阶段 / 情感弧 / 未解决 / 近期信号（章节 3+4+6+7+8），**每次** `--from-step l5` 重生成

分离动机：稳定画像与近期动态生命周期不同；用户对话时**两份按 `---` 拼接**注入 system prompt，命中 DeepSeek 上下文缓存，对话边际成本 ¥0.05-0.2/次。

## 三层混合粒度选择器

L5 输入不能直接吃全部 L1（会爆 token），也不能只吃 L4（远期细节丢失）。
[`distill.py:_select_l5_input_3tier`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/distill.py) 按 token 预算贪心选择：

- **远期**（>180 天）用 L4 季度
- **中期**（30-180 天）用 L3 月报
- **近期**（<30 天）用 L2 周报 + L1 摘要

「远粗近细」让 L5 的 `recent_signals` 与 `emotional_arc` 字段细节充分，又不会被远期 L1 噪音淹没。

## 三视角中立蒸馏

L5 用**真名**生成（如 "张三" / "李四"），chat 时按请求参数 `self` 切换：

- `self=p1` → 我方视角，prompt 把"我"替换为 p1.name
- `self=p2` → 对方视角，prompt 把"对方"替换为 p1.name
- `self=objective` → 客观第三方

实现见 [`analyzer/agent.py:build_system_prompt`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/agent.py) + [`prompts/v1/chat_*.md`](https://github.com/fate-rain/deepseek-memoir/blob/main/prompts/v1/)。

## 指纹复用

切片策略可能微调（兜底字数 4000 → 5000、间隙 30min → 45min 等），但绝大多数 chunk 内容不变。[`preprocess.py:chunk_fingerprint`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/preprocess.py) 用 chunk 内消息内容 + 边界的稳定哈希做 key，让 L1 缓存（`<P>/llm_cache.duckdb`）跨切片策略复用，避免一次切片调整重跑 30 分钟 L1 蒸馏。

## 业务级缓存（L2/L3/L4）

[`analyzer/aggregate_cache.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/aggregate_cache.py) 把每个 week/month/quarter 的输入 hash 落 `<P>/l2_cache.json` 等。下次跑同一周/月：

- 输入未变 → 跳过 LLM，直接复用 result
- 输入变了 → 只重跑这一片段，不动其他

完整流水线 commands 见 [快速开始](quickstart.md)。
