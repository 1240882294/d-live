# 抖音直播轮播盒（Docker）

一个轻量的自建直播观看/监控容器：**后台常驻拉流 + Web 界面播放监控 + 自动轮播 + 手动添加分享链接**。

> 仅用于个人合法观看、调试与技术学习。请遵守抖音服务条款与版权法规，不要用于公开转播、绕过访问控制或商业分发。本项目不破解、不绕过任何加密或权限校验。

## 特性

- **后台常驻**：拉流与 HLS 切片运行在容器内，与浏览器是否打开无关；关掉网页、断开连接都不影响后台继续播放。
- **零转码**：`ffmpeg -c copy` 直接把直播流切成 HLS 分片，CPU 占用很低，不重新编码。
- **自动发现直播**：无需手动输入链接，开启后自动从抖音分区（默认「游戏」）拉取随机正在直播的房间，到点自动换下一个。默认每 **15 分钟**换一个。
- **自动轮播**：按设定间隔切换；主播下播/链接失效时自动跳过。开启自动发现后，轮播改为随机拉取新直播。
- **灵活输入**：支持抖音分享链接（`v.douyin.com/...`）、直播间页面链接，也支持 `.m3u8` / `.flv` 直链。
- **每日定时启停**：可设置每天的开始/关闭时间（如 08:00–23:00，支持跨天 22:00–02:00），到点自动开始/停止后台拉流；容器常驻，Web 界面随时可访问。
- **伪装安卓手机**：解析与拉流统一使用安卓手机 UA 与移动端参数，提升兼容性；失败自动回退 PC 端。纯参数伪装，无需安卓模拟器，零额外体积。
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

## 发布到 GitHub / ghcr.io

项目已发布到 GitHub 仓库：[https://github.com/1240882294/d-live](https://github.com/1240882294/d-live)

远程镜像已推送到 GitHub Container Registry，并已设为**公开**（无需登录即可拉取）：

```
ghcr.io/1240882294/d-live:latest
```

`docker-compose.yml` 已配置为直接拉取该远程镜像，在任意安装 Docker 的机器上执行：

```bash
docker compose up -d
```

如需重新推送镜像，可使用具备 `repo` + `write:packages` 权限的 Classic PAT：

```bash
echo "$GITHUB_TOKEN" | docker login ghcr.io -u 1240882294 --password-stdin
```

### 镜像加速拉取（国内网络）

官方 `ghcr.io` 在国内拉取较慢。毫秒镜像提供 ghcr 专属免费通道，把 `ghcr.io/` 前缀替换为 `ghcr.1ms.run/` 即可，`docker-compose.yml` 已默认使用该加速地址：

```yaml
image: ghcr.1ms.run/1240882294/d-live:latest
```

可用加速源（镜像已公开，均无需登录；某个失效时替换 `image` 行即可）：

| 加速源 | 地址 |
| --- | --- |
| 毫秒镜像（默认） | `ghcr.1ms.run/1240882294/d-live:latest` |
| 南京大学 | `ghcr.nju.edu.cn/1240882294/d-live:latest` |
| DaoCloud | `m.daocloud.io/ghcr.io/1240882294/d-live:latest` |
| 官方源（回退） | `ghcr.io/1240882294/d-live:latest` |

> 这类加速器是**拉取式缓存**：第一次通过加速域名拉取时，它会自动回源 ghcr.io 并把镜像缓存到国内节点，之后即走缓存加速。因此无需、也无法预先"推送"镜像到加速器，改好地址直接拉取即可。

## 绿联 NAS 本地部署（/volume1/docker/dlive）

`docker-compose.yml` 的数据挂载已固定到你的 NAS 本地目录：

| 宿主机路径 | 容器内路径 | 用途 |
| --- | --- | --- |
| `/volume1/docker/dlive/data` | `/app/data` | 持久化配置、ffmpeg 日志 |
| `/volume1/docker/dlive/hls` | `/app/hls` | 运行时 HLS 分片 |

部署步骤：

```bash
# 1. 把 docker-compose.yml 放到 /volume1/docker/dlive/
cd /volume1/docker/dlive

# 2. 拉取并启动（镜像已公开 + 走加速地址，无需登录）
docker compose pull
docker compose up -d

# 3. 访问
# http://你的NAS局域网IP:8000
```

> 镜像已设为 Public，可免登录直接拉取；`docker-compose.yml` 默认走毫秒镜像加速通道，国内拉取更快。若该通道不通，按上文「镜像加速拉取」表换成备用地址。

## 使用说明

### 自动发现（推荐，无需输入链接）

1. 打开 Web 页面，在右上角「自动发现直播」卡片打开「自动随机拉取」开关。
2. 「直播分类」默认「游戏」，可切换聊天/音乐/生活/运动。
3. 系统会立即随机拉取一个该分类下正在直播的房间并开始播放；之后每隔「轮播设置」里的间隔（默认 900 秒 = 15 分钟）自动换一个随机直播。
4. 点击「立即换一个随机直播」可手动提前切换。系统会自动避开最近播过的房间。

> 自动发现读取的是抖音直播分区页**公开展示**的列表，直播间号交给解析器按与手动输入相同的方式解析。若某些直播间解析失败，系统会自动跳过并重试下一个。

### 手动添加

1. 在「添加直播」里粘贴抖音分享链接或直播间链接，也可以直接粘贴 `.m3u8` / `.flv` 地址。
2. 条目会出现在右侧播放列表，点击条目旁的 `▶` 可立即播放，点击 `✕` 删除。
3. 在「轮播设置」中开关自动轮播、修改间隔（秒）和画质。
4. 顶部按钮可控制上一条 / 下一条 / 继续 / 停止。网页关闭后，后台仍会按当前列表继续拉流与轮播。
5. 浏览器为了安全默认静音自动播放，点击「取消静音」即可听到声音。

### 每日定时启停（计划任务）

1. 在「每日计划任务」卡片打开「定时启停」开关。
2. 填写「开启时间」和「关闭时间」（HH:MM，24 小时制）。例如 `08:00` → `23:00`，表示每天 8 点自动开始拉流、23 点自动停止。
3. 支持**跨天**时段：如 `22:00` → `02:00`，表示晚上 10 点到次日凌晨 2 点播放。起止时间相同视为全天播放。
4. 时区跟随容器 `TZ`（默认 `Asia/Shanghai` 北京时间）。卡片会实时显示「播放时段内 / 已到关闭时段」及下次切换时间。
5. 容器本身一直运行，仅在关闭时段停止拉流（不占 CPU/带宽），Web 页面随时可打开查看状态或修改设置。

### 伪装安卓手机客户端

- 「轮播设置」中的「伪装安卓手机」默认开启：解析抖音直播与 ffmpeg 拉流时使用安卓手机 UA（`Android 13 / Pixel 7 Mobile`）及移动端参数，签名与 UA 同步生成。
- 若安卓端解析失败，会自动回退到 PC 端解析，保证兼容性。纯请求伪装，不需要安卓模拟器，镜像体积不变。
- 如需关闭（改用 PC 端），取消勾选即可。

### 日志与播放信息

- **实时日志**：Web 页右侧「实时日志」卡片每 2 秒增量刷新，显示启动、发现、解析、拉流、失败等全过程；同时所有日志写到容器标准输出，可在绿联 NAS 的容器「日志」页实时查看（不再显示"暂无内容"）。
- **不落盘、自动清理**：日志只保存在内存环形缓冲（最多 200 条），旧的自动淘汰，**不写文件、不显示大小**。点「清空」可清屏。
- **播放信息**：播放器下方实时显示当前**房间号**与**清晰度**。
- **失败原因**：拉取或解析失败时，红色提示框给出具体原因（如网络失败、主播未开播、需要 Cookie、ffmpeg 错误等），不再只显示笼统的"拉取失败"。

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

配置（`data/config.json` 或 Web 界面）新增字段：

| 字段 | 说明 |
| --- | --- |
| `auto_discover` | 是否开启自动发现随机直播，默认 `false` |
| `discover_category` | 发现分区：`game`(游戏，默认) / `chat` / `music` / `life` / `sport` |
| `rotate_seconds` | 轮播间隔，默认 `900`（15 分钟） |
| `android_client` | 是否伪装安卓手机客户端解析与拉流，默认 `true` |
| `schedule_enabled` | 是否启用每日定时启停，默认 `false` |
| `schedule_start` | 每日开始播放时间 `HH:MM`，默认 `08:00` |
| `schedule_stop` | 每日停止播放时间 `HH:MM`，默认 `23:00` |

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
| POST | `/api/control/shuffle` | 立即随机换一个直播（自动发现模式） |
| POST | `/api/items/{id}/play` | 立即播放指定条目 |
| GET | `/api/logs?after=0&limit=120` | 拉取内存日志（增量：after 传上次最大 seq） |
| POST | `/api/logs/clear` | 清空内存日志 |
| GET | `/healthz` | 健康检查 |

## 目录说明

```text
.
├── app/
│   ├── discovery.py      # 抖音分区直播发现（动态签名 + 随机挑选）
│   ├── resolver.py       # 直播链接解析
│   ├── supervisor.py     # 后台守护 + 自动发现轮播
│   └── static/           # 前端监控界面
├── data/config.json      # 持久化配置（由容器生成）
├── hls/                  # 运行时 HLS 分片（由容器生成）
├── Dockerfile
├── docker-compose.yml
└── config.example.json
```

## 常见问题

- **提示“主播未开播 / 解析失败”**：确认链接有效且主播正在直播；部分直播间需要 Cookie，按上文配置 `DOUYIN_COOKIES`。
- **画面黑屏但状态显示播放中**：浏览器不支持 HLS 或自动播放被拦截；点击页面播放器或取消静音后重试。
- **CPU 占用高**：本方案不转码，正常情况下占用很低；若异常请查看 Web 页「实时日志」或容器日志。
- **分享链接过一段时间失效**：守护进程会在拉流中断后重新解析；若是直链过期，请重新添加有效直链。
