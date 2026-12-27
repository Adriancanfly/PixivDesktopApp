# Pixiv 画廊助手（桌面版）

一款基于 `PySide6` + `pixivpy3` 构建的 Pixiv 桌面端画廊与自动归档工具（当前版本：**v1.15.0**）。支持登录 Pixiv、自动下载关注画师与线上收藏、自动保存与更新 Pixiv 标签、占位图检测修复、多维度本地筛选浏览以及在线浏览，并预留了多站点可扩展架构。

> **⚠️ 重要声明**：本项目为**非官方**桌面客户端，仅供个人学习交流与管理自有收藏/关注作品使用。请遵守 [Pixiv 服务条款](https://www.pixiv.net/terms/)，合理控制请求频率。请勿将本项目用于批量爬取、二次分发他人版权作品或任何违法违规用途。

## v1.16.0 更新内容

- 新增全局毛玻璃效果
- 支持自定义背景颜色和图片
- 支持调整模糊强度和背景透明度
- 保留无边框窗口

## 桌面界面

界面采用无系统标题框的布局与圆角作品卡片。顶部空白区域可拖动窗口，右上角提供最小化、最大化和关闭按钮。双击标题区域可最大化或还原，拖动窗口边缘可调整大小。

在「设置 → 外观与背景」中可选择背景颜色或本地 JPEG、PNG、WebP、BMP 图片。启用全局毛玻璃后，背景图片会模糊，侧栏和卡片使用半透明材质，作品图片保持清晰。可调整模糊强度和背景图片不透明度，设置支持实时预览。为保证文字可读，过亮的背景会自动适当压暗。保存时会把背景图片复制到 `data/backgrounds/`，原文件移动后仍可使用。

- 左侧导航可进入「本地资料库」「在线探索」「自动下载」，设置与软件更新也位于侧栏。
- 左上角「站点」菜单切换在线浏览来源，并记住上次选择。
- 左下角「账号」菜单显示各站点账号与登录入口。Pixiv 支持网页授权和 Refresh Token 登录。
- 滚动条和分隔条采用低对比度样式，鼠标悬停时会突出显示。
- 当前已接入 Pixiv。自动下载、本地归档和占位图修复仍使用 Pixiv 流程，新增站点需要实现相应适配。

## 核心功能

### 账号与网络
- **两种登录方式**：支持官方 OAuth 网页授权登录（PKCE）及直接粘贴 `refresh_token` 登录。
- **代理支持**：支持 HTTP / SOCKS5 代理（如 `http://127.0.0.1:7890` 或 `socks5://127.0.0.1:7890`）。

### 自动下载与修复
- **自动下载全部关注画师**：一键拉取关注画师（可选包含私密关注），下载其全部静态插画/漫画原图（自动跳过动图 Ugoira），自动跳过已下载文件，支持按画师排除自动下载或手动下载单个画师全部作品。
- **自动下载「我的收藏」**：一键增量同步下载线上收藏（小红心）作品。
- **优先插队与后台检测**：下载任务运行期间，支持将新收藏/新关注画师作品**优先插队**至队列最前，并在后台定时检测外部新增的收藏与关注画师。
- **断点续传与失败补检**：关闭/重启软件后自动恢复未完成的下载任务；每次任务开始前自动补检上次失败或本地缺页的作品。
- **占位图检测与修复**：自动扫描本地疑似「削除済み / 表示できません / マイピク限定」占位图，逐个通过 App API + 网页端 Ajax 兜底校验：实际有图则重新下载真实原图，确认失效则清理记录与占位图。
- **自动打标签**：下载时将作品的 Pixiv 标签（含原标签与中文翻译）写入本地 SQLite 数据库，并可选生成同名 `.json` 元数据文件。

### 本地画廊浏览
- **多维度筛选**：支持标签**包含 / 排除**多选筛选（可搜索标签名或翻译）、横图 / 竖图 / 方图 / 全部、画师筛选、关键词/作品 ID 搜索、**仅看收藏**、显示/隐藏 R-18 以及多种排序方式。
- **一键更新标签**：在顶部工具栏点击 **「更新标签」**（或在单张大图预览窗口更新当前作品），从 Pixiv 重新拉取最新标签、标题与收藏数。
- **大图预览**：支持 `←` / `→` 翻页、跳转 Pixiv 网页、打开文件所在目录、查看/跳转画师线上主页。

### 线上浏览
- **多种浏览模式**：关注画师新作、关注画师列表、每日排行榜（日榜/周榜/月榜/R-18 等）、为你推荐、我的收藏、标签关键词搜索、指定画师作品列表。
- **在线交互**：支持一键 **「下载并打标」** 入库本地画廊、线上收藏/取消收藏、关注/取消关注画师、在线收藏标签增量同步。

### 存储与更新
- **目录迁移与缓存管理**：支持在「设置」中一键**迁移下载目录**（自动重映射数据库文件路径）和**迁移缓存目录**；支持设置缩略图缓存自动清理天数及一键清理。
- **软件自动更新**：支持启动时检查 GitHub Releases 新版本并一键备份/下载/安装，也支持将 `.zip` 更新包放入 `updates/` 目录进行离线更新。更新过程自动保护 `data/`、`downloads/`、`.venv/`、`.git/`、`backups/`、`updates/` 等目录及 `.db` 文件。

## 快速启动

环境要求：**Python 3.9+**（推荐 3.10–3.12）。

### Windows
1. 安装 Python 3.9 或更高版本（安装时勾选 **Add Python to PATH**）。
2. 双击运行 **`run.bat`**。
   - 首次运行会自动创建 `.venv` 虚拟环境并安装 `requirements.txt` 中的依赖（`PySide6`、`pixivpy3`、`requests`、`PySocks`、`Pillow`）。
   - 之后每次双击即可直接启动。

### macOS / Linux
```bash
chmod +x run.sh
./run.sh
```

### 手动启动
```bash
python3 -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## 隐私与安全说明

- **登录凭证存储**：你的 Pixiv `refresh_token` 和账号信息**仅保存在本地** `data/config.json` 中（明文 JSON），**不会上传到任何第三方服务器**。请勿将 `data/` 目录上传到网盘、Git 仓库或发送给他人。
- **内置 OAuth 常量说明**：`pixiv_client.py` 中使用的 `CLIENT_ID` / `CLIENT_SECRET` / `HASH_SECRET` 为 Pixiv 官方 Android 客户端公开通用的 OAuth 常量（与 `pixivpy3` 等社区项目一致），并非作者个人密钥。
- **R-18 内容提示**：应用支持在「设置」中分别控制「预览是否显示 R-18」和「自动下载是否包含 R-18」，请根据所在地法规与个人需要合理设置。
- **自动更新说明**：应用内在线更新默认从 [version.py](version.py) 中的 `UPDATE_GITHUB_REPO` 拉取 GitHub Releases 的 `.zip` 包并覆盖程序文件（自动备份旧文件至 `backups/`）。若你不希望联网检查更新，可在「软件更新」弹窗中关闭「启动软件时自动检查更新」。

## Fork / 二次发布说明

如果你 Fork 本仓库并希望使用内置的 GitHub Releases 在线更新功能：
1. 修改 [version.py](version.py) 中的 `UPDATE_GITHUB_REPO` 为你自己的 `用户名/仓库名`。
2. 推送形如 `v1.15.0` 的 Git Tag，仓库内置的 GitHub Actions（`.github/workflows/release.yml`）会自动打包干净的 Release `.zip` 与 `.sha256` 校验文件并发布到 Releases。

## 多站点可扩展架构

项目已预留统一的站点适配器接口：

```text
providers/
├── base.py            # BaseSourceProvider 抽象接口 & NormalizedWork 统一数据模型
├── pixiv_provider.py  # Pixiv 实现
└── registry.py        # 站点注册中心
```

为新网站（例如 Danbooru、Gelbooru、Yande.re、Konachan 等）创建适配器的基础步骤如下：
1. 新建 `providers/<site>_provider.py`，继承 `BaseSourceProvider` 并实现对应方法。
2. 在 `providers/registry.py` 的 `create_default_registry()` 中调用 `registry.register(...)` 注册即可。

### 侧栏与站点账号

- 左上角的「站点」菜单切换在线浏览来源，选择会在下次启动时保留。
- 左下角的「账号」菜单列出各站点的登录入口与当前账号。
- 各 Provider 可实现 `create_login_dialog(account_config, parent)`，返回带有 `logged_in(dict)` 信号的对话框。登录凭证通过传入的配置对象保存。
- 支持自动恢复登录的 Provider 可实现 `create_restore_worker(account_config)`，返回带有 `finished_ok(dict)` 和 `failed(str)` 信号的未启动线程。公开作品和画师链接可分别通过 `work_url` 和 `artist_url` 提供。
- Pixiv 保留原有配置字段。其他站点的账号设置保存在 `source_accounts` 下，代理设置共用。当前本地库和自动下载仍按 Pixiv 的 ID 与流程设计，接入其他站点的本地归档前还需为数据库、缓存及下载任务加入站点隔离。

## 本地数据目录

- `data/config.json`：本地配置（下载路径、缓存路径、代理、登录 Token、偏好设置）
- `data/pixiv_library.db`：SQLite 数据库（画师、作品、图片路径、尺寸方向、标签、同步记录）
- `data/thumb_cache/`、`online_preview_cache/`、`local_thumb_cache/`、`avatar_cache/`：各类图片缓存（可在设置中迁移至其他盘符）
- `downloads/`：默认下载目录（按 `画师名_画师ID/作品ID_p页码.后缀` 归档）
- `backups/`：软件更新前的自动备份
- `updates/`：待安装的离线 `.zip` 更新包

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
