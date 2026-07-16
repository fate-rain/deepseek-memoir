# 回复助手（Reply Assist）

针对某个微信会话的「实时候选 + 军师参谋」工作台：一条 SSE 订阅 WeFlow 全局
推送流，对方来消息就静默防抖、拉近窗口、按深度生成 N 条可直接复制的候选回复，
并给一段军师点评。全程零常驻进程，**仅部署者本人可用**。

- 后端核心：[`server/reply_suggest.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/server/reply_suggest.py)（订阅 + 防抖 + 会话态）
- 生成器：[`analyzer/agent.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/agent.py)（`suggest_*` / `stream_suggest_*` / `analyze_scene`）
- 历史归档：[`server/reply_history.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/server/reply_history.py)（per-persona sqlite）
- HTTP 端点：[`server/app.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/server/app.py) 的 `/api/reply-suggest/*`
- 前端：[`web/src/routes/assist/Assist.tsx`](https://github.com/fate-rain/deepseek-memoir/blob/main/web/src/routes/assist/Assist.tsx)

## 1. 定位与边界

| 维度 | 约定 |
|---|---|
| 触发源 | WeFlow `GET /api/v1/push/messages` 全局 SSE（只推**对方**消息） |
| 常驻 | 无。一条 server SSE 连接活着才工作，断开即停 |
| 覆盖范围 | 所有在 registry（`data/personas.sqlite`）配了 `weflow_talker` 的 persona（多会话多路复用） |
| 鉴权 | `auth_enabled() && !is_admin` 一律 403；dev/demo 关 auth 时放行（与 `/admin` 一致） |
| 开关 | `WEFLOW_REPLY_SUGGEST=0` 关闭；关闭时所有端点直接报错/403 |
| 前置 | 需配 `WEFLOW_API_TOKEN` 且至少一个 persona 有 `weflow_talker`，否则 `ready` 前报错 |

助手围绕三个**正交**维度组织：三档深度（快慢/准度）、战略分支（route，git 式）、
长期目标（goal，北极星）。三者互不耦合，可任意组合。

## 2. 端到端数据流

```mermaid
sequenceDiagram
    participant WF as WeFlow push 流
    participant S as stream_reply_suggestions
    participant P as pull_recent_window
    participant G as 生成器(agent.py)
    participant H as reply_history
    participant FE as 前端 Assist.tsx

    S->>FE: ready（sessions + 各自 head/branches/goal）
    WF-->>S: message.new（对方一条）
    S->>H: record_msg（按 rawid 去重）
    S->>FE: message（逐条一个气泡）
    Note over S: 逐 talker 防抖：pending>0 且静默≥idle
    S->>FE: thinking（turn_id 占位）
    S->>P: pull 近 window_hours 窗口（双向）
    P-->>G: 窗口消息
    Note over G: 末条是我方? → followup；<br/>depth==tools? → 工具流；否则 快/准
    G-->>FE: reasoning_delta / tool_call / tool_result / reply_item（流式）
    G-->>S: 最终 {items, coach, kind}
    S->>H: record_turn → history_id
    S->>FE: suggestions（items + coach + history_id）
    Note over S: 轮尾 save_session（推进 HEAD 的 thread）
```

关键点：

- **逐 talker 独立防抖**：`_due_talkers` 挑出「有积压 `pending>0` 且距上次消息静默
  ≥ `reply_idle_seconds`」的会话，各自成轮，互不干扰。
- **防抖窗口内热更新**：每轮开跑前 `load_session` 重读，拾取两轮之间发生的
  `/route`、`/goal` 改动（thread 以文件为准）。轮内发生的改动等下一轮（单部署者低并发，可接受）。
- **`self_tail` 分叉**：WeFlow 只推对方消息，但 `pull_recent_window` 拉的是**双向**窗口，
  故窗口末条可能是我方（我已抢先回过）。此时不生成「回我自己」的候选，转
  `suggest_proactive_openers`（followup），让助手不因我方收尾而沉默。

## 3. 三档深度

前端 `depth` 三档（localStorage `weflow:reply-depth`，默认 `l5`），后端
`REPLY_DEPTHS = ("l5", "facts", "tools")`，非白名单回退 `l5`。

| 档位 | 前端标签 | 生成器 | 注入上下文 | 取舍 |
|---|---|---|---|---|
| `l5` | 快 | `suggest_replies(depth="l5")` | L5 关系全景档案 | 几秒出候选，无取证 |
| `facts` | 准 | `suggest_replies(depth="facts")` | L5 + 长期事实摘要 | 略慢，事实更稳 |
| `tools` | 最准 | `suggest_replies_with_tools` | L5 + 现查历史（工具取证） | 最慢，可回溯原始消息 |

- 生成用 `MODEL_PRO`，`thinking=False`、`temperature=0.8`，视角固定 `p1`（我方回对方）。
- 自我风格样本（`_self_style_samples`）注入，让候选贴合本人语气。
- 空窗口 / 无 L5 / 任何异常都返回 `{coach:'', items:[]}`，**绝不抛**。

## 4. SSE 事件协议

所有事件都是一个 JSON dict，由 `app.py` 包成 `data: <json>` 下发。多会话流里每个
过程事件都带 `talker` 定位、`turn_id` 供前端按轮填回。

| 事件 | 关键字段 | 含义 |
|---|---|---|
| `ready` | `depth` `window_hours` `sessions[]` | 首帧；每个 session 带 `head` `goal` `branches[]` |
| `message` | `talker` `text` `timestamp` `rawid` | 对方一条消息实时回显（逐条一气泡） |
| `thinking` | `talker` `turn_id` | 防抖触发、LLM 开跑前占位 |
| `reasoning_delta` | `talker` `turn_id` `text` | 思考增量（拼到末尾 reasoning 段） |
| `tool_call` | `talker` `turn_id` `id` `name` `args` | 工具调用（tools 档） |
| `tool_result` | `talker` `turn_id` `id` `result` | 工具返回 |
| `reply_item` | `talker` `turn_id` `item` | 候选渐进冒出（`{text,tone,why}`） |
| `coach` | `talker` `text` | 军师主线增量 |
| `suggestions` | `talker` `turn_id` `items` `coach` `kind` `history_id?` | 收尾定稿；`history_id` 写库成功才带 |
| `analysis` | `talker` `analysis` `routes` | 深度分析收尾（仅 `/analyze`） |
| `error` | `message` | 错误 |

`kind`：`reply`（普通回复）/ `followup`（我方收尾后的接话）/ `opener`（主动起话头）。
`suggestions` 无 `history_id` 说明本轮未落库（无候选 / best-effort 写库失败）。

## 5. 战略分支（route / branch）

git 式的关系推进分支，落在 `reply_session.json` 的 `branches`。

- **HEAD**：当前生效分支 id；`main` = 「自由判断」（不注入战术）。
- **一条分支**：`{id, title, direction, risk, thread}`，前三者是战略身份，`thread`
  是这条分支**自己累积的军师主线**。
- **checkout / 新建**：`POST /route`。`route=null` → 回 `main`（不删任何分支）；
  `route.id` 命中已有分支 → 只切 HEAD、保留其 thread；未命中 → 用 `title/direction/risk`
  新建后 checkout。
- **thread 只推进 HEAD**：每轮 `coach` 只写回当前 HEAD 分支的 `thread`，切换分支即切换主线。
- 路线来源：深度分析（`/analyze`）产出 2~3 条 `routes`，用户选中即 checkout 成分支。

`compose_directive` 把 goal + HEAD 战术拼成作战指令喂给生成器（`main` 分支不带战术）。

## 6. 长期目标（goal / 北极星）

用户为某会话设定的长期意图，与分支**正交**，恒定影响判读与候选。

- `POST /goal` 设置 / 清除（空串），落 `reply_session.json` 的 `goal`（≤500 字）。
- 前端 `GoalBar`：自由文本 + 预设 chip（深入发展 / 维持现状 / 降温收尾 / 设边界），
  ⌘/Ctrl+Enter 保存。
- 进 `compose_directive` 顶一行「【我的长期目标】…（接下来的判读与候选都要服务这个目标）」。
- **陈旧守卫不清 goal**：整份会话态超 `window_hours` 未更新会清空所有分支 thread，
  但 goal 是长期意图，恒按原值读回。

## 7. 深度分析（analyze）

`GET /analyze` 一次性全场景判读，**不落库**（现状）。

- 输出 `{analysis: {read, signals, pitfalls}, routes: [{id,title,direction,why,risk}]}`。
- 流式透出取证 + 思考过程（`reasoning_delta` / `tool_call` / `tool_result`），末尾一次性下发 `analysis`。
- `max_routes` 由 `?n=` 决定（clamp `[1,5]`，默认 3）。
- 读当前会话 goal 一并喂入，让路线服务长期目标。
- 前端 `SceneAnalysisPanel` 展示，选中某 route → `selectRoute` → checkout 成分支。

## 8. 主动起话头（opener）

对方没新消息时帮我方主动开场 / 接续，复用 reply 的拟人化机制。

两条路径：

1. **自动**：主链路里 `self_tail`（窗口末条是我方）→ `stream_suggest_proactive_openers`，
   `kind=followup`，随普通轮落库。
2. **手动**：`GET /opener` 端点，前端「帮我起个话头」按钮。前端回传当前 `coach` 作
   `prior_thread`，让话头在军师主线上增量修正。`kind=opener`，落库后回 `history_id`。

与 `suggest_replies` 的关键区别：**不要求窗口非空、不因末条是我方而短路**。

## 9. 会话态持久化（reply_session.json）

per-persona 一份，`reply_session_path(persona)`，原子写入。

```json
{
  "version": 2,
  "talker": "wxid_xxx",
  "head": "main",
  "turn_seq": 42,
  "branches": [{"id": "main", "title": "", "direction": "", "risk": "", "thread": "…"}],
  "goal": "…",
  "updated_at": 1720000000.0
}
```

- **自愈**：文件缺失 / 损坏 / `talker` 不符（对方换号）→ `_fresh_state()`（空 main、空 goal）。
- **v1→v2 迁移**：旧版单 `thread` 字段 → 落成 main 分支的 thread。
- **陈旧守卫**：`now - updated_at > window_hours*3600` → 清空所有分支 thread（保留分支身份、
  head、turn_seq、goal）。
- `head` 指向不存在分支 → 回落 main；永远保证含 main。
- `turn_seq` 仅由生成器单调推进；防抖窗口的 reload 只取 `branches/head/goal`、丢弃文件 turn_seq。

## 10. 历史归档（reply_history sqlite）

per-persona `reply_history_db_path(persona)`，逐轮追加、分页回看。**旁路 best-effort**：
所有写函数吞异常，绝不打断 SSE / opener。

```sql
entries(
  id PK AUTOINCREMENT, talker, kind[msg|turn], created_at,
  ref_id, text, turn_mode, items_json, coach, copied_item
)
```

- **去重**：仅 `msg` 按 `rawid`（部分唯一索引 `talker+ref_id WHERE kind='msg'`）；`turn` 不去重。
- **分页**：`query(before, limit)` 倒序取、`reversed` 回旧→新，`next_cursor` = 本页最旧 id。
- **稳定 id**：`msg` 带 `rawid`，前端据此与实时 SSE 消息统一生成 `r-<rawid>`，跨「历史/实时」两源去重。
- 前端时间线上滑到顶自动拉更早（游标 `cursor`），首页合并只保留未落库的 in-flight 轮。

## 11. 复制上报

`POST /copy` 上报某轮复制了第几条候选，`mark_copied` 回写 `entries.copied_item`。前端
乐观置 `copiedItem`，历史时间线里高亮显示当时选了哪条。

## 12. HTTP 端点一览

所有端点前缀 `/api/reply-suggest`，均要求部署者本人（`is_admin`）+ `WEFLOW_REPLY_SUGGEST=1`。

| 方法 | 路径 | 入参 | 作用 |
|---|---|---|---|
| GET | `/stream` | `depth?` `hours?` `n?` | 多会话 SSE 主链路 |
| GET | `/opener` | `talker` `n?` `prior_thread?` | 主动起话头 SSE |
| GET | `/analyze` | `talker` `n?` | 深度分析 SSE |
| GET | `/history` | `talker` `before?` `limit=30` | 分页历史时间线 |
| POST | `/route` | `{talker, route?}` | checkout / 新建战略分支 |
| POST | `/goal` | `{talker, goal}` | 设置 / 清除长期目标 |
| POST | `/copy` | `{talker, history_id, item}` | 复制上报 |

## 13. 配置项

全部 `analyzer/config.py`，env 前缀 `WEFLOW_`。

| env | 默认 | 作用 |
|---|---|---|
| `WEFLOW_REPLY_SUGGEST` | 1 | 总开关 |
| `WEFLOW_API_BASE` | — | WeFlow 服务地址 |
| `WEFLOW_API_TOKEN` | — | 订阅 / pull 令牌（必配才生效） |
| `WEFLOW_REPLY_IDLE_SECONDS` | 10.0 | 逐 talker 防抖静默秒数 |
| `WEFLOW_REPLY_WINDOW_HOURS` | 24.0 | pull 近窗口小时数（clamp `(0.1, 168]`） |
| `WEFLOW_REPLY_WINDOW_LIMIT` | 500 | 窗口消息条数上限 |
| `WEFLOW_REPLY_DEPTH` | l5 | 默认深度档 |
| `WEFLOW_REPLY_MAX_ITEMS` | 5 | 默认候选条数（clamp `[1,8]`） |

query 覆盖优先级：`?depth=/?hours=/?n=` > env > 兜底。

## 14. 前端结构（Assist.tsx）

- **守卫壳**：`auth_enabled && !isAdmin` 挡在门外，否则渲染 `AssistWorkspace`。
- **多会话态**：`sessions: Record<talker, SessionState>`，单会话只是长度为 1 的特例。
  每会话独立 entries / coach / head / branches / goal / unread / analysis / 历史游标。
- **统一时间线**：消息气泡 + 候选轮按到达顺序混排；历史与实时同一条 `Entry` 结构，
  跨源按稳定 id 去重。
- **收件箱**：左侧列会话，按 `lastActivityAt` 排序，带未读红点 + thinking 琥珀点 + coach 预览。
- **设置抽屉**：深度 + 条数、长期目标、深度分析 / 起话头按钮、分支 chip、分析结果面板。
- **滚动**：贴底自动跟随、不贴底来新消息给「有新消息」浮钮、上滑到顶加载更早（滚动位置补偿）。
- **重连**：切档位 / 手动 / 非主动断开 3s 后自动重连；重连即清 UI 回初始态，靠 `ready` 重建。
