"""测试 analyzer.config：Settings 收口 + env 加载顺序。"""

from __future__ import annotations

from pathlib import Path

import pytest

from analyzer import config as config_mod

# 仓库根 `.env.local` 在本地常存在，会污染默认值断言。
# 测试里用 `_env_file=<不存在的路径>` 显式禁用 dotenv 加载。
_NO_ENV_FILE = "/nonexistent/path/that/should/never/exist.env"


@pytest.fixture(autouse=True)
def _reset_settings_singleton() -> None:
    """每个 test 之间清掉 settings 单例，避免互相污染。"""
    config_mod._settings = None
    yield
    config_mod._settings = None


def _clear_weflow_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [
        "WEFLOW_DATA_DIR",
        "WEFLOW_PROMPT_VERSION",
        "WEFLOW_BIND_HOST",
        "WEFLOW_BIND_PORT",
        "WEFLOW_DEV",
        "WEFLOW_AUTH_ENABLED",
        "WEFLOW_COOKIE_SECURE",
        "WEFLOW_CORS_ORIGINS",
        "WEFLOW_BASE_URL",
        "WEFLOW_SECRET_KEY",
    ]:
        monkeypatch.delenv(key, raising=False)


def test_defaults_when_env_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有任何 env / .env.local 时，所有字段走代码默认值。"""
    _clear_weflow_env(monkeypatch)
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.data_dir == Path("data")
    assert s.prompt_version == "v1"
    assert s.bind_host == "0.0.0.0"
    assert s.bind_port == 8787
    assert s.dev is False
    assert s.auth_enabled is False
    assert s.cookie_secure is False
    assert s.cors_origins == ""
    assert s.cors_origins_list == []
    assert s.base_url is None
    assert s.secret_key is None


def test_shell_env_overrides_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """shell env 覆盖 default。"""
    monkeypatch.setenv("WEFLOW_BIND_PORT", "9999")
    monkeypatch.setenv("WEFLOW_AUTH_ENABLED", "1")
    monkeypatch.setenv("WEFLOW_DATA_DIR", str(tmp_path / "alt"))
    monkeypatch.setenv("WEFLOW_CORS_ORIGINS", " https://a.com , https://b.com ,")

    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.bind_port == 9999
    assert s.auth_enabled is True
    assert s.data_dir == tmp_path / "alt"
    assert s.cors_origins_list == ["https://a.com", "https://b.com"]


def test_env_file_loaded_when_shell_env_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """.env.local 提供值，shell 缺失时生效。"""
    _clear_weflow_env(monkeypatch)
    env_file = tmp_path / ".env.local"
    env_file.write_text("WEFLOW_BIND_PORT=7777\nWEFLOW_AUTH_ENABLED=1\n", encoding="utf-8")
    s = config_mod.Settings(_env_file=str(env_file))  # type: ignore[call-arg]
    assert s.bind_port == 7777
    assert s.auth_enabled is True


def test_shell_env_wins_over_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """shell env 优先于 .env.local。"""
    env_file = tmp_path / ".env.local"
    env_file.write_text("WEFLOW_BIND_PORT=7777\n", encoding="utf-8")
    monkeypatch.setenv("WEFLOW_BIND_PORT", "8888")

    s = config_mod.Settings(_env_file=str(env_file))  # type: ignore[call-arg]
    assert s.bind_port == 8888


def test_module_level_settings_lazy() -> None:
    """`from analyzer.config import settings` 走单例。"""
    config_mod._settings = None
    s1 = config_mod.settings  # type: ignore[attr-defined]
    s2 = config_mod.settings  # type: ignore[attr-defined]
    assert s1 is s2


def test_reload_settings_returns_new_instance() -> None:
    s1 = config_mod.get_settings()
    s2 = config_mod.reload_settings()
    s3 = config_mod.get_settings()
    assert s1 is not s2
    assert s2 is s3


def test_get_settings_returns_settings_instance() -> None:
    assert isinstance(config_mod.get_settings(), config_mod.Settings)


def test_unknown_attribute_raises() -> None:
    with pytest.raises(AttributeError):
        _ = config_mod.nonexistent  # type: ignore[attr-defined]


def test_extra_env_keys_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """extra='ignore' 让无关 env 不报错。"""
    monkeypatch.setenv("WEFLOW_TOTALLY_UNKNOWN_KEY", "x")
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s is not None


def test_cors_origins_list_handles_whitespace() -> None:
    s = config_mod.Settings(
        _env_file=_NO_ENV_FILE,  # type: ignore[call-arg]
        WEFLOW_CORS_ORIGINS=" a.com , , b.com,c.com ",
    )
    assert s.cors_origins_list == ["a.com", "b.com", "c.com"]


def test_weflow_api_settings_default_and_override(monkeypatch) -> None:
    # 与本文件其他用例一致：用 _NO_ENV_FILE 禁用 .env.local，避免本地 token 污染默认值断言。
    monkeypatch.delenv("WEFLOW_API_BASE", raising=False)
    monkeypatch.delenv("WEFLOW_API_TOKEN", raising=False)
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.weflow_api_base == "http://host.docker.internal:5031"
    assert s.weflow_api_token is None

    monkeypatch.setenv("WEFLOW_API_BASE", "http://127.0.0.1:5031")
    monkeypatch.setenv("WEFLOW_API_TOKEN", "secret")
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.weflow_api_base == "http://127.0.0.1:5031"
    assert s.weflow_api_token == "secret"


def test_version_default_and_override(monkeypatch) -> None:
    """WEFLOW_VERSION：缺省 dev，shell env 覆盖。"""
    monkeypatch.delenv("WEFLOW_VERSION", raising=False)
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.version == "dev"

    monkeypatch.setenv("WEFLOW_VERSION", "v0.3.0")
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.version == "v0.3.0"


def test_reply_suggest_settings_default_and_override(monkeypatch) -> None:
    for k in (
        "WEFLOW_REPLY_SUGGEST",
        "WEFLOW_REPLY_IDLE_SECONDS",
        "WEFLOW_REPLY_WINDOW_HOURS",
        "WEFLOW_REPLY_WINDOW_LIMIT",
        "WEFLOW_REPLY_DEPTH",
        "WEFLOW_REPLY_MAX_ITEMS",
        "WEFLOW_REPLY_STYLE_SAMPLES",
    ):
        monkeypatch.delenv(k, raising=False)
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.reply_suggest is True
    assert s.reply_idle_seconds == 10.0
    assert s.reply_window_hours == 24.0
    assert s.reply_window_limit == 500
    assert s.reply_depth == "l5"
    assert s.reply_max_items == 5
    assert s.reply_style_samples == 24

    monkeypatch.setenv("WEFLOW_REPLY_SUGGEST", "0")
    monkeypatch.setenv("WEFLOW_REPLY_IDLE_SECONDS", "2.5")
    monkeypatch.setenv("WEFLOW_REPLY_WINDOW_HOURS", "6")
    monkeypatch.setenv("WEFLOW_REPLY_WINDOW_LIMIT", "20")
    monkeypatch.setenv("WEFLOW_REPLY_DEPTH", "facts")
    monkeypatch.setenv("WEFLOW_REPLY_MAX_ITEMS", "8")
    monkeypatch.setenv("WEFLOW_REPLY_STYLE_SAMPLES", "12")
    s = config_mod.Settings(_env_file=_NO_ENV_FILE)  # type: ignore[call-arg]
    assert s.reply_suggest is False
    assert s.reply_idle_seconds == 2.5
    assert s.reply_window_hours == 6.0
    assert s.reply_window_limit == 20
    assert s.reply_depth == "facts"
    assert s.reply_max_items == 8
    assert s.reply_style_samples == 12
