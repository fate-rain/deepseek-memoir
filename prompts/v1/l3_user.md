这是【{month}】共 {n_weeks} 周的周报：

{weeks}

请输出严格的 JSON：
{{
  "month": "{month}",
  "phase": "本月所处的关系阶段判断（如：试探期/升温期/平稳期/低谷期/恢复期）",
  "phase_evidence": "判断依据（引用具体事件）",
  "main_threads": [
    {{"thread": "贯穿本月的话题/事件线", "evolution": "如何演进的"}}
  ],
  "key_milestones": [
    {{"date": "YYYY-MM-DD", "milestone": "里程碑事件", "impact": "对关系的影响"}}
  ],
  "person_profiles": {{
    "{p1}": {{"behavior": "本月行为特征", "concerns": "本月关注/焦虑的事", "shifts": "对比上月的变化"}},
    "{p2}": {{"behavior": "本月行为特征", "concerns": "本月关注/焦虑的事", "shifts": "对比上月的变化"}}
  }},
  "interaction_metrics": {{
    "active_days": "本月活跃天数估算",
    "initiator_balance": "谁更主动（描述+比例估算）",
    "depth": "对话深度描述（浅聊|生活分享|情感深交|实质规划）"
  }},
  "emotional_arc": "本月情感曲线描述（200字内）",
  "resolved_in_month": [
    {{"item": "本月内被解决/兑现的此前未决议题（如承诺/计划/答应送的礼物/约定的见面）",
      "resolved_date": "YYYY-MM-DD",
      "resolution": "如何被解决的（含原话或具体动作）"}}
  ],
  "unresolved_at_eom": ["月末仍未解决的议题"],
  "month_summary": "300字以内本月总结"
}}

只输出 JSON。
