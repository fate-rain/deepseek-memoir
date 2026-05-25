# 安全策略

## 支持版本

| 版本 | 是否支持安全更新 |
|------|----------------|
| `main`（pre-alpha） | ✅ |
| `v0.1.x` | ✅ |
| 旧版本 | ❌ |

## 报告漏洞

如果你发现了 `deepseek-memoir` 的安全漏洞，**请不要在公开 issue 中提交**。请通过以下两种方式之一私下联系维护者：

1. GitHub **Private Vulnerability Reporting**：在仓库 Security 页面点 "Report a vulnerability"
2. 邮件：（待 maintainer 在 README 顶部公开邮箱后填写）

我们会在 **3 个工作日内**回复，并在 **30 天内**给出修复或缓解方案。修复后会通过 GitHub Security Advisory 公开披露。

## 隐私 / 数据安全

`deepseek-memoir` 的核心承诺是**聊天数据物理不离开用户本机**。任何破坏这一承诺的行为都视为高严重性安全问题：

- ❌ 把用户的原始 jsonl / L1 摘要 / facts 上传到任何第三方服务（除明确告知的 LLM API 调用）
- ❌ 在错误信息 / 日志 / telemetry 中泄露真实聊天内容
- ❌ 把 API key、用户认证 token、auth.sqlite 内容打印到 stdout

如果你发现以上任一情况，请按 "报告漏洞" 流程提交。

## LLM 调用注意

- 默认所有 LLM 调用走 DeepSeek API；用户 prompt + 蒸馏结果都会被发送到 DeepSeek
- 用户应了解：选择不同 provider（`config/models.yaml` 改用 OpenAI / Anthropic / Gemini）会把数据发送到对应公司
- 项目本身不会主动收集 telemetry / 使用统计
- LiteLLM 的 `failure_callback` / `success_callback` 默认不启用；如启用必须经过明确文档化的用户同意

## 已知问题

- 主开发仓 `deep-weflow` 是 private 仓库，git history 含真实聊天数据片段；公开仓 `deepseek-memoir` 是零 history 镜像，**不含**任何真实数据 / 真名 / API key
- 详见 [`docs/ROADMAP-V2.md` §0 + §14](docs/ROADMAP-V2.md)

## 致谢

感谢所有负责任披露的安全研究人员。Hall of Fame 会在 1.0 发布时建立。
