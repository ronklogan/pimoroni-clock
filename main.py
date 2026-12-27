# ICON schedule
# NAME Bedroom Clock
# DESC Bedroom clock

import boot  # first: installs a waiting update, or rolls back a bad one
import math
from array import array
import asyncio
import alexa
import config
import sys
import time
import machine
import moon
import net
import network
import settings_menu
import timezone
import tz_picker
import ui
import update
import wifi_setup
from presto import Presto
from touch import Button
from picovector import ANTIALIAS_BEST, PicoVector, Transform

FRAME_MS = 50      # target time per frame of the clock face
TOUCH_MS = 20      # how often touches are read
PADDING = 10
COLON_PADDING = 25

DIMMED_VALUE = 0.4

SHADOW_VALUE = 0.3
SHADOW_OFFSET = 5

MONTHS = ('', 'JANUARY', 'FEBRUARY', 'MARCH', 'APRIL', 'MAY', 'JUNE', 'JULY',
          'AUGUST', 'SEPTEMBER', 'OCTOBER', 'NOVEMBER', 'DECEMBER')
WEEKDAYS = ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY')
COLON_TEXT = ":"

BLACK_COLOR = (0.0, 0.0, 0.0)
WHITE_COLOR = (0.0, 0.0, 1.0)

RED_COLOR = (0.0, 1.0, 1.0)
AMBER_COLOR = (0.125, 1.0, 1.0)
GREEN_COLOR = (0.33, 1.0, 1.0)
BLUE_COLOR = (0.66, 1.0, 1.0)

COLORS = (AMBER_COLOR, RED_COLOR, GREEN_COLOR, BLUE_COLOR)
COLOR_COUNT = len(COLORS)

# Setup for the Presto display
presto = Presto(ambient_light=False, full_res=True)
touch = presto.touch
display = presto.display

# One PicoVector per font and size, each loaded once: set_font() reads the
# font file from flash, far too slow to do on every frame.
LABEL_POINTS = 40   # date panel: weekday and month names ("WEDNESDAY" is 196 px)
DAY_POINTS = 140    # date panel: day of the month
vector = PicoVector(display)        # the time digits and colon
label_vector = PicoVector(display)
day_vector = PicoVector(display)
for v, font, points in ((vector, "OpenSans-ExtraBold.af", 200),
                        (label_vector, "OpenSans-Bold.af", LABEL_POINTS),
                        (day_vector, "OpenSans-ExtraBold.af", DAY_POINTS)):
    v.set_antialiasing(ANTIALIAS_BEST)
    v.set_font(font, points)
    v.set_font_align(0)

presto.set_backlight(0.2)
messages = ui.Screen(presto)  # draws status messages like "Connecting..."

# Time zone and DST rules: picked on screen (first-time setup, then Settings)
# and saved in settings.json. See timezone.py.
tz = timezone.load()

# Re-sync with NTP periodically to correct RTC drift
RESYNC_SECONDS = 6 * 3600   # every 6 hours after a good sync
RETRY_SECONDS = 10 * 60     # retry sooner if a sync fails
next_sync = 0
time_known = False          # True once a sync (or the set-time screen) has set the clock

# set to redraw the whole clock face on the next frame
first_render = True

# Touch gestures:
#  - swipe left from the right edge: next color
#  - swipe right from the left edge: previous color
#  - swipe down from the top edge: Settings menu (Wi-Fi, time zone)
EDGE_ZONE = 80          # a swipe must start within this many px of its edge
SWIPE_DISTANCE = 120    # and travel at least this far, mostly in one direction

# Constants
WIDTH, HEIGHT = display.get_bounds()
CX = WIDTH // 2
CY = HEIGHT // 2

BLACK_PEN = display.create_pen_hsv(*BLACK_COLOR)
WHITE_PEN = display.create_pen_hsv(*WHITE_COLOR)

# states
current_time = (0, 0, 0)
current_day = 0
color_index = 0             # the COLORS preset that edge swipes step from
led_color = (COLORS[0][0], COLORS[0][1], 0.0)
dimmed = False

# Display settings, saved in settings.json under "display". Edge swipes and
# Alexa (see alexa.py) change them.
#   color        (hue, saturation): a COLORS preset or any hue from Alexa
#   power_on     False: Alexa turned the screen off (a touch turns it on)
#   display_mode "AUTO" dims overnight (is_dim_hour); "BRIGHT" and "DIM" stay
#   backlight    screen brightness while on, 0-1
#   hour24       24-hour time
#   moon_south   the moon as seen from the southern hemisphere
#   dim_start, dim_stop   the hours "AUTO" starts and stops dimming, 0-23
# The last four start out as config.py says. Once saved they stay, until
# config.py is changed (saved_option).
DISPLAY_MODES = ("AUTO", "BRIGHT", "DIM")
DEFAULT_BACKLIGHT = 0.2
MIN_BACKLIGHT = 0.02
color = COLORS[0][:2]
power_on = True
display_mode = "AUTO"
backlight = DEFAULT_BACKLIGHT
HOUR_24 = bool(getattr(config, "HOUR_24", False))
MOON_SOUTH = bool(getattr(config, "MOON_SOUTH", False))
DIM_START = getattr(config, "DIM_START", 21)
DIM_STOP = getattr(config, "DIM_STOP", 5)
hour24 = HOUR_24
moon_south = MOON_SOUTH
dim_start = DIM_START
dim_stop = DIM_STOP
voice = None                # the alexa.Alexa, once the clock starts
update_request = None       # an over-the-air update Alexa's shadow asked for

def set_color(hue, sat):
    # pens for the digits, colon and ring, made once per color change
    global color, pen_bright, pen_dimmed, pen_shadow
    color = (hue, sat)
    pen_bright = display.create_pen_hsv(hue, sat, 1.0)
    pen_dimmed = display.create_pen_hsv(hue, sat, DIMMED_VALUE)
    pen_shadow = display.create_pen_hsv(hue, sat, SHADOW_VALUE)

def saved_option(saved, name, default):
    # An option's saved [value, what config.py said at the time], unless
    # config.py (default) has been changed since; then config.py wins
    option = saved.get(name)
    if isinstance(option, list) and len(option) == 2 and option[1] == default:
        return option[0]
    return default

def load_display():
    global power_on, display_mode, backlight, hour24, moon_south, dim_start, dim_stop
    saved = timezone.load_settings().get("display", {})
    try:
        set_color(float(saved["color"][0]), float(saved["color"][1]))
    except (KeyError, TypeError, ValueError, IndexError):
        set_color(*color)
    power_on = saved.get("power", "ON") != "OFF"
    if saved.get("mode") in DISPLAY_MODES:
        display_mode = saved["mode"]
    if isinstance(saved.get("backlight"), (int, float)):
        backlight = min(1.0, max(MIN_BACKLIGHT, saved["backlight"]))
    hour24 = saved_option(saved, "hour24", HOUR_24)
    moon_south = saved_option(saved, "moonSouth", MOON_SOUTH)
    dim_start = saved_option(saved, "dimStart", DIM_START)
    dim_stop = saved_option(saved, "dimStop", DIM_STOP)

def save_display():
    settings = timezone.load_settings()
    settings["display"] = {"color": list(color), "power": "ON" if power_on else "OFF",
                           "mode": display_mode, "backlight": backlight,
                           "hour24": [hour24, HOUR_24],
                           "moonSouth": [moon_south, MOON_SOUTH],
                           "dimStart": [dim_start, DIM_START],
                           "dimStop": [dim_stop, DIM_STOP]}
    timezone.save_settings(settings)

def apply_backlight():
    presto.set_backlight(backlight if power_on else 0)

def display_state():
    # what the clock shows, in alexa.py's shadow fields
    return {"power": "ON" if power_on else "OFF",
            "color": {"hue": round(color[0], 3), "saturation": round(color[1], 3)},
            "displayMode": display_mode, "backlight": round(backlight, 3),
            "hour24": hour24, "moonSouth": moon_south,
            "dimStart": dim_start, "dimStop": dim_stop}

load_display()
presto.set_backlight(backlight)  # on for the setup screens, even if Alexa turned it off

def get_pen():
    return pen_dimmed if dimmed else pen_bright

def get_shadow_pen():
    return pen_shadow

def clear_screen():
    display.set_pen(BLACK_PEN)
    display.clear()
    presto.update()

def show_message(text):
    # centered, in the same font as the Wi-Fi and time zone screens
    messages.message(text)

def online():
    return network.WLAN(network.STA_IF).isconnected()

async def sync_time():
    # Set the RTC (which holds UTC) from an NTP server. True on success.
    # Never raises. Before the clock's tasks start, run it with
    # asyncio.run(sync_time()).
    global next_sync, time_known, first_render
    try:
        # without a network the DNS lookup hangs for a long time, so don't
        # try; sync_due() reconnects in the background
        if not online():
            raise OSError("No Wi-Fi")
        net.set_rtc(await net.ntp_time())
        next_sync = time.time() + RESYNC_SECONDS
        if voice:
            voice.report({"lastSync": alexa.unix_now()})
        if not time_known:
            time_known = True
            first_render = True
        return True
    except Exception as e:
        print("time sync failed:", repr(e))
        next_sync = time.time() + RETRY_SECONDS
        return False

# Startup. Wi-Fi comes first: once the clock is online it can set the time
# and look up its time zone from its IP address (timezone.detect()).
#   First run (no time zone saved yet):
#     online:  the looked-up zone is used, with no time zone screen (change it
#              in Settings). If the lookup fails, a zone must be picked
#              (Cancel is disabled).
#     offline: Wi-Fi was canceled. A zone must be picked, then the date and
#              time are set by hand (set_time_screen, further down).
#   Set up before, but the saved network can't be reached: the Wi-Fi screen,
#   with a Retry button.
#     canceled:          the picker (Cancel keeps the saved zone), then the
#                        date and time.
#     another network:   look the zone up, and open the picker (on the saved
#                        zone) only if the clock seems to have moved.
#     the saved network: straight to the clock.
first_run = not timezone.has_zone()
saved_ssid = wifi_setup.load_credentials()[0]

# Clear the screen and set a message before the network call is made
show_message("Connecting...")

if not wifi_setup.connect():
    # no saved network, or it's out of range / the password changed:
    # let the user pick a network on screen
    # (meanwhile it keeps trying the saved network, and closes if that works)
    if saved_ssid:
        wifi_setup.run(presto, "Not connected: " + wifi_setup.last_error, watch=True)
    else:
        # Nothing saved. A soft reset (e.g. from mpremote) leaves the Wi-Fi
        # chip on the last network; drop it, so the clock doesn't carry on
        # with a network it no longer knows
        network.WLAN(network.STA_IF).disconnect()
        wifi_setup.run(presto, "Pick a network to set the time")

if online():
    show_message("Getting time...")
    asyncio.run(sync_time())
    if first_run or wifi_setup.load_credentials()[0] != saved_ssid:
        show_message("Finding time zone...")
        timezone.maybe_refresh()  # first run: get the newest zone list first
        detected = timezone.detect()
        if first_run and detected:
            timezone.set_zone(detected, timezone.load_zones()["zones"][detected])
        elif first_run:
            tz_picker.run(presto, required=True, hour24=hour24)
        elif detected and detected != timezone.load().zone:
            tz_picker.run(presto, show_time=time_known, hour24=hour24)
else:
    next_sync = 0  # no Wi-Fi yet: sync as soon as the saved network is back
    tz_picker.run(presto, required=first_run, show_time=False)
tz = timezone.load()

def sync_due():
    # True when a time sync is due and the network is up. Doesn't block:
    # while offline it keeps retrying the saved network in the background.
    return time.time() >= next_sync and wifi_setup.check()

clear_screen()

# Make background as a button (so you can tap anywhere), used to switch colors
bg = Button(0, 0, WIDTH, HEIGHT)

_, _, two_digits_width, two_digit_height = vector.measure_text("88")

# Seconds ring: a line around the edge of the screen that starts at 12
# o'clock and goes clockwise once a minute, drawn in one minute and erased
# in the next. The digits keep RING_MARGIN px clear of the screen edge.
RING_INSET = 2      # px from the screen edge
RING_WIDTH = 2
RING_RADIUS = 20  # rounded corners, at the ring's outer edge
# Boxes that get cleared for redrawing stay this far from the screen edge,
# clear of the ring: its rounded corners reach about 10 px in
RING_CLEAR = 10
RING_VALUE = 0.8   # brightness, relative to the digits
RING_MARGIN = 12

# Each quadrant holds two fixed-width digit slots (tens, ones), each half the
# width of "88", with DIGIT_GAP_PIXELS between them. Every digit is centered in
# its own slot, so the hour and minute digits line up vertically whatever their
# individual widths. The gap is made by narrowing the digits slightly, so the
# pair still fits its quadrant.
DIGIT_GAP_PIXELS = 16  # extra on-screen space between the tens and ones slots
TENS_NUDGE_PIXELS = 2  # extra on-screen shift left for the tens digits

# Optical correction per digit, in signed screen pixels from the slot's center
# line (positive = right). Index is the digit: DIGIT_NUDGE_PIXELS[3] moves "3".
DIGIT_NUDGE_PIXELS = (
    0,  # 0
    -17,  # 1
    0,  # 2
    2,  # 3
    -8,  # 4
    5,  # 5
    0,  # 6
    0,  # 7
    3,  # 8
    0,  # 9
)

x_scale = (CX - PADDING - SHADOW_OFFSET - DIGIT_GAP_PIXELS - RING_MARGIN) / two_digits_width
y_scale = (CY - PADDING - SHADOW_OFFSET - RING_MARGIN) / two_digit_height

SLOT_WIDTH = two_digits_width / 2
GAP_WIDTH = DIGIT_GAP_PIXELS / x_scale          # in font units
DIGITS_RIGHT = (WIDTH - RING_MARGIN) / x_scale - SHADOW_OFFSET  # right edge of the ones slot

HOUR_BASELINE = CY
MINUTE_BASELINE = HEIGHT - RING_MARGIN

def digit_x(ch, slot):
    # Font-unit x where draw_digits draws ch's shadow in slot 0 (tens) or
    # 1 (ones), plus the glyph's left bearing. Call with no transform set.
    glyph_x, _, glyph_width, _ = vector.measure_text(ch)
    slot_left = DIGITS_RIGHT - SLOT_WIDTH
    if slot == 0:
        slot_left -= SLOT_WIDTH + GAP_WIDTH
    x = slot_left + (SLOT_WIDTH - glyph_width) / 2 - glyph_x
    nudge = DIGIT_NUDGE_PIXELS[ord(ch) - ord("0")]
    if slot == 0:
        nudge -= TENS_NUDGE_PIXELS
    return int(x + nudge / x_scale), glyph_x  # nudge converted to font units

def box_left(tens_digits):
    # Leftmost screen pixel any possible digit reaches in this quadrant. The
    # main glyph is drawn SHADOW_OFFSET left of its shadow.
    left = WIDTH
    for slot, chars in ((0, tens_digits), (1, "0123456789")):
        for ch in chars:
            x, glyph_x = digit_x(ch, slot)
            left = min(left, (x - SHADOW_OFFSET + glyph_x) * x_scale)
    return int(left) - 1

# Blanking boxes cover every pixel the digits can reach, offsets included.
# The hour's tens digit is 0-2 (in 24-hour time); the minutes' is 0-5.
HOUR_BOX_LEFT = box_left("012")
MINUTE_BOX_LEFT = box_left("012345")

# (x, y, w, h); inside the seconds ring, so clearing a box never cuts it
HOUR_BOX = (HOUR_BOX_LEFT, RING_CLEAR, WIDTH - RING_CLEAR - HOUR_BOX_LEFT, CY - RING_CLEAR)
MINUTE_BOX = (MINUTE_BOX_LEFT, CY, WIDTH - RING_CLEAR - MINUTE_BOX_LEFT, CY - RING_CLEAR)

colon_ink_x, _, colon_width, colon_height = vector.measure_text(COLON_TEXT)
COLON_X = int(CY - colon_width - COLON_PADDING)
COLON_BASELINE = int((CY + MINUTE_BASELINE + colon_height) / 2)
# cleared on every frame, so it stays clear of the moon picture to its left
COLON_BOX_LEFT = int(COLON_X + colon_ink_x) - 6
COLON_BOX = (COLON_BOX_LEFT, CY, MINUTE_BOX_LEFT - COLON_BOX_LEFT, CY - RING_CLEAR)

def draw_digits(digits, baseline):
    # digits is a two-character string; a space leaves that slot empty.
    # Positions are measured before the transform is applied.
    placed = [(ch, digit_x(ch, i)[0]) for i, ch in enumerate(digits) if ch != " "]

    transform = Transform()
    transform.scale(x_scale, y_scale)
    vector.set_transform(transform)
    y = int(baseline / y_scale)

    for ch, x in placed:
        display.set_pen(get_shadow_pen())
        vector.text(ch, x, y)

        display.set_pen(get_pen())
        vector.text(ch, x - SHADOW_OFFSET, y - SHADOW_OFFSET)

    transform.reset()
    vector.set_transform(transform)

def hour_text(hour):
    if hour24:
        return "{:02d}".format(hour)
    return "{:>2}".format((hour % 12) or 12)

def minute_text(minute):
    return "{:02d}".format(minute)

def draw_hour(hour):
    display.set_pen(BLACK_PEN)
    display.rectangle(*HOUR_BOX)
    draw_digits(hour_text(hour), HOUR_BASELINE)

def draw_minute(minute):
    display.set_pen(BLACK_PEN)
    display.rectangle(*MINUTE_BOX)
    draw_digits(minute_text(minute), MINUTE_BASELINE)

# Digits roll when they change: the old one slides up and out of its box
# while the new one slides up into place from below. A digit that doesn't
# change stays put.
#
# Drawing the big digits is slow (about 10 ms each, shadow included), so a
# roll draws them only at its start, before the screen is updated, and copies
# the pixels into memory. Each frame then just slides the changing digit's
# columns up. Where the digit that stays reaches into those columns (the
# digits' shapes can overlap a little), it's filled in behind the sliding one,
# as the clock draws them; the roll's last frame is copied from a full
# drawing of the new digits.
ROLL_MS = 450

FRAME = memoryview(display)       # the framebuffer, RGB565
LINE = len(FRAME) // HEIGHT       # bytes per screen line

@micropython.viper
def _grab(frame, buf, start: int, line: int, words: int, rows: int):
    # copy a rectangle of the framebuffer (rows of `words` 32-bit words, the
    # first at byte `start`) into buf, packed row after row
    f = ptr32(frame)
    b = ptr32(buf)
    at = start >> 2
    step = line >> 2
    j = 0
    r = 0
    while r < rows:
        i = 0
        while i < words:
            b[j] = f[at + i]
            i += 1
            j += 1
        at += step
        r += 1

@micropython.viper
def _slide(frame, old, new, start: int, line: int, words: int, rows: int, d: int):
    # draw the rectangle _grab copied, scrolled up by d rows: old from its row
    # d down, then new from its top (d = rows shows just new)
    f = ptr32(frame)
    o = ptr32(old)
    n = ptr32(new)
    at = start >> 2
    step = line >> 2
    r = 0
    while r < rows:
        src = r + d
        i = 0
        if src < rows:
            k = src * words
            while i < words:
                f[at + i] = o[k + i]
                i += 1
        else:
            k = (src - rows) * words
            while i < words:
                f[at + i] = n[k + i]
                i += 1
        at += step
        r += 1

@micropython.viper
def _grab16(frame, buf, start: int, line: int, pixels: int, rows: int):
    # _grab for any width: rows of `pixels` 16-bit pixels
    f = ptr16(frame)
    b = ptr16(buf)
    at = start >> 1
    step = line >> 1
    j = 0
    r = 0
    while r < rows:
        i = 0
        while i < pixels:
            b[j] = f[at + i]
            i += 1
            j += 1
        at += step
        r += 1

@micropython.viper
def _put16(frame, buf, start: int, line: int, pixels: int, rows: int, behind: int):
    # copy what _grab16 took back to the screen; behind: only into black
    # pixels, so whatever is already drawn stays in front
    f = ptr16(frame)
    b = ptr16(buf)
    at = start >> 1
    step = line >> 1
    j = 0
    r = 0
    while r < rows:
        i = 0
        while i < pixels:
            if not behind or f[at + i] == 0:
                f[at + i] = b[j]
            i += 1
            j += 1
        at += step
        r += 1

_extents = {}  # (ch, slot) -> digit_extent(ch, slot)

def digit_extent(ch, slot):
    # (left, right) screen columns that ch reaches in slot 0 (tens) or 1
    # (ones), shadow included; None for a blank slot
    if ch == " ":
        return None
    key = (ch, slot)
    if key not in _extents:
        x, glyph_x = digit_x(ch, slot)
        width = vector.measure_text(ch)[2]
        # the main glyph is SHADOW_OFFSET left of its shadow
        _extents[key] = ((x - SHADOW_OFFSET + glyph_x) * x_scale, (x + glyph_x + width) * x_scale)
    return _extents[key]

AA_MARGIN = 2  # px of antialiasing beyond a digit's measured shape

class RollStrip:
    # one box's memory for rolling
    def __init__(self, box):
        x, self.y, w, self.rows = box
        # 32-bit copies need even columns: shrink to them (the box's edges
        # are blank margin)
        self.x0, self.x1 = (x + 1) & ~1, (x + w) & ~1
        size = (self.x1 - self.x0) * 2 * self.rows
        # made once, so a roll never waits for memory
        self.old = bytearray(size)    # the sliding columns before
        self.new = bytearray(size)    # and after
        self.keep = bytearray(size)   # the digit that stays, where it overlaps them
        self.final = bytearray(size)  # the same columns in a full drawing of the new digits

    def plan(self, old, new):
        # (x0, x1, overlap): the columns that slide, and (b0, b1), the
        # columns among them that the digit that stays reaches into, or None
        tens, ones = old[0] != new[0], old[1] != new[1]
        if tens == ones:
            return self.x0, self.x1, None  # both change: everything slides
        moving = [e for e in (digit_extent(old[ones], ones), digit_extent(new[ones], ones)) if e]
        staying = digit_extent(new[tens], tens)  # tens is 1 if the tens digit stays
        if ones:
            x0 = max(self.x0, int(min(e[0] for e in moving)) - AA_MARGIN & ~1)
            x1 = self.x1
            reach = staying and min(x1, int(staying[1]) + AA_MARGIN + 1)
            overlap = (x0, reach) if staying and reach > x0 else None
        else:
            x0 = self.x0
            x1 = min(self.x1, int(max(e[1] for e in moving)) + AA_MARGIN + 2 & ~1)
            reach = staying and max(x0, int(staying[0]) - AA_MARGIN)
            overlap = (reach, x1) if staying and reach < x1 else None
        return x0, x1, overlap

ROLL_STRIPS = {HOUR_BOX: RollStrip(HOUR_BOX), MINUTE_BOX: RollStrip(MINUTE_BOX)}

def _draw_box(text, baseline, box):
    display.set_pen(BLACK_PEN)
    display.rectangle(*box)
    draw_digits(text, baseline)

def prepare_roll(changes):
    # changes: [(old text, new text, baseline, box)]. Draws and copies what
    # roll_frame() needs; returns that.
    slides = []
    for old, new, baseline, box in changes:
        strip = ROLL_STRIPS[box]
        x0, x1, overlap = strip.plan(old, new)
        at = strip.y * LINE + x0 * 2
        words = (x1 - x0) // 2
        rows = strip.rows
        # none of this shows until the first frame's screen update
        if overlap is None:
            _grab(FRAME, strip.old, at, LINE, words, rows)  # already on screen
            _draw_box(new, baseline, box)
            _grab(FRAME, strip.new, at, LINE, words, rows)
            band = None
        else:
            # each digit on its own, so the one that stays doesn't slide
            stays = 0 if old[0] == new[0] else 1
            alone = lambda text, slot: text[0] + " " if slot == 0 else " " + text[1]
            b0, b1 = overlap
            band = (strip.y * LINE + b0 * 2, b1 - b0)
            _draw_box(alone(old, 1 - stays), baseline, box)
            _grab(FRAME, strip.old, at, LINE, words, rows)
            _draw_box(alone(new, 1 - stays), baseline, box)
            _grab(FRAME, strip.new, at, LINE, words, rows)
            _draw_box(alone(new, stays), baseline, box)
            _grab16(FRAME, strip.keep, band[0], LINE, band[1], rows)
            _draw_box(new, baseline, box)
            _grab16(FRAME, strip.final, band[0], LINE, band[1], rows)
        slides.append((strip, at, words, band))
    return slides

def roll_frame(slides, t):
    # draw the rolling digits t (0-1) of the way through
    for strip, at, words, band in slides:
        rows = strip.rows
        d = int(rows * t * t * (3 - 2 * t))  # ease in and out
        _slide(FRAME, strip.old, strip.new, at, LINE, words, rows, d)
        if band is not None:
            if t >= 1:
                _put16(FRAME, strip.final, band[0], LINE, band[1], rows, 0)
            else:
                _put16(FRAME, strip.keep, band[0], LINE, band[1], rows, 1)

async def roll(changes, each_frame):
    # changes: [(old text, new text, baseline, box)] for the hours and/or
    # minutes. each_frame() draws whatever else moves (colon, ring) before
    # each screen update.
    slides = prepare_roll(changes)
    start = time.ticks_ms()
    while True:
        t = min(1, time.ticks_diff(time.ticks_ms(), start) / ROLL_MS)
        roll_frame(slides, t)
        each_frame()
        presto.update()
        if t >= 1:
            return  # the last frame is exactly the new digits
        await asyncio.sleep_ms(0)  # let touches and downloads run between frames

# The colon breathes: it fades smoothly down and back up.
BREATH_MS = 4000   # one breath
COLON_MIN = 0.2    # dimmest, as a fraction of full brightness

def draw_colon():
    phase = time.ticks_ms() % BREATH_MS / BREATH_MS
    level = COLON_MIN + (1 - COLON_MIN) * (0.5 + 0.5 * math.cos(2 * math.pi * phase))
    hue, sat = color
    display.set_pen(BLACK_PEN)
    display.rectangle(*COLON_BOX)
    display.set_pen(display.create_pen_hsv(hue, sat, (DIMMED_VALUE if dimmed else 1.0) * level))
    vector.text(COLON_TEXT, COLON_X, COLON_BASELINE)

RING_SHADES = 16  # a corner pixel's coverage, 0 (none) to 16 (all), sets its shade
# The screen shows a pen at half value as much darker than half as bright, so
# shading by coverage alone makes the corners look thinner than the straight
# runs; raising coverage to 1 / RING_GAMMA evens that out.
RING_GAMMA = 2.2

# The ring's path, clockwise from 12 o'clock: straight runs along the sides
# and quarter circles at the corners. Each run is (kind, length, params).
def _ring_runs():
    a, w, r = RING_INSET, RING_WIDTH, RING_RADIUS
    near, far_x, far_y = a + r, WIDTH - a - r, HEIGHT - a - r  # corner centers
    rc = r - w / 2                     # arc radius along the line's middle
    arc = int(math.pi / 2 * rc + 0.5)  # length of each quarter circle

    def corner(cx, cy, angle0):
        # The antialiased pixels of one quarter circle, worked out once here
        # rather than on every draw, step by step along it (`arc` steps):
        # (where, coverage, starts). where: each pixel's index in the
        # framebuffer (16-bit units); coverage (0-RING_SHADES): how many of the
        # pixel's 4 x 4 sample points lie on the line; starts[i]: where step
        # i's pixels begin. The corner's center is on a pixel corner, so the
        # quarter circle meets the straight runs exactly.
        sx = 1 if math.cos(angle0 + math.pi / 4) > 0 else -1  # which quadrant
        sy = 1 if math.sin(angle0 + math.pi / 4) > 0 else -1
        steps = [[] for _ in range(arc)]
        for py in range(r + 1):
            for px in range(r + 1):
                # pixel (px, py) away from the center, into the quadrant
                covered = 0
                for j in range(4):
                    for i in range(4):
                        dist = math.sqrt(((px + (i + 0.5) / 4) ** 2 + (py + (j + 0.5) / 4) ** 2))
                        if r - w <= dist <= r:
                            covered += 1
                if covered:
                    x = cx + px if sx > 0 else cx - px - 1
                    y = cy + py if sy > 0 else cy - py - 1
                    angle = math.atan2(y + 0.5 - cy, x + 0.5 - cx)
                    along = (angle - angle0) % (2 * math.pi) / (math.pi / 2)
                    steps[min(arc - 1, int(along * arc))].append((y * LINE // 2 + x, covered))
        where, coverage, starts = array("i"), bytearray(), array("i", [0])
        for step in steps:
            for at, covered in step:
                where.append(at)
                coverage.append(covered)
            starts.append(len(where))
        return where, coverage, starts

    return (
        ("top", far_x - CX, CX),              # 12 o'clock to the top right
        ("arc", arc, corner(far_x, near, -math.pi / 2)),
        ("right", far_y - near, near),
        ("arc", arc, corner(far_x, far_y, 0)),
        ("bottom", far_x - near, far_x),      # right to left
        ("arc", arc, corner(near, far_y, math.pi / 2)),
        ("left", far_y - near, far_y),        # bottom to top
        ("arc", arc, corner(near, near, math.pi)),
        ("top", CX - near, near),             # top left to 12 o'clock
    )

RING_RUNS = _ring_runs()
RING_LENGTH = sum(n for _, n, _ in RING_RUNS)

def draw_run(kind, n, at, s0, s1, pens):
    # paint pixels s0..s1 along one run (the straight runs in the pen already set)
    a, w = RING_INSET, RING_WIDTH
    if kind == "top":
        display.rectangle(at + s0, a, s1 - s0, w)
    elif kind == "right":
        display.rectangle(WIDTH - a - w, at + s0, w, s1 - s0)
    elif kind == "bottom":
        display.rectangle(at - s1, HEIGHT - a - w, s1 - s0, w)
    elif kind == "left":
        display.rectangle(a, at - s1, w, s1 - s0)
    else:  # a corner: each pixel in a shade for how much the line covers it
        where, coverage, starts = at
        _shade(FRAME, where, coverage, pens[1], starts[s0], starts[s1])

@micropython.viper
def _shade(frame, where, coverage, shades, i0: int, i1: int):
    # set framebuffer pixel where[i] to shades[coverage[i]], for i0 <= i < i1
    f = ptr16(frame)
    w = ptr32(where)
    c = ptr8(coverage)
    s = ptr16(shades)
    i = i0
    while i < i1:
        f[w[i]] = s[c[i]]
        i += 1

def pen_pixel(pen):
    # a pen's color as it's stored in the framebuffer (16 bits), found by
    # drawing it at the top-left corner, outside the ring, which stays black
    display.set_pen(pen)
    display.pixel(0, 0)
    value = FRAME[0] | FRAME[1] << 8  # as ptr16 reads it (little-endian)
    display.set_pen(BLACK_PEN)
    display.pixel(0, 0)
    return value

def draw_ring(p0, p1, pens):
    # paint the ring from p0 to p1 px along it, measured from 12 o'clock;
    # pens: from get_ring_pens(), or BLACK_PENS to erase
    display.set_pen(pens[0])
    start = 0
    for kind, n, at in RING_RUNS:
        s0, s1 = max(p0 - start, 0), min(p1 - start, n)
        if s0 < s1:
            draw_run(kind, n, at, s0, s1, pens)
        start += n

_ring_pens = {}  # (color, dimmed) -> get_ring_pens()

def get_ring_pens():
    # (the pen for the straight runs, the corners' shades): one framebuffer
    # pixel for each coverage, 0 (black) to RING_SHADES (full)
    key = (color, dimmed)
    if key not in _ring_pens:
        hue, sat = color
        value = (DIMMED_VALUE if dimmed else 1.0) * RING_VALUE
        shades = array("H", [pen_pixel(display.create_pen_hsv(
                                 hue, sat, value * (i / RING_SHADES) ** (1 / RING_GAMMA)))
                             for i in range(RING_SHADES + 1)])
        _ring_pens.clear()  # only the current color is needed
        _ring_pens[key] = (display.create_pen_hsv(hue, sat, value), shades)
    return _ring_pens[key]

BLACK_PENS = (BLACK_PEN, array("H", [pen_pixel(BLACK_PEN)] * (RING_SHADES + 1)))  # erases the ring

ring_pos = 0           # px of the ring done (drawn or erased) this minute
ring_filling = True    # this minute draws the line; the next erases it
second_started = 0     # ticks_ms when the current second began

def update_ring(minute, second, full=False):
    # Move the ring's end to where it belongs, smoothly within each second
    global ring_pos, ring_filling
    frac = min(999, time.ticks_diff(time.ticks_ms(), second_started)) / 1000
    pos = int((second + frac) / 60 * RING_LENGTH)
    filling = minute % 2 == 0
    if full or filling != ring_filling or pos < ring_pos:
        pens = get_ring_pens()
        done, rest = (pens, BLACK_PENS) if filling else (BLACK_PENS, pens)
        draw_ring(0, pos, done)
        draw_ring(pos, RING_LENGTH, rest)
    elif pos > ring_pos:
        draw_ring(ring_pos, pos, get_ring_pens() if filling else BLACK_PENS)
    ring_pos, ring_filling = pos, filling

# Moon picture (bottom left): level with the colon, in the digits' color.
# Shown while it's fresh; see moon.py.
MOON_X = 36  # left edge
moon_picture = moon.Moon(display)

def draw_moon():
    if not moon_picture.visible(time.time()):
        return
    width, height = moon_picture.size
    center_y = int(COLON_BASELINE - colon_height / 2)
    if MOON_X + width <= COLON_BOX_LEFT and center_y + height // 2 <= HEIGHT - RING_CLEAR:
        moon_picture.draw(MOON_X, center_y, dimmed, color, moon_south)

# Date panel (top left): weekday, a big day number, the month, in the
# digits' color and sized to read from across the room. Each line is
# centered on PANEL_CX. Baselines are chosen to center the block in the top
# half with 16 px gaps.
PANEL_CX = 120  # the middle of the top left quarter

def center_line(vec, s, baseline):
    # center the shape itself: x is the space the font leaves to its left
    x, _, width, _ = vec.measure_text(s)
    vec.text(s, int(PANEL_CX - x - width / 2 + 0.5), baseline)

def draw_aux(month, day, weekday):
    display.set_pen(BLACK_PEN)
    display.clear()
    display.set_pen(get_pen())
    center_line(label_vector, WEEKDAYS[weekday], 71)
    center_line(day_vector, str(day), 169)
    center_line(label_vector, MONTHS[month], 208)
    draw_moon()

def adjust_ambient(second):
    global led_color
    target_value = 0.5 if power_on and second % 4 < 2 else 0.0
    led_color = (
        color[0],
        color[1],
        led_color[2] + (target_value - led_color[2]) * FRAME_MS / 2000,
        )
    for led in range(0, 7):
        presto.set_led_hsv(led, *led_color)
        

def get_local_time():
    # the RTC holds UTC after an NTP sync; add the time zone's current offset
    utc_now = time.time()
    return time.localtime(utc_now + tz.utc_offset(utc_now))

SET_STEP_PIXELS = 25  # drag distance that moves a number by one
MIN_YEAR, MAX_YEAR = 2026, 2099
MONTH_NAMES = ('', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
               'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')

def days_in_month(year, month):
    if month == 2:
        return 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    return 30 if month in (4, 6, 9, 11) else 31

def set_clock(year, month, day, hour, minute):
    # Set the RTC, which holds UTC, so the local time reads as given
    local = time.mktime((year, month, day, hour, minute, 0, 0, 0))
    utc = local - tz.utc_offset(local - tz.std_offset)
    year, month, day, hour, minute, second, weekday, _ = time.gmtime(utc)
    machine.RTC().datetime((year, month, day, weekday, hour, minute, second, 0))

def set_time_screen():
    # No network, so ask for the time and date: a title and how-to, then a
    # time line ("12:00 PM") and a date line ("Dec 2, 2026"), then Done.
    # Drag any number down (later) or up (earlier); a flick keeps it rolling,
    # like the time zone list. Tap AM/PM to switch it (there's none in
    # 24-hour time).
    global first_render, time_known
    year, month, day, hour, minute = get_local_time()[:5]
    v = {"year": min(MAX_YEAR, max(MIN_YEAR, year)), "month": month,
         "day": day, "hour": hour, "minute": minute}
    screen = messages
    TIME_SCALE, DATE_SCALE = 6, 4
    TIME_Y, DATE_Y = 205, 310        # centers of the two lines
    TIME_BAND, DATE_BAND = 110, 90   # touchable height of each line
    for scale in (2, 3, DATE_SCALE, TIME_SCALE):
        screen._vector(scale)        # loads the size and its capital height
    caps = ui._cap_heights
    def width(s, scale):
        return int(screen.width(s, scale) + 0.5)  # display calls need whole pixels
    hour_w = width("12", TIME_SCALE)
    minute_w = width("88", TIME_SCALE)
    # AM/PM is a small button, a little bigger than a keyboard key (48x62)
    am_pm_w, am_pm_h = width("PM", 3) + 22, 70
    done_box = (CX - 100, HEIGHT - 90, 200, 76)

    def time_parts():
        if hour24:
            return [("hour", hour_text(v["hour"]), minute_w, 6), (None, ":", None, 6),
                    ("minute", minute_text(v["minute"]), minute_w, 0)]
        hour12 = v["hour"] % 12 or 12
        am_pm = "PM" if v["hour"] >= 12 else "AM"
        return [("hour", str(hour12), hour_w, 6), (None, ":", None, 6),
                ("minute", "{:02d}".format(v["minute"]), minute_w, 20),
                ("am_pm", am_pm, am_pm_w, 0)]

    def date_parts():
        return [("month", MONTH_NAMES[v["month"]], None, 16),
                ("day", str(v["day"]), None, 0), (None, ",", None, 16),
                ("year", str(v["year"]), None, 0)]

    def layout(parts, scale):
        # [(name, text, slot width or None, gap after)], centered on screen
        # -> [(name, text, x, slot width)]
        sized = [(n, t, w or width(t, scale), g) for n, t, w, g in parts]
        x = (WIDTH - sum(w + g for _, _, w, g in sized)) // 2
        placed = []
        for n, t, w, g in sized:
            placed.append((n, t, x, w))
            x += w + g
        return placed

    def draw_line(is_time, active=None, pressed=False):
        # redraw one line; the field being dragged is amber
        scale, cy, band = ((TIME_SCALE, TIME_Y, TIME_BAND) if is_time
                           else (DATE_SCALE, DATE_Y, DATE_BAND))
        display.set_pen(BLACK_PEN)
        display.rectangle(0, cy - band // 2, WIDTH, band)
        top = cy - int(caps[scale]) // 2
        for name, text, x, w in layout(time_parts() if is_time else date_parts(), scale):
            pen = screen.ACCENT if name is not None and name == active else screen.FG
            if name == "am_pm":  # a button
                # plain text; white behind it while pressed, like a keyboard key
                bg, pen = (screen.FG, screen.BG) if pressed else (BLACK_PEN, screen.FG)
                display.set_pen(bg)
                display.rectangle(x, cy - am_pm_h // 2, w, am_pm_h)
                screen.center_text(text, x + w // 2, cy, 3, pen)
            else:  # right-aligned in its slot, so the colon stays put
                screen.text(text, x + w - width(text, scale), top, scale, pen)

    def draw_done(pressed=False):
        x, y, w, h = done_box
        display.set_pen(BLACK_PEN)
        display.rectangle(x, y, w, h)
        if pressed:  # inverted while the finger is down
            screen.button("Done", x, y, w, h, screen.FG, 3, screen.BG)
        else:
            screen.button("Done", x, y, w, h, screen.ACCENT, 3, screen.ACCENT_TEXT)

    def field_at(x, y):
        # the field nearest a touch, and whether it's on the time line
        if abs(y - TIME_Y) <= TIME_BAND // 2:
            is_time, parts, scale = True, time_parts(), TIME_SCALE
        elif abs(y - DATE_Y) <= DATE_BAND // 2:
            is_time, parts, scale = False, date_parts(), DATE_SCALE
        else:
            return None, None
        fields = [(abs(x - (fx + w // 2)), n) for n, _, fx, w in layout(parts, scale) if n]
        return min(fields)[1], is_time

    def change(field, start, pull):
        # set field to start moved one step per SET_STEP_PIXELS of pull; pull
        # is upward, and dragging down counts up (like turning a wheel).
        # True if it changed
        steps = -int(pull / SET_STEP_PIXELS)
        old = v[field]
        if field == "hour":
            v["hour"] = (start + steps) % 24      # past 11 flips AM/PM
        elif field == "minute":
            v["minute"] = (start + steps) % 60    # wraps without changing the hour
        elif field == "month":
            v["month"] = (start - 1 + steps) % 12 + 1
        elif field == "day":
            v["day"] = (start - 1 + steps) % days_in_month(v["year"], v["month"]) + 1
        else:
            v["year"] = min(MAX_YEAR, max(MIN_YEAR, start + steps))
        v["day"] = min(v["day"], days_in_month(v["year"], v["month"]))
        return v[field] != old

    def wait_lift():
        # follow the finger until it lifts; where it was last
        x, y = touch.x, touch.y
        while touch.state:
            x, y = touch.x, touch.y
            time.sleep_ms(10)
            touch.poll()
        return x, y

    def redraw():
        display.set_pen(BLACK_PEN)
        display.clear()
        screen.center_text("Set the time", CX, 34, 3, screen.ACCENT)
        y = 74
        how_to = "Drag a number up or down to change it."
        if not hour24:
            how_to += " Tap AM/PM to switch."
        for line in screen.wrap(how_to, WIDTH - 60, 2):
            screen.center_text(line, CX, y, 2, screen.DIM)
            y += 26
        draw_line(True)
        draw_line(False)
        draw_done()
        presto.update()

    redraw()
    screen.wait_release()

    while True:
        # while waiting, keep trying the saved network; once it's back, sync
        # and close (the clock then shows the network's time)
        screen.background = sync_due
        try:
            press = screen.wait_press()
        finally:
            screen.background = None
        if press is None:
            if sync_due():
                show_message("Getting time...")
                if asyncio.run(sync_time()):
                    return
                redraw()
            continue  # idle, or the sync failed: keep waiting
        x0, y0 = press

        bx, by, bw, bh = done_box
        if bx <= x0 < bx + bw and by <= y0 < by + bh:
            draw_done(True)
            presto.update()
            x, y = wait_lift()
            if bx <= x < bx + bw and by <= y < by + bh:
                set_clock(v["year"], v["month"], v["day"], v["hour"], v["minute"])
                time_known = True  # show the date panel; a later sync corrects any drift
                first_render = True
                return
            draw_done()
            presto.update()
            continue

        field, is_time = field_at(x0, y0)
        if field is None:
            screen.wait_release()
            continue
        if field == "am_pm":
            draw_line(True, pressed=True)
            presto.update()
            pressed_at = time.ticks_ms()
            x, y = wait_lift()
            # keep a quick tap's flash on screen long enough to see
            time.sleep_ms(max(0, ui.TAP_FLASH_MS - time.ticks_diff(time.ticks_ms(), pressed_at)))
            if field_at(x, y)[0] == "am_pm":
                v["hour"] = (v["hour"] + 12) % 24
            draw_line(True)
            presto.update()
            continue

        # drag the number; a quick flick keeps it going and slows down
        start = v[field]
        draw_line(is_time, field)
        presto.update()
        samples = [(time.ticks_ms(), y0)]  # recent (time, y) for fling speed
        y = y0
        while touch.state:
            y = touch.y
            now = time.ticks_ms()
            samples.append((now, y))
            while len(samples) > 2 and time.ticks_diff(now, samples[1][0]) > ui.FLING_WINDOW_MS:
                samples.pop(0)
            if change(field, start, y0 - y):
                draw_line(is_time, field)
                presto.update()
            time.sleep_ms(10)
            touch.poll()

        t0, first_y = samples[0]
        t1, last_y = samples[-1]
        elapsed = time.ticks_diff(t1, t0)
        speed = (first_y - last_y) / elapsed if elapsed > 0 else 0  # px/ms, upward
        if abs(speed) >= ui.FLING_MIN_SPEED:
            pull = y0 - y
            last = time.ticks_ms()
            while abs(speed) > ui.FLING_STOP_SPEED:
                touch.poll()
                if touch.state:
                    break  # a touch stops it (and starts the next drag)
                now = time.ticks_ms()
                dt = time.ticks_diff(now, last)
                last = now
                pull += speed * dt
                if change(field, start, pull):
                    draw_line(is_time, field)
                    presto.update()
                speed *= ui.FLING_FRICTION ** dt
                time.sleep_ms(5)
        draw_line(is_time)  # back to white
        presto.update()

def is_dim_hour(hour):
    if dim_start <= dim_stop:  # within one day, or never (the same hour)
        return dim_start <= hour < dim_stop
    return hour >= dim_start or hour < dim_stop  # past midnight

def dim_now(hour):
    if display_mode == "AUTO":
        return is_dim_hour(hour)
    return display_mode == "DIM"

def is_hour(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0 <= value <= 23 and value == int(value))

def apply_alexa(fields):
    # Apply desired shadow fields from Alexa (alexa.py). Returns the fields
    # applied, with their new values; bad or unknown ones are left out.
    global power_on, display_mode, backlight, first_render, next_sync, update_request
    global hour24, moon_south, dim_start, dim_stop
    applied = {}
    number = (int, float)
    value = fields.get("power")
    if value in ("ON", "OFF"):
        power_on = value == "ON"
        applied["power"] = value
    value = fields.get("color")
    if isinstance(value, dict):
        # a delta holds only what changed, e.g. just the hue
        hue, sat = value.get("hue", color[0]), value.get("saturation", color[1])
        if isinstance(hue, number) and isinstance(sat, number):
            set_color(hue % 1.0, min(1.0, max(0.0, sat)))
            applied["color"] = display_state()["color"]
    value = fields.get("displayMode")
    if value in DISPLAY_MODES:
        display_mode = value
        applied["displayMode"] = value
    value = fields.get("backlight")
    if isinstance(value, number):
        backlight = min(1.0, max(MIN_BACKLIGHT, value))
        applied["backlight"] = round(backlight, 3)
    value = fields.get("hour24")
    if isinstance(value, bool):
        hour24 = applied["hour24"] = value
    value = fields.get("moonSouth")
    if isinstance(value, bool):
        moon_south = applied["moonSouth"] = value
    value = fields.get("dimStart")
    if is_hour(value):
        dim_start = applied["dimStart"] = int(value)
    value = fields.get("dimStop")
    if is_hour(value):
        dim_stop = applied["dimStop"] = int(value)
    value = fields.get("syncRequest")
    if isinstance(value, number):
        next_sync = 0  # the sync task syncs right away
        applied["syncRequest"] = value
    value = fields.get("update")
    if update.valid_request(value):
        update_request = value  # the update task downloads it
        applied["update"] = value
    if set(applied) - {"syncRequest", "update"}:
        apply_backlight()
        save_display()
        first_render = True  # redraw in the new color / brightness
    return applied


# No network at startup: ask for the time instead of showing a made-up one
if not time_known:
    set_time_screen()

# The clock runs as asyncio tasks, each a loop that does one job and then
# waits (await) so the others get a turn:
#   clock   draws a frame of the clock face about 20 times a second
#   touch   reads touches and acts on swipes
#   sync    sets the time from NTP every 6 hours, and keeps the saved
#           Wi-Fi network connected
#   zones   downloads the time zone rules about once a week
#   moon    downloads the moon picture every 6 hours
#   update  installs over-the-air updates (update.py), and keeps a new
#           version once it has run for a couple of minutes
# The Settings, Wi-Fi and time zone screens run until they close, which pauses all of
# the tasks: those screens own the display while they're up.

async def clock_task():
    global first_render, current_time, current_day, dimmed, second_started
    while True:
        frame_start = time.ticks_ms()

        _, month, day, hour, minute, second, weekday, _ = get_local_time()

        # what changed since the last frame (compare against what's shown, so
        # DST changes and NTP corrections that jump the clock are caught too)
        if second != current_time[2]:
            second_started = time.ticks_ms()  # for the ring's smooth motion
        shown_hour, shown_minute = current_time[0], current_time[1]
        redraw_all = rolling = False
        if first_render or day != current_day:
            first_render = False
            redraw_all = True
            dimmed = dim_now(hour)
        elif hour != shown_hour or minute != shown_minute:
            rolling = True
            if dim_now(hour) != dimmed:
                dimmed = dim_now(hour)
                redraw_all = True
        current_time = (hour, minute, second)
        current_day = day

        def animate():
            # the parts that move every frame
            draw_colon()
            update_ring(minute, second)

        if redraw_all:
            draw_aux(month, day, weekday)
            draw_hour(hour)
            draw_minute(minute)
            draw_colon()
            update_ring(minute, second, full=True)
            presto.update()
        elif rolling:
            changes = []
            if hour_text(hour) != hour_text(shown_hour):
                changes.append((hour_text(shown_hour), hour_text(hour), HOUR_BASELINE, HOUR_BOX))
            if minute != shown_minute:
                changes.append((minute_text(shown_minute), minute_text(minute), MINUTE_BASELINE, MINUTE_BOX))
            await roll(changes, animate)
        else:
            animate()
            presto.update()

        adjust_ambient(second)

        # wait out the rest of the frame; other tasks run meanwhile
        spent = time.ticks_diff(time.ticks_ms(), frame_start)
        await asyncio.sleep_ms(max(1, FRAME_MS - spent))

async def touch_task():
    # Touch gestures (see EDGE_ZONE above); each touch fires at most one
    # gesture, as soon as it's recognized
    global color_index, first_render, tz, next_sync, power_on
    touch_down = gesture_done = False
    start_x = start_y = 0
    while True:
        touch.poll()
        if not bg.is_pressed():
            touch_down = False
        elif not touch_down:
            touch_down = True
            gesture_done = False
            start_x, start_y = touch.x, touch.y
            if not power_on:  # Alexa turned the screen off: a touch turns it on
                power_on = True
                gesture_done = True  # and does nothing else
                apply_backlight()
                save_display()
                voice.changed({"power": "ON"})
        elif not gesture_done:
            dx = touch.x - start_x
            dy = touch.y - start_y

            # mostly-straight swipes that start at an edge
            swiped_left = (start_x > WIDTH - EDGE_ZONE and -dx >= SWIPE_DISTANCE
                           and abs(dy) < -dx // 2)
            swiped_right = (start_x < EDGE_ZONE and dx >= SWIPE_DISTANCE
                            and abs(dy) < dx // 2)
            swiped_down = (start_y < EDGE_ZONE and dy >= SWIPE_DISTANCE
                           and abs(dx) < dy // 2)

            if swiped_left or swiped_right:
                gesture_done = True
                step = 1 if swiped_left else -1
                color_index = (color_index + step) % COLOR_COUNT
                set_color(*COLORS[color_index][:2])
                save_display()
                voice.changed({"color": display_state()["color"]})
                first_render = True
            elif swiped_down:
                gesture_done = True
                touch_down = False
                # the picked screen closes back to the clock, not the menu
                picked = settings_menu.run(presto)
                if picked == "wifi":
                    if wifi_setup.run(presto):
                        next_sync = 0  # the sync task sets the time right away
                elif picked == "timezone":
                    if tz_picker.run(presto, hour24=hour24):
                        tz = timezone.load()
                first_render = True
        await asyncio.sleep_ms(TOUCH_MS)

async def sync_task():
    while True:
        if sync_due():  # also keeps retrying the saved network while offline
            await sync_time()
        await asyncio.sleep_ms(500)

async def zones_task():
    global tz, first_render
    while True:
        if time_known and online() and timezone.refresh_due():
            changed = await timezone.refresh()
            if changed:
                tz = timezone.load()
                first_render = True
            elif changed is None:  # download failed: try again in an hour
                await asyncio.sleep(3600)
        await asyncio.sleep(60)

async def moon_task():
    global first_render
    while True:
        if time_known and online() and moon_picture.due(time.time()):
            if await moon_picture.download(time.time()):
                first_render = True  # redraw the face with the new picture
        await asyncio.sleep(5)

async def update_task():
    global update_request
    # what's running now, and whether boot.py had to roll a bad update back
    bad = update.rolled_back()
    voice.report({"version": update.version(), "updateStatus": None,
                  "updateError": "{} didn't start; rolled back".format(bad) if bad else None})
    if update.on_trial() or bad:
        await asyncio.sleep_ms(update.CONFIRM_MS)
        update.confirm()  # this version works: boot.py keeps it
    while True:
        if update_request and online():
            request, update_request = update_request, None
            new_version = request["version"]
            print("update: installing", new_version)
            voice.report({"updateStatus": "downloading " + new_version})
            try:
                restart = await update.install(new_version, request["manifest"])
            except Exception as e:
                print("update failed:")
                sys.print_exception(e)
                voice.report({"updateStatus": None,
                              "updateError": "{}: {}".format(new_version, repr(e))})
                continue
            if restart:
                show_message("Updating...")
                time.sleep(1)  # (blocks the other tasks, so the message stays up)
                machine.reset()  # boot.py installs the new files
            voice.report({"version": update.version(), "updateStatus": None, "updateError": None})
        await asyncio.sleep(1)

async def keep_running(name, task):
    # Run a task forever. If it fails, print why and start it again, so one
    # bug can't silently stop part of the clock.
    while True:
        try:
            await task()
        except Exception as e:
            print("task", name, "failed:")
            sys.print_exception(e)
            await asyncio.sleep(5)

voice = alexa.Alexa(display_state, apply_alexa, lambda: online() and time_known)
apply_backlight()  # setup is over: honor a saved "off"

async def main():
    await asyncio.gather(
        keep_running("alexa", voice.run),
        keep_running("clock", clock_task),
        keep_running("touch", touch_task),
        keep_running("sync", sync_task),
        keep_running("zones", zones_task),
        keep_running("moon", moon_task),
        keep_running("update", update_task),
    )

asyncio.run(main())
