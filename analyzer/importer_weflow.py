"""WeFlow ChatLab Pull → deep-weflow jsonl 行的纯转换 + 过滤（方向 A）。

设计要点：
- 复用 preprocess.KEEP_TYPES 做单一事实源的类型 allowlist
- KEEP 类型但缺 platformMessageId 的消息也丢弃：merge_raws 缺 ID 会拒绝整文件
- 此模块只做无副作用转换，网络/落盘在 sync 层（见同文件下半部 / pull_weflow.py）
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from analyzer.paths import raws_dir, weflow_sync_path
from analyzer.preprocess import KEEP_TYPES
from analyzer.storage import atomic_write_json

CHINA_TZ = timezone(timedelta(hours=8))
DEFAULT_OVERLAP_SECONDS = 3600
_PAGE_LIMIT = 5000


def parse_sse_event(block: str) -> dict | None:
    """解析一个 SSE 文本块；非 message.* 或无 data 返回 None / {}。"""
    event = None
    data = None
    for line in block.splitlines():
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data = line[len("data:") :].strip()
    if event is None or not event.startswith("message."):
        return None
    if not data:
        return {}
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return {}
    # 仅在解析出非空 payload 时回填 event 名；空 {} 原样返回（容错，下游不触发）。
    if obj:
        obj.setdefault("event", event)
    return obj


def chatlab_to_rows(
    meta: dict[str, Any],
    members: list[dict[str, Any]],
    messages: list[dict[str, Any]],
) -> Iterator[dict[str, Any]]:
    """把 ChatLab Pull 的 (meta, members, messages) 拆成 deep-weflow 的逐行 _type 结构。"""
    yield {"_type": "header", "meta": meta}
    for m in members:
        yield {
            "_type": "member",
            "platformId": m.get("platformId"),
            "accountName": m.get("accountName"),
            "avatar": m.get("avatar", ""),
        }
    for msg in messages:
        if msg.get("type") not in KEEP_TYPES:
            continue
        pid = msg.get("platformMessageId")
        if not pid:
            continue
        yield {
            "_type": "message",
            "timestamp": msg["timestamp"],
            "sender": msg.get("sender"),
            "accountName": msg.get("accountName"),
            "content": msg.get("content"),
            "type": msg["type"],
            "platformMessageId": pid,
            "replyToMessageId": msg.get("replyToMessageId"),
        }


def pull_session(
    base_url: str,
    token: str,
    talker: str,
    since: int,
    *,
    page: int = _PAGE_LIMIT,
    transcribe_voice: bool = False,
) -> tuple[dict, list[dict], list[dict], int]:
    """循环拉 ChatLab Pull 直到 sync.hasMore=False。返回 (meta, members, messages, watermark)。

    watermark 取 API 返回的 sync.watermark（不要从 messages 推算）。
    transcribe_voice=True 时请求 WeFlow 对语音做本地转写（返回 type=0 + 文字）；
    转写较慢，故此时取消单请求超时（大批语音可能耗时数分钟）。
    """
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {token}"}
    offset, watermark = 0, since
    meta: dict = {}
    members: list[dict] = []
    all_msgs: list[dict] = []
    seen_members: set[str] = set()
    timeout = None if transcribe_voice else 60.0
    with httpx.Client() as client:
        while True:
            params: dict[str, str | int] = {
                "format": "chatlab",
                "since": since,
                "offset": offset,
                "limit": page,
            }
            if transcribe_voice:
                params["transcribeVoice"] = "true"
            r = client.get(
                f"{base}/api/v1/sessions/{talker}/messages",
                params=params,
                headers=headers,
                timeout=timeout,
            )
            r.raise_for_status()
            body = r.json()
            meta = meta or (body.get("meta") or {})
            for m in body.get("members") or []:
                pid = m.get("platformId")
                if pid and pid not in seen_members:
                    seen_members.add(pid)
                    members.append(m)
            all_msgs.extend(body.get("messages") or [])
            sync = body.get("sync") or {}
            watermark = sync.get("watermark", watermark)
            if not sync.get("hasMore"):
                break
            offset = sync.get("nextOffset", offset + page)
    return meta, members, all_msgs, int(watermark or since)


def _max_full_ts(persona: str) -> int | None:
    mx: int | None = None
    rd = raws_dir(persona)
    if not rd.exists():
        return None
    for fp in sorted(rd.glob("full_*.jsonl")):
        for line in fp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("_type") == "message" and isinstance(obj.get("timestamp"), int):
                mx = obj["timestamp"] if mx is None else max(mx, obj["timestamp"])
    return mx


def resolve_since(persona: str, *, overlap: int = DEFAULT_OVERLAP_SECONDS) -> int:
    """三级回退确定增量起点；故意回拨 overlap 秒，重叠靠 merge 去重消化。"""
    sp = weflow_sync_path(persona)
    if sp.exists():
        try:
            state = json.loads(sp.read_text(encoding="utf-8"))
            wm = state.get("watermark")
            if isinstance(wm, int):
                return max(0, wm - overlap)
        except (json.JSONDecodeError, OSError):
            pass
    mx = _max_full_ts(persona)
    if mx is not None:
        return max(0, mx - overlap)
    return 0


def write_watermark(persona: str, *, talker: str, watermark: int) -> None:
    atomic_write_json(
        weflow_sync_path(persona),
        {
            "talker": talker,
            "watermark": int(watermark),
            "updated_at": datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
        },
    )


def pull_recent_window(
    base_url: str,
    token: str,
    talker: str,
    *,
    window_seconds: int = 3600,
    limit: int = 40,
) -> tuple[str | None, list[dict[str, Any]]]:
    """拉「近 window_seconds 秒」内**最新的 limit 条** text/reply 消息（不落库），供回复助手快路径取上下文。

    ChatLab pull 从 since 升序返回，`offset=0` 是最旧的一页；回复助手要的是「最新」，
    故复用 pull_session 翻到窗口末尾，再过滤、按时间升序取尾部 limit 条（rows[-1] 即真实最新）。
    时间窗（window_seconds）约束总量、limit 约束喂给 LLM 的条数。
    返回 (owner_id, rows)；rows 升序，每条 {sender, content, timestamp, type}。
    """
    since = max(0, int(time.time()) - int(window_seconds))
    meta, _members, msgs, _watermark = pull_session(base_url, token, talker, since=since)
    owner = (meta or {}).get("ownerId")
    rows = [
        {
            "sender": m.get("sender"),
            "content": m.get("content"),
            "timestamp": m.get("timestamp"),
            "type": m.get("type"),
        }
        for m in msgs
        if m.get("type") in KEEP_TYPES and m.get("content")
    ]
    rows.sort(key=lambda x: x.get("timestamp") or 0)
    if limit and limit > 0:
        rows = rows[-limit:]
    return owner, rows
