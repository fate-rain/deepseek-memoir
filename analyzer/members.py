"""私聊成员信息（p1 / p2）的稳定来源。

为什么有这层：
- 早期 `chunk.participants` 按 set 排序生成，p1 / p2 顺序不稳定
- 多视角（P0-2）需要 agent / L5 prompts 都能可靠地拿到"谁是 p1、谁是 p2"

约定：按 jsonl 中 `_type:"member"` 出现顺序，第一个为 p1（通常是导出方本人），第二个为 p2。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .paths import members_path


@dataclass(frozen=True)
class Member:
    id: str
    name: str
    avatar: str = ""


def load_members_from_jsonl(*paths: str | Path) -> tuple[Member, Member]:
    """扫第一个 jsonl 的 header + member + message，返回真正的 (p1, p2)。

    判断私聊只信一个权威信号：`header.meta.type == "private"`。
    WeFlow 导出器会把"通讯录身影 / 被引用过的人"也塞进 `_type:"member"` 行
    （单聊里见过 11 个 member），不能靠 member 行数判断。

    p1 / p2 选择策略（方案 C）：
      1) 优先取所有 member 中 platformId 以 `wxid_` 开头的前两个（真正的微信 ID）
      2) 否则扫消息流，取前两个不同 sender，再用 member 表反查得到完整信息
    """
    if not paths:
        raise ValueError("load_members_from_jsonl 需要至少一个 jsonl 路径")

    first = Path(paths[0])
    header: dict | None = None
    member_order: list[Member] = []  # 按 jsonl 出现顺序
    seen_ids: set[str] = set()
    senders_in_order: list[str] = []
    senders_seen: set[str] = set()

    for line in first.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = row.get("_type")
        if t == "header":
            header = row
        elif t == "member":
            pid = row.get("platformId") or ""
            if pid and pid not in seen_ids:
                seen_ids.add(pid)
                member_order.append(
                    Member(
                        id=pid,
                        name=row.get("accountName") or pid or "未知",
                        avatar=row.get("avatar") or "",
                    )
                )
        elif t == "message":
            sender = row.get("sender")
            if sender and sender not in senders_seen:
                senders_seen.add(sender)
                senders_in_order.append(sender)
                # 拿到双方就够了（继续扫只是为了 fallback 时多一点 sender 样本）
                if len(senders_in_order) >= 2:
                    break

    if header is None:
        raise ValueError(f"{first} 缺少 _type:header 行，无法解析 meta.type")
    meta_type = (header.get("meta") or {}).get("type")
    if meta_type != "private":
        raise ValueError(f"{first} meta.type={meta_type!r}，仅支持私聊（meta.type='private'）")

    member_by_id = {m.id: m for m in member_order}

    # 策略 1：取 wxid_ 开头的前两个 member
    wx_members = [m for m in member_order if m.id.startswith("wxid_")]
    if len(wx_members) >= 2:
        p1, p2 = wx_members[0], wx_members[1]
        extras = len(member_order) - 2
        if extras > 0:
            print(
                f"[members] {first} member 行 {len(member_order)} 条，"
                f"按 wxid_ 前缀选定 p1={p1.name} / p2={p2.name}，"
                f"忽略多余 {extras} 条（WeFlow 导出器的通讯录夹带）"
            )
        return p1, p2

    # 策略 2：从消息流前两个不同 sender 反推
    if len(senders_in_order) < 2:
        raise ValueError(
            f"{first} 既找不到 ≥2 个 wxid_ 开头的 member，消息流前部也只发现 "
            f"{len(senders_in_order)} 位 sender，无法定位私聊双方"
        )

    def resolve(sender_id: str) -> Member:
        if sender_id in member_by_id:
            return member_by_id[sender_id]
        # member 表里没这个 sender → 用 sender 自身建一个兜底 Member
        return Member(id=sender_id, name=sender_id, avatar="")

    p1, p2 = resolve(senders_in_order[0]), resolve(senders_in_order[1])
    print(f"[members] {first} 无 wxid_ 开头的 member，从消息流推断 p1={p1.name} / p2={p2.name}")
    return p1, p2


def save_members(p1: Member, p2: Member, persona: str) -> None:
    """落盘 {"p1": {...}, "p2": {...}} 到 data/personas/<persona>/members.json。"""
    path = members_path(persona)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"p1": asdict(p1), "p2": asdict(p2)}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_members(persona: str) -> tuple[Member, Member]:
    """从 data/personas/<persona>/members.json 读，给 distill / agent 用。

    文件不存在时抛清晰错误（提示先跑 preprocess），不返回 mock。
    """
    p = members_path(persona)
    if not p.exists():
        raise FileNotFoundError(
            f"未找到 {p}，请先运行 "
            f"`python run_pipeline.py --persona {persona} --from-step preprocess` 生成"
        )
    data = json.loads(p.read_text(encoding="utf-8"))
    return Member(**data["p1"]), Member(**data["p2"])
