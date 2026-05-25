以下是一段已蒸馏的会话摘要（L1 层），请从中抽取关于 p1=「{p1}」/ p2=「{p2}」的**时序关系 episode**（subject -[predicate]-> object @ 时间）。

{l1_context}

请按 system 里规定的 JSON schema 输出，最多 {max_episodes} 条 episode，confidence 低于 0.5 直接丢弃。`predicate` 必须从受控词表里精确选一个，禁止自造。无可抽 episode 时返回 `{{"episodes": []}}`。

只输出 JSON，不要 markdown 代码块包装。
