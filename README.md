# 抖音直播轮播盒（Docker）

一个轻量的自建直播观看/监控容器：**后台常驻拉流 + Web 界面播放监控 + 自动轮播 + 手动添加分享链接**。

> 仅用于个人合法观看、调试与技术学习。请遵守抖音服务条款与版权法规，不要用于公开转播、绕过访问控制或商业分发。本项目不破解、不绕过任何加密或权限校验。

## 特性

- **后台常驻**：拉流与 HLS 切片运行在容器内，与浏览器是否打开无关；关掉网页、断开连接都不影响后台继续播放。
- **零转码**：`ffmpeg -c copy` 直接把直播流切成 HLS 分片，CPU 占用很低，不重新编码。
- **自动轮播**：按设定间隔在播放列表中顺序切换，主播下播/链接失效时自动跳过。
- **灵活输入**：支持抖音分享链接（`v.douyin.com/...`）、直播间页面链接，也支持 `.m3u8` / `.flv` 直链。
- **Web 监控**：单页界面实时显示当前主播、画质、已播时长、轮播倒计时、错误信息和播放列表。
- **配置持久化**：播放列表与设置保存在 `data/config.json`，可通过 Docker 卷持久化。

## 快速开始

```bash
# 在 project 目录下
docker compose up -d --build
```

然后访问：

```
http://服务器IP:8000
```

也可以单独构建运行：

```bash
docker build -t douyin-live-hub:latest .
docker run -d --name douyin-live-hub \
  -p 8000:8000 \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/hls:/app/hls \
  douyin-live-hub:latest
```

## 发布到 GitHub / ghcr.io（授权恢复后执行）

本地代码已初始化 Git 并生成一个提交。GitHub 连接器当前返回 `401 Bad credentials`，请在 CodeBuddy 设置 → 连接器 → GitHub 中重新授权（必要时先断开再连接），然后执行：

```bash
cd /workspace/douyin-live-hub

# 1. 创建远程仓库 d-live 并推送（OWNER 替换为你的 GitHub 用户名）
git remote add origin https://github.com/OWNER/d-live.git
git branch -M main
git push -u origin main

# 2. 登录 GitHub Container Registry（使用具备 write:packages 权限的 Token）
echo "$GITHUB_TOKEN" | docker login ghcr.io -u OWNER --password-stdin

# 3. 构建并推送镜像
docker build -t ghcr.io/OWNER/d-live:latest .
docker push ghcr.io/OWNER/d-live:latest

# 4. 在任意机器拉取并运行
GITHUB_USERNAME=OWNER docker compose up -d
```

`docker-compose.yml` 中的镜像地址使用 `ghcr.io/${GITHUB_USERNAME:-your-name}/d-live:latest`，设置 `GITHUB_USERNAME` 环境变量或直接替换 `your-name` 即可。

## 使用说明

1. 打开 Web 页面，在「添加直播」里粘贴抖音分享链接或直播间链接，也可以直接粘贴 `.m3u8` / `.flv` 地址。
2. 条目会出现在右侧播放列表，点击条目旁的 `▶` 可立即播放，点击 `✕` 删除。
3. 在「轮播设置」中开关自动轮播、修改间隔（秒）和画质。
4. 顶部按钮可控制上一条 / 下一条 / 继续 / 停止。网页关闭后，后台仍会按当前列表继续拉流与轮播。
5. 浏览器为了安全默认静音自动播放，点击「取消静音」即可听到声音。

## 工作原理

```text
分享链接 / 直播页 / 直链
        │
        ▼
streamget 解析公开拉流地址（可选 Cookie / 代理）
        │
        ▼
ffmpeg 无转码拉流 → HLS 分片（/hls/<id>/index.m3u8）
        │
        ├── 后台守护进程持续运行，与浏览器连接无关
        └── Web 页面通过 hls.js 播放该 HLS 地址
```

- 抖音直播地址通常带签名与过期时间。守护进程在推流进程退出后会重新解析并启动，因此分享链接方式可以自动续期。
- 画质可选 `OD / UHD / HD / SD / LD`，在下一次切换或重连时生效。

## 可选配置

在 `docker-compose.yml` 的 `environment` 中取消注释并填写：

| 变量 | 说明 |
| --- | --- |
| `DOUYIN_COOKIES` | 某些直播间需要登录态时，填入浏览器复制的 Cookie 字符串，例如 `ttwid=...; sessionid=...` |
| `DOUYIN_PROXY` | HTTP/SOCKS 代理地址，例如 `http://user:pass@host:port` |
| `TZ` | 时区，默认 `Asia/Shanghai` |

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 当前播放状态、轮播设置、播放列表 |
| POST | `/api/items` | 添加直播项 `{ "input": "...", "name": "..." }` |
| DELETE | `/api/items/{id}` | 删除直播项 |
| PUT | `/api/settings` | 修改 `{ "auto_rotate": true, "rotate_seconds": 300, "quality": "OD" }` |
| POST | `/api/control/next` | 下一条 |
| POST | `/api/control/previous` | 上一条 |
| POST | `/api/control/play` | 继续播放 |
| POST | `/api/control/pause` | 停止后台拉流 |
| POST | `/api/items/{id}/play` | 立即播放指定条目 |
| GET | `/healthz` | 健康检查 |

## 目录说明

```text
.
├── app/                  # FastAPI 后端 + 前端静态资源
├── data/config.json      # 持久化配置（由容器生成）
├── data/ffmpeg.log       # ffmpeg 日志（由容器生成）
├── hls/                  # 运行时 HLS 分片（由容器生成）
├── Dockerfile
├── docker-compose.yml
└── config.example.json
```

## 常见问题

- **提示“主播未开播 / 解析失败”**：确认链接有效且主播正在直播；部分直播间需要 Cookie，按上文配置 `DOUYIN_COOKIES`。
- **画面黑屏但状态显示播放中**：浏览器不支持 HLS 或自动播放被拦截；点击页面播放器或取消静音后重试。
- **CPU 占用高**：本方案不转码，正常情况下占用很低；若异常请查看 `data/ffmpeg.log`。
- **分享链接过一段时间失效**：守护进程会在拉流中断后重新解析；若是直链过期，请重新添加有效直链。
