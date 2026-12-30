"""?????? ????? ??? ?? ??????? ????? ? ????? ???/????????? ????."""

ACCENT = "#2F7DF6"
ACCENT_DEEP = "#12234A"
ACCENT_SOFT = "#7CC4FF"
ACCENT_LINE = "#24406E"
BLACK = "#070C16"
BLACK_CARD = "#0D1526"
BLACK_ROW = "#14213A"
WHITE = "#F2F7FF"
MUTED = "#AEC0DC"

GREEN = "#31C46F"
RED = "#E8455F"
YELLOW = "#F2C14E"

QSS = f"""
QWidget {{
    font-family: "Segoe UI", "Tahoma";
    font-weight: 600;
    color: {WHITE};
}}
#root {{ background: {BLACK}; }}
#body {{ background: transparent; }}

#card {{
    background: {BLACK_CARD};
    border: 1px solid {ACCENT_LINE};
    border-radius: 14px;
}}
#cardTitle {{ color: {WHITE}; font-size: 13px; font-weight: 700; }}
#cardHint {{ color: {MUTED}; font-size: 11px; }}

#modeTitle {{ font-size: 24px; color: {WHITE}; font-weight: 700; }}
#modeHint {{ color: {MUTED}; font-size: 11px; }}

#ruleName {{ font-size: 14px; color: {WHITE}; font-weight: 700; }}
#ruleHint {{ color: {MUTED}; font-size: 11px; }}
#rowIndex {{ color: {ACCENT_SOFT}; font-size: 12px; font-weight: 700; }}

#calSlot {{
    background: {BLACK_ROW};
    border: 1px solid {ACCENT_LINE};
    border-radius: 12px;
}}
#calName {{ font-size: 12px; color: {WHITE}; font-weight: 700; }}
#calTick {{ font-size: 17px; color: #3B4F73; }}
#calTick[done="true"] {{ color: {GREEN}; }}
#calValue {{ color: {MUTED}; font-size: 11px; }}
#calButton {{
    background: transparent;
    border: 1px solid {ACCENT_LINE};
    border-radius: 8px;
    font-size: 11px;
    padding: 4px 8px;
    color: {MUTED};
}}
#calButton:hover {{ border-color: {ACCENT_SOFT}; color: {WHITE}; }}

#startButton {{
    background: {ACCENT};
    border: 1px solid {ACCENT_SOFT};
    border-radius: 13px;
    font-size: 20px;
    padding: 14px;
    color: {WHITE};
}}
#startButton:hover {{ background: {ACCENT_SOFT}; }}
#startButton[running="true"] {{
    background: {BLACK_CARD};
    border: 1px solid {ACCENT_SOFT};
    color: {ACCENT_SOFT};
}}

#monitor {{
    background: #040810;
    border: 1px solid {ACCENT_LINE};
    border-radius: 14px;
}}
#multiplier {{ font-size: 36px; color: {WHITE}; }}
#stateBadge {{ color: {MUTED}; font-size: 12px; font-weight: 700; }}
#message {{ color: {MUTED}; font-size: 12px; font-weight: 700; }}
#historyLine {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}


QDialog {{
    background: {BLACK};
}}
QSpinBox, QDoubleSpinBox, QLineEdit, QComboBox {{
    background: {BLACK_ROW};
    border: 1px solid {ACCENT_LINE};
    border-radius: 9px;
    padding: 5px 9px;
    color: {WHITE};
    selection-background-color: {ACCENT};
    min-height: 20px;
}}
QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QComboBox:focus {{
    border: 1px solid {ACCENT_SOFT};
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    width: 16px;
    background: transparent;
    border: none;
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background: {BLACK_CARD};
    border: 1px solid {ACCENT_LINE};
    selection-background-color: {ACCENT_DEEP};
    color: {WHITE};
    outline: none;
}}
QPlainTextEdit {{
    background: {BLACK_CARD};
    border: 1px solid {ACCENT_LINE};
    border-radius: 10px;
    padding: 8px;
    color: {WHITE};
}}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 14px; margin: 0px; }}
QScrollBar::handle:vertical {{
    background: {ACCENT_LINE};
    border: 3px solid transparent;
    border-radius: 7px;
    min-height: 40px;
}}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""
