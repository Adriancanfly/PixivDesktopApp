## v1.21.1 更新内容

### ATFBooru 抓取稳定性
- 在线列表与媒体请求增加连接重置、超时、限流及 5xx 自动重试；重试耗尽后显示中文友好提示，不再直接暴露 `ConnectionResetError(10054)`。
- 媒体下载改为线程独立会话并同步主会话 Cookie；检测到验证页或过期 `atf-anti-bot` Cookie 时自动重新完成 PoW 验证。
- 自动跳过没有任何媒体地址的未完成帖子，兼容 `media_asset.variants` 中的缩略图、预览图与原图地址。
- 缩略图下载失败时自动回退到大图、原图地址；ATFBooru 缩略图并发调整为 3，降低站点断连概率。

### ATFBooru 收藏
- 开放 ATFBooru 收藏与取消收藏，使用站点 `favorites.js` 接口并自动附带 CSRF Token；登录失效时自动刷新后重试。
- 在线探索与本地图库的 ATFBooru 作品卡片同步显示图片右下角小红心；未登录点击时会提示先登录账号。
- 收藏 / 取消收藏成功后同步更新卡片状态与本地在线收藏缓存。

### 测试
- 新增 ATFBooru 抓取恢复、Cookie 过期、媒体地址回退、CSRF 解析、收藏 / 取消收藏与缩略图回退回归测试；完整测试集共 50 项。

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.21.0...v1.21.1
