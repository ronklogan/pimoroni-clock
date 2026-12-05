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
# The clock downloads the one nearest the current time and keeps it in RAM
# with a dimmed copy for night. A new one is fetched every 6 hours while the
# network is up. If there's no picture for the time (or no network), the
# moon simply isn't shown, and it tries again in 10 minutes.
#
#   import moon
#   picture = moon.Moon(display)
#   if picture.due(utc) and online:
#       await picture.download(utc)       # True when there's a new picture
#   if picture.visible(utc): picture.draw(x, center_y, dimmed)

import time
import micropython

import config
import net

URL = config.MOON_URL       # filled in with year, month, day, hour; None: no moon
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
def _blit(dst, src, start: int, line: int, row: int, rows: int):
    # copy rows of row bytes from src into the framebuffer dst at start
    d = ptr8(dst)
    s = ptr8(src)
    j = 0
    r = 0
    while r < rows:
        i = start + r * line
        k = 0
        while k < row:
            d[i + k] = s[j]
            j += 1
            k += 1
        r += 1


class Moon:
    def __init__(self, display):
        self.frame = memoryview(display)
        _, height = display.get_bounds()
        self.line = len(self.frame) // height  # bytes per screen line
        self.slot = None        # slot of the picture we have
        self.retry_at = 0
        self.size = (SIZE, SIZE)
        self.bright = None
        self.dimmed = bytearray(SIZE * SIZE * 2)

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
        _dim(data, self.dimmed, SIZE * SIZE, DIMMED)
        self.bright = data
        self.slot = slot
        return True

    def draw(self, x, center_y, dimmed=False):
        # copy the picture into the framebuffer, its left edge at x
        start = (center_y - SIZE // 2) * self.line + x * 2
        _blit(self.frame, self.dimmed if dimmed else self.bright, start, self.line, SIZE * 2, SIZE)
