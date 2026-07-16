"""回复助手前端预览（无需 WeFlow / LLM / 后端）。

同源托管 `web/dist` + 一个假的 `/api/reply-suggest/stream`（喂样例候选），
让任何开发者快速预览 / 截图 `/assist` 页面的真实渲染效果，用于 UI 回归。

前置：先构建前端产物
    cd web && npm run build

用法：
    # 1) 起预览服务，然后浏览器打开 http://127.0.0.1:8799/assist
    python scripts/preview_reply_assist.py

    # 2) 直接截图（懒加载 playwright，不进项目依赖）
    uv run --with playwright python -m playwright install chromium   # 仅首次
    uv run --with playwright python scripts/preview_reply_assist.py --screenshot tmp/assist.png

说明：
- 假 SSE 依次推 ready → message（实时气泡）→ thinking（占位）→ suggestions，再以 `: ping` 维持连接。
- 另带一个假 `/api/reply-suggest/opener`（喂样例主动发起候选），预览「帮我起个话头」按钮。
- honor 查询参数 `?n=`（截断候选条数）与 `?depth=`（在 ready/suggestions 里回显），
  方便预览前端「条数 / 深度档」切换器的联动。
- 纯 stdlib（http.server），不依赖项目后端，也不打真实网络。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

# 两个会话（两个 talker），演示「左收件箱 + 右详情 + 未读 badge」主从布局。
# 会话 A（默认激活）：徐顺丽，复用两轮样例（第 2 轮含连发气泡 bubbles）。
SESSION_A = {"talker": "wxid_a", "persona": "xsl", "display_name": "徐顺丽"}
# 会话 B（非激活，用来制造未读 badge）：薇薇薇，单轮样例。
SESSION_B = {"talker": "wxid_b", "persona": "weiwei", "display_name": "薇薇薇"}

# 会话 A 第 1 轮：对方收尾道晚安
INCOMING = "睡吧睡吧"
COACH = (
    "她说『睡吧睡吧』是在收尾、给你台阶，不是真要聊。顺着她的节奏轻轻接一下就行，"
    "别开新话题、别追问，留个温和的尾巴让她舒服睡。"
)
SUGGESTIONS = [
    {"text": "嗯呐 你也早点睡", "tone": "认真", "why": "接住她收尾，带句关心"},
    {"text": "我也眯了", "tone": "敷衍", "why": "同步状态，自然收尾"},
    {"text": "做个好梦昆明人", "tone": "调侃", "why": "接回血梗，留个暖尾巴"},
    {"text": "好 别又熬到半夜啊", "tone": "调侃", "why": "顺口提醒，贴本人习惯"},
    {"text": "晚安 牛马明天见", "tone": "调侃", "why": "用内部梗轻松道晚安"},
]

# 会话 A 第 2 轮：对方又冒出新话题（演示时间线追加 + 主线更新 + 连发气泡 bubbles）
INCOMING2 = "欸先别睡 突然想到个事"
COACH2 = (
    "她又把话头捡回来了，说明其实没那么想睡、有事想找你聊。这步顺势接住、给她说下去的空间，"
    "别急着替她下结论；连发两三句短的更像你随手回。"
)
SUGGESTIONS2 = [
    {
        "text": "咋啦你说",
        "bubbles": ["嗯？", "你说你说", "我还醒着"],
        "tone": "认真",
        "why": "连发接住，给她说的空间",
    },
    {"text": "这都能想起来 哈哈说", "tone": "调侃", "why": "轻松接梗，降她压力"},
    {"text": "嗯？", "tone": "敷衍", "why": "省力短回应，真实"},
]

# 会话 B 第 1 轮：对方随口起话头（默认激活的是 A，所以这条会变 B 的未读 badge）
INCOMING_B = "在干嘛呢"
COACH_B = "她随口起个话头，多半是想找点由头聊两句。轻松接一下、反问回去，把球递回给她就行。"
SUGGESTIONS_B = [
    {"text": "刚忙完 瘫着呢 你呢", "tone": "认真", "why": "如实交代再反问，递回话头"},
    {"text": "没干嘛 等你来找我啊", "tone": "调侃", "why": "轻松撩一下，氛围拉起来"},
    {"text": "划水 哈哈", "tone": "敷衍", "why": "省力短回应，真实自然"},
]

# 「帮我起个话头」主动发起的 mock 返回（对方没新消息时，点按钮一次性生成）
OPENER_COACH = (
    "她最近没动静，但你俩上次聊得不错，现在主动找她不突兀。别上来就『在吗』，"
    "顺着上次的回血梗轻轻起个头，给她个好接的话茬就行。"
)
OPENER_ITEMS = [
    {
        "text": "昆明人 回血了没",
        "bubbles": ["欸", "昆明人", "这周回血了没"],
        "tone": "调侃",
        "why": "接内部梗起头，好接",
    },
    {"text": "突然想起你上次说的那事 后来咋样了", "tone": "认真", "why": "接续未完话题，自然"},
    {"text": "周末有安排没", "tone": "试探", "why": "轻抛由头，留空间"},
]

# 「深度分析」mock 返回（点按钮一次性产出判读 + 可选路线）
ANALYSIS = {
    "analysis": {
        "read": (
            "她最近聊天频率降了、回复也短，但还在主动找你，多半是工作累+有点没安全感，"
            "想被在意又不想显得黏人。这段关系处在『熟但没挑明』的暧昧期。"
        ),
        "signals": [
            "近 3 天消息间隔从分钟级拉到小时级（取证：chat 表）",
            "上周提过『最近忙到没时间』（L1 检索命中）",
            "仍会主动起话头，说明没冷掉，只是没力气",
        ],
        "pitfalls": ["别追问『怎么不理我』显得查岗", "别一次抛太多话题压她", "别急着挑明关系"],
    },
    "routes": [
        {
            "id": "r1",
            "title": "轻关心不施压",
            "direction": "顺着她的累，递一句不用回的关心，把节奏交给她。",
            "why": "她缺的是被在意，不是被追问",
            "risk": "太频繁会像查岗",
            "sample": "今天又加班啦？别太拼，记得吃口热的",
        },
        {
            "id": "r2",
            "title": "回血梗接续",
            "direction": "捡回你俩的『回血』内部梗，用熟悉的轻松感拉近，不谈正事。",
            "why": "内部梗门槛低、好接",
            "risk": "她太累时可能没心情玩梗",
            "sample": "昆明人 这周回血进度百分之几了",
        },
        {
            "id": "r3",
            "title": "给个具体由头",
            "direction": "抛一个低门槛的线下/具体由头，把暧昧往前推一小步。",
            "why": "关系到了可以加点确定性的阶段",
            "risk": "推太快可能把她吓退",
        },
    ],
}


def _make_handler() -> type[BaseHTTPRequestHandler]:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 静音
            pass

        def _json(self, obj: dict) -> None:
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _sse(self, query: dict[str, list[str]]) -> None:
            depth = (query.get("depth") or ["l5"])[0]
            try:
                n = int((query.get("n") or ["5"])[0])
            except ValueError:
                n = 5

            def cap(rows: list[dict]) -> list[dict]:
                return rows[: max(1, min(n, len(rows)))]

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def emit(obj: dict) -> None:
                self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()

            # ready 带两个会话；前端默认选中 sessions[0]（即会话 A）。
            emit(
                {
                    "type": "ready",
                    "depth": depth,
                    "window_hours": 24,
                    "sessions": [SESSION_A, SESSION_B],
                }
            )
            # 会话 A 第 1 轮（turn_id=1，A 各自从 1 起）：先实时消息气泡 → thinking 占位 → 候选
            time.sleep(0.3)
            emit(
                {
                    "type": "message",
                    "talker": SESSION_A["talker"],
                    "text": INCOMING,
                    "timestamp": 1779164586,
                    "rawid": "a-1",
                }
            )
            time.sleep(0.3)
            emit({"type": "thinking", "talker": SESSION_A["talker"], "turn_id": 1})
            time.sleep(0.5)
            emit(
                {
                    "type": "suggestions",
                    "talker": SESSION_A["talker"],
                    "items": cap(SUGGESTIONS),
                    "coach": COACH,
                    "depth": depth,
                    "window_hours": 24,
                    "turn_id": 1,
                }
            )
            # 会话 B 第 1 轮（turn_id=1，B 各自从 1 起）：默认激活的是 A，这条变 B 未读 badge
            time.sleep(0.5)
            emit(
                {
                    "type": "message",
                    "talker": SESSION_B["talker"],
                    "text": INCOMING_B,
                    "timestamp": 1779164620,
                    "rawid": "b-1",
                }
            )
            time.sleep(0.3)
            emit({"type": "thinking", "talker": SESSION_B["talker"], "turn_id": 1})
            time.sleep(0.5)
            emit(
                {
                    "type": "suggestions",
                    "talker": SESSION_B["talker"],
                    "items": cap(SUGGESTIONS_B),
                    "coach": COACH_B,
                    "depth": depth,
                    "window_hours": 24,
                    "turn_id": 1,
                }
            )
            # 会话 A 第 2 轮（turn_id=2）：演示连发两条实时气泡 + 时间线追加 + 主线更新 + 连发候选
            time.sleep(0.8)
            emit(
                {
                    "type": "message",
                    "talker": SESSION_A["talker"],
                    "text": INCOMING2,
                    "timestamp": 1779164660,
                    "rawid": "a-2",
                }
            )
            time.sleep(0.4)
            emit(
                {
                    "type": "message",
                    "talker": SESSION_A["talker"],
                    "text": "你今天有空吗",
                    "timestamp": 1779164665,
                    "rawid": "a-3",
                }
            )
            time.sleep(0.3)
            emit({"type": "thinking", "talker": SESSION_A["talker"], "turn_id": 2})
            time.sleep(0.5)
            emit(
                {
                    "type": "suggestions",
                    "talker": SESSION_A["talker"],
                    "items": cap(SUGGESTIONS2),
                    "coach": COACH2,
                    "depth": depth,
                    "window_hours": 24,
                    "turn_id": 2,
                }
            )
            for _ in range(60):
                time.sleep(1)
                try:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/reply-suggest/route"):
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError:
                    body = {}
                return self._json(
                    {
                        "talker": body.get("talker", ""),
                        "active": body.get("route") is not None,
                    }
                )
            self.send_response(404)
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/me":
                return self._json({"auth_enabled": False, "is_admin": True, "share": None})
            if path == "/api/share/current":
                return self._json({"share": None})
            if path.startswith("/api/reply-suggest/opener"):
                q = parse_qs(parsed.query)
                talker = (q.get("talker") or [""])[0]
                try:
                    n = int((q.get("n") or ["5"])[0])
                except ValueError:
                    n = 5
                return self._json(
                    {
                        "talker": talker,
                        "coach": OPENER_COACH,
                        "items": OPENER_ITEMS[: max(1, min(n, len(OPENER_ITEMS)))],
                    }
                )
            if path.startswith("/api/reply-suggest/analyze"):
                q = parse_qs(parsed.query)
                talker = (q.get("talker") or [""])[0]
                time.sleep(0.4)  # 模拟深度分析的耗时，便于截到「分析中…」
                return self._json({"talker": talker, **ANALYSIS})
            if path.startswith("/api/reply-suggest/stream"):
                return self._sse(parse_qs(parsed.query))
            rel = path.lstrip("/")
            fp = DIST / rel
            if rel and fp.is_file():
                data = fp.read_bytes()
                ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            index = (DIST / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(index)))
            self.end_headers()
            self.wfile.write(index)

    return H


def _screenshot(url: str, out: Path) -> None:
    """懒加载 playwright，截 /assist 全页图。"""
    from playwright.sync_api import sync_playwright  # 延迟导入，不进项目依赖

    out.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 900, "height": 1100}, device_scale_factor=2)
        # 不等 networkidle：SSE 长连会让网络一直不空闲；直接等候选卡渲染。
        page.goto(url, wait_until="domcontentloaded")
        # 等会话 A 第 2 轮的连发气泡渲染出来，确保截到完整时间线 + bubbles
        page.wait_for_selector("text=我还醒着", timeout=15000)
        # 等收件箱里会话 B 的名字出现，确保两个会话都进了收件箱
        page.wait_for_selector("text=薇薇薇", timeout=15000)
        # 点「帮我起个话头」，截到主动发起 turn（含 opener 候选与连发气泡）
        page.click("text=帮我起个话头")
        page.wait_for_selector("text=这周回血了没", timeout=15000)
        # 点「深度分析」，等分析面板出来，再选中第一条路线（出现「当前路线」pill）
        page.click("text=深度分析")
        page.wait_for_selector("text=可选聊天路线", timeout=15000)
        page.get_by_role("button", name="选这条").first.click()
        page.wait_for_selector("text=当前路线：", timeout=15000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(out), full_page=True)
        browser.close()
    print(f"已截图 → {out}")


def main() -> int:
    ap = argparse.ArgumentParser(description="回复助手前端预览（mock SSE，无需后端/WeFlow）")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--screenshot", metavar="PATH", help="截图到指定路径后退出（需 playwright）")
    args = ap.parse_args()

    if not (DIST / "index.html").is_file():
        print(f"未找到 {DIST}/index.html，请先 `cd web && npm run build`")
        return 1

    server = ThreadingHTTPServer(("127.0.0.1", args.port), _make_handler())
    base = f"http://127.0.0.1:{args.port}"
    if args.screenshot:
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            _screenshot(f"{base}/assist", Path(args.screenshot))
        finally:
            server.shutdown()
        return 0

    print(f"预览中：{base}/assist （Ctrl-C 退出）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
