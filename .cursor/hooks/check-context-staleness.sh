#!/usr/bin/env bash
# .cursor/hooks/check-context-staleness.sh
#
# 触发条件：agent 跑完 Shell 工具后（postToolUse + matcher=Shell）。
# 行为：仅当命令是成功的 `git commit`，且本次 commit 改了影响
#       .cursor/rules/project-context.mdc 描述内容的文件时，
#       通过 additional_context 把提醒注入回 agent 上下文。
# 永不阻塞、永不改文件；agent 自行决定是否更新规则。

set -euo pipefail

# hook 协议：必须消费 stdin
input=$(cat)

# 命令字符串可能放在 .tool_input.command 或 .command（不同版本）
cmd=$(printf '%s' "$input" | jq -r '(.tool_input.command // .command // "") | tostring' 2>/dev/null || true)

# 仅对 `git commit` 主命令族响应（排除 git commit-tree、git commit --help 之类的查询）
if ! [[ "$cmd" =~ (^|[[:space:];&|])git[[:space:]]+commit($|[[:space:]]) ]]; then
  echo '{}'
  exit 0
fi

# 退出码可能在 .tool_response.exit_code / .exit_code / .stdout 等字段；
# 不强求—— commit 失败时 HEAD 不变，下面的 reflog 检查会兜底。

repo_root=$(git rev-parse --show-toplevel 2>/dev/null || true)
if [[ -z "$repo_root" ]]; then
  echo '{}'
  exit 0
fi
cd "$repo_root"

# 兜底：reflog 顶上必须是一次 commit 操作（不是 reset / amend 失败 / 空操作）
last_action=$(git reflog -1 --format='%gs' 2>/dev/null || true)
if [[ "$last_action" != commit* ]]; then
  echo '{}'
  exit 0
fi

# 本次 commit 改动的文件
changed=$(git show --name-only --pretty=format: HEAD 2>/dev/null | sed '/^$/d' || true)
if [[ -z "$changed" ]]; then
  echo '{}'
  exit 0
fi

# 敏感路径白名单：影响 project-context.mdc 描述的内容
sensitive_re='^(analyzer/(agent|paths|client|distill|prompts|prompt_loader|store|storage|preprocess|facts|members|aggregate_cache)\.py|config/models\.yaml|requirements\.txt|web/package\.json|prompts/|server/(app|run|auth)\.py|scripts/[^/]+\.py$|README\.md|docs/ROADMAP\.md|\.gitignore)$'

hits=$(printf '%s\n' "$changed" | grep -E "$sensitive_re" || true)
if [[ -z "$hits" ]]; then
  echo '{}'
  exit 0
fi

# 注入提醒
hits_json=$(printf '%s\n' "$hits" | jq -R . | jq -s .)
jq -n --argjson files "$hits_json" '{
  additional_context: (
    "⚠️ 本次 commit 改动了可能影响 .cursor/rules/project-context.mdc 的文件：\n" +
    ($files | map("  - " + .) | join("\n")) +
    "\n\n请读取 .cursor/rules/project-context.mdc 比对：\n" +
    "  · agent 工具列表（analyzer/agent.py:TOOLS）\n" +
    "  · 目录结构与文件职责\n" +
    "  · 技术栈 / 依赖（requirements.txt, web/package.json）\n" +
    "  · 模型档位（config/models.yaml）\n" +
    "  · prompt 版本目录（prompts/）\n" +
    "  · data/ 产物清单\n" +
    "若有差异再做最小化修改；无差异则忽略此提醒。"
  )
}'
