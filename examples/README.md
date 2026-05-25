# examples/

公开 demo 数据集，用于 `make demo` 一键体验，**全部虚构**。

## 文件

- `demo-conversation.jsonl` —— WeFlow 格式的私聊导出样例。
  - 虚构两人：张三 (`demo_zs01`) / 李四 (`demo_ls01`)
  - 时间跨度：2025-03-01 到 2025-05-31（约 91 天）
  - 消息总数：约 641 条
  - 内容覆盖：约咖啡 / 看电影 / 摄影教学 / 生病关怀 / 生日 / 爬山等场景，
    包含事实查询、时间锚定、情感波动等典型分析维度

- `baked/demo/` (PR3-b 后追加) —— 已经跑过完整 pipeline 的产物快照：
  - `chunks.json` / `members.json` / `l1.jsonl` / `l2.json` / `l3.json` /
    `l4.json` / `l5.md` 等
  - `make demo` 复制这份产物到 `data/personas/demo/`，跳过 30 分钟
    pipeline 步骤，clone 后 30 秒可对话

## 重新生成数据

```bash
python scripts/gen_demo_data.py
# 默认输出到 examples/demo-conversation.jsonl，固定 seed，确定性
```

如果改了 `scripts/gen_demo_data.py:TOPICS`，建议同步：

1. 重新跑 pipeline：`python run_pipeline.py --persona demo --jsonl examples/demo-conversation.jsonl`
2. 拷贝产物：`cp -r data/personas/demo examples/baked/demo`
3. commit 时附 evals 对比（看 `docs/CONTRIBUTING.md` 的 PR 规范）

## 数据真实性声明

本目录所有内容均为虚构（fictional），不影射任何真实人物 / 公司 / 地点 / 事件。
张三 / 李四是中文常用占位姓名，对话情节为脱敏 demo 用，请勿当真。
