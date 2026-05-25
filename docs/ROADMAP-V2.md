# DeepSeek Memoir · 演进路线图 V2（开源化）

> 本文为开源化执行清单，承接 [`ROADMAP.md`](ROADMAP.md)（V1）。V1 的 P0-P3 已基本落地（除 P3 部署线），V2 解决的是「从一个人的私人工具 → 任何人能 clone 跑通的开源项目」这一外壳跃迁。
>
> 维护节奏：完成一项就把"状态"改成 `done` 并留下指向 PR / commit 的链接。
>
> **V2 不动算法**，只动外壳 + 工程化 + 文档 + 输入抽象。V1 的核心壁垒（五层蒸馏 schema / persona 物理隔离 / 三视角 / DuckDB VSS / LiteLLM 抽象）一律保留。

---

## 0. 定位转变（一句话）

> **V1**：自家 mac + frp 内网穿透 + 两个固定用户的私人工具。
> **V2**：任何人 `git clone → make demo → 接入自己数据 → 自部署`，全程不需要联系作者。

边界：

- **本地优先不变**：不出云端 vector DB / 不上 SaaS / 不接入 hosted demo
- **核心壁垒（V1 §1）不动**：以「换通用框架重构」为名义的 PR 一律否
- **开源 ≠ 适合所有人**：导入聊天前必须双方知情，README 首屏 + Web 引导页都要劝退误用
- **不接受**「为了星标重做技术栈」

### 🧭 仓库分工心智模型（核心）

> **私有仓库 `deep-weflow` 是主开发仓**，承担**全部**日常开发 + V2 的 O0-O7 工程化改造（含 LICENSE / uv / docker / lint / 测试 / importer / 文档站源码 / 安全清理）。
>
> **公开仓库 `deepseek-memoir` 是私有仓的脱敏镜像**，**没有任何独立的工作内容**。rsync 是单向的 working tree 同步，O-1-3 / O-1-4 / O-1-5 描述的只是「同步规则 + 防漏网兜底」，不是"在新仓里再 cleanup 一次"。
>
> **为什么**：所有 V2 工程化改造（uv lockfile / ruff / pytest / Docker / Importer Protocol / pyproject 等）对私有仓自己的日常开发也是净收益；如果让私有仓继续用 90 年代风格而只在新仓做改造，等于"开发用旧版、发布用新版"，长期不可持续。
>
> **唯一例外**：`docs/internal/` 下的 V1 历史备忘（含真名实施细节）和 `.cursor/plans/` / `.cursor/rules/` 留在私有仓不进新仓——rsync 的 exclude 规则负责这一层过滤。

---

## 1. 关键决策记录

### 主决策（已拍板）

| 决策 | 选定 | 理由 |
|---|---|---|
| **D1 项目英文名** | **`deepseek-memoir`** | DeepSeek 驱动的"回忆录"——把聊天蒸馏成关系档案，名字本身就是 slogan。GitHub 全网 0 个同名 repo，user/org 全空，SEO 立即第一；同期否决名：`deep-chat`（撞 3.6K★ AI chatbot 组件库 + GitHub org 已被占）/ `deep-weflow`（绑死 WeFlow 导出工具） |
| **D2 License** | **AGPL-3.0** | 保护任何 SaaS fork 必须开源，与隐私优先理念契合 |
| **D3 国际化范围** | **仅中文** | 聊天本身是中文，prompts/evals 翻译成本过高，海外受众诉求弱 |

### 衍生决策（务实默认）

| 项 | 默认 | 备注 |
|---|---|---|
| Python 包布局 | 保持 `analyzer/` + `server/` + `web/` 三个顶级包 | 重命名 import 路径会牵动 80+ 文件，ROI 太低；项目名 `deepseek-memoir` 只作用在 Docker/README 字面 |
| AGPL 是否夹 CLA | 纯 AGPL，不留商业口子 | 社区信任度最高；未来真要商业化再 fork |
| 评估集策略 | 拆 `evals/golden.jsonl`（公开脱敏版）+ `evals/golden.private.jsonl`（gitignore） | CI 跑公开版做回归，私有版自己迭代 |
| 仓库模型 | 双仓库（私有 `deep-weflow` + 公开 `deepseek-memoir`，零 history 镜像） | 详见 O-1 |

---

## 2. 当前阻塞开源的硬伤

| # | 问题 | 影响 |
|---|---|---|
| H0 | ~~**DeepSeek API key 硬编码进 git history**~~ ✅ 2026-05-25 完全收尾 | 老 key revoke + `client.py` 兜底已删 + `.env.local` 占位化 |
| H1 | **完整聊天原文进过 git**（25MB jsonl，3 个 commit） | 必须用双仓库方案隔离，重写历史不可行 |
| H2 | 真名 / wxid / 公司邮箱散布在 commit message + diff + `.cursor/plans/` + 备忘 | 同 H1 |
| H3 | 无 LICENSE | 法律上仓库 "all rights reserved"，fork 即侵权 |
| H4 | 默认 persona 写死 `weiwei`、demo 数据缺失 | 第一印象就是私人对话碎片 |
| H5 | `run_pipeline.py` 强绑 WeFlow jsonl schema | 用别的导出工具的人完全跑不通 |
| H6 | 无任何测试 / lint / CI | 外部 PR 无法回归，维护成本爆炸 |
| H7 | 入门门槛高（pyenv + npm + DuckDB VSS + bge-m3 600MB + LiteLLM key + frp） | 没 docker + 没 demo 数据，30 分钟跑不通就走 |
| H8 | 文档（ROADMAP / STORAGE）是内部口吻，对外读者读不下去 | 没"产品介绍 / 概念图 / 截图" |
| H9 | 隐私 / 安全披露通道缺失 | 一旦 issue 区贴真聊天没流程引导 |

V2 的 O-1 / O0 / O1 / ... 按这 10 项倒推。

---

## 3. O-1 · 隐私清场 + 名字抢注（最紧急，立即做）

> 阻塞所有后续 O0-O7。预估 2-4 小时。

### O-1-(-1) · 抢注 `deepseek-memoir` 名字（5 分钟，独立于一切）

**为什么**：截至 2026-05-25 扫描，GitHub user/org / Docker Hub 命名空间下的 `deepseek-memoir` 全部空闲。一旦决策公开（哪怕在 V2 这份 ROADMAP 推到私有仓后），任何抢注者都能截胡。

**做什么**（每步 < 1 分钟）：

1. **GitHub** ✅ 2026-05-25 已注册 + 已 private：`github.com/fate-rain/deepseek-memoir`
   - 直到 **M1（W2 末）** CI 全绿 + 二次扫描 0 命中后再改 public
2. **Docker Hub**：**推迟到 O3-1 Dockerfile 落地时一起处理**，本期不抢注（个人 namespace `fate-rain` 即可承载，不需要额外抢 `deepseek-memoir` 命名空间）
3. （可选）**域名**：去 namecheap / 阿里云查 `deepseek-memoir.com` / `.dev` / `.app` 是否可注册，年费 ¥100-200，按需

**不做**：

- 不抢注 `deepseek-memoir` GitHub **org**（已有 `fate-rain/deepseek-memoir` 即可；org 等仓库做大后再升级）
- 不抢 Docker Hub 命名空间（推迟到 O3-1）
- 不抢注 PyPI 名（V2 不发 PyPI，见 §12）
- 不抢域名 / 商标：等 v0.2 稳定再说

**验收** ✅ 已通过：

- `github.com/fate-rain/deepseek-memoir` 可访问
- 可见性为 private

---

### O-1-0 · 立即吊销 DeepSeek API key ✅ done

**落地于 2026-05-25**。

**为什么**：老 key `sk-f5bf...ebd2` 硬编码进 [`analyzer/client.py`](../analyzer/client.py) 多个历史 commit。哪怕开源前重写历史，也必须假设已泄露——任何 clone 过仓库的人 / IDE 缓存 / 备份盘都能拿到。

**完成内容**：

- 老 key 在 DeepSeek 控制台已 revoke
- [`analyzer/client.py`](../analyzer/client.py) 删除 `os.environ.setdefault("DEEPSEEK_API_KEY", "sk-...")` 兜底 + 顺手删 `import os`（已无引用）
- 顶部 docstring fallback 顺序从「shell env > .env.local > 内置公开测试 key」改为两级
- [`.env.local`](../.env.local) 旧 key → 占位符 `sk-xxxx...`（待用户填入新生成的 key）
- [`.env.local.example`](../.env.local.example) 注释同步更新
- 工作树 `rg 'sk-[a-zA-Z0-9]{20,}'` 仅剩 `.env.local.example` 占位符 + `.cursor/plans/` 工程史（后者 O0-5 将整目录 gitignore）

**仍待人工处理**：去 DeepSeek 控制台生成新 key，写入 `.env.local`

---

### O-1-1 · 在私有仓库完成「O0 去个人化」提交 ✅ done (2026-05-25, commit 9aeed94)

> 这一步等价于本路线图 §4 O0 的全部内容。**全部 cleanup 在私有仓做完**（按 §0 心智模型，私有仓本身也受益），新仓 rsync 时只做 working tree 镜像，不再有额外的 cleanup 工作。

详见下文 §4。完成后在私有仓库正常 commit 一份「chore: O0 去个人化」作为分界点，**无需 force-push**，正常推到私有 origin 即可。

---

### O-1-2 · 严格扫描（每条命令 0 命中才能进 O-1-3） ✅ done (2026-05-25, dry-run + 实推前两次均 0 命中)

> Fork 此项目时把下面的 `<真名 1>|<真名 2>|<wxid 前缀>|<公司>` 占位符替换为你的实际敏感词清单。
>
> **私有仓内的扫描语义**：`docs/internal/`（V1 历史路线图等含真名内部备忘）由 rsync exclude，不进公开仓——所以私有仓扫描时需把它加进 exclude 列表。同理 `config/personas.yaml` 里 plan B 方案保留的真名 persona 块也允许命中（rsync 后由 `scripts/sync_to_public.sh` 用 sed 剥掉真名块）。

```bash
# 真名 / wxid / 公司（私有仓内扫描；docs/internal 与 personas.yaml 的真名 persona 块允许命中）
rg -i '<真名 1>|<真名 2>|wxid_[a-z0-9]+|<公司>|<员工 id>' \
   --hidden -g '!.git' -g '!.venv' -g '!data/' -g '!snapshots/' -g '!tmp/' -g '!evals/runs/' \
   -g '!docs/internal/' -g '!config/personas.yaml'

# API key
rg -i 'sk-[a-zA-Z0-9]{20,}' --hidden -g '!.git' -g '!.venv'

# .cursor/plans/ 应已 gitignored
git check-ignore -v .cursor/plans/<任意 plan 文件名>.plan.md
```

**最终 0 命中验收**在 Phase 14 rsync dry-run 后，扫描 `/tmp/deepseek-memoir/`（已脱掉 `docs/internal/` 与 personas.yaml 真名块）才有意义。

**验收**：前两条 0 命中；第三条返回 ignored。

---

### O-1-3 · 新建公开仓库 `deepseek-memoir`（零 history 镜像） ✅ done (2026-05-25, commit 07193abe / 142 files)

**为什么不能 `git filter-repo` 重写历史**（4 个理由，缺一不可）：

1. **GitHub 缓存永久存在**：force-push 后原 commit 仍可通过 SHA 访问数月乃至无限期，Google / Wayback 也会缓存
2. **fork 传染**：public 后任何人 clone / fork，原 SHA 永久驻留他们本地
3. **pattern 遗漏几乎不可避免**：68 个 commit + `.cursor/plans/` + 备忘 + 代码注释 + diff 内容，覆盖面太广
4. **commit hash 全变**：所有人需要重 clone，issue/PR 链接全断

**做什么**：

1. GitHub 上新建 `deepseek-memoir`，**不**勾选 README/LICENSE/gitignore（要完全空）
2. 在父目录做一份独立 clone（不在原仓库内操作）：

   ```bash
   cd /tmp
   rsync -a \
     --exclude='.git' \
     --exclude='data' \
     --exclude='.venv' \
     --exclude='snapshots' \
     --exclude='tmp' \
     --exclude='evals/runs' \
     --exclude='.cursor/plans' \
     --exclude='.cursor/rules' \
     --exclude='.env.local' \
     --exclude='*.private.*' \
     /Users/fate-rain/Development/deep-weflow/  deepseek-memoir/

   cd deepseek-memoir
   git init
   git config user.email "<你的个人邮箱>"
   git config user.name "<你的展示名>"

   git add -A
   git commit -m "chore: 项目初始公开发布"

   git branch -M main
   git remote add origin git@github.com:<你的 GH 用户名>/deepseek-memoir.git
   git push -u origin main
   ```

3. 可选：把 initial commit 拆成 5-10 个有逻辑的 squash commit（核心架构 / 离线流水线 / Web 后端 / 前端 / 认证 / 文档），完全在你掌控的脱敏工作树上跑，零隐私风险

**验收**：

```bash
cd /tmp/deepseek-memoir
# 全 history grep 真名 / API key 应为 0（把 <真名 1> 等占位符替换为你的实际敏感词）
git log --all -p -S '<真名 1>' | head -5
git log --all -p -S '<真名 2>' | head -5
git log --all -p -S 'wxid_' | head -5
git log --all -p -S '<公司>' | head -5
git log --all -p -S 'sk-' | head -5

# author 邮箱应仅为个人邮箱
git log --format='%ae' | sort -u
```

---

### O-1-4 · 防呆机制（写进公开仓库） ✅ done (2026-05-25, gitleaks + pattern-scan + real-names pre-commit hook)

**1. Pre-commit hook**（`.pre-commit-config.yaml`）：

```yaml
- repo: https://github.com/Yelp/detect-secrets
  hooks:
    - id: detect-secrets
- repo: local
  hooks:
    - id: check-real-names
      name: 真名扫描
      # pattern 通过 .secrets-patterns.local（被 gitignore，含真名）注入；
      # 公开仓 commit 时只看到通用 wxid_ + sk- 等不敏感 pattern
      entry: bash -c '! rg -i -f .secrets-patterns.local --hidden -g "!.git" || true; ! rg -i "wxid_[a-z0-9]+|sk-[a-zA-Z0-9]{20,}" --hidden -g "!.git"'
      language: system
```

**2. CI 严格扫描**（[Gitleaks](https://github.com/gitleaks/gitleaks) + 真名 rg）：任一命中 fail PR。

**3. `.gitignore` 永久封锁项**：

```gitignore
.cursor/plans/
.cursor/rules/
*.private.*
evals/golden.private.jsonl
data/raws/
.env.local
```

**4. 私有仓库 README 顶部加警告**（写给未来的自己）：

```markdown
⚠️ 这是 deep-weflow **私有**工作仓库
公开发布到 https://github.com/<user>/deepseek-memoir
同步前必跑 scripts/sync_to_public.sh，**绝不互通 git history**
```

---

### O-1-5 · 后续日常工作流

```
日常开发：永远在私有仓库 deep-weflow 里照旧——
  - 含真实 jsonl / 真名 evals / 公司邮箱无所谓（仓库永远 private）
  - 但工程化改造（uv / ruff / docker / importer / etc）都做在这里
  - 私有仓本身也享受 V2 全部工程红利

发布新版本 → 公开仓库：
  1. 私有仓库切到目标版本（必为已完成 O0 + 任意 O1-O5 改动）
  2. 跑 O-1-2 的脱敏扫描确认 0 命中
  3. rsync working tree 到 /tmp/deepseek-memoir/（同 O-1-3 的 exclude 清单）
     - exclude 关键项：.git / .cursor/plans / .cursor/rules / docs/internal /
                       data / .venv / snapshots / tmp / evals/runs / .env.local
  4. 在 /tmp/deepseek-memoir/ 里 git add / commit / push

新仓不做任何独立的清理：
  - 不在新仓改 prompts / 改代码 / 加 feature
  - 不在新仓维护文档（除非是"仅对外读者有用"的 README 顶部 / 演示截图，
    且这部分应该回流到私有仓 evangelism/ 目录由 rsync 同步）

绝不：
  - 在私有仓库 git remote add 公开仓库
  - 把公开仓库的 commit cherry-pick 回私有仓库（会污染 author 邮箱）
  - 在公开仓库的某个 commit 里出现私有仓库的 SHA
```

可写一个 `scripts/sync_to_public.sh`（**放在私有仓**，因为它操作的是私有仓 working tree → 新仓 rsync；公开仓不需要也不该有这个脚本）封装上面 4 步。

---

## 4. O0 · 准备阶段（去个人化，1-2 天）

> **全部在私有仓库 `deep-weflow` 内完成**，对应 §3 O-1-1。
> 这些改动不是"为开源临时套层马甲"，而是私有仓本身的工程化升级——LICENSE / uv / 默认 demo persona / 删兜底 key 都是正向清理，对私有仓日常使用零负面影响。

### O0-1 · 加 LICENSE 与 Community 文件骨架 ✅ done (2026-05-25)

**做什么**：

- 新增 `LICENSE`：[AGPL-3.0 全文](https://www.gnu.org/licenses/agpl-3.0.txt)
- 新增 `COPYRIGHT`：`Copyright (C) 2026 <作者名>` 简短头
- README 顶部加 badge：`License-AGPL_v3-blue`
- **不**给每个源文件加 SPDX 注释（社区做法，简化维护）

### O0-2 · 默认 persona 改成 demo ✅ done (2026-05-25)

**做什么**：

- 改 [`config/personas.yaml`](../config/personas.yaml)：
  ```yaml
  personas:
    demo:
      display_name: 示例对象
  default: demo
  ```
- `run_pipeline.py` 不带参数时打印「请先准备 `data/raws/demo/full_*.jsonl` 或参考 `docs/QUICKSTART.md` 跑 demo 数据」**不再静默 fallback 真名 persona**

### O0-3 · evals 拆两份 ✅ done (2026-05-25)

**做什么**：

- `evals/golden.jsonl` → 脱敏版（真名 → `示例对象A` / `示例对象B`，事件锚定改中性表述），进 git
- 原版 `mv evals/golden.jsonl evals/golden.private.jsonl`，进 `.gitignore`
- 改 [`scripts/eval.py`](../scripts/eval.py)：当存在 `golden.private.jsonl` 时优先用（本地迭代），CI 环境用 `golden.jsonl`

### O0-4 · 真名 / 公司扫除 ✅ done (2026-05-25)

**做什么**：

- 全仓 `rg -i -f .secrets-patterns.local '<真名 1>|<真名 2>|wxid_|<公司>|<员工 id>'` 命中清单逐项处理
- 已知热点：
  - [`docs/ROADMAP.md`](ROADMAP.md) 各 P 实施备忘里的真名 → `P1` / `P2` / `示例对象`
  - [`docs/STORAGE.md`](STORAGE.md) 中的数据示例 → 中性数字
  - [`README.md`](../README.md) 项目结构示例里的 `data/raws/weiwei/` → `data/raws/<persona>/`
  - 代码注释 / docstring 里的真名

### O0-5 · `.cursor/plans/` 与 `.cursor/rules/` 进 gitignore ✅ done (2026-05-25)

**为什么**：开发过程的 plan 文件含真名、工程史，对外读者无价值，对作者隐私不利。

**做什么**：

```gitignore
.cursor/plans/
.cursor/rules/
```

提示：rules 里有项目专属约定，公开仓库可单独维护一份脱敏版 `CONTRIBUTING.md` 替代。

### O0-6 · 删除 client.py 兜底 key ✅ done

**落地于 2026-05-25**（与 O-1-0 同批完成）。`analyzer/client.py` 当前 HEAD 已无任何 `setdefault` 兜底 key，缺 KEY 时由 LiteLLM 在调用处直接 raise。

**改动点**：新增 `LICENSE` / `COPYRIGHT`；改 `config/personas.yaml` / `evals/golden.jsonl`（拆分）/ `scripts/eval.py` / `analyzer/client.py` / `README.md` / `docs/ROADMAP.md` / `docs/STORAGE.md` / `.gitignore`

**验收**：

- `LICENSE` 存在
- O-1-2 的三条扫描全部 0 命中
- `python run_pipeline.py` 不带参数时报「请先准备 demo 数据」
- `pytest`（O1-3 落地后）全绿

---

## 5. O1 · 工程化基础（开源最低门槛，2-3 天）

### O1-1 · 依赖与构建工具链（uv + pyproject） ✅ done (2026-05-25)

**为什么**：`requirements.txt` 是 90 年代风格，无 lockfile / 无 metadata，外部贡献者 setup 30 分钟还在 debug 依赖。

**做什么**：

- `requirements.txt` → `pyproject.toml` + `uv.lock`
- Project metadata：`name = "deepseek-memoir"` / `version = "0.1.0"` / `requires-python = ">=3.11"` / `description / authors / urls / license`
- 前端：保留 `package.json`，加 `engines.node`，`package-lock.json` 纳入版本控制
- 保留 `requirements.txt` 作为过渡兼容 stub（指向 pyproject）
- **不**做 `[project.scripts]` 入口、**不**做 `pipx install` / `pip install deepseek-memoir`（理由见 §12）；用户继续以 `python run_pipeline.py` / `python server/run.py` / `make demo` 方式使用

**改动点**：新增 `pyproject.toml` / `uv.lock`；改 `requirements.txt`（兼容 stub）；`web/package-lock.json` 纳入 git

**验收**：

- 干净 venv 中 `uv sync` 30s 内完成
- `python run_pipeline.py --help` / `python server/run.py` 正常工作

---

### O1-2 · 代码质量门（ruff + mypy + pre-commit） ✅ done (2026-05-25)

**做什么**：

- **Python**：`ruff`（取代 black/isort/flake8）+ `mypy`
  - 全仓 ruff lint 必须 0 error
  - mypy 先松后紧：先把 `analyzer/storage.py` / `analyzer/paths.py` / `analyzer/client.py` / `analyzer/auth_store.py` 四个核心模块设为 strict
- **前端**：保留现有 ESLint，补 `prettier` + CI 跑 `tsc --noEmit`
- **Pre-commit**：`pre-commit` 框架（含 O-1-4 的 detect-secrets + 真名扫描）

**改动点**：新增 `.ruff.toml` / `mypy.ini` / `.pre-commit-config.yaml` / `.prettierrc`

**验收**：

- `ruff check .` 0 error
- `mypy analyzer/ server/` 0 error
- `pre-commit run --all-files` 全绿

---

### O1-3 · 单元测试（关键路径） ✅ done (2026-05-25, baseline 28% / 89 tests)

**为什么**：当前 0 测试，**核心壁垒（指纹 / 增量 / 原子写入 / 三档 role）无任何兜底**，外部 PR 无法回归。

**做什么**：

- 新增 `tests/`，`pytest` + `pytest-cov`
- 按 ROI 排序优先覆盖（关键 6 模块）：
  1. [`analyzer/preprocess.py:chunk_fingerprint`](../analyzer/preprocess.py) —— 指纹稳定性是 L1 缓存复用的命门
  2. [`analyzer/storage.py:atomic_write_*`](../analyzer/storage.py) —— 断电 / ctrl-c 模拟
  3. [`analyzer/aggregate_cache.py`](../analyzer/aggregate_cache.py) —— L2/L3/L4 入参 key / prompt_version 计算
  4. [`analyzer/members.py:load_members_from_jsonl`](../analyzer/members.py) —— 多 member 容错 + 私聊校验
  5. [`analyzer/auth_store.py`](../analyzer/auth_store.py) —— token sha256 / 三档 role guard
  6. [`analyzer/paths.py`](../analyzer/paths.py) —— `*_path(persona)` 路径函数化后边界
- **不**做 LLM 端到端测试（贵且不稳）；对 `client.py` 用 LiteLLM mock
- 覆盖率目标：**关键模块 ≥ 80%，全仓 ≥ 50%**

**改动点**：新增 `tests/{conftest.py, test_*.py}`、`pyproject.toml` 加 `[tool.pytest.ini_options]`

**验收**：

- `pytest` 全绿 ≤ 30s
- `pytest --cov=analyzer --cov-fail-under=25` 不挂（**baseline**，2026-05-25 实测 89 tests / 28%）
- **follow-up（v0.2 前抬到 50%）**：补 `test_distill.py`（mock LLM 测 L1-L5 happy path，distill.py 0% → 30%）+ `test_pipeline.py`（mock 各 step 测整体编排，pipeline.py 0% → 40%）+ `test_facts.py` / `test_episodes.py`（DuckDB in-memory + 时序事实写入，~20% → ~40%）

---

### O1-4 · CI（GitHub Actions） ✅ done (2026-05-25)

**做什么**：

- `.github/workflows/ci.yml`：
  - `lint` job：ruff + mypy
  - `test` job：pytest（Python 3.11 / 3.12 矩阵）
  - `frontend` job：npm ci + tsc + eslint + build
  - `secrets` job：gitleaks + 真名 rg
- `.github/workflows/release.yml`：tag `v*` → 自动构建 Docker image + GitHub Release notes（[release-please](https://github.com/googleapis/release-please) 自动 changelog）；**不**做 PyPI wheel
- `dependabot.yml`：每周扫 npm / pip 依赖

**改动点**：新增 `.github/workflows/{ci.yml,release.yml}` / `.github/dependabot.yml`

**验收**：

- PR 红绿状态明确，main badge 常绿
- `git tag v0.1.0-alpha && git push --tags` 自动生成 Release

---

### O1-5 · 贡献者通路 ✅ done (2026-05-25)

**做什么**：

- `CONTRIBUTING.md`：开发环境（uv sync + pre-commit install）/ 提交规范（沿用 V1 `.cursorrules` 的 conventional + 中文 subject）/ PR checklist（必跑 eval 对比）
- `CODE_OF_CONDUCT.md`：[Contributor Covenant 2.1](https://www.contributor-covenant.org/version/2/1/code_of_conduct/) 标准文
- `SECURITY.md`：详见 O5-1
- `.github/ISSUE_TEMPLATE/`：
  - `bug.yml`
  - `feature.yml`
  - `question.yml`
  - `privacy-leak-takedown.yml`（专门给"我在仓库里看到了自己的真聊天，求删"）
- `.github/PULL_REQUEST_TEMPLATE.md`：链接 ROADMAP / 跑过的 eval baseline 截图

**改动点**：新增 `CONTRIBUTING.md` / `CODE_OF_CONDUCT.md` / `SECURITY.md` / `.github/ISSUE_TEMPLATE/*.yml` / `.github/PULL_REQUEST_TEMPLATE.md`

**验收**：

- GitHub Insights → Community Standards **100%**

---

## 6. O2 · 输入抽象层（让别人能接入自己的数据，3-5 天）

> 决定开源能否真扩散。当前 [`analyzer/preprocess.py:load_messages`](../analyzer/preprocess.py) 直接吃 WeFlow `_type:"message"/"member"` jsonl，对所有非 WeFlow 用户完全不可用。

### O2-1 · Importer Protocol

**做什么**：

新增 `analyzer/importers/base.py`：

```python
class Importer(Protocol):
    name: str  # "weflow" / "wechat-pcdb" / "telegram-export" / "generic-jsonl"
    def detect(self, path: Path) -> bool: ...
    def load(self, path: Path) -> tuple[Header, Iterator[Message]]: ...

class Header(TypedDict):
    type: Literal["private", "group"]
    members: list[Member]
    source: str  # importer name

class Message(TypedDict):
    platform_message_id: str
    ts: int
    sender_id: str
    content: str  # 纯文本，引用 / 表情包 / 图片用占位符
    reply_to: str | None
```

### O2-2 · 参考实现（每个 ≤ 200 行）

- `analyzer/importers/weflow.py`：搬现有 `preprocess.py:load_messages` 进去（保持向后兼容）
- `analyzer/importers/generic_jsonl.py`：通用 schema 直读符合 `Message` TypedDict 的 jsonl
- **Bonus（v0.2）**：`wechat_pcdb.py`（微信 macOS/Windows 解密 sqlite，社区已有 wxbackup / wechat-dump，主仓库文档指向，**不自带解密代码**）

### O2-3 · CLI 切换

**做什么**：

- `run_pipeline.py` 加 `--importer auto`（默认走 `detect()` 自动匹配）/ `--importer generic-jsonl`（显式）
- 旧的 `weflow` importer 仍为默认 fallback

### O2-4 · 文档

**做什么**：

- 新增 `docs/IMPORTERS.md`：
  - 支持的导出工具表格
  - "如何为你的导出工具写一个 Importer" 100 行模板
  - generic-jsonl schema 字段说明

**不做**：

- **不**接入加密的 iMessage / WhatsApp 数据库（法律 + 工程量都太大，留给社区贡献）
- **不**在主仓库支持 WeChat 解密（涉及破解 / 灰色，由用户自己跑解密工具产出符合 generic-jsonl schema 的文件）

**改动点**：新增 `analyzer/importers/{base.py, weflow.py, generic_jsonl.py}`、`docs/IMPORTERS.md`；改 `analyzer/preprocess.py`（委派 importer）、`run_pipeline.py`（`--importer`）、`README.md`

**验收**：

- `python run_pipeline.py --persona demo --importer generic-jsonl examples/demo-conversation.jsonl` 能跑通
- 把 `weflow.py` mv 走后，`pytest` 不挂（说明真的解耦了）
- README 加「支持的输入格式」表格

---

## 7. O3 · 部署友好度（30 分钟跑通，2 天）

> 决定开源后留存率。当前 setup 需要 pyenv + npm + DuckDB VSS + bge-m3 600MB + LiteLLM key + frp，门槛劝退。

### O3-1 · Docker 一键启动

**做什么**：

- `Dockerfile`（多阶段：build → runtime）
  - 基础镜像 `python:3.11-slim`
  - 预下载 `BAAI/bge-m3` 模型到镜像（约 600MB；用户 `docker pull` 一次省掉首次启动 5 分钟）
  - 前端 `web/dist/` 已构建并 COPY 进镜像
- `docker-compose.yml`：单容器 `deepseek-memoir`，volume 挂 `./data` + `./prompts`，端口 `8787`
- `.env.example` 模板（DEEPSEEK_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY ...）
- `Makefile` 三条命令：`make demo` / `make up` / `make down`

**不做**：

- 不做 k8s helm chart（单机定位）
- 不做 GPU 镜像变体（bge-m3 CPU 够用）

**改动点**：新增 `Dockerfile` / `docker-compose.yml` / `.env.example` / `Makefile` / `.dockerignore`

**验收**：

- 全新 mac/linux 上 `git clone && cp .env.example .env && make demo` 5 分钟内浏览器打开 demo 对话页

---

### O3-2 · 配置统一收口（pydantic-settings）

**为什么**：当前运行期开关散落在 `analyzer/paths.py` 的 env 读取 + `config/*.yaml` + 模块级常量，外部用户不知道哪些可调。

**做什么**：

- 新增 `analyzer/config.py:Settings`（pydantic-settings 单例，模块级 `__getattr__` 懒加载，与 `client.py:MODEL_FAST` 同范式）
- 收口的 env 变量：
  - `WEFLOW_DATA_DIR` / `WEFLOW_PROMPT_VERSION` / `WEFLOW_DEFAULT_PERSONA`
  - `WEFLOW_BIND_HOST` / `WEFLOW_BIND_PORT` / `WEFLOW_CORS_ORIGINS`
  - `DEEPSEEK_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`
- 文档：`docs/CONFIG.md` 列出全部 env / 默认值 / 影响范围

**改动点**：新增 `analyzer/config.py` / `docs/CONFIG.md`；改 `analyzer/paths.py` / `analyzer/client.py` / `server/run.py`

**验收**：

- `rg "os.environ" analyzer/ server/` 仅在 `analyzer/config.py` 内出现

---

### O3-3 · Demo 数据集（一键体验）

**为什么**：开源最大隐性门槛——别人 clone 完看到 README 写"准备 jsonl"就走了。

**做什么**：

- 生成一份**完全虚构**的 demo 对话（约 500-1000 条，跨度 3 个月），存 `examples/demo-conversation.jsonl`
  - 来源：用 GPT/Claude 生成两个虚构人物（"张三" / "李四"）的日常聊天，覆盖事实查询 / 时间锚定 / 情感波动等场景
  - 手工审一遍确保无真实人物影射
  - 体积小（≤ 200KB）可进 git
- `make demo` 命令：复制 `examples/demo-conversation.jsonl` → `data/raws/demo/full_*.jsonl` → 跑 pipeline → 启 server
- README 顶部加 GIF：`make demo` 后浏览器打开 demo 对话页的 30 秒演示
- 配套 demo 评估集 `evals/golden.jsonl`（O0-3 已拆，这里补 demo 数据对应的题目，10-15 题即可）

**改动点**：新增 `examples/demo-conversation.jsonl` / `evals/golden.jsonl`（demo 版）/ README.gif

**验收**：

- 首次用户 `make demo` 后能直接看到跑通的 demo 视图，无需准备数据
- `examples/demo-conversation.jsonl` 不含任何真实人物 / 公司 / 私聊片段

---

## 8. O4 · 文档与示例（让人读完想试，3 天）

### O4-1 · README 重写（对外口吻）

**做什么**：

- 顶部：项目 logo + slogan + 1 句话定位 + 1 个 GIF + 3 个 badge（License / CI / Latest release）
- 内容结构：
  1. **是什么 / 不是什么**
  2. **演示**（GIF + 链接到 demo 视频）
  3. **快速开始**（`make demo` 一条命令）
  4. **核心架构图**（五层蒸馏 + 三视角 + 7 工具）
  5. **隐私边界**（🔴 红字警告：导入聊天前必须双方知情；本工具不为你处理法律责任）
  6. **与同类项目对比**（Mem0 / Letta / LlamaIndex Tree Summarize）
  7. **项目状态**（v0.1.0-alpha 标签）+ ROADMAP V2 链接
  8. **Sponsor / Contributor / License**

**改动点**：完全重写 `README.md`；新增 `docs/assets/demo.gif` + 架构图 SVG

---

### O4-2 · 文档站 + 演示站（mkdocs material · 自部署）

**为什么不上 GitHub Pages**：

- 国内访问慢 / 不稳定
- 想统一在自家 VPS（V1 P3 已有 frp + caddy 拓扑，复用同一台 VPS 同一份 caddy 多加一个 site block 即可）
- 域名 / 路径 / 缓存策略完全自主

**拓扑**：

```
访客 → docs.<your-domain>.com (caddy TLS) → /var/www/deepseek-memoir-docs/ (mkdocs build 产物)
访客 → demo.<your-domain>.com (caddy TLS) → 静态截图 + demo 视频 + 文档跳转
```

> 演示站只放截图 / GIF / 视频 / 架构说明，**不**起在线试用 playground（§12 边界仍生效，避免诱导上传真实聊天）。

**做什么**：

- 新增 `mkdocs.yml`（material 主题 + 中文 nav + search 插件）
- 章节：
  - **入门**：QUICKSTART / 概念（五层蒸馏白皮书，把 V1 §1 表格写成图）/ FAQ
  - **使用**：CONFIG / IMPORTERS / persona 管理 / 评估集
  - **架构**：STORAGE / AGENT_TOOLS / PROMPT_VERSIONING
  - **运维**：DEPLOY / BACKUP / MONITORING
  - **贡献**：CONTRIBUTING / TESTING / ROADMAP V2
- **构建与部署**：
  - 本地：`mkdocs serve` 实时预览（dev）
  - CI（GitHub Actions）：tag / main 推送后 `mkdocs build` → 静态产物 rsync 到 VPS `/var/www/deepseek-memoir-docs/`
  - SSH 凭据走 GitHub Secrets（`DOCS_DEPLOY_SSH_KEY` / `DOCS_DEPLOY_HOST` / `DOCS_DEPLOY_PATH`）
- **演示站**（`deploy/demo-site/`）：
  - 单页静态 HTML + 项目 logo + GIF + 架构图 + 文档站跳转 + GitHub 跳转
  - 同一份 CI workflow 一并部署到 `demo.<your-domain>.com`
- **VPS caddy site block**（不进仓库，写进 `docs/DEPLOY.md` 模板）：
  ```caddy
  docs.<your-domain>.com {
      root * /var/www/deepseek-memoir-docs
      file_server
      try_files {path} {path}/ /404.html
      header X-Robots-Tag "index, follow"  # 文档允许搜索引擎索引
  }

  demo.<your-domain>.com {
      root * /var/www/deepseek-memoir-demo
      file_server
      header X-Robots-Tag "index, follow"
  }
  ```

**改动点**：新增 `mkdocs.yml` / `docs/index.md` / `docs/concepts/` / `docs/usage/` / `docs/architecture/` / `docs/ops/` / `deploy/demo-site/index.html` / `.github/workflows/docs-deploy.yml`（rsync 到 VPS）；改 `docs/DEPLOY.md`（加 caddy site block 模板）

**不做**：

- 不上 GitHub Pages（理由见本节开头）
- 不做在线 playground / hosted demo（§12 边界）
- 不做多版本文档切换（mike 等插件，等 v0.3 再说）

---

### O4-3 · 内部 ROADMAP 归档

**做什么**：

- 现有 `docs/ROADMAP.md`（V1）→ `docs/internal/ROADMAP-v1-history.md`（保留所有实施备忘，作为工程史；归档前已被 O0-4 脱敏）
- 新的 `docs/ROADMAP.md` = **本 V2 文档**

**改动点**：mv `docs/ROADMAP.md` → `docs/internal/ROADMAP-v1-history.md`；mv `docs/ROADMAP-V2.md` → `docs/ROADMAP.md`

**验收**：

- 本地 `mkdocs serve` 跑通，nav 无死链
- push 到 main 后 GitHub Actions 自动 `mkdocs build` + rsync 到 VPS，1 分钟内 `https://docs.<your-domain>.com` 可访问
- `https://demo.<your-domain>.com` 单页可见 logo / GIF / 架构图 / 文档跳转，无在线试用入口
- README 三个 badge 全绿（License / CI / Latest release）

---

## 9. O5 · 隐私与安全（开源后必备的自我保护层，2 天）

### O5-1 · 安全披露通道

**做什么**：

- `SECURITY.md`：
  - 邮箱：`security@<域名>`（PGP key 链接，可选）
  - 哪些算"安全问题"：token 泄露 / cookie hijack / `auth.sqlite` 越权 / prompt injection 跨 persona
  - 24h 回复承诺，90 天 embargo
- 启用 GitHub **Private Vulnerability Reporting**

**改动点**：新增 `SECURITY.md`、GitHub Repo Settings → Security

---

### O5-2 · 数据脱敏工具

**为什么**：用户提 issue 时常会贴自己的真聊天片段做复现，需要一键脱敏工具。

**做什么**：

- 新增 `scripts/anonymize.py`：
  - 输入：jsonl / L1.jsonl / chat 历史 JSON
  - 行为：所有 `wxid_<id>` / 手机号 / 邮箱 / URL → hash 后缀的占位符；真名按 `members.json` → `P1` / `P2`
  - 输出：`*.anon.jsonl`
- 新增 `docs/REPORTING_BUGS.md`：要求贴日志前先跑一遍这个脚本

**改动点**：新增 `scripts/anonymize.py` / `docs/REPORTING_BUGS.md`

**验收**：

- 用真实 jsonl 跑 `anonymize.py`，输出文件 grep 真名 0 命中

---

### O5-3 · 引导页 / 首屏的隐私声明强化

**做什么**：

- README 顶部 + Web 引导页 + `python run_pipeline.py` 首次跑时，统一展示「双方知情同意」声明
- Web 引导页加 **checkbox：「我已与对方明确告知并取得同意」**，不勾不能进 demo
- 与 V1 P3-8 合规声明一脉相承，**开源后首屏地位提到最高**

**改动点**：改 `web/src/...`（引导页 checkbox）、改 `run_pipeline.py`（首次跑时打印声明 + 提示用户确认）、README 顶部段落

**验收**：

- 全新访客打开 web 首页 → 必须勾选才能进 demo

---

## 10. O6 · 国际化（已砍）

按 D3 决策，**仅中文**：

- 不做 `README.en.md` / `docs/en/`
- 不做 Web UI i18n
- 不做 prompts 翻译
- `SECURITY.md` / `LICENSE` 保持英文（国际通用）

---

## 11. O7 · 发布与社区（持续，3-5 天）

### O7-1 · v0.1.0-alpha 公开发布

**做什么**：

- GitHub Release notes（release-please 自动生成）
- 同时发：
  - Docker Hub：`docker pull fate-rain/deepseek-memoir`（O3-1 时一并注册命名空间）
  - **不**发 PyPI（理由见 §12）；用户必须 `git clone` 获取源码（与项目定位"自部署 / 改 prompt / 改 importer"完全契合）

### O7-2 · Demo 视频 / 截图

**做什么**：

- 3 分钟视频（B 站 / YouTube），展示：
  - `make demo` 全过程
  - 三视角对话切换
  - 工具调用展开（search_l1 / query_relation / get_fact）
  - admin 后台四 tab

### O7-3 · 首发渠道（按隐私敏感度递增）

**保守版**（推荐 v0.1.0）：

- V2EX `分享创造` 板块
- 即刻 / 月报
- 自己博客 + 朋友圈

**进阶版**（等 v0.2 + 100 stars 后）：

- Hacker News Show HN
- Product Hunt
- Reddit r/selfhosted

> **不**急于一次性大宣发——国内聊天数据隐私话题易被放大讨论，先小范围跑稳。

### O7-4 · 加入 awesome list

- [awesome-ai-agents](https://github.com/e2b-dev/awesome-ai-agents)
- [awesome-LLM-resources](https://github.com/WangRongsheng/awesome-LLM-resources)（中文 LLM 资源大全）
- [awesome-selfhosted](https://github.com/awesome-selfhosted/awesome-selfhosted) 的 `Personal dashboards` / `Communication - Custom Communications Systems`
- [awesome-chatgpt](https://github.com/humanloop/awesome-chatgpt)（DeepSeek 相关条目）

### O7-5 · Issue 标签 + Discussions

- 标签：`good-first-issue` / `help-wanted` / `importer` / `privacy` / `prompts` / `eval`
- Discussions 分三板块：Q&A / Show & Tell / Ideas

**不做**：

- **不**开放 hosted SaaS demo（违背 "数据不离机" 核心理念）
- **不**卖增值服务 / 不挂打赏（v1 前保持纯开源调性）

**验收**：

- v0.1.0-alpha 在 GitHub Release / Docker Hub 两处可下载
- 首发 1 周内收到 ≥ 3 个外部 issue 并全部回复

---

## 12. 不做的事（V2 补充边界，V1 §6 仍生效）

| 看起来该做 | 不做的理由 |
|---|---|
| 提供 hosted demo（VPS 跑 demo persona） | 哪怕 demo 数据虚构，也会让人误以为「上传自己 jsonl 试试」合理；与"数据不离机"冲突 |
| 接入 LangChain / LangGraph 重写 Agent | V1 §6 已说，开源不改这个决策 |
| 主仓库支持 WeChat 数据库解密 | 灰色 + 工程量大；让社区写独立工具产出 generic-jsonl |
| 做 plugin 市场（让人写"分析师"/"教练"角色） | persona 已是命名空间，"角色"是 chat 阶段的 system prompt 改写，不需要架构层 |
| 把 L5 文档质量评分公开化（领导力分 / 情商分） | 学界争议大，工具不站这种立场，避免 PR 撕逼 |
| 接受任何带真聊天数据的 PR / Issue | 强制走 `anonymize.py`，否则 maintainer 不接 |
| 用 `git filter-repo` 重写公开仓库历史 | 4 个理由见 O-1-3；只用双仓库零 history 方案 |
| 把 history 里的 commit message 也尝试公开 | 全部归档到私有仓库 `docs/internal/ROADMAP-v1-history.md`，公开仓库从 v0.1.0 起算 |
| 发布到 PyPI（`pip install deepseek-memoir`）+ entry-point CLI（`deepseek-memoir run ...`） | 项目定位是「自部署 + 改 prompt / 改 importer 的全栈应用」而非「import 进别人代码的库」；用 `pip install` 装一个还要 clone prompts/web/config/scripts 才能跑，反而误导用户。统一以 `git clone` + `make demo` / `docker compose up` 为唯一入口 |

---

## 13. 推进节奏

> **节奏调整记录（2026-05-25）**：原版假设 W0 末就把空架子公开仓 push 上去，再分别 W1/W2 补 O0/O1；现版改为「**私有仓内一次性做完 O0 + O1，最后一次 zero-history push**」——避免公开仓出现"先半成品再补 CI"的尴尬，首推即 production-ready first impression。M0 (公开仓零 history push) 与 M1 (CI 全绿) 在新节奏下基本合并到 W2 末。

```
W-1 (5 分钟) O-1-(-1) ✅ 已完成（2026-05-25 抢注 GitHub repo `fate-rain/deepseek-memoir` 并设 private）
             Docker Hub 推迟到 O3-1 处理

W0 (0.5 天)  O-1-0 ✅ + O-1-2 严格扫描
             吊销 key 已完成；走 O-1-2 三条扫描命令拿到全工作树命中清单
             ⚠️ 阻塞所有后续 O0-O7

W1 (1-2 天)  O0 私有仓改造（对应 O-1-1）
             LICENSE + personas.yaml(加 demo) + evals 拆 .private +
             代码 7 文件真名清除 + .cursor/plans/+rules/ 脱离 git

W2 (3-4 天)  O1 工程化基础
             uv + ruff + mypy + pytest(7 模块,覆盖率 25% baseline，目标 50%) + CI + community files
             末端跑 O-1-3 + O-1-4：rsync zero-history push 公开仓 → M0+M1 双达成

W3 (5 天)    O2 输入抽象
             Importer Protocol + weflow.py + generic_jsonl.py + IMPORTERS.md

W4 (2 天)    O3 部署友好
             Dockerfile + docker-compose + Makefile + pydantic-settings + demo 数据

W5 (3 天)    O4 文档（README 重写 + mkdocs 站 VPS 自部署 + 演示站 + ROADMAP V1 归档）
             O6 国际化（已砍，无工作量）

W6 (2 天)    O5 隐私安全
             SECURITY + anonymize.py + 引导页强制勾选

W7 (3-5 天)  O7 发布
             v0.1.0-alpha + Docker Hub + Demo 视频 + 首发宣发

W8+          收 issue / 迭代 / 准备 v0.2（按社区反馈定优先级）
```

### 关键里程碑

- **M-1（W-1 末）** ✅ 2026-05-25：`deepseek-memoir` 名字在 GitHub 抢注完成（`github.com/fate-rain/deepseek-memoir`，已 private）；Docker Hub 推迟到 O3-1 一起做
- **M0+M1（W2 末，合并）** ✅ 2026-05-25：私有仓完成 O0+O1 → `scripts/sync_to_public.sh --apply` 剥真名 + 严格扫描 + zero-history push 到公开仓 `deepseek-memoir`（commit `07193abe`，142 文件 / 2.1MB，仍 private）。CI workflows / 三 badge / community files / pytest 28% / pre-commit 11 hook 就位；首推即 production-ready，可改 public（用户决定时机）。
- **M2（W4 末）**：干净 mac/linux 上 `git clone && make demo` 5 分钟跑通
- **M3（W7）**：v0.1.0-alpha 发布——GitHub Release + Docker Hub 两处可下载，文档站 / 演示站可访问

---

## 14. 风险与对策

| 风险 | 对策 |
|---|---|
| 开源后有人导入真聊天再公开 issue 贴日志，把当事人卷入 | README 红字 + `anonymize.py` + ISSUE_TEMPLATE 强制勾选 / SECURITY.md 私下渠道 |
| 国内 ICP 备案 / 数据合规审查（如果有人部署成公开服务） | AGPL 反向施压（任何公开部署必须开源），README 明示用户自己承担合规责任 |
| WeFlow 项目方对 "deep-weflow" 名字提异议 | D1 改名 `deepseek-memoir` 已规避 |
| DeepSeek 官方对 "deepseek-memoir" 名字提异议（商标风险） | 实际风险低（已有 1721★ 的 `deepseek-rag-chatbot` 等大量第三方 `deepseek-*` 项目活跃多年未被找麻烦）；若真发生，README 改名 + 公开仓库 rename + 通知社区即可（`deepseek-memoir` 仓库内代码 / 数据路径硬编码极少，改名成本低） |
| 维护人手不足，issue 堆积 | `good-first-issue` 引导社区做 Importer / 文档；CI 严格挡住低质量 PR |
| evals/golden.jsonl 脱敏后题目失真，公开版无法表征真实质量 | 拆 public / private 两份评估集，CI 跑 public、自己迭代用 private |
| 公开仓库 push 后发现仍有真名 / API key 漏网 | 公开仓库**改 private** → 删仓库 → 重新走 O-1-3（这就是为什么 W0 末的 M0 只 private push） |
| 私有仓库 git history 在公司云盘 / 备份盘里被同事 / 公司基础设施看到 | 假设已发生；DeepSeek key 必须吊销；真名 / 聊天原文存量风险由你自己承担（不在本路线图范围） |
| 心智模型走样：把私有仓当"老仓库"放弃维护，所有工程化改造跑去新仓做 | §0 的「仓库分工心智模型」明示：私有仓是主开发仓，新仓只是脱敏镜像。所有 O0-O7 改动都在私有仓发生；新仓没有任何独立工作 |
| 私有仓 `.env.local` 在 O-1-0 后被改成占位符，导致 pipeline 跑不起来 | O-1-0 完成后立即填入**新生成**的 DeepSeek key 到私有仓 `.env.local`（私有仓本来就 gitignore 这个文件，不会泄露） |

---

## 15. 与 V1 ROADMAP 的关系

- V1 **核心壁垒**（§1）→ 全部保留，V2 不动算法
- V1 **P0-1 ~ P0-6**（评估集 / 多视角 / 增量化 / DuckDB VSS / 存储兜底 / raws 归位）→ ✅ 全部已落地
- V1 **P1-1 ~ P1-5**（LLM 抽象 / Prompt 版本 / Facts / Planner / persona）→ ✅ 已落地（P1-4 partial）
- V1 **P2-1 ~ P2-2**（episodes / Web/移动端）→ ✅ 已落地
- V1 **P2-3 / P2-4**（定时增量 / admin 后台）→ ⏳ 留给 v0.2 或社区
- V1 **P3 上线部署**（mac + frp）→ 拆为两条：
  - **私人部署线**（你自己用）：继续走 V1 P3，写进 `docs/internal/PRIVATE-DEPLOY.md`
  - **公共部署线**（外部用户用）：本 V2 O3 Docker，写进 `docs/DEPLOY.md`

---

## 附录 · 文件改动一览

| 阶段 | 主要新增 / 修改文件 |
|---|---|
| O-1 | `scripts/sync_to_public.sh`（**私有仓**：私有 → 新仓单向 rsync 封装）/ `.pre-commit-config.yaml` / `.github/workflows/secrets.yml` / `.gitignore`（封锁项） |
| O0 | 新增 `LICENSE` / `COPYRIGHT`；改 `config/personas.yaml` / `evals/golden.jsonl`（拆分）/ `scripts/eval.py` / `analyzer/client.py`（删兜底 key）/ `README.md` / `docs/ROADMAP.md` / `docs/STORAGE.md` / `.gitignore` |
| O1 | 新增 `pyproject.toml` / `uv.lock` / `.ruff.toml` / `mypy.ini` / `tests/` / `.github/workflows/{ci,release}.yml` / `.github/dependabot.yml` / `CONTRIBUTING.md` / `CODE_OF_CONDUCT.md` / `.github/ISSUE_TEMPLATE/*.yml` / `.github/PULL_REQUEST_TEMPLATE.md` |
| O2 | 新增 `analyzer/importers/{base,weflow,generic_jsonl}.py` / `docs/IMPORTERS.md`；改 `analyzer/preprocess.py` / `run_pipeline.py` |
| O3 | 新增 `Dockerfile` / `docker-compose.yml` / `Makefile` / `.env.example` / `.dockerignore` / `analyzer/config.py` / `docs/CONFIG.md` / `examples/demo-conversation.jsonl`；改 `analyzer/paths.py` / `analyzer/client.py` / `server/run.py` |
| O4 | 完全重写 `README.md`；新增 `mkdocs.yml` / `docs/{index,concepts,usage,architecture,ops}/*.md` / `deploy/demo-site/index.html` / `.github/workflows/docs-deploy.yml`（VPS rsync）；改 `docs/DEPLOY.md`（caddy site block 模板）；mv `docs/ROADMAP.md` → `docs/internal/ROADMAP-v1-history.md`；mv `docs/ROADMAP-V2.md` → `docs/ROADMAP.md` |
| O5 | 新增 `SECURITY.md` / `scripts/anonymize.py` / `docs/REPORTING_BUGS.md`；改 `web/src/`（引导页 checkbox）/ `run_pipeline.py`（首次跑时打印授权声明） |
| O7 | 配置 GitHub Repo（topics / Discussions / **不用 Pages**）；准备 demo 视频；首发宣发文案（不进仓库） |
