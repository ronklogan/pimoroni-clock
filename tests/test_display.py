"""Checks main.py's display settings (12/24-hour time, the southern moon, the
dimming hours) and how config.py, settings.json and Alexa share them.

    python3 -m unittest discover tests      (from the repo root)

main.py only runs on a Presto, so this takes just the functions it needs.
"""

import ast
import os
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = {"saved_option", "load_display", "save_display", "display_state", "hour_text",
         "is_dim_hour", "is_hour", "apply_alexa"}
with open(os.path.join(ROOT, "main.py")) as f:
    FUNCTIONS = [n for n in ast.parse(f.read()).body
                 if isinstance(n, ast.FunctionDef) and n.name in NAMES]


def start_clock(settings, HOUR_24=False, MOON_SOUTH=False, DIM_START=21, DIM_STOP=5):
    # a clock that just started, with this settings.json and config.py
    clock = types.SimpleNamespace()
    env = clock.__dict__
    env.update(
        HOUR_24=HOUR_24, MOON_SOUTH=MOON_SOUTH, DIM_START=DIM_START, DIM_STOP=DIM_STOP,
        hour24=HOUR_24, moon_south=MOON_SOUTH, dim_start=DIM_START, dim_stop=DIM_STOP,
        DISPLAY_MODES=("AUTO", "BRIGHT", "DIM"), MIN_BACKLIGHT=0.02,
        color=(0.125, 1.0), power_on=True, display_mode="AUTO", backlight=0.2,
        first_render=False, next_sync=1, update_request=None,
        timezone=types.SimpleNamespace(load_settings=lambda: settings, save_settings=lambda s: None),
        update=types.SimpleNamespace(valid_request=lambda v: False),
        apply_backlight=lambda: None,
        set_color=lambda hue, sat: env.update(color=(hue, sat)))
    exec(compile(ast.Module(FUNCTIONS, []), "main.py", "exec"), env)
    clock.load_display()
    return clock


class DisplayTests(unittest.TestCase):
    def test_finds_every_function(self):
        self.assertEqual({f.name for f in FUNCTIONS}, NAMES)

    def test_hour_text(self):
        clock = start_clock({})
        self.assertEqual([clock.hour_text(h) for h in (0, 9, 12, 21)], ["12", " 9", "12", " 9"])
        clock = start_clock({}, HOUR_24=True)
        self.assertEqual([clock.hour_text(h) for h in (0, 9, 12, 21)], ["00", "09", "12", "21"])

    def test_dim_hours(self):
        def dim(start, stop):
            clock = start_clock({}, DIM_START=start, DIM_STOP=stop)
            return [h for h in range(24) if clock.is_dim_hour(h)]
        self.assertEqual(dim(21, 5), [0, 1, 2, 3, 4, 21, 22, 23])
        self.assertEqual(dim(1, 6), [1, 2, 3, 4, 5])
        self.assertEqual(dim(22, 0), [22, 23])
        self.assertEqual(dim(7, 7), [])

    def test_alexa_changes_survive_a_restart(self):
        settings = {}
        fields = {"hour24": True, "moonSouth": True, "dimStart": 22, "dimStop": 7}
        clock = start_clock(settings)
        self.assertEqual(clock.apply_alexa(fields), fields)
        self.assertTrue(clock.first_render)  # shown right away
        again = start_clock(settings)
        self.assertEqual({k: again.display_state()[k] for k in fields}, fields)

    def test_alexa_can_go_back_to_the_config_value(self):
        settings = {}
        start_clock(settings, HOUR_24=True).apply_alexa({"hour24": False})
        self.assertFalse(start_clock(settings, HOUR_24=True).hour24)

    def test_a_later_config_change_wins(self):
        settings = {}
        start_clock(settings).apply_alexa({"dimStart": 22, "dimStop": 7})
        clock = start_clock(settings, DIM_START=20)
        self.assertEqual((clock.dim_start, clock.dim_stop), (20, 7))  # only the one changed

    def test_settings_from_before_these_options(self):
        clock = start_clock({"display": {"color": [0.5, 1.0], "mode": "DIM"}})
        self.assertEqual((clock.hour24, clock.moon_south, clock.dim_start, clock.dim_stop),
                         (False, False, 21, 5))

    def test_bad_values_are_ignored(self):
        clock = start_clock({})
        bad = {"hour24": 1, "moonSouth": "ON", "dimStart": 24, "dimStop": 5.5}
        self.assertEqual(clock.apply_alexa(bad), {})
        self.assertEqual(clock.apply_alexa({"dimStart": -1, "dimStop": True}), {})


if __name__ == "__main__":
    unittest.main()
