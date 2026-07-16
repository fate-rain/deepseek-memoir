# 快照备份

> L5 这类**贵且只此一份**的产物必须有快照机制。
> 实现：[`scripts/snapshot.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/scripts/snapshot.py)。

## 哪些进快照

各产物是否进快照：

- ✅ 进快照：`l1.jsonl` / `l2.json` / `l3.json` / `l4.json` / `l5*.md` / `*_cache.json` / `members.json`
- ❌ 不进：`chat.duckdb` / `l1_vec.duckdb` / `facts.duckdb` / `llm_cache.duckdb` / `llm_calls.sqlite`（可从 jsonl 或 l1.jsonl 机器重建）
- ❌ 永不进 git / 快照：`data/raws/*/full_*.jsonl`（原始数据，跨机器风险）

## 命令

```bash
# 给指定 persona 打快照（产出 snapshots/<persona>-<ts>.tar.zst）
python scripts/snapshot.py create myproject

# 列出所有快照
python scripts/snapshot.py list

# 列出指定 persona 的快照
python scripts/snapshot.py list myproject

# 从快照恢复（会覆盖当前 data/personas/<persona>/ 下被快照覆盖的文件）
python scripts/snapshot.py restore snapshots/myproject-20260526-181230.tar.zst
```

## 触发时机建议

- 跑完 `python run_pipeline.py --persona <id>` 全流水线后
- 改完 prompt 重生成 L5 后
- 升级版本前（升级 pipeline / agent 工具）

## 自动化

跑流水线后顺手快照：

```bash
python run_pipeline.py --persona myproject && python scripts/snapshot.py create myproject
```

## 命名

`snapshots/<persona>-<ts>.tar.zst` —— per-persona 命名。删一个 persona 时其历史快照仍在 `snapshots/` 下，按需手动清理（设计意图：删 persona 不连带删历史快照，便于"撤销删除")。

## 不做

- 自动定时（留给用户的 cron / launchd）
- 上云（违背"数据不离机"）
- 加密（用 zstd 压缩，加密交给系统级（FileVault / LUKS））
