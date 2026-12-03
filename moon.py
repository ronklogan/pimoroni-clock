# Moon phase picture for the Presto bedroom clock.
#
# moon.ronklogan.com has a picture of the moon for every 6 hours (UTC):
#
#   https://moon.ronklogan.com/2026/12/02T18.png   (256 x 244, RGBA)
#
# The clock downloads the one nearest the current time, shrinks it to half
# size (the Presto's PNG decoder can't scale down), and keeps it in RAM
# with a dimmed copy for night. A new one is fetched every 6 hours while the
# network is up.
#
#   import moon
#   picture = moon.Moon(display)
#   if picture.due(utc) and online:
#       await picture.download(utc)       # asyncio: other tasks keep running
#   if picture.ready():
#       picture.load()                    # decode + shrink; then redraw all
#   if picture.visible(utc): picture.draw(x, center_y, dimmed)

import time
import micropython
from pngdec import PNG

import net

URL = "https://moon.ronklogan.com/{:04d}/{:02d}/{:02d}T{:02d}.png"
SLOT_SECONDS = 6 * 3600     # one picture per 6 hours
RETRY_SECONDS = 10 * 60     # after a failed download
MAX_AGE_SLOTS = 4           # stop showing a picture once it's a day old
BRIGHT = 16                 # brightness in 16ths: full
DIMMED = 6                  # and at night (about the clock's 0.4)


def slot_of(utc):
    # the 6-hour slot nearest a UTC time (device epoch)
    return (utc + SLOT_SECONDS // 2) // SLOT_SECONDS


@micropython.viper
def _shrink(src, dst, line: int, ow: int, oh: int, level: int):
    # Halve an RGB565 (big-endian) picture at the top left of the
    # framebuffer src into dst: each output pixel averages a 2x2 block, then
    # is scaled by level/16.
    s = ptr8(src)
    o = ptr8(dst)
    y = 0
    while y < oh:
        x = 0
        while x < ow:
            i = y * 2 * line + x * 4
            # the 2x2 block: (x, y), (x+1, y), (x, y+1), (x+1, y+1)
            v0 = (s[i] << 8) | s[i + 1]
            v1 = (s[i + 2] << 8) | s[i + 3]
            v2 = (s[i + line] << 8) | s[i + line + 1]
            v3 = (s[i + line + 2] << 8) | s[i + line + 3]
            r = (v0 >> 11) + (v1 >> 11) + (v2 >> 11) + (v3 >> 11)
            g = ((v0 >> 5) & 63) + ((v1 >> 5) & 63) + ((v2 >> 5) & 63) + ((v3 >> 5) & 63)
            b = (v0 & 31) + (v1 & 31) + (v2 & 31) + (v3 & 31)
            # average of 4, times level/16: multiply, then shift by 6
            r = (r * level) >> 6
            g = (g * level) >> 6
            b = (b * level) >> 6
            v = (r << 11) | (g << 5) | b
            j = (y * ow + x) * 2
            o[j] = v >> 8
            o[j + 1] = v & 255
            x += 1
        y += 1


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
        self.display = display
        self.frame = memoryview(display)
        _, height = display.get_bounds()
        self.line = len(self.frame) // height  # bytes per screen line
        self.slot = None        # slot of the picture we have
        self.pending = None     # (slot, PNG bytes) downloaded, not yet loaded
        self.retry_at = 0
        self.size = None        # (width, height) after shrinking
        self.bright = None
        self.dimmed = None

    def due(self, utc):
        # True when a newer picture should be downloaded
        return (slot_of(utc) != self.slot and utc >= self.retry_at
                and self.pending is None)

    def visible(self, utc):
        return self.slot is not None and slot_of(utc) - self.slot <= MAX_AGE_SLOTS

    async def download(self, utc):
        # Download the current picture; load() then decodes it. Lets other
        # asyncio tasks run meanwhile. True on success. Never raises.
        slot = slot_of(utc)
        year, month, day, hour = time.gmtime(slot * SLOT_SECONDS)[:4]
        url = URL.format(year, month, day, hour)
        try:
            self.pending = (slot, await net.get(url))
            return True
        except Exception as e:  # offline, missing picture, ...
            print("moon picture failed:", url, repr(e))
            self.retry_at = utc + RETRY_SECONDS
            return False

    def ready(self):
        return self.pending is not None

    def load(self):
        # Decode and shrink the downloaded picture. This uses the top left of
        # the framebuffer as scratch, so call it between frames and redraw
        # the whole screen afterwards. Never raises.
        slot, data = self.pending
        self.pending = None
        try:
            png = PNG(self.display)
            png.open_RAM(data)
            width, height = png.get_width(), png.get_height()
            self.display.set_pen(self.display.create_pen(0, 0, 0))
            self.display.rectangle(0, 0, width, height)  # transparent = black
            png.decode(0, 0)

            ow, oh = width // 2, height // 2
            bright = bytearray(ow * oh * 2)
            dimmed = bytearray(ow * oh * 2)
            _shrink(self.frame, bright, self.line, ow, oh, BRIGHT)
            _shrink(self.frame, dimmed, self.line, ow, oh, DIMMED)
        except Exception as e:  # a bad PNG
            print("moon picture failed:", repr(e))
            self.retry_at = time.time() + RETRY_SECONDS
            return
        self.size = (ow, oh)
        self.bright, self.dimmed = bright, dimmed
        self.slot = slot

    def draw(self, x, center_y, dimmed=False):
        # copy the picture into the framebuffer, its left edge at x
        ow, oh = self.size
        start = (center_y - oh // 2) * self.line + x * 2
        _blit(self.frame, self.dimmed if dimmed else self.bright, start, self.line, ow * 2, oh)
