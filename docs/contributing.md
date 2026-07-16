# 贡献指南

> 完整版见仓库根的 [`CONTRIBUTING.md`](https://github.com/fate-rain/deepseek-memoir/blob/main/CONTRIBUTING.md)。
> 本页只列文档站访客最常用的入口。

## 快速链接

- **开发环境**：`uv sync --extra dev` + `uv run pre-commit install`
- **跑测试**：`uv run pytest`
- **lint / format**：`uv run ruff check --fix . && uv run ruff format .`
- **类型检查**：`uv run mypy analyzer/`
- **改 prompt 必跑**：`uv run python scripts/eval.py --baseline --rejudge evals/baseline.json`

## 隐私红线（必读）

下面任一项会让 PR 自动拒绝：

1. 提交真实聊天 jsonl（`data/raws/<persona>/full_*.jsonl` 必须 gitignore）
2. 提交真实姓名 / wxid_ / 邮箱 / 手机号在代码或测试 fixture 里
3. 提交 API key（gitleaks 会扫）
4. 用 `git add -f` 强加 `.cursor/plans/` / `.cursor/rules/` / `.secrets-patterns.local` / `evals/*.private.*`

如不小心提了，**不要 force push 改 history**，发 issue 联系 maintainer。

## Commit message

[Conventional Commits](https://www.conventionalcommits.org/) + **中文描述**：

```
feat: 新增 importer 抽象层
fix(agent): 修复 search_l1 工具的 top_k 边界
docs: 补充输入抽象层说明
refactor(distill): 重构 L5 三层选择器
```

type 必须是 `feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert` 之一，subject 中文。

## 行为准则

参见仓库根 [`CODE_OF_CONDUCT.md`](https://github.com/fate-rain/deepseek-memoir/blob/main/CODE_OF_CONDUCT.md)。
