# persona 管理

`persona` 是数据命名空间：每个 persona 在 `data/personas/<id>/` 下有独立的全部产物，删 persona = `rm -rf data/personas/<id>/ data/raws/<id>/`。

## 配置

persona 元数据（`display_name` / `weflow_talker` / `default`）存 `data/personas.sqlite`
（registry，见 [`analyzer/personas_store.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/personas_store.py)），
由**管理后台「档案」tab** 增删改查，不再手改 yaml（已废弃 `config/personas.yaml`）。

- **`display_name`**：前端顶部显示 / `/api/meta` 返回
- **`weflow_talker`**：配了才参与 WeFlow 实时同步（可空）
- **`default`**：server 端 `_resolve_persona(request)` 在未登录或 `WEFLOW_AUTH_ENABLED=0` 时返回的值
- registry 为空时兜底单 persona `demo`（display_name=示例对象），保开箱即用

## 管理后台「档案」tab

登记 persona、改名、设默认、上传原始语料（`full_*.jsonl`）、删除登记，都在这里操作。

推荐用「**上传语料**」一步登记：选 WeFlow 导出的 `full_*.jsonl`，后端从 header/member
自动识别对方昵称（`meta.name`）、对方 wxid（`meta.ownerId` 排除本人）并按 wxid 确定性
生成 persona id，确认框预填这些字段（可微调）后一键建档 + 落 raws。若该对方（相同 wxid）
已登记，会提示改为**覆盖其语料**而非新建。没有语料、想先占位时用「新建空档」手填。

上传语料只负责落 `data/raws/<id>/` + 登记，蒸馏去「运行」tab 触发。删除 persona 只删
registry 条目，物理数据（`data/personas/<id>/` 与 raws）保留，可重新登记恢复。

## 命令

```bash
# 新 persona 跑流水线（persona 需先在「档案」tab 登记）
python run_pipeline.py --persona myproject

# 增量合并新导出
python scripts/merge_raws.py myproject incr_*.jsonl --apply

# 列出现有 persona
python -c "from analyzer.paths import list_existing_personas; print(list_existing_personas())"

# 物理删 persona 数据（registry 条目请在「档案」tab 删）
rm -rf data/personas/myproject data/raws/myproject
```

## 实现要点

- 所有路径函数 [`analyzer/paths.py:<name>_path(persona_id)`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/paths.py) 都显式接 persona 参数，禁止从 env / thread-local 偷读
- 所有 LLM 调用 [`analyzer/client.py:call_llm`](https://github.com/fate-rain/deepseek-memoir/blob/main/analyzer/client.py) 必须传 `persona=` 关键字（P1-5 起删除 `'default'` 兜底）
- LLM cache / call log per-persona 独立：删 persona 不会泄漏到其他 persona 的 `llm_cache.duckdb`

## 多人共享部署

管理员体系与分享体系完全独立：管理员用令牌登录管理一切；分享凭证只是某 persona
的访问链接（绑 persona + 允许视角白名单，视角由访客自选），不是用户账号。

```bash
export WEFLOW_AUTH_ENABLED=1
python scripts/init_admin.py            # 铸管理员令牌 + 打印登录链接 /?k=<token>
python -m server.run                    # 起服务
# 浏览器打开 /?k= → 进「分享」tab → 选 persona + 勾视角 → 生成 /?s= 链接发给访客
```

管理员打开分享链接（`?s=`）只切换预览的 persona，管理员身份不受影响。
详见 [`server/admin_shares.py`](https://github.com/fate-rain/deepseek-memoir/blob/main/server/admin_shares.py) 与 [配置参考](../CONFIG.md)。
