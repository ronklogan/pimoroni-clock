# Runs first every time the clock starts: main.py's first line imports it.
# (The Presto's firmware has a boot module of its own built in, and runs that
# instead of this file.) Two jobs, both for
# over-the-air updates (update.py downloads them; see README, "Updating over
# Wi-Fi"):
#
#   1. Install a downloaded update: update.py leaves the new files in staged/
#      and a list of them in staged/plan.json. Here the current files are
#      copied to backup/, then the new ones moved into place.
#   2. Roll back a bad one: a new version is on trial until main.py has run
#      for a couple of minutes (update.confirm()). If the clock starts again
#      before that, the new version is assumed broken and backup/ is put back.
#      So if an update leaves the clock stuck, unplug it and plug it back in.
#
# Every step can be cut short by a power cut and simply runs again at the next
# start. This file is never updated over the air, so a bad update can't break
# the way back: copy it over USB. It must never stop the clock from starting.

import json
import os

STAGE = "staged"                  # downloaded files waiting to be installed
                                  # (not "update": that would hide update.py)
PLAN = STAGE + "/plan.json"       # {"version": ..., "files": [names]}
BACKED_UP = STAGE + "/backed_up"  # exists once backup/ holds the old files
BACKUP = "backup"                 # the previous version, for a rollback
VERSION = "version.json"          # {"version": ..., "trial": bool, "boots": n}
TRIAL_STARTS = 1                  # unconfirmed starts allowed before a rollback


def _exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def _copy(src, dst):
    with open(src, "rb") as f:
        with open(dst, "wb") as g:
            while True:
                chunk = f.read(4096)
                if not chunk:
                    break
                g.write(chunk)


def _read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, doc):
    # write a copy, then swap it in, so a power cut leaves the old or the new
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f)
    _replace(path + ".tmp", path)


def _replace(src, dst):
    try:
        os.rename(src, dst)  # LittleFS replaces dst
    except OSError:
        if not _exists(dst):
            raise
        os.remove(dst)
        os.rename(src, dst)


def _empty(folder):
    try:
        names = os.listdir(folder)
    except OSError:
        os.mkdir(folder)
        return
    for name in names:
        os.remove(folder + "/" + name)


def install():
    # Returns True if it changed the clock's files
    plan = _read_json(PLAN)
    if not plan:
        return False  # nothing waiting (update.py tidies up a half-finished download)
    names = plan["files"]
    if not _exists(BACKED_UP):
        _empty(BACKUP)
        for name in names:
            if _exists(name):
                _copy(name, BACKUP + "/" + name)
        if _exists(VERSION):
            _copy(VERSION, BACKUP + "/" + VERSION)
        open(BACKED_UP, "w").close()
    for name in names:
        if _exists(STAGE + "/" + name):  # not moved yet
            _replace(STAGE + "/" + name, name)
    _write_json(VERSION, {"version": plan["version"], "trial": True, "boots": 0})
    os.remove(PLAN)
    os.remove(BACKED_UP)
    print("boot: installed version", plan["version"])
    return True


def check_trial():
    # Returns True if it changed the clock's files (rolled back)
    info = _read_json(VERSION)
    if not info or not info.get("trial"):
        return False
    info["boots"] = info.get("boots", 0) + 1
    if info["boots"] <= TRIAL_STARTS:
        _write_json(VERSION, info)
        return False
    # it started before, but never ran long enough to confirm: roll back
    try:
        names = os.listdir(BACKUP)
    except OSError:
        names = []
    for name in names:
        if name != VERSION:
            _copy(BACKUP + "/" + name, name)
    old = _read_json(BACKUP + "/" + VERSION, {"version": "unknown"})
    old["trial"] = False
    old.pop("boots", None)
    old["rolledBack"] = info["version"]
    _write_json(VERSION, old)  # last, so a power cut mid-copy rolls back again
    print("boot: version", info["version"], "didn't start; rolled back to", old["version"])
    return True


def run():
    # Returns True if the clock must restart: the main.py that imported this
    # is the old one
    for step in (install, check_trial):
        try:
            if step():
                return True
        except Exception as e:  # never stop the clock from starting
            print("boot:", step.__name__, "failed:", repr(e))
    return False


if __name__ == "boot" and run():  # imported by main.py
    import machine
    machine.reset()
