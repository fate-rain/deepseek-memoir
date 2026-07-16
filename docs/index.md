# deepseek-memoir

> **DeepSeek 驱动的本地化关系档案系统** —— 把几十万条聊天蒸馏成结构化档案，
> 让 AI 拥有全局视野后再对话；数据物理留在本机，不进任何云端 vector DB。

## 这是什么

一套自部署的全栈工具：

- **离线五层蒸馏（L1→L5）**：跨数十万条聊天逐级聚合成结构化关系档案
- **在线 chat agent**：把 L5 档案常驻 system prompt，由 DeepSeek-V4-Pro 思考模式 + 10 个 tool use 工具按需取证
- **本地优先**：原始 jsonl / 所有产物 / DuckDB / SQLite 留在 `data/`，仅 LLM 推理走外部 API

## 从哪里开始

<div class="grid cards" markdown>

- :material-rocket-launch: **[5 分钟跑通](concepts/quickstart.md)** — `make demo` 一条命令体验
- :material-layers: **[五层蒸馏白皮书](concepts/five-layer-distillation.md)** — L1→L5 的 schema 与设计动机
- :material-cog: **[配置参考](CONFIG.md)** — 全部 env 单一事实源
- :material-tools: **[Agent 工具](architecture/agent-tools.md)** — 10 个 tool use 工具的契约
- :material-reply-all: **[回复助手](architecture/reply-assist.md)** — 实时候选 + 军师参谋工作台
- :material-handshake: **[贡献指南](contributing.md)** — 开发环境 + commit 规范

</div>

## 项目状态

`v0.1.0-alpha`

License：[AGPL-3.0-or-later](https://www.gnu.org/licenses/agpl-3.0)
