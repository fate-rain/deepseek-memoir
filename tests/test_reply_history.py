"""回复助手历史归档存储层（server/reply_history.py）测试。"""

from __future__ import annotations

import analyzer.paths as paths
import server.reply_history as rh


def _iso(monkeypatch, tmp_path) -> None:
    """把 persona_dir 指到 tmp_path 并清连接单例，避免跨用例串库。"""
    monkeypatch.setattr(paths, "persona_dir", lambda pid, **k: tmp_path / pid)
    rh._cons.clear()
    rh._locks.clear()


def test_record_msg_dedup_by_rawid(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    rh.record_msg("xsl", "wxid_a", rawid="r1", text="在吗", created_at=1.0)
    rh.record_msg("xsl", "wxid_a", rawid="r1", text="在吗（重复推）", created_at=2.0)
    out = rh.query("xsl", "wxid_a")
    assert len(out["entries"]) == 1
    assert out["entries"][0]["text"] == "在吗"
    # rawid 需回传，供前端跨「历史/实时」两源生成稳定 id 去重
    assert out["entries"][0]["rawid"] == "r1"


def test_record_turn_returns_id_and_query_shape(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    hid = rh.record_turn(
        "xsl",
        "wxid_a",
        mode="reply",
        items=[{"text": "在", "tone": "", "why": ""}],
        coach="主线",
        created_at=3.0,
    )
    assert isinstance(hid, int) and hid > 0
    e = rh.query("xsl", "wxid_a")["entries"][0]
    assert e["kind"] == "turn" and e["turn_mode"] == "reply"
    assert e["items"][0]["text"] == "在" and e["coach"] == "主线"
    assert e["copied_item"] is None


def test_mark_copied(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    hid = rh.record_turn(
        "xsl",
        "wxid_a",
        mode="reply",
        items=[{"text": "a"}, {"text": "b"}],
        coach="",
        created_at=4.0,
    )
    rh.mark_copied("xsl", history_id=hid, item_index=1)
    assert rh.query("xsl", "wxid_a")["entries"][0]["copied_item"] == 1


def test_query_pagination_cursor(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    for i in range(5):
        rh.record_msg("xsl", "wxid_a", rawid=f"r{i}", text=str(i), created_at=float(i))
    page1 = rh.query("xsl", "wxid_a", limit=2)
    assert [e["text"] for e in page1["entries"]] == ["3", "4"]  # 旧→新
    assert page1["next_cursor"] is not None
    page2 = rh.query("xsl", "wxid_a", limit=2, before=page1["next_cursor"])
    assert [e["text"] for e in page2["entries"]] == ["1", "2"]


def test_query_missing_db_returns_empty(tmp_path, monkeypatch):
    _iso(monkeypatch, tmp_path)
    assert rh.query("nobody", "wxid_x") == {"entries": [], "next_cursor": None}
