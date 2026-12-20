# Bedroom clock (Pimoroni Presto)

<img src="docs/clock.png" alt="The bedroom clock showing 9:36, Saturday 19 December, and the moon" width="320">

Use Thonny to connect to and edit the source files.

## Files to copy to the Presto

`boot.py`, `update.py`, `main.py`, `config.py`, `ui.py`, `settings_menu.py`, `wifi_setup.py`, `timezone.py`, `tz_picker.py`, `net.py`, `moon.py`, `alexa.py`, `mqtt.py`, `zones.json`, the `OpenSans-*.af` fonts, the `certs/` folder (for Alexa; see below), and (optionally) `secrets.py`. The `tests/`, `tools/` and `docs/` folders stay on your computer.

Copy `secrets.example.py` to `secrets.py` and add the Wi-Fi network name and password, or set Wi-Fi up on screen instead (below). The clock re-syncs with NTP every 6 hours to correct drift.

## Configuration

`config.py` says where the clock gets its data from. The defaults are the original author's servers:

| Setting | What it's for | Set to `None` and… |
|---|---|---|
| `ZONES_URL` | A fresh `zones.json` about once a week | the clock keeps using the `zones.json` you copied to it |
| `DETECT_URL` | The time zone for the clock's IP address, when it joins a network | you pick the time zone on screen |
| `MOON_URL` | A moon picture every 6 hours (format in `moon.py`) | there's no moon |
| `MOON_TINT` | `True`: the moon is drawn in the digits' color; `False`: in its own colors | (not a URL: set `True` or `False`) |
| `UPDATE_URL` | Where over-the-air updates are downloaded from (below) | you update over USB |
| `IOT_THING` | Alexa: the AWS IoT thing the clock follows | (only used once `certs/` holds a certificate) |

Everything else works without any of them.

## Gestures

| Gesture | Action |
|---|---|
| Swipe left from the right edge | Next color |
| Swipe right from the left edge | Previous color |
| Swipe down from the top edge | Settings: Wi-Fi and Time zone |

Tapping does nothing, so a sleepy bump won't change anything. The exception: when Alexa has turned the screen off, any touch turns it back on.

## Alexa

"Alexa, set the bedroom clock to blue", "…turn off the bedroom clock", "…set the bedroom clock to 50 percent" (backlight), "…set the bedroom clock display to dim / bright / auto", and "Alexa, turn on clock sync". The clock follows its AWS IoT Device Shadow over MQTT (`alexa.py`, `mqtt.py`), which an Alexa Smart Home skill updates. This needs your own AWS account and Amazon developer account; the design, and what to set up on the AWS and Alexa side, are in [docs/alexa-architecture.md](docs/alexa-architecture.md).

The clock's certificate and key go in `certs/` (git-ignored): `tools/iot_certs.sh` makes the key and downloads the certificate, and `python3 tools/run_iot_test.py` copies them to the Presto and checks the connection. Without `certs/`, the clock works as before, without voice control.

## Updating over Wi-Fi

Once `boot.py` and `update.py` are on the clock (copied over USB once), update it from your computer without unplugging it:

```
CLOCK_BUCKET=your-site-bucket python3 tools/publish_update.py
```

The script uploads the clock's files to the S3 bucket that serves `UPDATE_URL` (each named by its SHA-256, so they can be cached for good), then asks the clock for the update through its Device Shadow, the same way Alexa changes its color, and waits until the clock reports the new version. The clock downloads only the files that changed, checks each against its hash, shows "Updating..." and restarts. The version is the git commit (`git describe`); uncommitted edits are sent too, marked `-dirty`. `--dry-run` lists what would be sent.

- **A bad update rolls itself back.** A new version is on trial until it has run for 2 minutes. If it crashes or hangs, unplug the clock and plug it back in: `boot.py` sees it never got that far and puts the previous files back (kept in `backup/`). The shadow's `updateError` says it rolled back.
- **Never sent:** `boot.py` (the way back, so copy it over USB), `secrets.py`, and what lives only on the clock: `wifi.json`, `settings.json`, `zones.json`, `certs/`.
- **Offline?** The request waits in the shadow, and the clock updates when it's next online.
- **Security:** the request arrives over the clock's certificate-checked AWS IoT connection and carries the manifest's hash, and every file is checked against the manifest, so a tampered download is refused even though `net.py` doesn't check the web server's certificate.
- Needs the Alexa setup's `certs/` on the clock, and on your computer the AWS CLI with `s3:PutObject` on the bucket and shadow access to the thing.

## Starting up

The first time it starts, the clock opens the Wi-Fi screen. Once it's on a network, it sets the time and looks up its time zone from its IP address (`DETECT_URL` in `config.py`; a VPN gives the VPN's zone). The clock uses that zone straight away; change it in Settings. If the lookup fails, or you cancel the Wi-Fi screen, you must pick a zone (Cancel is grayed out). Without Wi-Fi, you then set the date and time by hand.

After that, if the saved network can't be reached at startup, the Wi-Fi screen opens with a Retry button. Cancel it and the clock asks for the time zone (Cancel keeps the current one) and then the date and time. Join a different network and the clock looks up its time zone again; only if it differs from the saved one does the time zone screen open, on the saved zone.

## Wi-Fi

Swipe down from the top and tap **Wi-Fi**: pick a network, type the password and tap Join. The network is saved on the Presto in `wifi.json`, which takes priority over `secrets.py`. If the clock can't connect at startup, it opens the same screen automatically, with a Retry button for the saved network.

## Time zone

Swipe down from the top and tap **Time zone**: pick a region, then drag to scroll and tap a city. Each city shows its current UTC offset, and your current zone is highlighted. The choice is saved on the Presto in `settings.json`.

`zones.json` lists every time zone with its daylight saving rule, e.g. `"America/Los_Angeles": "PST8PDT,M3.2.0,M11.1.0"` (UTC−8, DST from the 2nd Sunday in March to the 1st Sunday in November). The clock works out DST changes itself from that rule, offline.

The author's server rebuilds the list weekly from the official tz database (`ZONES_URL` in `config.py`). About once a week, after a time sync, the clock downloads it and updates the saved rule if your zone's rules changed. The copy of `zones.json` in this repo is the starting point, so the picker also works offline, or with `ZONES_URL = None`.

Until a zone is picked on screen, the clock uses `TIMEZONE_OFFSET` (standard/winter hours from UTC, e.g. `-8`) and `USE_US_DST` from `secrets.py`, as before.

## Tests (on your computer)

```
python3 -m unittest discover tests
```

Compares `timezone.py` with Python's own time zone library for every zone through 2035, and checks the time zone lookup's handling of the server's answers.
