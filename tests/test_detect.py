"""Checks timezone.detect() with a stand-in for the requests module.

    python3 -m unittest discover tests      (from the repo root)
"""

import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import timezone  # noqa: E402


class FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text
        self.closed = False

    def close(self):
        self.closed = True


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        os.chdir(ROOT)  # load_zones() reads zones.json from the current folder
        self.calls = []
        self.response = None
        fake = types.ModuleType("requests")

        def get(url, timeout=None):
            self.calls.append((url, timeout))
            if isinstance(self.response, Exception):
                raise self.response
            return self.response

        fake.get = get
        self.saved = sys.modules.get("requests")
        sys.modules["requests"] = fake

    def tearDown(self):
        os.chdir(self.cwd)
        if self.saved is None:
            sys.modules.pop("requests", None)
        else:
            sys.modules["requests"] = self.saved

    def test_known_zone(self):
        self.response = FakeResponse(200, "America/Los_Angeles\n")
        self.assertEqual(timezone.detect(), "America/Los_Angeles")
        self.assertEqual(self.calls, [(timezone.DETECT_URL, timezone.DETECT_TIMEOUT)])
        self.assertTrue(self.response.closed)

    def test_no_answer(self):
        self.response = FakeResponse(204)
        self.assertIsNone(timezone.detect())
        self.assertTrue(self.response.closed)

    def test_zone_not_in_list(self):
        self.response = FakeResponse(200, "Mars/Olympus_Mons")
        self.assertIsNone(timezone.detect())

    def test_server_error(self):
        self.response = FakeResponse(500, "America/Los_Angeles")
        self.assertIsNone(timezone.detect())

    def test_offline(self):
        self.response = OSError("no network")
        self.assertIsNone(timezone.detect())


if __name__ == "__main__":
    unittest.main()
