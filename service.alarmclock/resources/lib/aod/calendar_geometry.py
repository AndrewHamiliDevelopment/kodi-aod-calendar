"""Control ids, fonts and 1920x1080 geometry of the two calendar views (month and day).

Constants only, no logic: the XML generator (tools/generate_calendar_xml.py), the pure layout maths
(calendar_layout.py) and the Kodi drivers (calendar_views.py) all read this one module, so a change here (the pill
cap of the month view, the number of columns of the day view, the font) is a one-line change that reaches all three.

Layout rules in short:
* Everything lives in group 9200 (visible in calendar mode), inside the root group, so the burn-in shift and the dim
  overlay (9004) apply to it with no extra code.
* The month view and the day view are two sibling groups; the window property `calendar_view` (month|day) picks one.
* Both views are FIXED POOLS of controls generated into aod.xml: a pill is an image control (the rounded texture,
  tinted with the calendar's color) plus a label control on top. Python only repositions, resizes, tints and
  fills them. The pools are bounded (see the caps below), nothing is created at run time.
"""
from __future__ import annotations

from typing import NamedTuple


class Rect(NamedTuple):
    left: int
    top: int
    width: int
    height: int


# --- fonts, text ---------------------------------------------------------------------------------------------------
# Add-on windows use the ACTIVE SKIN's fonts. LibreELEC / Kodi 21 / Estuary: `font10` is the smallest (about 20 px,
# assumed, see docs/spikes.md "device checks needed"); a skin that has no such name falls back to its default font.
FONT_SMALL = "font10"          # pills, day numbers, +N, hour labels, week numbers, weekday names, color key
FONT_TITLE = "font60"          # the month name
FONT_TIME = "font45"           # the clock
FONT_INFO = "font37"           # date, next alarm
CHAR_PX = 11                   # assumed average advance of FONT_SMALL (a conservative estimate used to truncate text)
PAD_X = 8                      # text inset inside a pill, each side
LINE_H = 24                    # height of a one-line label of FONT_SMALL

SAFE_LEFT, SAFE_TOP, SAFE_RIGHT, SAFE_BOTTOM = 96, 54, 1824, 1026

# --- the pill texture -----------------------------------------------------------------------------------------------
PILL_FILE = "pill.png"         # resources/skins/Default/media/pill.png (tools/generate_pill.py)
PILL_SIZE = 32                 # the texture is PILL_SIZE x PILL_SIZE, white, with rounded corners
PILL_RADIUS = 10               # corner radius in texture pixels = the <texture border="..."> value (not stretched)

# --- colors (AARRGGBB) -----------------------------------------------------------------------------------------------
WHITE = "FFFFFFFF"
SOFT = "CCFFFFFF"
GREY = "88FFFFFF"
INVISIBLE = "00FFFFFF"         # the XML default of every pill image: nothing is drawn until Python tints it
BOX_TINT = "14FFFFFF"          # a day box of the month view
HIGHLIGHT_TINT = "40FFFFFF"    # today's box
MARKER_TINT = "FFFFB000"       # the alarm-day marker (amber, reserved: no calendar color may be this)
LINE_TINT = "26FFFFFF"         # an hour line of the day view
NOW_TINT = "FFFF5252"          # the "now" line of the day view

# --- ids -----------------------------------------------------------------------------------------------------------------
ID_GROUP = 9200
ID_MONTH_GROUP = 9201
ID_DAY_GROUP = 9202

# month view
M_TITLE, M_TIME, M_DATE, M_NEXT = 9210, 9211, 9212, 9213
M_WEEKDAY_FIRST = 9214                  # 7
M_WEEK_FIRST = 9221                     # 6
M_TODAY = 9227
M_KEY_IMG_FIRST, M_KEY_LBL_FIRST = 9230, 9240          # 8 each
M_BOX_FIRST = 9500                      # 42 each of the next four blocks
M_NUM_FIRST = 9550
M_PLUS_FIRST = 9600
M_MARK_FIRST = 9650
M_PILL_IMG_FIRST = 10100                # MONTH_CAP per cell (room for up to 5: 210 ids)
M_PILL_LBL_FIRST = 10400

# day view
D_TIME, D_DATE, D_NEXT, D_NOW = 9250, 9251, 9252, 9253
D_ALLDAY_IMG_FIRST, D_ALLDAY_LBL_FIRST, D_ALLDAY_MORE = 9260, 9270, 9278      # 8 each, then the +N label
D_LINE_FIRST, D_HOUR_FIRST = 9280, 9292                # 12 each
D_MORE_FIRST = 9304                                    # 13
D_PILL_IMG_FIRST, D_PILL_LBL_FIRST = 9320, 9350        # DAY_POOL each (at most 30)
D_KEY_IMG_FIRST, D_KEY_LBL_FIRST = 9380, 9388          # 8 each

# --- the month view --------------------------------------------------------------------------------------------------------
COLUMNS, ROWS = 7, 6
CELLS = COLUMNS * ROWS
MONTH_CAP = 3                           # pills shown per day, more events become "+N" (1..5)
GRID_LEFT, CELL_WIDTH = 144, 240        # 144 + 7 * 240 = 1824, the right edge of the safe area
GRID_TOP, ROW_PITCH, CELL_HEIGHT = 184, 116, 112
BOX_INSET = 2                           # the box is CELL_WIDTH - 2 * BOX_INSET wide
NUM_HEIGHT = 26                         # the day number / "+N" line at the top of a cell
PILL_GAP = 2
PILL_INSET_X = 4
MONTH_PILL_H = (CELL_HEIGHT - NUM_HEIGHT - 2) // MONTH_CAP - PILL_GAP        # 26 for a cap of 3
WEEK_LEFT, WEEK_WIDTH = 96, 44
WEEKDAY_TOP, WEEKDAY_HEIGHT = 148, 30
MARKER_DX, MARKER_DY, MARKER_SIZE = 40, 8, 10
PLUS_WIDTH = 64

M_TITLE_RECT = Rect(96, 54, 760, 70)
M_NEXT_RECT = Rect(900, 60, 500, 40)
M_TIME_RECT = Rect(1424, 54, 400, 52)
M_DATE_RECT = Rect(1024, 104, 800, 40)

# --- the day view ------------------------------------------------------------------------------------------------------------
D_TIME_RECT = Rect(96, 54, 330, 52)
D_DATE_RECT = Rect(440, 54, 780, 52)
D_NEXT_RECT = Rect(1224, 54, 600, 52)

ALLDAY_TOP, ALLDAY_HEIGHT = 116, 26
ALLDAY_LEFT, ALLDAY_WIDTH = 96, 1728
ALLDAY_MAX = 8                          # pills in the row, more become "+N"
ALLDAY_MORE_WIDTH = 70
ALLDAY_MAX_CHARS = 28
ROW_GAP = 8                             # between pills of a row (all-day row, color key)

WINDOW_MINUTES = 720                    # the timeline shows 12 hours ...
WINDOW_BEFORE = 60                      # ... starting one hour before now
PX_PER_MINUTE = 1                       # so the timeline is 720 px high
TL_TOP = 156
TL_BOTTOM = TL_TOP + WINDOW_MINUTES * PX_PER_MINUTE
HOUR_LABELS = 12                        # hour marks in a 12 hour window (13 would need a mark at both ends)
HOUR_LABEL_LEFT, HOUR_LABEL_WIDTH = 96, 80
LINE_LEFT = 184
PILLS_LEFT = 192
MORE_WIDTH = 64                         # the "+N" strip at the right end of the timeline
PILLS_RIGHT = SAFE_RIGHT - MORE_WIDTH
PILLS_WIDTH = PILLS_RIGHT - PILLS_LEFT
MORE_LABELS = 13                        # one per hour band the window touches
DAY_COLUMNS = 3                         # overlapping events side by side, more become "+N"
COLUMN_GAP = 4
MIN_PILL_MINUTES = 28                   # shortest pill: fits one line of FONT_SMALL
DAY_POOL = 30                           # timed pills drawn at most (extra ones count into "+N")
NOW_HEIGHT = 3

# --- the color key (both views) ------------------------------------------------------------------------------------------------
KEY_TOP, KEY_HEIGHT = 890, 26
KEY_LEFT, KEY_WIDTH = 96, 1728
KEY_MAX = 8                             # config.MAX_FEEDS
KEY_MAX_CHARS = 24

assert 1 <= MONTH_CAP <= 5
assert DAY_POOL <= 30 and HOUR_LABELS <= 12 and MORE_LABELS <= 13
assert GRID_LEFT + COLUMNS * CELL_WIDTH <= SAFE_RIGHT
assert GRID_TOP + (ROWS - 1) * ROW_PITCH + CELL_HEIGHT < KEY_TOP
