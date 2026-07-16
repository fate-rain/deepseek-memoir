"""测试 analyzer.members.parse_private_chat：认人 + 占位「我」还原真名。"""

from __future__ import annotations

import json

from analyzer.members import parse_private_chat


def _lines(rows: list[dict]) -> list[str]:
    return [json.dumps(r, ensure_ascii=False) for r in rows]


def _chat(
    *,
    owner: str = "wxid_owner",
    other: str = "wxid_other",
    peer_name: str = "薇薇薇",
    owner_member_name: str = "我",
    owner_msg_names: list[str] | None = None,
) -> list[str]:
    rows = [
        {"_type": "header", "meta": {"name": peer_name, "type": "private", "ownerId": owner}},
        {"_type": "member", "platformId": owner, "accountName": owner_member_name},
        {"_type": "member", "platformId": other, "accountName": peer_name},
    ]
    # 对方先发一条
    rows.append(
        {
            "_type": "message",
            "sender": other,
            "accountName": peer_name,
            "timestamp": 1779023775,
            "content": "hi",
        }
    )
    for i, nm in enumerate(owner_msg_names or ["成雨"]):
        rows.append(
            {
                "_type": "message",
                "sender": owner,
                "accountName": nm,
                "timestamp": 1779023775 + (i + 1) * 3600,
                "content": f"reply{i}",
            }
        )
    return _lines(rows)


def test_owner_placeholder_resolved_from_messages() -> None:
    """member 表本人名是占位「我」，应从消息流还原为真实昵称。"""
    meta = parse_private_chat(_chat(owner_msg_names=["成雨", "成雨"]))
    assert meta.p1.name == "成雨"
    assert meta.p2.name == "薇薇薇"


def test_placeholder_resolved_to_most_frequent_real_name() -> None:
    """有偶发脏值时取最高频的非占位名（此处即便『我』多数也不选它）。"""
    meta = parse_private_chat(_chat(owner_msg_names=["成雨", "我", "我", "成雨", "成雨"]))
    assert meta.p1.name == "成雨"


def test_real_member_name_not_overridden() -> None:
    """member 表已是真名（非占位）时，不被消息流覆盖。"""
    meta = parse_private_chat(
        _chat(owner_member_name="成雨", owner_msg_names=["随便乱写", "另一个"])
    )
    assert meta.p1.name == "成雨"


def test_placeholder_kept_when_no_real_name_in_messages() -> None:
    """消息流里全是占位「我」、无真名可还原时，保持「我」不炸。"""
    meta = parse_private_chat(_chat(owner_msg_names=["我", "我"]))
    assert meta.p1.name == "我"


# ------------------------------------------------------------
# 无 ownerId：靠 header（groupAvatar / meta.name）锚定对方 + 消息流定位本人
# 复现潘逸语料：对方用自定义微信号 nina_rose（非 wxid_），本人反而是 wxid_ 开头
# ------------------------------------------------------------

_PEER_AVATAR = "https://wx.qlogo.cn/mmhead/peer_avatar/0"


def _chat_no_owner(
    *,
    peer_id: str = "nina_rose",
    peer_name: str = "潘逸（潘潘 INFJ）",
    self_id: str = "wxid_2k33wxdu89c222",
    self_name: str = "成雨",
    group_avatar: str | None = _PEER_AVATAR,
    peer_first: bool = True,
) -> list[str]:
    """无 ownerId 的私聊：header 带 groupAvatar（=对方头像），两个 member + 双向消息。"""
    meta: dict = {"name": peer_name, "type": "private"}
    if group_avatar is not None:
        meta["groupAvatar"] = group_avatar
    rows = [
        {"_type": "header", "meta": meta},
        {
            "_type": "member",
            "platformId": peer_id,
            "accountName": peer_name,
            "avatar": _PEER_AVATAR,
        },
        {"_type": "member", "platformId": self_id, "accountName": self_name},
    ]
    order = (
        [(peer_id, peer_name), (self_id, self_name)]
        if peer_first
        else [(self_id, self_name), (peer_id, peer_name)]
    )
    for i, (sid, nm) in enumerate(order):
        rows.append(
            {
                "_type": "message",
                "sender": sid,
                "accountName": nm,
                "timestamp": 1780844565 + i * 60,
                "content": f"msg{i}",
            }
        )
    return _lines(rows)


def test_no_owner_header_avatar_anchors_peer() -> None:
    """无 ownerId 时靠 groupAvatar 锚定对方，身份不颠倒（即便对方先发言）。"""
    meta = parse_private_chat(_chat_no_owner(peer_first=True))
    assert meta.p2.id == "nina_rose"
    assert meta.p2.name == "潘逸（潘潘 INFJ）"
    assert meta.p1.id == "wxid_2k33wxdu89c222"
    assert meta.p1.name == "成雨"


def test_no_owner_falls_back_to_name_when_no_avatar() -> None:
    """无 groupAvatar 时退回按 meta.name 匹配对方昵称。"""
    meta = parse_private_chat(_chat_no_owner(group_avatar=None, peer_first=False))
    assert meta.p2.id == "nina_rose"
    assert meta.p1.id == "wxid_2k33wxdu89c222"


def test_derive_pair_keeps_custom_wxid() -> None:
    """对方自定义微信号（nina_rose，非 wxid_ 前缀）应保留为 peer_wxid，不归 None。"""
    from analyzer.members import derive_pair_fields

    meta = parse_private_chat(_chat_no_owner())
    fields = derive_pair_fields(meta)
    assert fields["self_wxid"] == "wxid_2k33wxdu89c222"
    assert fields["peer_wxid"] == "nina_rose"
    assert fields["peer_name"] == "潘逸（潘潘 INFJ）"
    assert fields["self_name"] == "成雨"


def test_derive_pair_none_for_stream_fallback_id() -> None:
    """消息流兜底 Member（id==name，非真实 platformId）不当作 wxid，归 None。"""
    from analyzer.members import Member, PrivateChatMeta, derive_pair_fields

    meta = PrivateChatMeta(
        p1=Member(id="成雨", name="成雨", avatar=""),
        p2=Member(id="wxid_peer", name="对方", avatar=""),
        owner_id=None,
        title="对方",
        n_messages=2,
        first_ts=1,
        last_ts=2,
    )
    fields = derive_pair_fields(meta)
    assert fields["self_wxid"] is None
    assert fields["peer_wxid"] == "wxid_peer"
