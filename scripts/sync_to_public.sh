#!/usr/bin/env bash
# sync_to_public.sh — 把当前私有仓 working tree 同步到 ../deepseek-memoir-public/（无 git history）
#
# 用法：
#   bash scripts/sync_to_public.sh             # dry-run（默认）
#   bash scripts/sync_to_public.sh --apply     # 真同步（覆盖 dst）
#   bash scripts/sync_to_public.sh --dst /tmp/deepseek-memoir  # 自定义目标
#
# 流程：
#   1. rsync 私有仓 → dst（排除 .git / .cursor / data / 真实 jsonl / docs/internal / *.private.* 等）
#   2. 用 sed 剥掉 config/personas.yaml 里的真名 persona 块（仅留 demo）
#   3. 跑严格扫描（O-1-2 三条 + .secrets-patterns.local 注入），任何命中即 abort
#
# 这个脚本是 ROADMAP-V2 §3 O-1-3 + O-1-4 的执行入口；公开仓的所有 commit
# 都应该走这个脚本（永远不会直接在公开仓里改 / 永远不会从公开仓 pull 回私有仓）。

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
  --exclude=docs/internal/
  --exclude=*.private.*
  --exclude=.env.local
  --exclude=.secrets-patterns.local
  # 私有工程史（含双仓决策 / 本机绝对路径 / 内部时间线，不应外发）
  --exclude=docs/ROADMAP-V2.md
  # 内部存储手册（含本机数据规模 / 成本估算 / 内部版本号 P1-x，开发自用）
  --exclude=docs/STORAGE.md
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
echo "[sync] === 后处理：清理 dst 残留 + 剥真名 persona 块 + 严格扫描 ==="

# rsync --delete 默认隐含 "protect excluded files from deletion"，所以 EXCLUDES
# 里加的私有文件即使 dst 已经有也不会自动清掉。--delete-excluded 又会把 .git/
# 一起 nuke 掉太危险。这里走显式删除路径，仅清掉私有仓内部文档残留。
for stale in \
    "$DST/docs/ROADMAP-V2.md" \
    "$DST/docs/STORAGE.md" \
    "$DST/docs/internal" \
    "$DST/.cursor/plans" \
    "$DST/.cursor/rules"; do
  if [[ -e "$stale" ]]; then
    echo "[sync] 清掉 dst 残留: ${stale#$DST/}"
    rm -rf "$stale"
  fi
done

# 兜底：examples/baked/*/ 下的 llm_cache / llm_calls 不该进公开仓
# （已加 .gitignore，但旧 commit 误 add 过的不会自动消失，sync 时统一清）
while IFS= read -r -d '' f; do
  echo "[sync] 清掉 dst baked LLM 痕迹: ${f#$DST/}"
  rm -f "$f"
done < <(find "$DST/examples/baked" -type f \( -name 'llm_cache.duckdb' -o -name 'llm_calls.sqlite' \) -print0 2>/dev/null)

# 把 personas.yaml 里的真名 persona 块剥掉（保留 demo）。
PERSONAS_YAML="$DST/config/personas.yaml"
# 候选 python 链：venv → miniforge → brew/usr/local → system
# 不能光看 -x（dangling symlink 也算 executable），要 functional test：能 import yaml。
PY_BIN=""
for cand in \
    "$REPO_ROOT/.venv/bin/python3" \
    "$HOME/miniforge3/bin/python3" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3 2>/dev/null)"; do
  if [[ -n "$cand" ]] && "$cand" -c "import yaml" >/dev/null 2>&1; then
    PY_BIN="$cand"
    break
  fi
done
if [[ -z "$PY_BIN" ]]; then
  echo "[sync] ERROR: 找不到带 pyyaml 的 python3。请先 \`pip install pyyaml\`。"
  exit 1
fi
echo "[sync] 用 python: $PY_BIN"
if [[ -f "$PERSONAS_YAML" ]]; then
  "$PY_BIN" - "$PERSONAS_YAML" <<'PY'
import sys, re, yaml
p = sys.argv[1]
with open(p, encoding="utf-8") as f:
    data = yaml.safe_load(f)
keep = {"demo"}
data["personas"] = {k: v for k, v in (data.get("personas") or {}).items() if k in keep}
data["default"] = "demo"
with open(p, "w", encoding="utf-8") as f:
    yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
print(f"[sync] 剥真名后 personas.yaml: {list(data['personas'])} default={data['default']}")
PY
fi

# 严格扫描（任何命中即 abort，已剥真名后这里应该 0 命中）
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

if rg -i 'wxid_[a-z0-9]{5,}|sk-[a-zA-Z0-9]{20,}' --hidden \
     -g '!.git' -g '!.env.local.example' -g '!.env.example' \
     -g '!.github/workflows/secrets.yml' \
     -g '!.pre-commit-config.yaml' -g '!docs/ROADMAP-V2.md' \
     -g '!scripts/sync_to_public.sh' -g '!.secrets-patterns.local.example' \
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
