"""开发期启动：python -m server.run（或 python server/run.py）。

绑定 0.0.0.0:8787，方便同 wifi 手机直接访问 http://<mac-ip>:8787。
默认开启 --reload，编辑 analyzer/ 或 server/ 都会热加载。
"""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

# 兼容 `python server/run.py` 直接运行：把项目根加入 sys.path，
# 否则 uvicorn 无法 import "server.app"。
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> None:
    uvicorn.run(
        "server.app:app",
        host="0.0.0.0",
        port=8787,
        reload=True,
        reload_dirs=["server", "analyzer"],
    )


if __name__ == "__main__":
    main()
