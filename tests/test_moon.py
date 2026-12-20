"""Checks the moon picture's tinting and drawing in moon.py, on a computer (not the Presto).

    python3 -m unittest discover tests      (from the repo root)

The viper functions run as plain Python here, with stand-ins for the
micropython, config and net modules.
"""

import builtins
import colorsys
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

micropython = types.ModuleType("micropython")
micropython.viper = lambda f: f
sys.modules.setdefault("micropython", micropython)
config = types.ModuleType("config")
config.MOON_URL = None
config.MOON_TINT = True
sys.modules.setdefault("config", config)
sys.modules.setdefault("net", types.ModuleType("net"))
builtins.ptr8 = lambda buffer: buffer  # viper's byte pointer
import moon  # noqa: E402


def pixel(r, g, b):
    # one big-endian RGB565 pixel from 8-bit colors
    v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return bytes((v >> 8, v & 255))


def unpack(data, i=0):
    v = (data[i] << 8) | data[i + 1]
    return (v >> 11) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3


class TintTests(unittest.TestCase):
    def tint(self, src, color):
        out = bytearray(len(src))
        moon._tint(src, out, len(src) // 2, *color)
        return out

    def test_black_stays_black(self):
        self.assertEqual(unpack(self.tint(pixel(0, 0, 0), (255, 170, 0))), (0, 0, 0))

    def test_white_becomes_the_color(self):
        r, g, b = unpack(self.tint(pixel(255, 255, 255), (255, 170, 0)))
        self.assertGreaterEqual(r, 240)
        self.assertTrue(160 <= g <= 172, g)
        self.assertEqual(b, 0)

    def test_grey_is_a_darker_shade(self):
        r, g, b = unpack(self.tint(pixel(128, 128, 128), (0, 0, 255)))
        self.assertEqual((r, g), (0, 0))
        self.assertTrue(112 <= b <= 136, b)

    def test_brightness_order_is_kept(self):
        src = b"".join(pixel(v, v, v) for v in (0, 60, 120, 180, 240))
        out = self.tint(src, (0, 255, 0))
        greens = [unpack(out, i)[1] for i in range(0, len(out), 2)]
        self.assertEqual(greens, sorted(greens))
        self.assertLess(greens[0], greens[-1])


class RgbTests(unittest.TestCase):
    def test_matches_colorsys(self):
        for hue in (0.0, 0.125, 0.33, 0.5, 0.66, 0.9, 0.999):
            for sat in (0.0, 0.5, 1.0):
                want = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue, sat, 1.0))
                got = moon.rgb(hue, sat)
                for a, b in zip(got, want):
                    self.assertLessEqual(abs(a - b), 1, (hue, sat, got, want))


class MoonTests(unittest.TestCase):
    def make(self):
        class Display(bytearray):
            def get_bounds(self):
                return 480, 480
        picture = moon.Moon(Display(480 * 480 * 2))
        picture.picture = pixel(255, 255, 255) * (moon.SIZE * moon.SIZE)
        picture.slot = 0
        return picture

    def test_draw_tints_in_the_given_color(self):
        picture = self.make()
        picture.draw(0, moon.SIZE // 2, False, (0.66, 1.0))
        self.assertEqual(picture.color, (0.66, 1.0))
        r, g, b = unpack(picture.bright)
        self.assertTrue(b > 200 and r < 40, (r, g, b))
        dr, dg, db = unpack(picture.dimmed)
        self.assertTrue(db < b, (db, b))

        picture.draw(0, moon.SIZE // 2, False, (0.0, 1.0))
        r, g, b = unpack(picture.bright)
        self.assertTrue(r > 200 and b < 40, (r, g, b))
        self.assertEqual(picture.color, (0.0, 1.0))

    def test_south_turns_the_picture_around(self):
        size = moon.SIZE
        shots = []
        for south in (False, True):
            picture = self.make()
            # every pixel its own color, in its own colors (no tint)
            picture.bright = b"".join(i.to_bytes(2, "big") for i in range(size * size))
            picture.color = (0.0, 0.0)
            picture.draw(20, 100, False, (0.0, 0.0), south)
            rows = [picture.frame[(100 - size // 2 + y) * 960 + 40:][:size * 2] for y in range(size)]
            shots.append([bytes(r[i:i + 2]) for r in rows for i in range(0, size * 2, 2)])
            self.assertEqual(sum(1 for b in picture.frame if b), sum(1 for b in picture.bright if b))
        self.assertEqual(shots[1], shots[0][::-1])


if __name__ == "__main__":
    unittest.main()
