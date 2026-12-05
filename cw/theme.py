"""رنگ‌ها و استایل: زرشکی + مشکی، نوشتهٔ سفیدِ پررنگ."""

MAROON = "#8C1024"
MAROON_DEEP = "#4A0710"
MAROON_SOFT = "#B7253F"
MAROON_LINE = "#5F0C1A"
BLACK = "#080506"
BLACK_CARD = "#120A0C"
BLACK_ROW = "#190D11"
WHITE = "#FFFFFF"
MUTED = "#E7D6DA"

GREEN = "#31C46F"
RED = "#E8455F"
YELLOW = "#F2C14E"

QSS = f"""
QWidget {{
    font-family: "Segoe UI", "Tahoma";
    font-weight: bold;
    color: {WHITE};
}}
#root {{ background: {BLACK}; }}
#body {{ background: transparent; }}

#card {{
    background: {BLACK_CARD};
    border: 1px solid {MAROON_LINE};
    border-radius: 14px;
}}
#cardTitle {{ color: {MUTED}; font-size: 12px; }}
#cardHint {{ color: {MUTED}; font-size: 10px; }}

#modeTitle {{ font-size: 22px; color: {WHITE}; }}
#modeHint {{ color: {MUTED}; font-size: 10px; }}

#ruleName {{ font-size: 13px; color: {WHITE}; }}
#ruleHint {{ color: {MUTED}; font-size: 10px; }}
#rowIndex {{ color: {MAROON_SOFT}; font-size: 11px; }}

#calSlot {{
    background: {BLACK_ROW};
    border: 1px solid {MAROON_LINE};
    border-radius: 12px;
}}
#calName {{ font-size: 11px; color: {WHITE}; }}
#calTick {{ font-size: 17px; color: #6B4A52; }}
#calTick[done="true"] {{ color: {GREEN}; }}
#calValue {{ color: {MUTED}; font-size: 10px; }}
#calButton {{
    background: transparent;
    border: 1px solid {MAROON_LINE};
    border-radius: 8px;
    font-size: 10px;
    padding: 4px 8px;
    color: {MUTED};
}}
#calButton:hover {{ border-color: {MAROON_SOFT}; color: {WHITE}; }}

#startButton {{
    background: {MAROON};
    border: 1px solid {MAROON_SOFT};
    border-radius: 13px;
    font-size: 18px;
    padding: 14px;
    color: {WHITE};
}}
#startButton:hover {{ background: {MAROON_SOFT}; }}
#startButton[running="true"] {{
    background: {BLACK_CARD};
    border: 1px solid {MAROON_SOFT};
    color: {MAROON_SOFT};
}}

#monitor {{
    background: #050303;
    border: 1px solid {MAROON_LINE};
    border-radius: 14px;
}}
#multiplier {{ font-size: 36px; color: {WHITE}; }}
#stateBadge {{ color: {MUTED}; font-size: 11px; }}
#message {{ color: {MUTED}; font-size: 10px; }}
#historyLine {{ color: {MUTED}; font-size: 10px; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0px; }}
QScrollBar::handle:vertical {{
    background: {MAROON_LINE};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: {MAROON}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""
