# ICON schedule
# NAME Bedroom Clock
# DESC Bedroom clock

import time
import machine
import network
import ntptime
import timezone
import tz_picker
import ui
import wifi_setup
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
vector.set_antialiasing(ANTIALIAS_BEST)
messages = ui.Screen(presto)  # draws status messages like "Connecting..."
set_time_font()

# Time zone and DST rules: picked on screen (first-time setup, then swipe up)
# and saved in settings.json. See timezone.py.
tz = timezone.load()

# Re-sync with NTP periodically to correct RTC drift
RESYNC_SECONDS = 6 * 3600   # every 6 hours after a good sync
RETRY_SECONDS = 10 * 60     # retry sooner if a sync fails
next_sync = 0
time_known = False          # True once a sync (or the set-time screen) has set the clock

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
#  - swipe up from the bottom edge: time zone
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
    # centered, in the same font as the Wi-Fi and time zone screens
    messages.message(text)

def failure(message):
    show_message(message)
    while True:
        time.sleep(1)

# Set the correct time using the NTP service
def set_time(loopOnFail):
    global next_sync, tz, time_known, first_render
    try:
        # ntptime hangs for minutes without a network, so don't try. The
        # main loop reconnects with wifi_setup.check(), which doesn't block.
        if not network.WLAN(network.STA_IF).isconnected():
            raise OSError("No Wi-Fi")
        # set RTC to UTC via the ntp service
        ntptime.settime()
        next_sync = time.time() + RESYNC_SECONDS
        if not time_known:
            time_known = True
            first_render = True  # replace the "Time not set" screen with the clock
        # about once a week, fetch the latest time zone rules from the website
        if timezone.maybe_refresh():
            tz = timezone.load()
        return True
    except Exception as e:
        next_sync = time.time() + RETRY_SECONDS
        if loopOnFail:
            failure(f"Unable to get time.\n\nCheck your network and try again.\n\n{e}")
        return False

# First-time setup starts with the time zone, which can't be skipped
if not timezone.has_zone():
    tz_picker.run(presto, required=True)
    tz = timezone.load()

# Clear the screen and set a message before the network call is made
show_message("Connecting...")

if not wifi_setup.connect():
    # no saved network, or it's out of range / the password changed:
    # let the user pick a network on screen
    # (meanwhile it keeps trying the saved network, and closes if that works)
    wifi_setup.run(presto, "Not connected: " + wifi_setup.last_error, watch=True)

if network.WLAN(network.STA_IF).isconnected():
    show_message("Getting time...")
    set_time(False)
else:
    next_sync = 0  # no Wi-Fi yet: sync as soon as the saved network is back

def sync_due():
    # True when a time sync is due and the network is up. Doesn't block:
    # while offline it keeps retrying the saved network in the background.
    return time.time() >= next_sync and wifi_setup.check()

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
    # like the time zone list. Tap AM/PM to switch it.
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
        for line in screen.wrap("Drag a number up or down to change it. Tap AM/PM to switch.",
                                WIDTH - 60, 2):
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
                if set_time(False):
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
    return hour < DIM_HOUR_OFF or DIM_HOUR_ON <= hour


# No network at startup: ask for the time instead of showing a made-up one
if not time_known:
    set_time_screen()

# action loop
while True:
    # periodically re-sync the RTC with NTP to correct drift
    if sync_due():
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
            swiped_up = (start_y > HEIGHT - EDGE_ZONE and -dy >= SWIPE_DISTANCE
                         and abs(dx) < -dy // 2)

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
            elif swiped_up:
                gesture_done = True
                if tz_picker.run(presto):
                    tz = timezone.load()
                touch_down = False
                first_render = True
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
