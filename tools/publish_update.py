"""Updates the clock over Wi-Fi: no USB cable needed.

    python3 tools/publish_update.py [--bucket BUCKET] [--dry-run] [--no-wait]

(from the repo root). Uploads the clock's files to the S3 bucket behind
UPDATE_URL (config.py), each named by its SHA-256, with a manifest listing
them; checks the manifest can be downloaded from UPDATE_URL; then asks the
clock to install it through its Device Shadow (desired.update) and waits for
it to report the new version. The clock downloads only the files that changed,
restarts, and rolls back by itself if the new version doesn't start (boot.py).
If the clock is offline, it updates when it's next online.

The version is `git describe --always --dirty`; uncommitted changes are
published too (as "<commit>-dirty+<hash>"), which is handy for trying things.

Sent: every .py file in the repo's top folder except boot.py (copy that over
USB: it's the way back from a bad update) and secrets files, and the .af fonts
those files name. Never sent: what lives only on the clock (wifi.json,
settings.json, zones.json, certs/).

Needs: the AWS CLI logged in, with s3:PutObject on the bucket and
iot:UpdateThingShadow / iot:GetThingShadow on the thing named by IOT_THING.
The bucket: --bucket, or CLOCK_BUCKET in the environment.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config  # noqa: E402

REGION = os.environ.get("REGION", "us-east-1")  # the IoT thing's region
NOT_SENT = {"boot.py", "secrets.py", "secrets.example.py"}


def device_files(root=ROOT):
    # The files the clock runs from: top-folder .py files and the fonts they use
    names = sorted(n for n in os.listdir(root)
                   if n.endswith(".py") and n not in NOT_SENT and not n.startswith("."))
    source = ""
    for name in names:
        with open(os.path.join(root, name)) as f:
            source += f.read()
    fonts = sorted(n for n in os.listdir(root) if n.endswith(".af") and '"' + n + '"' in source)
    return names + fonts


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def build(root=ROOT, version=None):
    # (version, manifest bytes, {hash: file bytes}) for the clock's files
    blobs, files = {}, {}
    for name in device_files(root):
        with open(os.path.join(root, name), "rb") as f:
            data = f.read()
        files[name] = sha256(data)
        blobs[files[name]] = data
    if version is None:
        version = git_version(root, files)
    manifest = json.dumps({"version": version, "files": files}, sort_keys=True,
                          separators=(",", ":")).encode()
    blobs[sha256(manifest)] = manifest
    return version, manifest, blobs


def git_version(root, files):
    try:
        out = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=root,
                             check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        out = "dirty"
    if out.endswith("dirty"):
        # different uncommitted edits must get different versions
        out += "+" + sha256(json.dumps(files, sort_keys=True).encode())[:7]
    return out


def aws(*args):
    out = subprocess.run(["aws", *args], check=True, capture_output=True, text=True)
    return out.stdout


def shadow(thing):
    return json.loads(aws("--region", REGION, "iot-data", "get-thing-shadow", "--thing-name", thing,
                          "/dev/stdout"))["state"]


def set_shadow(thing, state):
    aws("--region", REGION, "iot-data", "update-thing-shadow", "--thing-name", thing,
        "--cli-binary-format", "raw-in-base64-out", "--payload", json.dumps({"state": state}),
        "/dev/null")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bucket", default=os.environ.get("CLOCK_BUCKET"),
                        help="S3 bucket behind UPDATE_URL (default: $CLOCK_BUCKET)")
    parser.add_argument("--prefix", help="key prefix in the bucket (default: UPDATE_URL's path)")
    parser.add_argument("--dry-run", action="store_true", help="list what would be sent, and stop")
    parser.add_argument("--no-wait", action="store_true", help="don't wait for the clock to report back")
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for the clock (default 300)")
    args = parser.parse_args()

    url = getattr(config, "UPDATE_URL", None)
    if not url or not url.endswith("/"):
        sys.exit("Set UPDATE_URL in config.py, ending in /")
    prefix = args.prefix if args.prefix is not None else urlparse(url).path.lstrip("/")
    thing = config.IOT_THING

    version, manifest, blobs = build()
    files = json.loads(manifest)["files"]
    manifest_hash = sha256(manifest)
    print("version", version)
    for name, h in sorted(files.items()):
        print("  {:<40} {}".format(name, h[:12]))
    for name in files:
        if name.endswith(".py"):  # main.py must at least start, or boot.py can't roll it back
            with open(os.path.join(ROOT, name)) as f:
                compile(f.read(), name, "exec")
    if args.dry_run:
        return 0
    if not args.bucket:
        sys.exit("Which bucket? Pass --bucket or set CLOCK_BUCKET")

    with tempfile.TemporaryDirectory() as tmp:
        for h, data in blobs.items():
            with open(os.path.join(tmp, h), "wb") as f:
                f.write(data)
        print("uploading to s3://{}/{}".format(args.bucket, prefix))
        # named by content, so a file never changes: cache it for good
        aws("s3", "sync", tmp, "s3://{}/{}".format(args.bucket, prefix), "--size-only",
            "--content-type", "application/octet-stream",
            "--cache-control", "public, max-age=31536000, immutable")

    try:
        req = urllib.request.Request(url + manifest_hash, headers={"User-Agent": "presto-clock"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            ok = sha256(resp.read()) == manifest_hash
    except OSError as e:
        sys.exit("Can't download the manifest from {}: {}\n(is UPDATE_URL served from that "
                 "bucket and prefix?)".format(url + manifest_hash, e))
    if not ok:
        sys.exit("The manifest at {} doesn't match what was uploaded".format(url + manifest_hash))

    state = shadow(thing)
    reported = state.get("reported", {})
    seen = reported.get("seen", 0)
    print("the clock is running", reported.get("version", "an unknown version"))
    if time.time() - seen > 15 * 60:
        print("the clock hasn't been online for {} min; it will update when it's back"
              .format(int((time.time() - seen) // 60)))
    print("asking the clock to install", version)
    set_shadow(thing, {"desired": {"update": {"version": version, "manifest": manifest_hash,
                                              # always new, so a repeat still reaches the clock
                                              "at": int(time.time())}},
                       # forget the last request: the clock is sent only what
                       # differs from it, which for a repeat is just "at"
                       "reported": {"update": None, "updateStatus": None, "updateError": None}})
    if args.no_wait:
        return 0

    deadline = time.monotonic() + args.wait
    last = None
    while time.monotonic() < deadline:
        time.sleep(3)
        state = shadow(thing)
        reported = state.get("reported", {})
        error = reported.get("updateError")
        status = (reported.get("version"), reported.get("updateStatus"), error)
        if status != last:
            last = status
            if reported.get("updateStatus"):
                print("  clock:", reported["updateStatus"])
        if error:
            print("FAILED:", error)
            return 1
        waiting = "update" in state.get("desired", {}) or reported.get("updateStatus")
        if reported.get("version") == version and not waiting:
            print("done: the clock is running", version,
                  "(it keeps it once it has run for 2 minutes; unplug and replug it if it's stuck)")
            return 0
    print("no answer from the clock after {} s; it may still be updating, or be offline".format(args.wait))
    return 1


if __name__ == "__main__":
    sys.exit(main())
