"""دکمهٔ «شیشهٔ مایع»: سطح شیشه‌ای با شکست نور، رینگ سفید و فنر نرم.

طرح از یک کامپوننت Liquid Glass گرفته شده و به Qt ترجمه شده است: پس‌زمینهٔ
محیط (واش + خطوط ظریف) داخل شیشه با آفست همان دکمه تکرار می‌شود، باندهای
تیره/روشن بالا و پایین مثل شیشهٔ واقعی روی آن می‌آید و رینگ سفید لبه‌ها را
می‌بندد. حرکت‌ها با همان فنر میرا (~۱۴٪ سرریز، اوج ۰٫۳۳ ثانیه) اجرا می‌شوند.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy

from . import theme as T

ZETA = 0.53
OMEGA = 11.1
GRID_X = 290.0
GRID_Y = 255.0
# شیشه با این نسبت کوچک رندر و بعد بزرگ می‌شود: نرمیِ شکست نور بدون تاری واقعی.
BLUR = 6
WASH = (
    (0.0, QColor(48, 19, 26)),
    (0.5, QColor(24, 10, 14)),
    (1.0, QColor(9, 3, 6)),
)
LINE = QColor(255, 255, 255, 24)
RIM = QColor(236, 240, 242, 150)
FOCUS = QColor(70, 120, 255, 230)


def spring(t: float) -> float:
    """فنر میرای کامپوننت اصلی؛ ۰ در شروع و ۱ در پایان."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    wd = OMEGA * math.sqrt(1 - ZETA * ZETA)
    k = ZETA / math.sqrt(1 - ZETA * ZETA)
    return 1 - math.exp(-ZETA * OMEGA * t) * (math.cos(wd * t) + k * math.sin(wd * t))


def _paint_backdrop(painter: QPainter, rect: QRectF, offset: QPointF) -> None:
    """واش و خطوط پس‌زمینه، جابه‌جاشده به اندازهٔ offset (همان ترفند CSS)."""
    area = rect.translated(offset.x(), offset.y())
    painter.save()
    painter.translate(-offset.x(), -offset.y())
    grad = QLinearGradient(area.left(), area.top(), area.right(), area.bottom())
    for stop, color in WASH:
        grad.setColorAt(stop, color)
    painter.fillRect(area, grad)
    painter.setPen(QPen(LINE, 2.0))
    x = math.floor(area.left() / GRID_X) * GRID_X
    while x < area.right():
        painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        x += GRID_X
    y = math.floor(area.top() / GRID_Y) * GRID_Y
    while y < area.bottom():
        painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        y += GRID_Y
    painter.restore()


def _glass_image(size: QSize, offset: QPointF) -> QImage:
    """تصویر شیشه: پس‌زمینهٔ جابه‌جاشده، کوچک‌شده و نرم بزرگ‌شده."""
    width = max(2, int(size.width()))
    height = max(2, int(size.height()))
    small = QImage(max(2, width // BLUR), max(2, height // BLUR),
                   QImage.Format_ARGB32_Premultiplied)
    small.fill(Qt.transparent)
    painter = QPainter(small)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(small.width() / width, small.height() / height)
    _paint_backdrop(painter, QRectF(0, 0, width, height), offset)
    painter.end()
    return small.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


class _Spring:
    """یک مقدار ۰..۱ را با فنر از مقدار فعلی به هدف می‌برد."""

    def __init__(self, owner, duration: int = 330):
        self.owner = owner
        self.value = 0.0
        self._from = 0.0
        self._to = 0.0
        self._anim = QVariantAnimation(owner)
        self._anim.setDuration(duration)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Linear)
        self._anim.valueChanged.connect(self._step)

    def to(self, target: float) -> None:
        target = float(target)
        if abs(target - self._to) < 1e-3 and abs(self.value - target) < 1e-3:
            return
        self._from, self._to = self.value, target
        self._anim.stop()
        self._anim.start()

    def _step(self, t) -> None:
        self.value = self._from + (self._to - self._from) * spring(float(t))
        self.owner.update()


class GlassButton(QAbstractButton):
    """همهٔ دکمه‌های ربات با این کلاس ساخته می‌شوند."""

    def __init__(self, text: str = "", parent=None, role: str = "small"):
        super().__init__(parent)
        self._role = role if role in ("small", "primary") else "small"
        self._running = False
        self._lift = _Spring(self)
        self._press = _Spring(self, 220)
        self._glass = None
        self._glass_key = None
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setText(text)

    # ── API ───────────────────────────────────────────────────────────────
    def set_running(self, running: bool) -> None:
        """حالت STOP (اجرای فعال) رنگ شیشه را عوض می‌کند."""
        self._running = bool(running)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        pad = 26 if self._role == "small" else 46
        height = 28 if self._role == "small" else 58
        width = self.fontMetrics().horizontalAdvance(self.text()) + pad * 2
        return QSize(max(64, width), height)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    # ── حرکت ──────────────────────────────────────────────────────────────
    def enterEvent(self, event):  # noqa: N802
        self._lift.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._lift.to(0.0)
        self._press.to(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        self._press.to(1.0)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._press.to(0.0)
        super().mouseReleaseEvent(event)

    # ── نقاشی ─────────────────────────────────────────────────────────────
    def _glass_for(self, size: QSize) -> QImage:
        try:
            origin = self.mapTo(self.window(), QPoint(0, 0))
        except Exception:
            origin = self.pos()
        key = (size.width(), size.height(), origin.x(), origin.y())
        if self._glass is None or self._glass_key != key:
            self._glass = _glass_image(size, QPointF(origin.x() * .45, origin.y() * .45))
            self._glass_key = key
        return self._glass

    def paintEvent(self, event):  # noqa: N802
        width, height = self.width(), self.height()
        if width < 12 or height < 12:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        scale = 1.0 - 0.04 * self._press.value
        lift = 2.4 * self._lift.value
        center = QPointF(width / 2.0, height / 2.0)
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center.x(), -center.y() - lift)

        body = QRectF(1.5, 1.5, width - 3.0, height - 3.0)
        radius = body.height() / 2.0
        path = QPainterPath()
        path.addRoundedRect(body, radius, radius)

        enabled = self.isEnabled()
        accent = "#FF7A93" if self._running else T.WHITE

        # سایهٔ بیرونی
        for step in range(5, 0, -1):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 10))
            painter.drawRoundedRect(body.adjusted(-step * .7, -step * .4,
                                                  step * .7, step * .7 + 2.5),
                                    radius + step * .7, radius + step * .7)

        # بدنهٔ تیرهٔ پشت شیشه
        base = QLinearGradient(body.left(), body.top(), body.left(), body.bottom())
        if self._running:
            base.setColorAt(0.0, QColor(18, 10, 12))
            base.setColorAt(1.0, QColor(6, 3, 4))
        else:
            base.setColorAt(0.0, QColor(16, 11, 13))
            base.setColorAt(1.0, QColor(4, 2, 3))
        painter.setPen(Qt.NoPen)
        painter.setBrush(base)
        painter.drawPath(path)

        # شیشه: پس‌زمینهٔ جابه‌جاشده + باندهای تیره/روشن
        painter.save()
        painter.setClipPath(path)
        inset = QRectF(3.0, 3.0, width - 6.0, height - 6.0)
        painter.drawImage(inset.topLeft(), self._glass_for(self.size()))

        shade = QLinearGradient(inset.left(), inset.top(), inset.left(), inset.bottom())
        shade.setColorAt(0.00, QColor(0, 0, 0, 150))
        shade.setColorAt(0.30, QColor(0, 0, 0, 60))
        shade.setColorAt(0.80, QColor(255, 255, 255, 6))
        shade.setColorAt(1.00, QColor(255, 255, 255, 30))
        painter.fillRect(inset, shade)

        # درخشش لبه‌های چپ و راست (همان `.glow` با ماسک کناره‌ها)
        side = min(24.0, width * .16)
        left_glow = QLinearGradient(inset.left(), 0, inset.left() + side, 0)
        left_glow.setColorAt(0.0, QColor(236, 240, 242, 95))
        left_glow.setColorAt(1.0, QColor(236, 240, 242, 0))
        painter.fillRect(QRectF(inset.left(), inset.top(), side, inset.height()), left_glow)
        right_glow = QLinearGradient(inset.right(), 0, inset.right() - side, 0)
        right_glow.setColorAt(0.0, QColor(236, 240, 242, 95))
        right_glow.setColorAt(1.0, QColor(236, 240, 242, 0))
        painter.fillRect(QRectF(inset.right() - side, inset.top(), side, inset.height()),
                         right_glow)

        if self._lift.value > 0.02:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(14 * self._lift.value)))
            painter.drawPath(path)
        if self._running:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(183, 37, 63, int(40 + 40 * self._lift.value)))
            painter.drawPath(path)
        painter.restore()

        # رینگ سفید + خط روشن بالا و پایین
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(RIM, 1.4))
        painter.drawPath(path)
        for y, alpha, thickness in ((body.top() + 1.2, 210, 1.4),
                                    (body.bottom() - 1.2, 150, 1.2)):
            highlight = QRectF(body.left() + radius * .45, y,
                               body.width() - radius * .9, thickness)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(alpha * (0.55 + 0.45 * self._lift.value))))
            painter.drawRoundedRect(highlight, thickness / 2, thickness / 2)

        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(FOCUS, 2.0))
            focus_rect = body.adjusted(-3.0, -3.0, 3.0, 3.0)
            painter.drawRoundedRect(focus_rect, radius + 3, radius + 3)

        # نوشته
        font = QFont(self.font())
        font.setPointSizeF(18.0 if self._role == "primary" else max(8.5, font.pointSizeF() - .5))
        font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.PercentageSpacing, 101)
        painter.setFont(font)
        text_rect = QRectF(0, 0, width, height)
        if not enabled:
            painter.setPen(QColor(231, 214, 218, 110))
        else:
            if self._lift.value > .05:
                glow = QColor(accent)
                glow.setAlpha(int(70 * self._lift.value))
                painter.setPen(glow)
                for dx, dy in ((-.8, 0), (.8, 0), (0, -.8), (0, .8)):
                    painter.drawText(text_rect.translated(dx, dy), Qt.AlignCenter, self.text())
            painter.setPen(QColor(255, 255, 255) if not self._running else QColor(accent))
        painter.drawText(text_rect, Qt.AlignCenter, self.text())
        painter.end()
