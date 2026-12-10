"""پوستهٔ تیرهٔ گرم با کنتراست خوانا و تأکید مسی ملایم."""

MAROON = "#8B5037"
MAROON_DEEP = "#3B251C"
MAROON_SOFT = "#C07B58"
MAROON_LINE = "#62412F"
BLACK = "#100C09"
BLACK_CARD = "#1B1410"
BLACK_ROW = "#261B15"
WHITE = "#FFF4E8"
MUTED = "#D8C3B1"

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
    border: 1px solid {MAROON_LINE};
    border-radius: 14px;
}}
#cardTitle {{ color: {WHITE}; font-size: 13px; font-weight: 700; }}
#cardHint {{ color: {MUTED}; font-size: 11px; }}

#modeTitle {{ font-size: 24px; color: {WHITE}; font-weight: 700; }}
#modeHint {{ color: {MUTED}; font-size: 11px; }}

#ruleName {{ font-size: 14px; color: {WHITE}; font-weight: 700; }}
#ruleHint {{ color: {MUTED}; font-size: 11px; }}
#rowIndex {{ color: {MAROON_SOFT}; font-size: 12px; font-weight: 700; }}

#calSlot {{
    background: {BLACK_ROW};
    border: 1px solid {MAROON_LINE};
    border-radius: 12px;
}}
#calName {{ font-size: 12px; color: {WHITE}; font-weight: 700; }}
#calTick {{ font-size: 17px; color: #6B4A52; }}
#calTick[done="true"] {{ color: {GREEN}; }}
#calValue {{ color: {MUTED}; font-size: 11px; }}
#calButton {{
    background: transparent;
    border: 1px solid {MAROON_LINE};
    border-radius: 8px;
    font-size: 11px;
    padding: 4px 8px;
    color: {MUTED};
}}
#calButton:hover {{ border-color: {MAROON_SOFT}; color: {WHITE}; }}

#startButton {{
    background: {MAROON};
    border: 1px solid {MAROON_SOFT};
    border-radius: 13px;
    font-size: 20px;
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
#stateBadge {{ color: {MUTED}; font-size: 12px; font-weight: 700; }}
#message {{ color: {MUTED}; font-size: 12px; font-weight: 700; }}
#historyLine {{ color: {MUTED}; font-size: 11px; font-weight: 700; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 14px; margin: 0px; }}
QScrollBar::handle:vertical {{
    background: {MAROON_LINE};
    border: 3px solid transparent;
    border-radius: 7px;
    min-height: 40px;
}}
QScrollBar::handle:vertical:hover {{ background: {MAROON}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""
