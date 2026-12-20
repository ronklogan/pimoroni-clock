# On-screen time zone picker for the Presto bedroom clock.
#
# Opened from the Settings menu (swipe down): pick a region
# (America, Europe, ...), then a city from a scrolling list. The choice is
# saved in settings.json and takes effect immediately.
#
#   import tz_picker
#   tz_picker.run(presto)                  # True if the time zone changed
#   tz_picker.run(presto, required=True)   # no zone yet: Cancel is disabled
#   tz_picker.run(presto, show_time=False) # the clock isn't set yet
#   tz_picker.run(presto, hour24=True)     # show the time in 24-hour form

import time

import timezone
from ui import Screen


def city_label(name):
    # "America/Argentina/Buenos_Aires" -> "Buenos Aires, Argentina"
    parts = name.replace("_", " ").split("/")
    if len(parts) == 1:
        return parts[0]
    city = parts[-1]
    if len(parts) > 2:
        city += ", " + ", ".join(parts[1:-1])
    return city


def _clock_text(offset, hour24=False):
    t = time.localtime(time.time() + offset)
    if hour24:
        return "{:02d}:{:02d}".format(t[3], t[4])
    hour = t[3] % 12 or 12
    return "{}:{:02d} {}".format(hour, t[4], "PM" if t[3] >= 12 else "AM")


def _load_zone_list(ui):
    doc = timezone.load_zones()
    if doc is None:
        ui.status("Getting time zones...")
        timezone.maybe_refresh(force=True)
        doc = timezone.load_zones()
    return doc["zones"] if doc else None


def run(presto, required=False, show_time=True, hour24=False):
    # required: first-time setup. Cancel is grayed out, an idle timeout
    # reopens the list, and the clock's (not yet set) time isn't shown.
    # show_time=False: don't show the time either (the clock isn't set yet).
    ui = Screen(presto)
    ui.wait_release()  # the finger that opened us may still be down
    try:
        while True:
            result = _flow(ui, required, show_time and not required, hour24)
            # first time, keep asking until a zone is picked (an idle timeout
            # just reopens the list), unless there's no zone list at all
            if result is not None or not required:
                return bool(result)
    finally:
        ui.clear()
        presto.update()


def _flow(ui, required=False, show_time=True, hour24=False):
    # True if a zone was picked, None if the list closed without one, False
    # if there's no zone list to pick from
    zones = _load_zone_list(ui)
    if not zones:
        ui.status("No time zone list", "Check Wi-Fi")
        time.sleep(2)
        return False

    current = timezone.load()
    now = time.time()
    current_offset = current.utc_offset(now)
    if required:
        subtitle = "Pick where this clock is"
    else:
        subtitle = "Now: {}  {} {}".format(city_label(current.zone), timezone.format_offset(current_offset),
                                           current.abbreviation(now))

    by_region = {}
    for name in zones:
        region = name.split("/")[0]
        by_region.setdefault(region, []).append(name)
    regions = sorted(by_region)
    current_region = current.zone.split("/")[0]

    while True:
        items = [(region, str(len(by_region[region])) if len(by_region[region]) > 1 else "", region)
                 for region in regions]
        start = regions.index(current_region) if current_region in regions else 0
        choice = ui.choose("Time zone", subtitle, items, [("Cancel", None if required else "cancel")],
                           start=start, selected=None if required else current_region)
        if choice is None or choice[0] == "bar":
            return None
        region = choice[1]

        names = by_region[region]
        if len(names) == 1:
            name = names[0]  # e.g. UTC: nothing more to pick
        else:
            # label each city with its current UTC offset
            items = []
            for name in names:
                try:
                    offset = timezone.TimeZone(zones[name]).utc_offset(now)
                except ValueError:
                    continue  # skip a rule this clock can't read
                items.append((city_label(name), timezone.format_offset(offset), name))
            items.sort(key=lambda item: item[0])
            values = [item[2] for item in items]
            start = values.index(current.zone) if current.zone in values else 0
            choice = ui.choose(region, subtitle, items, [("Back", "back")],
                               start=start, selected=None if required else current.zone)
            if choice is None:
                return None
            if choice[0] == "bar":
                continue  # back to regions
            name = choice[1]

        tz = timezone.set_zone(name, zones[name])
        offset = tz.utc_offset()
        ui.status("Time zone set", city_label(name))
        if show_time:
            ui.center_text("{}  {}".format(_clock_text(offset, hour24), tz.abbreviation()), ui.w // 2, ui.h // 2 + 70, 3,
                           ui.DIM)
            ui.presto.update()
        time.sleep(2)
        return True
