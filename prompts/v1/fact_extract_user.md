以下是一段已蒸馏的会话摘要（L1 层），请从中抽取关于 p1=「{p1}」/ p2=「{p2}」的结构化事实。

{l1_context}

请按 system 里规定的 JSON schema 输出，最多 {max_facts} 条事实，confidence 低于 0.5 直接丢弃。无可抽事实时返回 `{{"facts": []}}`。

只输出 JSON，不要 markdown 代码块包装。
