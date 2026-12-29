from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressDialog,
    QPushButton,
    QSpinBox,
)

import config as _cfg
from cache_utils import cleanup_cache, format_size, get_cache_stats
from migrate_utils import is_subpath, migrate_directory
from ui.appearance_dialog import AppearanceDialog
from ui.dialogs import ask, error, info, success, warn
from ui.glass import GlassDialog


class SettingsDialog(GlassDialog):
    def __init__(self, config, registry, db=None, parent=None, appearance_preview=None, busy_check=None):
        super().__init__(parent, title="设置", resizable=False)
        self.config = config
        self.registry = registry
        self.db = db
        self.appearance_preview = appearance_preview
        self._busy_check = busy_check
        self.setMinimumWidth(640)
        self._build_ui()

    def _is_busy(self) -> bool:
        if self._busy_check is None:
            return False
        try:
            return bool(self._busy_check())
        except Exception:
            return False

    def _warn_if_busy(self) -> bool:
        if not self._is_busy():
            return False
        warn(
            self,
            "有任务正在运行",
            "当前有下载、同步、标签更新或预览任务正在运行，请先等待任务完成或停止任务后再迁移目录。",
        )
        return True

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(24, 6, 24, 22)
        layout.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(10)
        form.setHorizontalSpacing(14)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        appearance = QPushButton("外观与背景…")
        appearance.clicked.connect(self._open_appearance)
        form.addRow("界面外观：", appearance)

        # Download directory + Migrate
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(self.config.get("download_dir", ""))
        browse_btn = QPushButton("浏览…")
        browse_btn.clicked.connect(self._browse_dir)
        migrate_dl_btn = QPushButton("迁移下载目录…")
        migrate_dl_btn.setToolTip("将现有已下载的原图全部移动到新目录，并自动更新数据库路径记录")
        migrate_dl_btn.clicked.connect(self._migrate_download_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        dir_row.addWidget(migrate_dl_btn)
        form.addRow("下载目录：", dir_row)

        # Cache directory + Migrate
        cache_dir_row = QHBoxLayout()
        self.cache_dir_edit = QLineEdit(self.config.get("cache_dir", _cfg.DEFAULT_CACHE_DIR))
        cache_browse_btn = QPushButton("浏览…")
        cache_browse_btn.clicked.connect(self._browse_cache_dir)
        migrate_cache_btn = QPushButton("迁移缓存…")
        migrate_cache_btn.setToolTip("将缩略图、头像和在线预览缓存全部移动到新目录")
        migrate_cache_btn.clicked.connect(self._migrate_cache_dir)
        cache_dir_row.addWidget(self.cache_dir_edit, 1)
        cache_dir_row.addWidget(cache_browse_btn)
        cache_dir_row.addWidget(migrate_cache_btn)
        form.addRow("缓存目录：", cache_dir_row)

        self.proxy_edit = QLineEdit(self.config.get("proxy", ""))
        self.proxy_edit.setPlaceholderText("例如 http://127.0.0.1:10808")
        form.addRow("网络代理：", self.proxy_edit)

        self.priv_cb = QCheckBox("包含私密关注的画师")
        self.priv_cb.setChecked(bool(self.config.get("include_private_following", True)))
        form.addRow("", self.priv_cb)

        self.show_r18_cb = QCheckBox("预览显示 R-18 作品（仅影响本地与线上预览，不影响下载）")
        self.show_r18_cb.setChecked(bool(self.config.get("show_r18", True)))
        form.addRow("", self.show_r18_cb)

        self.r18_cb = QCheckBox("自动下载时包含 R-18 作品")
        self.r18_cb.setChecked(bool(self.config.get("include_r18", True)))
        form.addRow("", self.r18_cb)

        self.skip_cb = QCheckBox("跳过本地已下载的图片（增量更新）")
        self.skip_cb.setChecked(bool(self.config.get("skip_existing", True)))
        form.addRow("", self.skip_cb)

        self.auto_skip_dupes_cb = QCheckBox(
            "下载时自动跳过精确重复（同作品 ID / 已删除记录 / 字节完全一致）"
        )
        self.auto_skip_dupes_cb.setChecked(
            bool(self.config.get("auto_skip_exact_duplicates", True))
        )
        self.auto_skip_dupes_cb.setToolTip(
            "感知哈希相似永远不会自动跳过，只会在跨站点查重页提示不同站点的相似图片。"
        )
        form.addRow("", self.auto_skip_dupes_cb)

        self.sidecar_cb = QCheckBox("同时保存同名 .json 标签元数据文件")
        self.sidecar_cb.setChecked(bool(self.config.get("write_sidecar_json", True)))
        form.addRow("", self.sidecar_cb)

        self.max_pages_spin = QSpinBox()
        self.max_pages_spin.setRange(0, 500)
        self.max_pages_spin.setValue(int(self.config.get("max_pages_per_artist", 0)))
        self.max_pages_spin.setSpecialValueText("不限制（下载全部）")
        form.addRow("每画师最大翻页数：", self.max_pages_spin)

        self.req_delay_spin = QDoubleSpinBox()
        self.req_delay_spin.setRange(0.1, 10.0)
        self.req_delay_spin.setSingleStep(0.1)
        self.req_delay_spin.setSuffix(" 秒")
        self.req_delay_spin.setValue(float(self.config.get("request_delay_sec", 0.4)))
        form.addRow("API 请求间隔：", self.req_delay_spin)

        self.dl_delay_spin = QDoubleSpinBox()
        self.dl_delay_spin.setRange(0.0, 10.0)
        self.dl_delay_spin.setSingleStep(0.1)
        self.dl_delay_spin.setSuffix(" 秒")
        self.dl_delay_spin.setValue(float(self.config.get("download_delay_sec", 0.25)))
        form.addRow("图片下载间隔：", self.dl_delay_spin)

        # Thumbnail cache auto-clean + One-click clear
        self.cache_days_spin = QSpinBox()
        self.cache_days_spin.setRange(0, 3650)
        self.cache_days_spin.setValue(int(self.config.get("thumb_cache_days", 30)))
        self.cache_days_spin.setSuffix(" 天")
        self.cache_days_spin.setSpecialValueText("永久保留（不自动删除）")
        form.addRow("缩略图缓存保留：", self.cache_days_spin)

        cache_row = QHBoxLayout()
        self.cache_info_lbl = QLabel("")
        self.cache_info_lbl.setProperty("role", "muted")
        self._refresh_cache_info()
        clear_btn = QPushButton("一键清理缓存")
        clear_btn.clicked.connect(self._clear_cache_now)
        cache_row.addWidget(self.cache_info_lbl, 1)
        cache_row.addWidget(clear_btn)
        form.addRow("当前缓存占用：", cache_row)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _open_appearance(self):
        AppearanceDialog(self.config, self.appearance_preview, self).exec()

    def _refresh_cache_info(self):
        cnt, total_b = get_cache_stats()
        self.cache_info_lbl.setText(f"{cnt} 个缓存文件（{format_size(total_b)}）")

    def _clear_cache_now(self):
        if not ask(
            self,
            "一键清理缓存",
            "确定清理全部缩略图、头像和在线预览缓存吗？\n（不会删除下载目录里已下载的原图和标签库。）",
            ok_text="清理",
        ):
            return
        deleted, freed = cleanup_cache(max_age_days=0)
        self._refresh_cache_info()
        success(
            self, "清理完成", f"已清理 {deleted} 个缓存文件，释放 {format_size(freed)} 空间。"
        )

    def _browse_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择下载保存目录", self.dir_edit.text()
        )
        if folder:
            self.dir_edit.setText(folder)

    def _browse_cache_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, "选择缓存目录", self.cache_dir_edit.text()
        )
        if folder:
            self.cache_dir_edit.setText(folder)

    def _migrate_download_dir(self):
        if self._warn_if_busy():
            return
        old_dir = (self.config.get("download_dir") or "").strip()
        target_dir = QFileDialog.getExistingDirectory(
            self, "选择新的下载目录（将迁移现有全部原图）", old_dir
        )
        if not target_dir:
            return
        old_p = Path(old_dir).resolve() if old_dir else None
        new_p = Path(target_dir).resolve()
        if old_p and old_p == new_p:
            info(self, "提示", "新目录与当前下载目录相同，无需迁移。")
            return
        if old_p and is_subpath(new_p, old_p):
            warn(self, "无法迁移", "目标目录不能是当前下载目录的子文件夹。")
            return

        if not ask(
            self,
            "确认迁移下载目录",
            f"确定将下载目录内的全部文件迁移到：\n{new_p}\n\n并自动更新本地图库中的文件路径吗？",
            ok_text="开始迁移",
        ):
            return

        dlg = QProgressDialog("正在准备迁移下载目录…", "", 0, 100, self)
        dlg.setWindowTitle("迁移下载目录")
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.show()
        QApplication.processEvents()

        def _prog(cur, tot, msg):
            if tot > 0:
                dlg.setValue(int(cur * 100 / tot))
            dlg.setLabelText(msg)
            QApplication.processEvents()

        try:
            moved_files, moved_bytes = migrate_directory(old_p, new_p, progress_cb=_prog) if old_p else (0, 0)
            remapped = 0
            if self.db is not None and old_p:
                remapped = self.db.remap_image_paths(str(old_p), str(new_p))
            self.config.set("download_dir", str(new_p), auto_save=True)
            self.dir_edit.setText(str(new_p))
            dlg.close()
            success(
                self,
                "迁移完成",
                f"已迁移 {moved_files} 个文件（{format_size(moved_bytes)}），"
                f"并自动更新 {remapped} 条数据库记录。",
            )
        except Exception as e:
            dlg.close()
            error(self, "迁移失败", str(e))

    def _migrate_cache_dir(self):
        if self._warn_if_busy():
            return
        old_base = Path(self.config.get("cache_dir") or _cfg.DEFAULT_CACHE_DIR).resolve()
        target_dir = QFileDialog.getExistingDirectory(
            self, "选择新的缓存目录（将迁移全部缩略图与预览缓存）", str(old_base)
        )
        if not target_dir:
            return
        new_base = Path(target_dir).resolve()
        if old_base == new_base:
            info(self, "提示", "新目录与当前缓存目录相同，无需迁移。")
            return

        if not ask(
            self,
            "确认迁移缓存目录",
            f"确定将全部缩略图、头像及在线预览缓存迁移到：\n{new_base}\n吗？",
            ok_text="开始迁移",
        ):
            return

        dlg = QProgressDialog("正在准备迁移缓存…", "", 0, 100, self)
        dlg.setWindowTitle("迁移缓存目录")
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.show()
        QApplication.processEvents()

        subfolders = ("thumb_cache", "online_preview_cache", "local_thumb_cache", "avatar_cache")
        total_moved = 0
        total_bytes = 0
        try:
            for s_idx, sub in enumerate(subfolders, 1):
                src = old_base / sub
                dst = new_base / sub
                dlg.setLabelText(f"正在迁移缓存子目录 ({s_idx}/{len(subfolders)})：{sub}")
                dlg.setValue(int((s_idx - 1) * 100 / len(subfolders)))
                QApplication.processEvents()
                if src.exists():
                    mf, mb = migrate_directory(src, dst)
                    total_moved += mf
                    total_bytes += mb
            _cfg.set_cache_base_dir(str(new_base))
            self.config.set("cache_dir", str(new_base), auto_save=True)
            self.cache_dir_edit.setText(str(new_base))
            self._refresh_cache_info()
            dlg.close()
            success(
                self,
                "缓存迁移完成",
                f"已迁移 {total_moved} 个缓存文件（{format_size(total_bytes)}）。",
            )
        except Exception as e:
            dlg.close()
            error(self, "缓存迁移失败", str(e))

    def _save(self):
        dl_dir = self.dir_edit.text().strip()
        cache_dir = self.cache_dir_edit.text().strip()
        old_dl_dir = (self.config.get("download_dir") or "").strip()
        old_cache_dir = (self.config.get("cache_dir") or _cfg.DEFAULT_CACHE_DIR or "").strip()
        dir_changed = bool(
            (dl_dir and dl_dir != old_dl_dir)
            or (cache_dir and cache_dir != old_cache_dir)
        )
        if dir_changed and self._warn_if_busy():
            return
        if dl_dir:
            Path(dl_dir).mkdir(parents=True, exist_ok=True)
            self.config.set("download_dir", dl_dir, auto_save=False)
        if cache_dir:
            _cfg.set_cache_base_dir(cache_dir)
            self.config.set("cache_dir", cache_dir, auto_save=False)
        proxy = self.proxy_edit.text().strip()
        self.config.set("proxy", proxy, auto_save=False)
        self.registry.set_proxy_all(proxy)
        self.config.set("include_private_following", self.priv_cb.isChecked(), auto_save=False)
        self.config.set("show_r18", self.show_r18_cb.isChecked(), auto_save=False)
        self.config.set("include_r18", self.r18_cb.isChecked(), auto_save=False)
        self.config.set("skip_existing", self.skip_cb.isChecked(), auto_save=False)
        self.config.set(
            "auto_skip_exact_duplicates",
            self.auto_skip_dupes_cb.isChecked(),
            auto_save=False,
        )
        self.config.set("write_sidecar_json", self.sidecar_cb.isChecked(), auto_save=False)
        self.config.set("max_pages_per_artist", self.max_pages_spin.value(), auto_save=False)
        self.config.set("request_delay_sec", self.req_delay_spin.value(), auto_save=False)
        self.config.set("download_delay_sec", self.dl_delay_spin.value(), auto_save=False)
        self.config.set("thumb_cache_days", self.cache_days_spin.value(), auto_save=True)
        self.accept()
