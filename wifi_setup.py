# On-screen Wi-Fi setup for the Presto bedroom clock.
#
# Swipe down from the top of the clock to open it: pick a network from a
# scanned list, type the password on the on-screen keyboard, and the clock connects and
# remembers it in wifi.json on the Presto (which takes priority over the
# WIFI_SSID / WIFI_PASSWORD in secrets.py).
#
#   import wifi_setup
#   wifi_setup.connect()        # connect with the saved network, True/False
#   wifi_setup.check()          # non-blocking: True if connected, else keeps
#                               # retrying the saved network in the background
#   wifi_setup.run(presto)      # open the setup screens, True if it connected,
#                               # False if canceled

import time
import json
import network

from ui import Screen, hit

CONFIG_FILE = "wifi.json"
CONNECT_TIMEOUT = 20        # seconds to wait for a connection
RETRY_MS = 30_000           # check(): how often to retry the saved network
MAX_PASSWORD = 63           # longest WPA2 passphrase

last_error = ""
_attempt_at = None          # ticks_ms of check()'s last attempt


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


def _wait_until(condition, timeout_ms):
    # True as soon as condition() is true, False if it isn't within timeout_ms
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
    while not condition():
        if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
            return False
        time.sleep_ms(10)
    return True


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
    if wlan.isconnected():  # e.g. still connected after a soft reset
        if wlan.config("ssid") == ssid and not _wait_until(lambda: not wlan.isconnected(), 500):
            last_error = ""
            return True  # already on that network: dropping and rejoining can fail
        wlan.disconnect()
        _wait_until(lambda: not wlan.isconnected(), 2000)
    if password:
        wlan.connect(ssid, password)
    else:
        wlan.connect(ssid)  # open network

    wrong_password = getattr(network, "STAT_WRONG_PASSWORD", None)
    deadline = time.ticks_add(time.ticks_ms(), timeout * 1000)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        # Right after a reconnect the chip can briefly report the old link as
        # still up, and then drop it (a real join takes about 3 s), so only
        # trust a connection that's still there half a second later
        if wlan.isconnected() and not _wait_until(lambda: not wlan.isconnected(), 500):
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


def start_connect():
    # Start joining the saved network and return at once (the Wi-Fi chip
    # carries on by itself). False if no network is saved.
    global _attempt_at
    _attempt_at = time.ticks_ms()
    ssid, password = load_credentials()
    if not ssid:
        return False
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        wlan.disconnect()  # drop a stalled attempt before starting over
        if password:
            wlan.connect(ssid, password)
        else:
            wlan.connect(ssid)
    return True


def check():
    # Non-blocking, cheap enough to call many times a second: True if
    # connected; otherwise retries the saved network every RETRY_MS.
    if network.WLAN(network.STA_IF).isconnected():
        return True
    if _attempt_at is None or time.ticks_diff(time.ticks_ms(), _attempt_at) >= RETRY_MS:
        start_connect()
    return False


def scan():
    # Returns [(name, rssi, secured)], the saved network first, then
    # strongest first, one entry per name.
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
    saved = load_credentials()[0]
    networks.sort(key=lambda n: (n[0] != saved, -n[1]))  # saved one first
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


def _bars(rssi):
    if rssi >= -55:
        return 4
    if rssi >= -65:
        return 3
    if rssi >= -75:
        return 2
    return 1


class _UI(Screen):
    # Wi-Fi screens; drawing and touch helpers come from ui.Screen

    # --- screens -----------------------------------------------------------

    def pick_network(self, networks, message, retry=False):
        # Returns (name, secured), "rescan", "retry", or None to cancel.
        # retry: add a Retry button that tries the saved network again.
        page = 0
        pages = max(1, (len(networks) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
        saved = load_credentials()[0]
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
                room = self.w - 80
                if name == saved:  # tag the saved network
                    label_w = self.width("Saved", 2)
                    room -= label_w + 12
                    self.text("Saved", self.w - 62 - label_w, y + 18, 2, self.DIM)
                self.text(self.fit(name, room, 3), 14, y + 13, 3)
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
            # Cancel, [Retry,] Rescan share the space between < and >
            bar = [("Cancel", "cancel")] + ([("Retry", "retry")] if retry else []) + [("Rescan", "rescan")]
            bw = (self.w - 160) // len(bar)
            scale = 3 if all(self.width(label, 3) <= bw - 16 for label, _ in bar) else 2
            for i, (label, kind) in enumerate(bar):
                self.button(label, 80 + i * bw, y, bw, BAR_H, self.KEY, scale)
                buttons.append((80 + i * bw, y, bw, BAR_H, (kind,)))
            self.presto.update()

            tap = self.wait_tap()
            if tap is None:
                return None  # idle timeout, or the saved network came back
            action = hit(buttons, tap)
            if action is None:
                continue
            kind = action[0]
            if kind == "pick":
                return action[1], action[2]
            if kind == "cancel":
                return None
            if kind in ("rescan", "retry"):
                return kind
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

        def draw_box():
            # text box: show the end of the password, with a cursor
            self.display.set_pen(self.ROW)
            self.display.rectangle(8, 80, self.w - 16, 64)
            shown = password if show else "*" * len(password)
            self.text(self.fit_end(shown + "_", self.w - 40, 3), 20, 100, 3)

        def draw_key(key, pressed=False):
            label, x, y, w, h, action = key
            kind = action[0]
            if pressed:  # inverted while the finger is down
                pen, text_pen = self.FG, self.BG
            elif kind == "ok" or (kind == "shift" and shift):
                pen, text_pen = self.ACCENT, self.ACCENT_TEXT
            elif kind == "char" and action[1] != " ":
                pen, text_pen = self.KEY, None
            else:
                pen, text_pen = self.KEY_ALT, None
            # clear the 2px gap around the key first, so a pressed key's
            # edges don't linger when it's redrawn
            self.display.set_pen(self.BG)
            self.display.rectangle(x, y, w, h)
            self.button(label, x, y, w, h, pen, 3 if len(label) == 1 else 2, text_pen)

        redraw_all = True
        while True:
            if redraw_all:
                keys = self.keyboard_keys(symbols, shift, show)
                self.clear()
                self.text("Password for", 10, 8, 2, self.DIM)
                self.text(self.fit(ssid, self.w - 20, 3), 10, 30, 3, self.ACCENT)
                draw_box()
                for key in keys:
                    draw_key(key)
                self.presto.update()
                redraw_all = False

            press = self.wait_press()
            if press is None:
                return None
            key = hit([k[1:5] + (k,) for k in keys], press)
            if key is None:
                self.wait_release()
                continue
            draw_key(key, pressed=True)
            self.presto.update()
            self.wait_release()

            kind = key[5][0]
            if kind == "char":
                if len(password) < MAX_PASSWORD:
                    password += key[5][1]
                if shift:
                    shift = False  # one-shot shift, like a phone
                    redraw_all = True  # key labels go back to lower case
            elif kind == "del":
                password = password[:-1]
            elif kind == "shift":
                shift = not shift
                redraw_all = True
            elif kind == "symbols":
                symbols = not symbols
                shift = False
                redraw_all = True
            elif kind == "show":
                show = not show
                redraw_all = True
            elif kind == "cancel":
                return None
            elif kind == "ok":
                return password
            if not redraw_all:  # a plain key: restore it and update the box
                draw_key(key)
                draw_box()
                self.presto.update()

    def flow(self, message, watch):
        saved = load_credentials()[0]
        while True:
            self.status("Scanning...")
            try:
                networks = scan()
            except OSError:
                networks = []
            if watch:  # while the list is up, keep trying the saved network
                self.background = check
            try:
                choice = self.pick_network(networks, message, retry=watch and bool(saved))
            finally:
                self.background = None
            message = None
            if choice == "rescan":
                continue
            if choice == "retry":  # the saved network, with its saved password
                self.status("Connecting to", saved)
                if connect():
                    self.status("Connected!", saved)
                    time.sleep(1.5)
                    return True
                message = "Not connected: " + last_error
                continue
            if choice is None:
                if watch and network.WLAN(network.STA_IF).isconnected():
                    self.status("Connected!", load_credentials()[0] or "")
                    time.sleep(1.5)
                    return True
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


def run(presto, message=None, watch=False):
    # Show the Wi-Fi setup screens. Returns True if a network was joined,
    # False if they were canceled (or closed after 5 idle minutes).
    # watch=True: while the network list is up, keep retrying the saved
    # network, and close the screens if it connects; a Retry button tries it
    # again at once. Compare load_credentials() before and after to tell
    # whether a different network was joined.
    # The caller should redraw its own screen afterwards.
    ui = _UI(presto)
    ui.wait_release()  # the finger that opened us may still be down
    joined = ui.flow(message, watch)
    if not joined and not network.WLAN(network.STA_IF).isconnected():
        # a failed attempt dropped the old connection; start getting it back
        # without waiting for it
        start_connect()
    ui.clear()
    presto.update()
    return joined
