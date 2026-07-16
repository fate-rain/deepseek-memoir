"""聊天记录预处理：加载 jsonl → 清洗 → 按对话间隙切片。

输出 data/chunks.json，每个元素是一个完整对话片段，可直接喂给 L1 蒸馏。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .logging_setup import get_logger
from .members import load_members_from_jsonl, save_members
from .paths import chunks_path
from .storage import atomic_write_json

logger = get_logger("preprocess")

# 微信 ChatLab type（对齐 WeFlow httpService.ts / exportService.ts，chatlab v0.0.2）
TYPE_MAP = {
    0: "text",
    1: "image",
    2: "voice",
    3: "video",
    4: "file",
    5: "emoji",
    7: "link",
    8: "location",
    20: "red_packet",
    21: "transfer",
    22: "poke",
    23: "call",
    24: "share",
    25: "quote",
    26: "forward",
    27: "contact",
    80: "system",
    81: "recall",
    99: "other",
}

# 只保留「带可分析对话文本」的类型；其余（媒体/系统/红包/撤回…）一律丢弃。
# allowlist 而非 denylist：WeFlow 未来新增 type 默认安全丢弃，不会漏进蒸馏。
KEEP_TYPES = {0, 25}  # TEXT + REPLY(quote)

# 引用语法："正文[引用 xxx]" → 去掉尾部引用片段
QUOTE_TAIL_RE = re.compile(r"\[引用[^\]]*\]\s*$")


def clean_text(text: str | None) -> str:
    """清理消息文本：去掉尾部引用语法、首尾空白。"""
    if not text:
        return ""
    text = QUOTE_TAIL_RE.sub("", text).strip()
    return text


def extract_quoted(text: str | None) -> str | None:
    """提取被引用的内容（用于保留引用上下文）。"""
    if not text:
        return None
    m = re.search(r"\[引用\s*([^\]]+)\]", text)
    return m.group(1).strip() if m else None


def load_messages(*paths: str | Path) -> list[dict[str, Any]]:
    """加载一个或多个 jsonl，按 platformMessageId 去重，过滤无意义消息，
    返回按时间升序排列的标准字典列表。

    支持增量导入：传入新旧多个 jsonl 文件，自动按 platformMessageId 合并去重，
    若 ID 缺失则按 (ts, sender, content) 三元组去重。
    """
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_fingerprints: set[tuple[int, str, str]] = set()

    if not paths:
        return out

    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("_type") != "message":
                continue
            if m.get("type") not in KEEP_TYPES:
                continue
            text = clean_text(m.get("content"))
            if not text:
                continue

            # 跨文件去重
            mid = m.get("platformMessageId")
            if mid:
                if mid in seen_ids:
                    continue
                seen_ids.add(mid)
            else:
                fp = (
                    int(m["timestamp"]),
                    m.get("sender") or "",
                    m.get("content") or "",
                )
                if fp in seen_fingerprints:
                    continue
                seen_fingerprints.add(fp)

            ts = int(m["timestamp"])
            out.append(
                {
                    "ts": ts,
                    "dt": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
                    "who": m.get("accountName") or m.get("sender", "unknown"),
                    "text": text,
                    "is_quote": m.get("type") == 25,
                    "quoted": extract_quoted(m.get("content")),
                    "msg_id": m.get("platformMessageId"),
                    "reply_to": m.get("replyToMessageId"),
                }
            )

    out.sort(key=lambda x: x["ts"])
    return out


def split_sessions(
    msgs: list[dict[str, Any]],
    gap_minutes: int = 30,
    max_msgs: int = 80,
    max_chars: int = 4000,
) -> list[list[dict[str, Any]]]:
    """按对话间隙切分会话。

    切分条件（任一触发即切）：
    - 与上一条消息时间差 > gap_minutes
    - 当前段消息数 ≥ max_msgs
    - 当前段总字符数 ≥ max_chars
    """
    sessions: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_chars = 0

    for m in msgs:
        if cur:
            gap = m["ts"] - cur[-1]["ts"]
            if gap > gap_minutes * 60 or len(cur) >= max_msgs or cur_chars >= max_chars:
                sessions.append(cur)
                cur, cur_chars = [], 0
        cur.append(m)
        cur_chars += len(m["text"])

    if cur:
        sessions.append(cur)
    return sessions


def session_to_text(session: list[dict[str, Any]]) -> str:
    """渲染成 LLM 友好的 [时间] 谁: 内容 格式（含引用提示）。"""
    lines = []
    for m in session:
        prefix = f"[{m['dt']}] {m['who']}: "
        if m["is_quote"] and m.get("quoted"):
            lines.append(f"{prefix}{m['text']}（引用对方：{m['quoted'][:40]}）")
        else:
            lines.append(f"{prefix}{m['text']}")
    return "\n".join(lines)


def chunk_fingerprint(chunk: dict[str, Any]) -> str:
    """chunk 的稳定业务指纹：(start_ts, end_ts, n_msg)。

    与 id 解耦——只要切片内容相同（同一段对话），指纹就一致。
    重新切片或增量导入数据后，chunks 的 id 会变，但已蒸馏过的内容
    可以靠这个指纹复用，避免重复消耗 LLM。
    """
    return f"{chunk.get('start_ts')}-{chunk.get('end_ts')}-{chunk.get('n_msg')}"


def build_chunks(
    *jsonl_paths: str | Path,
    persona: str,
    out_path: str | Path | None = None,
    gap_minutes: int = 30,
    max_msgs: int = 80,
    max_chars: int = 4000,
) -> list[dict[str, Any]]:
    """端到端：解析 members → 加载（多个 jsonl 合并去重）→ 切片 → 写入 chunks.json。

    在最早阶段读首个 jsonl 的 header / member，落 data/personas/<persona>/members.json，
    若 meta.type != "private" 或 member 数 != 2，会直接 raise（群聊兜底）。
    """
    if not jsonl_paths:
        raise ValueError("build_chunks 需要至少一个 jsonl 路径")
    out_path = out_path or chunks_path(persona)
    p1, p2 = load_members_from_jsonl(*jsonl_paths)
    save_members(p1, p2, persona)
    logger.info("preprocess members: p1=%s (%s), p2=%s (%s)", p1.name, p1.id, p2.name, p2.id)

    msgs = load_messages(*jsonl_paths)
    sessions = split_sessions(msgs, gap_minutes, max_msgs, max_chars)

    chunks = [
        {
            "id": i,
            "start": s[0]["dt"],
            "end": s[-1]["dt"],
            "start_ts": s[0]["ts"],
            "end_ts": s[-1]["ts"],
            "n_msg": len(s),
            "participants": sorted({m["who"] for m in s}),
            "text": session_to_text(s),
        }
        for i, s in enumerate(sessions)
    ]

    out = Path(out_path)
    atomic_write_json(out, chunks)

    return chunks


if __name__ == "__main__":
    import sys
    from glob import glob

    from .logging_setup import setup_logging
    from .paths import default_persona

    setup_logging()

    persona = default_persona()
    # 默认走 P0-6 后的 raws 目录约定
    if len(sys.argv) > 1:
        srcs = sys.argv[1:]
    else:
        srcs = sorted(glob(f"data/raws/{persona}/full_*.jsonl"))
        if not srcs:
            logger.error("未找到 data/raws/%s/full_*.jsonl，请显式传 jsonl 路径", persona)
            sys.exit(1)
    chunks = build_chunks(*srcs, persona=persona)
    logger.info("清洗+切片完成：%d 个会话片段", len(chunks))
    if chunks:
        logger.info(
            "样本：%s ~ %s（%d 条）", chunks[0]["start"], chunks[0]["end"], chunks[0]["n_msg"]
        )
