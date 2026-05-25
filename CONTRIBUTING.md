# 贡献指南 / Contributing

感谢你愿意贡献 `deepseek-memoir`！

> **隐私优先**：本项目处理的是高度敏感的私聊数据。任何 PR 都必须保证不把真实聊天 / 真名 / API key 提交进 git。请先读完本指南再动手。

## 1. 开发环境

```bash
git clone https://github.com/fate-rain/deepseek-memoir.git
cd deepseek-memoir

# 创建 venv + 装依赖（含 dev 工具）
uv sync --extra dev

# 安装 pre-commit 钩子（强烈推荐）
uv run pre-commit install

# 准备本地真名扫描（仅当你要在自己的私聊数据上跑流水线）
cp .secrets-patterns.local.example .secrets-patterns.local
# 在 .secrets-patterns.local 里逐行填你的真名 / wxid 前缀 / 公司词

# 前端（可选）
cd web && npm ci
```

可选：参考 `.env.local.example` 在仓库根新建 `.env.local`，填入 `DEEPSEEK_API_KEY` 等。

## 2. 跑测试 / Lint / Format

```bash
uv run pytest                      # 跑全部测试（含覆盖率门槛 25%）
uv run ruff check --fix .          # 修可自动 fix 的 lint
uv run ruff format .               # 一次性 format
uv run mypy analyzer/              # 类型检查
uv run pre-commit run --all-files  # 一次跑齐所有 hook
```

CI 在 PR 上会跑 lint + 跨 Python 版本测试 + 前端 build + gitleaks + 真名扫描。

## 3. Commit message

遵循 [Conventional Commits](https://www.conventionalcommits.org/) + **中文描述**：

```
feat: 新增 importer 抽象层
fix(agent): 修复 search_l1 工具的 top_k 边界
docs: 补充 ROADMAP-V2 §6 输入抽象层
refactor(distill): 重构 L5 三层选择器
test: 补充 distill 模块单元测试
chore: 升级依赖
```

`type` 必须是 `feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert` 之一，subject 用中文，全角句号不要写。

## 4. 改 prompt / 架构必须附 eval diff

任何会影响 LLM 输出语义的 PR（改 prompt、改 distill schema、加新工具、改 system prompt 模板等）必须附 `evals/baseline.json` 改动前后的对比：

```bash
uv run python scripts/eval.py --baseline --rejudge evals/baseline.json
```

把 baseline 文件改动一并 commit 进 PR。

## 5. 隐私红线（必读）

下面任何一项都会让 PR 被自动拒绝：

1. 提交了真实聊天 jsonl（`data/raws/<persona>/full_*.jsonl` 必须 gitignore）
2. 提交了真实姓名 / 微信 wxid_ / 邮箱 / 手机号在代码或测试 fixture 里
3. 提交了 API key（gitleaks 会扫）
4. 把 `.cursor/plans/`、`.cursor/rules/`、`.secrets-patterns.local`、`evals/*.private.*` 这些 gitignored 文件用 `git add -f` 强加进来

如果不小心提了，**不要 force push 改 history**，发 issue 联系 maintainer。

## 6. PR 流程

1. Fork 仓库
2. 建 feature branch：`git checkout -b feat/your-feature`
3. 写代码 + 测试，本地跑 `uv run pre-commit run --all-files` 全绿
4. push + 开 PR，模板里把 ROADMAP-V2 对应章节 / issue 编号填上
5. Review 至少一轮，CI 全绿后 squash merge

## 7. ROADMAP 与里程碑

`docs/ROADMAP-V2.md` 是开发执行清单。优先认领标 `pending` 且属于当前里程碑（M0 → M3）的项；超出当前里程碑的 PR 会被建议拆小。

## 8. 行为准则

请参见 [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)。
