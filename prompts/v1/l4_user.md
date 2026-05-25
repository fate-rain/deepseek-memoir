这是【{quarter}】（{date_range}）共 {n_months} 个月的月度画像：

{months}

请输出严格的 JSON：
{{
  "quarter": "{quarter}",
  "date_range": "{date_range}",
  "n_months": {n_months},
  "phase": "本季度所处的关系阶段（试探期/升温期/平稳期/低谷期/恢复期/...）",
  "phase_shift": "本季度是否发生阶段切换；若是，描述触发因素；若否，写'无切换'",
  "main_arc": "本季度关系发展主线（150字内，体现季度内的演进而非简单罗列）",
  "key_milestones": [
    {{"date": "YYYY-MM-DD 或 YYYY-MM", "milestone": "里程碑事件", "impact": "对关系的长期影响"}}
  ],
  "person_evolutions": {{
    "{p1}": {{
      "trajectory": "本季度的行为/态度变化轨迹（100字内）",
      "key_concerns": ["本季度核心关注/焦虑"]
    }},
    "{p2}": {{
      "trajectory": "本季度的行为/态度变化轨迹（100字内）",
      "key_concerns": ["本季度核心关注/焦虑"]
    }}
  }},
  "interaction_summary": {{
    "frequency": "互动频率描述（高/中/低 + 月间变化）",
    "depth": "对话深度（浅聊|生活分享|情感深交|实质规划）",
    "balance": "主动性平衡描述",
    "notable_patterns": ["本季度新出现或固化的互动模式"]
  }},
  "emotional_trajectory": "本季度双方情感弧线（200字内，含拐点）",
  "key_quotes": [
    {{"date": "YYYY-MM", "who": "...", "text": "原话或代表性表述", "why": "为什么标志性"}}
  ],
  "resolved_in_quarter": [
    {{"item": "本季内被解决/兑现的此前未决议题",
      "resolved_date": "YYYY-MM-DD 或 YYYY-MM",
      "resolution": "如何被解决的（含具体动作）"}}
  ],
  "unresolved_at_eoq": ["季末仍未解决/搁置的议题"],
  "quarter_summary": "400字以内本季度总结，覆盖关系状态、关键事件、走向"
}}

只输出 JSON。
