# daunrodo

一个跑在自己电脑上的下载面板：**B 站视频 / 音频、网易云音乐、小红书**，粘贴链接 → 选清晰度 → 点下载，全程在浏览器里完成。

![界面预览](docs/preview.png)

<sub>
深色主题 <a href="docs/preview-dark.png">preview-dark.png</a> ·
只要音频 <a href="docs/preview-audio.png">preview-audio.png</a> ·
网易云音乐 <a href="docs/preview-music.png">preview-music.png</a> ·
小红书 <a href="docs/preview-xhs.png">preview-xhs.png</a> ·
设置面板 <a href="docs/preview-settings.png">preview-settings.png</a>（<a href="docs/preview-settings-dark.png">深色</a>）
</sub>

> 起因：PyPI 上的 [`bili-downloader`](https://pypi.org/project/bili-downloader/) 只有命令行界面，每次下载都得敲一长串参数。这个项目把同样的能力（WBI 签名解析 + DASH 流下载 + FFmpeg 合并）做成了可视化界面，顺手修掉了几个卡人的地方：游客只能拿到 480P、多 P 视频只能下第一 P、CDN 边缘节点只有 100 KB/s。

## 功能

- **粘贴即下载**：BV 号、av 号、完整链接、b23.tv 短链、`?p=3` 分 P 链接都认；一次可贴多条，批量入队
- **画质可选**：最高可用 / 1080P / 720P / 480P / 360P；导入 Cookie 后可解锁 1080P+、4K、HDR、杜比
- **多 P 视频**：解析后按 P 勾选，P1、P2、P3 一起排队
- **只要音频**：切成「音频」模式，可存 M4A 原始 AAC 音轨（只换封装、不重新编码），或转码成 MP3 320k / 192k
- **实时进度**：百分比、速度、剩余时间、已下载 / 总大小，可随时取消，失败可重试
- **自动合并**：视频流 + 音频流下载完由 FFmpeg `-c copy` 合成 MP4，画质无损、速度快
- **CDN 优选**：自动把 B 站的 `upos` 节点排在 `mcdn` 慢节点前面（实测同一视频 100 KB/s → 11 MB/s）
- **网易云音乐**：搜歌名 / 歌手，或粘贴歌曲、歌单、专辑链接；128k / 192k / 320k / 无损 FLAC 可选
- **小红书**：粘贴笔记链接，图文存成一个文件夹、视频存成 MP4（扫码登录一次即可复用）
- **任务历史**：关掉面板再打开，记录还在，点「打开」直接在资源管理器里定位文件
- **设置面板**：保存位置（含磁盘余量）、并发数、默认画质、编码、音质、主题、两个站的 Cookie、小红书登录态、运行环境一览；主题立即生效，改动有未保存提示，可一键恢复默认
- **浅色 / 深色**：中性灰配色，可跟随系统
- **本地域名**：`http://daunrodo.local:8080`（hosts 一次性授权），不用记 IP
- **只在本地**：服务只监听 `127.0.0.1`，设置和 Cookie 存在本机 `data/` 里，不上传任何数据，也没有遥测

## 快速开始

1. 双击 **`启动面板.bat`**
2. 首次运行会自动：
   - 创建 `.venv` 并安装 `requests`
   - 把网易云音乐接口（[NeteaseCloudMusicApi](https://github.com/TH911/NeteaseCloudMusicApi)）clone 到 `vendor/` 并 `npm install`
   - 请求一次管理员权限，把 `daunrodo.local` 写进 hosts（拒绝也没关系，会退回 `127.0.0.1`）
3. 浏览器自动打开 **http://daunrodo.local:8080**，粘贴链接即可

命令行方式：

```bat
python app.py                    :: 默认 8080，自动打开浏览器
python app.py -p 80              :: 80 端口空闲时，地址就是 http://daunrodo.local
python app.py -p 9000 --no-browser
```

**依赖**

| 组件 | 用途 | 必需 |
| --- | --- | --- |
| Python 3.9+ | 面板本体 | 是 |
| `requests` | 所有 HTTP 请求 | 是 |
| FFmpeg | 合并音视频、转 MP3 | 强烈建议（没有也能下整段 MP4） |
| Node.js 18+ | 本地网易云接口 | 否（只影响音乐） |
| Playwright + Edge | 小红书扫码 / 抓取 | 否（只影响小红书） |

> **为什么启动脚本用「系统 Python」而不是 `.venv\Scripts\python.exe`**
> 在部分 Windows 机器上，虚拟环境里的 `python.exe` 启动器会以「低完整性」级别运行，写不进项目以外的目录，下载会卡在 99% 报 `Permission denied`。所以 `启动面板.bat` 会从 `pyvenv.cfg` 读出系统 Python 的路径，用它运行 `app.py`，只通过 `PYTHONPATH` 挂上 `.venv` 的依赖。手动启动时也建议用系统 Python。

## 设置面板

右上角齿轮按钮打开，改动会亮起小圆点，**保存**后才写盘；「恢复默认」会把目录、并发、画质、编码、音质还原成初始值（两个账号的 Cookie 保留）。

| 分组 | 项目 | 说明 |
| --- | --- | --- |
| 保存位置 | 默认目录 | 视频、图文笔记存这里；右侧可以直接在资源管理器里打开，下方显示磁盘剩余空间 |
| | 音乐目录 | 留空则与默认目录相同 |
| 下载 | 同时下载数 | 1–6，默认 2；网络一般就够用，开太多每个都变慢 |
| | 默认画质 / 视频编码 | 解析结果里仍可单独改；HEVC 体积更小，H.264 兼容性更好 |
| | 保留临时文件 | 调试用，会把下载中的 `.m4s` 留在临时目录 |
| 音乐 | 默认音质 | 320k / 无损 / 192k / 128k，实际取决于歌曲和账号权限 |
| 外观 | 主题 | 跟随系统 / 浅色 / 深色，立即生效 |
| 账号 | B 站 Cookie | 只显示「已保存（N 字符）」，不回显明文；可测试登录状态、清除 |
| | 网易云 Cookie | VIP / 无损歌曲需要 |
| | 小红书 | 显示登录状态，可扫码登录或退出登录 |
| 运行环境 | FFmpeg / 音乐接口 / 面板地址 / 数据目录 / 版本 | 出问题时先看这里 |

## 只要音频

解析后点右侧的 **「音频」**，格式下拉可选：

| 选项 | 说明 |
| --- | --- |
| M4A 原始音质 | 直接保存 B 站音轨（AAC，通常 128–320 kbps），不重新编码，体积最小、最保真 |
| MP3 320k / 192k | FFmpeg 转码，方便车载 / 老播放器 |

文件名与视频一致（多 P 会带 `P2`），后缀 `.m4a` / `.mp3`，和视频任务混在同一个列表里。

## 网易云音乐

顶部切到 **「网易云音乐」**：

- **搜索**：输入歌名 / 歌手，回车或点「搜索」，默认返回 30 首
- **粘贴链接**：歌曲、歌单、专辑链接都行（`music.163.com/#/song?id=…`、`?id=…` 歌单、`album?id=…`），歌单会一次列出全部歌曲（最多 200 首）
- **VIP 歌曲**：列表里标 `VIP`；不填 Cookie 时可能只给试听片段或拿不到地址

音乐接口是本地跑的 Node 服务（`vendor/NeteaseCloudMusicApi`，端口 3000），面板启动时自动拉起、退出时一并关闭，日志在 `data/netease-api.log`；3000 被占用会自动改用 3001、3002…

## 小红书

顶部切到 **「小红书」**：

1. 点 **「登录小红书」**，会弹出一个真实浏览器窗口（本机 Edge），用小红书 App 扫码；扫完关掉窗口即可，登录态存在 `data/xhs-state.json`
2. 粘贴笔记链接（`explore/…`、`discovery/item/…`、`xhslink.com` 短链都行，可一次多个），点「解析」
3. 选中笔记 → 下载：图文存成一个以标题命名的文件夹（`01.jpg`、`02.jpg`…），视频存成 `.mp4`

说明：

- 小红书网页端现在必须登录才能看笔记，所以用 Playwright 驱动本机 Edge 在后台打开页面读取数据，不用额外下载浏览器
- 登录态会过期；解析时提示「看不到这篇笔记 / 登录已失效」，点一次「重新扫码」即可
- 只支持单条笔记链接（不含主页、搜索页、合集页），每篇约 3–5 秒

## 解锁 1080P 及以上画质

B 站对未登录用户只开放 720P。想要 1080P / 1080P+ / 4K / HDR：

1. 浏览器登录 bilibili.com
2. `F12` → **Network（网络）** → 刷新页面 → 点任意一条 `bilibili.com` 的请求
3. 在 **Request Headers** 里找到 `Cookie:`，复制整行的值（含 `SESSDATA=...` 的那一段）
4. 面板右上角「设置 → 账号 → B 站 Cookie」粘贴 →「测试登录状态」看到昵称 → 保存

Cookie 通常几个月后过期，失效后重新复制一次即可。

## 文件结构

```
daunrodo/
├── 启动面板.bat          # 双击启动（建环境、装依赖、配 daunrodo.local、拉 Node）
├── app.py                # 入口
├── daunrodo/
│   ├── server.py         # 本地 HTTP 服务 + JSON API
│   ├── api.py            # B 站链接解析、WBI 签名、取流（DASH / 整段 MP4 / 音轨）
│   ├── music.py          # 网易云搜索 / 歌单 / 取播放地址
│   ├── xhs.py            # 小红书扫码登录、笔记抓取与媒体解析
│   ├── napi.py           # 自动拉起本地 NeteaseCloudMusicApi（Node）
│   ├── dl.py             # 分块下载、CDN 优选、FFmpeg 合并 / 拼接 / 转 MP3
│   ├── manager.py        # 任务队列、并发、进度、取消、重试、命名
│   ├── hosts.py          # daunrodo.local -> 127.0.0.1（一次性管理员授权）
│   └── state.py          # 设置与任务历史的本地持久化
├── web/                  # 前端（原生 HTML/CSS/JS，无 CDN 依赖）
├── docs/                 # 截图
└── data/                 # 运行时生成：settings.json、tasks.json、登录态、日志（不入库）
```

## 常见问题

**`daunrodo.local` 打不开**
① 先确认面板窗口还开着（关掉窗口就是关掉服务）；② 首次运行时的管理员授权被拒绝的话，重跑一次 `启动面板.bat` 会再问一次；③ 注意别漏端口，面板在 `http://daunrodo.local:8080`；④ 用 `http://127.0.0.1:8080` 效果完全一样。

**下载卡在 99% 报 `Permission denied`**
面板进程没权限写目标目录，通常是用了 `.venv\Scripts\python.exe` 启动。改回 `启动面板.bat`；启动窗口会打印「解释器：…」，应指向系统 Python。

**提示「下载目录不可写」，或想换目录**
在「设置 → 保存位置」里换一个目录（例如 `D:\视频`）。OneDrive 重定向的「下载」文件夹偶尔会被策略锁定。

**想要不带端口的 `http://daunrodo.local`**
用 80 端口启动：`python app.py -p 80`（需要先让 80 端口空出来）。

**音乐提示「接口未就绪」/ 搜不出歌**
① 启动后等 10 秒左右再试；② 看 `data/netease-api.log`；③ 确认 `vendor\NeteaseCloudMusicApi\node_modules` 存在，没有就手动装：

```bat
cd vendor\NeteaseCloudMusicApi
npm install --omit=dev --registry=https://registry.npmmirror.com
```

**音乐只给试听 / 没有下载地址**
VIP 或付费歌曲。到「设置 → 账号」填网易云 Cookie 后再试无损 / 320k。

**小红书提示「看不到这篇笔记」**
登录失效，或这篇笔记不是公开的。点「重新扫码」；抓取时会在后台开一个无头 Edge，慢是正常的。

**进度卡在 99% 或合并很久**
合并阶段在跑 FFmpeg，大文件几秒到几十秒属正常，合并进度不会单独显示百分比。

**下载下来只有几分钟，提示「试看片段」**
该视频需要大会员 / 付费。换有权限的 Cookie 后可下完整版。

**端口被占用**
面板会自动往后找 8081、8082…，以启动窗口打印的地址为准。

**想把设置和数据放到别处（便携 / 调试）**
设置环境变量 `DAUNRODO_DATA` 指向一个目录即可，例如 `set DAUNRODO_DATA=D:\daunrodo-data`。

**杀软报警**
面板会开本地 HTTP 服务、调用 FFmpeg 子进程，部分杀软会敏感。全部代码都是明文 Python / JS，可自行审阅。

## 说明

本项目仅用于下载你有权保存的内容（自己的稿件、已获授权的素材、平台允许离线观看的内容）。请遵守各平台服务条款与版权规定，不要用于二次分发或商业用途。

参考：PyPI `bili-downloader` 的接口思路（WBI 签名、DASH、m4s 合并）；音乐接口来自 [TH911/NeteaseCloudMusicApi](https://github.com/TH911/NeteaseCloudMusicApi)。本面板为独立实现，只依赖 `requests`，不需要 `lxml` / `beautifulsoup4`，也不依赖 ADB 或浏览器驱动。

[MIT License](LICENSE)
