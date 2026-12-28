## v1.18.1 更新内容

### 液态玻璃细节修复
- 液态玻璃面板与对话框改用连续曲率圆角（iOS 风格 squircle），修复大圆角处过渡生硬、像被截断的问题
- 柔化玻璃边缘高光：移除紧贴描边的第二条硬轮廓线，改为柔和内发光带；顶部高光条改为两端渐隐；降低颗粒噪点强度
- 输入框、下拉框等控件调亮并提高通透度，在浅色或明亮背景图片上不再呈现生硬的深色色块

### 新增 Windows 单文件 exe
- 新增 PyInstaller 打包配置（`PixivDesktopApp.spec`）与应用图标（`assets/app.ico`）
- Release 新增 `PixivDesktopApp_v1.18.1_win64.exe`：已内置 Python、PySide6、Pillow、pixivpy3、requests 等全部运行依赖，下载后双击即可运行，**无需安装 Python 或任何依赖**
- 打包版以无控制台窗口模式启动，不再弹出命令行黑框
- 打包版的配置、数据库、下载与缓存数据保存在 exe 同目录的 `data/`、`downloads/` 中，替换 exe 不会丢失数据
- 打包版内置自更新与线上回退支持：自动下载新版 exe，退出后替换自身并重新启动
- 源码运行 `run.bat` 改为使用 `pythonw` 启动，同样不再保留命令行窗口
- GitHub Actions 发版流程新增 Windows 可执行文件自动构建，后续版本会同时发布 exe 与源码 zip

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.0...v1.18.1
