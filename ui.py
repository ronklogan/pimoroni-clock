# Shared drawing and touch helpers for the clock's setup screens
# (wifi_setup.py, tz_picker.py). Text is drawn in a vector font.

import time
from picovector import ANTIALIAS_BEST, PicoVector

IDLE_TIMEOUT_MS = 300_000   # setup screens close after 5 minutes with no taps
# A list row lights up only once a finger has rested on it this long without
# moving more than ROW_HOLD_SLOP px, so the start of a scroll doesn't flash the
# row under it. A quicker tap still gets a brief flash before the row is picked.
ROW_HIGHLIGHT_DELAY_MS = 250
ROW_HOLD_SLOP = 6
TAP_FLASH_MS = 80
# Fling: a list keeps scrolling after a quick drag, slowing down as it goes
FLING_WINDOW_MS = 120       # finger speed is measured over the last part of the drag
FLING_MIN_SPEED = 0.15      # px/ms needed at release to start a fling
FLING_STOP_SPEED = 0.05     # px/ms at which the list comes to rest
FLING_FRICTION = 0.997      # speed kept per ms (about 74% after 100 ms)

FONT = "OpenSans-SemiBold.af"
# Callers give text sizes as a "scale" (2 = small, 3 = normal, from the old
# bitmap8 font). Each scale step is this many points: OpenSans capitals are
# about 0.57 x the point size here, so 12 keeps them close to bitmap8's 7 px
# per scale step and the existing layouts still fit.
POINTS_PER_SCALE = 12

# One PicoVector per text size, each with its font loaded once. set_font()
# reads the font file from flash, so switching one PicoVector between sizes for
# every line of text made scrolling very slow.
_vectors = {}      # scale -> PicoVector
_cap_heights = {}  # scale -> height of a capital, in pixels
_widths = {}       # (text, scale) -> width in pixels
MAX_CACHED_WIDTHS = 600


def hit(buttons, tap):
    # buttons: [(x, y, w, h, action)]; returns the action under tap, or None
    x, y = tap
    for bx, by, bw, bh, action in buttons:
        if bx <= x < bx + bw and by <= y < by + bh:
            return action
    return None


class Screen:
    def __init__(self, presto):
        self.presto = presto
        self.display = presto.display
        self.touch = presto.touch
        self.background = None  # optional check run while waiting for a touch
        d = self.display
        self.w, self.h = d.get_bounds()
        self.BG = d.create_pen(0, 0, 0)
        self.FG = d.create_pen(255, 255, 255)
        self.DIM = d.create_pen(110, 110, 110)
        self.ROW = d.create_pen(25, 25, 30)
        self.KEY = d.create_pen(50, 50, 60)
        self.KEY_ALT = d.create_pen(80, 80, 100)
        self.ACCENT = d.create_pen(255, 170, 0)  # amber, like the clock
        self.ACCENT_TEXT = d.create_pen(0, 0, 0)

    # --- drawing -----------------------------------------------------------

    def clear(self):
        self.display.set_pen(self.BG)
        self.display.clear()

    def _vector(self, scale):
        # the PicoVector for this text size, made and loaded on first use
        vector = _vectors.get(scale)
        if vector is None:
            vector = PicoVector(self.display)
            vector.set_antialiasing(ANTIALIAS_BEST)
            vector.set_font(FONT, scale * POINTS_PER_SCALE)
            vector.set_font_align(0)
            _vectors[scale] = vector
            _cap_heights[scale] = vector.measure_text("H")[3]
        return vector

    def clip(self, x=0, y=0, w=None, h=None):
        # Limit drawing to a rectangle; with no arguments, the whole screen.
        # PicoVector keeps its own clip and ignores the display's, so set both.
        w = self.w if w is None else w
        h = self.h if h is None else h
        self.display.set_clip(x, y, w, h)
        for scale in (2, 3):
            self._vector(scale).set_clip((x, y, w, h))

    def width(self, s, scale=3):
        if not s:
            return 0
        key = (s, scale)
        width = _widths.get(key)
        if width is None:
            x, _, w, _ = self._vector(scale).measure_text(s)
            width = int(x + w)
            if len(_widths) >= MAX_CACHED_WIDTHS:
                _widths.clear()
            _widths[key] = width
        return width

    def text(self, s, x, y, scale=3, pen=None):
        # y is the top of the capitals, as it was for bitmap8; vector.text()
        # places text by its baseline, one capital height further down
        if not s:
            return
        vector = self._vector(scale)
        self.display.set_pen(self.FG if pen is None else pen)
        vector.text(s, int(x), int(y + _cap_heights[scale]))

    def center_text(self, s, cx, cy, scale=3, pen=None):
        # center the capitals' box on (cx, cy)
        self._vector(scale)
        y = cy - _cap_heights[scale] / 2
        self.text(s, int(cx - self.width(s, scale) / 2), int(y), scale, pen)

    def fit(self, s, width, scale):
        # trim s with ".." so it fits in width pixels; binary search on length
        if self.width(s, scale) <= width:
            return s
        lo, hi = 0, len(s)  # s[:lo] + ".." fits; s[:hi] + ".." does not
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.width(s[:mid] + "..", scale) <= width:
                lo = mid
            else:
                hi = mid
        return s[:lo] + ".."

    def fit_end(self, s, width, scale):
        # keep the end of s that fits in width pixels (e.g. a typed password)
        while s and self.width(s, scale) > width:
            s = s[1:]
        return s

    def button(self, label, x, y, w, h, pen, scale=3, text_pen=None):
        self.display.set_pen(pen)
        self.display.rectangle(x + 2, y + 2, w - 4, h - 4)
        self.center_text(label, x + w // 2, y + h // 2, scale, text_pen)

    def status(self, line1, line2=""):
        self.clear()
        self.center_text(line1, self.w // 2, self.h // 2 - 25, 3)
        if line2:
            self.center_text(self.fit(line2, self.w - 20, 3), self.w // 2, self.h // 2 + 15, 3, self.ACCENT)
        self.presto.update()

    def wrap(self, text, width, scale):
        # split text into lines no wider than width, breaking between words
        lines = []
        for paragraph in text.split("\n"):
            line = ""
            for word in paragraph.split(" "):
                candidate = word if not line else line + " " + word
                if not line or self.width(candidate, scale) <= width:
                    line = candidate
                else:
                    lines.append(line)
                    line = word
            lines.append(self.fit(line, width, scale))
        return lines

    def message(self, text, scale=3):
        # A full-screen message: text centered on screen, wrapped to fit.
        # Use "\n" for line breaks; a blank line adds a gap.
        self.clear()
        lines = self.wrap(text, self.w - 40, scale)
        self._vector(scale)
        line_h = _cap_heights[scale] * 2
        y = (self.h - len(lines) * line_h) // 2 + line_h // 2
        for line in lines:
            if line:
                self.center_text(line, self.w // 2, y, scale)
            y += line_h
        self.presto.update()

    # --- touch -------------------------------------------------------------

    def wait_release(self):
        while True:
            self.touch.poll()
            if not self.touch.state:
                return
            time.sleep_ms(20)

    def wait_press(self):
        # wait for a finger to go down; (x, y), or None after the idle timeout
        # or as soon as self.background(), if set, returns True
        start = time.ticks_ms()
        while True:
            self.touch.poll()
            if self.touch.state:
                return self.touch.x, self.touch.y
            if time.ticks_diff(time.ticks_ms(), start) > IDLE_TIMEOUT_MS:
                return None
            if self.background is not None and self.background():
                return None
            time.sleep_ms(20)

    def wait_tap(self):
        # (x, y) where the finger went down, or None after the idle timeout
        tap = self.wait_press()
        if tap is not None:
            self.wait_release()
        return tap

    def ask(self, line1, line2, yes_label, no_label):
        # Two-button question. True for yes, False for no or timeout.
        self.clear()
        self.center_text(line1, self.w // 2, 150, 3)
        self.center_text(self.fit(line2, self.w - 20, 3), self.w // 2, 195, 3, self.ACCENT)
        half = self.w // 2
        y = self.h - 100
        self.button(no_label, 10, y, half - 15, 80, self.KEY)
        self.button(yes_label, half + 5, y, half - 15, 80, self.ACCENT, 3, self.ACCENT_TEXT)
        self.presto.update()
        tap = self.wait_tap()
        return tap is not None and tap[0] >= half and tap[1] >= y

    # --- drag-to-scroll list -----------------------------------------------

    def choose(self, title, subtitle, items, bar, start=0, selected=None):
        # A scrolling list. Drag to scroll, tap a row to pick it.
        #   items:    [(label, right_text, value)]
        #   bar:      [(label, action)] buttons along the bottom; an action of
        #             None shows the button grayed out and ignores presses
        #   start:    index of the row to scroll into view first
        #   selected: value of a row to highlight (e.g. the current setting)
        # Returns ("item", value), ("bar", action), or None on idle timeout.
        top, row_h, bar_h = 64, 56, 70
        bottom = self.h - bar_h
        view_h = bottom - top
        max_offset = max(0, len(items) * row_h - view_h)
        offset = min(max_offset, max(0, start * row_h - view_h // 2 + row_h // 2))
        bar_w = self.w // max(1, len(bar))
        layouts = {}  # row index -> (label text, scale, right-text x); fixed while the list is up

        def layout(i):
            row = layouts.get(i)
            if row is None:
                label, right, _ = items[i]
                right_w = self.width(right, 2) + 16 if right else 0
                room = self.w - 40 - right_w
                scale = 3 if self.width(label, 3) <= room else 2
                row = (self.fit(label, room, scale), scale, self.w - 10 - right_w)
                layouts[i] = row
            return row

        d = self.display
        try:
            # the framebuffer, so scrolling can move pixels instead of redrawing
            pixels = memoryview(d)
            line = len(pixels) // self.h  # bytes per screen line
        except TypeError:
            pixels = None

        def draw_rows(y0, y1, pressed=None):
            # redraw the rows that cover screen lines y0..y1-1 of the list area;
            # row `pressed` is drawn inverted while a finger is on it
            self.clip(0, y0, self.w, y1 - y0)
            d.set_pen(self.BG)
            d.rectangle(0, y0, self.w, y1 - y0)
            first = max(0, (y0 - top + offset) // row_h)
            last = min(len(items) - 1, (y1 - 1 - top + offset) // row_h)
            for i in range(first, last + 1):
                _, right, value = items[i]
                label, scale, right_x = layout(i)
                y = top + i * row_h - offset
                is_selected = selected is not None and value == selected
                if i == pressed:
                    row_pen, label_pen, right_pen = self.FG, self.BG, self.BG
                else:
                    row_pen = self.KEY_ALT if is_selected else self.ROW
                    label_pen, right_pen = (self.ACCENT if is_selected else self.FG), self.DIM
                d.set_pen(row_pen)
                d.rectangle(4, y + 2, self.w - 16, row_h - 4)
                self.text(label, 14, y + (row_h - _cap_heights[scale]) // 2, scale, label_pen)
                if right:
                    self.text(right, right_x, y + (row_h - _cap_heights[2]) // 2, 2, right_pen)
            self.clip()

        def draw_row(i, pressed=False):
            # redraw just row i (the part of it inside the list area)
            y = top + i * row_h - offset
            y0, y1 = max(top, y), min(bottom, y + row_h)
            if y0 < y1:
                draw_rows(y0, y1, i if pressed else None)

        def draw_bar_button(i, pressed=False):
            d.set_pen(self.BG)
            d.rectangle(i * bar_w, bottom, bar_w, bar_h)
            if bar[i][1] is None:  # disabled
                self.button(bar[i][0], i * bar_w, bottom, bar_w, bar_h, self.ROW, 3, self.DIM)
            elif pressed:
                self.button(bar[i][0], i * bar_w, bottom, bar_w, bar_h, self.FG, 3, self.BG)
            else:
                self.button(bar[i][0], i * bar_w, bottom, bar_w, bar_h, self.KEY)

        def draw_scrollbar():
            if not max_offset:
                return
            d.set_pen(self.BG)
            d.rectangle(self.w - 10, top, 10, view_h)
            thumb = max(30, view_h * view_h // (view_h + max_offset))
            d.set_pen(self.DIM)
            d.rectangle(self.w - 8, top + (view_h - thumb) * offset // max_offset, 4, thumb)

        def draw():
            self.clear()
            self._vector(2)  # load both sizes so their capital heights are known
            self._vector(3)
            draw_rows(top, bottom)
            self.text(self.fit(title, self.w - 20, 3), 10, 6, 3, self.ACCENT)
            if subtitle:
                self.text(self.fit(subtitle, self.w - 20, 2), 10, 38, 2, self.DIM)
            draw_scrollbar()
            for i in range(len(bar)):
                draw_bar_button(i)
            self.presto.update()

        def scroll_to(new_offset):
            # Move the list's pixels by the scroll distance and draw only the
            # strip that comes into view: far faster than redrawing every row.
            nonlocal offset
            delta = new_offset - offset
            offset = new_offset
            if pixels is None or abs(delta) >= view_h:
                draw_rows(top, bottom)
            elif delta > 0:  # list moves up; new rows appear at the bottom
                pixels[top * line:(bottom - delta) * line] = pixels[(top + delta) * line:bottom * line]
                draw_rows(bottom - delta, bottom)
            else:  # list moves down; new rows appear at the top
                pixels[(top - delta) * line:bottom * line] = pixels[top * line:(bottom + delta) * line]
                draw_rows(top, top - delta)
            draw_scrollbar()
            self.presto.update()

        def fling(speed):
            # Coast after a quick drag (speed in px/ms, positive = toward the
            # end of the list). True if a touch stopped it.
            pos = offset
            last = time.ticks_ms()
            while abs(speed) > FLING_STOP_SPEED:
                self.touch.poll()
                if self.touch.state:
                    return True
                now = time.ticks_ms()
                dt = time.ticks_diff(now, last)
                last = now
                pos = min(max_offset, max(0, pos + speed * dt))
                if int(pos) != offset:
                    scroll_to(int(pos))
                if pos in (0, max_offset):
                    break  # hit the top or bottom
                speed *= FLING_FRICTION ** dt
                time.sleep_ms(5)
            return False

        draw()
        caught = False  # a touch that stops a fling doesn't also pick a row
        while True:
            press = self.wait_press()
            if press is None:
                return None
            x0, y0 = press
            start_offset = offset
            dragging = False
            samples = [(time.ticks_ms(), y0)]  # recent (time, y) for fling speed

            # A bar button lights up at once. A row is only a candidate until
            # the finger has rested on it (see ROW_HIGHLIGHT_DELAY_MS).
            pressed_button = pressed_row = None
            highlighted = False
            pressed_at = time.ticks_ms()
            if y0 >= bottom and bar:
                i = min(len(bar) - 1, x0 // bar_w)
                if bar[i][1] is not None:  # disabled buttons ignore presses
                    pressed_button = i
                    draw_bar_button(i, True)
                    self.presto.update()
            elif top <= y0 < bottom:
                i = (y0 - top + offset) // row_h
                if i < len(items):
                    pressed_row = i

            x, y = x0, y0  # last finger position
            moved_max = 0  # furthest the finger has strayed from where it went down
            while self.touch.state:
                x, y = self.touch.x, self.touch.y
                # time the reading now: scrolling below takes ~100ms, which
                # would make a quick flick look slow
                now = time.ticks_ms()
                samples.append((now, y))
                while len(samples) > 2 and time.ticks_diff(now, samples[1][0]) > FLING_WINDOW_MS:
                    samples.pop(0)
                dy = y - y0
                moved_max = max(moved_max, abs(dy), abs(x - x0))
                if not dragging and abs(dy) > 12 and top <= y0 < bottom:
                    dragging = True
                    if highlighted:  # held, then dragged: un-highlight
                        draw_row(pressed_row)
                        self.presto.update()
                    pressed_row = None
                    highlighted = False
                elif pressed_row is not None and not highlighted and moved_max > ROW_HOLD_SLOP:
                    pass  # the finger is moving: likely a scroll, so never light the row
                elif (pressed_row is not None and not highlighted and not caught
                      and time.ticks_diff(time.ticks_ms(), pressed_at) >= ROW_HIGHLIGHT_DELAY_MS):
                    draw_row(pressed_row, True)
                    self.presto.update()
                    highlighted = True
                if dragging:
                    new_offset = min(max_offset, max(0, start_offset - dy))
                    if new_offset != offset:
                        scroll_to(new_offset)
                time.sleep_ms(10)
                self.touch.poll()

            was_caught, caught = caught, False
            if dragging:
                # released mid-drag: keep going at the finger's speed
                t0, first_y = samples[0]
                t1, last_y = samples[-1]
                elapsed = time.ticks_diff(t1, t0)
                speed = (first_y - last_y) / elapsed if elapsed > 0 else 0
                if abs(speed) >= FLING_MIN_SPEED:
                    caught = fling(speed)
                continue

            if pressed_button is not None:
                bx = pressed_button * bar_w
                if bottom <= y and bx <= x < bx + bar_w:
                    return ("bar", bar[pressed_button][1])
                draw_bar_button(pressed_button)  # slid off the button: cancel
                self.presto.update()
            elif pressed_row is not None and not was_caught:  # a touch that stopped a fling picks nothing
                if not highlighted:  # a quick tap: flash the row so it's clear what was picked
                    draw_row(pressed_row, True)
                    self.presto.update()
                    time.sleep_ms(TAP_FLASH_MS)
                return ("item", items[pressed_row][2])
