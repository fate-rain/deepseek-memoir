<!-- 中文 PR 描述。请遵循 CONTRIBUTING.md 的 commit message 规范。 -->

## 改动概述

<!-- 一两句话讲清楚做了什么 -->

## 关联 issue / ROADMAP 章节

<!-- closes #123 / ROADMAP-V2 §5 O1-3 -->

## 类型

- [ ] feat（新功能）
- [ ] fix（bug 修复）
- [ ] refactor（重构，不改变外部行为）
- [ ] perf（性能）
- [ ] test（仅测试）
- [ ] docs（仅文档）
- [ ] chore / build / ci（构建 / 依赖 / CI）

## 测试

- [ ] 本地 `uv run pytest` 通过（覆盖率 ≥ 25%）
- [ ] 本地 `uv run pre-commit run --all-files` 全绿
- [ ] 改动涉及 LLM prompt / distill schema / system prompt 时，附 `evals/baseline.json` 前后对比

## 隐私自查（必填）

- [ ] 没有提交真实聊天 / 真名 / wxid / API key
- [ ] 测试 fixture 使用通用占位符（"示例对象 A" / "Alice" 等）
- [ ] `.cursor/plans/`、`.secrets-patterns.local`、`evals/*.private.*` 等 gitignored 文件没被 `-f` 强加进来

## 补充说明

<!-- 任何 reviewer 需要知道的额外背景（截图、benchmark、设计权衡等） -->
