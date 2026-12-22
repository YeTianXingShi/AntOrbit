# AntOrbit

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

面向 **Antigravity（反重力）Cloud 与本地客户端** 的自部署在线网站发布与通知推送平台。

提供 **纯 Skill + 零依赖 Python 标准库 CLI** 接入方式（无需 MCP、`uvx` 或第三方包），让 Ant 可以一键将生成的网页、分析报告、数据看板或审批表单部署到你自己的服务器上供远程访问（`/s/<slug>/`），并支持通过 **Bark / ntfy** 将结果与访问链接推送到你的手机。

---

## 核心特性

- **单容器一键部署（x86_64）**：Python FastAPI + SQLite + Vue 3 管理后台打包在单个 Docker 镜像中，零外部数据库依赖。
- **零配置路径托管**：站点统一通过 `https://<your-domain>/s/<slug>/` 访问，无需泛域名解析与通配证书。
- **灵活权限与生命周期**：
  - 自定义 `slug` 或自动生成随机不可猜测 `slug`
  - 按站点可选访问密码（内置解锁页 + `Path=/s/<slug>/` 作用域 `HttpOnly` Cookie 隔离）
  - 可选 TTL 自动过期与后台定时清理
  - 复用 `slug` 原地覆盖更新静态资源时，自动保留该站点已有的表单提交与 KV 数据
- **轻量交互能力 + 内置资产（SDK & 统一 UI 样式）**：页面引入 `<script src="/_antorbit/sdk.js"></script>` 即可调用 `AntOrbit.submit()` 和 `AntOrbit.kv.*`；引入 `<link rel="stylesheet" href="/_antorbit/ui.css">` 即可直接复用 AntOrbit Slate + Sky 设计系统。
- **开箱即用的现代静态站点兼容**：自动改写 HTML/CSS 根路径至 `/s/<slug>/...`、SPA 深层路由自动注入 `<base>`、子目录 307 补尾斜杠、Clean URL（`about` → `about.html`）、单 HTML 目录自动入口、自定义 `404.html`、完整现代 MIME（`.mjs`/`.wasm`/`.woff2`/`.avif`/`.webmanifest`）、`GET`/`HEAD`、Gzip 压缩与分层 `Cache-Control` 缓存策略，发布时自动返回兼容性诊断 `warnings`。
- **全场景通知推送（Bark / ntfy）**：支持 Ant 独立推送消息、发布站点时一键推送链接、站点收到表单提交时自动推送提醒，支持点击通知直达网页与紧急级别设置。
- **纯 Skill 架构（兼容 Antigravity Cloud）**：无需 MCP Server，仅包含两个标准 Skill（`skills/antorbit/` 内置零依赖 Python 3 CLI 脚本 `scripts/antorbit.py`，`skills/antorbit-web-spec/` 强制统一设计规范）。

---

## 一、部署服务端（Docker）

预编译的 `linux/amd64` 镜像由 GitHub Actions 自动构建并发布至 GHCR：`ghcr.io/yetianxingshi/antorbit:latest`。

### 方式 A：集成 Caddy 自动反代与 HTTPS（推荐）

`antorbit` 不对外暴露宿主机端口，仅在 Docker 内网由 Caddy 自动申请并续签 SSL 证书：

```yaml
services:
  antorbit:
    image: ghcr.io/yetianxingshi/antorbit:latest
    container_name: antorbit
    restart: unless-stopped
    expose:
      - "8000"
    environment:
      ANTORBIT_ADMIN_PASSWORD: "请改成你的强密码"
      ANTORBIT_PUBLIC_URL: "https://your-domain.example.com"
      ANTORBIT_API_KEY: ""
      TZ: "Asia/Shanghai"
      ANTORBIT_DATA_DIR: "/data"
      ANTORBIT_MAX_UPLOAD_MB: "50"
      ANTORBIT_CLEANUP_INTERVAL_SEC: "300"
    volumes:
      - ./data:/data
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"

  caddy:
    image: caddy:2-alpine
    container_name: antorbit-caddy
    restart: unless-stopped
    depends_on:
      - antorbit
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    command: caddy reverse-proxy --from your-domain.example.com --to antorbit:8000
    volumes:
      - ./caddy_data:/data
      - ./caddy_config:/config
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
```

启动并查看证书签发日志：

```bash
docker compose up -d
docker compose logs -f caddy
```

> **使用 Cloudflare 代理（小黄云）时的注意事项**：
> 1. Cloudflare 的 SSL/TLS 加密模式**不要选择 `Flexible`**（会与 Caddy 自动 HTTPS 跳转形成重定向循环）。
> 2. 首次启动建议先设为 **`Full`**，待 Caddy 签发证书成功后再切换为 **`Full (strict)`**；后续续签会自动完成。
> 3. 服务器防火墙需放行 `80` 和 `443` 端口。

### 方式 B：单容器直接暴露端口（自行前置 Nginx / 仅内网使用）

可直接使用仓库根目录的 `docker-compose.yml` 与 `.env.example`：

```bash
cp .env.example .env
# 编辑 .env 设置 ANTORBIT_ADMIN_PASSWORD 和 ANTORBIT_PUBLIC_URL
docker compose up -d
```

---

## 二、服务端初始化（后台 `/admin`）

浏览器打开 `https://<你的域名>/admin/`（或 `http://<IP>:8000/admin/`），使用 `ANTORBIT_ADMIN_PASSWORD` 登录：

### 1. 生成 API Key
进入 **API 密钥** 页面 → 输入备注名（如 `antigravity-cloud`）→ 点击 **生成新 API Key** → 复制保存 `ao_...` 开头的密钥（仅展示一次）。

### 2. 配置通知渠道（Bark / ntfy）
进入 **通知渠道** 页面 → 点击 **+ 添加渠道**：

- **iOS（Bark）**：
  - 服务器地址：默认 `https://api.day.app`（支持自建 Bark）
  - Device Key：填入 Bark App 中的设备 Key
- **Android / 跨平台（ntfy）**：
  - 安卓客户端可从 [GitHub Releases](https://github.com/binwiederhier/ntfy-android)、[F-Droid](https://f-droid.org/packages/io.heckel.ntfy/) 或 Google Play 安装；服务端项目见 [binwiederhier/ntfy](https://github.com/binwiederhier/ntfy)。
  - 服务器地址：默认 `https://ntfy.sh`（支持自建 ntfy）
  - Topic：填写一个足够随机、不易猜测的主题名，并在手机端 ntfy App 订阅同一个 Topic。
  - 若使用带鉴权的自建/付费 ntfy，可填写 Access Token 或用户名/密码。

保存后点击渠道卡片上的 **测试** 按钮，手机收到推送即代表配置成功。

---

## 三、安装与配置 AntOrbit Skills（Cloud & 本地）

仓库根目录的 `skills/` 包含两个职责清晰、按需加载的 Skill：

- **`skills/antorbit/`**：发布/更新站点、查询表单提交、读写 KV、查看通知渠道、发送 Bark/ntfy 推送，内置零依赖 Python 3 CLI 脚本 `scripts/antorbit.py`。
- **`skills/antorbit-web-spec/`**：强约束统一的 **Slate + Sky 设计系统**、移动端/中文排版、4 类高频页面骨架（报告/看板/审批表/KV 工具），覆盖单文件 HTML、多文件静态站点与 Vite/Vue/React/Tailwind 构建项目。

```text
skills/
├── antorbit/
│   ├── SKILL.md
│   └── scripts/
│       └── antorbit.py
└── antorbit-web-spec/
    ├── SKILL.md
    └── references/
        ├── design-tokens.md
        ├── frameworks-and-multifile.md
        └── page-patterns.md
```

### 方式 A：在 Antigravity Cloud 中使用
1. 将 `skills/antorbit` 和 `skills/antorbit-web-spec` 两个目录分别导入到 Antigravity Skills 中。
2. 凭证配置优先级：`--server-url`/`--api-key` 参数 > 环境变量 `ANTORBIT_URL` & `ANTORBIT_API_KEY` > `~/.config/antorbit/config.json`。
3. 在 Cloud 对话中若未检测到密钥，`SKILL.md` 会引导通过安全凭证卡注入 `ANTORBIT_API_KEY`，无需在聊天里粘贴明文密钥。

### 方式 B：在本地 Antigravity 客户端使用
将 `skills/antorbit` 与 `skills/antorbit-web-spec` 复制到 `~/.gemini/config/skills/`（或项目 `.agents/skills/`）：

```bash
git clone --depth 1 https://github.com/YeTianXingShi/AntOrbit.git /tmp/AntOrbit
mkdir -p ~/.gemini/config/skills
cp -r /tmp/AntOrbit/skills/antorbit /tmp/AntOrbit/skills/antorbit-web-spec ~/.gemini/config/skills/
rm -rf /tmp/AntOrbit
```

配置凭证（任选其一）：

- **环境变量**：
  ```bash
  export ANTORBIT_URL="https://your-domain.example.com"
  export ANTORBIT_API_KEY="ao_your_api_key_here"
  ```
- **本地配置文件 `~/.config/antorbit/config.json`**：
  ```json
  {
    "ANTORBIT_URL": "https://your-domain.example.com",
    "ANTORBIT_API_KEY": "ao_your_api_key_here"
  }
  ```

> 提示：你也可以在服务端 `/admin` → **API 密钥** 页面底部直接一键复制自动填好地址与密钥的配置参考。

### 验证连通性

```bash
python3 skills/antorbit/scripts/antorbit.py list-sites
```

---

## 四、CLI 命令一览（`skills/antorbit/scripts/antorbit.py`）

零第三方依赖（仅使用 Python 3.11+ 标准库）：

| 子命令 | 说明 |
| --- | --- |
| `publish` | 发布或更新站点（支持 `--dir`、`--html-file`、`--html`、`--stdin`），支持密码、TTL、交互开关及发布即推送 |
| `list-sites` | 列出所有已托管站点及访问统计 |
| `get-site <slug>` | 查看指定 `slug` 站点的详情 |
| `update-site <slug>` | 在不重新上传文件的情况下更新站点标题、密码、TTL、交互与推送设置 |
| `delete-site <slug>` | 永久删除站点及其静态文件、表单提交和 KV 数据 |
| `submissions <slug>` | 拉取站点收到的表单/审批提交记录 |
| `kv-list` / `kv-get` / `kv-set` / `kv-delete` | 读取、写入或删除站点的轻量 JSON KV 状态 |
| `channels` | 查看服务端可用的通知渠道列表（不含敏感凭证） |
| `notify` | 向指定渠道或默认渠道发送推送（支持点击跳转 `--url`、紧急级别 `--level` 与分组 `--group`） |

---

## 五、内置浏览器 SDK（`/_antorbit/sdk.js`）

当站点开启 `--allow-submit` 或 `--kv-mode read|readwrite` 时，网页引入 `/_antorbit/sdk.js` 即可直接交互：

```html
<script src="/_antorbit/sdk.js"></script>
<script>
  // 提交表单 / 审批意见
  await window.AntOrbit.submit({ decision: 'approve', comment: 'LGTM' });

  // 读写轻量 JSON KV 状态
  const count = (await window.AntOrbit.kv.get('likes')) || 0;
  await window.AntOrbit.kv.set('likes', count + 1);
</script>
```

---

## 六、项目结构与本地开发

```text
AntOrbit/
├── server/                       # Python FastAPI 服务端（托管、交互 API、Bark/ntfy 推送、SQLite）
├── web/                          # Vue 3 + Vite + Tailwind CSS 管理后台（/admin）
├── skills/                       # 纯 Skill 目录（零依赖 CLI 脚本 + 设计规范）
│   ├── antorbit/
│   └── antorbit-web-spec/
├── tests/                        # Skill CLI 单元测试（纯标准库 unittest）
├── examples/                     # 示例页面
├── Dockerfile                    # 多阶段构建（Node 22 + Python 3.12）
├── docker-compose.yml
└── .github/workflows/docker.yml  # 自动测试 + 构建推送 linux/amd64 镜像到 GHCR
```

```bash
# 运行服务端测试
uv run --project server --extra dev pytest -v server/tests

# 运行 Skill CLI 测试（零依赖）
python3 -m unittest discover -s tests -v

# 本地启动服务端（开发模式）
uv run --project server uvicorn app.main:app --app-dir server --reload --port 8000
```

---

## 协议（License）

本项目采用 [MIT + NO CLAUDE License (`MITNC-1.0`)](LICENSE)（SPDX: `LicenseRef-MITNC-1.0`），协议上游见 [the-shop/mitnc](https://github.com/the-shop/mitnc)。

> 注：`MITNC-1.0` 属于 **source-available** 协议（因限制特定组织而不符合 OSI 开源定义第 5 条），GitHub 会将其识别为 `Other` / 自定义协议。
