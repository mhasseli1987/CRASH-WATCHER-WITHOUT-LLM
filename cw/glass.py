"""سطوح «شیشهٔ مایع» ربات: دکمه، سوییچ و زنگولهٔ حالت با یک ظاهر یک‌دست.

طرح از یک کامپوننت Liquid Glass گرفته و به Qt ترجمه شده است: پس‌زمینهٔ محیط
(واش + خطوط ظریف) داخل شیشه با آفست همان ویجت تکرار می‌شود، باند تیره/روشن
بالا و پایین مثل شیشهٔ واقعی روی آن می‌آید و رینگ سفید لبه‌ها را می‌بندد.
حرکت‌ها با همان فنر میرا (~۱۴٪ سرریز، اوج ۰٫۳۳ ثانیه) اجرا می‌شوند.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy

from . import theme as T

ZETA = 0.53
OMEGA = 11.1
GRID_X = 290.0
GRID_Y = 255.0
# شیشه با این نسبت کوچک رندر و بعد بزرگ می‌شود: نرمیِ شکست نور بدون تاری واقعی.
BLUR = 6
WASH = (
    (0.0, QColor(28, 48, 92)),
    (0.5, QColor(12, 24, 48)),
    (1.0, QColor(4, 8, 18)),
)
LINE = QColor(255, 255, 255, 24)
RIM = QColor(224, 240, 255, 160)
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


class GlassCache:
    """تصویر شیشه را تا وقتی اندازه/آفست عوض نشده نگه می‌دارد."""

    def __init__(self):
        self._key = None
        self._image = None

    def image_for(self, size: QSize, offset: QPointF) -> QImage:
        key = (int(size.width()), int(size.height()), int(offset.x()), int(offset.y()))
        if self._image is None or self._key != key:
            self._image = _glass_image(size, offset)
            self._key = key
        return self._image


class Spring:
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

    def snap(self, value: float) -> None:
        """بدون انیمیشن؛ برای همگام‌کردن حالت اولیه."""
        self._anim.stop()
        self.value = self._from = self._to = float(value)
        self.owner.update()

    def _step(self, t) -> None:
        self.value = self._from + (self._to - self._from) * spring(float(t))
        self.owner.update()


def glass_offset(widget) -> QPointF:
    """آفست شیشه نسبت به پنجره؛ منبع همان جابه‌جایی خطوط پس‌زمینه است."""
    try:
        origin = widget.mapTo(widget.window(), QPoint(0, 0))
    except Exception:
        origin = widget.pos()
    return QPointF(origin.x() * .45, origin.y() * .45)


def paint_glass(painter: QPainter, body: QRectF, radius: float, offset: QPointF,
                cache: GlassCache, *, tint: QColor | None = None,
                lift: float = 0.0, inset: float = 3.0,
                highlights: bool = True) -> None:
    """سطح شیشه‌ای: سایه، بدنهٔ تیره، شکست نور، رینگ سفید."""
    path = QPainterPath()
    path.addRoundedRect(body, radius, radius)

    # سایهٔ بیرونی
    for step in range(5, 0, -1):
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 10))
        painter.drawRoundedRect(body.adjusted(-step * .7, -step * .4,
                                              step * .7, step * .7 + 2.5),
                                radius + step * .7, radius + step * .7)

    # بدنهٔ تیرهٔ پشت شیشه
    base = QLinearGradient(body.left(), body.top(), body.left(), body.bottom())
    base.setColorAt(0.0, QColor(10, 18, 34))
    base.setColorAt(1.0, QColor(3, 6, 14))
    painter.setPen(Qt.NoPen)
    painter.setBrush(base)
    painter.drawPath(path)

    painter.save()
    painter.setClipPath(path)
    inner = body.adjusted(inset, inset, -inset, -inset)
    if inner.width() > 2 and inner.height() > 2:
        image = cache.image_for(QSize(int(inner.width()), int(inner.height())), offset)
        painter.drawImage(inner.topLeft(), image)

        shade = QLinearGradient(inner.left(), inner.top(), inner.left(), inner.bottom())
        shade.setColorAt(0.00, QColor(0, 0, 0, 150))
        shade.setColorAt(0.30, QColor(0, 0, 0, 60))
        shade.setColorAt(0.80, QColor(255, 255, 255, 6))
        shade.setColorAt(1.00, QColor(255, 255, 255, 30))
        painter.fillRect(inner, shade)

        # درخشش لبه‌های چپ و راست (همان `.glow` با ماسک کناره‌ها)
        side = min(24.0, inner.width() * .16)
        for edge, direction in ((inner.left(), 1.0), (inner.right(), -1.0)):
            glow = QLinearGradient(edge, 0, edge + side * direction, 0)
            glow.setColorAt(0.0, QColor(236, 240, 242, 95))
            glow.setColorAt(1.0, QColor(236, 240, 242, 0))
            painter.fillRect(QRectF(min(edge, edge + side * direction), inner.top(),
                                    side, inner.height()), glow)

    if lift > .02:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, int(14 * lift)))
        painter.drawPath(path)
    if tint is not None:
        tinted = QColor(tint)
        tinted.setAlpha(int(tinted.alpha() * (0.55 + 0.45 * lift)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(tinted)
        painter.drawPath(path)
    painter.restore()

    # رینگ سفید + خط روشن بالا و پایین
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(RIM, 1.4))
    painter.drawPath(path)
    if highlights:
        for y, alpha, thickness in ((body.top() + 1.2, 210, 1.4),
                                    (body.bottom() - 1.2, 150, 1.2)):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(alpha * (0.55 + 0.45 * lift))))
            painter.drawRoundedRect(
                QRectF(body.left() + radius * .45, y, body.width() - radius * .9, thickness),
                thickness / 2, thickness / 2)


class GlassButton(QAbstractButton):
    """همهٔ دکمه‌های ربات با این کلاس ساخته می‌شوند."""

    def __init__(self, text: str = "", parent=None, role: str = "small"):
        super().__init__(parent)
        self._role = role if role in ("small", "primary") else "small"
        self._running = False
        self._lift = Spring(self)
        self._press = Spring(self, 220)
        self._cache = GlassCache()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setText(text)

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
        accent = "#8CC2FF" if self._running else T.WHITE
        paint_glass(painter, body, radius, glass_offset(self), self._cache,
                    tint=QColor(47, 125, 246, 92) if self._running else None,
                    lift=self._lift.value)

        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(FOCUS, 2.0))
            painter.drawRoundedRect(body.adjusted(-3.0, -3.0, 3.0, 3.0),
                                    radius + 3, radius + 3)

        font = QFont(self.font())
        font.setPointSizeF(18.0 if self._role == "primary" else max(8.5, font.pointSizeF() - .5))
        font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.PercentageSpacing, 101)
        painter.setFont(font)
        text_rect = QRectF(0, 0, width, height)
        if not self.isEnabled():
            painter.setPen(QColor(214, 228, 248, 120))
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


class GlassSwitch(QAbstractButton):
    """کلید روشن/خاموش قانون‌ها با همان شیشهٔ مایع."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(52, 28)
        self._cache = GlassCache()
        self._lift = Spring(self)
        self._knob = Spring(self, 300)
        self._knob.snap(0.0)
        self.toggled.connect(self._follow)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(52, 28)

    def _follow(self, on: bool) -> None:
        self._knob.to(1.0 if on else 0.0)

    def showEvent(self, event):  # noqa: N802
        self._knob.snap(1.0 if self.isChecked() else 0.0)
        super().showEvent(event)

    def enterEvent(self, event):  # noqa: N802
        self._lift.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._lift.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        body = QRectF(1.5, 3.5, self.width() - 3.0, self.height() - 7.0)
        radius = body.height() / 2.0
        paint_glass(painter, body, radius, glass_offset(self), self._cache,
                    tint=QColor(47, 125, 246, 160) if self.isChecked() else None,
                    lift=self._lift.value, inset=2.0)

        knob = body.height() - 5.0
        travel = body.width() - knob - 5.0
        x = body.left() + 2.5 + travel * min(1.0, max(0.0, self._knob.value))
        sphere = QRectF(x, body.top() + 2.5, knob, knob)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 110))
        painter.drawEllipse(sphere.translated(0, 1.6))

        glass = QRadialGradient(sphere.center() - QPointF(knob * .22, knob * .26), knob * .95)
        glass.setColorAt(0.0, QColor(255, 255, 255))
        glass.setColorAt(0.55, QColor(232, 241, 252))
        glass.setColorAt(1.0, QColor(136, 154, 184))
        painter.setBrush(glass)
        painter.drawEllipse(sphere)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 215), 1.1))
        painter.drawEllipse(sphere.adjusted(.5, .5, -.5, -.5))
        painter.end()


class GlassBell(QAbstractButton):
    """زنگولهٔ تغییر حالت: دیسک شیشه‌ای با همان نور و رینگ."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(56, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("تغییر حالت: ترن‌بال / کلاسیک")
        self._cache = GlassCache()
        self._lift = Spring(self)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(56, 56)

    def enterEvent(self, event):  # noqa: N802
        self._lift.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._lift.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        side = min(self.width(), self.height()) - 2.0
        lift = 1.8 * self._lift.value
        body = QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0 - lift, side, side)
        paint_glass(painter, body, side / 2.0, glass_offset(self), self._cache,
                    tint=QColor(47, 125, 246, 132), lift=self._lift.value,
                    inset=2.5, highlights=False)

        scale = side / 56.0
        painter.save()
        painter.translate(body.center().x(), body.center().y())
        painter.scale(scale, scale)

        glyph = QPainterPath()
        glyph.moveTo(-9.0, -7.0)
        glyph.arcTo(QRectF(-9.0, -16.0, 18.0, 18.0), 180.0, -180.0)
        glyph.lineTo(13.0, 8.0)
        glyph.lineTo(-13.0, 8.0)
        glyph.closeSubpath()

        if self._lift.value > .05:
            glow = QColor(255, 255, 255, int(90 * self._lift.value))
            painter.setPen(QPen(glow, 3.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(glyph)
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
        painter.setBrush(QColor(244, 249, 255))
        painter.drawPath(glyph)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(244, 249, 255))
        painter.drawEllipse(QRectF(-2.4, -22.5, 4.8, 5.0))
        painter.drawEllipse(QRectF(-2.6, 9.0, 5.2, 5.2))
        painter.restore()
        painter.end()
