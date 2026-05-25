"""server 启动入口：python -m server.run（或 python server/run.py）。

env 开关（O3-1）：
- `WEFLOW_BIND_HOST` (默认 0.0.0.0)：容器内 expose，本机 launchd 部署可改 127.0.0.1
- `WEFLOW_BIND_PORT` (默认 8787)
- `WEFLOW_DEV` (默认 0)：=1 时开启 uvicorn --reload + 监听 server/ analyzer/

默认（无 env）= 生产模式，单进程 serve API + web/dist 静态文件（详见 server/app.py 末段 mount）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

# 兼容 `python server/run.py` 直接运行：把项目根加入 sys.path，
# 否则 uvicorn 无法 import "server.app"。
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    host = os.environ.get("WEFLOW_BIND_HOST", "0.0.0.0")
    port = int(os.environ.get("WEFLOW_BIND_PORT", "8787"))
    dev = _env_truthy("WEFLOW_DEV")

    reload_kwargs: dict = {}
    if dev:
        reload_kwargs = {"reload": True, "reload_dirs": ["server", "analyzer"]}

    uvicorn.run("server.app:app", host=host, port=port, **reload_kwargs)


if __name__ == "__main__":
    main()
