"""server/app.py 一体化部署的静态资源 + SPA fallback 行为验证。

覆盖 O3-1 的两条核心需求：
1. mount 静态资源后 /api/* 路由不被 shadow（healthz 仍能 200）
2. SPA fallback：任意非-API 路径返回 web/dist/index.html；不存在时返 503 提示
"""

from __future__ import annotations

from pathlib import Path

import pytest


def _client():
    """延迟 import server.app，避免模块级 startup 在 fixture 应用前先跑。"""
    from fastapi.testclient import TestClient

    from server.app import app

    return TestClient(app)


def test_api_healthz_not_shadowed_by_static() -> None:
    """挂 SPA fallback 后，/api/healthz 仍应优先匹配 API 路由。"""
    with _client() as c:
        r = c.get("/api/healthz")
        assert r.status_code == 200
        assert r.json() == {"ok": True}


def test_spa_fallback_without_dist_returns_503(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """开发模式没构建 web/dist，访问 /admin 这种 SPA 路径应该返回 503 + 构建提示。"""
    import server.app as app_mod

    monkeypatch.setattr(app_mod, "_WEB_DIST", tmp_path / "nonexistent_web_dist")
    with _client() as c:
        r = c.get("/admin")
        assert r.status_code == 503
        assert "web/dist" in r.text


def test_spa_fallback_with_dist_returns_index_html(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """有 web/dist/index.html 时，任意非-API GET 都返回该 html 内容。"""
    import server.app as app_mod

    fake_dist = tmp_path / "web" / "dist"
    fake_dist.mkdir(parents=True)
    (fake_dist / "index.html").write_text("<html><body>SPA OK</body></html>", encoding="utf-8")
    monkeypatch.setattr(app_mod, "_WEB_DIST", fake_dist)

    with _client() as c:
        r = c.get("/admin/users")
        assert r.status_code == 200
        assert "SPA OK" in r.text
