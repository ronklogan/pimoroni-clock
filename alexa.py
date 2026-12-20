# Alexa voice control for the Presto bedroom clock, through AWS IoT Core.
#
# An Alexa Smart Home skill (a Lambda; see docs/alexa-architecture.md)
# writes what it wants into the clock's Device Shadow as "desired" state; this
# module follows the shadow over MQTT and applies the changes. The clock
# reports what it's actually showing as "reported" state, which the skill
# reads back to answer "is the bedroom clock on?" and so on. Design:
# docs/alexa-architecture.md.
#
# Shadow fields (all optional):
#   power        "ON" | "OFF"              backlight on or off
#   color        {"hue": 0-1, "saturation": 0-1}
#   displayMode  "AUTO" | "BRIGHT" | "DIM" AUTO dims overnight
#   backlight    0-1                       screen brightness while on
#   hour24       true | false              24-hour time
#   moonSouth    true | false              the moon as seen from the south
#   dimStart     0-23                      the hour AUTO starts dimming
#   dimStop      0-23                      and the hour it stops
#   syncRequest  number                    a new value means "sync the time now"
#   update       {"version", "manifest"}   install an over-the-air update (update.py)
#   version      the version running (reported only)
#   updateStatus / updateError   how an update is going (reported only)
#   lastSync     Unix time of the last good time sync (reported only)
#   seen         Unix time, refreshed every few minutes (reported only), so
#                the skill can tell when the clock is offline
#
# Whenever the clock applies or reports a field, it also clears that field's
# desired value, so "desired" only ever holds changes still on their way.
#
#   import alexa
#   voice = alexa.Alexa(get_state, apply, ready)
#   asyncio.create_task(voice.run())   # forever; connects whenever ready()
#   voice.changed({"color": {...}})    # after the clock changed it itself
#   voice.report({"lastSync": t})      # report without touching desired

import asyncio
import json
import ssl
import time

import config
import mqtt
import timezone

THING = config.IOT_THING           # also the MQTT client ID
SHADOW = "$aws/things/" + THING + "/shadow/"
CERTS = "certs/"
SEEN_EVERY_MS = 5 * 60 * 1000      # how often to refresh "seen"
RETRY_MIN_MS = 5_000               # reconnect backoff, doubling up to the max
RETRY_MAX_MS = 5 * 60 * 1000


def unix_now():
    return time.time() + timezone.EPOCH_OFFSET


def _read(name):
    with open(CERTS + name, "rb") as f:
        return f.read()


class Alexa:
    def __init__(self, get_state, apply, ready):
        # get_state(): the clock's current {power, color, displayMode, backlight,
        #   hour24, moonSouth, dimStart, dimStop}
        # apply(fields): apply desired fields, return {field: new value} for
        #   those it applied (unknown or bad fields are left out)
        # ready(): True when online with the time set (TLS checks dates)
        self.get_state = get_state
        self.apply = apply
        self.ready = ready
        self.connected = False
        self._client = None
        self._pending = {}         # reported fields to send
        self._clear = set()        # desired fields to clear
        self._wake = asyncio.Event()
        self._last_seen = None

    # --- called by the clock ---------------------------------------------------

    def changed(self, fields):
        # The clock changed something itself (e.g. a swipe changed the color)
        self._queue(fields, clear=True)

    def report(self, fields):
        self._queue(fields, clear=False)

    # --- the connection --------------------------------------------------------

    async def run(self):
        try:
            endpoint = _read("endpoint.txt").decode().strip()
            cert, key, ca = _read("device.crt.der"), _read("device.key.der"), _read("AmazonRootCA1.der")
        except OSError:
            print("alexa: no certs/ on the clock; voice control is off")
            while True:  # never return: keep_running would start us again at once
                await asyncio.sleep(3600)
        backoff = RETRY_MIN_MS
        while True:
            if not self.ready():
                await asyncio.sleep(5)
                continue
            started = time.ticks_ms()
            try:
                await self._session(endpoint, cert, key, ca)
            except Exception as e:
                print("alexa:", repr(e))
            finally:
                self.connected = False
                if self._client:
                    await self._client.close()
                    self._client = None
            # a session that lasted a while was a good one: start backing off afresh
            if time.ticks_diff(time.ticks_ms(), started) > RETRY_MAX_MS:
                backoff = RETRY_MIN_MS
            await asyncio.sleep_ms(backoff)
            backoff = min(backoff * 2, RETRY_MAX_MS)

    async def _session(self, endpoint, cert, key, ca):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cadata=ca)
        context.load_cert_chain(cert, key)
        self._client = mqtt.MQTT(THING, endpoint, context, self._message, self._wake.set)

        started = time.ticks_ms()
        stall = _StallMeter()
        try:
            await self._client.connect()
        finally:
            longest = stall.stop()
        print("alexa: connected in {} ms (clock paused at most {} ms)".format(
            time.ticks_diff(time.ticks_ms(), started), longest))

        for suffix in ("get/accepted", "get/rejected", "update/delta", "update/rejected"):
            await self._client.subscribe(SHADOW + suffix)
        await self._client.publish(SHADOW + "get", "{}")
        self.connected = True

        while self._client.connected:
            try:
                await asyncio.wait_for_ms(self._wake.wait(), 10_000)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            if self._client.connected:
                await self._flush()

    def _message(self, topic, payload):
        kind = topic[len(SHADOW):]
        doc = json.loads(payload) if payload else {}
        if kind == "get/accepted":
            # the shadow as it stands: apply anything still pending, then
            # report everything (this also clears any stale desired values)
            delta = doc.get("state", {}).get("delta")
            if delta:
                self._apply(delta)
            self._queue(self.get_state(), clear=True)
            self._last_seen = None  # and refresh "seen" right away
        elif kind == "get/rejected":
            if doc.get("code") == 404:  # no shadow yet: reporting creates it
                self._queue(self.get_state(), clear=True)
                self._last_seen = None
            else:
                print("alexa: shadow get failed:", doc.get("message"))
        elif kind == "update/delta":
            self._apply(doc.get("state", {}))
        elif kind == "update/rejected":
            print("alexa: shadow update rejected:", doc.get("message"))

    def _apply(self, delta):
        fields = {k: v for k, v in delta.items() if v is not None}
        applied = self.apply(fields) if fields else {}
        print("alexa: applied", applied)
        self._queue(applied, clear=True)
        # desired fields the clock can't use: clear them so they don't linger
        self._clear.update(k for k in fields if k not in applied)
        self._wake.set()

    def _queue(self, fields, clear):
        self._pending.update(fields)
        if clear:
            self._clear.update(fields)
        self._wake.set()

    async def _flush(self):
        if self._last_seen is None or time.ticks_diff(time.ticks_ms(), self._last_seen) >= SEEN_EVERY_MS:
            self._pending["seen"] = unix_now()
            self._last_seen = time.ticks_ms()
        if not self._pending and not self._clear:
            return
        state = {}
        if self._pending:
            state["reported"] = self._pending
        if self._clear:
            state["desired"] = {k: None for k in self._clear}
        self._pending, self._clear = {}, set()
        await self._client.publish(SHADOW + "update", json.dumps({"state": state}))


class _StallMeter:
    # Measures the longest stretch other tasks were held up while connecting,
    # e.g. by the DNS lookup or the TLS handshake's math
    def __init__(self):
        self.longest = 0
        self._running = True
        self._task = asyncio.create_task(self._watch())

    async def _watch(self):
        last = time.ticks_ms()
        while self._running:
            await asyncio.sleep_ms(10)
            now = time.ticks_ms()
            self.longest = max(self.longest, time.ticks_diff(now, last) - 10)
            last = now

    def stop(self):
        self._running = False
        return self.longest
