# Connection test for Alexa control: runs ON THE PRESTO (mpremote run), driven
# from a computer by tools/run_iot_test.py, which explains the setup.
#
# Connects to AWS IoT Core over MQTT/TLS with the clock's X.509 certificate,
# reads its Device Shadow (IOT_THING in config.py), then waits for one change to the
# shadow's desired state (made from the computer), "applies" it, and reports
# it back. Prints timestamped progress; the driver watches for the
# READY / DELTA / REPORTED / DONE / FAIL lines.
#
# Needs on the Presto's flash, in certs/:
#   device.crt.der  device.key.der  AmazonRootCA1.der  endpoint.txt

import gc
import json
import ssl
import time

import network
from umqtt.simple import MQTTClient

import config

THING = config.IOT_THING
SHADOW = "$aws/things/" + THING + "/shadow/"
WAIT_FOR_DELTA_MS = 90_000

t0 = time.ticks_ms()
messages = []


def log(*args):
    print("[{:6d} ms]".format(time.ticks_diff(time.ticks_ms(), t0)), *args)


def on_message(topic, msg):
    messages.append((topic.decode(), json.loads(msg)))


def wait_for(suffixes, timeout_ms):
    # Poll for a message on one of the shadow topics ending in suffixes
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        client.check_msg()
        while messages:
            topic, body = messages.pop(0)
            if topic[len(SHADOW):] in suffixes:
                return topic[len(SHADOW):], body
            log("other message on", topic)
        time.sleep_ms(20)
    return None, None


def read(name):
    with open("certs/" + name, "rb") as f:
        return f.read()


try:
    wlan = network.WLAN(network.STA_IF)
    if not wlan.isconnected():
        import wifi_setup
        log("Wi-Fi: connecting")
        if not wifi_setup.connect():
            raise OSError("Wi-Fi: " + wifi_setup.last_error)
    log("Wi-Fi connected; free memory", gc.mem_free())

    endpoint = read("endpoint.txt").decode().strip()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode = ssl.CERT_REQUIRED  # check AWS's certificate too
    context.load_verify_locations(cadata=read("AmazonRootCA1.der"))
    context.load_cert_chain(read("device.crt.der"), read("device.key.der"))

    client = MQTTClient(THING, endpoint, port=8883, keepalive=60, ssl=context)
    client.set_callback(on_message)
    start = time.ticks_ms()
    client.connect()
    log("MQTT connected (TLS + MQTT handshake {} ms)".format(time.ticks_diff(time.ticks_ms(), start)))

    for suffix in ("get/accepted", "get/rejected", "update/delta", "update/accepted", "update/rejected"):
        client.subscribe(SHADOW + suffix)
    log("subscribed")

    client.publish(SHADOW + "get", "{}")
    kind, body = wait_for(("get/accepted", "get/rejected"), 10_000)
    if kind is None:
        raise OSError("no reply to shadow get")
    log("shadow get:", kind, json.dumps(body.get("state", body)))

    print("READY")
    log("waiting for a desired-state change")
    kind, delta = wait_for(("update/delta",), WAIT_FOR_DELTA_MS)
    if kind is None:
        raise OSError("no delta within {} s".format(WAIT_FOR_DELTA_MS // 1000))
    print("DELTA", json.dumps(delta["state"]))

    # A real clock would change its color etc. here; report the new state
    client.publish(SHADOW + "update", json.dumps({"state": {"reported": delta["state"]}}))
    kind, body = wait_for(("update/accepted", "update/rejected"), 10_000)
    if kind != "update/accepted":
        raise OSError("report not accepted: {} {}".format(kind, body))
    print("REPORTED")

    client.disconnect()
    print("DONE")
except Exception as e:
    import sys
    sys.print_exception(e)
    print("FAIL", repr(e))
