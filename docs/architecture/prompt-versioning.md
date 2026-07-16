# Prompt 版本

prompt 与代码解耦：所有 prompt 文本落 `prompts/<version>/<name>.md`，由 [`analyzer/prompt_loader.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/prompt_loader.py) 按版本加载。

## 目录布局

```
prompts/
└── v1/
    ├── l1_system.md           # L1 蒸馏 system prompt
    ├── l1_user_template.md
    ├── l2_system.md           # L2/L3/L4 同款
    ├── l5_core_system.md      # L5 core（基本信息 / 双方画像 / 互动模式）
    ├── l5_dynamic_system.md   # L5 dynamic（时间线 / 情感弧 / 近期信号）
    ├── chat_p1.md             # chat agent system 模板（我方视角）
    ├── chat_p2.md             # 对方视角
    └── chat_objective.md      # 客观视角
```

## 切版本

```bash
# 拷贝 v1 → v2，按需改 .md
cp -r prompts/v1 prompts/v2
vim prompts/v2/l1_system.md

# 跑流水线时切版本
WEFLOW_PROMPT_VERSION=v2 python run_pipeline.py --persona myproject
```

**无需改 Python 代码**。`prompt_loader.py:current_version()` 读 `settings.prompt_version`（参见 [配置参考](../CONFIG.md)）。

## 缓存与版本号

每次 LLM 调用的 `prompt_version` 字段会写入 `data/personas/<id>/llm_calls.sqlite`，方便事后归因（"v2 上线后准确率是否下降"）。

LLM cache key 包含完整 messages 内容，prompt 字面改变即自然失效，不需要额外的版本号 invalidate。

## 评估迁移

```bash
# 切到新 prompt 跑评估 + 对比
WEFLOW_PROMPT_VERSION=v2 python scripts/eval.py --baseline
git diff evals/baseline.json
```

任何 prompt 版本切换的 PR 必须附 baseline diff（详见 [评估集](../usage/evals.md) §PR 工作流）。
