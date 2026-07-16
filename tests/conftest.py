"""pytest 全局 fixtures。

约定：
- `tmp_persona_dir`：在 tmp_path 下建一份 demo persona 数据骨架，
  通过 WEFLOW_DATA_DIR 环境变量切根目录，自动隔离不污染真实 data/
- `mock_llm`：补 litellm.completion + analyzer.client.call_llm_* 系列函数的 mock
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def tmp_persona_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 WEFLOW_DATA_DIR 指到 tmp_path/data，建好 demo persona 目录骨架。"""
    data_dir = tmp_path / "data"
    persona_dir = data_dir / "personas" / "demo"
    raws_dir = data_dir / "raws" / "demo"
    persona_dir.mkdir(parents=True)
    raws_dir.mkdir(parents=True)
    monkeypatch.setenv("WEFLOW_DATA_DIR", str(data_dir))
    return persona_dir


@pytest.fixture
def personas_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离 personas_store：把 data_dir 指到 tmp，落 tmp/data/personas.sqlite。

    关键：patch personas_store 模块**实际持有**的那个 settings 对象（import 期绑定的
    原始单例），而非 config.get_settings()——后者在别的 test 调过 reload_settings() 后
    会变成另一个实例，patch 它对 personas_store 无效，会误读真实 data/。前后各 reset 连接。
    """
    from analyzer import personas_store

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(personas_store.settings, "data_dir", data_dir)
    personas_store.reset_con_for_tests()
    yield personas_store
    personas_store.reset_con_for_tests()


@pytest.fixture
def fake_llm_response(monkeypatch: pytest.MonkeyPatch):
    """patch analyzer.client.call_llm / call_llm_json 返回固定 dummy 响应。

    返回一个 setter 函数，测试里可以 `fake_llm_response(text="...")` 或
    `fake_llm_response(json_obj={...})` 动态切换 mock 返回。
    """
    state = {"text": "ok", "json_obj": {"answer": "ok"}}

    def setter(text: str | None = None, json_obj: dict | None = None) -> None:
        if text is not None:
            state["text"] = text
        if json_obj is not None:
            state["json_obj"] = json_obj

    def _fake_call_llm(*_args, **_kwargs):
        return state["text"]

    def _fake_call_llm_json(*_args, **_kwargs):
        return state["json_obj"]

    monkeypatch.setattr("analyzer.client.call_llm", _fake_call_llm, raising=False)
    monkeypatch.setattr("analyzer.client.call_llm_json", _fake_call_llm_json, raising=False)
    return setter


@pytest.fixture(autouse=True)
def _block_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """自动屏蔽任何真实 LLM API 调用，防止测试意外烧 API 费用。

    如果某个 test 真的需要打外网（一般不该），用 `@pytest.mark.allow_network` 反屏蔽。
    """
    request = os.environ.get("PYTEST_CURRENT_TEST", "")
    if "allow_network" in request:
        return
    import litellm

    def _denied(*_args, **_kwargs):
        raise RuntimeError(
            "测试中不允许真实 litellm.completion 调用。"
            "用 fake_llm_response fixture 或 monkeypatch.setattr 替换。"
        )

    monkeypatch.setattr(litellm, "completion", _denied)
