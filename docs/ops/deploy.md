# Docker 部署

> 单容器部署，定位单机自部署；不做 k8s helm / 多副本。

## 一键启动

```bash
git clone https://github.com/fate-rain/deepseek-memoir.git
cd deepseek-memoir
cp .env.example .env                # 编辑填入 DEEPSEEK_API_KEY
make demo                           # 跑预烘焙 demo
# 或：直接挂自己的 data/
docker compose up -d
```

镜像约 1.7GB（CPU torch + python 全套，向量模型 lazy 下载）。
首次 chat 触发 `search_l1` 时从 HuggingFace 拉模型（默认 bge-base-zh-v1.5 约 409MB → docker named volume `hf_cache`）。

## 文件结构

- [`Dockerfile`](https://github.com/fate-rain/deepseek-memoir/blob/main/Dockerfile) —— 多阶段 build → runtime
- [`docker-compose.yml`](https://github.com/fate-rain/deepseek-memoir/blob/main/docker-compose.yml) —— 单服务 + volume 挂 `./data`
- [`Makefile`](https://github.com/fate-rain/deepseek-memoir/blob/main/Makefile) —— `make demo` / `make warm` / `make up` / `make down` / `make clean`

## 持久化

```yaml
volumes:
  - ./data:/app/data                # 用户数据
  - hf_cache:/root/.cache/huggingface   # 向量模型缓存
```

升级镜像（`make build` 或 `docker compose pull`）时数据不丢。

## 反向代理（caddy）

> 演示用，多人共享 / 公网暴露务必先 `WEFLOW_AUTH_ENABLED=1`。

```caddy
weflow.your-domain.com {
    reverse_proxy localhost:8787
}
```

完整 caddy / nginx / Traefik 配置（含 SSE EventStream 透传）见后续 v0.2 文档。

## 鉴权

启用管理员令牌 + 分享凭证鉴权（`WEFLOW_AUTH_ENABLED=1`）：

```bash
docker compose exec app python scripts/init_admin.py
# → 拿到一次性登录链接 /?k=<token>，浏览器打开即成为管理员
# 管理员进「分享」tab 为各 persona 生成访问链接 /?s=<token> 发给访客
```

详见 [persona 管理 §多人共享部署](../usage/persona.md#多人共享部署)。

## 不做

- k8s helm chart（单机定位）
- GPU 镜像变体（向量模型 CPU 够用）
- hosted demo（违背"数据不离机"理念）
