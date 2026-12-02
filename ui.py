# Shared drawing and touch helpers for the clock's setup screens
# (wifi_setup.py, tz_picker.py). Uses the built-in bitmap8 font.

import time

IDLE_TIMEOUT_MS = 120_000   # setup screens close after 2 minutes with no taps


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
        d.set_font("bitmap8")

    # --- drawing -----------------------------------------------------------

    def clear(self):
        self.display.set_pen(self.BG)
        self.display.clear()

    def text(self, s, x, y, scale=3, pen=None):
        self.display.set_pen(self.FG if pen is None else pen)
        self.display.text(s, x, y, -1, scale)

    def center_text(self, s, cx, cy, scale=3, pen=None):
        width = self.display.measure_text(s, scale)
        self.text(s, int(cx - width // 2), int(cy - 4 * scale), scale, pen)

    def fit(self, s, width, scale):
        # trim s to fit in width pixels (bitmap8 is 6px per char at scale 1)
        max_chars = width // (6 * scale)
        return s if len(s) <= max_chars else s[:max_chars - 2] + ".."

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

    # --- touch -------------------------------------------------------------

    def wait_release(self):
        while True:
            self.touch.poll()
            if not self.touch.state:
                return
            time.sleep_ms(20)

    def wait_press(self):
        # wait for a finger to go down; (x, y), or None after the idle timeout
        start = time.ticks_ms()
        while True:
            self.touch.poll()
            if self.touch.state:
                return self.touch.x, self.touch.y
            if time.ticks_diff(time.ticks_ms(), start) > IDLE_TIMEOUT_MS:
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
        #   bar:      [(label, action)] buttons along the bottom
        #   start:    index of the row to scroll into view first
        #   selected: value of a row to highlight (e.g. the current setting)
        # Returns ("item", value), ("bar", action), or None on idle timeout.
        top, row_h, bar_h = 64, 56, 70
        bottom = self.h - bar_h
        view_h = bottom - top
        max_offset = max(0, len(items) * row_h - view_h)
        offset = min(max_offset, max(0, start * row_h - view_h // 2 + row_h // 2))
        bar_w = self.w // max(1, len(bar))

        def draw():
            self.clear()
            first = offset // row_h
            for i in range(first, min(len(items), first + view_h // row_h + 2)):
                label, right, value = items[i]
                y = top + i * row_h - offset
                is_selected = selected is not None and value == selected
                self.display.set_pen(self.KEY_ALT if is_selected else self.ROW)
                self.display.rectangle(4, y + 2, self.w - 16, row_h - 4)
                right_w = len(right) * 12 + 16 if right else 0
                scale = 3 if len(label) * 18 <= self.w - 40 - right_w else 2
                self.text(self.fit(label, self.w - 40 - right_w, scale), 14, y + row_h // 2 - 4 * scale, scale,
                          self.ACCENT if is_selected else None)
                if right:
                    self.text(right, self.w - 18 - right_w + 8, y + row_h // 2 - 8, 2, self.DIM)
            # cover rows that slid under the title or the button bar
            self.display.set_pen(self.BG)
            self.display.rectangle(0, 0, self.w, top)
            self.display.rectangle(0, bottom, self.w, bar_h)
            self.text(self.fit(title, self.w - 20, 3), 10, 6, 3, self.ACCENT)
            if subtitle:
                self.text(self.fit(subtitle, self.w - 20, 2), 10, 38, 2, self.DIM)
            if max_offset:  # scrollbar
                thumb = max(30, view_h * view_h // (view_h + max_offset))
                y = top + (view_h - thumb) * offset // max_offset
                self.display.set_pen(self.DIM)
                self.display.rectangle(self.w - 8, y, 4, thumb)
            for i, (label, _) in enumerate(bar):
                self.button(label, i * bar_w, bottom, bar_w, bar_h, self.KEY)
            self.presto.update()

        draw()
        while True:
            press = self.wait_press()
            if press is None:
                return None
            x0, y0 = press
            start_offset = offset
            dragging = False
            while self.touch.state:
                dy = self.touch.y - y0
                if not dragging and abs(dy) > 12 and top <= y0 < bottom:
                    dragging = True
                if dragging:
                    new_offset = min(max_offset, max(0, start_offset - dy))
                    if new_offset != offset:
                        offset = new_offset
                        draw()
                time.sleep_ms(10)
                self.touch.poll()
            if dragging:
                continue
            if y0 >= bottom:
                if bar:
                    return ("bar", bar[min(len(bar) - 1, x0 // bar_w)][1])
            elif y0 >= top:
                i = (y0 - top + offset) // row_h
                if i < len(items):
                    return ("item", items[i][2])
