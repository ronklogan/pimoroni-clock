# Over-the-air updates for the Presto bedroom clock.
#
# tools/publish_update.py (on your computer) uploads the clock's files to
# UPDATE_URL (config.py), each named by its SHA-256, plus a manifest listing
# them, and asks for the update through the clock's AWS IoT Device Shadow:
#
#   desired.update = {"version": "f5ae225", "manifest": "<manifest's SHA-256>"}
#
# The shadow arrives over a TLS connection that checks the server's and the
# clock's certificates, so the manifest's hash can be trusted; every file is
# then checked against the manifest. Only files that differ are downloaded.
# They go into staged/, and the clock restarts; boot.py moves them into place,
# keeps the old ones in backup/, and rolls back if the new version doesn't
# run for CONFIRM_MS (see boot.py).
#
#   import update
#   update.version()                    # "f5ae225", or "unknown" (copied over USB)
#   update.valid_request(fields["update"])
#   if await update.install(version, manifest_hash):   # raises on failure
#       machine.reset()                 # boot.py installs it
#   update.confirm()                    # once the new version has run a while

import binascii
import hashlib
import json
import os

import config
import net

URL = getattr(config, "UPDATE_URL", None)
CONFIRM_MS = 2 * 60 * 1000  # run this long before a new version is kept

# Shared with boot.py
STAGE = "staged"  # (not "update": MicroPython would import that folder, not this file)
PLAN = STAGE + "/plan.json"
VERSION = "version.json"

# Files an update may never replace: the way back, and what lives only on
# the clock (settings, Wi-Fi, certificates, the downloaded zone list)
PROTECTED = ("boot.py", VERSION, "secrets.py", "wifi.json", "settings.json", "zones.json")


def _info():
    try:
        with open(VERSION) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_info(info):
    with open(VERSION + ".tmp", "w") as f:
        json.dump(info, f)
    try:
        os.rename(VERSION + ".tmp", VERSION)
    except OSError:
        os.remove(VERSION)
        os.rename(VERSION + ".tmp", VERSION)


def version():
    return _info().get("version", "unknown")


def rolled_back():
    # The version boot.py rolled back from at this start, or None
    return _info().get("rolledBack")


def on_trial():
    return bool(_info().get("trial"))


def confirm():
    # The new version has run long enough: keep it (boot.py won't roll back)
    info = _info()
    if info.get("trial") or "rolledBack" in info:
        info.pop("boots", None)
        info.pop("rolledBack", None)
        info["trial"] = False
        _write_info(info)


def _hex(data):
    return binascii.hexlify(data).decode()


def _sha256(data):
    return _hex(hashlib.sha256(data).digest())


def _file_sha256(name):
    # SHA-256 of a file on the clock, or None if it isn't there
    h = hashlib.sha256()
    try:
        with open(name, "rb") as f:
            while True:
                chunk = f.read(4096)
                if not chunk:
                    break
                h.update(chunk)
    except OSError:
        return None
    return _hex(h.digest())


def _is_hash(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def valid_request(value):
    # True for a well-formed desired.update from the shadow
    return (isinstance(value, dict) and isinstance(value.get("version"), str)
            and bool(value["version"]) and _is_hash(value.get("manifest")))


def _valid_name(name):
    # A plain file name in the clock's top folder that an update may replace
    return (isinstance(name, str) and name and "/" not in name and "\\" not in name
            and not name.startswith(".") and name not in PROTECTED)


def _empty_stage():
    try:
        names = os.listdir(STAGE)
    except OSError:
        os.mkdir(STAGE)
        return
    for name in names:
        os.remove(STAGE + "/" + name)


async def _download(file_hash):
    data = await net.get(URL + file_hash)
    if _sha256(data) != file_hash:
        raise ValueError("download doesn't match its hash: " + file_hash[:12])
    return data


async def install(new_version, manifest_hash):
    # Download the update the shadow asked for into staged/. Returns True when
    # files are waiting there (restart to install them), False when the clock
    # already has them all. Raises on any failure; the clock carries on with
    # what it has.
    if not URL:
        raise ValueError("UPDATE_URL isn't set in config.py")
    manifest = json.loads(await _download(manifest_hash))
    if manifest.get("version") != new_version:
        raise ValueError("manifest is for version " + str(manifest.get("version")))
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("manifest lists no files")
    for name, file_hash in files.items():
        if not _valid_name(name) or not _is_hash(file_hash):
            raise ValueError("manifest can't update " + repr(name))

    _empty_stage()
    changed = []
    for name, file_hash in sorted(files.items()):
        if _file_sha256(name) == file_hash:
            continue
        data = await _download(file_hash)
        with open(STAGE + "/" + name, "wb") as f:
            f.write(data)
        del data
        changed.append(name)
        print("update: downloaded", name)

    if not changed:
        info = _info()
        info["version"] = new_version
        _write_info(info)
        return False
    # the list of files goes in last: boot.py ignores staged/ until it's there
    with open(PLAN + ".tmp", "w") as f:
        json.dump({"version": new_version, "files": changed}, f)
    os.rename(PLAN + ".tmp", PLAN)
    return True
