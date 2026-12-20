"""Checks over-the-air updates end to end, on a pretend clock: the manifest
tools/publish_update.py builds, update.py's download into staged/, and
boot.py's install and rollback, including power cuts part way through.

    python3 -m unittest discover tests      (from the repo root)
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

# update.py downloads through net.py, which needs the Presto: stand in for it
SERVER = {}  # URL -> bytes
fake_net = types.ModuleType("net")


async def _get(url):
    if url not in SERVER:
        raise OSError("HTTP 404")
    return SERVER[url]


fake_net.get = _get
sys.modules["net"] = fake_net

import publish_update  # noqa: E402
import update  # noqa: E402

update.URL = "https://example.com/clock/update/"
CWD = os.getcwd()
os.chdir(tempfile.mkdtemp())  # boot.py runs on import: let it find nothing
import boot  # noqa: E402
os.chdir(CWD)


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()   # the computer's copy
        self.clock = tempfile.mkdtemp()  # the clock's flash
        write(os.path.join(self.repo, "main.py"), 'FONT = "A.af"\nprint("v1")\n')
        write(os.path.join(self.repo, "net.py"), "# net\n")
        write(os.path.join(self.repo, "boot.py"), "# never sent\n")
        write(os.path.join(self.repo, "secrets.example.py"), "# never sent\n")
        write(os.path.join(self.repo, "A.af"), "font a")
        write(os.path.join(self.repo, "B.af"), "unused font")
        for name in ("main.py", "net.py", "A.af"):
            shutil.copy(os.path.join(self.repo, name), self.clock)
        write(os.path.join(self.clock, "wifi.json"), "{}")
        os.chdir(self.clock)

    def tearDown(self):
        os.chdir(CWD)
        shutil.rmtree(self.repo)
        shutil.rmtree(self.clock)
        SERVER.clear()

    def publish(self, version):
        _, manifest, blobs = publish_update.build(self.repo, version)
        for h, data in blobs.items():
            SERVER[update.URL + h] = data
        return publish_update.sha256(manifest)

    def download(self, version, manifest_hash):
        return asyncio.run(update.install(version, manifest_hash))

    def test_files_sent(self):
        self.assertEqual(publish_update.device_files(self.repo), ["main.py", "net.py", "A.af"])

    def test_update_and_keep(self):
        write(os.path.join(self.repo, "main.py"), 'FONT = "A.af"\nprint("v2")\n')
        self.assertTrue(self.download("v2", self.publish("v2")))
        self.assertEqual(sorted(os.listdir("staged")), ["main.py", "plan.json"])  # only what changed
        self.assertIn("v1", read("main.py"))  # nothing replaced until the restart

        self.assertTrue(boot.run())  # restart: installs, and asks for another
        self.assertFalse(boot.run())  # the new version starts
        self.assertIn("v2", read("main.py"))
        self.assertEqual(update.version(), "v2")
        self.assertTrue(update.on_trial())
        self.assertIn("v1", read("backup/main.py"))
        self.assertEqual(os.listdir("staged"), [])

        update.confirm()  # ran for 2 minutes
        boot.run()
        self.assertIn("v2", read("main.py"))
        self.assertFalse(update.on_trial())
        self.assertEqual(read("wifi.json"), "{}")

    def test_rollback(self):
        write(os.path.join(self.repo, "main.py"), "syntax error(\n")
        self.download("bad", self.publish("bad"))
        boot.run()  # installs, restarts
        self.assertFalse(boot.run())  # the new version starts, and crashes
        self.assertIn("error", read("main.py"))
        self.assertTrue(boot.run())  # unplugged and plugged back in
        self.assertIn("v1", read("main.py"))
        self.assertEqual(update.rolled_back(), "bad")
        self.assertEqual(update.version(), "unknown")  # what was there before
        update.confirm()
        self.assertIsNone(update.rolled_back())

    def test_power_cut_during_install(self):
        write(os.path.join(self.repo, "main.py"), 'FONT = "A.af"\nprint("v2")\n')
        write(os.path.join(self.repo, "A.af"), "font a v2")
        self.download("v2", self.publish("v2"))
        # cut after backing up and moving one file
        real_replace, moved = boot._replace, []

        def cut(src, dst):
            if moved:
                raise KeyboardInterrupt("power cut")
            moved.append(dst)
            real_replace(src, dst)

        boot._replace = cut
        try:
            with self.assertRaises(KeyboardInterrupt):
                boot.install()
        finally:
            boot._replace = real_replace
        boot.run()  # next start finishes the job
        self.assertIn("v2", read("main.py"))
        self.assertEqual(read("A.af"), "font a v2")
        self.assertIn("v1", read("backup/main.py"))  # the backup wasn't overwritten
        self.assertEqual(read("backup/A.af"), "font a")

    def test_folders_hide_no_module(self):
        # on the clock, "import update" would find a folder named update first
        self.assertEqual(update.STAGE, boot.STAGE)
        for folder in (boot.STAGE, boot.BACKUP):
            self.assertFalse(os.path.exists(os.path.join(ROOT, folder + ".py")), folder)

    def test_nothing_changed(self):
        self.assertFalse(self.download("same", self.publish("same")))
        self.assertEqual(update.version(), "same")
        self.assertFalse(update.on_trial())

    def test_tampered_download(self):
        write(os.path.join(self.repo, "main.py"), "print('v2')\n")
        manifest_hash = self.publish("v2")
        for url in SERVER:
            if url != update.URL + manifest_hash:
                SERVER[url] = b"evil"
        with self.assertRaises(ValueError):
            self.download("v2", manifest_hash)
        boot.run()
        self.assertIn("v1", read("main.py"))

    def test_protected_files(self):
        manifest = json.dumps({"version": "x", "files": {"boot.py": "0" * 64}}).encode()
        h = publish_update.sha256(manifest)
        SERVER[update.URL + h] = manifest
        with self.assertRaises(ValueError):
            self.download("x", h)
        for name in ("../main.py", "certs/device.key.der", "wifi.json"):
            self.assertFalse(update._valid_name(name), name)

    def test_valid_request(self):
        good = {"version": "abc", "manifest": "a" * 64, "at": 1}
        self.assertTrue(update.valid_request(good))
        self.assertFalse(update.valid_request({"version": "abc", "manifest": "A" * 64}))
        self.assertFalse(update.valid_request({"version": "", "manifest": "a" * 64}))
        self.assertFalse(update.valid_request("abc"))


if __name__ == "__main__":
    unittest.main()
