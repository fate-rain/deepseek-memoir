#!/usr/bin/env bash
# sync_to_public.sh — 把当前私有仓 working tree 同步到 ../deepseek-memoir-public/（无 git history）
#
# 用法：
#   bash scripts/sync_to_public.sh             # dry-run（默认）
#   bash scripts/sync_to_public.sh --apply     # 真同步（覆盖 dst）
#   bash scripts/sync_to_public.sh --dst /tmp/deepseek-memoir  # 自定义目标
#
# 流程：
#   1. rsync 私有仓 → dst（排除 .git / .cursor / data / 真实 jsonl / docs/plans / *.private.* 等）
#   2. 用 sed 剥掉 config/personas.yaml 里的真名 persona 块（仅留 demo）
#   3. 跑严格扫描（O-1-2 三条 + .secrets-patterns.local 注入），任何命中即 abort
#
# 公开仓的所有 commit 都应该走这个脚本
# （永远不会直接在公开仓里改 / 永远不会从公开仓 pull 回私有仓）。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DEFAULT_DST="$(cd "$REPO_ROOT/.." && pwd)/deepseek-memoir-public"
APPLY=0
DST="$DEFAULT_DST"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --dst)   DST="$2"; shift 2 ;;
    --help|-h)
      sed -n '2,18p' "$0"
      exit 0
      ;;
    *) echo "未知参数 $1"; exit 2 ;;
  esac
done

echo "[sync] 源:  $REPO_ROOT"
echo "[sync] 目标: $DST"
echo "[sync] 模式: $([ $APPLY -eq 1 ] && echo 真执行 || echo dry-run)"

# rsync exclude 列表（与 .gitignore 不完全等价，更激进）
EXCLUDES=(
  --exclude=.git/
  --exclude=.venv/
  --exclude=venv/
  --exclude=__pycache__/
  --exclude=.pytest_cache/
  --exclude=.mypy_cache/
  --exclude=.ruff_cache/
  --exclude=.coverage
  --exclude=.coverage.*
  --exclude=htmlcov/
  --exclude=*.pyc
  --exclude=.DS_Store
  # 数据 / 快照 / 临时
  --exclude=data/
  --exclude=snapshots/
  --exclude=tmp/
  --exclude=evals/runs/
  # 隐私
  --exclude=.cursor/plans/
  --exclude=.cursor/rules/
  # 开发计划（含真名引用 / 真实 wxid 抽测记录 / 内部实现细节，不外发）
  # docs/ 的开源白名单以 mkdocs.yml nav 为准：index/concepts/CONFIG/usage/architecture/ops/contributing
  --exclude=docs/plans/
  --exclude=docs/superpowers/
  --exclude=*.private.*
  # 本机运维笔记 / 待办（含明文密钥、内网拓扑，*.local 被 gitignore 但 rsync 需显式排除）
  --exclude=*.local.md
  --exclude=.env
  --exclude=.env.local
  --exclude=.env.prod
  --exclude=.env.demo
  --exclude=.secrets-patterns.local
  # mkdocs 构建产物（含 STORAGE/ROADMAP 等私有文档的 HTML 渲染版，绝不外发）
  --exclude=site/
  # 编辑器 / 隔离工作区残留
  --exclude=.vscode/
  --exclude=.worktrees/
  # baked demo 里的 LLM 磁盘缓存 / 调用日志（含成本指标，不进公开仓）
  --exclude=examples/baked/*/llm_cache.duckdb
  --exclude=examples/baked/*/llm_calls.sqlite
  # 节点产物
  --exclude=web/node_modules/
  --exclude=web/dist/
  --exclude=web/.vite/
)

RSYNC_FLAGS=(-a --delete --human-readable)
if [[ $APPLY -eq 0 ]]; then
  RSYNC_FLAGS+=(--dry-run --itemize-changes)
fi

mkdir -p "$DST"
rsync "${RSYNC_FLAGS[@]}" "${EXCLUDES[@]}" "$REPO_ROOT/" "$DST/"

if [[ $APPLY -eq 0 ]]; then
  echo
  echo "[sync] dry-run 完成。加 --apply 真执行。"
  echo "       Phase 14 dry-run 节点：请人工 review 上面的 itemize-changes 清单。"
  exit 0
fi

echo
echo "[sync] === 后处理：清理 dst 残留 + 严格扫描 ==="

# rsync --delete 默认隐含 "protect excluded files from deletion"，所以 EXCLUDES
# 里加的私有文件即使 dst 已经有也不会自动清掉。--delete-excluded 又会把 .git/
# 一起 nuke 掉太危险。这里走显式删除路径，清掉 dst 已存在的私有残留
# （首次同步时 dst 若来自旧版本，可能带着这些文件）。
for stale in \
    "$DST/docs/plans" \
    "$DST/docs/superpowers" \
    "$DST/.cursor/plans" \
    "$DST/.cursor/rules" \
    "$DST/site" \
    "$DST/.vscode" \
    "$DST/.worktrees" \
    "$DST/.env" \
    "$DST/.env.local" \
    "$DST/.env.prod" \
    "$DST/.env.demo" \
    "$DST/.secrets-patterns.local"; do
  if [[ -e "$stale" ]]; then
    echo "[sync] 清掉 dst 残留: ${stale#$DST/}"
    rm -rf "$stale"
  fi
done

# 清掉 dst 根 + docs 下的本机笔记（*.local.md：DEPLOY-NOTES / TODO 等，含明文密钥）
while IFS= read -r -d '' f; do
  echo "[sync] 清掉 dst 本机笔记: ${f#$DST/}"
  rm -f "$f"
done < <(find "$DST" -maxdepth 2 -name '*.local.md' -not -path "$DST/.git/*" -print0 2>/dev/null)

# 兜底：examples/baked/*/ 下的 llm_cache / llm_calls 不该进公开仓
# （已加 .gitignore + rsync exclude，但旧 commit 误 add 过的不会自动消失，sync 时统一清）
while IFS= read -r -d '' f; do
  echo "[sync] 清掉 dst baked LLM 痕迹: ${f#$DST/}"
  rm -f "$f"
done < <(find "$DST/examples/baked" -type f \( -name 'llm_cache.duckdb' -o -name 'llm_calls.sqlite' \) -print0 2>/dev/null)

# persona registry 已从 config/personas.yaml 迁到 data/personas.sqlite
# （见 analyzer/personas_store.py）。真名 persona 元数据只落 data/，本就被上面
# EXCLUDES 的 data/ 排除项天然隔离，不会同步到 dst——因此无需再剥 yaml。
# 空库时 personas_store 硬编码兜底 demo，dst 首启首屏即示例对象，链路自洽。

# 严格扫描（任何命中即 abort）
echo
echo "[sync] === 公开仓 dst 严格扫描 ==="
cd "$DST"

# pattern：从私有仓 .secrets-patterns.local 读（若存在），加上通用 wxid / sk- 兜底
PATTERNS_FILE="$REPO_ROOT/.secrets-patterns.local"
if [[ -f "$PATTERNS_FILE" ]]; then
  if rg -i -f "$PATTERNS_FILE" --hidden -g '!.git' . ; then
    echo "::error::公开仓 dst 仍有真名命中（按 .secrets-patterns.local 模式）"
    exit 1
  fi
fi

# tests/ 与 docs/api/HTTP-API.md 只含虚构占位 wxid（wxid_owner/wxid_member/成雨-潘逸
# 等测试角色 + API schema 示例），随代码全文公开，故豁免通用 wxid/sk- 扫描。
# 真名/真实密钥仍由上面的 .secrets-patterns.local 扫描覆盖全路径（不豁免）。
if rg -i 'wxid_[a-z0-9]{5,}|sk-[a-zA-Z0-9]{20,}' --hidden \
     -g '!.git' -g '!.env.local.example' -g '!.env.example' \
     -g '!.github/workflows/secrets.yml' \
     -g '!.pre-commit-config.yaml' \
     -g '!scripts/sync_to_public.sh' -g '!.secrets-patterns.local.example' \
     -g '!tests/**' -g '!docs/api/HTTP-API.md' \
     . ; then
  echo "::error::公开仓 dst 仍有 wxid_xxxxx 或 sk- 通用 API key 命中"
  exit 1
fi

echo
echo "[sync] ✅ 同步完成，dst 严格扫描 0 命中。"
echo
echo "[sync] 下一步（首推公开仓）："
echo "  cd $DST"
echo "  git init && git branch -M main"
echo "  git add -A && git commit -m 'feat: 首次开源（M0+M1 完整）'"
echo "  git remote add origin git@github.com:fate-rain/deepseek-memoir.git"
echo "  git push -u origin main"
