"""Frameless desktop window controls and edge resizing."""
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMainWindow, QToolButton, QWidget

from .music_icons import music_icon


class WindowTitleBar(QWidget):
    def __init__(self, window, version):
        super().__init__(window)
        self.owner = window
        self._press_global = None
        self._press_pos = None
        self.setObjectName("windowTitleBar")
        self.setFixedHeight(40)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 4, 8, 2)
        row.setSpacing(8)
        label = QLabel("画廊助手")
        label.setObjectName("windowCaption")
        label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(label)
        version_label = QLabel(f"v{version}")
        version_label.setObjectName("windowVersion")
        version_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(version_label)
        row.addStretch()
        self.min_button = self._button("minimize", "最小化", window.showMinimized)
        self.max_button = self._button("maximize", "最大化", self.toggle_maximized)
        self.close_button = self._button("close", "关闭", window.close)
        self.close_button.setObjectName("windowClose")
        for button in (self.min_button, self.max_button, self.close_button):
            row.addWidget(button)

    def _button(self, icon, tooltip, callback):
        button = QToolButton(self)
        button.setObjectName("windowControl")
        button.setIcon(music_icon(icon, "#d8dae4"))
        button.setFixedSize(34, 28)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: callback())
        return button

    def toggle_maximized(self):
        if self.owner.isMaximized():
            self.owner.showNormal()
        else:
            self.owner.showMaximized()

    def sync_state(self):
        maximized = self.owner.isMaximized()
        self.max_button.setIcon(music_icon("restore" if maximized else "maximize", "#d8dae4"))
        self.max_button.setToolTip("还原" if maximized else "最大化")
        self.max_button.setAccessibleName(self.max_button.toolTip())

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = None
            self.toggle_maximized()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_pos = self.owner.pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_global is None or not (event.buttons() & Qt.LeftButton):
            return
        delta = event.globalPosition().toPoint() - self._press_global
        if delta.manhattanLength() < QApplication.styleHints().startDragDistance():
            return
        handle = self.owner.windowHandle()
        if handle and handle.startSystemMove():
            self._press_global = None
            return
        if self.owner.isMaximized():
            ratio = (self._press_global.x() - self.owner.frameGeometry().left()) / max(1, self.owner.width())
            self.owner.showNormal()
            self._press_pos = self._press_global - QPoint(int(self.owner.width() * ratio), 18)
        self.owner.move(self._press_pos + delta)

    def mouseReleaseEvent(self, event):
        self._press_global = None
        super().mouseReleaseEvent(event)


class FramelessMainWindow(QMainWindow):
    """Use native system move/resize when available, with a Qt fallback."""
    resize_margin = 5

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setMouseTracking(True)
        self._resize_drag = None
        QApplication.instance().installEventFilter(self)

    def _edges_at(self, point):
        edges = Qt.Edge(0)
        if self.isMaximized() or self.isFullScreen():
            return edges
        m = self.resize_margin
        if point.x() < m:
            edges |= Qt.LeftEdge
        elif point.x() >= self.width() - m:
            edges |= Qt.RightEdge
        if point.y() < m:
            edges |= Qt.TopEdge
        elif point.y() >= self.height() - m:
            edges |= Qt.BottomEdge
        return edges

    def _edge_cursor(self, edges):
        if (edges & Qt.LeftEdge and edges & Qt.TopEdge) or (edges & Qt.RightEdge and edges & Qt.BottomEdge):
            return Qt.SizeFDiagCursor
        if (edges & Qt.RightEdge and edges & Qt.TopEdge) or (edges & Qt.LeftEdge and edges & Qt.BottomEdge):
            return Qt.SizeBDiagCursor
        if edges & (Qt.LeftEdge | Qt.RightEdge):
            return Qt.SizeHorCursor
        return Qt.SizeVerCursor

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.MouseButtonRelease and self._resize_drag:
            self._resize_drag = None
            return True
        if kind not in (QEvent.MouseMove, QEvent.MouseButtonPress):
            return super().eventFilter(watched, event)
        if not isinstance(watched, QWidget) or watched.window() is not self:
            return super().eventFilter(watched, event)
        global_pos = event.globalPosition().toPoint()
        if self._resize_drag and kind == QEvent.MouseMove:
            edges, start, rect = self._resize_drag
            delta = global_pos - start
            result = QRect(rect)
            if edges & Qt.LeftEdge:
                result.setLeft(min(rect.right() - self.minimumWidth() + 1, rect.left() + delta.x()))
            if edges & Qt.RightEdge:
                result.setRight(max(rect.left() + self.minimumWidth() - 1, rect.right() + delta.x()))
            if edges & Qt.TopEdge:
                result.setTop(min(rect.bottom() - self.minimumHeight() + 1, rect.top() + delta.y()))
            if edges & Qt.BottomEdge:
                result.setBottom(max(rect.top() + self.minimumHeight() - 1, rect.bottom() + delta.y()))
            self.setGeometry(result)
            return True
        edges = self._edges_at(self.mapFromGlobal(global_pos))
        if kind == QEvent.MouseMove:
            if edges:
                self.setCursor(self._edge_cursor(edges))
            else:
                self.unsetCursor()
        elif event.button() == Qt.LeftButton and edges:
            handle = self.windowHandle()
            if not handle or not handle.startSystemResize(edges):
                self._resize_drag = (edges, global_pos, self.geometry())
            return True
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, "title_bar"):
            self.title_bar.sync_state()
