"""انتخاب ناحیه با کشیدن کادر روی صفحه (برای جای دکمه‌های x2 و /2)."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme


def span(origin, current) -> QRect:
    """مستطیل بین دو نقطه در هر جهت کشیدن، دقیقاً به اندازهٔ کشیده‌شده."""
    left, right = sorted((origin.x(), current.x()))
    top, bottom = sorted((origin.y(), current.y()))
    return QRect(left, top, right - left, bottom - top)


def virtual_geometry() -> QRect:
    """مستطیل پوشانندهٔ همهٔ نمایشگرها."""
    rect = QRect()
    for screen in QGuiApplication.screens():
        rect = rect.united(screen.geometry())
    if rect.isNull():
        rect = QRect(0, 0, 1920, 1080)
    return rect


class RegionPicker(QWidget):
    picked = Signal(QRect)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(Qt.CrossCursor)
        self.setWindowTitle("انتخاب ناحیه")
        self.setGeometry(virtual_geometry())
        self._virtual_origin = self.geometry().topLeft()
        self._origin = None
        self._rect = QRect()

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._rect = QRect(self._origin, self._origin)
            self.update()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._origin is not None:
            self._rect = span(self._origin, event.position().toPoint())
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._origin is None:
            return
        self._origin = None
        rect = QRect(self._rect)
        self.close()
        if rect.width() >= 4 and rect.height() >= 4:
            self.picked.emit(rect.translated(self._virtual_origin))

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 110))
        painter.setPen(QColor(theme.WHITE))
        painter.drawText(
            self.rect().adjusted(0, 16, 0, 0),
            Qt.AlignHCenter | Qt.AlignTop,
            "کادر دور دکمه‌های x2 و /2 بکشید — Esc برای لغو",
        )
        if not self._rect.isNull():
            painter.setPen(QPen(QColor(theme.ACCENT_SOFT), 2.0))
            painter.setBrush(QColor(47, 125, 246, 70))
            painter.drawRect(self._rect.adjusted(0, 0, -1, -1))
        painter.end()
