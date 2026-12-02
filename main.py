# ICON schedule
# NAME Bedroom Clock
# DESC Bedroom clock

import time
import network
import ntptime
import wifi_setup
try:
    import secrets
except ImportError:
    secrets = None  # Wi-Fi can be set up on screen; time zone defaults below
from presto import Presto
from touch import Button
from picovector import ANTIALIAS_BEST, PicoVector, Polygon, Transform

STEP = 0.05
PADDING = 10
COLON_PADDING = 25

DIMMED_VALUE = 0.4
DIM_HOUR_ON = 21
DIM_HOUR_OFF = 5

SHADOW_VALUE = 0.3
SHADOW_OFFSET = 5

MONTHS = ('', 'JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC')
WEEKDAYS = ('MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN')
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
vector = PicoVector(display)

def set_time_font():
    vector.set_font("OpenSans-ExtraBold.af", 200)
    vector.set_font_align(0)
    
def set_aux_font():
    vector.set_font("OpenSans-SemiBold.af", 72)
    vector.set_font_align(0)
    vector.set_font_line_height(80)

presto.set_backlight(0.2)
display.set_font("bitmap8")
vector.set_antialiasing(ANTIALIAS_BEST)
set_time_font()

# Set TIMEZONE_OFFSET in secrets.py to your *standard* (winter) offset in hours from UTC.
# With USE_US_DST = True the clock adds an hour automatically from the 2nd Sunday
# in March to the 1st Sunday in November (US rules).
TIMEZONE_OFFSET = getattr(secrets, 'TIMEZONE_OFFSET', 0)
USE_US_DST = getattr(secrets, 'USE_US_DST', True)
STD_OFFSET_SECONDS = TIMEZONE_OFFSET * 3600
DST_OFFSET_SECONDS = (TIMEZONE_OFFSET + 1) * 3600

# Re-sync with NTP periodically to correct RTC drift
RESYNC_SECONDS = 6 * 3600   # every 6 hours after a good sync
RETRY_SECONDS = 10 * 60     # retry sooner if a sync fails
next_sync = 0

# current time and action flags
first_render = True
day_change = False
hour_change = False
minute_change = False
second_tick = False
touch_down = False
gesture_done = False
start_x = start_y = 0

# Touch gestures:
#  - swipe left from the right edge: next color
#  - swipe right from the left edge: previous color
#  - swipe down from the top edge: Wi-Fi setup
EDGE_ZONE = 80          # a swipe must start within this many px of its edge
SWIPE_DISTANCE = 120    # and travel at least this far, mostly in one direction

# Constants
WIDTH, HEIGHT = display.get_bounds()
CX = WIDTH // 2
CY = HEIGHT // 2

PENS_BRIGHT = tuple(map(lambda color: display.create_pen_hsv(*color), COLORS))
PENS_DIMMED = tuple(map(lambda color: display.create_pen_hsv(color[0], color[1], DIMMED_VALUE), COLORS))
PENS_SHADOW = tuple(map(lambda color: display.create_pen_hsv(color[0], color[1], SHADOW_VALUE), COLORS))
BLACK_PEN = display.create_pen_hsv(*BLACK_COLOR)
WHITE_PEN = display.create_pen_hsv(*WHITE_COLOR)

# states
current_time = (0, 0, 0)
current_day = 0
color_index = 0
led_color = (COLORS[0][0], COLORS[0][1], 0.0)
dimmed = False

def get_pen():
    return (PENS_DIMMED if dimmed else PENS_BRIGHT)[color_index]

def get_shadow_pen():
    return PENS_SHADOW[color_index]

def clear_screen():
    display.set_pen(BLACK_PEN)
    display.clear()
    presto.update()

def show_message(text):
    display.set_pen(BLACK_PEN)
    display.clear()
    display.set_pen(WHITE_PEN)
    display.text(f"{text}", 5, 10, WIDTH, 2)
    presto.update()

def failure(message):
    while True:
        show_message(message)

# Set the correct time using the NTP service
def set_time(loopOnFail):
    global next_sync
    try:
        # reconnect if the Wi-Fi dropped since the last sync
        if not network.WLAN(network.STA_IF).isconnected():
            wifi_setup.connect()
        # set RTC to UTC via the ntp service
        ntptime.settime()
        next_sync = time.time() + RESYNC_SECONDS
        return True
    except Exception as e:
        next_sync = time.time() + RETRY_SECONDS
        if loopOnFail:
            failure(f"Unable to get time.\n\nCheck your network try again.\n\n{e}")
        return False

# Clear the screen and set a message before the network call is made
show_message("Connecting...")

if not wifi_setup.connect():
    # no saved network, or it's out of range / the password changed:
    # let the user pick a network on screen
    wifi_setup.run(presto, "Not connected: " + wifi_setup.last_error)

show_message("Getting time...")
set_time(False)

clear_screen()

# Make background as a button (so you can tap anywhere), used to switch colors
bg = Button(0, 0, WIDTH, HEIGHT)

_, _, two_digits_width, two_digit_height = vector.measure_text("88")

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

x_scale = (CX - PADDING - SHADOW_OFFSET - DIGIT_GAP_PIXELS) / two_digits_width
y_scale = (CY - PADDING - SHADOW_OFFSET) / two_digit_height

SLOT_WIDTH = two_digits_width / 2
GAP_WIDTH = DIGIT_GAP_PIXELS / x_scale          # in font units
DIGITS_RIGHT = WIDTH / x_scale - SHADOW_OFFSET  # right edge of the ones slot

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
# The hour's tens digit is only ever "1"; the minutes' tens digit is 0-5.
HOUR_BOX_LEFT = box_left("1")
MINUTE_BOX_LEFT = box_left("012345")

hour_box = Polygon()
hour_box.rectangle(HOUR_BOX_LEFT, 0, WIDTH - HOUR_BOX_LEFT, CY)

minute_box = Polygon()
minute_box.rectangle(MINUTE_BOX_LEFT, CY, WIDTH - MINUTE_BOX_LEFT, CY)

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

def draw_hour(hour):
    display.set_pen(BLACK_PEN)
    vector.draw(hour_box)
    draw_digits("{:>2}".format((hour % 12) or 12), CY)

def draw_minute(minute):
    display.set_pen(BLACK_PEN)
    vector.draw(minute_box)
    draw_digits("{:02d}".format(minute), HEIGHT)
    
def draw_colon(second):
    _, _, colon_text_width, colon_text_height = vector.measure_text(COLON_TEXT)
    colon_x = int(CY - colon_text_width - COLON_PADDING)
    colon_baseline = int((3 * CY + colon_text_height) / 2)
    
    display.set_pen(get_shadow_pen() if second % 2 == 1 else get_pen())
    vector.text(COLON_TEXT, colon_x, colon_baseline)
    
def draw_aux(month, day, weekday):
    display.set_pen(BLACK_PEN);
    display.clear()
    
    set_aux_font()
    display.set_pen(get_pen())
    
    text = f"{WEEKDAYS[weekday]}\n{MONTHS[month]}\n{day}"
    vector.text(text, 0, 50)

def adjust_ambient():
    global led_color
    target_value = 0.5 if second % 4 < 2 else 0.0
    led_color = (
        COLORS[color_index][0],
        COLORS[color_index][1],
        led_color[2] + (target_value - led_color[2]) * STEP / 2,
        )
    for led in range(0, 7):
        presto.set_led_hsv(led, *led_color)
        

def nth_sunday(year, month, n):
    # day of month of the nth Sunday (weekday: MON=0 ... SUN=6)
    first_weekday = time.localtime(time.mktime((year, month, 1, 0, 0, 0, 0, 0)))[6]
    return 1 + (6 - first_weekday) % 7 + 7 * (n - 1)

def is_dst(utc_now):
    # US DST: 2nd Sunday of March 2:00 standard time to 1st Sunday of November 2:00 daylight time
    year = time.localtime(utc_now)[0]
    start = time.mktime((year, 3, nth_sunday(year, 3, 2), 2, 0, 0, 0, 0)) - STD_OFFSET_SECONDS
    end = time.mktime((year, 11, nth_sunday(year, 11, 1), 2, 0, 0, 0, 0)) - DST_OFFSET_SECONDS
    return start <= utc_now < end

def get_local_time():
    # get the current UTC time (the RTC holds UTC after an NTP sync)
    utc_now = time.time()
    offset = DST_OFFSET_SECONDS if USE_US_DST and is_dst(utc_now) else STD_OFFSET_SECONDS
    # unpack local time adjusting for DST
    return time.localtime(utc_now + offset)

def is_dim_hour(hour):
    return hour < DIM_HOUR_OFF or DIM_HOUR_ON <= hour


# action loop
while True:
    # periodically re-sync the RTC with NTP to correct drift
    if time.time() >= next_sync:
        set_time(False)

    # unpack local time
    _, month, day, hour, minute, second, weekday, _ = get_local_time()


    # set action flags (compare against the last render, so DST changes and
    # NTP corrections that jump the clock are picked up too)
    if first_render or day != current_day:
        first_render = False
        day_change = True
        dimmed = is_dim_hour(hour)
    elif hour != current_time[0]:
        hour_change = True
        if is_dim_hour(hour) != dimmed:
            dimmed = is_dim_hour(hour)
            day_change = True
    elif minute != current_time[1]:
        minute_change = True
    elif second != current_time[2]:
        second_tick = True
    current_time = (hour, minute, second)
    current_day = day

    # check for touch gestures (see EDGE_ZONE above); each touch fires at
    # most one gesture, as soon as it's recognized
    touch.poll()
    if bg.is_pressed():
        if not touch_down:
            touch_down = True
            gesture_done = False
            start_x, start_y = touch.x, touch.y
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
                day_change = True
            elif swiped_down:
                gesture_done = True
                if wifi_setup.run(presto):
                    show_message("Getting time...")
                    set_time(False)
                touch_down = False
                first_render = True  # redraw the whole clock on the next pass
                continue
    else:
        touch_down = False

    # perform actions
    if day_change:
        draw_aux(month, day, weekday)
        set_time_font()
        draw_hour(hour)
        draw_minute(minute)
        draw_colon(second)
        presto.update()
    elif hour_change:
        set_time_font()
        draw_hour(hour)
        draw_minute(minute)
        draw_colon(second)
        presto.update()
    elif minute_change:
        set_time_font()
        draw_minute(minute)
        draw_colon(second)
        presto.update()
    elif second_tick:
        set_time_font()
        draw_colon(second)
        presto.update()
    
    # adjust the LED brightness
    adjust_ambient()
        
    # reset action flags and sleep
    day_change = False
    hour_change = False
    minute_change = False
    second_tick = False
    time.sleep(STEP)
