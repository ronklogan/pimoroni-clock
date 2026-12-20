# Moon phase picture for the Presto bedroom clock.
#
# MOON_URL (config.py) has a picture of the moon for every 6 hours (UTC), as a
# 128 x 128 raw RGB565 file (2 bytes a pixel, big-endian, top row first, no
# header) on a black background, the same format as the Presto's screen, e.g.
#
#   https://moon.ronklogan.com/2026/12/02T18.rgb565
#
# With MOON_URL = None there's no moon.
#
# The clock downloads the one nearest the current time and keeps it in RAM.
# With MOON_TINT (config.py) on, it's drawn in the digits' color: each pixel's
# brightness scales that color, so the bright face is the full color, craters
# are darker shades of it and the black background stays black. A dimmed copy
# is kept for night. A new one is fetched every 6 hours while the
# network is up. If there's no picture for the time (or no network), the
# moon simply isn't shown, and it tries again in 10 minutes.
#
#   import moon
#   picture = moon.Moon(display)
#   if picture.due(utc) and online:
#       await picture.download(utc)       # True when there's a new picture
#   if picture.visible(utc): picture.draw(x, center_y, dimmed, (hue, sat), south)

import time
import micropython

import config
import net

URL = config.MOON_URL       # filled in with year, month, day, hour; None: no moon
TINT = getattr(config, "MOON_TINT", True)  # draw it in the digits' color
SIZE = 128                  # pixels on each side
SLOT_SECONDS = 6 * 3600     # one picture per 6 hours
RETRY_SECONDS = 10 * 60     # after a failed download
MAX_AGE_SLOTS = 4           # stop showing a picture once it's a day old
DIMMED = 6                  # night brightness in 16ths (about the clock's 0.4)


def slot_of(utc):
    # the 6-hour slot nearest a UTC time (device epoch)
    return (utc + SLOT_SECONDS // 2) // SLOT_SECONDS


@micropython.viper
def _dim(src, dst, pixels: int, level: int):
    # Copy RGB565 (big-endian) pixels from src to dst, each color scaled by
    # level/16
    s = ptr8(src)
    o = ptr8(dst)
    i = 0
    end = pixels * 2
    while i < end:
        v = (s[i] << 8) | s[i + 1]
        r = ((v >> 11) * level) >> 4
        g = (((v >> 5) & 63) * level) >> 4
        b = ((v & 31) * level) >> 4
        v = (r << 11) | (g << 5) | b
        o[i] = v >> 8
        o[i + 1] = v & 255
        i += 2


@micropython.viper
def _tint(src, dst, pixels: int, r: int, g: int, b: int):
    # Copy RGB565 (big-endian) pixels from src to dst in one color: each
    # pixel's brightness (0-255) scales the color r, g, b (each 0-255)
    s = ptr8(src)
    o = ptr8(dst)
    i = 0
    end = pixels * 2
    while i < end:
        v = (s[i] << 8) | s[i + 1]
        lum = (((v >> 8) & 0xF8) * 77 + ((v >> 3) & 0xFC) * 150 + ((v << 3) & 0xF8) * 29) >> 8
        v = (((r * lum) >> 8) & 0xF8) << 8 | (((g * lum) >> 8) & 0xFC) << 3 | ((b * lum) >> 8) >> 3
        o[i] = v >> 8
        o[i + 1] = v & 255
        i += 2


def rgb(hue, sat):
    # (r, g, b), each 0-255, for a hue and saturation (0-1) at full brightness,
    # matching PicoGraphics' create_pen_hsv
    i = int(hue * 6)
    f = hue * 6 - i
    p = 1 - sat
    q = 1 - sat * f
    t = 1 - sat * (1 - f)
    r, g, b = ((1, t, p), (q, 1, p), (p, 1, t), (p, q, 1), (t, p, 1), (1, p, q))[i % 6]
    return int(r * 255), int(g * 255), int(b * 255)


@micropython.viper
def _blit(dst, src, start: int, line: int, row: int, rows: int, turned: int):
    # copy rows of row bytes from src into the framebuffer dst at start;
    # turned: upside down (by 180 degrees), reading the pixels last to first
    d = ptr8(dst)
    s = ptr8(src)
    j = 0
    step = 2
    if turned:
        j = rows * row - 2
        step = -2
    r = 0
    while r < rows:
        i = start + r * line
        k = 0
        while k < row:
            d[i + k] = s[j]
            d[i + k + 1] = s[j + 1]
            j += step
            k += 2
        r += 1


class Moon:
    def __init__(self, display):
        self.frame = memoryview(display)
        _, height = display.get_bounds()
        self.line = len(self.frame) // height  # bytes per screen line
        self.slot = None        # slot of the picture we have
        self.retry_at = 0
        self.size = (SIZE, SIZE)
        self.picture = None     # as downloaded
        self.bright = None      # as drawn by day
        self.dimmed = bytearray(SIZE * SIZE * 2)
        self.color = None       # (hue, sat) bright and dimmed are tinted for

    def due(self, utc):
        # True when a newer picture should be downloaded
        return bool(URL) and slot_of(utc) != self.slot and utc >= self.retry_at

    def visible(self, utc):
        return self.slot is not None and slot_of(utc) - self.slot <= MAX_AGE_SLOTS

    async def download(self, utc):
        # Download the current picture; other asyncio tasks run meanwhile.
        # True when there's a new picture to draw. Never raises.
        slot = slot_of(utc)
        year, month, day, hour = time.gmtime(slot * SLOT_SECONDS)[:4]
        url = URL.format(year, month, day, hour)
        try:
            data = await net.get(url)
            if len(data) != SIZE * SIZE * 2:
                raise ValueError("{} bytes".format(len(data)))
        except Exception as e:  # offline, no picture for this time, ...
            print("moon picture failed:", url, repr(e))
            self.retry_at = utc + RETRY_SECONDS
            return False
        self.picture = data
        self.slot = slot
        if TINT:
            self.color = None   # tinted on the next draw
        else:
            _dim(data, self.dimmed, SIZE * SIZE, DIMMED)
            self.bright = data
        return True

    def tint(self, color):
        # make the day and night copies in color (hue, sat); a few ms
        if self.bright is None or self.bright is self.picture:
            self.bright = bytearray(SIZE * SIZE * 2)
        r, g, b = rgb(*color)
        _tint(self.picture, self.bright, SIZE * SIZE, r, g, b)
        _tint(self.picture, self.dimmed, SIZE * SIZE,
              r * DIMMED >> 4, g * DIMMED >> 4, b * DIMMED >> 4)
        self.color = color

    def draw(self, x, center_y, dimmed=False, color=None, south=False):
        # copy the picture into the framebuffer, its left edge at x, tinted
        # (hue, sat) when MOON_TINT is on; south: as seen from the southern
        # hemisphere
        if TINT and (color != self.color or self.bright is None):
            self.tint(color or (0.0, 0.0))  # no color given: white
        start = (center_y - SIZE // 2) * self.line + x * 2
        _blit(self.frame, self.dimmed if dimmed else self.bright, start, self.line, SIZE * 2, SIZE,
              1 if south else 0)
