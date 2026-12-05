# Bedroom clock (Pimoroni Presto)

Use Thonny to connect to and edit the source files.

## Files to copy to the Presto

`main.py`, `ui.py`, `wifi_setup.py`, `timezone.py`, `tz_picker.py`, `zones.json`, the `OpenSans-*.af` fonts, and (optionally) `secrets.py`. The `tests/` folder stays on your computer.

Copy `secrets.example.py` to `secrets.py` and add the Wi-Fi network name and password, or set Wi-Fi up on screen instead (below). The clock re-syncs with NTP every 6 hours to correct drift.

## Gestures

| Gesture | Action |
|---|---|
| Swipe left from the right edge | Next color |
| Swipe right from the left edge | Previous color |
| Swipe down from the top edge | Wi-Fi setup |
| Swipe up from the bottom edge | Time zone |

Tapping does nothing, so a sleepy bump won't change anything.

## Starting up

The first time it starts, the clock opens the Wi-Fi screen. Once it's on a network, it sets the time and looks up its time zone from its IP address (`https://www.ronklogan.com/clock/timezone`, served by the website-infra repo; a VPN gives the VPN's zone). The clock uses that zone straight away; swipe up to change it. If the lookup fails, or you cancel the Wi-Fi screen, you must pick a zone (Cancel is grayed out). Without Wi-Fi, you then set the date and time by hand.

After that, if the saved network can't be reached at startup, the Wi-Fi screen opens with a Retry button. Cancel it and the clock asks for the time zone (Cancel keeps the current one) and then the date and time. Join a different network and the clock looks up its time zone again; only if it differs from the saved one does the time zone screen open, on the saved zone.

## Wi-Fi

Swipe down from the top: pick a network, type the password and tap Join. The network is saved on the Presto in `wifi.json`, which takes priority over `secrets.py`. If the clock can't connect at startup, it opens the same screen automatically, with a Retry button for the saved network.

## Time zone

Swipe up from the bottom: pick a region, then drag to scroll and tap a city. Each city shows its current UTC offset, and your current zone is highlighted. The choice is saved on the Presto in `settings.json`.

`zones.json` lists every time zone with its daylight saving rule, e.g. `"America/Los_Angeles": "PST8PDT,M3.2.0,M11.1.0"` (UTC−8, DST from the 2nd Sunday in March to the 1st Sunday in November). The clock works out DST changes itself from that rule, offline.

The list is rebuilt weekly from the official tz database by the `ClockZones` stack in the [website-infra](https://github.com/ronklogan/website-infra) repo and published at `https://www.ronklogan.com/clock/zones.json`. About once a week, after a time sync, the clock downloads it and updates the saved rule if your zone's rules changed. To use a different URL, set `ZONES_URL` in `secrets.py`. The copy of `zones.json` in this repo is the starting point, so the picker also works offline or before that stack is deployed.

Until a zone is picked on screen, the clock uses `TIMEZONE_OFFSET` (standard/winter hours from UTC, e.g. `-8`) and `USE_US_DST` from `secrets.py`, as before.

## Tests (on your computer)

```
python3 -m unittest discover tests
```

Compares `timezone.py` with Python's own time zone library for every zone through 2035, and checks the time zone lookup's handling of the server's answers.
