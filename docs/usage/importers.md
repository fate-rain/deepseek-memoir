# 导入数据

> **当前只支持 [WeFlow](https://github.com/fate-rain/WeFlow) 导出的 jsonl 格式**。
> 输入抽象层（O2）已设计但**推迟**。

## WeFlow jsonl schema

每行一个 JSON 对象，三种 `_type`：

```jsonl
{"_type": "meta", "type": "private", "members": ["wxid_abc", "wxid_def"]}
{"_type": "member", "id": "wxid_abc", "name": "张三", "avatar": "..."}
{"_type": "member", "id": "wxid_def", "name": "李四", "avatar": "..."}
{"_type": "message", "msg_id": 123, "ts": 1716700000, "sender_id": "wxid_abc", "content": "你好", "reply_to": null}
{"_type": "message", "msg_id": 124, "ts": 1716700050, "sender_id": "wxid_def", "content": "嗨", "reply_to": 123}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `_type` | str | `meta` / `member` / `message` |
| `type`（meta） | str | `private` / `group`（当前仅支持 private） |
| `members`（meta） | list[str] | 参与者 id 列表 |
| `id`（member） | str | sender_id 唯一标识（如 wxid_xxx） |
| `name`（member） | str | 显示名 |
| `msg_id`（message） | int / str | 消息全局唯一 id（用于 `reply_to` 关联） |
| `ts`（message） | int | unix 秒 |
| `sender_id`（message） | str | 必须在 `members` 中 |
| `content`（message） | str | 纯文本；图片 / 表情 / 引用按 WeFlow 约定的占位符 |
| `reply_to`（message） | int / str / null | 引用的 `msg_id` |

解析入口：[`analyzer/preprocess.py:load_messages`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/preprocess.py)。

## 放在哪

```
data/raws/<persona>/
├── full_2026-05-26.jsonl        # 唯一参与 pipeline 的全量
├── test_<日期>.jsonl            # 仅 --allow-test 才读
└── archive/                     # 被 merge 替换掉的旧 full + 历次增量
```

## 增量合并

```bash
python scripts/merge_raws.py myproject incr_2026-05-26.jsonl --apply
```

`merge_raws.py` 会把 `full_*.jsonl` + `incr_*.jsonl` 按 `msg_id` 去重合并成新的 `full_<日期>.jsonl`，旧 full 与 incr 自动归到 `archive/`。

## 接其他平台？

短期请自己用任意工具把数据转换为上述 WeFlow schema，落到 `data/raws/<persona>/full_*.jsonl`。

长期方案（O2 阶段）：

- 抽象 `Importer` Protocol（`detect()` / `load()` 双方法）
- 内置 `weflow` / `generic_jsonl` 两个参考实现
- 社区贡献 `whatsapp` / `telegram` / `imessage` / `wechat_pcdb` 等

启动条件：有第二个 importer 真实需求，或 WeFlow 停止维护 / 导出格式发生 breaking change。
