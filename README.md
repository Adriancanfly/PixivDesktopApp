# Pixiv 画廊助手（桌面版）

一款基于 `PySide6` + `pixivpy3` 构建的多站点桌面画廊与自动归档工具（当前版本：**v1.20.0**）。支持登录 Pixiv、自动下载关注画师与线上收藏、自动保存与更新 Pixiv 标签、占位图检测修复、多维度本地筛选浏览以及在线浏览；并已接入 booru 系站点 **ATFBooru**，支持多站点数据隔离与本地归档。

> **⚠️ 重要声明**：本项目为**非官方**桌面客户端，仅供个人学习交流与管理自有收藏/关注作品使用。请遵守 [Pixiv 服务条款](https://www.pixiv.net/terms/)，合理控制请求频率。请勿将本项目用于批量爬取、二次分发他人版权作品或任何违法违规用途。

## v1.20.0 更新内容

### 新增站点：ATFBooru（booru.allthefallen.moe）
- 支持在侧栏「站点」菜单切换到 ATFBooru，账号入口位于左下角「账号」菜单。
- 自动完成站点 PoW 人机验证并持久化 `atf-anti-bot` Cookie，后续启动无需重复验证。
- 支持用户名 / 密码登录，登录后可浏览包含 R-18 在内的完整内容（密码不保存，仅保存会话 Cookie）。
- 支持「最新作品」「高分作品」「我的收藏（需登录）」浏览模式、关键词 / 标签搜索、画师作品列表、大图预览与单张原图下载入库。
- 收藏 / 关注 / 自动批量下载暂未开放，按钮会按站点能力自动隐藏。

### 多站点架构升级
- `BaseSourceProvider` 接口收紧：新增 `FeedMode` 模式声明、站点能力标志、统一异常类型与 `artist_name` 透传。
- 数据库新增 `source` 来源维度并使用复合主键，旧 `data/pixiv_library.db` 首次启动自动迁移为 `pixiv` 来源，数据完整保留。
- 新站点下载目录按 `downloads/<站点>/<画师>_<ID>/` 隔离，缩略图 / 预览 / 本地缩略图缓存文件名带站点前缀。
- 新增 `providers/booru_base.py` 通用 booru 基类，便于后续继续接入 Danbooru、Gelbooru、Yande.re 等站点。
- 本地资料库、大图查看器、自动下载页与在线浏览界面跟随当前站点并按其能力显示对应控件。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.19.1...v1.20.0

## v1.19.1 更新内容

### 圆角对齐修复
- 修复作品卡片外框与内部正方形封面的圆角弧度不协调：封面圆角按「外框圆角 − 内边距」计算（外框 18px、内边距 8px → 封面 10px），内外圆弧同心对齐，本地与在线卡片同步生效。
- 修复在线探索工具栏「搜索」「标签」按钮圆角未生效、显示为方形的问题：调整圆角半径使其不超过按钮高度的一半，现在与「刷新」按钮一样呈圆润的液态玻璃胶囊形状。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.19.0...v1.19.1

## v1.19.0 更新内容

### 卡片界面统一改版（本地 & 在线）
- 本地资料库与在线探索的作品卡片统一为极简布局：顶部为**正方形封面**，非正方形图片自动居中裁切填满（只显示其中一部分），不再留白。
- 卡片只保留：**图片标题、作者头像 + 作者名**，以及悬浮在图片右下角的**收藏小爱心**；移除方向 / 页数 / R-18 徽标、标签预览和底部按钮行。
- 收藏小爱心为液态玻璃圆形按钮：已收藏显示粉色实心，未收藏为白色空心；点击即可收藏 / 取消收藏（本地卡片同样会同步到 Pixiv）。
- 作者头像异步加载并缓存，无头像时显示渐变色首字母圆形头像；卡片保留液态玻璃材质与悬停光效。
- 在线作品的下载、网页打开、打开文件夹等操作在点击卡片打开的大图预览窗口中完成；点击作者名称可进入画师作品列表。

### 在线探索分页加载
- 在线作品列表改为与本地资料库一致的「← 上一页 / 第 N 页 / 下一页 →」分页方式，**移除「加载更多」**。
- 每页加载一次接口结果；上一页直接使用已缓存页面即时切换，下一页优先使用已缓存页面，否则按游标请求新的一页。
- 「关注画师列表」模式同样改为上一页 / 下一页分页；标签过滤仍作用于当前页，并在翻页时继续生效。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.4...v1.19.0

## v1.18.4 更新内容

### 修复打包版启动报错
- 修复打包版启动时弹出 `Failed to load Python DLL ...\_MEI...\python312.dll`（`LoadLibrary: 找不到指定的模块`）的问题。
- 打包方式由单文件 onefile 改为 onedir：压缩包内直接提供 `PixivDesktopApp.exe` 与 `_internal` 运行库目录，启动时从程序目录加载 Python / Qt 运行库，不再每次解压到系统临时目录 `_MEIxxxx`，避免临时目录被清理或被杀毒软件拦截 DLL 导致无法启动，同时启动更快。
- 使用方式：完整解压压缩包后，保持 `PixivDesktopApp.exe` 与 `_internal` 文件夹在同一目录，直接双击 `PixivDesktopApp.exe` 即可运行；如果之前解压过旧版本，建议删除旧文件后重新完整解压。
- 打包版的在线更新与线上回退已适配 onedir：自动从新版压缩包提取 exe 与 `_internal`，退出后整体替换并重新启动。
- 源码版在线更新会自动跳过压缩包内的 exe 与 `_internal` 运行库，只更新源码。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.3...v1.18.4

## v1.18.3 更新内容

### 小字可读性优化
- 提亮次级文字、辅助说明与弱化文字颜色（页面副标题、版本胶囊、侧栏分组标题、页面提示、卡片画师与标签、徽标等），在浅色 / 明亮背景图片上也能清晰辨认。
- 液态玻璃面板底色略微加深，提高文字与背景的对比度。

### 在线探索布局精简
- 顶部工具条合并为单行：浏览模式、榜单类型与小巧的「搜索」「标签」「刷新」胶囊按钮。
- **搜索** 改为点击按钮后弹出的紧凑悬浮玻璃搜索框，回车或点击搜索即自动收起。
- **标签** 把包含 / 排除过滤、收藏缓存同步与常用标签合并进一个小巧的悬浮玻璃面板：两列可滚动标签胶囊，超长标签自动省略并保留完整提示。
- 标签按钮会显示当前已启用的过滤数量；点击弹窗外任意位置或按 Esc 即可关闭，切换页面时自动收起。
- 页面顶部标题区高度略为收紧，为作品列表留出更多空间。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.2...v1.18.3

## v1.18.2 更新内容

### 修复「软件更新」点击无反应
- 修复 `ui/update_dialog.py` 缺少 `QVBoxLayout` 导入导致打开软件更新弹窗时抛出 `NameError` 的问题（v1.17.0 ~ v1.18.1 均受影响）。
- 现在点击侧栏「软件更新」可以正常打开弹窗、检查新版本、查看更新说明并一键更新。

### 发布方式调整：只需一个压缩包
- Release 不再单独附带 `.exe` 附件，仅发布一个 `PixivDesktopApp_vX.Y.Z.zip`（及 `.sha256` 校验文件）。
- 压缩包内已包含 `PixivDesktopApp.exe`：解压后直接双击根目录的 **`PixivDesktopApp.exe`** 即可启动，无需运行 `.bat`、不会出现命令行窗口，也无需安装 Python 或任何依赖。
- 压缩包同时保留源码文件，仍可使用 `run.bat` 以源码方式运行。
- 打包版（exe）在线更新与线上回退改为从同一个发布压缩包中提取新版 exe，退出后自动替换并重启；源码版在线更新会自动跳过压缩包内的 exe 文件。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.1...v1.18.2

## v1.18.1 更新内容

### 液态玻璃细节修复
- 液态玻璃面板与对话框改用连续曲率圆角（iOS 风格 squircle），修复大圆角处过渡生硬、像被截断的问题。
- 柔化玻璃边缘高光：移除紧贴描边的第二条硬轮廓线，改为柔和内发光带；顶部高光条改为两端渐隐；降低颗粒噪点强度。
- 输入框、下拉框等控件调亮并提高通透度，在浅色或明亮背景图片上不再呈现生硬的深色色块。

### 新增 Windows 单文件 exe
- 新增 PyInstaller 打包配置（`PixivDesktopApp.spec`）与应用图标（`assets/app.ico`）。
- Release 新增 `PixivDesktopApp_v1.18.1_win64.exe`：已内置 Python、PySide6、Pillow、pixivpy3、requests 等全部运行依赖，下载后双击即可运行，**无需安装 Python 或任何依赖**。
- 打包版以无控制台窗口模式启动，不再弹出命令行黑框；源码运行 `run.bat` 也改为使用 `pythonw` 启动。
- 打包版的配置、数据库、下载与缓存数据保存在 exe 同目录的 `data/`、`downloads/` 中，替换 exe 不会丢失数据。
- 打包版内置自更新与线上回退支持：自动下载新版 exe，退出后替换自身并重新启动。
- GitHub Actions 发版流程新增 Windows 可执行文件自动构建，后续版本会同时发布 exe 与源码 zip。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.0...v1.18.1

## v1.18.0 更新内容

### 全新液态玻璃材质（Liquid Glass）
- 新增液态玻璃绘制引擎（`ui/liquid_glass.py`）：面板实时采样并折射、模糊背后的窗口背景，叠加多层着色渐变、左上角高光泛光、右下角虹彩溢色、细微颗粒纹理与斜向光泽带。
- **液态边缘高光**：左上亮、中间淡、右下重新提亮的渐变描边，配合内侧顶部高光线与左上角锐利反光，呈现 iOS 26 风格的流动玻璃质感。
- 卡片支持悬停光效动画，悬停时底色、边缘与泛光柔和过渡。
- 所有对话框统一升级为液态玻璃材质，圆角由 18px 提升至 24px。
- 背景新增柔和的蓝 / 紫 / 青 / 粉环境光晕，即使使用纯色背景也能呈现通透的玻璃层次；自定义背景图时保留磨砂折射并自动减弱光晕。
- 背景模糊纹理按圆角尺寸分桶缓存，卡片悬停重绘时无需重复计算整窗模糊。
- 关闭毛玻璃时自动退回不透明深色表面，布局保持不变。

### 界面布局优化
- **主窗口**：标题栏改为「画廊助手 + 版本胶囊」；页面标题区升级为悬浮玻璃 Hero 面板（大标题、副标题与右侧来源 / 状态胶囊）。
- **侧栏**：整体改为大圆角液态玻璃面板，新增 `PIXIV GALLERY` 品牌副标题与渐变立体图标；导航按钮更圆润，选中项采用带高光描边的蓝色玻璃胶囊。
- **本地资料库**：搜索与筛选控件收进悬浮玻璃工具栏；标签面板禁止横向滚动并自动省略超长标签；作品卡片改为带悬停光效的玻璃卡片。
- **在线探索**：导航与搜索合并为一体化玻璃工具条；过滤栏、常用标签面板、画师横幅与作品 / 画师卡片统一为玻璃材质。
- **自动下载**：说明区改为玻璃 Hero 卡片，日志区独立封装为玻璃控制台面板。
- **大图预览 / 在线预览**：右侧信息栏改为玻璃侧栏。
- **外观与背景**：预览区重做为真实的液态玻璃样张（侧栏、作品卡片、玻璃胶囊三层示例），调节模糊强度与透明度可即时预览。
- **全局控件样式**：按钮、输入框、下拉菜单、标签胶囊、进度条、滑块、滚动条与标签页统一为渐变玻璃质感，并重新梳理字号与字重层级。

### 其他
- 不涉及数据库结构与后端下载逻辑，原有配置、收藏、下载任务与本地图库可直接沿用。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.17.0...v1.18.0

## v1.17.0 更新内容

- **UI 全面升级**：全局 iOS 风格动态毛玻璃材质与重新排版的布局（侧栏、标题区、卡片、标签筛选面板、在线探索栏、下载管理页等），并统一覆盖所有对话框与弹窗。
- 所有对话框（设置、外观、软件更新、登录、大图预览、在线预览、版本回退、消息提示）均改为无边框半透明玻璃窗口，自动模糊并取色背后的主窗口画面；关闭毛玻璃或无背景图时自动退回不透明深色表面。
- 背景环境取色：界面表面、侧栏、卡片与对话框色调随背景图片与颜色动态变化，背景设置依然实时预览。
- 所有内联颜色样式迁移为语义化设计令牌与动态属性，收藏红、下载绿、R-18 等语义色在毛玻璃开关下保持一致。
- **新增版本回退功能**：侧栏新增「版本回退」入口，支持**线上回退**（从 GitHub Releases 拉取历史版本并安装）与**线下回退**（恢复本地备份快照 / 安装离线旧版本 zip）。
- **新增独立回退工具** `rollback.bat` / `rollback_tool.py`：主程序打不开时也能直接运行回退版本，仅依赖 Python 标准库。
- 每次更新/回退都会在备份目录写入 `manifest.json` 清单，回退时自动还原旧文件并移除更新时新增的文件；回退前还会自动生成 `pre_rollback_*` 备份，回退本身也能再次回退恢复。

## v1.16.0 更新内容

- 新增全局毛玻璃效果
- 支持自定义背景颜色和图片
- 支持调整模糊强度和背景透明度
- 保留无边框窗口

## 桌面界面

界面采用无系统标题框的布局与圆角作品卡片。顶部空白区域可拖动窗口，右上角提供最小化、最大化和关闭按钮。双击标题区域可最大化或还原，拖动窗口边缘可调整大小。

在「设置 → 外观与背景」中可选择背景颜色或本地 JPEG、PNG、WebP、BMP 图片。启用全局液态玻璃后，侧栏、工具栏、卡片、面板与对话框会实时折射并模糊背后的窗口背景，叠加高光、虹彩与液态边缘；作品图片保持清晰。可调整模糊强度和背景图片不透明度，设置支持实时预览。为保证文字可读，过亮的背景会自动适当压暗。保存时会把背景图片复制到 `data/backgrounds/`，原文件移动后仍可使用。

- 左侧导航可进入「本地资料库」「在线探索」「自动下载」，下方依次为「设置」「软件更新」「版本回退」入口。
- 左上角「站点」菜单切换在线浏览来源，并记住上次选择。
- 左下角「账号」菜单显示各站点账号与登录入口。Pixiv 支持网页授权和 Refresh Token 登录。
- 滚动条和分隔条采用低对比度样式，鼠标悬停时会突出显示。
- 当前已接入 Pixiv 与 ATFBooru。本地资料库支持多站点隔离；自动下载与占位图修复目前仍仅 Pixiv 可用，其他站点支持在线浏览、单张下载入库。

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

### 版本回退
- **线上回退**：在侧栏「版本回退 → 线上回退」中列出 GitHub Releases 里早于当前版本的历史版本，查看发布说明后一键下载并安装。
- **线下回退**：在「线下回退」中可恢复 `backups/` 里的任意本地备份快照（更新前自动备份 `backup_*`、回退前自动备份 `pre_rollback_*`，也兼容旧版无清单备份），或选择任意旧版本 / 离线回退 `.zip` 包安装。
- **可撤销**：所有回退前都会先把当前程序文件备份为 `pre_rollback_*`，因此回退后如果发现问题，可以再次回退恢复到回退前的版本。
- **保护用户数据**：回退只覆盖程序文件并移除更新时新增的程序文件，不会修改 `data/`（含登录凭证与标签数据库）与 `downloads/`（已下载图片）。当 `requirements.txt` 发生变化时会自动同步依赖。
- **独立回退工具**：即使主程序无法打开，也可双击根目录的 **`rollback.bat`**（或运行 `python rollback_tool.py`）启动独立回退工具。它仅使用 Python 标准库（联网下载使用 `urllib`，图形界面使用 `tkinter`，无 `tkinter` 时自动退回控制台菜单），不导入任何主程序代码，并与主程序共用同一套 `backups/` 备份与 `manifest.json` 清单格式。支持列出备份、从备份恢复、安装离线旧版 zip、线上拉取历史版本、重启主程序；也可用命令行模式：
  ```bash
  python rollback_tool.py --list                          # 查看当前版本与本地备份
  python rollback_tool.py --restore backup_20260101_120000 # 从指定备份恢复
  python rollback_tool.py --zip updates/PixivDesktopApp_v1.16.0.zip
  python rollback_tool.py --online-tag v1.16.0            # 线上回退到指定历史版本
  python rollback_tool.py --cli                           # 强制控制台菜单
  python rollback_tool.py --proxy http://127.0.0.1:7890   # 指定代理
  ```

## 快速启动

环境要求：**Python 3.9+**（推荐 3.10–3.12）。

### Windows 免安装版（推荐，无需安装 Python）
1. 从 [GitHub Releases](https://github.com/Adriancanfly/PixivDesktopApp/releases/latest) 下载最新的 `PixivDesktopApp_v*.zip`（可同时下载同名 `.sha256` 校验文件）。
2. 完整解压到一个有写入权限的文件夹，保持 `PixivDesktopApp.exe` 与 `_internal` 文件夹在同一目录，直接双击 **`PixivDesktopApp.exe`** 即可运行，无需运行 `run.bat`、无需安装 Python 或任何依赖，也不会出现命令行窗口。
3. 首次运行会在 exe 同目录创建 `data/`、`downloads/`、`backups/`、`updates/`，分别保存配置与数据库、下载的原图、备份和更新文件。移动或更新时请保留这些目录，也不要单独移走 `_internal` 文件夹。

### Windows 源码运行
1. 安装 Python 3.9 或更高版本（安装时勾选 **Add Python to PATH**）。
2. 双击运行 **`run.bat`**。
   - 首次运行会自动创建 `.venv` 虚拟环境并安装 `requirements.txt` 中的依赖（`PySide6`、`pixivpy3`、`requests`、`PySocks`、`Pillow`）。
   - 之后每次双击即可直接启动，脚本通过 `pythonw` 后台启动，不会保留命令行窗口。

### 自行打包 exe
```bat
pip install -r requirements.txt pyinstaller
python tools\make_icon.py
python -m PyInstaller --noconfirm --clean PixivDesktopApp.spec
```
生成的免安装程序位于 `dist\PixivDesktopApp\`，其中 `PixivDesktopApp.exe` 为启动程序，`_internal\` 为运行库目录（分发时需整体打包，二者不可分开）。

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
2. 推送形如 `v1.15.0` 的 Git Tag，仓库内置的 GitHub Actions（`.github/workflows/release.yml`）会自动构建 Windows 免安装程序（`PixivDesktopApp.exe` + `_internal/`）并打进同一个 Release `.zip`（同时包含源码），并生成对应 `.sha256` 校验文件发布到 Releases。
3. 发布前更新仓库根目录的 [`RELEASE_NOTES.md`](RELEASE_NOTES.md)，工作流会将其内容作为 Release 更新说明一并发布。

## 多站点可扩展架构

项目已预留统一的站点适配器接口：

```text
providers/
├── base.py               # BaseSourceProvider 抽象接口、能力标志、FeedMode、统一异常
├── pixiv_provider.py     # Pixiv 实现
├── booru_base.py         # booru 通用基类（Cookie / HTTP / 缓存 / 下载入库 / 画师标签）
├── atfbooru_provider.py  # ATFBooru 实现（PoW 人机验证、登录、作品映射）
└── registry.py           # 站点注册中心
```

为新网站（例如 Danbooru、Gelbooru、Yande.re、Konachan 等）创建适配器的基础步骤如下：
1. 新建 `providers/<site>_provider.py`：booru 系站点继承 `BooruProviderBase`（已封装 Cookie 持久化、代理、图片下载、缓存与下载入库），其他类型站点继承 `BaseSourceProvider`。
2. 在 `providers/registry.py` 的 `create_default_registry()` 中调用 `registry.register(...)` 注册即可。

### 侧栏与站点账号

- 左上角的「站点」菜单切换在线浏览来源，选择会在下次启动时保留。
- 左下角的「账号」菜单列出各站点的登录入口与当前账号。
- 各 Provider 可实现 `create_login_dialog(account_config, parent)`，返回带有 `logged_in(dict)` 信号的对话框。登录凭证通过传入的配置对象保存；需要用户名密码的 booru 站点可直接复用 `ui/booru_login_dialog.py`。
- 支持自动恢复登录的 Provider 可实现 `create_restore_worker(account_config)`，返回带有 `finished_ok(dict)` 和 `failed(str)` 信号的未启动线程。公开作品和画师链接可分别通过 `work_url` 和 `artist_url` 提供。
- 通过 `get_feed_modes()` / `get_ranking_modes()` 声明站点支持的浏览模式，通过 `supports_*` 能力标志控制界面控件显示（如收藏、关注、标签同步、自动下载、标签更新、匿名浏览等）。
- Pixiv 保留原有配置字段。其他站点的账号设置保存在 `source_accounts` 下，代理设置共用。数据库已按 `source` 维度隔离，本地资料库与大图查看器按当前站点过滤；自动下载与占位图修复目前仍仅 Pixiv 可用。

## 本地数据目录

- `data/config.json`：本地配置（下载路径、缓存路径、代理、登录 Token、偏好设置）
- `data/pixiv_library.db`：SQLite 数据库（画师、作品、图片路径、尺寸方向、标签、同步记录）
- `data/thumb_cache/`、`online_preview_cache/`、`local_thumb_cache/`、`avatar_cache/`：各类图片缓存（可在设置中迁移至其他盘符）
- `downloads/`：默认下载目录（按 `画师名_画师ID/作品ID_p页码.后缀` 归档）
- `backups/`：软件更新前自动备份（`backup_*`）、回退前自动备份（`pre_rollback_*`）与已应用的离线安装包（`applied_zips/`）；每个备份目录内的 `manifest.json` 记录版本、被覆盖文件与此前不存在的新增文件清单
- `updates/`：待安装的离线 `.zip` 更新包（也可放置旧版本 zip 用于线下回退）

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
