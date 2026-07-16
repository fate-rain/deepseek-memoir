# 评估集

任何改 prompt / 架构的 PR 必须附 [`evals/baseline.json`](https://github.com/fate-rain/deepseek-memoir/blob/main/evals/) 前后对比。

## 评估集结构

- **公开版**：`evals/golden.jsonl`（40 题，覆盖事实查询 / 时间锚定 / 关系判断 / 反事实四类；脱敏后进 git，CI 用此版回归）
- **私有版**：`evals/golden.private.jsonl`（含真名 + 真实事件锚点，`.gitignore` 永久封锁，本地迭代用）
- 本地存在 private 版时，[`scripts/eval.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/scripts/eval.py) 自动优先用

## 命令

```bash
# 跑全量，结果写到 evals/runs/<时间戳>.json
python scripts/eval.py

# 覆写当前基线
python scripts/eval.py --baseline

# 仅复跑 judge（题面或评分规则调整时省钱，跳过 answer 重新生成）
python scripts/eval.py --baseline --rejudge evals/baseline.json

# 调试用
python scripts/eval.py --id fact-001
python scripts/eval.py --category time --limit 3
```

## 指标

- **准确率**：judge 对 `expected_facts` 的命中率
- **工具召回率**：是否调用了正确的工具（如时间锚定题应触发 `get_window`）
- **幻觉率**：是否触碰 `forbidden_claims`（编造未发生的事件 / 错误时间锚点等）

判题模型走 `pro`（`deepseek-v4-pro`），用 LiteLLM 语义判定。

## PR 工作流

```bash
# 1. 改完 prompt / agent 工具后，先在本地跑 baseline
python scripts/eval.py --baseline

# 2. commit 你的改动 + 新 baseline.json
git add evals/baseline.json analyzer/...
git commit -m "feat(prompt): 加强 L5 emotional_arc 的语气区分"

# 3. PR 描述里贴改动前后的关键指标 diff
```

## 加新题

`evals/golden.jsonl` 每行：

```json
{
  "id": "fact-001",
  "category": "fact",
  "question": "对方上周提到的新工作是什么公司？",
  "expected_facts": ["阿里巴巴", "数据平台"],
  "forbidden_claims": ["腾讯", "字节"],
  "self": "p1"
}
```

注意题目本身**禁止泄露真名 / 私聊片段**——脱敏后才能进公开 `golden.jsonl`。
