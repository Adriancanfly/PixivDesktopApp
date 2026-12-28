"""版本回退对话框：线上拉取历史 Release，线下恢复本地备份或离线旧版本 zip。"""
from __future__ import annotations

import subprocess
import sys
import webbrowser
import re
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.dialogs import ask, error, info
from ui.glass import GlassDialog
from updater import (
    BACKUPS_DIR,
    UPDATES_DIR,
    apply_rollback_zip,
    download_github_release_asset,
    extract_exe_from_zip,
    inspect_update_zip,
    is_frozen_app,
    list_backups,
    list_github_releases,
    restart_app,
    rollback_from_backup,
    stage_exe_update,
)
from version import APP_VERSION, UPDATE_GITHUB_REPO

# Keep background threads alive even if the dialog is closed while they run.
# Finished workers are released in the GUI thread (or pruned on the next start).
_LIVE_WORKERS: set = set()


def _retain_worker(worker: QThread):
    for old in [w for w in _LIVE_WORKERS if w.isFinished()]:
        _LIVE_WORKERS.discard(old)
    _LIVE_WORKERS.add(worker)


class _ListReleasesThread(QThread):
    finished_ok = Signal(list)
    failed = Signal(str)

    def __init__(self, repo: str, current_version: str, proxy: str = ""):
        super().__init__()
        self.repo = repo
        self.current_version = current_version
        self.proxy = proxy

    def run(self):
        try:
            releases = list_github_releases(self.repo, self.current_version, proxy=self.proxy)
            self.finished_ok.emit(releases)
        except Exception as e:
            self.failed.emit(str(e))


class _RollbackBackupThread(QThread):
    log_msg = Signal(str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, backup_dir: Path):
        super().__init__()
        self.backup_dir = Path(backup_dir)

    def run(self):
        try:
            summary = rollback_from_backup(self.backup_dir, log_cb=self.log_msg.emit)
            self.finished_ok.emit(summary)
        except Exception as e:
            self.failed.emit(str(e))


class _ApplyRollbackZipThread(QThread):
    """离线 zip 回退（直接安装），或线上回退（先下载再安装）。"""

    log_msg = Signal(str)
    dl_progress = Signal(int, int)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        zip_path: Optional[Path] = None,
        download_url: str = "",
        asset_name: str = "",
        proxy: str = "",
    ):
        super().__init__()
        self.zip_path = Path(zip_path) if zip_path else None
        self.download_url = download_url
        self.asset_name = asset_name
        self.proxy = proxy

    def run(self):
        try:
            target = self.zip_path
            if target is None:
                self.log_msg.emit(f"正在下载历史版本：{self.asset_name} …")
                target = download_github_release_asset(
                    self.download_url,
                    self.asset_name,
                    proxy=self.proxy,
                    progress_cb=lambda d, t: self.dl_progress.emit(d, t),
                )
                self.log_msg.emit("下载完成，开始备份当前版本并回退…")
            if is_frozen_app():
                exe_path = extract_exe_from_zip(target)
                summary = stage_exe_update(exe_path, log_cb=self.log_msg.emit)
                match = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", self.asset_name or "")
                summary["to_version"] = match.group(1) if match else ""
                if self.zip_path is None:
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
                self.finished_ok.emit(summary)
                return
            summary, _req_changed = apply_rollback_zip(target, log_cb=self.log_msg.emit)
            self.finished_ok.emit(summary)
        except Exception as e:
            self.failed.emit(str(e))


class RollbackDialog(GlassDialog):
    def __init__(self, config=None, on_before_restart=None, parent=None):
        super().__init__(parent, title="版本回退", resizable=True)
        self.config = config
        self._on_before_restart = on_before_restart
        self._worker = None
        self._list_worker = None
        self._releases: List[dict] = []
        self._backups: List[dict] = []
        self._busy = False
        self.setMinimumSize(720, 600)
        self._build_ui()
        self._refresh_backups()
        self._refresh_releases()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(22, 6, 22, 20)
        layout.setSpacing(12)

        header = QFrame()
        header.setObjectName("dialogSection")
        h_layout = QVBoxLayout(header)
        h_layout.setContentsMargins(16, 12, 16, 12)
        h_layout.setSpacing(4)
        top = QHBoxLayout()
        title = QLabel(f"当前版本：v{APP_VERSION}")
        title.setProperty("role", "title")
        top.addWidget(title)
        top.addStretch()
        self.version_badge = QLabel("回退前自动备份 · 随时可恢复")
        self.version_badge.setProperty("badge", "pages")
        top.addWidget(self.version_badge)
        h_layout.addLayout(top)
        tip = QLabel(
            "版本回退会用旧版本的程序文件覆盖当前程序，但不会改动 data/、downloads/ 中的登录凭证、图片与数据库。"
            "每次回退前都会自动备份当前版本（pre_rollback_*），回退后仍可再次回退恢复。"
        )
        tip.setWordWrap(True)
        tip.setProperty("role", "hint")
        h_layout.addWidget(tip)
        layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_online_tab(), "线上回退（历史版本）")
        self.tabs.addTab(self._build_offline_tab(), "线下回退（本地备份 / 离线包）")
        layout.addWidget(self.tabs, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(118)
        self.log_view.setPlaceholderText("回退日志与进度将显示在这里…")
        layout.addWidget(self.log_view)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.status_lbl = QLabel("准备就绪。")
        self.status_lbl.setObjectName("statusLabel")
        self.status_lbl.setProperty("tone", "muted")
        self.status_lbl.setWordWrap(True)
        bottom.addWidget(self.status_lbl, 1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

        self._busy_widgets = [
            self.online_refresh_btn,
            self.online_install_btn,
            self.open_release_btn,
            self.backup_refresh_btn,
            self.backup_restore_btn,
            self.backup_browse_btn,
            self.rel_list,
            self.backup_list,
        ]

    def _build_online_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel("GitHub Releases 中早于当前版本的历史版本：")
        label.setProperty("role", "muted")
        row.addWidget(label, 1)
        self.online_refresh_btn = QPushButton("刷新列表")
        self.online_refresh_btn.setProperty("size", "small")
        self.online_refresh_btn.clicked.connect(self._refresh_releases)
        row.addWidget(self.online_refresh_btn)
        layout.addLayout(row)

        self.rel_list = QListWidget()
        self.rel_list.currentItemChanged.connect(self._on_release_selected)
        self.rel_list.itemDoubleClicked.connect(lambda _item: self._start_online_rollback())
        layout.addWidget(self.rel_list, 1)

        self.release_notes = QPlainTextEdit()
        self.release_notes.setReadOnly(True)
        self.release_notes.setMaximumHeight(96)
        self.release_notes.setPlaceholderText("选择历史版本可查看发布说明…")
        layout.addWidget(self.release_notes)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.open_release_btn = QPushButton("查看发布页面")
        self.open_release_btn.setEnabled(False)
        self.open_release_btn.clicked.connect(self._open_release_page)
        actions.addWidget(self.open_release_btn)
        actions.addStretch()
        self.online_install_btn = QPushButton("下载并回退到此版本")
        self.online_install_btn.setProperty("variant", "orange")
        self.online_install_btn.setEnabled(False)
        self.online_install_btn.clicked.connect(self._start_online_rollback)
        actions.addWidget(self.online_install_btn)
        layout.addLayout(actions)
        return page

    def _build_offline_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel("本地备份快照（backups/ · 含更新前备份与回退前备份）：")
        label.setProperty("role", "muted")
        row.addWidget(label, 1)
        self.backup_refresh_btn = QPushButton("刷新")
        self.backup_refresh_btn.setProperty("size", "small")
        self.backup_refresh_btn.clicked.connect(self._refresh_backups)
        row.addWidget(self.backup_refresh_btn)
        open_bkp_btn = QPushButton("打开 backups 目录")
        open_bkp_btn.setProperty("size", "small")
        open_bkp_btn.clicked.connect(lambda: self._open_dir(BACKUPS_DIR))
        row.addWidget(open_bkp_btn)
        layout.addLayout(row)

        self.backup_list = QListWidget()
        self.backup_list.currentItemChanged.connect(self._on_backup_selected)
        self.backup_list.itemDoubleClicked.connect(lambda _item: self._restore_selected_backup())
        layout.addWidget(self.backup_list, 1)

        self.backup_detail_lbl = QLabel("选择一个备份快照以查看详情。")
        self.backup_detail_lbl.setWordWrap(True)
        self.backup_detail_lbl.setProperty("role", "hint")
        layout.addWidget(self.backup_detail_lbl)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.backup_browse_btn = QPushButton("选择离线旧版本 .zip 包…")
        self.backup_browse_btn.clicked.connect(self._browse_rollback_zip)
        actions.addWidget(self.backup_browse_btn)
        actions.addStretch()
        self.backup_restore_btn = QPushButton("恢复到所选备份")
        self.backup_restore_btn.setProperty("variant", "orange")
        self.backup_restore_btn.setEnabled(False)
        self.backup_restore_btn.clicked.connect(self._restore_selected_backup)
        actions.addWidget(self.backup_restore_btn)
        layout.addLayout(actions)

        hint = QLabel(
            "离线旧版本 .zip 包可以是旧版发行包或历史更新包；安装前同样会自动备份当前版本。"
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        layout.addWidget(hint)
        return page

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _open_dir(path: Path):
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _append_log(self, msg: str):
        self.log_view.appendPlainText(msg)

    def _set_status(self, text: str, tone: str = "muted"):
        self.status_lbl.setText(text)
        theme.set_prop(self.status_lbl, "tone", tone)

    def _set_busy(self, busy: bool):
        self._busy = bool(busy)
        for widget in self._busy_widgets:
            widget.setEnabled(not busy)
        if not busy:
            self._update_action_buttons()
        self.progress_bar.setVisible(busy and self._worker is not None and self._is_downloading)

    def _update_action_buttons(self):
        if self._busy:
            return
        release = self._selected_release()
        self.online_install_btn.setEnabled(bool(release and release.get("download_url")))
        self.open_release_btn.setEnabled(bool(release and release.get("html_url")))
        backup_entry = self._selected_backup()
        self.backup_restore_btn.setEnabled(bool(backup_entry))

    # ------------------------------------------------------------- releases
    def _refresh_releases(self):
        if self._list_worker is not None and self._list_worker.isRunning():
            return
        if not UPDATE_GITHUB_REPO or "/" not in UPDATE_GITHUB_REPO:
            self._set_status("未配置更新仓库，无法查询线上历史版本。", "danger")
            return
        self.rel_list.clear()
        self.release_notes.clear()
        self.online_install_btn.setEnabled(False)
        self.open_release_btn.setEnabled(False)
        self._set_status("正在获取 GitHub 历史版本列表…", "info")
        proxy = self.config.get("proxy", "") if self.config else ""
        worker = _ListReleasesThread(UPDATE_GITHUB_REPO, APP_VERSION, proxy=proxy)
        self._list_worker = worker
        _retain_worker(worker)
        worker.finished_ok.connect(self._on_releases_loaded)
        worker.failed.connect(self._on_releases_failed)
        worker.finished.connect(self._on_worker_thread_finished)
        worker.start()

    def _on_releases_loaded(self, releases: list):
        self._releases = list(releases or [])
        self.rel_list.clear()
        for rel in self._releases:
            ver = rel.get("version") or rel.get("tag_name", "")
            flags = []
            if rel.get("prerelease"):
                flags.append("预发布")
            if not rel.get("has_asset"):
                flags.append("源码包")
            flag_txt = f"  [{' / '.join(flags)}]" if flags else ""
            date_txt = rel.get("published_at") or ""
            name = rel.get("release_name") or ""
            text = f"v{ver}  ·  {name}"
            if date_txt:
                text += f"  ·  {date_txt}"
            text += flag_txt
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, rel)
            self.rel_list.addItem(item)
        if self._releases:
            self.rel_list.setCurrentRow(0)
            self._set_status(
                f"共找到 {len(self._releases)} 个可回退的历史版本（当前 v{APP_VERSION}）。", "muted"
            )
        else:
            item = QListWidgetItem("（没有找到早于当前版本的历史 Release）")
            item.setFlags(Qt.NoItemFlags)
            self.rel_list.addItem(item)
            self._set_status(
                "没有可回退的线上历史版本：当前版本可能是已发布的最早版本。", "muted"
            )

    def _on_releases_failed(self, err: str):
        self.rel_list.clear()
        item = QListWidgetItem("（获取历史版本失败，请检查网络或代理设置后重试）")
        item.setFlags(Qt.NoItemFlags)
        self.rel_list.addItem(item)
        self._set_status(f"获取历史版本失败：{err}", "danger")
        self._update_action_buttons()

    def _on_release_selected(self, current, _previous=None):
        release = current.data(Qt.UserRole) if current is not None else None
        if isinstance(release, dict):
            self.release_notes.setPlainText(release.get("notes") or "（该版本暂无发布说明）")
        else:
            self.release_notes.clear()
        self._update_action_buttons()

    def _selected_release(self) -> Optional[dict]:
        item = self.rel_list.currentItem()
        if item is None:
            return None
        data = item.data(Qt.UserRole)
        return data if isinstance(data, dict) else None

    def _open_release_page(self):
        release = self._selected_release()
        if release and release.get("html_url"):
            webbrowser.open(release["html_url"])

    def _start_online_rollback(self):
        if self._busy:
            return
        release = self._selected_release()
        if not release or not release.get("download_url"):
            return
        ver = release.get("version") or release.get("tag_name", "")
        if not ask(
            self,
            "确认线上回退",
            f"即将下载 v{ver}（当前 v{APP_VERSION}）并用旧版本程序文件覆盖当前程序。\n\n"
            "• 回退前会自动备份当前版本（可在「线下回退」中再次恢复）\n"
            "• 登录凭证、已下载图片与标签数据库不会被修改\n\n"
            "确定继续吗？",
            ok_text="下载并回退",
        ):
            return
        self._begin_job()
        proxy = self.config.get("proxy", "") if self.config else ""
        self._is_downloading = True
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(0)
        worker = _ApplyRollbackZipThread(
            download_url=release["download_url"],
            asset_name=release.get("asset_name") or f"rollback_v{ver}.zip",
            proxy=proxy,
        )
        self._start_worker(worker)

    # -------------------------------------------------------------- backups
    def _refresh_backups(self):
        self.backup_list.blockSignals(True)
        self.backup_list.clear()
        self._backups = []
        try:
            self._backups = list_backups()
        except Exception as e:
            self._backups = []
            self._append_log(f"读取备份列表失败：{e}")
        for entry in self._backups:
            kind = entry.get("kind")
            if kind == "pre_rollback":
                tag = "回退前备份"
            elif kind == "legacy":
                tag = "旧版备份"
            else:
                tag = "更新前备份"
            frm = entry.get("from_version") or ""
            to = entry.get("to_version") or ""
            ver_txt = ""
            if frm or to:
                ver_txt = f"  [v{frm or '?'} → v{to or '?'}]"
            counts = f"{entry.get('updated_count', 0)} 个还原文件"
            if entry.get("created_count"):
                counts += f" + {entry.get('created_count', 0)} 个新增文件"
            created_at = (entry.get("created_at") or "").replace("T", " ")[:19]
            text = f"{entry.get('name', '')}{ver_txt}  ·  {tag}  ·  {counts}  ·  {created_at}"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, entry.get("path", ""))
            self.backup_list.addItem(item)
        self.backup_list.blockSignals(False)

        if self._backups:
            self.backup_list.setCurrentRow(0)
            self._on_backup_selected(self.backup_list.currentItem(), None)
        else:
            item = QListWidgetItem("（暂无本地备份快照；更新或回退后会自动生成）")
            item.setFlags(Qt.NoItemFlags)
            self.backup_list.addItem(item)
            self.backup_detail_lbl.setText("暂无本地备份快照。")
        self._update_action_buttons()

    def _on_backup_selected(self, current, _previous=None):
        entry = self._entry_for_item(current)
        if entry is None:
            self.backup_detail_lbl.setText("选择一个备份快照以查看详情。")
        else:
            kind = entry.get("kind")
            kind_txt = {"pre_rollback": "回退前自动备份", "legacy": "旧版本备份（无清单）"}.get(
                kind, "更新前自动备份"
            )
            lines = [
                f"类型：{kind_txt}",
                f"记录版本：v{entry.get('from_version') or '?'} → v{entry.get('to_version') or '?'}",
                f"将还原 {entry.get('updated_count', 0)} 个文件，移除 {entry.get('created_count', 0)} 个新增文件",
            ]
            if entry.get("source_zip"):
                lines.append(f"来源安装包：{entry['source_zip']}")
            if entry.get("created_at"):
                lines.append(f"创建时间：{entry.get('created_at', '').replace('T', ' ')[:19]}")
            self.backup_detail_lbl.setText("\n".join(lines))
        self._update_action_buttons()

    def _entry_for_item(self, item) -> Optional[dict]:
        if item is None:
            return None
        path = item.data(Qt.UserRole)
        if not path:
            return None
        for entry in self._backups:
            if entry.get("path") == path:
                return entry
        return None

    def _selected_backup(self) -> Optional[dict]:
        return self._entry_for_item(self.backup_list.currentItem())

    def _restore_selected_backup(self):
        if self._busy:
            return
        entry = self._selected_backup()
        if entry is None:
            return
        frm = entry.get("from_version") or "?"
        to = entry.get("to_version") or "?"
        if not ask(
            self,
            "确认恢复备份",
            f"即将使用备份「{entry.get('name')}」回退程序文件：\n"
            f"记录版本：v{frm} → v{to}\n"
            f"还原 {entry.get('updated_count', 0)} 个文件，移除 {entry.get('created_count', 0)} 个新增文件。\n\n"
            "回退前当前版本会自动备份，可再次回退恢复。确定继续吗？",
            ok_text="开始回退",
        ):
            return
        self._begin_job()
        self._is_downloading = False
        worker = _RollbackBackupThread(Path(entry["path"]))
        self._start_worker(worker)

    # ----------------------------------------------------------- offline zip
    def _browse_rollback_zip(self):
        if self._busy:
            return
        start_dir = UPDATES_DIR if UPDATES_DIR.exists() else Path.home()
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择旧版本 / 离线回退包 (.zip)", str(start_dir), "Zip 压缩包 (*.zip)"
        )
        if not file_path:
            return
        zip_path = Path(file_path)
        try:
            info_data = inspect_update_zip(zip_path)
        except Exception as e:
            error(self, "无效的回退包", f"无法读取该 zip 包：{e}")
            return
        ver = f"v{info_data['new_version']}" if info_data.get("new_version") else "未知版本"
        msg = (
            f"确认使用离线包回退：{zip_path.name}（包内版本：{ver}）？\n\n"
            f"• 将覆盖 {info_data['file_count']} 个程序文件（跳过 {info_data['skipped_count']} 个受保护文件）\n"
            "• 回退前会自动备份当前版本，可再次回退恢复\n"
            "• 登录凭证、已下载图片与标签数据库不会被修改"
        )
        if not ask(self, "确认离线回退", msg, ok_text="开始回退"):
            return
        self._begin_job()
        self._is_downloading = False
        worker = _ApplyRollbackZipThread(zip_path=zip_path)
        self._start_worker(worker)

    # ---------------------------------------------------------------- worker
    def _begin_job(self):
        self._set_busy(True)
        self._is_downloading = False
        self.progress_bar.setVisible(False)
        self.progress_bar.setMaximum(0)
        self.log_view.clear()
        self._append_log("开始执行回退…")
        self._set_status("回退任务正在执行，请稍候…", "info")

    def _start_worker(self, worker):
        self._worker = worker
        _retain_worker(worker)
        worker.log_msg.connect(self._append_log)
        if hasattr(worker, "dl_progress"):
            worker.dl_progress.connect(self._on_dl_progress)
        worker.finished_ok.connect(self._on_job_finished)
        worker.failed.connect(self._on_job_failed)
        worker.finished.connect(self._on_worker_thread_finished)
        worker.start()

    def _on_worker_thread_finished(self):
        worker = self.sender()
        if self._worker is worker:
            self._worker = None
        if self._list_worker is worker:
            self._list_worker = None
        if isinstance(worker, QThread):
            _LIVE_WORKERS.discard(worker)
            worker.deleteLater()

    def _on_dl_progress(self, done: int, total: int):
        if total > 0:
            self.progress_bar.setMaximum(total)
            self.progress_bar.setValue(min(done, total))
        else:
            self.progress_bar.setMaximum(0)
            self.progress_bar.setValue(0)

    def _on_job_finished(self, summary: dict):
        self._worker = None
        self.progress_bar.setVisible(False)
        self._set_busy(False)
        self._refresh_backups()
        to_ver = summary.get("to_version") or ""
        if "restored_count" in summary:
            detail = (
                f"已从备份还原 {summary.get('restored_count', 0)} 个文件，"
                f"移除 {summary.get('deleted_count', 0)} 个新增文件。"
            )
        else:
            detail = f"已覆盖安装 {summary.get('updated_count', 0)} 个文件。"
            if summary.get("created_count"):
                detail += f"（新增 {summary.get('created_count', 0)} 个文件）"
        self._append_log(f"=== 回退完成：{detail} ===")
        self._append_log(f"当前版本：{('v' + to_ver) if to_ver else '未知'}")
        if summary.get("pre_rollback_backup"):
            self._append_log(f"回退前版本已备份：{summary['pre_rollback_backup']}")
        for msg in (summary.get("errors") or [])[:8]:
            self._append_log(f"提示：{msg}")
        self._set_status("回退完成，可重启软件应用旧版本。", "success")

        if ask(
            self,
            "回退完成",
            f"{detail}\n当前版本：{('v' + to_ver) if to_ver else '未知'}\n\n"
            "是否立即重启软件以应用回退后的版本？",
            ok_text="立即重启",
            cancel_text="稍后",
        ):
            restart_app(before_exit=self._on_before_restart)

    def _on_job_failed(self, err: str):
        self._worker = None
        self.progress_bar.setVisible(False)
        self._set_busy(False)
        self._append_log(f"回退失败：{err}")
        self._set_status("回退失败，当前程序文件未被完整修改。", "danger")
        self._refresh_backups()
        error(self, "回退失败", err)

    # ---------------------------------------------------------------- events
    def reject(self):
        if self._busy:
            info(self, "回退进行中", "回退任务正在执行，请等待完成后再关闭此窗口。")
            return
        super().reject()
