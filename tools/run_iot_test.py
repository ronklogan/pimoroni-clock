"""Runs the AWS IoT connection test (tools/iot_test.py) on the Presto.

    python3 tools/run_iot_test.py [PORT]      (from the repo root)

Copies certs/ to the Presto, starts the test there with mpremote, and once the
clock is connected changes the shadow's desired color from this computer with
the AWS CLI, then checks the clock reported it back. Prints how long each step
took. Stops the clock while it runs; restart it afterwards (mpremote reset).

Needs: mpremote, the AWS CLI logged in, and the IoT thing named by IOT_THING in
config.py, with its policy and certificate, and the files in certs/
(tools/iot_certs.sh fetch; see docs/alexa-architecture.md, "Connection test").
"""

import json
import os
import random
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config  # noqa: E402

REGION = os.environ.get("REGION", "us-east-1")
THING = config.IOT_THING
DEVICE_FILES = ["device.crt.der", "device.key.der", "AmazonRootCA1.der", "endpoint.txt"]


def mpremote(port, *args):
    return ["mpremote", "connect", port, *args]


def aws(*args):
    out = subprocess.run(["aws", "--region", REGION, *args], check=True, capture_output=True, text=True)
    return out.stdout


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "auto"
    os.chdir(ROOT)

    print("copying certs/ to the Presto")
    subprocess.run(mpremote(port, "mkdir", ":certs"), capture_output=True)  # fine if it exists
    subprocess.run(mpremote(port, "cp", "config.py", ":config.py"), check=True, capture_output=True)  # iot_test.py reads it
    subprocess.run(mpremote(port, "cp", *["certs/" + f for f in DEVICE_FILES], ":certs/"),
                   check=True, capture_output=True)

    hue = round(random.random(), 3)
    desired = {"color": {"hue": hue, "saturation": 1.0}}
    test = subprocess.Popen(mpremote(port, "run", "tools/iot_test.py"), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    sent_at = None
    result = "FAIL (no result)"
    for line in test.stdout:
        line = line.rstrip()
        print("  presto:", line)
        if line == "READY":
            print("setting desired color hue", hue, "from this computer")
            sent_at = time.monotonic()
            aws("iot-data", "update-thing-shadow", "--thing-name", THING, "--cli-binary-format", "raw-in-base64-out",
                "--payload", json.dumps({"state": {"desired": desired}}), "/dev/null")
        elif line.startswith("DELTA") and sent_at is not None:
            print("  -> the clock got the change {:.2f} s after it was sent".format(time.monotonic() - sent_at))
        elif line == "DONE" or line.startswith("FAIL"):
            result = line
    test.wait()

    shadow = json.loads(aws("iot-data", "get-thing-shadow", "--thing-name", THING, "/dev/stdout"))
    reported = shadow["state"].get("reported", {})
    print("shadow now: desired", shadow["state"].get("desired"), "reported", reported)
    ok = result == "DONE" and reported.get("color") == desired["color"] and "delta" not in shadow["state"]
    print("PASS" if ok else "FAIL: " + result)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
