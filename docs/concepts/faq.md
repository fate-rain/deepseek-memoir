# 常见问题

## Q：为什么不接 LangChain / LlamaIndex / Letta / Mem0？

五层蒸馏 schema + 三视角 + persona 物理隔离是**核心壁垒**，通用框架的扁平 KV / 记忆抽象无法承载结构化字段（`events / signals / unresolved / phase_evidence / emotional_arc`）。

## Q：能跑别的 LLM 吗？

可以。所有 LLM 调用走 [LiteLLM](https://github.com/BerriAI/litellm)，模型档位定义在 [`config/models.yaml`](https://github.com/fate-rain/deepseek-memoir/blob/main/config/models.yaml)：

```yaml
fast: deepseek/deepseek-v4-flash   # 改成 openai/gpt-4o-mini / anthropic/claude-haiku 等
pro:  deepseek/deepseek-v4-pro     # 改成 anthropic/claude-opus-4-5 等
```

对应 API key 填进 `.env.local`，LiteLLM 按 provider 前缀自动取。

## Q：能完全离线吗？

可以。把 `config/models.yaml` 改成 `ollama/qwen2.5:32b` / `vllm/...` 等本地推理 endpoint。Embedding（默认 `BAAI/bge-base-zh-v1.5`）本身就是本地跑。

## Q：原始 jsonl 长什么样？

WeFlow 导出格式，每行一个 JSON 对象，关键字段：

```json
{"_type": "message", "msg_id": 123, "ts": 1716700000, "sender_id": "wxid_abc", "content": "你好", "reply_to": null}
{"_type": "member", "id": "wxid_abc", "name": "张三", "avatar": "..."}
{"_type": "meta", "type": "private", "members": ["wxid_abc", "wxid_def"]}
```

完整 schema 见 [`analyzer/preprocess.py:load_messages`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/preprocess.py)。

## Q：能接 WhatsApp / Telegram / iMessage 导出吗？

目前**只支持 WeFlow jsonl**，详见 [导入数据](../usage/importers.md)。
输入抽象层（O2）已设计但**推迟**，有第二个 importer 需求或 WeFlow 停止维护时再启动。

## Q：multi-persona 怎么用？

`persona` 是数据命名空间，例如 `myproject` / `another` 各自独立目录 `data/personas/<id>/`。
跑流水线：

```bash
python run_pipeline.py --persona myproject
python run_pipeline.py --persona another
```

切换 persona 详见 [persona 管理](../usage/persona.md)。

## Q：怎么删一个 persona？

```bash
rm -rf data/personas/myproject data/raws/myproject
```

一句话搞定，无任何跨 persona 残留（含 `facts.duckdb` / `llm_cache.duckdb` / `llm_calls.sqlite`）。

## Q：成本？

20 万条规模约 ¥15-25 离线 + 每次对话 ¥0.05-0.2，详见 [README 成本预估](../index.md#项目状态)。

## Q：能商业部署吗？

License 是 AGPL-3.0：任何对外部署都必须开源你的修改。如需闭源商业化，需另谈授权。
