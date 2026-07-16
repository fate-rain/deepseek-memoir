"""回复助手快路径：在一条 server SSE 连接内订阅 WeFlow push/messages，
对方来消息→静默防抖→pull 近 X 小时窗口→按 depth 生成候选→下发。零常驻。

一条 SSE 订阅 WeFlow 全局流，按 sessionId 多路复用：逐 talker 各自防抖，会话态一人一份。

事件协议（每个事件都是 dict，由 app.py 包成 `data: <json>` 下发）：
- {"type": "ready", "depth": str, "window_hours": float,
   "sessions": [{"talker": str, "persona": str, "display_name": str, "head": str,
                 "branches": [{"id": str, "title": str, "direction": str, "risk": str, "thread": str}, ...]}, ...]}
   # head=当前 HEAD 分支 id；branches=断连/刷新后恢复的分支集合（含各自累积 thread）
- {"type": "message", "talker": str, "text": str, "timestamp": int|None, "rawid": str|None}  # 对方一条消息一到就实时下发，逐条一个气泡
- {"type": "thinking", "talker": str, "turn_id": int}   # 防抖触发、LLM 开跑前的占位，让「正在生成候选…」立刻可见
- {"type": "suggestions", "talker": str, "items": [{text,tone,why}], "coach": str, "depth": str, "window_hours": float, "turn_id": int, "history_id": int?}  # talker 标识会话、turn_id 供前端按轮填回；history_id 为历史归档行 id（写库成功才带，供复制上报）
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx

from analyzer.agent import (
    REPLY_DEPTHS,
    analyze_scene,
    stream_analyze_scene,
    stream_suggest_proactive_openers,
    stream_suggest_replies,
    stream_suggest_replies_with_tools,
    suggest_proactive_openers,
    suggest_replies,
    suggest_replies_with_tools,
)
from analyzer.config import settings
from analyzer.importer_weflow import parse_sse_event, pull_recent_window
from analyzer.paths import reply_session_path
from analyzer.storage import atomic_write_json

from . import reply_history

_MAX_WINDOW_HOURS = 168.0  # 一周封顶，防误传超大值
_MAX_REPLY_ITEMS = 8  # 候选条数封顶，防误传超大值拖慢/超 token


def resolve_depth(query_depth: str | None) -> str:
    """query ?depth= > settings.reply_depth > 'l5'；非白名单一律回退 l5。"""
    for cand in (query_depth, settings.reply_depth):
        if cand in REPLY_DEPTHS:
            return cand
    return "l5"


def resolve_window_hours(query_hours: float | None) -> float:
    """query ?hours= > settings.reply_window_hours；非正数 / None 回退 env。clamp 到 (0.1, 168]。"""
    h = query_hours if (query_hours and query_hours > 0) else settings.reply_window_hours
    return max(0.1, min(float(h), _MAX_WINDOW_HOURS))


def resolve_max_items(query_n: int | None) -> int:
    """query ?n= > settings.reply_max_items；非正数 / None 回退 env。clamp 到 [1, 8]。"""
    n = query_n if (query_n and query_n > 0) else settings.reply_max_items
    return max(1, min(int(n), _MAX_REPLY_ITEMS))


def format_route_directive(route: dict | None) -> str:
    """把路线 dict 拼成喂给下游生成器的一句指令；无路线 → 空串。"""
    if not route:
        return ""
    title = str(route.get("title") or "").strip()
    direction = str(route.get("direction") or "").strip()
    risk = str(route.get("risk") or "").strip()
    if not title and not direction:
        return ""
    head = f"【{title}】：{direction}" if title else direction
    return f"{head}（注意：{risk}）" if risk else head


def compose_directive(goal: str, route: dict | None) -> str:
    """把长期目标（北极星）与本轮战术路线拼成一段作战指令；都空 → 空串。

    goal 非空 → 顶一行【我的长期目标】；route 非空 → 续一行【本轮战术】。
    """
    lines: list[str] = []
    goal = (goal or "").strip()
    if goal:
        lines.append(f"【我的长期目标】{goal}（接下来的判读与候选都要服务这个目标）")
    tactic = format_route_directive(route)
    if tactic:
        lines.append(f"【本轮战术】{tactic}")
    return "\n".join(lines)


def build_suggestion_events(
    persona: str,
    talker: str,
    *,
    depth: str = "l5",
    window_hours: float | None = None,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
    turn_id: int = 0,
) -> list[dict]:
    """执行一次「pull 近 X 小时窗口 + 按 depth 生成候选」，组装成 SSE 事件列表；无候选返回 []。"""
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    # 最新一条来自我方（我已抢先回过）→ 不给「回我自己的话」的候选，转「军师点评 + 接话」：
    # 复用主动起话头生成器，让助手别因我方收尾就彻底沉默（L2）。
    # WeFlow SSE 只推对方消息，但 pull 窗口含双向，故 rows[-1] 可能是我方。
    self_tail = bool(window and owner and window[-1].get("sender") == owner)
    if self_tail:
        result = suggest_proactive_openers(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "followup"
    elif depth == "tools":
        result = suggest_replies_with_tools(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "reply"
    else:
        result = suggest_replies(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            depth=depth,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "reply"
    items = result.get("items") or []
    if not items:
        return []
    events: list[dict] = []
    if not self_tail:  # 我方收尾时没有对方新消息可回显
        latest = window[-1] if window else {}
        events.append(
            {
                "type": "incoming",
                "text": (latest.get("content") or ""),
                "timestamp": latest.get("timestamp"),
                "turn_id": turn_id,
            }
        )
    events.append(
        {
            "type": "suggestions",
            "items": items,
            "coach": result.get("coach") or "",
            "depth": depth,
            "window_hours": hours,
            "turn_id": turn_id,
            "kind": kind,
        }
    )
    return events


def _tag_events(gen: Iterator[dict], talker: str, turn_id: int) -> Iterator[dict]:
    """把子生成器的每个事件打上 talker + turn_id 后转发；返回子生成器的最终 return 值。"""
    while True:
        try:
            ev = next(gen)
        except StopIteration as stop:
            return stop.value
        yield {**ev, "talker": talker, "turn_id": turn_id}


def stream_suggestion_events(
    persona: str,
    talker: str,
    *,
    depth: str = "l5",
    window_hours: float | None = None,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
    turn_id: int = 0,
) -> Iterator[dict]:
    """流式版 build_suggestion_events：pull 近窗口 + 按 depth/self_tail 选流式生成器，
    逐个透出过程事件（打 talker+turn_id），最后 `return` {items, coach, kind}。

    self_tail（我方收尾）→ 主动接话（followup）；depth==tools → 工具取证流；
    否则快/准档增量冒候选。无 L5 / 空窗口 → items 空。
    """
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    self_tail = bool(window and owner and window[-1].get("sender") == owner)
    if self_tail:
        gen = stream_suggest_proactive_openers(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "followup"
    elif depth == "tools":
        gen = stream_suggest_replies_with_tools(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "reply"
    else:
        gen = stream_suggest_replies(
            window,
            owner_id=owner,
            persona=persona,
            max_items=max_items,
            depth=depth,
            prior_thread=prior_thread,
            route_directive=route_directive,
        )
        kind = "reply"
    result = yield from _tag_events(gen, talker, turn_id)
    result = result or {}
    return {"items": result.get("items") or [], "coach": result.get("coach") or "", "kind": kind}


def build_opener(
    persona: str,
    talker: str,
    *,
    window_hours: float | None = None,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> dict:
    """一次性：pull 近窗口 + 调主动发起生成器，返回 {coach, items}。"""
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    result = suggest_proactive_openers(
        window,
        owner_id=owner,
        persona=persona,
        max_items=max_items,
        prior_thread=prior_thread,
        route_directive=route_directive,
    )
    return {"coach": result.get("coach") or "", "items": result.get("items") or []}


def build_analysis(
    persona: str,
    talker: str,
    *,
    window_hours: float | None = None,
    max_routes: int = 3,
    goal: str = "",
) -> dict:
    """一次性：pull 近窗口 + 全场景深度分析（取证+思考），返回 {analysis, routes}。"""
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    return analyze_scene(window, owner_id=owner, persona=persona, max_routes=max_routes, goal=goal)


def stream_opener_events(
    persona: str,
    talker: str,
    *,
    window_hours: float | None = None,
    max_items: int = 3,
    prior_thread: str = "",
    route_directive: str = "",
) -> Iterator[dict]:
    """流式版 build_opener：透出思考流 + 候选渐进，末尾 record_turn(mode=opener) 并下发
    收尾 `suggestions` 事件（带 history_id）。供 /opener SSE 端点直接封装。
    """
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    result = yield from stream_suggest_proactive_openers(
        window,
        owner_id=owner,
        persona=persona,
        max_items=max_items,
        prior_thread=prior_thread,
        route_directive=route_directive,
    )
    result = result or {}
    items = result.get("items") or []
    coach = result.get("coach") or ""
    payload: dict = {
        "type": "suggestions",
        "talker": talker,
        "items": items,
        "coach": coach,
        "kind": "opener",
    }
    if items:
        hid = reply_history.record_turn(
            persona,
            talker,
            mode="opener",
            items=items,
            coach=coach,
            created_at=time.time(),
        )
        if hid is not None:
            payload["history_id"] = hid
    yield payload


def stream_analysis_events(
    persona: str,
    talker: str,
    *,
    window_hours: float | None = None,
    max_routes: int = 3,
    goal: str = "",
) -> Iterator[dict]:
    """流式版 build_analysis：透出取证 + 思考过程，末尾下发收尾 `analysis` 事件
    （含 analysis + routes）。与现状一致：深度分析不落库。供 /analyze SSE 端点封装。
    """
    hours = resolve_window_hours(window_hours)
    owner, window = pull_recent_window(
        settings.weflow_api_base,
        settings.weflow_api_token,
        talker,
        window_seconds=int(hours * 3600),
        limit=settings.reply_window_limit,
    )
    result = yield from stream_analyze_scene(
        window,
        owner_id=owner,
        persona=persona,
        max_routes=max_routes,
        goal=goal,
    )
    result = result or {}
    yield {
        "type": "analysis",
        "talker": talker,
        "analysis": result.get("analysis") or {"read": "", "signals": [], "pitfalls": []},
        "routes": result.get("routes") or [],
    }


_REPLY_SESSION_VERSION = 2
_MAIN_BRANCH = "main"


def _new_branch(*, title: str = "", direction: str = "", risk: str = "", thread: str = "") -> dict:
    """一条分支的扁平结构：战略身份（title/direction/risk）+ 它自己的军师主线 thread。"""
    return {"title": title, "direction": direction, "risk": risk, "thread": thread}


@dataclass
class _SessionState:
    """单个 talker 的会话态（多路复用时一人一份）。"""

    persona: str
    talker: str
    pending: int = 0
    last_event_at: float = 0.0
    turn_seq: int = 0  # 全局单调，仅生成器推进
    head: str = _MAIN_BRANCH
    branches: dict[str, dict] = field(default_factory=lambda: {_MAIN_BRANCH: _new_branch()})
    goal: str = ""  # 用户设定的长期目标（北极星），与分支正交


def _fresh_state() -> tuple[str, int, dict[str, dict], str]:
    """缺失 / 损坏 / 换号时的兜底：只有一条空 main 分支、空目标。"""
    return _MAIN_BRANCH, 0, {_MAIN_BRANCH: _new_branch()}, ""


def load_session(
    persona: str, talker: str, window_hours: float
) -> tuple[str, int, dict[str, dict], str]:
    """载回某 talker 的持久化分支态，返回 (head, turn_seq, branches, goal)。

    自愈：缺失 / 损坏 / 字段异常 / 对方换号 → _fresh_state()。
    迁移：version==1（单 thread）→ 落成 main 分支。
    守卫：距上次更新超 window_hours（整份陈旧）→ 清空所有分支 thread，
         但保留分支身份 + head + turn_seq（id 单调）。
    goal 是用户长期意图、与陈旧守卫无关，恒按原值读回（缺失→""）。
    head 指向不存在的分支 → 回落 main。永远保证含 main。
    """
    path = reply_session_path(persona)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _fresh_state()
    if not isinstance(data, dict) or data.get("talker") != talker:
        return _fresh_state()
    goal = str(data.get("goal") or "")
    try:
        turn_seq = int(data.get("turn_seq") or 0)
    except (TypeError, ValueError):
        turn_seq = 0
    try:
        updated_at = float(data.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        updated_at = 0.0
    stale = time.time() - updated_at > window_hours * 3600

    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    if version < 2:  # v1 → 迁移
        thread = "" if stale else str(data.get("thread") or "")
        return _MAIN_BRANCH, turn_seq, {_MAIN_BRANCH: _new_branch(thread=thread)}, goal

    branches: dict[str, dict] = {}
    raw = data.get("branches")
    if not isinstance(raw, list):
        raw = []
    for b in raw:
        if not isinstance(b, dict):
            continue
        bid = str(b.get("id") or "").strip()
        if not bid:
            continue
        branches[bid] = _new_branch(
            title=str(b.get("title") or ""),
            direction=str(b.get("direction") or ""),
            risk=str(b.get("risk") or ""),
            thread="" if stale else str(b.get("thread") or ""),
        )
    branches.setdefault(_MAIN_BRANCH, _new_branch())
    head = str(data.get("head") or _MAIN_BRANCH)
    if head not in branches:
        head = _MAIN_BRANCH
    return head, turn_seq, branches, goal


def save_session(
    persona: str,
    talker: str,
    *,
    head: str,
    turn_seq: int,
    branches: dict[str, dict],
    goal: str = "",
) -> None:
    """原子写回分支态（per-persona 各写各文件）。branches: {id: {title,direction,risk,thread}}。"""
    atomic_write_json(
        reply_session_path(persona),
        {
            "version": _REPLY_SESSION_VERSION,
            "talker": talker,
            "head": head,
            "turn_seq": turn_seq,
            "branches": [{"id": bid, **b} for bid, b in branches.items()],
            "goal": goal,
            "updated_at": time.time(),
        },
    )


def set_goal(persona: str, talker: str, goal: str, window_hours: float) -> str:
    """设置 / 清除（空串）某 talker 的长期目标，保留分支态原样，返回落盘后的 goal。"""
    head, turn_seq, branches, _old = load_session(persona, talker, window_hours)
    goal = (goal or "").strip()
    save_session(persona, talker, head=head, turn_seq=turn_seq, branches=branches, goal=goal)
    return goal


def select_branch(persona: str, talker: str, route: dict | None, window_hours: float) -> str:
    """checkout / 新建分支并落盘，返回新的 head。

    route=None → checkout 回 main（不删任何分支）。
    route 的 id 命中已有分支 → 只切 HEAD（保留其已累积 thread）。
    未命中 → 用 route 的 title/direction/risk 新建分支再 checkout。
    """
    head, turn_seq, branches, goal = load_session(persona, talker, window_hours)
    if route is None:
        head = _MAIN_BRANCH
    else:
        bid = str(route.get("id") or "").strip() or _MAIN_BRANCH
        if bid not in branches:
            branches[bid] = _new_branch(
                title=str(route.get("title") or ""),
                direction=str(route.get("direction") or ""),
                risk=str(route.get("risk") or ""),
            )
        head = bid
    save_session(persona, talker, head=head, turn_seq=turn_seq, branches=branches, goal=goal)
    return head


def _route_message(
    states: dict[str, _SessionState], ev: dict, seen: set[str], now: float
) -> dict | None:
    """把一条 push 事件路由到对应 talker 的会话态：命中则 pending+1、刷新 last_event_at，
    并返回一条可立刻下发的 `message` 事件（对方消息实时显示）。

    非 message.new / 未知 talker / 重复 rawid → 返回 None（不计数）。rawid 去重（全局 seen）。
    """
    if not ev or ev.get("event") != "message.new":
        return None
    sid = ev.get("sessionId")
    if sid is None:
        return None
    st = states.get(sid)
    if st is None:
        return None
    rawid = ev.get("rawid")
    if rawid and rawid in seen:
        return None
    if rawid:
        seen.add(rawid)
    st.pending += 1
    st.last_event_at = now
    return {
        "type": "message",
        "talker": sid,
        "text": str(ev.get("content") or ""),
        "timestamp": ev.get("timestamp"),
        "rawid": rawid,
    }


def _due_talkers(states: dict[str, _SessionState], now: float, idle: float) -> list[str]:
    """返回「有积压且已静默够久」的 talker 列表（逐 talker 各自防抖）。"""
    return [t for t, st in states.items() if st.pending > 0 and now - st.last_event_at >= idle]


def stream_reply_suggestions(
    sessions: list[tuple[str, str, str]],
    *,
    depth: str = "l5",
    window_hours: float | None = None,
    max_items: int = 3,
) -> Iterator[dict]:
    """多会话生成器：一条 SSE 订阅 WeFlow 全局流，按 sessionId 多路复用。

    sessions: [(persona, talker, display_name), ...]（来自 paths.weflow_sessions）。
    逐 talker 各自防抖；incoming/suggestions 事件均打 `talker` 标签；
    会话态（head/branches/turn_seq）一人一份，断连/刷新后从 reply_session.json 恢复分支态与当前 HEAD。
    """
    url = f"{settings.weflow_api_base.rstrip('/')}/api/v1/push/messages"
    hours = resolve_window_hours(window_hours)
    now0 = time.time()
    states: dict[str, _SessionState] = {}
    for persona, talker, _disp in sessions:
        head, turn_seq, branches, goal = load_session(persona, talker, hours)
        states[talker] = _SessionState(
            persona=persona,
            talker=talker,
            last_event_at=now0,
            head=head,
            turn_seq=turn_seq,
            branches=branches,
            goal=goal,
        )
    seen: set[str] = set()
    yield {
        "type": "ready",
        "depth": depth,
        "window_hours": hours,
        "sessions": [
            {
                "talker": t,
                "persona": p,
                "display_name": d,
                "head": states[t].head,
                "goal": states[t].goal,
                "branches": [{"id": bid, **b} for bid, b in states[t].branches.items()],
            }
            for p, t, d in sessions
        ],
    }
    with httpx.Client(timeout=None) as client:
        with client.stream("GET", url, params={"access_token": settings.weflow_api_token}) as resp:
            resp.raise_for_status()
            buf: list[str] = []
            for line in resp.iter_lines():
                now = time.time()
                for talker in _due_talkers(states, now, settings.reply_idle_seconds):
                    st = states[talker]
                    # reload 拾取两轮「之间」的 /route checkout/新建（thread 以文件为准）；
                    # LLM 生成窗口内发生的 /route 会被本轮轮尾 save 覆盖，需等下一轮（单部署者低并发，可接受）
                    # turn_seq 仅由生成器单调推进，故 reload 只取 branches/head、丢弃文件 turn_seq
                    st.head, _loaded_seq, st.branches, st.goal = load_session(
                        st.persona, talker, hours
                    )
                    st.turn_seq += 1
                    st.pending = 0
                    active = st.branches.get(st.head) or st.branches[_MAIN_BRANCH]
                    directive = compose_directive(
                        st.goal, active if st.head != _MAIN_BRANCH else None
                    )
                    yield {"type": "thinking", "talker": talker, "turn_id": st.turn_seq}
                    # 流式透出过程事件（reasoning / tool_call / reply_item …），末尾拿最终结果
                    result = yield from stream_suggestion_events(
                        st.persona,
                        talker,
                        depth=depth,
                        window_hours=hours,
                        max_items=max_items,
                        prior_thread=active.get("thread", ""),
                        route_directive=directive,
                        turn_id=st.turn_seq,
                    )
                    items = result.get("items") or []
                    coach = result.get("coach") or ""
                    kind = result.get("kind") or "reply"
                    sugg = {
                        "type": "suggestions",
                        "talker": talker,
                        "items": items,
                        "coach": coach,
                        "depth": depth,
                        "window_hours": hours,
                        "turn_id": st.turn_seq,
                        "kind": kind,
                    }
                    if items:
                        if coach:
                            active["thread"] = coach  # 只推进 HEAD
                        hid = reply_history.record_turn(
                            st.persona,
                            talker,
                            mode=kind,
                            items=items,
                            coach=coach,
                            created_at=time.time(),
                        )
                        if hid is not None:
                            sugg["history_id"] = hid
                    yield sugg
                    save_session(
                        st.persona,
                        talker,
                        head=st.head,
                        turn_seq=st.turn_seq,
                        branches=st.branches,
                        goal=st.goal,
                    )
                if line == "":
                    parsed = parse_sse_event("\n".join(buf))
                    buf = []
                    msg_ev = _route_message(states, parsed or {}, seen, now)
                    if msg_ev is not None:
                        msg_st = states.get(msg_ev["talker"])
                        rawid = msg_ev.get("rawid")
                        if msg_st is not None and rawid:
                            reply_history.record_msg(
                                msg_st.persona,
                                msg_ev["talker"],
                                rawid=str(rawid),
                                text=msg_ev.get("text") or "",
                                created_at=now,
                            )
                        yield msg_ev
                    continue
                buf.append(line)
