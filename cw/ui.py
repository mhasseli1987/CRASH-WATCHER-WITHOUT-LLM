"""پنجرهٔ اصلی: زنگوله برای تغییر حالت، قانون‌ها، کالیبراسیون و START/STOP."""
from __future__ import annotations

import json
import math
import re
import time
from decimal import Decimal

import cv2
from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .capture import Grabber, monitor_local
from .engine import Engine
from .glass import GlassBell, GlassButton, GlassSwitch
from .ocr import Reader, parse_multiplier
from .picker import RegionPicker
from .rules import RULES
from .settings import ROOT, Store
from .stakes import StakeProgression
from .window import capture_game_window, place_game_window

CAL_DIR = ROOT / "calibration"
SAMPLES = CAL_DIR / "samples.json"
CAL_META = CAL_DIR / "meta.json"
SLOTS = (("normal", "در حال اجرا"), ("bang", "BANG"), ("won", "YOU WON"))
SLOT_NAMES = dict(SLOTS)
X2_NAME = "x2 -- /2"
BET_BUTTON_NAME = "دکمهٔ Bet"
AMOUNT_NAME = "فیلد مبلغ شرط"
HISTORY_NAME = "نمودار ۶ ضریب آخر"
COLORS_NAME = "نمودار رنگ‌ها"
STATE_TEXT = {"run": "در حال اجرا", "bang": "BANG", "won": "YOU WON",
              "searching": "منتظر نمایش ضریب"}
COLOR_DOT = {"red": theme.RED, "green": theme.GREEN, "yellow": theme.YELLOW}
COLOR_FA = {"red": "قرمز", "green": "سبز", "yellow": "زرد"}


class Dots(QWidget):
    """نوار نتایج اخیر."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[str] = []
        self.setFixedHeight(18)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def append(self, color: str) -> None:
        self._items.append(color)
        del self._items[:-18]
        self.update()

    def clear(self) -> None:
        self._items.clear()
        self.update()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        size = 12.0
        gap = 6.0
        x = self.width() - size
        y = (self.height() - size) / 2.0
        for color in reversed(self._items):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLOR_DOT.get(color, theme.MUTED)))
            painter.drawEllipse(QRectF(x, y, size, size))
            x -= size + gap
            if x < -size:
                break
        painter.end()


class RuleRow(QWidget):
    toggled = Signal(str, bool)

    def __init__(self, index: int, rule, checked: bool, parent=None):
        super().__init__(parent)
        self.rule = rule
        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(10)

        number = QLabel(f"{index:02d}")
        number.setObjectName("rowIndex")
        number.setFixedWidth(22)
        number.setAlignment(Qt.AlignCenter)

        title = QLabel(rule.title)
        title.setObjectName("ruleName")
        hint = QLabel(rule.hint)
        self.hint = hint
        hint.setObjectName("ruleHint")
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(title)
        text.addWidget(hint)

        self.switch = GlassSwitch()
        self.switch.setChecked(checked)
        self.switch.toggled.connect(lambda on: self.toggled.emit(self.rule.key, on))

        outer.addWidget(number)
        outer.addLayout(text, 1)
        outer.addWidget(self.switch)


class CalSlot(QFrame):
    requested = Signal(str)

    def __init__(self, key: str, name: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("calSlot")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.tick = QLabel("○")
        self.tick.setObjectName("calTick")
        caption = QLabel(name)
        caption.setObjectName("calName")
        head.addWidget(self.tick)
        head.addWidget(caption, 1)

        self.value = QLabel("—")
        self.value.setObjectName("calValue")
        self.value.setWordWrap(True)

        self.button = GlassButton("کالیبره")
        self.button.setObjectName("calButton")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(lambda: self.requested.emit(self.key))

        layout.addLayout(head)
        layout.addWidget(self.value)
        layout.addWidget(self.button)

    def set_done(self, done: bool, value=None) -> None:
        self.tick.setText("✓" if done else "○")
        self.tick.setProperty("done", "true" if done else "false")
        self.tick.style().unpolish(self.tick)
        self.tick.style().polish(self.tick)
        if value:
            self.value.setText(f"ضریب {value:.2f}")
        else:
            self.value.setText("ذخیره شد" if done else "—")


class RegionSlot(QFrame):
    """یک ردیف برای انتخاب جای دکمه‌های x2 و /2."""

    requested = Signal()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.setObjectName("calSlot")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(8)

        self.tick = QLabel("○")
        self.tick.setObjectName("calTick")
        title = QLabel(name)
        title.setObjectName("calName")
        self.value = QLabel("انتخاب نشده")
        self.value.setObjectName("calValue")

        self.button = GlassButton("انتخاب جا")
        self.button.setObjectName("calButton")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(self.requested.emit)

        row.addWidget(self.tick)
        row.addWidget(title)
        row.addWidget(self.value, 1)
        row.addWidget(self.button)

    def set_region(self, region) -> None:
        saved = bool(region and int(region.get("width") or 0) > 0)
        self.tick.setText("✓" if saved else "○")
        self.tick.setProperty("done", "true" if saved else "false")
        self.tick.style().unpolish(self.tick)
        self.tick.style().polish(self.tick)
        if saved:
            self.value.setText(
                f"{int(region['width'])}×{int(region['height'])} @ "
                f"{int(region['x'])},{int(region['y'])}"
            )
        else:
            self.value.setText("انتخاب نشده")


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.store = Store()
        self.mode = self._mode_from_store()
        self.engine = None
        self._restart_timer = QTimer(self)
        self._restart_timer.setInterval(1000)
        self._restart_timer.timeout.connect(self._restart_tick)
        self._restart_at = None
        self.reader = None
        self.picker = None
        self.grabber = Grabber()

        self.setObjectName("root")
        self.setWindowTitle("Crash Watcher")
        self.setLayoutDirection(Qt.RightToLeft)
        self._fit_to_screen()

        self._build()
        self._load_rules()
        self._load_samples()
        saved = self.store.get("edge_window")
        if saved and not place_game_window(saved):
            self.message.setText("پنجرهٔ Nanogames در جای ذخیره‌شده قرار نگرفت")

    # ── ساخت پنجره ───────────────────────────────────────────────────────
    # اندازهٔ ثابت پنجرهٔ ربات (ناحیهٔ داخلی/کلاینت) که کاربر تنظیم کرده است.
    # اندازهٔ بیرونی روی ویندوز ۴۴۸×۸۱۶ می‌شود.
    BOT_WIDTH, BOT_HEIGHT = 432, 777

    def _fit_to_screen(self) -> None:
        """پنجرهٔ ربات را دقیقاً روی اندازهٔ ثابت انتخاب‌شده نگه می‌دارد."""
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        width, height = self.BOT_WIDTH, self.BOT_HEIGHT
        self.resize(width, height)
        if avail is not None:
            # Keep the supplied game/Live Stats capture regions uncovered.
            self.move(max(avail.left(), avail.right() - width - 12), avail.top() + 12)
        saved = self.store.get("window_geometry")
        if isinstance(saved, str) and saved:
            try:
                self.restoreGeometry(QByteArray.fromBase64(saved.encode("ascii")))
            except Exception:
                pass
        # restoreGeometry may carry an older size; always lock to the user's size.
        self.setFixedSize(width, height)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setObjectName("body")
        outer_layout = QVBoxLayout(body)
        outer_layout.setContentsMargins(18, 16, 18, 16)
        outer_layout.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        self.bell = GlassBell()
        self.bell.clicked.connect(self.toggle_mode)
        self.mode_title = QLabel("TURNBAL")
        self.mode_title.setObjectName("modeTitle")
        self.mode_hint = QLabel("برای تغییر حالت روی زنگوله بزنید")
        self.mode_hint.setObjectName("modeHint")
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(self.mode_title)
        titles.addWidget(self.mode_hint)
        head.addWidget(self.bell)
        head.addLayout(titles, 1)
        outer_layout.addLayout(head)

        self.auto_fix_button = GlassButton("فیکس صفحه خودکار")
        self.auto_fix_button.setCursor(Qt.PointingHandCursor)
        self.auto_fix_button.clicked.connect(self.fix_screen)
        actions = QHBoxLayout()
        actions.addWidget(self.auto_fix_button)
        simulation = GlassButton("شبیه‌ساز")
        simulation.clicked.connect(self._simulate)
        actions.addWidget(simulation)
        outer_layout.addLayout(actions)
        outer_layout.addWidget(self._rules_card())
        outer_layout.addWidget(self._calibration_card())
        outer_layout.addWidget(self._settings_card())
        outer_layout.addWidget(self._start_button())
        outer_layout.addWidget(self._monitor())
        outer_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.body_scroll = scroll

    def _rules_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("قوانین")
        title.setObjectName("cardTitle")
        layout.addWidget(title)

        self.rules_host = QWidget()
        self.rules_layout = QVBoxLayout(self.rules_host)
        self.rules_layout.setContentsMargins(0, 0, 0, 0)
        self.rules_layout.setSpacing(4)
        layout.addWidget(self.rules_host)
        return card

    def _calibration_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("کالیبراسیون ضریب جاری")
        title.setObjectName("cardTitle")
        hint = QLabel("سه تیک: در حال اجرا · BANG · YOU WON")
        hint.setObjectName("cardHint")
        layout.addWidget(title)
        layout.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.slots = {}
        for key, name in SLOTS:
            slot = CalSlot(key, name)
            slot.requested.connect(self.calibrate)
            self.slots[key] = slot
            row.addWidget(slot, 1)
        layout.addLayout(row)

        self.x2_slot = RegionSlot(X2_NAME)
        self.x2_slot.requested.connect(self.pick_x2)
        x2_hint = QLabel("کادر دور دکمه‌های x2 و /2 بکشید (Esc = لغو)")
        x2_hint.setObjectName("cardHint")
        layout.addWidget(self.x2_slot)
        layout.addWidget(x2_hint)

        self.bet_button_slot = RegionSlot(BET_BUTTON_NAME)
        self.bet_button_slot.requested.connect(self.pick_bet_button)
        bet_button_hint = QLabel("ناحیهٔ دکمه را انتخاب کنید؛ ربات تغییر متن Bet را دنبال می‌کند")
        bet_button_hint.setObjectName("cardHint")
        layout.addWidget(self.bet_button_slot)
        layout.addWidget(bet_button_hint)

        self.amount_slot = RegionSlot(AMOUNT_NAME)
        self.amount_slot.requested.connect(self.pick_amount_region)
        amount_hint = QLabel("کادر دور فیلد مبلغ شرط؛ مبلغ پایه از همین‌جا خوانده می‌شود")
        amount_hint.setObjectName("cardHint")
        layout.addWidget(self.amount_slot)
        layout.addWidget(amount_hint)

        self.history_slot = RegionSlot(HISTORY_NAME)
        self.history_slot.requested.connect(self.pick_history)
        history_hint = QLabel("تاریخچهٔ ۶تایی؛ جمع‌آوری تا ۱۰ نتیجه، سپس ۶ دست با برنامهٔ ثابت")
        history_hint.setObjectName("cardHint")
        layout.addWidget(self.history_slot)
        layout.addWidget(history_hint)

        self.colors_slot = RegionSlot(COLORS_NAME)
        self.colors_slot.requested.connect(self.pick_colors)
        colors_hint = QLabel("رنگ هر نتیجه از ضریب همان نتیجه تعیین می‌شود")
        colors_hint.setObjectName("cardHint")
        layout.addWidget(self.colors_slot)
        layout.addWidget(colors_hint)
        points_label = QLabel("محل دکمه‌های شرط (کادر کوچک بکشید):")
        points_label.setObjectName("cardHint")
        layout.addWidget(points_label)
        points_row = QHBoxLayout()
        points_row.setSpacing(8)
        self.point_buttons = {}
        for color in ("red", "green", "yellow"):
            button = GlassButton(f"محل {COLOR_FA[color]}")
            button.setObjectName("calButton")
            button.clicked.connect(lambda _checked=False, c=color: self.pick_bet_point(c))
            points_row.addWidget(button)
            self.point_buttons[color] = button
        layout.addLayout(points_row)

        edge_row = QHBoxLayout()
        edge_row.setSpacing(8)
        edge_title = QLabel("پنجرهٔ Edge")
        edge_title.setObjectName("calName")
        self.edge_label = QLabel("—")
        self.edge_label.setObjectName("calValue")
        self.edge_button = GlassButton("ذخیرهٔ جای فعلی")
        self.edge_button.setObjectName("calButton")
        self.edge_button.setCursor(Qt.PointingHandCursor)
        self.edge_button.clicked.connect(self.save_edge_window)
        edge_row.addWidget(edge_title)
        edge_row.addWidget(self.edge_label, 1)
        edge_row.addWidget(self.edge_button)
        layout.addLayout(edge_row)
        edge_hint = QLabel("ربات در شروع هر اجرا پنجره را همین‌جا برمی‌گرداند")
        edge_hint.setObjectName("cardHint")
        layout.addWidget(edge_hint)
        return card

    def _settings_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("تنظیمات چرخه و حدود")
        title.setObjectName("cardTitle")
        layout.addWidget(title)

        def make_spin_row(label_text, key, minimum, maximum, decimals=0, step=1.0):
            row = QHBoxLayout()
            row.setSpacing(8)
            label = QLabel(label_text)
            label.setObjectName("cardHint")
            if decimals:
                spin = QDoubleSpinBox()
                spin.setDecimals(decimals)
            else:
                spin = QSpinBox()
            spin.setRange(minimum, maximum)
            spin.setSingleStep(step)
            spin.setValue(float(self.store.get(key, 0) or 0))
            spin.valueChanged.connect(
                lambda value: (self.store.set(key, value), self.store.save()))
            row.addWidget(label, 1)
            row.addWidget(spin)
            layout.addLayout(row)
            return spin

        self.observe_spin = make_spin_row("تعداد مشاهده قبل از بازی", "observe_count", 1, 500, 0, 1)
        self.play_spin = make_spin_row("تعداد دست در هر چرخه", "play_count", 1, 500, 0, 1)
        self.stop_loss_spin = make_spin_row("حدضرر (۰ = بی‌اثر)", "stop_loss", 0, 1000000, 8, 0.1)
        self.take_profit_spin = make_spin_row("حد سود (۰ = بی‌اثر)", "take_profit", 0, 1000000, 8, 0.1)
        hint = QLabel("با رسیدن به هر حد، ربات ۱۵ دقیقه مکث می‌کند و سپس محاسبهٔ سود و زیان را از صفر شروع می‌کند.")
        hint.setObjectName("cardHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        risk_row = QHBoxLayout()
        risk_row.setSpacing(8)
        risk_label = QLabel("RISK")
        risk_label.setObjectName("cardHint")
        self.risk_combo = QComboBox()
        self.risk_combo.setObjectName("riskCombo")
        self.risk_combo.addItems(("HIGH", "LOW", "VERY LOW"))
        risk = str(self.store.get("risk_level", "HIGH")).strip().upper()
        self.risk_combo.setCurrentText(risk if risk in ("HIGH", "LOW", "VERY LOW") else "HIGH")
        self.risk_combo.currentTextChanged.connect(self._on_risk_changed)
        risk_row.addWidget(risk_label, 1)
        risk_row.addWidget(self.risk_combo)
        layout.addLayout(risk_row)

        stake_row = QHBoxLayout()
        stake_row.setSpacing(8)
        stake_label = QLabel("مبلغ پایهٔ شرط (۰ = خواندن از سایت)")
        stake_label.setObjectName("cardHint")
        self.stake_spin = QDoubleSpinBox()
        self.stake_spin.setDecimals(8)
        self.stake_spin.setLayoutDirection(Qt.LeftToRight)
        self.stake_spin.setRange(0, 1000000)
        self.stake_spin.setSingleStep(0.1)
        self.stake_spin.setValue(self._base_stake_value())
        self.stake_spin.valueChanged.connect(self._on_stake_changed)
        stake_row.addWidget(stake_label, 1)
        stake_row.addWidget(self.stake_spin)
        layout.addLayout(stake_row)

        classic_title = QLabel("پله‌های کلاسیک (۵ مرحله)")
        classic_title.setObjectName("cardTitle")
        layout.addWidget(classic_title)

        cashout_hint = QLabel("ضریب کش‌اوت مرحلهٔ ۱ تا ۵ (مرحلهٔ ۱ = مبلغ پایه)")
        cashout_hint.setObjectName("cardHint")
        layout.addWidget(cashout_hint)
        cashout_row = QHBoxLayout()
        cashout_row.setSpacing(6)
        self.classic_cashout_spins = []
        for index, value in enumerate(self._classic_stage_values()):
            spin = QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setRange(1.01, 1000.0)
            spin.setSingleStep(0.05)
            spin.setValue(value)
            spin.setToolTip(f"ضریب کش‌اوت مرحلهٔ {index + 1}")
            spin.valueChanged.connect(self._on_classic_cashout_changed)
            cashout_row.addWidget(spin, 1)
            self.classic_cashout_spins.append(spin)
        layout.addLayout(cashout_row)

        recovery_label = QLabel("مبلغ هر دست در مرحله‌های ۲ تا ۵، بدون تکرار مبلغ پایه")
        recovery_label.setObjectName("cardHint")
        layout.addWidget(recovery_label)
        recovery_row = QHBoxLayout()
        self.recovery_edits = []
        saved = self._classic_recovery_values()
        for i in range(4):
            column = QVBoxLayout()
            label = QLabel(f"دست {i+2}")
            label.setObjectName("cardHint")
            column.addWidget(label)
            edit = QLineEdit(saved[i] if i < len(saved) else "")
            edit.setLayoutDirection(Qt.LeftToRight)
            edit.setMinimumHeight(28)
            edit.setPlaceholderText("غیرفعال")
            edit.editingFinished.connect(self._on_classic_recovery_changed)
            column.addWidget(edit)
            recovery_row.addLayout(column, 1)
            self.recovery_edits.append(edit)
        layout.addLayout(recovery_row)
        self.classic_ladder_hint = QLabel("")
        self.classic_ladder_hint.setObjectName("cardHint")
        self.classic_ladder_hint.setWordWrap(True)
        layout.addWidget(self.classic_ladder_hint)
        self._update_classic_ladder_hint()
        return card

    def _classic_stage_values(self) -> list[float]:
        defaults = [1.25, 1.30, 1.35, 1.40, 1.45]
        values = self.store.get("classic_cashout_stages")
        parsed = []
        if isinstance(values, (list, tuple)):
            for value in values:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number > 1.0:
                    parsed.append(number)
        while len(parsed) < 5:
            parsed.append(defaults[len(parsed)])
        return parsed[:5]

    def _classic_recovery_values(self) -> list[str]:
        return [str(v) for v in (self.store.get("classic_recovery_stakes") or [])[:4]]

    @staticmethod
    def _recovery_text(text: str) -> str:
        text = text.strip().replace("٫", ".").replace(",", ".")
        if not re.fullmatch(r"(?:\d+|\d*\.\d{1,8})", text) or Decimal(text) <= 0:
            raise ValueError
        return format(Decimal(text), "f")

    def _update_classic_ladder_hint(self, *_args) -> None:
        hint = getattr(self, "classic_ladder_hint", None)
        if hint is None:
            return
        try:
            base = self._base_stake_value()
        except Exception:
            base = 0.0
        stages = [f"{base:.8f}".rstrip("0").rstrip(".") if base else "پایه"]
        stages.extend(self._classic_recovery_values())
        targets = self._classic_stage_values()
        count = min(len(stages), len(targets))
        parts = [f"{stages[i]} @ {targets[i]:.2f}x" for i in range(count)]
        hint.setText("پایه و مبلغ هر دست\n\u200e" + " → ".join(parts) +
                     f"\nبرنامهٔ ثابت {count} دستی است؛ بعد از دست {count} چرخه از نو شروع می‌شود.")

    def _on_classic_cashout_changed(self, *_args) -> None:
        values = [round(spin.value(), 2) for spin in self.classic_cashout_spins]
        self.store.set("classic_cashout_stages", values)
        self.store.save()
        self._update_classic_ladder_hint()
        self._update_cashout_hint()

    def _on_classic_recovery_changed(self) -> bool:
        entries = [edit.text().strip() for edit in self.recovery_edits]
        while len(entries) > 1 and not entries[-1]:
            entries.pop()
        try:
            values = [self._recovery_text(text) for text in entries]
        except ValueError:
            self.message.setText("مبلغ دست‌ها را از اول به ترتیب با مبلغ مثبت تا ۸ رقم اعشار وارد کنید")
            return False
        if values != self._classic_recovery_values():
            self.store.set("classic_recovery_stakes", values)
            self.store.save()
        for edit, value in zip(self.recovery_edits, values):
            edit.setText(value)
        self._update_classic_ladder_hint()
        self._update_cashout_hint()
        return True

    def _simulate(self):
        from .simulation import Simulation
        if not hasattr(self, "_simulation"):
            self._simulation = Simulation(self)
        self._simulation.show()
        self._simulation.raise_()

    def _start_button(self) -> QWidget:
        self.start = GlassButton("START", role="primary")
        self.start.setObjectName("startButton")
        self.start.setCursor(Qt.PointingHandCursor)
        self.start.setMinimumHeight(58)
        self.start.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.start.clicked.connect(self.toggle_run)
        return self.start

    def _monitor(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("monitor")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.multiplier = QLabel("—")
        self.multiplier.setObjectName("multiplier")
        self.state = QLabel("غیرفعال")
        self.state.setObjectName("stateBadge")
        top.addWidget(self.multiplier, 1)
        top.addWidget(self.state, 0, Qt.AlignLeft | Qt.AlignVCenter)

        self.dots = Dots()
        self.history = QLabel("نمونه‌های تاریخچه: —")
        self.history.setObjectName("historyLine")
        self.message = QLabel("آماده")
        self.message.setObjectName("message")
        self.message.setWordWrap(True)

        layout.addLayout(top)
        layout.addWidget(self.dots)
        layout.addWidget(self.history)
        layout.addWidget(self.message)
        return panel

    # ── حالت و قانون‌ها ──────────────────────────────────────────────────
    def _mode_from_store(self) -> str:
        return "classic" if str(self.store.get("bot_mode", "turnbal")) == "classic" else "turnbal"

    def _load_rules(self) -> None:
        while self.rules_layout.count():
            item = self.rules_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for index, rule in enumerate(RULES[self.mode], start=1):
            row = RuleRow(index, rule, self.store.enabled(self.mode, rule.key))
            if rule.key == "cashout":
                self.cashout_rule_hint = row.hint
                self._update_cashout_hint()
            row.toggled.connect(self._on_rule_toggled)
            self.rules_layout.addWidget(row)
        self.rules_layout.addStretch(1)
        self.mode_title.setText("TURNBAL" if self.mode == "turnbal" else "CLASSIC")

    def _update_cashout_hint(self, *_args) -> None:
        hint = getattr(self, "cashout_rule_hint", None)
        if hint is None:
            return
        if self.mode == "classic":
            targets = self._classic_stage_values()
            hint.setText(" → ".join(f"{target:.2f}" for target in targets)
                         + " (۵ مرحلهٔ کلاسیک)")
            return
        risk = str(self.store.get("risk_level", "HIGH")).strip().upper()
        progression = StakeProgression("1", risk_level=risk, mode=self.mode)
        hint.setText(" → ".join(f"{target:.2f}" for target in progression.cashout_targets)
                     + f" با RISK {progression.risk_level}")

    def _on_risk_changed(self, risk: str) -> None:
        self.store.set("risk_level", risk)
        self.store.save()
        self._update_cashout_hint()

    def _on_rule_toggled(self, key: str, on: bool) -> None:
        self.store.set_enabled(self.mode, key, on)
        self.store.save()
        self.message.setText(f"{key}: {'روشن' if on else 'خاموش'}")

    def toggle_mode(self) -> None:
        if self.engine is not None:
            self.message.setText("اول STOP کنید، بعد حالت را تغییر دهید")
            return
        self.mode = "classic" if self.mode == "turnbal" else "turnbal"
        self.store.set("bot_mode", self.mode)
        self.store.save()
        self._load_rules()
        self._load_samples()
        self.stake_spin.blockSignals(True)
        self.stake_spin.setValue(self._base_stake_value())
        self.stake_spin.blockSignals(False)
        self.message.setText("حالت: " + self.mode_title.text())

    # ── کالیبراسیون ──────────────────────────────────────────────────────
    def _load_samples(self) -> None:
        try:
            samples = json.loads(SAMPLES.read_text(encoding="utf-8"))
        except Exception:
            samples = {}
        for key, _name in SLOTS:
            done = (CAL_DIR / f"{key}.png").exists()
            self.slots[key].set_done(done, samples.get(key) if done else None)
        self.x2_slot.set_region(self.store.get("x2_region"))
        self.bet_button_slot.set_region(
            self.store.get(f"mode_regions.{self.mode}.bet_button_region")
            or self.store.get("bet_button_region"))
        self.amount_slot.set_region(
            self.store.get(f"mode_regions.{self.mode}.amount_region"))
        self.history_slot.set_region(self.store.get("history_region"))
        self.colors_slot.set_region(self.store.get("colors_region"))
        points = self.store.get("bet_points", {}) or {}
        for color, button in self.point_buttons.items():
            point = points.get(color)
            label = COLOR_FA[color]
            button.setText(f"{label}: {point[0]},{point[1]}" if point else f"محل {label}")
        self.edge_label.setText(self._edge_text(self.store.get("edge_window")))

    def _save_samples(self, samples: dict) -> None:
        try:
            CAL_DIR.mkdir(parents=True, exist_ok=True)
            SAMPLES.write_text(
                json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    def _pick_region(self, key: str, slot: RegionSlot, sample: str) -> None:
        """انتخاب ناحیهٔ هر بخش (x2، نمودار ۶ ضریب، نمودار رنگ‌ها) با کشیدن کادر."""
        if self.engine is not None:
            self.message.setText("اول STOP کنید، بعد ناحیه را انتخاب کنید")
            return
        self.picker = RegionPicker()
        self.picker.picked.connect(
            lambda rect, picker=self.picker: self._save_region(
                key, slot, sample, rect, picker._virtual_origin
            )
        )
        self.picker.show()
        self.message.setText("کادر ناحیه را بکشید — Esc برای لغو")

    def _save_region(self, key: str, slot, sample: str, rect, origin=None) -> None:
        self.picker = None
        # RegionPicker.picked already emits desktop coordinates.
        region = {
            "monitor": 1,
            "x": int(rect.x()),
            "y": int(rect.y()),
            "width": int(rect.width()),
            "height": int(rect.height()),
        }
        region = monitor_local(region, self.grabber.monitors())
        self.store.set(key, region)
        if key == 'history_region':
            self.store.set('history_scan_region', None)
        if key == 'bet_button_region':
            self.store.set(f'mode_regions.{self.mode}.bet_button_region', region)
        self.store.save()
        slot.set_region(region)
        try:
            CAL_DIR.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(CAL_DIR / sample), self.grabber.grab(region))
        except Exception as exc:
            self.message.setText(f"ثبت شد، ولی عکس گرفته نشد: {exc}")
            return
        self.message.setText(
            f"{slot.name}: {region['width']}×{region['height']} @ "
            f"{region['x']},{region['y']}"
        )

    def pick_x2(self) -> None:
        self._pick_region("x2_region", self.x2_slot, "x2.png")

    def pick_bet_button(self) -> None:
        self._pick_region("bet_button_region", self.bet_button_slot, "bet_button.png")

    def pick_amount_region(self) -> None:
        self._pick_region(f"mode_regions.{self.mode}.amount_region",
                          self.amount_slot, "amount.png")

    def _base_stake_value(self) -> float:
        try:
            return max(0.0, float(self.store.get(f"base_stakes.{self.mode}")))
        except (TypeError, ValueError):
            return 0.0

    def _on_stake_changed(self, value: float) -> None:
        if value <= 0:
            self.store.set(f"base_stakes.{self.mode}", None)
            self.message.setText("مبلغ پایه پاک شد؛ در شروع از سایت خوانده می‌شود")
        else:
            text = f"{value:.8f}".rstrip("0").rstrip(".")
            self.store.set(f"base_stakes.{self.mode}", text)
            self.message.setText(f"مبلغ پایه: {text}")
        self.store.save()
        self._update_classic_ladder_hint()

    def pick_history(self) -> None:
        self._pick_region("history_region", self.history_slot, "history.png")

    def pick_colors(self) -> None:
        self._pick_region("colors_region", self.colors_slot, "colors.png")

    def pick_bet_point(self, color: str) -> None:
        """Set one live bet click point by user-selected screen coordinates."""
        if self.engine is not None:
            self.message.setText("اول STOP کنید، بعد محل کلیک را انتخاب کنید")
            return
        self.picker = RegionPicker()
        self.picker.setToolTip(f"یک کادر کوچک روی دکمهٔ شرط {COLOR_FA[color]} بکشید")
        self.picker.picked.connect(
            lambda rect, picker=self.picker: self._save_bet_point(
                color, rect, picker._virtual_origin
            )
        )
        self.picker.show()
        self.picker.raise_()
        self.picker.activateWindow()
        self.message.setText(f"کادر کوچکی روی دکمهٔ شرط {COLOR_FA[color]} بکشید")

    def _save_bet_point(self, color: str, rect, origin=None) -> None:
        # RegionPicker.picked already emits desktop coordinates.
        center = rect.center()
        monitors = self.grabber.monitors()
        monitor = next(
            (i for i, info in enumerate(monitors[1:], start=1)
             if info["left"] <= center.x() < info["left"] + info["width"]
             and info["top"] <= center.y() < info["top"] + info["height"]),
            None,
        )
        if monitor is None:
            self.message.setText("نقطه بیرون از نمایشگرهای قابل‌دسترسی است")
            self.picker = None
            return
        if monitor > 0:
            info = monitors[monitor]
            point = [int(center.x() - info["left"]), int(center.y() - info["top"])]
        else:
            point = [int(center.x() - monitors[0].get("left", 0)), int(center.y() - monitors[0].get("top", 0))]
        points = self.store.get("bet_points", {}) or {}
        points[color] = point
        self.store.set("bet_point_monitor", monitor)
        self.store.set("bet_points", points)
        self.store.save()
        if color in self.point_buttons:
            self.point_buttons[color].setText(f"{COLOR_FA[color]}: {point[0]},{point[1]}")
        self.picker = None
        self.message.setText(f"محل کلیک {COLOR_FA[color]} ذخیره شد: {center.x()}, {center.y()}")


    def _edge_text(self, box) -> str:
        if not isinstance(box, dict) or int(box.get("width") or 0) <= 0:
            return "ذخیره نشده"
        return (f"{int(box['width'])}×{int(box['height'])} @ "
                f"{int(box['x'])},{int(box['y'])}")

    def save_edge_window(self) -> None:
        """جای فعلی پنجرهٔ Edge را ملاک اجراهای بعدی می‌کند."""
        box = capture_game_window()
        if not box:
            self.message.setText("پنجرهٔ Nanogames در Edge پیدا نشد")
            return
        self.store.set("edge_window", box)
        self.store.save()
        self.edge_label.setText(self._edge_text(box))
        self.message.setText("جای پنجرهٔ Edge ذخیره شد")

    def _save_calibration_source(self, key: str, region: dict) -> None:
        """Record which result_region a state template was captured with."""
        try:
            meta = json.loads(CAL_META.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        meta[key] = {name: int(region.get(name, 0))
                     for name in ("x", "y", "width", "height")}
        try:
            CAL_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        except Exception:
            pass

    def calibrate(self, key: str) -> None:
        if self.engine is not None:
            self.message.setText("اول STOP کنید، بعد کالیبره")
            return
        self.message.setText(f"کالیبره کردن {SLOT_NAMES[key]} …")
        self.repaint()
        try:
            region = self.store.get("result_region") or {}
            img = self.grabber.grab(region)
            CAL_DIR.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(CAL_DIR / f"{key}.png"), img)
            self._save_calibration_source(key, region)
            if self.reader is None:
                self.reader = Reader()
            text, _scores = self.reader.read(img)
            value = parse_multiplier(text)
            self.slots[key].set_done(True, value)
            try:
                samples = json.loads(SAMPLES.read_text(encoding="utf-8"))
            except Exception:
                samples = {}
            samples[key] = value
            self._save_samples(samples)
            tail = f" — ضریب {value:.2f}" if value else ""
            self.message.setText(f"کالیبره شد: {SLOT_NAMES[key]}{tail}")
        except Exception as exc:
            self.message.setText(f"کالیبراسیون ناموفق: {exc}")

    # ── اجرا ─────────────────────────────────────────────────────────────
    def toggle_run(self) -> None:
        if self.engine is not None:
            self._stop_run()
        else:
            self._start_run()

    def fix_screen(self) -> None:
        if self.engine is None and self.picker is None:
            self._start_run(fix_only=True)

    def _screen_fixed(self, message) -> None:
        self._load_samples()
        self.message.setText(message)

    def _start_run(self, *, fix_only=False) -> None:
        if self.picker is not None:
            return
        if not fix_only and self.mode == "classic" and not self._on_classic_recovery_changed():
            return
        self.engine = Engine(self.store, self.mode, auto_fix=True, fix_only=fix_only)
        self.engine.reading.connect(self._on_reading)
        self.engine.round_result.connect(self._on_result)
        self.engine.decision.connect(self._on_decision)
        self.engine.message.connect(self._on_message)
        self.engine.history_seen.connect(self._on_history)
        self.engine.screen_fixed.connect(self._screen_fixed)
        self.engine.finished.connect(self._engine_finished)
        self.auto_fix_button.setEnabled(False)
        if fix_only:
            self.auto_fix_button.setText("در حال فیکس صفحه…")
        self.start.setEnabled(not fix_only)
        if not fix_only:
            self.start.setText("STOP")
            self.start.set_running(True)
        self.state.setText("فیکس صفحه" if fix_only else "در حال آماده‌سازی")
        self.message.setText("در حال پیدا کردن بخش‌های بازی در Edge")
        self.engine.start()

    def _engine_finished(self) -> None:
        if self.sender() is not self.engine:
            return
        limit = self.engine.restart_limit
        if limit:
            # Keep the finished engine until expiry so STOP and the mode guards
            # continue to work throughout the pause.
            self._restart_at = time.monotonic() + 15 * 60
            self.state.setText("مکث حد سود" if limit == "take_profit" else "مکث حد ضرر")
            self._restart_timer.start()
            self._restart_tick()
            return
        self._finish_run()

    def _restart_tick(self) -> None:
        if self._restart_at is None:
            return
        remaining = self._restart_at - time.monotonic()
        if remaining <= 0:
            self._finish_run()
            self._start_run()
            return
        minutes, seconds = divmod(math.ceil(remaining), 60)
        self.message.setText(f"شروع خودکار تا {minutes:02d}:{seconds:02d} · لغو با STOP")

    def _finish_run(self) -> None:
        self._restart_timer.stop()
        self._restart_at = None
        fixed_only = self.engine.fix_only
        self.engine.deleteLater()
        self.engine = None
        self.start.setText("START")
        self.start.setEnabled(True)
        self.start.set_running(False)
        self.auto_fix_button.setEnabled(True)
        self.auto_fix_button.setText("فیکس صفحه خودکار")
        self.state.setText("آماده" if fixed_only else "پایان اجرا")

    def _stop_run(self) -> None:
        if self._restart_at is not None:
            self._finish_run()
            self.message.setText("شروع خودکار لغو شد")
            return
        if self.engine is not None:
            self.engine.stop()
            self.start.setEnabled(False)
            self.message.setText("در حال توقف؛ منتظر پایان خواندن تصویر")

    def closeEvent(self, event):  # noqa: N802
        self._restart_timer.stop()
        self._restart_at = None
        try:
            geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.store.set("window_geometry", geometry)
            self.store.save()
        except Exception:
            pass
        if self.engine is not None:
            self.engine.stop()
            self.engine.wait()
            self.engine.deleteLater()
            self.engine = None
        super().closeEvent(event)

    # ── نمایشگر ──────────────────────────────────────────────────────────
    def _on_reading(self, value: float, state: str) -> None:
        self.state.setText(STATE_TEXT.get(state, state))
        if value:
            self.multiplier.setText(f"{value:.2f}×")
        elif state in ("searching", "bang", "won"):
            self.multiplier.setText("—")

    def _on_history(self, pairs) -> None:
        if not pairs:
            self.history.setText("نمونه‌های تاریخچه: —")
            return
        text = " · ".join(f"{float(value):.2f}×" for value, _color in pairs)
        self.history.setText(f"نمونه‌های تاریخچه: {text}")

    def _on_result(self, value: float, color: str) -> None:
        self.dots.append(color)
        self.message.setText(f"نتیجه {value:.2f} — {COLOR_FA.get(color, color)}")

    def _on_decision(self, title: str, color: str, target: float) -> None:
        self.message.setText(
            f"{title} ← {COLOR_FA.get(color, color)} · کش‌اوت {target:.2f}"
        )

    def _on_message(self, text: str) -> None:
        self.message.setText(text)
