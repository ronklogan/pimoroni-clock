"""Checks timezone.py against Python's own zoneinfo, on a computer (not the Presto).

    python3 -m unittest discover tests      (from the repo root; needs Python 3.9+)

zoneinfo needs the system time zone database (macOS and Linux have it) or
`pip install tzdata`.
"""

import datetime
import json
import os
import random
import sys
import unittest
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import timezone  # noqa: E402

with open(os.path.join(ROOT, "zones.json")) as f:
    ZONES = json.load(f)["zones"]

# tzdata predicts these zones' DST year by year (it moves with Ramadan), which
# a single POSIX rule can't express; they match until 2036.
KNOWN_DRIFT = {"Asia/Gaza", "Asia/Hebron"}


def unix(*args):
    return int(datetime.datetime(*args, tzinfo=datetime.timezone.utc).timestamp())


class TimeZoneTests(unittest.TestCase):
    def check(self, name, times):
        tz = timezone.TimeZone(ZONES[name], name)
        zi = ZoneInfo(name)
        for t in times:
            want = int(datetime.datetime.fromtimestamp(t, zi).utcoffset().total_seconds())
            got = tz.utc_offset(t - timezone.EPOCH_OFFSET)
            self.assertEqual(got, want, "{} at {}".format(name, datetime.datetime.fromtimestamp(t, datetime.timezone.utc)))

    def test_every_zone_matches_zoneinfo(self):
        rng = random.Random(1)
        start, end = unix(2027, 1, 1), unix(2036, 1, 1)
        for name in ZONES:
            tz = timezone.TimeZone(ZONES[name], name)
            times = [rng.randrange(start, end) for _ in range(100)]
            if tz.dst_name:  # every transition, and a second either side
                for year in range(2027, 2036):
                    for t in tz._dst_window(year):
                        times += [t - 1, t, t + 1]
            with self.subTest(zone=name):
                self.check(name, times)

    def test_known_drift_is_still_only_after_2035(self):
        for name in KNOWN_DRIFT:
            self.check(name, range(unix(2027, 1, 1), unix(2036, 1, 1), 3 * 3600))

    def test_examples(self):
        la = timezone.TimeZone("PST8PDT,M3.2.0,M11.1.0")
        self.assertEqual(la.utc_offset(unix(2027, 1, 15) - timezone.EPOCH_OFFSET), -8 * 3600)
        self.assertEqual(la.utc_offset(unix(2027, 7, 15) - timezone.EPOCH_OFFSET), -7 * 3600)
        self.assertEqual(timezone.TimeZone("IST-5:30").utc_offset(0), 19800)
        self.assertEqual(timezone.format_offset(-28800), "UTC-8")
        self.assertEqual(timezone.format_offset(20700), "UTC+5:45")

    def test_legacy_secrets_rule_matches_los_angeles(self):
        # secrets.py TIMEZONE_OFFSET = -8, USE_US_DST = True
        legacy = timezone.TimeZone("<-08>8<-07>7,M3.2.0,M11.1.0")
        la = timezone.TimeZone(ZONES["America/Los_Angeles"])
        for t in range(unix(2027, 1, 1), unix(2029, 1, 1), 3600):
            self.assertEqual(legacy.utc_offset(t), la.utc_offset(t))


if __name__ == "__main__":
    unittest.main()
