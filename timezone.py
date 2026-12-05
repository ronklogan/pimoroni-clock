# Time zone support for the Presto bedroom clock.
#
# The clock stores one IANA zone name and its POSIX TZ rule in settings.json:
#
#   {"zone": "America/Los_Angeles", "rule": "PST8PDT,M3.2.0,M11.1.0"}
#
# The rule gives the standard offset and, for zones with daylight saving time,
# when DST starts and ends each year, so no internet is needed to keep correct
# local time. zones.json (every zone and its rule) is built weekly from the
# official tz database and published at ZONES_URL (config.py). The clock keeps
# a copy on flash and refreshes it about weekly.
#
#   import timezone
#   tz = timezone.load()              # current zone from settings.json
#   offset = tz.utc_offset(utc_now)   # seconds to add to UTC
#   timezone.maybe_refresh()          # call while online; cheap when not due
#   timezone.detect()                 # zone name guessed from our IP, or None
#   await timezone.refresh()          # the same from an asyncio task

import json
import time

import config

ZONES_URL = config.ZONES_URL    # None: never refresh zones.json
# Returns the caller's IANA zone name as plain text, or 204 if it can't tell
DETECT_URL = config.DETECT_URL  # None: never detect
DETECT_TIMEOUT = 10  # seconds
ZONES_FILE = "zones.json"
SETTINGS_FILE = "settings.json"
REFRESH_SECONDS = 7 * 24 * 3600

# Seconds between the device's time.time() epoch and the Unix epoch (1970).
# MicroPython ports differ (1970 or 2000), so measure it instead of assuming.
_DAYS_BEFORE_MONTH = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)


def _is_leap(y):
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


def _days_from_civil(y, m, d):
    # days since 1970-01-01 for a proleptic Gregorian date
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _civil_year(unix_seconds):
    # year of a Unix timestamp (UTC)
    days = unix_seconds // 86400
    y = 1970 + days // 366
    while _days_from_civil(y + 1, 1, 1) <= days:
        y += 1
    return y


_g = time.gmtime(0)
EPOCH_OFFSET = _days_from_civil(_g[0], _g[1], _g[2]) * 86400 + _g[3] * 3600 + _g[4] * 60 + _g[5]


# ---------------------------------------------------------------------------
# POSIX TZ rules, e.g. "PST8PDT,M3.2.0,M11.1.0" or "<+0545>-5:45"

class _Parser:
    def __init__(self, s):
        self.s = s
        self.i = 0

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ""

    def name(self):
        if self.peek() == "<":
            end = self.s.index(">", self.i)
            name = self.s[self.i + 1:end]
            self.i = end + 1
            return name
        start = self.i
        while self.peek().isalpha():
            self.i += 1
        if self.i - start < 3:
            raise ValueError("bad zone abbreviation in " + self.s)
        return self.s[start:self.i]

    def number(self):
        start = self.i
        while self.peek().isdigit():
            self.i += 1
        if start == self.i:
            raise ValueError("expected a number in " + self.s)
        return int(self.s[start:self.i])

    def hms(self):
        # [+-]hh[:mm[:ss]] -> signed seconds
        sign = 1
        if self.peek() in "+-":
            sign = -1 if self.peek() == "-" else 1
            self.i += 1
        seconds = self.number() * 3600
        for scale in (60, 1):
            if self.peek() != ":":
                break
            self.i += 1
            seconds += self.number() * scale
        return sign * seconds

    def date(self):
        # Mm.w.d, Jn (1-365, no Feb 29) or n (0-365), then optional /time
        if self.peek() == "M":
            self.i += 1
            month = self.number()
            self.expect(".")
            week = self.number()
            self.expect(".")
            day = self.number()
            rule = ("M", month, week, day)
        elif self.peek() == "J":
            self.i += 1
            rule = ("J", self.number())
        else:
            rule = ("n", self.number())
        at = 7200  # default 02:00
        if self.peek() == "/":
            self.i += 1
            at = self.hms()
        return rule, at

    def expect(self, ch):
        if self.peek() != ch:
            raise ValueError("expected '" + ch + "' in " + self.s)
        self.i += 1


def _rule_day(year, rule):
    # days since 1970-01-01 of a transition date rule in the given year
    kind = rule[0]
    if kind == "M":
        _, month, week, weekday = rule  # weekday: 0 = Sunday
        first = _days_from_civil(year, month, 1)
        first_weekday = (first + 4) % 7  # 1970-01-01 was a Thursday
        day = first + (weekday - first_weekday) % 7 + 7 * (week - 1)
        if week == 5:  # "last" weekday of the month
            next_month = _days_from_civil(year + (month == 12), month % 12 + 1, 1)
            while day >= next_month:
                day -= 7
        return day
    start = _days_from_civil(year, 1, 1)
    if kind == "J":  # 1..365, Feb 29 never counted
        n = rule[1]
        return start + n - 1 + (1 if _is_leap(year) and n >= 60 else 0)
    return start + rule[1]  # 0..365, Feb 29 counted


class TimeZone:
    def __init__(self, rule, zone=None):
        self.rule = rule
        self.zone = zone or rule
        p = _Parser(rule)
        self.std_name = p.name()
        self.std_offset = -p.hms()  # POSIX offsets are west-positive
        self.dst_name = None
        if p.peek():
            self.dst_name = p.name()
            self.dst_offset = self.std_offset + 3600
            if p.peek() != ",":
                self.dst_offset = -p.hms()
            p.expect(",")
            self.start, self.start_at = p.date()
            p.expect(",")
            self.end, self.end_at = p.date()

    def _dst_window(self, year):
        # UTC (Unix) times when DST starts and ends in a given year
        start = _rule_day(year, self.start) * 86400 + self.start_at - self.std_offset
        end = _rule_day(year, self.end) * 86400 + self.end_at - self.dst_offset
        return start, end

    def is_dst(self, unix_seconds):
        if self.dst_name is None:
            return False
        year = _civil_year(unix_seconds + self.std_offset)
        start, end = self._dst_window(year)
        if start < end:  # northern hemisphere: DST in the middle of the year
            return start <= unix_seconds < end
        return not (end <= unix_seconds < start)  # southern: DST spans New Year

    def utc_offset(self, utc_now=None):
        # seconds to add to UTC; utc_now uses the device's time.time() epoch
        if utc_now is None:
            utc_now = time.time()
        unix = utc_now + EPOCH_OFFSET
        return self.dst_offset if self.is_dst(unix) else self.std_offset

    def abbreviation(self, utc_now=None):
        if utc_now is None:
            utc_now = time.time()
        return self.dst_name if self.is_dst(utc_now + EPOCH_OFFSET) else self.std_name


def format_offset(seconds):
    sign = "-" if seconds < 0 else "+"
    seconds = abs(seconds)
    hours, minutes = seconds // 3600, seconds % 3600 // 60
    return "UTC" + sign + str(hours) + (":{:02d}".format(minutes) if minutes else "")


# ---------------------------------------------------------------------------
# Settings and the zone list

def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f)


def load_settings():
    return _read_json(SETTINGS_FILE) or {}


def save_settings(settings):
    _write_json(SETTINGS_FILE, settings)


def _legacy_rule():
    # Build a rule from the old TIMEZONE_OFFSET / USE_US_DST in secrets.py
    try:
        import secrets
        hours = getattr(secrets, "TIMEZONE_OFFSET", 0)
        us_dst = getattr(secrets, "USE_US_DST", True)
    except ImportError:
        hours, us_dst = 0, False
    west = -hours
    rule = "<{:+03d}>{}".format(hours, west)
    if us_dst:
        rule += "<{:+03d}>{},M3.2.0,M11.1.0".format(hours + 1, west - 1)
    return rule


def has_zone():
    # True once a time zone has been picked on screen (first-time setup is done)
    return "rule" in load_settings()


def load():
    # The clock's current TimeZone
    settings = load_settings()
    try:
        return TimeZone(settings["rule"], settings.get("zone"))
    except (KeyError, ValueError):
        return TimeZone(_legacy_rule(), "secrets.py offset")


def set_zone(zone, rule):
    TimeZone(rule)  # validate before saving
    settings = load_settings()
    settings["zone"] = zone
    settings["rule"] = rule
    save_settings(settings)
    return TimeZone(rule, zone)


def load_zones():
    # {"version": ..., "zones": {name: rule}} from flash, or None
    doc = _read_json(ZONES_FILE)
    if doc and isinstance(doc.get("zones"), dict):
        return doc
    return None


def zones_url():
    return ZONES_URL


def refresh_due():
    # True when it's been a week since zones.json was last checked
    if not ZONES_URL:
        return False
    return time.time() - load_settings().get("zones_checked", 0) >= REFRESH_SECONDS


def _parse(body):
    doc = json.loads(body)
    if not isinstance(doc.get("zones"), dict) or not doc["zones"]:
        raise ValueError("no zones in download")
    return doc


def _apply(doc):
    # Save a downloaded zone list. True if the current zone's rule changed.
    current = load_zones()
    if not current or current.get("version") != doc.get("version"):
        _write_json(ZONES_FILE, doc)
    settings = load_settings()
    settings["zones_checked"] = time.time()
    changed = False
    zone = settings.get("zone")
    new_rule = doc["zones"].get(zone) if zone else None
    if new_rule and new_rule != settings.get("rule"):
        settings["rule"] = new_rule
        changed = True
    save_settings(settings)
    return changed


def _requests():
    try:
        import requests
    except ImportError:
        import urequests as requests
    return requests


def maybe_refresh(force=False):
    # Download a newer zones.json if a week has passed (or force=True), and
    # wait for it. Returns True if the current zone's rule changed. Never
    # raises. From an asyncio task, use refresh() instead.
    if not ZONES_URL or (not force and not refresh_due()):
        return False
    try:
        resp = _requests().get(zones_url())
        try:
            if resp.status_code != 200:
                raise OSError("HTTP " + str(resp.status_code))
            doc = _parse(resp.text)
        finally:
            resp.close()
    except Exception as e:  # offline, site down, bad JSON, ...
        print("zones.json refresh failed:", e)
        return False
    return _apply(doc)


async def refresh():
    # Like maybe_refresh(force=True), but lets other asyncio tasks run while
    # it downloads. Returns True if the current zone's rule changed, or None
    # if the download failed. Never raises.
    import net
    if not ZONES_URL:
        return False
    try:
        doc = _parse(await net.get(zones_url()))
    except Exception as e:
        print("zones.json refresh failed:", e)
        return None
    return _apply(doc)


def detect():
    # Best guess at where the clock is: the IANA zone name for its public IP
    # address (CloudFront's geolocation, so a VPN gives the VPN's zone), or
    # None if the lookup fails or names a zone that isn't in zones.json.
    # Waits for the answer; call only while online. Never raises.
    if not DETECT_URL:
        return None
    try:
        resp = _requests().get(DETECT_URL, timeout=DETECT_TIMEOUT)
        try:
            name = resp.text.strip() if resp.status_code == 200 else ""  # 204: no idea
        finally:
            resp.close()
    except Exception as e:
        print("time zone lookup failed:", e)
        return None
    doc = load_zones()
    return name if doc and name in doc["zones"] else None
