"""/api/meta 回显镜像版本（WEFLOW_VERSION → settings.version）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_meta_returns_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """meta 返回体带 version，取自 server.app 绑定的 settings.version。"""
    import server.app as app_mod

    # patch import 期绑定的 settings 实例 + 隔离 persona 解析，避免依赖真实 data/。
    monkeypatch.setattr(app_mod.settings, "version", "v9.9.9")
    monkeypatch.setattr(app_mod, "_resolve_persona", lambda request: "demo")
    monkeypatch.setattr(app_mod, "load_personas", lambda: {"demo": {"display_name": "示例对象"}})
    with TestClient(app_mod.app) as c:
        m = c.get("/api/meta").json()
    assert m["version"] == "v9.9.9"
    assert m["persona_id"] == "demo"
