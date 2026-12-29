# 跨站点重复检测与统一本地图库设计

> 状态：用户已确认核心方向（2026-12-28），本文档为落地前的设计基线，待评审后进入实施计划。

## 1. 背景与目标

项目已支持 Pixiv 与 ATFBooru（`booru.allthefallen.moe`）。ATFBooru 的帖子通常是画师在 Pixiv / X 等平台作品的转载或搬运，文件大小、编码、上传时间与文件名都可能不同，仅靠文件名或数据库 ID 无法识别重复。

本设计要解决四件事：

1. **跨站点作品去重**：下载 Pixiv 或 ATFBooru 作品时，识别本地已有同一作品，避免重复占用空间。
2. **跨站点作者统一**：利用 ATFBooru 画师页上的 Pixiv 主页链接把两个站点的同一作者归并为一个作者身份。
3. **统一本地图库**：本地资料库默认展示所有站点作品，并提供“来源”筛选（全部 / Pixiv / ATFBooru / 后续站点）。
4. **本地查重页面**：新增独立页面扫描并展示本地相似图片；新下载的疑似重复图片置顶；用户选择删除其中一张后记录决策，后续下载不再重复拉取。

每个站点继续保持独立的下载文件夹（现有 Pixiv 目录结构不变，ATFBooru 保持 `downloads/atfbooru/`，后续新站点使用 `downloads/<source_id>/`）。本地图库读取数据库中的绝对路径，因此目录分离不影响统一浏览。

## 2. 关键结论：哈希能力的边界

两类哈希解决不同问题，不能混用：

- **字节哈希（SHA-256）**：对文件完整字节计算。字节相同则哈希必相同，一个字节不同哈希就完全不同；可证明“文件逐字节一致”，但图片被重新压缩、缩放、加/去元数据后 SHA-256 就会变化。
- **感知哈希（pHash / dHash，64 位）**：把图片缩成小尺寸灰度图后提取低频结构（pHash 用 DCT 低频系数，dHash 用相邻像素亮度差）得到 64 位指纹；用汉明距离衡量相似度。它只是**相似度启发式**，不是“图片相同”的证明：
  - **误报可能**：构图/明暗分布接近的不同图片（纯色背景、相似姿势、同一模板、多页漫画相邻页）可能距离很小；
  - **漏报可能**：大幅裁切、镜像、旋转、加文字/水印、明显调色、拼图可能距离变大，但仍是同一作品。

因此本设计确定的硬规则：

1. **只有精确身份才允许自动跳过下载**：同一来源同一作品/页码已存在、`pixiv_id`/作品来源链接指向本地已有 Pixiv 作品、用户已记录删除的抑制项、或 SHA-256 与已抑制文件完全一致。自动跳过可以在设置中关闭（关闭后照常下载并进入查重页）。
2. **感知哈希永远不自动跳过、不自动删除**：极高相似也只作为候选。图片照常下载保存，同时记录相似关系，出现在“本地查重”页面最前面，由用户确认保留哪一张。
3. 删除操作必须由用户在查重页明确确认；删除后记录抑制信息，后续自动/手动下载命中时跳过（可在设置里关闭自动跳过）。

## 3. 术语

- **source**：站点来源 ID，如 `pixiv`、`atfbooru`。
- **精确链接（exact link）**：`work_links` / `artist_links` 中保存的外部平台 ID，如 `pixiv_illust:<illust_id>`、`pixiv_user:<user_id>`。
- **规范作者键（canonical artist key）**：跨站点归并作者的键。优先 `pixiv_user:<pixiv_user_id>`；没有 Pixiv 链接的作者退化为 `<source>:<artist_id>`。
- **抑制记录（suppression）**：用户已确认重复并删除/跳过的作品记录，用于阻止后续重复下载。
- **候选对（duplicate pair）**：两张本地图片被判定为“需要人工复核的相似候选”，带相似度距离与来源信息。

## 4. 数据模型

现有表已按 `source` 隔离：`artists(source, artist_id)`、`illusts(source, illust_id)`、`images(source, illust_id, page_index)` 等。新增以下表（全部通过 `database.py::_init_schema()` 的 `CREATE TABLE IF NOT EXISTS` 创建，不重建旧表）：

### 4.1 `work_links`

| 列 | 类型 | 说明 |
|---|---|---|
| source | TEXT | 本地作品来源 |
| illust_id | INTEGER | 本地作品 ID |
| link_type | TEXT | `pixiv_illust` / `pixiv_illust_source`（从 source URL 解析）等 |
| external_id | TEXT | 外部平台 ID，如 Pixiv 作品 ID 字符串 |
| url | TEXT | 外部页面 URL（可空） |
| updated_at | TEXT | 更新时间 |

主键 `(source, illust_id, link_type, external_id)`；索引 `(link_type, external_id)` 用于跨站精确查重。

### 4.2 `artist_links`

| 列 | 类型 | 说明 |
|---|---|---|
| source | TEXT | 本地画师来源 |
| artist_id | INTEGER | 本地合成/真实画师 ID |
| link_type | TEXT | `pixiv_user` / `pixiv_stacc` 等 |
| external_id | TEXT | Pixiv 用户 ID 或 stacc slug |
| url | TEXT | 外部主页 URL |
| updated_at | TEXT | 解析/更新时间 |

主键 `(source, artist_id, link_type, external_id)`；索引 `(link_type, external_id)`。ATFBooru 画师链接解析失败时可记录空结果缓存时间（在 `artists` 上增加 `links_checked_at TEXT`，避免重复抓取）。

### 4.3 `image_hashes`

| 列 | 类型 | 说明 |
|---|---|---|
| source | TEXT | 来源 |
| illust_id | INTEGER | 作品 ID |
| page_index | INTEGER | 页码（从 0 开始） |
| sha256 | TEXT | 文件精确字节哈希 |
| phash | TEXT | 16 位十六进制（64 bit）感知哈希 |
| dhash | TEXT | 16 位十六进制（64 bit）差分哈希 |
| width / height | INTEGER | 解码后尺寸 |
| aspect | REAL | width / height |
| computed_at | TEXT | 计算时间 |

主键 `(source, illust_id, page_index)`。

### 4.4 `duplicate_pairs`

存储待复核的相似候选对，供“本地查重”页面直接展示：

| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK AUTOINCREMENT | |
| source_a, illust_a, page_a | | 规范化顺序较小的一侧 |
| source_b, illust_b, page_b | | 另一侧 |
| distance | INTEGER | pHash 汉明距离（0–64） |
| aspect_delta | REAL | 两边宽高比相对差 |
| reason | TEXT | `hash_similar` / `exact_link`（用户在设置关闭自动跳过后出现） |
| origin | TEXT | `download`（新下载触发） / `scan`（本地扫描触发） |
| fresh_source, fresh_illust, fresh_page | | 触发候选的新作品（仅 `origin=download`），用于查重页置顶与“新下载”标记 |
| status | TEXT | `pending` / `ignored`（全部保留）/ `resolved`（已删除并记录） |
| created_at | TEXT | |

唯一约束 `(source_a, illust_a, page_a, source_b, illust_b, page_b)`；索引 `(status, origin, created_at)`。

规范化规则：`(source, illust_id, page_index)` 按字符串/数字排序，保证同一对只存一条。

### 4.5 `duplicate_suppressions`

用户删除/确认重复后的抑制记录：

| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK AUTOINCREMENT | |
| source | TEXT | 被删除/跳过的作品来源 |
| illust_id | INTEGER | 被删除作品 ID |
| page_index | INTEGER | 页码 |
| reason | TEXT | `hash_duplicate` / `exact_link` / `manual` |
| kept_source, kept_illust_id, kept_page_index | | 保留的对应作品（可空） |
| sha256 | TEXT | 被删除文件字节哈希 |
| phash | TEXT | 被删除图片感知哈希 |
| external_type, external_id | TEXT | 如 `pixiv_illust`、`123456`（可多行时逐条记录） |
| created_at | TEXT | |

索引 `(source, illust_id)`、`(external_type, external_id)`、`(sha256)`。

### 4.6 旧数据迁移与回填

- 新表全部增量创建；`illusts` 增加 `origin_url TEXT NOT NULL DEFAULT ''`（存帖子 `source` 原始链接，Pixiv 留空）。
- 迁移时为现有 Pixiv 数据回填：所有 Pixiv 画师写入 `artist_links(pixiv, artist_id, 'pixiv_user', artist_id, 'https://www.pixiv.net/users/<id>')`；所有 Pixiv 作品写入 `work_links(pixiv, illust_id, 'pixiv_illust', illust_id, 'https://www.pixiv.net/artworks/<id>')`。
- 现有 ATFBooru 数据的 `caption` 列可能含有 `pixiv.net/artworks/<id>`：迁移时解析并写入 `work_links`；ATFBooru 画师 Pixiv 链接在后续后台解析任务中按需补齐。
- 哈希不迁移、不阻塞启动：由本地查重页或下载入库时按需计算并缓存。

## 5. 身份解析与 Provider 契约

### 5.1 Provider 新增可选方法（`providers/base.py`）

- `get_work_links(self, illust: dict) -> List[dict]`：返回该作品可关联的外部链接，元素 `{"link_type": str, "external_id": str, "url": str}`。
  - `PixivProvider`：返回 `pixiv_illust`（`illust_id`，URL `https://www.pixiv.net/artworks/<id>`）。
  - `ATFBooruProvider`：优先取帖子 JSON 的 `pixiv_id`（非空整数）；否则从 `source` / `origin_url` 用正则匹配 `pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)`；返回 `pixiv_illust`（可标记来源为 `pixiv_illust_source`，但查重统一按 `link_type='pixiv_illust'` 匹配，`url` 保存原链接）。`source` 为其他站点 URL 时仅保存 `origin_url`，不建立 Pixiv 链接。
  - `BooruProviderBase`：默认返回空列表，未来 Danbooru/Gelbooru/Yande.re 可复用同一解析逻辑。
- `resolve_artist_links(self, artist_id: int, artist_name: str, artist_account: str) -> List[dict]`：返回外部主页链接。
  - `ATFBooruProvider` 实现：用 `artist_account` 或 `artist_name` 转下划线得到标签；先查 `artist_links` 缓存（由调用方/服务处理缓存，Provider 自身也可做内存缓存）；请求 `GET /artists/show_or_new?name=<tag>`（跟随重定向的 HTML 页面），正则提取 `https?://(?:www\.)?pixiv\.net/users/(\d+)` 取第一个作为 `pixiv_user`；若只有 `pixiv.net/stacc/<slug>` 则额外返回 `pixiv_stacc`，不用于 canonical 归并。解析失败返回 `[]`，不抛异常阻断下载。
  - `PixivProvider`：返回 `pixiv_user`（artist_id）。
- `register_artist`/`remember_artist` 已存在，保持。

### 5.2 归一化作品字典新增可选字段

- `origin_url`：帖子原始 `source` URL（ATF 填 `post["source"]`，Pixiv 为空）。
- `pixiv_id`：若帖子直接带 Pixiv 作品 ID 则填入（int，可空）。

这些字段只作为入库与链接解析输入，不要求所有 Provider 提供。

## 6. 统一本地图库

### 6.1 数据库查询

- `Database.query_illusts(..., source: Optional[str] = None)`：`source=None` 表示不过滤来源（全部站点）；`source_filter` 为具体 ID 时按该来源过滤。`get_stats`、`get_all_tags`、`get_all_artists` 同样支持 `source=None`。
- 新增 `Database.get_unified_artists(source=None)`：按规范作者键聚合画师：
  - 规范键：`COALESCE(artist_links(link_type='pixiv_user') -> 'pixiv:'||external_id, source||':'||artist_id)`；
  - 返回 `[{"canonical_key", "name", "count", "sources": "pixiv,atfbooru", "source_counts": {...}}]`；
  - 名称优先取 Pixiv 侧名字，否则取非空名称。
- `Database.query_illusts(..., canonical_artist: Optional[str] = None)`：按规范作者键过滤，匹配该作者在所有来源（或当前来源筛选内）的作品。
- 统计/标签筛选遵守 `source` 与 `canonical_artist` 条件。

### 6.2 本地资料库界面（`ui/local_gallery.py`）

- 构造参数由单一 Provider 改为 `registry`（或 `registry + db + config`），不再绑定当前站点。
- 工具栏新增“来源”下拉：`全部`、各 `registry.list_all()` 的站点显示名；选择持久化到 `config["local_source_filter"]`（默认 `all`）。
- 卡片/预览/收藏的内部字典键改为 `(source, illust_id)`；`LocalIllustCard` 保留 `source` 字段并显示小型来源徽标（如 `Pixiv` / `ATFBooru`）。
- 打开大图预览时按作品的 `source` 从 registry 取对应 Provider；收藏、更新标签等操作针对该作品所属 Provider，并按该 Provider 能力显示/隐藏。
- 画师下拉使用 `get_unified_artists(source_filter)`，显示“名称（总数）”；选中后传 `canonical_artist` 查询，可跨站展示同一作者作品；来源筛选同时生效。
- 点击本地卡片的画师名：发出 `open_artist_online(source_id, artist_id, name)`，`MainWindow` 将在线浏览切换到该作品所属站点并进入画师作品页（对 Pixiv 为画师主页，对 ATFBooru 为画师标签作品）。

### 6.3 主窗口与侧栏

- 侧栏站点切换只切换“在线探索/自动下载”的当前站点，不改变本地资料库的来源筛选。
- 本地资料库通过自己的来源筛选控制显示范围。

## 7. 下载入库与去重流程

### 7.1 共享入库服务（新增 `library_service.py`）

把“链接持久化、精确去重判断、保存后算哈希与候选记录、抑制记录、删除重复”抽成与 Provider 无关的服务函数，Pixiv 与 booru 下载器都调用它，避免各写一份：

- `normalize_work_links(links)` 去重整理。
- `record_work_links(db, source, illust_id, links)`。
- `find_exact_duplicates(db, source, illust_id, links) -> List[dict]`：在 `work_links` 中按 `(link_type, external_id)` 查找其他来源/其他 `illust_id` 的本地作品。
- `find_suppression_for_work(db, source, illust_id, page_index, links=None, sha256="") -> Optional[dict]`：按 `(source, illust_id, page_index)`、外部链接 `(external_type, external_id)`、`sha256` 查抑制记录。
- `record_suppression(db, deleted_ref, kept_ref=None, reason="", links=None, hashes=None)`。
- `compute_and_store_hashes(db, source, illust_id, page_index, file_path) -> dict|None`：调用 `image_utils.compute_image_hashes` 并写 `image_hashes`。
- `register_saved_image(db, source, illust_id, page_index, file_path, config) -> None`：入库后算哈希并查本地相似图片；发现候选写入 `duplicate_pairs(origin='download', fresh=...)`，**不删除、不跳过**。
- `resolve_artist_links_for_work(db, provider, illust, delay=0.3)`：对 ATFBooru 作品解析画师 Pixiv 链接（受 `artist_links`/`artists.links_checked_at` 缓存与延迟约束）。
- `delete_duplicate_image(db, source, illust_id, page_index, kept_ref, reason, delete_work_if_empty=True)`：删除被选中的图片文件与 `images` 记录；若作品无剩余图片则删除 `illusts`/`illust_tags` 记录；写入 `duplicate_suppressions`；把涉及该作品的待处理 `duplicate_pairs` 标记为 `resolved`；返回删除的文件路径列表。

### 7.2 下载前检查（手动单张下载与自动下载共用）

对每个待下载作品/页：

1. **同来源已存在**：`db.has_image(illust_id, page_index, source=source)` 为真 → 保持现有跳过逻辑。
2. **抑制记录命中**：`find_suppression_for_work` 命中且设置 `auto_skip_exact_duplicates=True`（默认）→ 跳过该页并记录日志；若关闭设置则照常下载，并在查重页标注。
3. **跨站精确链接命中**：`find_exact_duplicates` 找到本地另一来源同一 `pixiv_illust` 且设置开启 → 跳过下载，写入抑制记录（`reason='exact_link'`，`source/illust/page` 指向被跳过作品，`kept_*` 指向已有作品），日志说明“本地已有 Pixiv 作品 #id”；设置关闭时照常下载，并把该候选写入 `duplicate_pairs(reason='exact_link')` 供查重页查看。
4. **注意**：以上判断使用作品 JSON 中的链接信息，不需要下载图片字节。若作品没有链接信息，则不会在这里被跳过。

### 7.3 下载后处理

- 每个图片页保存（写文件 + `db.upsert_image`）后立即调用 `register_saved_image`：
  1. 计算 SHA-256、pHash、dHash、尺寸/宽高比并写入 `image_hashes`；
  2. 查 `duplicate_suppressions` 的 `sha256`：完全字节一致且设置开启 → 视为已删除副本的相同文件，删除刚落盘文件与 DB 记录并避免重复（这一条属于精确字节一致，不是感知哈希）；
  3. 查本地其他图片的 pHash（默认汉明距离 ≤ 8 且宽高比相对差 ≤ 10%；阈值可配置）：发现相似则写入 `duplicate_pairs(origin='download', fresh_source/fresh_illust/fresh_page=本作品, status='pending')`；
  4. **无论相似度多高，都不自动删除/不跳过本图片**；新图正常保留并在“本地查重”页置顶显示。
- 新下载作品保存后异步解析画师 Pixiv 链接（失败不重试风暴，写入 `links_checked_at` 后按冷却期重试）。

### 7.4 设置项（`ui/settings_dialog.py` 与 `config.py::DEFAULT_CONFIG`）

- `auto_skip_exact_duplicates: bool = True`：下载时自动跳过“精确重复”（同来源已存在、用户已删除的抑制记录、跨站 `pixiv_id` 相同、SHA-256 相同的已删除文件）。关闭后所有图片均下载，只在查重页提示。
- `dedup_phash_threshold: int = 8`：本地查重页的 pHash 汉明距离阈值（2–20 可调）。
- `local_source_filter: str = "all"`：本地资料库来源筛选记忆。

## 8. 本地查重页面与哈希扫描

### 8.1 入口与布局（新增 `ui/duplicate_review.py`）

- 侧栏新增“本地查重”导航项；页面顺序：本地资料库(0)、在线探索(1)、本地查重(2)、自动下载(3)。保留在线探索索引为 1，避免破坏现有自动加载与登录回调判断。
- 顶部工具栏：
  - “扫描相似图片”按钮（有未计算哈希时显示数量，可停止）；
  - 阈值选择（默认 8，修改后重新筛选已有哈希候选）；
  - “刷新”按钮；
  - 进度条与当前状态文案。
- 主体为待复核分组列表（按组展示）：
  - **排序**：`origin='download'` 且 `status='pending'` 的组优先，按 `created_at DESC` 置顶，并带“新下载”徽标；其后是 `origin='scan'` 的组按相似度距离/时间排序；
  - 每组显示 2 张（或多张）本地缩略图（从 `images.file_path` 加载）、来源徽标、画师名、作品 ID/页码、分辨率、pHash 距离与宽高比差；
  - 操作按钮：每张图旁“保留此张并删除其他”（删除前弹确认框列出文件路径与数量，用户确认后调用 `library_service.delete_duplicate_image`）；组级“全部保留/忽略”（`status='ignored'`，不再提示）。
- 删除完成后发出 `library_changed` 信号：本地资料库刷新统计/列表；查重页移除或更新该组；主窗口状态栏提示已记录抑制。

### 8.2 哈希计算（新增 `image_utils.py`）

- 依赖：在 `requirements.txt` 增加 `numpy>=1.26`（允许新增依赖；PyInstaller 会自动收集 numpy）。
- `compute_image_hashes(path) -> dict`：
  - `sha256`：分块读取文件字节；
  - `phash`：Pillow 打开转灰度 → resize 32×32 → numpy 二维 DCT-II → 取左上 8×8（去掉 DC 后 63 个或标准 64 个）中位数阈值 → 64 bit 十六进制；
  - `dhash`：resize 9×8 灰度 → 相邻列亮度比较 → 64 bit 十六进制；
  - `width/height/aspect`。
  - 解码失败（损坏/非图片）返回 `None` 并记录，不阻塞整批扫描。
- `hamming_hex(a, b) -> int`：64 位十六进制异或后 `bit_count()`。
- 候选检索：`find_similar_hashes(existing_hashes, target_hash, threshold, aspect_tolerance=0.10)`。为控制大库扫描耗时，先按宽高比容差过滤，再用 32×2-bit band 分桶候选（64 位切成 32 个 2-bit 段；汉明距离 ≤ 阈值时至少有 `32 - threshold` 个 band 完全相同，因此不会漏掉候选；阈值 2–20 均安全），最后精确计算汉明距离；结果按距离升序。

### 8.3 扫描线程（`workers.py` 或 `ui/duplicate_review.py`）

- `HashScanWorker(QThread)`：
  - 查询缺少 `image_hashes` 的 `(source, illust_id, page_index, file_path)`，以及用户主动“重新扫描”时可选全量；
  - 逐张计算哈希并写入 `image_hashes`；对每张新哈希在已加载索引中查相似候选并写入 `duplicate_pairs(origin='scan')`；
  - 分批发射 `progress(current, total, message)` / `finished_summary(dict)` / `failed(str)`，支持 `stop()`；
  - 默认不删除任何文件。用户调整阈值时，可直接用已有 `image_hashes` 重新生成/过滤 `scan` 候选（无需重新解码图片）。

### 8.4 分组展示规则

- 候选对以无向图连通分量组成“重复组”；同一组内如果某作品是多页图，仅展示匹配的页码缩略图，其他页可在备注中提示。
- 已被 `ignored` 的组不再默认显示（可提供“显示已忽略”开关，首版可先隐藏）。
- 已 `resolved` 的组不显示；被删除作品的哈希/文件不存在时优雅跳过。

## 9. 错误处理与边界

- **站点链接解析失败**：返回空列表，不抛异常、不阻塞下载；冷却期内不再反复请求画师页；用户仍可在本地图库按原站点作者筛选。
- **ATFBooru 多画师/社团**：只取主画师标签（`tag_string_artist` 第一个）建立作者链接；其他画师不自动归并，避免错误合并。
- **Pixiv 作品 ID 相同但版本不同**：`pixiv_id` 相同视为同一作品（精确）；如果本地想保留不同尺寸版本，可关闭 `auto_skip_exact_duplicates`。
- **pHash 误报/漏报**：查重页只展示候选，不自动操作；界面显示相似度距离与宽高比供判断；可调阈值。
- **删除操作**：必须二次确认；仅删除当前选中作品/页的文件与 DB 记录；若同一作品多页仅删匹配页时保留其余页与作品记录；失败的文件删除按已有容错处理（记录警告但不影响 DB 一致性）。
- **多线程**：哈希扫描与下载线程使用各自数据库连接（现有 `Database` 线程局部连接已支持）；WAL 下并发读写安全。
- **性能**：哈希计算在后台线程；扫描增量进行；候选索引限制在已加载哈希集合，避免每次 O(N²) SQL。

## 10. 非目标（YAGNI）

- 不自动合并不同下载目录中的文件，不移动已有 Pixiv 文件。
- 不对图片做内容修复、克隆消除、OCR 或跨站上传。
- 不为所有第三方站点实现通用爬虫；本阶段只解析 ATFBooru 的 `pixiv_id` / `source` 与画师页 Pixiv 链接，其余平台留待后续按同一 `work_links/artist_links` 扩展。
- 不做相似图片的自动删除或自动跳过（pHash 仅候选）。

## 11. 测试策略

仓库目前无自动化测试；新增标准库 `unittest` 测试（不引入 pytest 依赖），CI 的 `compileall` 保持兼容：

1. **哈希工具**：用 PIL/numpy 合成图片生成“缩放 / JPEG 重压缩 / 轻微裁剪”变体，断言同源变体 pHash 距离小于不同随机图距离；断言高相似不保证相等（存在误报用例仅作为阈值参考，不参与自动决策）；断言 SHA-256 只在字节完全一致时相同。
2. **数据库**：新表创建、旧库迁移后旧数据保留、新表默认空；链接/哈希/候选对/抑制记录 CRUD；`query_illusts(source=None)` 与 `canonical_artist` 跨站过滤；`get_unified_artists`。
3. **Provider 解析**：ATF 帖子 `pixiv_id` 优先、`source` 正则（含 `/en/artworks/`）、无效链接不产生链接；画师页 HTML fixture 解析 `pixiv.net/users/<id>`；解析失败不抛异常。
4. **入库去重**：模拟已有 Pixiv 本地作品，下载 ATF 同 `pixiv_id` 作品时自动跳过并写抑制；关闭设置时下载并写 `exact_link` 候选；pHash 高度相似的下载**不被跳过**且生成 `origin='download'` 置顶候选；SHA-256 命中已删除抑制时跳过；删除并记录抑制后再次下载跳过。
5. **界面冒烟（离屏 Qt）**：统一本地库来源筛选与跨站画师筛选；查重页加载候选组、置顶排序、忽略/删除流程写入 `resolved` 与抑制记录。

## 12. 推荐实施阶段

1. **阶段 A — 基础能力**：`image_utils.py`（numpy pHash/dHash/sha256）+ 测试；数据库新表/迁移/查询方法 + 测试；Provider 链接解析（作品链接 + ATF 画师页解析）+ 测试。
2. **阶段 B — 共享入库与精确去重**：`library_service.py`；Pixiv 与 ATFBooru 下载器接入精确去重、抑制记录、保存后哈希与候选记录；设置项 `auto_skip_exact_duplicates`；测试。
3. **阶段 C — 统一本地图库**：`Database` 全站/规范作者查询；`LocalGalleryWidget` 跨站来源筛选、组合键、按来源选 Provider、统一作者筛选；主窗口/侧栏适配；测试。
4. **阶段 D — 本地查重页面**：`ui/duplicate_review.py`、`HashScanWorker`、分组展示、删除/忽略、写入抑制与刷新；侧栏/主窗口加入页面；测试。
5. **阶段 E — 收尾**：设置界面补全、README/发布说明、全量回归、真实 ATFBooru 会话联调（不修改用户真实数据）、版本发布。
