"""按版本目录加载 prompt 文件。

- 目录布局：`prompts/{version}/{name}.md`
- 默认版本：`v1`；可通过 env `WEFLOW_PROMPT_VERSION` 切到 `v2` / 自定义版本
- 落地新版本无需改 Python 代码：复制 `prompts/v1` 到 `prompts/v2`，按需改文件，再 `WEFLOW_PROMPT_VERSION=v2` 跑即可

`load_prompt` 返回原始文件内容（含末尾换行）；调用方按需 `rstrip('\\n')`。
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

PROMPTS_ROOT = Path(__file__).resolve().parent.parent / "prompts"


def current_version() -> str:
    """读取当前 prompt 版本（env 优先，缺省 `v1`）。"""
    return os.environ.get("WEFLOW_PROMPT_VERSION", "v1")


@functools.lru_cache(maxsize=128)
def load_prompt(name: str, version: str | None = None) -> str:
    """读取 prompts/{version}/{name}.md 的原始内容。

    - `name`：不含扩展名（如 `l1_system`、`chat_objective`）
    - `version=None` 时取 `current_version()`
    - 文件缺失会抛 `FileNotFoundError`，方便定位 prompt 漏迁
    - 模块级 LRU 缓存：进程内反复加载零开销；切版本需 `load_prompt.cache_clear()` 后重读
    """
    v = version or current_version()
    path = PROMPTS_ROOT / v / f"{name}.md"
    return path.read_text(encoding="utf-8")
