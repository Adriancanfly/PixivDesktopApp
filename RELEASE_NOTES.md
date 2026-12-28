## v1.18.2 更新内容

### 修复「软件更新」点击无反应
- 修复 `ui/update_dialog.py` 缺少 `QVBoxLayout` 导入导致打开软件更新弹窗时抛出 `NameError` 的问题（v1.17.0 ~ v1.18.1 均受影响）
- 现在点击侧栏「软件更新」可以正常打开弹窗、检查新版本、查看更新说明并一键更新

### 发布方式调整：只需一个压缩包
- Release 不再单独附带 `.exe` 附件，仅发布一个 `PixivDesktopApp_vX.Y.Z.zip`（及 `.sha256` 校验文件）
- 压缩包内已包含 `PixivDesktopApp.exe`：解压后直接双击根目录的 **`PixivDesktopApp.exe`** 即可启动，无需运行 `.bat`、不会出现命令行窗口，也无需安装 Python 或任何依赖
- 压缩包同时保留源码文件，仍可使用 `run.bat` 以源码方式运行

### 更新与回退适配
- 打包版（exe）在线更新与线上回退改为从同一个发布压缩包中提取新版 `PixivDesktopApp.exe`，退出后自动替换并重启，无需单独的 exe 发布附件
- 源码版在线更新会自动跳过压缩包内的 exe 文件，只更新程序源码

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.1...v1.18.2
