## v1.18.4 更新内容

### 修复打包版启动报错
- 修复打包版启动时弹出 `Failed to load Python DLL ...\_MEI...\python312.dll`（`LoadLibrary: 找不到指定的模块`）的问题
- 打包方式由单文件 onefile 改为 onedir：压缩包内直接提供 `PixivDesktopApp.exe` 与 `_internal` 运行库目录，启动时从程序目录加载 Python / Qt 运行库，不再每次解压到系统临时目录 `_MEIxxxx`
- 避免临时目录被清理或被杀毒软件拦截 DLL 导致无法启动，同时启动更快

### 使用说明
- 解压后请保持 `PixivDesktopApp.exe` 与 `_internal` 文件夹在同一目录，直接双击 `PixivDesktopApp.exe` 即可运行
- 如果之前解压过旧版本，建议删除旧文件后用本次压缩包重新完整解压
- 打包版的在线更新与线上回退已适配 onedir：自动从新版压缩包提取 exe 与 `_internal`，退出后整体替换并重新启动
- 源码版在线更新会自动跳过压缩包内的 exe 与 `_internal` 运行库，只更新源码

**完整变更对比 / Full Changelog**: https://github.com/Adriancanfly/PixivDesktopApp/compare/v1.18.3...v1.18.4
