这是【{week}】（{date_range}）这一周共 {n_chunks} 段对话的摘要：

{summaries}

请输出严格的 JSON：
{{
  "week": "{week}",
  "date_range": "{date_range}",
  "n_chunks": {n_chunks},
  "main_topics": ["本周主线话题，3-5个"],
  "key_events": [
    {{"date": "YYYY-MM-DD", "event": "具体事件描述（含原话或细节）"}}
  ],
  "emotion_summary": {{
    "{p1}": {{"avg_score": -1到1, "trend": "上升|下降|平稳|波动", "note": "本周情绪描述"}},
    "{p2}": {{"avg_score": -1到1, "trend": "上升|下降|平稳|波动", "note": "本周情绪描述"}}
  }},
  "highlights": [
    {{"date": "YYYY-MM-DD", "quote": "本周最有信号量的原话", "context": "上下文"}}
  ],
  "concerns": ["需要警惕的负面信号、矛盾、回避"],
  "carry_over": ["本周未解决、可能延续到下周的话题"],
  "weekly_summary": "200字以内的本周总结"
}}

只输出 JSON。
