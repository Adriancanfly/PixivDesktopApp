import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ui import theme
from ui.dialogs import ask, error
from ui.glass import GlassDialog
from updater import (
    BACKUPS_DIR,
    UPDATES_DIR,
    apply_update_zip,
    check_github_update,
    download_github_release_asset,
    extract_exe_from_zip,
    inspect_update_zip,
    is_frozen_app,
    list_pending_update_zips,
    restart_app,
    stage_exe_update,
)
from version import APP_VERSION, UPDATE_GITHUB_REPO


class CheckGithubUpdateThread(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, repo: str = UPDATE_GITHUB_REPO, proxy: str = ""):
        super().__init__()
        self.repo = repo
        self.proxy = proxy

    def run(self):
        try:
            info = check_github_update(self.repo, APP_VERSION, proxy=self.proxy)
            self.finished_ok.emit(info)
        except Exception as e:
            self.failed.emit(str(e))


class _DownloadAndApplyThread(QThread):
    log_msg = Signal(str)
    dl_progress = Signal(int, int)
    finished_ok = Signal(dict, bool)
    failed = Signal(str)

    def __init__(self, download_url: str, asset_name: str, proxy: str = "", new_version: str = ""):
        super().__init__()
        self.download_url = download_url
        self.asset_name = asset_name
        self.proxy = proxy
        self.new_version = new_version

    def run(self):
        try:
            self.log_msg.emit(f"正在下载更新包：{self.asset_name} …")
            target = download_github_release_asset(
                self.download_url,
                self.asset_name,
                proxy=self.proxy,
                progress_cb=lambda d, t: self.dl_progress.emit(d, t),
            )
            if is_frozen_app():
                self.log_msg.emit("下载完成，正在从压缩包中提取新版本程序文件…")
                exe_path = extract_exe_from_zip(target)
                summary = stage_exe_update(exe_path, log_cb=self.log_msg.emit)
                summary["new_version"] = self.new_version
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
                self.finished_ok.emit(summary, False)
                return
            self.log_msg.emit("下载完成，开始自动备份并应用更新…")
            summary, req_changed = apply_update_zip(target, log_cb=self.log_msg.emit)
            self.finished_ok.emit(summary, req_changed)
        except Exception as e:
            self.failed.emit(str(e))


class _ApplyUpdateThread(QThread):
    log_msg = Signal(str)
    finished_ok = Signal(dict, bool)
    failed = Signal(str)

    def __init__(self, zip_path: Path):
        super().__init__()
        self.zip_path = zip_path

    def run(self):
        try:
            summary, req_changed = apply_update_zip(
                self.zip_path, log_cb=self.log_msg.emit
            )
            self.finished_ok.emit(summary, req_changed)
        except Exception as e:
            self.failed.emit(str(e))


class UpdateDialog(GlassDialog):
    def __init__(
        self,
        config=None,
        initial_info: Optional[dict] = None,
        on_before_restart=None,
        parent=None,
    ):
        super().__init__(parent, title="软件更新", resizable=True)
        self.config = config
        self._latest_info: Optional[dict] = initial_info
        self._on_before_restart = on_before_restart
        self._worker = None
        self.setMinimumSize(620, 560)
        self._build_ui()
        self._refresh_pending()
        if initial_info:
            self._show_check_result(initial_info)

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(22, 6, 22, 20)
        layout.setSpacing(12)

        # --- Section 1: Online Auto-Update (repo is hardcoded, hidden from user) ---
        online_box = QFrame()
        online_box.setObjectName("onlineBox")
        o_layout = QVBoxLayout(online_box)
        o_layout.setContentsMargins(16, 14, 16, 14)
        o_layout.setSpacing(9)

        top_row = QHBoxLayout()
        header = QLabel(f"当前版本：v{APP_VERSION}")
        header.setProperty("role", "title")
        top_row.addWidget(header)
        top_row.addStretch()

        self.check_btn = QPushButton("检查更新")
        self.check_btn.setObjectName("primaryBtn")
        self.check_btn.clicked.connect(self._check_online)
        top_row.addWidget(self.check_btn)
        o_layout.addLayout(top_row)

        self.status_lbl = QLabel("点击「检查更新」检测是否有新版本可用。")
        self.status_lbl.setObjectName("statusLabel")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setProperty("tone", "muted")
        o_layout.addWidget(self.status_lbl)

        opt_row = QHBoxLayout()
        self.auto_cb = QCheckBox("启动软件时自动检查更新")
        self.auto_cb.setChecked(bool(self.config.get("auto_check_update", True)) if self.config else True)
        self.auto_cb.toggled.connect(self._save_prefs)
        opt_row.addWidget(self.auto_cb)
        opt_row.addStretch()

        self.open_rel_btn = QPushButton("查看更新详情")
        self.open_rel_btn.setVisible(False)
        self.open_rel_btn.clicked.connect(self._open_release_page)
        opt_row.addWidget(self.open_rel_btn)

        self.install_btn = QPushButton("立即下载并更新")
        self.install_btn.setObjectName("primaryBtn")
        self.install_btn.setVisible(False)
        self.install_btn.clicked.connect(self._start_online_install)
        opt_row.addWidget(self.install_btn)
        o_layout.addLayout(opt_row)

        self.dl_bar = QProgressBar()
        self.dl_bar.setVisible(False)
        o_layout.addWidget(self.dl_bar)

        layout.addWidget(online_box)

        # --- Release notes / update log ---
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("更新说明与安装日志将显示在这里…")
        layout.addWidget(self.log_view, 1)

        # --- Section 2: Offline local zip fallback ---
        list_header = QHBoxLayout()
        local_lbl = QLabel("离线更新包（updates/ 文件夹）：")
        local_lbl.setProperty("role", "muted")
        list_header.addWidget(local_lbl)
        list_header.addStretch()
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self._refresh_pending)
        list_header.addWidget(refresh_btn)
        open_updates_btn = QPushButton("打开 updates")
        open_updates_btn.clicked.connect(lambda: self._open_dir(UPDATES_DIR))
        list_header.addWidget(open_updates_btn)
        layout.addLayout(list_header)

        self.zip_list = QListWidget()
        self.zip_list.setMaximumHeight(92)
        layout.addWidget(self.zip_list)

        btn_row = QHBoxLayout()
        self.apply_selected_btn = QPushButton("安装选中离线包")
        self.apply_selected_btn.clicked.connect(self._apply_selected)
        btn_row.addWidget(self.apply_selected_btn)

        self.browse_btn = QPushButton("选择 .zip 更新包…")
        self.browse_btn.clicked.connect(self._browse_and_apply)
        btn_row.addWidget(self.browse_btn)

        bkp_btn = QPushButton("查看备份")
        bkp_btn.clicked.connect(lambda: self._open_dir(BACKUPS_DIR))
        btn_row.addWidget(bkp_btn)
        btn_row.addStretch()

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        tip = QLabel("更新会自动备份旧文件，绝不会覆盖登录凭证、图片和标签数据库。")
        tip.setProperty("role", "hint")
        layout.addWidget(tip)

    def _save_prefs(self):
        if self.config:
            self.config.set("auto_check_update", self.auto_cb.isChecked(), auto_save=True)

    def _check_online(self):
        self.check_btn.setEnabled(False)
        self.install_btn.setVisible(False)
        self.open_rel_btn.setVisible(False)
        self.status_lbl.setText("正在检查最新版本…")
        theme.set_prop(self.status_lbl, "tone", "muted")
        proxy = self.config.get("proxy", "") if self.config else ""

        worker = CheckGithubUpdateThread(UPDATE_GITHUB_REPO, proxy=proxy)
        self._worker = worker
        worker.finished_ok.connect(self._show_check_result)
        worker.failed.connect(self._on_check_failed)
        worker.start()

    def _show_check_result(self, info: dict):
        self.check_btn.setEnabled(True)
        self._latest_info = info
        self.open_rel_btn.setVisible(bool(info.get("html_url")))
        if info.get("has_update"):
            self.status_lbl.setText(
                f"发现新版本 v{info['latest_version']}（当前 v{info['current_version']}）"
            )
            theme.set_prop(self.status_lbl, "tone", "success")
            self.install_btn.setVisible(bool(info.get("download_url")))
            self.log_view.setPlainText(
                f"【{info['release_name']}】\n\n{info.get('notes') or '（暂无更新说明）'}"
            )
        else:
            self.status_lbl.setText(
                f"当前已是最新版本（v{info['current_version']}）。"
            )
            theme.set_prop(self.status_lbl, "tone", "muted")
            self.install_btn.setVisible(False)

    def _on_check_failed(self, err: str):
        self.check_btn.setEnabled(True)
        self.status_lbl.setText(f"检查更新失败：{err}")
        theme.set_prop(self.status_lbl, "tone", "danger")

    def _open_release_page(self):
        if self._latest_info and self._latest_info.get("html_url"):
            webbrowser.open(self._latest_info["html_url"])

    def _start_online_install(self):
        if not self._latest_info or not self._latest_info.get("download_url"):
            return
        ver = self._latest_info.get("latest_version", "")
        if not ask(
            self,
            "确认更新",
            f"即将下载并自动安装 v{ver}，原文件会自动备份。\n确定继续吗？",
            ok_text="下载并更新",
        ):
            return

        self._set_busy(True)
        self.dl_bar.setVisible(True)
        self.dl_bar.setValue(0)
        self.log_view.clear()
        proxy = self.config.get("proxy", "") if self.config else ""
        worker = _DownloadAndApplyThread(
            self._latest_info["download_url"],
            self._latest_info.get("asset_name") or f"update_v{ver}.zip",
            proxy=proxy,
            new_version=ver,
        )
        self._worker = worker
        worker.log_msg.connect(self.log_view.appendPlainText)
        worker.dl_progress.connect(self._on_dl_progress)
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _on_dl_progress(self, done: int, total: int):
        if total > 0:
            self.dl_bar.setMaximum(total)
            self.dl_bar.setValue(done)
        else:
            self.dl_bar.setMaximum(0)

    def _set_busy(self, busy: bool):
        self.check_btn.setEnabled(not busy)
        self.install_btn.setEnabled(not busy)
        self.apply_selected_btn.setEnabled(not busy)
        self.browse_btn.setEnabled(not busy)

    def _refresh_pending(self):
        self.zip_list.clear()
        zips = list_pending_update_zips()
        if not zips:
            item = QListWidgetItem("（暂无待安装的离线更新包）")
            item.setFlags(Qt.NoItemFlags)
            self.zip_list.addItem(item)
            self.apply_selected_btn.setEnabled(False)
            return

        for zp in zips:
            try:
                info = inspect_update_zip(zp)
                ver = f"v{info['new_version']}" if info["new_version"] else "补丁包"
                label = f"{zp.name}  [{ver} · {info['file_count']} 个文件]"
            except Exception:
                label = f"{zp.name}  [无法读取]"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, str(zp))
            self.zip_list.addItem(item)
        self.zip_list.setCurrentRow(0)
        self.apply_selected_btn.setEnabled(True)

    def _apply_selected(self):
        item = self.zip_list.currentItem()
        if not item:
            return
        raw_path = item.data(Qt.UserRole)
        if not raw_path:
            return
        self._start_local_update(Path(raw_path))

    def _browse_and_apply(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择更新包 (.zip)", str(UPDATES_DIR), "Zip 压缩包 (*.zip)"
        )
        if file_path:
            self._start_local_update(Path(file_path))

    def _start_local_update(self, zip_path: Path):
        try:
            info = inspect_update_zip(zip_path)
        except Exception as e:
            error(self, "无效的更新包", str(e))
            return

        ver_tip = f"v{info['new_version']}" if info["new_version"] else "增量补丁"
        msg = (
            f"确认安装离线更新包：{zip_path.name}（{ver_tip}）？\n\n"
            f"• 将更新 {info['file_count']} 个程序文件\n"
            f"• 自动跳过 {info['skipped_count']} 个受保护的数据/缓存文件\n"
            f"• 原有文件会自动备份到 backups/ 目录"
        )
        if not ask(self, "确认更新", msg, ok_text="安装更新"):
            return

        self._set_busy(True)
        self.log_view.clear()
        self.log_view.appendPlainText("开始执行更新…")

        worker = _ApplyUpdateThread(zip_path)
        self._worker = worker
        worker.log_msg.connect(self.log_view.appendPlainText)
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _on_done(self, summary: dict, _req_changed: bool):
        self._set_busy(False)
        self.dl_bar.setVisible(False)
        self._refresh_pending()
        ver = f"v{summary['new_version']}" if summary.get("new_version") else "最新版本"
        self.log_view.appendPlainText(f"=== 更新成功！共更新 {summary['updated_count']} 个文件 ===")
        if ask(
            self,
            "更新完成",
            f"已成功更新到 {ver}（更新了 {summary['updated_count']} 个文件）。\n"
            "是否立即重启软件以应用新版本？",
            ok_text="立即重启",
            cancel_text="稍后",
        ):
            restart_app(before_exit=self._on_before_restart)

    def _on_failed(self, err: str):
        self._set_busy(False)
        self.dl_bar.setVisible(False)
        self.log_view.appendPlainText(f"更新失败：{err}")
        error(self, "更新失败", err)

    @staticmethod
    def _open_dir(path: Path):
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
