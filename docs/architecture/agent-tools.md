# Agent 工具

在线 chat agent 由 7 个工具组成。L5 档案常驻 system prompt（命中 DeepSeek 上下文缓存），所有原始消息 / 长期事实只在工具调用时按需取证。

实现入口：[`analyzer/agent.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/agent.py) 的 `TOOLS` 数组 + `stream_chat()` dispatcher。

## 工具总览

| 工具 | 输入 | 输出 | 适用场景 |
|---|---|---|---|
| `search_l1` | `query: str` / `top_k: int=8` | top-k L1 摘要 + chunk_id | 语义检索"我们什么时候聊过 X" |
| `query_sql` | `sql: str` | DuckDB query 结果（list of dict） | 统计类（"上个月对方发了多少条消息" / "凌晨 2 点的对话占比"） |
| `get_window` | `date: str` / `before: int=15` / `after: int=15` | 该时间点前后 N 条原始消息 | 时间锚定（"上周三发生了什么"） |
| `get_month_profile` | `month: str`（YYYY-MM） | 该月的 L3 月度画像 JSON | 月级聚合提问 |
| `get_week_profile` | `week: str`（YYYY-Www） | 该周的 L2 周报 JSON | 周级聚合（精度高于 month） |
| `get_fact` | `key: str` | 长期事实值 + confidence + source_chunk_id | 查特定事实（"对方喜欢的导演是谁"） |
| `list_facts` | `prefix: str?` | 全部 / 前缀匹配的 fact key 列表 | "可用 fact 有哪些" / 模型自检 |

## 调用示例（用户视角）

```
用户："对方上周三跟我说的新工作具体是什么公司？"

agent thinking: 时间锚定 + 事实交叉
→ tool: get_window(date="2026-05-21", before=20, after=20)
→ 拿到原始消息片段，识别出"阿里巴巴 / 数据平台组"
→ tool: get_fact(key="party.new_job.company")
→ confidence=0.9, value="阿里巴巴", source_chunk_id=2845
agent: "对方上周三告诉你的是阿里巴巴数据平台组，他在 5 月 21 日傍晚提到的（chunk #2845）..."
```

## 工具 schema 契约

每个工具在 `TOOLS` 数组里都有完整 OpenAI tool schema：

```python
{
    "type": "function",
    "function": {
        "name": "search_l1",
        "description": "...",
        "parameters": {
            "type": "object",
            "properties": {...},
            "required": [...]
        }
    }
}
```

dispatcher 在 [`agent.py:stream_chat`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/agent.py) 按 `name` 路由，所有工具都**必须传 `persona=` 关键字**。

## 并发与锁

L1 蒸馏走 `ThreadPoolExecutor` 并发，chat 期间 `search_l1` / `query_sql` / `get_window` 都会撞 DuckDB 同一连接。统一用 `_read_lock` 串行化，避免抢游标。详见 `agent.py:_read_lock`。

## 新增工具

1. 写 Python 函数（必须接 `persona: str` 关键字参数）
2. 在 `TOOLS` 数组里加 OpenAI tool schema
3. 在 `stream_chat()` 的 dispatcher 里加 `if tool_name == "your_tool"` 分支
4. **必须**附 [eval 题](../usage/evals.md) 验证模型能正确调用

禁止绕开 `TOOLS` 数组 / dispatcher 自己改 `litellm.completion` 调用。
