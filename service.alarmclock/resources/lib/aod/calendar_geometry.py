"""Control ids, fonts and 1920x1080 geometry of the three calendar views (month, day and week).

Constants only, no logic: the XML generator (tools/generate_calendar_xml.py), the pure layout maths
(calendar_layout.py) and the Kodi drivers (calendar_views.py) all read this one module, so a change here (the pill
cap of the month view, the number of columns of the day view, the font) is a one-line change that reaches all three.

Layout rules in short:
* Everything lives in group 9200 (visible in calendar mode), inside the root group, so the burn-in shift and the dim
  overlay (9004) apply to it with no extra code.
* The month, day and week views are three sibling groups; the window property `calendar_view` (month|day|week) picks one.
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
TEXT_NUDGE_Y = 2               # a pill's label sits this many px higher than centred: room under descenders (y, g, p)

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
# Lines and labels of the day and week time grid. Everything sits under the AOD dim overlay (a black image of alpha
# `dim`), so what reaches the eye is `alpha * 255 * (1 - dim)` per channel on a black background (calendar_layout.shown_level):
# at dim 0.6 the hour line 50FFFFFF shows as RGB 32, the half-hour line 30FFFFFF as RGB 19 (1.2.0: 15 and 10, which the
# device screenshot proved too faint), the hour label CCFFFFFF as 82 and the :30 label A0FFFFFF as 64.
LINE_TINT = "50FFFFFF"         # an hour line (:00) of the day and week views
HALF_LINE_TINT = "30FFFFFF"    # the half-hour line (:30): clearly visible, but fainter than the hour line
HALF_LABEL_COLOR = "A0FFFFFF"  # the :30 label: about 78 % of the hour label's brightness (SOFT, CC)
NOW_TINT = "FFFF5252"          # the "now" line of the day view

# --- ids -----------------------------------------------------------------------------------------------------------------
ID_GROUP = 9200
ID_MONTH_GROUP = 9201
ID_DAY_GROUP = 9202
ID_WEEK_GROUP = 9203
# the view-switch hint (1.2.3): ONE group shared by the three views, a sibling of theirs inside group 9200 (so it is shown in
# calendar mode only and shifted and dimmed with the rest), shown while the window property HINT_PROPERTY is not empty
ID_HINT_GROUP, ID_HINT_BG, ID_HINT = 9204, 9205, 9206
HINT_PROPERTY = "calendar_hint"         # set to "Day", "Week" or "Month" by CalendarMode for HINT_SECONDS, then ""
HINT_SECONDS = 2.0

# month view
M_TITLE, M_TIME, M_DATE, M_NEXT = 9210, 9211, 9212, 9213
M_WEEKDAY_FIRST = 9214                  # 7
M_WEEK_FIRST = 9221                     # 6
M_TODAY = 9227
M_KEY_IMG_FIRST, M_KEY_LBL_FIRST = 9230, 9240          # 8 each
M_STAMP = 9248                          # "Updated 09:29" under the grid, right end of the color key row (9249 is free)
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
D_STAMP = 9396                                         # the "Updated" label (9397-9399 are free, 9400-9403 are the music band)
D_HALF_FIRST = 9700                                    # 12 half-hour lines (9400-9403 belong to the music band)
D_HALF_LBL_FIRST = 9720                                # 12 half-hour labels (HALF_LABELS)

# --- the month view --------------------------------------------------------------------------------------------------------
COLUMNS, ROWS = 7, 6
CELLS = COLUMNS * ROWS
MONTH_CAP = 3                           # pills shown per day, more events become "+N" (1..5)
GRID_LEFT, CELL_WIDTH = 144, 240        # 144 + 7 * 240 = 1824, the right edge of the safe area
GRID_TOP, ROW_PITCH, CELL_HEIGHT = 182, 118, 114
BOX_INSET = 2                           # the box is CELL_WIDTH - 2 * BOX_INSET wide
NUM_HEIGHT = 20                         # the day number / "+N" line at the top of a cell
PILL_GAP = 2
PILL_INSET_X = 4
MONTH_PILL_H = (CELL_HEIGHT - NUM_HEIGHT + PILL_GAP) // MONTH_CAP - PILL_GAP  # 30 for a cap of 3 (gaps only between pills)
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

ALLDAY_TOP, ALLDAY_HEIGHT = 112, 30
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
HALF_LINES = 12                         # half-hour marks (:30) in a 12 hour window
HALF_LABELS = HALF_LINES                # their labels (the day view always has 30 px per half hour, see HALF_LABEL_MIN_PX)
HALF_LABEL_MIN_PX = 28                  # :30 labels are shown only when a half hour is at least this tall (px)
HOUR_LABEL_LEFT, HOUR_LABEL_WIDTH = 96, 80
LINE_LEFT = 184
PILLS_LEFT = 192
MORE_WIDTH = 64                         # the "+N" strip at the right end of the timeline
PILLS_RIGHT = SAFE_RIGHT - MORE_WIDTH
PILLS_WIDTH = PILLS_RIGHT - PILLS_LEFT
MORE_LABELS = 13                        # one per hour band the window touches
DAY_COLUMNS = 3                         # overlapping events side by side, more become "+N"
COLUMN_GAP = 4
PILL_MIN_H = 30                         # the shortest pill (every view): one line of FONT_SMALL plus 2+ px under descenders
MIN_EXTENT_PX = PILL_MIN_H              # what the shortest timed pill takes on the timeline: back-to-back 30 minute events
                                        # still share one column (a pill that short fills its extent, with no gap)
MIN_PILL_MINUTES = MIN_EXTENT_PX // PX_PER_MINUTE      # the day view's shortest pill, in minutes (30)
DAY_POOL = 30                           # timed pills drawn at most (extra ones count into "+N")
NOW_HEIGHT = 3

# --- the week view -----------------------------------------------------------------------------------------------------------
# Ids 11000-11499 (the other views use 9210-9395, 9500-9711 and 10100-10609; 9000-9199 and 9400-9403 are the window).
W_TIME, W_DATE, W_NEXT, W_NOW, W_TODAY = 11000, 11001, 11002, 11003, 11004
W_HEAD_FIRST = 11010                    # 7 day header labels ("Mon 23")
W_MARK_FIRST = 11020                    # 7 alarm-day markers
W_ALLDAY_IMG_FIRST, W_ALLDAY_LBL_FIRST, W_ALLDAY_MORE_FIRST = 11030, 11040, 11050      # 7 each
W_LINE_FIRST, W_HOUR_FIRST, W_HALF_FIRST = 11060, 11090, 11120    # 25, 25 and 24
W_HALF_LBL_FIRST = 11150                # 13 half-hour labels (WEEK_HALF_LABELS)
W_PILL_IMG_FIRST, W_PILL_LBL_FIRST = 11200, 11300       # WEEK_DAYS * WEEK_DAY_POOL each (56)
W_MORE_FIRST = 11400                    # WEEK_DAYS * WEEK_MORE_PER_DAY (28)
W_KEY_IMG_FIRST, W_KEY_LBL_FIRST = 11440, 11450         # 8 each
W_STAMP = 11458                         # the "Updated" label

WEEK_DAYS = 7
WEEK_DAY_COLUMNS = 2                    # overlapping events side by side in a day column, more become "+N"
WEEK_DAY_POOL = 8                       # timed pills per day (extra ones count into "+N")
WEEK_MORE_PER_DAY = 4                   # "+N" labels per day (hour bands beyond that merge into the last one)
WEEK_HOUR_MARKS = 25                    # a 24 hour range has a line at both ends
WEEK_HALF_MARKS = 24
WEEK_HALF_LABELS = 13                   # at most 13 half hours in a range that still shows :30 labels (12 h, from a :30)
WEEK_GRID_LEFT, WEEK_COL_W = 186, 234   # 186 + 7 * 234 = 1824
WEEK_HEAD_TOP, WEEK_HEAD_H = 114, 30
WEEK_ALLDAY_TOP, WEEK_ALLDAY_H = 148, 30
WEEK_ALLDAY_MAX_CHARS = 24
WEEK_GRID_TOP, WEEK_GRID_BOTTOM = 184, 876       # the grid ends above the color key (890) and the music band (930)
WEEK_GRID_H = WEEK_GRID_BOTTOM - WEEK_GRID_TOP
WEEK_COL_INSET = 2                      # pills stay this far from the column's edges
WEEK_MORE_W = 40                        # the "+N" strip at the right end of a day column that has hidden events
WEEK_MIN_MINUTES = 480                  # the visible range is at least 8 hours ...
WEEK_DEFAULT_RANGE = (8 * 60, 18 * 60)  # ... 08:00-18:00 when the week has no timed events
WEEK_STEP = 30                          # the range is rounded out to the half hour
WEEK_MIN_TITLE_CHARS = 3                # a pill narrower than "hh:mm abc" shows the time only
W_TIME_RECT = Rect(96, 54, 330, 52)
W_DATE_RECT = Rect(440, 54, 780, 52)
W_NEXT_RECT = Rect(1224, 54, 600, 52)
WEEK_MARKER_SIZE = 10

# --- the color key (all views) ------------------------------------------------------------------------------------------------
KEY_TOP, KEY_HEIGHT = 890, 30
KEY_LEFT = 96
# The "Updated 09:29" label shares the key row, right-aligned at the safe edge, and the key gives way to it. The width
# holds the longest text, "Updated Wed 12:29 PM · 8 calendars not updating" (47 characters at CHAR_PX), with a little to spare
# for a longer localized weekday name. A name the key cannot fit is shortened by plan_key, never run into the label.
STAMP_RECT = Rect(1284, KEY_TOP, 540, KEY_HEIGHT)
STAMP_GAP = 16                          # the key ends at least this far before the label's box
KEY_WIDTH = STAMP_RECT.left - STAMP_GAP - KEY_LEFT
STAMP_WARN_COLOR = "FFFF4D4D"           # the "N calendars not updating" part (Kodi [COLOR] markup)
HINT_FONT = FONT_TIME
HINT_RECT = Rect(760, 495, 400, 90)     # a small centred card (screen centre 960,540): clear of the header and the key row
HINT_TINT = "F0303030"                  # the card behind the hint text (the pill texture, tinted)
KEY_MAX = 8                             # config.MAX_FEEDS
KEY_MAX_CHARS = 24

assert 1 <= MONTH_CAP <= 5 and PILL_MIN_H >= 30 and MONTH_PILL_H >= PILL_MIN_H
assert NUM_HEIGHT + MONTH_CAP * MONTH_PILL_H + (MONTH_CAP - 1) * PILL_GAP <= CELL_HEIGHT       # 3 pills fit a cell
assert ALLDAY_HEIGHT >= PILL_MIN_H and WEEK_ALLDAY_H >= PILL_MIN_H and KEY_HEIGHT >= PILL_MIN_H
assert DAY_POOL <= 30 and HOUR_LABELS <= 12 and MORE_LABELS <= 13
assert GRID_LEFT + COLUMNS * CELL_WIDTH <= SAFE_RIGHT
assert GRID_TOP + (ROWS - 1) * ROW_PITCH + CELL_HEIGHT < KEY_TOP
assert WEEK_GRID_LEFT + WEEK_DAYS * WEEK_COL_W <= SAFE_RIGHT and WEEK_GRID_BOTTOM < KEY_TOP
assert KEY_LEFT + KEY_WIDTH + STAMP_GAP <= STAMP_RECT.left and KEY_WIDTH >= KEY_MAX * (6 * CHAR_PX + 2 * PAD_X) + (KEY_MAX - 1) * ROW_GAP
assert STAMP_RECT.left + STAMP_RECT.width <= SAFE_RIGHT and STAMP_RECT.top == KEY_TOP and STAMP_RECT.height == KEY_HEIGHT
assert M_KEY_LBL_FIRST + KEY_MAX <= M_STAMP < D_TIME and D_KEY_LBL_FIRST + KEY_MAX <= D_STAMP < 9400
assert W_KEY_LBL_FIRST + KEY_MAX <= W_STAMP < 11500
assert ID_WEEK_GROUP < ID_HINT_GROUP < ID_HINT_BG < ID_HINT < M_TITLE       # 9204-9206: free ids between the groups and the month view
assert HINT_RECT.left >= SAFE_LEFT and HINT_RECT.left + HINT_RECT.width <= SAFE_RIGHT
assert HINT_RECT.top > WEEK_HEAD_TOP + WEEK_HEAD_H and HINT_RECT.top + HINT_RECT.height < KEY_TOP   # not on the header or the key row
assert HINT_RECT.left * 2 + HINT_RECT.width == 1920 and HINT_RECT.top * 2 + HINT_RECT.height == 1080     # centred
assert HINT_SECONDS > 0
assert WEEK_HEAD_TOP + WEEK_HEAD_H <= WEEK_ALLDAY_TOP and WEEK_ALLDAY_TOP + WEEK_ALLDAY_H <= WEEK_GRID_TOP - 4
assert WEEK_DAY_POOL * WEEK_DAYS <= 56 and WEEK_MORE_PER_DAY * WEEK_DAYS <= 28 and WEEK_HOUR_MARKS <= 25
assert W_LINE_FIRST + WEEK_HOUR_MARKS <= W_HOUR_FIRST and W_HOUR_FIRST + WEEK_HOUR_MARKS <= W_HALF_FIRST
assert W_HALF_FIRST + WEEK_HALF_MARKS <= W_PILL_IMG_FIRST
assert W_PILL_IMG_FIRST + WEEK_DAYS * WEEK_DAY_POOL <= W_PILL_LBL_FIRST
assert W_PILL_LBL_FIRST + WEEK_DAYS * WEEK_DAY_POOL <= W_MORE_FIRST
assert W_MORE_FIRST + WEEK_DAYS * WEEK_MORE_PER_DAY <= W_KEY_IMG_FIRST and W_KEY_IMG_FIRST + KEY_MAX <= W_KEY_LBL_FIRST
assert D_HALF_FIRST + HALF_LINES <= M_PILL_IMG_FIRST and D_HALF_FIRST >= M_MARK_FIRST + CELLS
assert D_HALF_FIRST + HALF_LINES <= D_HALF_LBL_FIRST and D_HALF_LBL_FIRST + HALF_LABELS <= M_PILL_IMG_FIRST
assert W_HALF_FIRST + WEEK_HALF_MARKS <= W_HALF_LBL_FIRST and W_HALF_LBL_FIRST + WEEK_HALF_LABELS <= W_PILL_IMG_FIRST
assert WEEK_MIN_MINUTES % WEEK_STEP == 0 and WEEK_GRID_H >= 24 * LINE_H
