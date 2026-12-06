# The clock's Settings menu: swipe down from the top of the clock to open it.
#
# A scrolling list (Wi-Fi, Time zone) with a Dismiss button. Picking an item
# opens that screen (wifi_setup.py, tz_picker.py); when it closes, the clock
# comes back, not this menu.
#
#   import settings_menu
#   settings_menu.run(presto)   # "wifi", "timezone", or None (dismissed / idle)

import timezone
import wifi_setup
from tz_picker import city_label
from ui import Screen


def run(presto):
    # Which item was picked, or None if the menu was dismissed or timed out.
    # Opens nothing itself: the caller runs the picked screen.
    ui = Screen(presto)
    ui.wait_release()  # the finger that swiped us open may still be down
    try:
        ssid = wifi_setup.load_credentials()[0] or ""
        zone = city_label(timezone.load().zone)
    except Exception:  # the menu still works without the current values
        ssid = zone = ""
    # the current value, dimmed at the right of each row, trimmed to leave
    # room for the item's name
    room = ui.w * 11 // 20
    items = [
        ("Wi-Fi", ui.fit(ssid, room, 2), "wifi"),
        ("Time zone", ui.fit(zone, room, 2), "timezone"),
    ]
    choice = ui.choose("Settings", None, items, [("Dismiss", "dismiss")])
    if choice is None or choice[0] == "bar":
        ui.clear()
        presto.update()
        return None
    return choice[1]
