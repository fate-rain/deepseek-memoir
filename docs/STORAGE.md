# deepseek-memoir · 存储手册

> P1-5 后定稿。每个产物的 schema、大小预期、重建命令、是否进快照都写在这里，
> 一年后回来排查时不需要再读源码反推。
>
> **路径约定**：`data/` 根目录只剩 `personas/` 与 `raws/` 两个子目录，
> 全部 per-persona 产物在 `data/personas/<persona_id>/`；下面表格里 `<P>` = `data/personas/<persona_id>`。

---

## 1. 产物总览

| 产物 | 路径 | 当前规模 | Schema | 重建命令 | 重建成本 | 进快照？ |
|---|---|---|---|---|---|---|
| 原始 jsonl | `data/raws/<persona>/full_*.jsonl` | 25–100MB / 份 | WeFlow 导出格式（含 `meta` / `member` / `message` 行） | 重新从客户端导出 | 不可机器重建 | ❌（隐私不上云）|
| 切片 | `<P>/chunks.json` | 7.0MB / 3720 段 | `list[{id, start, end, n_msg, participants, text}]` | `python run_pipeline.py --persona <id> --from-step preprocess` | 30s | ❌（jsonl 重生成）|
| 成员 | `<P>/members.json` | 517B | `{"p1": {id, name, avatar}, "p2": {...}}` | preprocess 自动落 | 1s | ✅ |
| L1 蒸馏 | `<P>/l1.jsonl` | 5.1MB / 3720 行 | 每行 `{id, start, end, start_ts, end_ts, n_msg, summary, topics, events, key_quotes, signals, unresolved}` | `--from-step l1` | ¥10–15 / 30 min（首次）；增量秒级 | ✅ |
| L2 周报 | `<P>/l2.json` | 275KB / 78 周 | `list[{week, summary, topics, events, signals, unresolved, ...}]` | `--from-step l2` | ¥2–3 / 5 min（首次）；命中缓存秒级 | ✅ |
| L2 缓存 | `<P>/l2_cache.json` | 316KB | `{version, prompt_version, entries: {week: {input_key, result_hash, result}}}` | 同上自动写 | — | ✅ |
| L3 月报 | `<P>/l3.json` | 113KB / 24 月 | `list[{month, summary, topics, events, ...}]` | `--from-step l3` | ¥1–2 / 3 min | ✅ |
| L3 缓存 | `<P>/l3_cache.json` | 125KB | 同 L2 cache | 自动 | — | ✅ |
| L4 季度 | `<P>/l4.json` | 63KB / 11 季 | `list[{quarter, summary, ...}]` | `--from-step l4` | ¥0.5 / 1 min | ✅ |
| L4 缓存 | `<P>/l4_cache.json` | 70KB | 同 L2 cache | 自动 | — | ✅ |
| L5 拼接 | `<P>/l5.md` | 42KB | core + `---` + dynamic 拼接的 markdown | `--from-step l5` | 见下 | ✅ |
| L5 core | `<P>/l5_core.md` | 11KB | 章节 1+2+5+9（基本信息/双方画像/互动模式/AI 提示），长期稳定 | `--rebuild-l5-core` 才重生成 | ¥0.5–1 / 3 min | ✅ |
| L5 dynamic | `<P>/l5_dynamic.md` | 31KB | 章节 3+4+6+7+8（时间线/阶段/情感弧/未解决/近期信号），每次重生成 | 每次 `--from-step l5` | ¥1–2 / 5 min | ✅ |
| chat 库 | `<P>/chat.duckdb` | 13MB / 130K 行 | 表 `msgs(ts, dt, who, type, text, msg_id, reply_to)` | `--from-step duckdb` | 30s | ❌（jsonl 重生成）|
| L1 向量库 | `<P>/l1_vec.duckdb` | 46MB | 表 `l1_vec(id PK, vec FLOAT[1024], payload JSON)` + HNSW 索引 | `--from-step vector` | 3 min（瓶颈在 bge-m3 encode）| ❌（jsonl + l1 重生成）|
| 长期事实库 | `<P>/facts.duckdb` | 5.5MB / 2018 行 | `facts(key PK, value, confidence, source_chunk_id, first_seen, last_updated, history JSON)` + `facts_processed_chunks(chunk_id PK, processed_at)` | `--from-step facts`（增量按 chunk_id 跳过） | ¥1-2 / 20-30 min（首次） | ❌（DB 可机器重建；jsonl 重抽即可）|
| 时序关系图谱 | `<P>/episodes.duckdb` | 视 L1 段数 / 估 ~3-8MB | `episodes(id PK=hash(s,p,o,chunk_id), subject, predicate, object, polarity, intensity, valid_from, valid_to, chunk_id, evidence, confidence, created_at)` + `episodes_processed_chunks(chunk_id PK, processed_at)` | `--from-step episodes`（增量按 chunk_id 跳过） | ¥3-8 / 30-60 min（首次） | ❌（DB 可机器重建；jsonl 重抽即可）|
| LLM 缓存 | `<P>/llm_cache.duckdb` | 12MB / 4074 行 | 表 `llm_cache(key PK, model, prompt_version, content_hash, response BLOB, created_at)` | 跑 pipeline 时自动累积 | 不可机器重建（贵）| ❌（不跨 persona 复用，但单独 16MB 不进每日快照）|
| LLM 调用日志 | `<P>/llm_calls.sqlite` | 随使用增长 | 表 `llm_calls(id, ts, model, prompt_version, input_hash, output_hash, prompt_tokens, completion_tokens, cost_usd, cache_hit, latency_ms)` | `call_llm` / `call_llm_json` 自动追加 | 不可机器重建 | ❌ |

## 2. 原子写入约定

所有"全量覆盖型"产物用 [`analyzer/storage.py:atomic_write_text/json`](../analyzer/storage.py) 写盘：
先写 `<path>.tmp`，再 `os.replace` 一次切换。pipeline 中途 ctrl-c 不会留半截。

唯一例外：`<P>/l1.jsonl` 用 `open(..., "a")` append（保留增量友好性），单行 JSON 不完整最多丢一行。

`<P>/chat.duckdb` 用 CTAS + `ALTER RENAME` 事务式 UPSERT（详见 [`analyzer/store.py:build_duckdb`](../analyzer/store.py)），中断时旧表仍可被 chat 查询。

## 3. 启动自检

`server/app.py` 启动时对 `list_existing_personas()` 里的**每个 persona** 调一次 [`health_check`](../analyzer/storage.py)，对以下项检查并打印 warning：
- `l5_core.md` 体积 < 200 字节 或 含 `MOCK_CORE_CONTENT` 标记 → mock 警告
- chunks/L1/L2/L3/L4/L5 产物缺失
- `.json` 文件 JSON 不可解析
- `l1.jsonl` 的 `id` 字段唯一性（当前已知 17 个重复 id，详见 P0-4 备忘第 1 条）

P1-5 起 `paths.persona_dir()` **默认不 mkdir**（只在显式 `create=True` 时建），所以纯读路径不会因为 `/api/meta` 等无端创建空 `data/personas/<id>/` 目录，避免污染 `list_existing_personas()`。

`distill_l5` 入口若发现 `l5_core.md` 是 mock，**自动**切到 `rebuild_core=True`，避免 chat 拿着假 core 跑。

## 4. 快照与恢复

P1-5 起快照 **per-persona** 命名 `snapshots/<persona>-YYYY-MM-DD-HHMM.tar.zst`，
且 `--keep-last` 只清同 persona 的旧快照（不会因为别的 persona 又出了一份就把你这个 persona 的清光）。

```bash
python scripts/snapshot.py                       # 创建 snapshots/<default>-YYYY-MM-DD-HHMM.tar.zst
python scripts/snapshot.py --persona weiwei      # 显式指定 persona
python scripts/snapshot.py --list                # 列出（全部 persona 的，便于 restore 时挑选）
python scripts/snapshot.py --restore <name> --persona weiwei  # 恢复到指定 persona
python scripts/snapshot.py --keep-last 14 --persona weiwei    # 只清同 persona 旧快照
```

**进快照**的产物（同 persona 范围内）：`l1.jsonl / l{2,3,4}.json / l{2,3,4}_cache.json / l5*.md / members.json`。
压缩比典型 19%：6.2MB 原始 → 1.2MB 压缩后。

**不进快照**：
- `chat.duckdb` / `l1_vec.duckdb`：可从 jsonl + cache 30s–3min 重建
- `llm_cache.duckdb`：12MB 太大；恢复后跑 pipeline 仍能复用其中的内容 hash 命中
- `facts.duckdb` / `llm_calls.sqlite`：DB 类，可机器重建或本身就是日志
- `chunks.json`：可从 jsonl 重建
- 原始 jsonl：隐私不上云

## 5. 孤儿清理

```bash
python scripts/clean_orphans.py            # dry-run，打印将删除的文件
python scripts/clean_orphans.py --apply    # 真删
```

P1-5 起会同时扫 `data/` 根目录与**每个** `data/personas/*/` 子目录。

已知 pattern：`*.bak` / `*.bak_*` / `*.tmp` / `chat_export_*.md` / `.chat_history`。
若 `<P>/llm_cache.duckdb` 已存在则同 persona 下的旧 `llm_cache/` 目录也会被列出。

## 6. LLM 缓存迁移（一次性）

P0-5 前的旧版用 `data/llm_cache/*.json` 单文件存。P1-5 起一切 per-persona：

```bash
python scripts/migrate_llm_cache.py --persona weiwei            # dry-run
python scripts/migrate_llm_cache.py --persona weiwei --apply    # 真迁 + 删原目录
```

迁后 `llm_cache` 表已留 `model / prompt_version / content_hash` 字段（与 P1-2 调用日志无关）。P1-2 观测走 per-persona 文件 `<P>/llm_calls.sqlite`（见下节）。

## 6.5 LLM 调用日志（P1-2）

路径：`<P>/llm_calls.sqlite`（运行时由 [`analyzer/client.py`](../analyzer/client.py) 自动建表）。

- 每次 `call_llm` / `call_llm_json` 追加一行（**含 DuckDB 缓存命中**，`cache_hit=1` 时 `cost_usd=0`）
- P1-5 起 schema **不再含 `persona` 列**（DB 文件本身已 per-persona，列冗余）
- `prompt_version`：默认 `WEFLOW_PROMPT_VERSION`（缺省 `v1`）；`eval.py --prompt-version` 可覆盖打标
- **不进** `stream_chat` 流式路径（agent 工具循环本期未记）

按版本统计（近 7 天，单 persona）：

```bash
sqlite3 data/personas/weiwei/llm_calls.sqlite "
SELECT prompt_version, COUNT(*) AS n,
       SUM(CASE WHEN cache_hit=0 THEN 1 ELSE 0 END) AS api_calls,
       ROUND(SUM(COALESCE(cost_usd,0)), 6) AS cost_usd
FROM llm_calls
WHERE ts >= date('now', '-7 day')
GROUP BY prompt_version;
"
```

Prompt 文件：`prompts/{version}/*.md`，切版本设 `WEFLOW_PROMPT_VERSION=v2`（无需改 Python）。

## 6.6 时序关系图谱（P2-1）

路径：`<P>/episodes.duckdb`（运行时由 [`analyzer/episodes.py`](../analyzer/episodes.py) 自动建表）。

**和 facts.duckdb 的边界**：
- `facts` 存"她不吃香菜"这种**单值快照**（key→value，按 confidence promote 合并）
- `episodes` 存"她在 2025-06 表达对结婚的焦虑"这种**带时间窗的关系事件**（同一 (s,p,o) 允许多条记录，每条带 `valid_from / valid_to`，**不**做 promote/keep 冲突合并 —— 时序图谱的价值就是保留所有时点）

Schema：

```sql
CREATE TABLE episodes (
    id              VARCHAR PRIMARY KEY,    -- sha256(subject,predicate,object,chunk_id)[:16]
    subject         VARCHAR NOT NULL,       -- p1 / p2 / topic:* / event:* / person:* / place:*
    predicate       VARCHAR NOT NULL,       -- 14 个受控谓词，见 prompts.EPISODE_PREDICATES
    object          VARCHAR NOT NULL,
    polarity        VARCHAR,                -- positive / negative / neutral / mixed
    intensity       DOUBLE,                 -- 0.0-1.0
    valid_from      TIMESTAMP NOT NULL,     -- 来自 L1.start_ts
    valid_to        TIMESTAMP NOT NULL,     -- 来自 L1.end_ts
    chunk_id        VARCHAR NOT NULL,       -- 回溯证据用，可配 search_l1
    evidence        VARCHAR,
    confidence      DOUBLE,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_ep_spo  ON episodes(subject, predicate, object);
CREATE INDEX idx_ep_time ON episodes(valid_from);

CREATE TABLE episodes_processed_chunks (
    chunk_id     VARCHAR PRIMARY KEY,
    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

**受控词表**（在 [`analyzer/prompts.py:EPISODE_PREDICATES`](../analyzer/prompts.py)）：

| 谓词 | 语义 | object 典型形态 |
|---|---|---|
| `expressed_attitude_toward` | 对某话题/对象表态 | `topic:*` / `person:*` / `p1\|p2` |
| `expressed_emotion` | 表达某情绪 | `topic:*` / `event:*` / `person:*` |
| `made_plan` / `cancelled_plan` / `completed_plan` | 计划状态机 | `event:*` |
| `mentioned` / `recalled` | 中性提及 / 回忆 | `topic:*` / `event:*` / `person:*` |
| `had_conflict_with` / `reconciled_with` | 冲突 / 和解 | `p1\|p2` / `person:*` |
| `committed_to` / `broke_commitment` | 承诺 / 违背 | `event:*` / `topic:*` |
| `transferred_money_to` / `received_money_from` | 资金往来 | `p1\|p2`（金额放 evidence + intensity） |
| `met_offline_with` | 线下见面 | `p1\|p2`（地点放 evidence） |

**新增谓词必须**先在 `EPISODE_PREDICATES` 元组登记 + 同步改 [`prompts/v1/episode_extract_system.md`](../prompts/v1/episode_extract_system.md) 的"谓词清单"段，再加 evals 题目验证。

**chat 工具**：[`analyzer/agent.py:query_relation`](../analyzer/agent.py)（`query_relation(subject, predicate?, object?, since?, until?, limit?)`），返回按 `valid_from` 升序的 episode 列表，每条带 `chunk_id` 可配 `search_l1` / `get_window` 二次回溯原文。

按谓词分布速查（调试 / 重抽前后对比用）：

```bash
python -m analyzer.episodes --persona weiwei --show          # 全部谓词分布
python -m analyzer.episodes --persona weiwei --show p2       # 只看 subject=p2 的分布
python -m analyzer.episodes --persona weiwei --reset         # 清表后重抽（慎用）
```

## 7. 应急流程

### 7.1 误删 L5 / members.json

```bash
python scripts/snapshot.py --list                 # 找到最近一份
python scripts/snapshot.py --restore <name>       # 30s 内恢复
```

### 7.2 从零完全重建（机器换新 / 数据全损）

前提：有原始 jsonl 备份。

```bash
# 用最新快照恢复 L1-L5
python scripts/snapshot.py --restore <latest>

# 用 jsonl 重建 chat.duckdb + l1_vec.duckdb（不会动 L1+L5）
python run_pipeline.py 私聊_xxx.jsonl --from-step duckdb
python run_pipeline.py --from-step vector
```

无 jsonl 备份时只能从 jsonl 跑全套：约 1 小时 + ¥15–25（首次蒸馏）。

### 7.3 chat.duckdb 损坏 / 大小异常

```bash
python run_pipeline.py 私聊_xxx.jsonl --from-step duckdb
# CTAS + ALTER RENAME 事务式重建，~30s
```

### 7.4 l1.jsonl id 重复警告

当前已知 17 个 id 重复（P0-4 留尾）。`l1_vec` 用 `INSERT OR REPLACE` 兜底，不影响检索。
彻底清理需人工：定位重复行 → 保留新版 → 用 `--rebuild-l5-core` 重跑下游。本期不做。

## 8. P1-5 路径迁移（一次性）

P1-5 落地后，**全部** per-persona 产物搬到 `data/personas/{persona_id}/`（**无共享 DB 例外**）：

| P1-5 前 | P1-5 后 |
|---|---|
| `data/chunks.json` | `data/personas/{id}/chunks.json` |
| `data/l1.jsonl` | `data/personas/{id}/l1.jsonl` |
| `data/l{2,3,4}.json` | `data/personas/{id}/l{2,3,4}.json` |
| `data/l{2,3,4}_cache.json` | `data/personas/{id}/l{2,3,4}_cache.json` |
| `data/l5*.md` | `data/personas/{id}/l5*.md` |
| `data/members.json` | `data/personas/{id}/members.json` |
| `data/chat.duckdb` | `data/personas/{id}/chat.duckdb` |
| `data/l1_vec.duckdb` | `data/personas/{id}/l1_vec.duckdb` |
| `data/facts.duckdb` | `data/personas/{id}/facts.duckdb` |
| `data/llm_cache.duckdb` | `data/personas/{id}/llm_cache.duckdb` |
| `data/llm_cache/` | `data/personas/{id}/llm_cache/` |
| `data/llm_calls.sqlite` | `data/personas/{id}/llm_calls.sqlite` |

一次性迁移：

```bash
python scripts/migrate_to_personas.py --persona weiwei            # dry-run
python scripts/migrate_to_personas.py --persona weiwei --apply    # 真搬（含旧目录回收）
```

`facts.duckdb` / `llm_calls.sqlite` 迁后保留旧 schema（带 `persona` 列、PK 含 `persona`），首次以新代码打开时 `analyzer/facts.py:_migrate_legacy_schema` **自动**在事务里 CTAS + DROP + RENAME 重建为新单列 PK，崩了原表还在；幂等，第二次跑直接 noop。

**配套约束**：
- `config/personas.yaml` 维护 `display_name` 与 `default`，server 端 `_resolve_persona(request)` 单点解析（本期恒返回 default，P3-1 接 cookie）
- `analyzer/paths.py:persona_dir(id)` 默认**不 mkdir**（只在 `create=True` 时建），避免读路径污染 `list_existing_personas()`
- `call_llm` / `call_llm_json` / `reset_db` 等签名将 `persona` 升为**必传**关键字参数；删除任何 env 兜底（`WEFLOW_PERSONA` / thread-local）

## 9. 环境变量隔离

- `WEFLOW_DATA_DIR=data_test`：所有产物落到隔离目录（测试用，详见 [`analyzer/paths.py`](../analyzer/paths.py)）

P1-5 后已删除 `WEFLOW_CACHE_DIR`：缓存随 persona 走 `data/personas/<id>/llm_cache.duckdb`，不再跨 DATA_DIR 共享（理由：隐私边界 = persona 边界，跨 DATA_DIR 复用缓存会反过来污染测试环境）。

测试调用规范：
```bash
WEFLOW_DATA_DIR=data_test python run_pipeline.py --persona weiwei --allow-test --rebuild-l5-core
```

## 10. 输入数据管理（P0-6）

raws 目录约定：

```
data/raws/
  <persona>/
    full_<日期>.jsonl       # 唯一参与 pipeline 的全量
    test_<日期>.jsonl       # 仅 --allow-test 才读
    archive/
      full_<旧日期>.jsonl   # 被 merge 替换掉的旧 full
      incr_<日期>_v?.jsonl  # 历次增量，归档永久保留（回滚 merge 的唯一凭据）
```

约束：每个 persona 目录下**有且仅有一个** `full_*.jsonl`，多于 1 份 / 0 份都直接报错。

入口：

```bash
# 默认 persona=weiwei，自动定位 data/raws/weiwei/full_*.jsonl
python run_pipeline.py

# 显式指定 persona（P1-5 复用同一 flag）
python run_pipeline.py --persona weiwei

# 强制用测试样本（pipeline 会在 chunks 骤减时触发 P0-2 守卫退出）
WEFLOW_DATA_DIR=data_test python run_pipeline.py --persona weiwei --allow-test
```

合并增量：

```bash
# 收到新增量 → 扔进 data/raws/<persona>/ → 调 merge_raws.py
python scripts/merge_raws.py weiwei data/raws/weiwei/incr_2026-06-01_v1.jsonl --apply
# 行为：去重排序 → 写新 full_<新日期>.jsonl → 旧 full + 增量进 archive/
# 默认 dry-run，--apply 才落盘
```

合并守卫：
- 增量或旧 full 中**任何** `_type:"message"` 行缺 `platformMessageId` → 立即 exit ≠ 0，**不静默兜底**
- 合并后总消息数 < 旧 × 95% → 触发 warning（防 incr 夹带删除指令）

一次性迁移（从 P0-6 前的根目录布局过来）：

```bash
python scripts/migrate_raws.py            # dry-run
python scripts/migrate_raws.py --apply    # 真搬
```

日期来源：每份 jsonl **最后一条** `_type:"message"` 行的 `timestamp`，转 China time（`Asia/Shanghai`）格式化为 `YYYY-MM-DD`。**不 fallback 到 mtime**（避免 scp/cp 刷新 mtime 导致日期失真）。

不做：
- 不引入 `personas.yaml` 的 `sources` 列表（merge-script 路线下 pipeline 只读单一 full）
- 不做 web 端 jsonl 上传（隐私 + 防注入）
- 不做自动 incr 检测合并（先人工触发跑稳）
- archive **不做** "保留最近 N 份"（压缩后也不大，是回滚 merge 的唯一凭据）
