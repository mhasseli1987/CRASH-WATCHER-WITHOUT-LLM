"""Offline manual simulation. Stakes are multiples of one base unit."""
import random

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QSpinBox, QVBoxLayout,
)

from .glass import GlassButton


def targets(count, previous=()):
    values = []
    for i in range(count):
        choices = set(range(120, 132))
        if i < len(previous):
            choices.discard(previous[i])
        if values:
            choices.discard(values[-1])
        values.append(random.choice(tuple(choices)))
    return values


class Simulation(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("شبیه‌ساز آفلاین")
        self.resize(490, 420)
        self.setLayoutDirection(Qt.RightToLeft)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.count = QSpinBox()
        self.count.setRange(1, 10000)
        self.count.setValue(5)
        self.limit = QSpinBox()
        self.limit.setRange(0, 1000)
        form.addRow("تعداد دست در چرخه", self.count)
        form.addRow("حداکثر دوبل پیاپی", self.limit)
        layout.addLayout(form)
        reset = QPushButton("اعمال تنظیمات و شروع از ابتدا")
        reset.clicked.connect(self.reset)
        layout.addWidget(reset)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLayoutDirection(Qt.LeftToRight)
        layout.addWidget(self.preview)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        for label, won in [("برد فرضی", True), ("باخت فرضی", False)]:
            button = GlassButton(label)
            button.setMinimumHeight(36)
            button.clicked.connect(lambda checked=False, result=won: self.record(result))
            buttons.addWidget(button)
        layout.addLayout(buttons)
        layout.addWidget(QLabel("هر واحد برابر مبلغ پایه است. دوبل جبران ضرر را تضمین نمی‌کند."))
        self.values = []
        self.reset()

    def reset(self):
        self.cap = self.limit.value()
        self.depth = self.cycle = 0
        self.new_cycle(self.count.value())

    def new_cycle(self, count):
        self.values = targets(count, self.values)
        self.cycle += 1
        self.index = 0
        self.preview.setPlainText("   |   ".join(
            f"{i}.  {v / 100:.2f}×" for i, v in enumerate(self.values, 1)
        ))
        self.refresh()

    def record(self, won):
        self.depth = 0 if won or self.depth >= self.cap else self.depth + 1
        self.index += 1
        if self.index == len(self.values):
            self.new_cycle(len(self.values))
        else:
            self.refresh()

    def refresh(self):
        self.status.setText(
            f"چرخه {self.cycle}    دست {self.index + 1}    ضریب {self.values[self.index]/100:.2f}\n"
            f"دوبل {self.depth} از {self.cap}    مبلغ {2 ** self.depth} واحد"
        )
