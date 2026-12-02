# On-screen Wi-Fi setup for the Presto bedroom clock.
#
# Swipe down from the top of the clock to open it: pick a network from a
# scanned list, type the password on the on-screen keyboard, and the clock connects and
# remembers it in wifi.json on the Presto (which takes priority over the
# WIFI_SSID / WIFI_PASSWORD in secrets.py).
#
#   import wifi_setup
#   wifi_setup.connect()        # connect with the saved network, True/False
#   wifi_setup.run(presto)      # open the setup screens, True if it connected

import time
import json
import network

CONFIG_FILE = "wifi.json"
CONNECT_TIMEOUT = 20        # seconds to wait for a connection
IDLE_TIMEOUT_MS = 120_000   # leave setup after 2 minutes with no taps
MAX_PASSWORD = 63           # longest WPA2 passphrase

last_error = ""


# ---------------------------------------------------------------------------
# Credentials and connecting

def load_credentials():
    # wifi.json (written by the setup screens) wins over secrets.py
    try:
        with open(CONFIG_FILE) as f:
            saved = json.load(f)
        return saved["ssid"], saved.get("password", "")
    except (OSError, ValueError, KeyError):
        pass
    try:
        import secrets
        return secrets.WIFI_SSID, secrets.WIFI_PASSWORD
    except (ImportError, AttributeError):
        return None, None


def save_credentials(ssid, password):
    with open(CONFIG_FILE, "w") as f:
        json.dump({"ssid": ssid, "password": password}, f)


def connect(ssid=None, password=None, timeout=CONNECT_TIMEOUT):
    # Connect to ssid, or to the saved network if none is given.
    global last_error
    if ssid is None:
        ssid, password = load_credentials()
    if not ssid:
        last_error = "No Wi-Fi network saved"
        return False

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        wlan.disconnect()
    if password:
        wlan.connect(ssid, password)
    else:
        wlan.connect(ssid)  # open network

    wrong_password = getattr(network, "STAT_WRONG_PASSWORD", None)
    deadline = time.ticks_add(time.ticks_ms(), timeout * 1000)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        if wlan.isconnected():
            last_error = ""
            return True
        if wrong_password is not None and wlan.status() == wrong_password:
            last_error = "Wrong password"
            wlan.disconnect()
            return False
        time.sleep_ms(250)

    last_error = "Timed out"
    wlan.disconnect()
    return False


def scan():
    # Returns [(name, rssi, secured)], strongest first, one entry per name.
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    best = {}
    for entry in wlan.scan():
        raw_name, rssi, security = entry[0], entry[3], entry[4]
        try:
            name = raw_name.decode()
        except UnicodeError:
            continue
        if not name:
            continue  # hidden network
        if name not in best or rssi > best[name][0]:
            best[name] = (rssi, security != 0)
    networks = [(name, rssi, secured) for name, (rssi, secured) in best.items()]
    networks.sort(key=lambda n: -n[1])
    return networks


# ---------------------------------------------------------------------------
# Screens

ROW_H = 50
LIST_TOP = 60
ROWS_PER_PAGE = 7   # 60 + 7 * 50 = 410, leaving a 70px button bar
BAR_H = 70

KEY_W = 48          # 10 keys across a 480px screen
KEY_H = 62
KB_TOP = 170        # 5 rows of keys fill 170..480
SIDE_W = 72         # Shift / Del keys on the fourth row

LETTERS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
SYMBOLS = ("!@#$%^&*()", "-_=+[]{}\\|", ";:'\",.<>/", "?`~")


def _hit(buttons, tap):
    x, y = tap
    for bx, by, bw, bh, action in buttons:
        if bx <= x < bx + bw and by <= y < by + bh:
            return action
    return None


def _bars(rssi):
    if rssi >= -55:
        return 4
    if rssi >= -65:
        return 3
    if rssi >= -75:
        return 2
    return 1


class _UI:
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

    # --- drawing helpers ---------------------------------------------------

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

    # --- touch helpers -----------------------------------------------------

    def wait_release(self):
        while True:
            self.touch.poll()
            if not self.touch.state:
                return
            time.sleep_ms(20)

    def wait_tap(self):
        # (x, y) where the finger went down, or None after the idle timeout
        start = time.ticks_ms()
        while True:
            self.touch.poll()
            if self.touch.state:
                x, y = self.touch.x, self.touch.y
                self.wait_release()
                return x, y
            if time.ticks_diff(time.ticks_ms(), start) > IDLE_TIMEOUT_MS:
                return None
            time.sleep_ms(20)

    # --- screens -----------------------------------------------------------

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

    def pick_network(self, networks, message):
        # Returns (name, secured), "rescan", or None to cancel.
        page = 0
        pages = max(1, (len(networks) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
        while True:
            self.clear()
            self.text("Wi-Fi networks", 10, 8, 3, self.ACCENT)
            if message:
                self.text(self.fit(message, self.w - 20, 2), 10, 38, 2, self.DIM)
            elif pages > 1:
                self.text("Page {} of {}".format(page + 1, pages), 10, 38, 2, self.DIM)

            buttons = []
            shown = networks[page * ROWS_PER_PAGE:(page + 1) * ROWS_PER_PAGE]
            for i, (name, rssi, secured) in enumerate(shown):
                y = LIST_TOP + i * ROW_H
                self.display.set_pen(self.ROW)
                self.display.rectangle(4, y + 2, self.w - 8, ROW_H - 4)
                self.text(self.fit(name, self.w - 80, 3), 14, y + 13, 3)
                self.draw_bars(self.w - 50, y + ROW_H - 12, _bars(rssi))
                buttons.append((0, y, self.w, ROW_H, ("pick", name, secured)))
            if not networks:
                self.center_text("No networks found", self.w // 2, 200, 3, self.DIM)

            y = self.h - BAR_H
            if pages > 1:
                self.button("<", 0, y, 80, BAR_H, self.KEY if page > 0 else self.ROW)
                self.button(">", self.w - 80, y, 80, BAR_H, self.KEY if page < pages - 1 else self.ROW)
                buttons.append((0, y, 80, BAR_H, ("prev",)))
                buttons.append((self.w - 80, y, 80, BAR_H, ("next",)))
            self.button("Cancel", 80, y, 160, BAR_H, self.KEY)
            self.button("Rescan", 240, y, 160, BAR_H, self.KEY)
            buttons.append((80, y, 160, BAR_H, ("cancel",)))
            buttons.append((240, y, 160, BAR_H, ("rescan",)))
            self.presto.update()

            tap = self.wait_tap()
            if tap is None:
                return None
            action = _hit(buttons, tap)
            if action is None:
                continue
            kind = action[0]
            if kind == "pick":
                return action[1], action[2]
            if kind == "cancel":
                return None
            if kind == "rescan":
                return "rescan"
            if kind == "prev" and page > 0:
                page -= 1
            elif kind == "next" and page < pages - 1:
                page += 1

    def draw_bars(self, x, bottom, level):
        for i in range(4):
            height = 8 + i * 6
            self.display.set_pen(self.FG if i < level else self.DIM)
            self.display.rectangle(x + i * 9, bottom - height, 6, height)

    def keyboard_keys(self, symbols, shift, show):
        keys = []
        rows = SYMBOLS if symbols else LETTERS
        for r, chars in enumerate(rows):
            y = KB_TOP + r * KEY_H
            if r < 3:
                x = (self.w - len(chars) * KEY_W) // 2
            else:
                if not symbols:
                    keys.append(("Shift", 0, y, SIDE_W, KEY_H, ("shift",)))
                keys.append(("Del", self.w - SIDE_W, y, SIDE_W, KEY_H, ("del",)))
                x = SIDE_W + (self.w - 2 * SIDE_W - len(chars) * KEY_W) // 2
            for ch in chars:
                ch = ch.upper() if shift else ch
                keys.append((ch, x, y, KEY_W, KEY_H, ("char", ch)))
                x += KEY_W

        y = KB_TOP + 4 * KEY_H
        keys.append(("Cancel", 0, y, 96, KEY_H, ("cancel",)))
        keys.append(("abc" if symbols else "#+=", 96, y, 72, KEY_H, ("symbols",)))
        keys.append(("space", 168, y, 144, KEY_H, ("char", " ")))
        keys.append(("Hide" if show else "Show", 312, y, 72, KEY_H, ("show",)))
        keys.append(("Join", 384, y, 96, KEY_H, ("ok",)))
        return keys

    def enter_password(self, ssid, password=""):
        # Returns the typed password, or None to go back.
        symbols = False
        shift = False
        show = True
        while True:
            self.clear()
            self.text("Password for", 10, 8, 2, self.DIM)
            self.text(self.fit(ssid, self.w - 20, 3), 10, 30, 3, self.ACCENT)

            # text box: show the end of the password, with a cursor
            self.display.set_pen(self.ROW)
            self.display.rectangle(8, 80, self.w - 16, 64)
            shown = password if show else "*" * len(password)
            max_chars = (self.w - 40) // 18 - 1
            self.text(shown[-max_chars:] + "_", 20, 100, 3)

            keys = self.keyboard_keys(symbols, shift, show)
            for label, x, y, w, h, action in keys:
                kind = action[0]
                if kind == "ok":
                    pen, text_pen = self.ACCENT, self.ACCENT_TEXT
                elif kind == "shift" and shift:
                    pen, text_pen = self.ACCENT, self.ACCENT_TEXT
                elif kind == "char" and action[1] != " ":
                    pen, text_pen = self.KEY, None
                else:
                    pen, text_pen = self.KEY_ALT, None
                scale = 3 if len(label) == 1 else 2
                self.button(label, x, y, w, h, pen, scale, text_pen)
            self.presto.update()

            tap = self.wait_tap()
            if tap is None:
                return None
            action = _hit([key[1:] for key in keys], tap)  # drop the labels
            if action is None:
                continue
            kind = action[0]
            if kind == "char":
                if len(password) < MAX_PASSWORD:
                    password += action[1]
                shift = False  # one-shot shift, like a phone
            elif kind == "del":
                password = password[:-1]
            elif kind == "shift":
                shift = not shift
            elif kind == "symbols":
                symbols = not symbols
                shift = False
            elif kind == "show":
                show = not show
            elif kind == "cancel":
                return None
            elif kind == "ok":
                return password

    def flow(self, message):
        while True:
            self.status("Scanning...")
            try:
                networks = scan()
            except OSError:
                networks = []
            choice = self.pick_network(networks, message)
            message = None
            if choice == "rescan":
                continue
            if choice is None:
                return False

            name, secured = choice
            password = ""
            while True:
                if secured:
                    password = self.enter_password(name, password)
                    if password is None:
                        break  # back to the network list
                self.status("Connecting to", name)
                if connect(name, password):
                    save_credentials(name, password)
                    self.status("Connected!", name)
                    time.sleep(1.5)
                    return True
                if not self.ask(last_error or "Couldn't connect", name, "Try again", "Back"):
                    break


def run(presto, message=None):
    # Show the Wi-Fi setup screens. Returns True if a network was joined.
    # The caller should redraw its own screen afterwards.
    ui = _UI(presto)
    ui.wait_release()  # the finger that opened us may still be down
    joined = ui.flow(message)
    if not joined and not network.WLAN(network.STA_IF).isconnected():
        # a failed attempt dropped the old connection; go back to it
        ui.status("Reconnecting...")
        connect()
    ui.clear()
    presto.update()
    return joined
