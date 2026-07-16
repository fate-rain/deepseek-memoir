"""私聊成员信息（p1 / p2）的稳定来源。

为什么有这层：
- 早期 `chunk.participants` 按 set 排序生成，p1 / p2 顺序不稳定
- 多视角（P0-2）需要 agent / L5 prompts 都能可靠地拿到"谁是 p1、谁是 p2"

约定：按 jsonl 中 `_type:"member"` 出现顺序，第一个为 p1（通常是导出方本人），第二个为 p2。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from .logging_setup import get_logger
from .paths import members_path

logger = get_logger("members")

# 微信导出里对「本人自己」的默认占位显示名——不是真实昵称，认人时须排除。
_SELF_PLACEHOLDER_NAMES = {"我"}


@dataclass(frozen=True)
class Member:
    id: str
    name: str
    avatar: str = ""


@dataclass(frozen=True)
class PrivateChatMeta:
    """一份私聊语料的解析结果，供 preprocess（认人）与 admin 上传预览共用。"""

    p1: Member  # 本人（导出方）
    p2: Member  # 对方
    owner_id: str | None  # header.meta.ownerId（本人 wxid，可能缺）
    title: str | None  # header.meta.name（会话标题，通常=对方昵称）
    n_messages: int  # `_type:"message"` 行总数（原始导出条数，未按类型过滤）
    first_ts: int  # 首条消息 timestamp（0 表示无）
    last_ts: int  # 末条消息 timestamp（0 表示无）


def parse_private_chat(lines: list[str]) -> PrivateChatMeta:
    """从 jsonl 行解析私聊双方 + 会话元信息（纯函数，不碰磁盘）。

    判断私聊只信一个权威信号：`header.meta.type == "private"`。
    WeFlow 导出器会把"通讯录身影 / 被引用过的人"也塞进 `_type:"member"` 行
    （单聊里见过 11 个 member），不能靠 member 行数判断。

    p1 / p2 选择策略：
      1) 有 `meta.ownerId` 时：p1=owner 那条 member，p2=首个 `wxid_` 且非 owner 的 member
         （最稳，直接排除本人，规避 WeFlow 通讯录夹带）
      2) 否则用 `meta.groupAvatar` / `meta.name` 锚定「对方」（私聊里会话头像+标题即对方），
         再从消息流取「非对方」的那个 sender 作本人（绕开 member 通讯录夹带）
      3) 否则取所有 `wxid_` 开头 member 的前两个（历史策略）
      4) 再否则扫消息流取前两个不同 sender，用 member 表反查补全
    """
    header: dict | None = None
    member_order: list[Member] = []  # 按 jsonl 出现顺序
    seen_ids: set[str] = set()
    senders_in_order: list[str] = []
    senders_seen: set[str] = set()
    # 每个 sender 在消息流里用过的 accountName 计数——用于把 member 表的占位「我」还原成真名。
    sender_name_counts: dict[str, Counter[str]] = defaultdict(Counter)
    n_messages = 0
    first_ts = 0
    last_ts = 0

    for line in lines:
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
            n_messages += 1
            ts = row.get("timestamp")
            if isinstance(ts, (int, float)):
                ts = int(ts)
                first_ts = ts if first_ts == 0 else min(first_ts, ts)
                last_ts = max(last_ts, ts)
            sender = row.get("sender")
            if sender:
                name = row.get("accountName")
                if name:
                    sender_name_counts[sender][name] += 1
                if sender not in senders_seen:
                    senders_seen.add(sender)
                    senders_in_order.append(sender)

    if header is None:
        raise ValueError("缺少 _type:header 行，无法解析 meta.type")
    meta = header.get("meta") or {}
    meta_type = meta.get("type")
    if meta_type != "private":
        raise ValueError(f"meta.type={meta_type!r}，仅支持私聊（meta.type='private'）")

    owner_id = meta.get("ownerId") or None
    title = meta.get("name") or None
    group_avatar = meta.get("groupAvatar") or None
    # member 表把本人记成占位「我」时，用消息流里该 sender 最高频的真实昵称覆盖。
    member_order = [_resolve_real_name(m, sender_name_counts.get(m.id)) for m in member_order]
    member_by_id = {m.id: m for m in member_order}
    wx_members = [m for m in member_order if m.id.startswith("wxid_")]

    p1, p2 = _select_pair(
        owner_id, group_avatar, title, member_order, member_by_id, wx_members, senders_in_order
    )
    return PrivateChatMeta(
        p1=p1,
        p2=p2,
        owner_id=owner_id,
        title=title,
        n_messages=n_messages,
        first_ts=first_ts,
        last_ts=last_ts,
    )


def _resolve_real_name(member: Member, name_counts: Counter[str] | None) -> Member:
    """member 表的 name 是占位「我」时，用消息流里该 sender 最高频的非占位名替换。

    微信导出把本人自己在 member 表记成「我」，但其消息行的 accountName 多为真实昵称。
    非占位名按出现次数取最高频（规避偶发脏值），全无真名时保持原样。
    """
    if member.name not in _SELF_PLACEHOLDER_NAMES or not name_counts:
        return member
    real = [(cnt, name) for name, cnt in name_counts.items() if name not in _SELF_PLACEHOLDER_NAMES]
    if not real:
        return member
    best = max(real)[1]
    logger.info("member %s 的占位名『%s』还原为消息流真名『%s』", member.id, member.name, best)
    return Member(id=member.id, name=best, avatar=member.avatar)


def _match_peer_by_header(
    group_avatar: str | None,
    title: str | None,
    member_order: list[Member],
) -> Member | None:
    """私聊里会话头像 / 标题即对方——按 groupAvatar（优先）或 name 在 member 表里认出对方。

    头像是唯一强键（昵称可能撞车），先匹配头像；无头像或匹配不到再退回按昵称匹配。
    """
    if group_avatar:
        for m in member_order:
            if m.avatar and m.avatar == group_avatar:
                return m
    if title:
        for m in member_order:
            if m.name == title:
                return m
    return None


def _self_from_senders(
    peer_id: str,
    member_by_id: dict[str, Member],
    senders_in_order: list[str],
) -> Member | None:
    """认出对方后，本人 = 消息流里首个「非对方」sender（member 表反查，查不到则兜底建 Member）。"""
    for sender_id in senders_in_order:
        if sender_id and sender_id != peer_id:
            return member_by_id.get(sender_id) or Member(id=sender_id, name=sender_id, avatar="")
    return None


def _select_pair(
    owner_id: str | None,
    group_avatar: str | None,
    title: str | None,
    member_order: list[Member],
    member_by_id: dict[str, Member],
    wx_members: list[Member],
    senders_in_order: list[str],
) -> tuple[Member, Member]:
    # 策略 1：ownerId 权威——p1=owner，p2=首个非 owner 的 wxid_ member
    if owner_id and owner_id in member_by_id:
        others = [m for m in wx_members if m.id != owner_id]
        if others:
            return member_by_id[owner_id], others[0]

    # 策略 2：header 锚定对方——私聊里会话头像 groupAvatar / 标题 name 即对方本人。
    # 认出对方后，本人取消息流里「非对方」的那个 sender（绕开 member 通讯录夹带、
    # 且不依赖 wxid_ 前缀——对方可能用自定义微信号如 nina_rose）。
    peer = _match_peer_by_header(group_avatar, title, member_order)
    if peer is not None:
        self_member = _self_from_senders(peer.id, member_by_id, senders_in_order)
        if self_member is not None:
            logger.info(
                "无 ownerId，用 header 锚定对方 p2=%s (%s)，消息流定位本人 p1=%s (%s)",
                peer.name,
                peer.id,
                self_member.name,
                self_member.id,
            )
            return self_member, peer

    # 策略 3：取 wxid_ 开头的前两个 member
    if len(wx_members) >= 2:
        extras = len(member_by_id) - 2
        if extras > 0:
            logger.info(
                "member 行 %d 条，按 wxid_ 前缀选定 p1=%s / p2=%s，忽略多余 %d 条"
                "（WeFlow 导出器的通讯录夹带）",
                len(member_by_id),
                wx_members[0].name,
                wx_members[1].name,
                extras,
            )
        return wx_members[0], wx_members[1]

    # 策略 4：从消息流前两个不同 sender 反推
    if len(senders_in_order) < 2:
        raise ValueError(
            f"既找不到 ≥2 个 wxid_ 开头的 member，消息流前部也只发现 "
            f"{len(senders_in_order)} 位 sender，无法定位私聊双方"
        )

    def resolve(sender_id: str) -> Member:
        if sender_id in member_by_id:
            return member_by_id[sender_id]
        # member 表里没这个 sender → 用 sender 自身建一个兜底 Member
        return Member(id=sender_id, name=sender_id, avatar="")

    p1, p2 = resolve(senders_in_order[0]), resolve(senders_in_order[1])
    logger.info("无 wxid_ 开头的 member，从消息流推断 p1=%s / p2=%s", p1.name, p2.name)
    return p1, p2


def _valid_wxid(member: Member) -> str | None:
    """判定一个 member 的 id 是否可作去重键的稳定 wxid。

    保留：`wxid_` 系统号，或自定义微信号（如 `nina_rose`，特征是 id != 昵称）。
    归 None：消息流兜底建的 Member（`id == name`，非 member 表里的真实 platformId），
    这类 id 只是昵称占位、不能当稳定去重键。
    """
    if not member.id:
        return None
    if member.id.startswith("wxid_") or member.id != member.name:
        return member.id
    return None


def derive_pair_fields(meta: PrivateChatMeta) -> dict[str, str | None]:
    """把一份私聊解析结果映射为 registry 双方字段（parse 端点与订正脚本共用）。

    p1=本人、p2=对方。只要是 member 表里的真实 platformId（含自定义微信号如 `nina_rose`）
    就保留为 wxid；仅当身份从消息流也无从确定（id 为空 / 兜底 id 等于昵称）时归 None，
    去重退回「仅按对方」。display_name = 「对方昵称 & 本人昵称」，本人名缺失时退化为对方名。
    """
    self_wxid = _valid_wxid(meta.p1)
    peer_wxid = _valid_wxid(meta.p2)
    peer_name = meta.title or meta.p2.name
    display_name = f"{peer_name} & {meta.p1.name}" if meta.p1.name else peer_name
    return {
        "display_name": display_name,
        "self_wxid": self_wxid,
        "self_name": meta.p1.name or None,
        "self_avatar": meta.p1.avatar or None,
        "peer_wxid": peer_wxid,
        "peer_name": peer_name,
        "peer_avatar": meta.p2.avatar or None,
    }


def load_members_from_jsonl(*paths: str | Path) -> tuple[Member, Member]:
    """扫第一个 jsonl 的 header + member + message，返回真正的 (p1, p2)。

    薄封装：读 paths[0] → 交给 `parse_private_chat` 认人。
    """
    if not paths:
        raise ValueError("load_members_from_jsonl 需要至少一个 jsonl 路径")
    first = Path(paths[0])
    try:
        meta = parse_private_chat(first.read_text(encoding="utf-8").splitlines())
    except ValueError as e:
        raise ValueError(f"{first} {e}") from e
    return meta.p1, meta.p2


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
