from pathlib import Path

from PIL import Image
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from ui import theme
from ui.background import BackgroundRenderer, background_path, store_background
from ui.dialogs import warn
from ui.glass import GlassDialog
from ui.liquid_glass import paint_liquid_glass


APPEARANCE_DEFAULTS = {
    "background_color": "#24252a",
    "background_image": "",
    "background_glass": True,
    "background_blur_radius": 24,
    "background_image_opacity": 75,
}


def appearance_options(config):
    return {key: config.get(key, default) for key, default in APPEARANCE_DEFAULTS.items()}


class BackgroundPreview(QWidget):
    def __init__(self, renderer, parent=None):
        super().__init__(parent)
        self.renderer = renderer
        self.glass = True
        self.setMinimumHeight(150)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        # Render the background to an offscreen buffer so the glass samples can
        # be painted with a genuine refracted/frosted backdrop.
        image = QImage(self.size(), QImage.Format_RGB32)
        image.fill(QColor("#000000"))
        bg_painter = QPainter(image)
        self.renderer.paint(bg_painter, QRectF(0, 0, self.width(), self.height()))
        bg_painter.end()
        backdrop = QPixmap.fromImage(image)
        painter.drawPixmap(self.rect(), backdrop)
        panel = QRectF(14, 14, min(150, self.width() / 3), self.height() - 28)
        paint_liquid_glass(
            painter, panel, 18, backdrop=backdrop.copy(panel.toRect()),
            tone="sidebar", glass=bool(self.glass),
        )
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(panel, Qt.AlignCenter, "侧栏")
        # A small floating "card" and pill to preview the material hierarchy.
        card = QRectF(panel.right() + 16, 26, min(170, self.width() - panel.width() - 60), 62)
        paint_liquid_glass(
            painter, card, 16, backdrop=backdrop.copy(card.toRect()),
            tone="card", glass=bool(self.glass),
        )
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(card.adjusted(14, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, "作品卡片")
        pill = QRectF(card.left(), card.bottom() + 14, 112, 34)
        paint_liquid_glass(
            painter, pill, 17, backdrop=backdrop.copy(pill.toRect()),
            tone="toolbar", glass=bool(self.glass),
        )
        painter.setPen(QColor(theme.TEXT_SECONDARY))
        painter.drawText(pill, Qt.AlignCenter, "液态玻璃")


class AppearanceDialog(GlassDialog):
    def __init__(self, config, preview_callback=None, parent=None):
        super().__init__(parent, title="外观与背景", resizable=False)
        self.config = config
        self.preview_callback = preview_callback
        self.original = appearance_options(config)
        self.options = dict(self.original)
        self.renderer = preview_callback(self.original) if preview_callback else None
        if self.renderer is None:
            self.renderer = BackgroundRenderer()
        self.renderer.configure(self.options)
        self.setMinimumWidth(560)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._preview)
        self._build_ui()

    def _build_ui(self):
        layout = self.body_layout
        layout.setContentsMargins(24, 6, 24, 22)
        layout.setSpacing(14)
        self.preview = BackgroundPreview(self.renderer)
        self.preview.glass = bool(self.options["background_glass"])
        layout.addWidget(self.preview)
        form = QFormLayout()
        form.setSpacing(12)

        self.color_button = QPushButton()
        self.color_button.setToolTip("为保持文字清晰，过亮的背景会自动适当压暗。")
        self.color_button.clicked.connect(self._choose_color)
        self._update_color_button()
        form.addRow("背景颜色", self.color_button)

        image_row = QHBoxLayout()
        self.image_label = QLabel()
        self.image_label.setWordWrap(True)
        self._update_image_label()
        choose = QPushButton("选择图片…")
        choose.clicked.connect(self._choose_image)
        clear = QPushButton("移除")
        clear.clicked.connect(self._clear_image)
        image_row.addWidget(self.image_label, 1)
        image_row.addWidget(choose)
        image_row.addWidget(clear)
        form.addRow("背景图片", image_row)

        self.glass = QCheckBox("启用全局毛玻璃")
        self.glass.setChecked(bool(self.options["background_glass"]))
        self.glass.toggled.connect(self._glass_changed)
        form.addRow("材质", self.glass)
        self.blur = self._slider(0, 60, int(self.options["background_blur_radius"]))
        self.blur_value = QLabel(str(self.blur.value()))
        self.blur.valueChanged.connect(self._blur_changed)
        form.addRow("模糊强度", self._slider_row(self.blur, self.blur_value))
        self.blur.setEnabled(self.glass.isChecked())

        self.opacity = self._slider(0, 100, int(self.options["background_image_opacity"]))
        self.opacity_value = QLabel(f"{self.opacity.value()}%")
        self.opacity.valueChanged.connect(self._opacity_changed)
        form.addRow("图片不透明度", self._slider_row(self.opacity, self.opacity_value))
        layout.addLayout(form)

        buttons = QHBoxLayout()
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self._reset)
        buttons.addWidget(reset)
        buttons.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存外观")
        save.setObjectName("primaryBtn")
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _slider(self, minimum, maximum, value):
        slider = QSlider(Qt.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(value)
        return slider

    def _slider_row(self, slider, value):
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(value)
        return row

    def _update_color_button(self):
        self.color_button.setText(f"选择颜色  {self.options['background_color']}")

    def _update_image_label(self):
        path = background_path(self.options["background_image"])
        self.image_label.setText(path.name if path else "未选择图片")
        self.image_label.setToolTip(str(path) if path else "")

    def _choose_color(self):
        color = QColorDialog.getColor(QColor(self.options["background_color"]), self, "选择背景颜色")
        if color.isValid():
            self.options["background_color"] = color.name()
            self._update_color_button()
            self._preview()

    def _choose_image(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "选择背景图片", "", "图片 (*.jpg *.jpeg *.png *.webp *.bmp)"
        )
        if not filename:
            return
        try:
            with Image.open(filename) as image:
                if image.format not in ("JPEG", "PNG", "WEBP", "BMP"):
                    raise ValueError("请选择 JPEG、PNG、WebP 或 BMP 图片。")
                image.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            warn(self, "无法使用图片", str(error))
            return
        self.options["background_image"] = str(Path(filename).resolve())
        self._update_image_label()
        self._preview()

    def _clear_image(self):
        self.options["background_image"] = ""
        self._update_image_label()
        self._preview()

    def _glass_changed(self, checked):
        self.options["background_glass"] = checked
        self.blur.setEnabled(checked)
        self._preview()

    def _blur_changed(self, value):
        self.options["background_blur_radius"] = value
        self.blur_value.setText(str(value))
        self.timer.start()

    def _opacity_changed(self, value):
        self.options["background_image_opacity"] = value
        self.opacity_value.setText(f"{value}%")
        self.timer.start()

    def _preview(self):
        self.timer.stop()
        if self.preview_callback:
            renderer = self.preview_callback(dict(self.options))
            if renderer is not None:
                self.renderer = renderer
        self.renderer.configure(self.options)
        self.preview.renderer = self.renderer
        self.preview.glass = bool(self.options["background_glass"])
        self.preview.update()

    def _reset(self):
        self.options = dict(APPEARANCE_DEFAULTS)
        for widget in (self.glass, self.blur, self.opacity):
            widget.blockSignals(True)
        self.glass.setChecked(True)
        self.blur.setValue(self.options["background_blur_radius"])
        self.opacity.setValue(self.options["background_image_opacity"])
        for widget in (self.glass, self.blur, self.opacity):
            widget.blockSignals(False)
        self.blur.setEnabled(True)
        self.blur_value.setText(str(self.blur.value()))
        self.opacity_value.setText(f"{self.opacity.value()}%")
        self._update_color_button()
        self._update_image_label()
        self._preview()

    def accept(self):
        self.timer.stop()
        try:
            saved = dict(self.options)
            saved["background_image"] = store_background(saved["background_image"])
            for key, value in saved.items():
                self.config.set(key, value, auto_save=False)
            self.config.save()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            for key, value in self.original.items():
                self.config.set(key, value, auto_save=False)
            warn(self, "保存失败", str(error))
            return
        if self.preview_callback:
            self.preview_callback(saved)
        super().accept()

    def reject(self):
        self.timer.stop()
        if self.preview_callback:
            self.preview_callback(self.original)
        super().reject()
