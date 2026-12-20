# Bedroom clock (Pimoroni Presto)

<img src="docs/clock.png" alt="The bedroom clock showing 9:36, Saturday 19 December, and the moon" width="320">

A bedside clock for the [Pimoroni Presto](https://shop.pimoroni.com/products/presto), written in MicroPython. It shows the time in big rolling digits, the date, a ring that counts the seconds, and the current phase of the moon. It sets itself over Wi-Fi, knows every time zone's daylight saving rules, and dims itself at night.

## What you need

- A Pimoroni Presto
- A USB-C cable that carries data (some only charge)
- A Mac, Windows or Linux computer, to copy the files
- A 2.4 GHz Wi-Fi network (the Presto can't use 5 GHz). Without one, the clock still works, but you set the time by hand and there's no moon.

That's all. [Alexa](#alexa) voice control and [updating over Wi-Fi](#updating-over-wi-fi) are optional extras that need your own AWS account; skip those sections if you don't want them.

## Quick start

1. **Get the code.** Clone it, or use **Code > Download ZIP** on GitHub and unzip it. Run the commands in this README from that folder.

   ```
   git clone https://github.com/ronklogan/pimoroni-clock.git
   cd pimoroni-clock
   ```

2. **Install the Presto's firmware.** The clock needs Pimoroni's own version of MicroPython, not the standard one. It was built and tested with [v1.0.0](https://github.com/pimoroni/presto/releases/tag/v1.0.0); later versions may work but are untested.
   1. Back up anything you want to keep from the Presto.
   2. Download `presto-v1.0.0-micropython.uf2`.
   3. Plug in the Presto, hold down its BOOT button and tap RESET. A drive named "RP2350" appears.
   4. Drag the `.uf2` file onto that drive. The Presto restarts by itself.
3. **Copy the clock's files** with Thonny or `mpremote` ([Connecting to the Presto](#connecting-to-the-presto)). This replaces the Presto's own `main.py`, so the clock runs whenever it has power.
4. **Restart it and pick your Wi-Fi network** on the screen. The clock then sets its time and time zone ([Starting up](#starting-up)).

To go back to Pimoroni's demos, install the firmware file ending in `-with-filesystem.uf2`. It erases everything on the Presto, the clock included.

## Connecting to the Presto

Plug the Presto into your computer, then use either of these to copy files to it: Thonny, an app with a file browser, or `mpremote`, MicroPython's command-line tool.

Only one program can use the USB connection at a time, so disconnect or quit one before using another. Connecting also stops the clock: restart it when you're done.

### Thonny

On a Mac with [Homebrew](https://brew.sh):

```
brew install --cask thonny
```

On Windows, Linux, or a Mac without Homebrew, download it from [thonny.org](https://thonny.org).

1. In **Run > Configure interpreter**, choose **MicroPython (Raspberry Pi Pico)** and the Presto's port.
2. Click **Stop** to interrupt the clock and connect.
3. Turn on **View > Files**. Your computer's files are at the top and the Presto's are below.
4. Select the files to copy, right-click and choose **Upload to /**.
5. Unplug the Presto and plug it back in to start the clock.

You can also open a file straight from the Presto, edit it and save it back.

### mpremote

On a Mac with Homebrew:

```
brew install mpremote
```

Anywhere else, with Python installed:

```
pip install mpremote
```

It finds the Presto by itself. From this folder, copy everything the clock needs and restart it:

```
mpremote cp boot.py update.py main.py config.py ui.py settings_menu.py wifi_setup.py timezone.py tz_picker.py net.py moon.py alexa.py mqtt.py zones.json OpenSans-Bold.af OpenSans-ExtraBold.af OpenSans-SemiBold.af : + reset
```

The `:` means the Presto, and files that haven't changed are skipped. Other useful commands:

| Command | What it does |
|---|---|
| `mpremote ls` | List the files on the Presto |
| `mpremote cp main.py : + reset` | Copy one file and restart the clock |
| `mpremote cp :settings.json .` | Copy a file from the Presto to this folder |
| `mpremote rm :old.py` | Delete a file from the Presto |
| `mpremote run main.py` | Run the clock from your computer and show its messages (Control-C stops it) |
| `mpremote connect list` | List the connected devices |

Once the clock is set up, it can also be updated [over Wi-Fi](#updating-over-wi-fi).

## Files to copy to the Presto

`boot.py`, `update.py`, `main.py`, `config.py`, `ui.py`, `settings_menu.py`, `wifi_setup.py`, `timezone.py`, `tz_picker.py`, `net.py`, `moon.py`, `alexa.py`, `mqtt.py`, `zones.json`, the `OpenSans-*.af` fonts, the `certs/` folder (for Alexa; see below), and (optionally) `secrets.py`. The `tests/`, `tools/` and `docs/` folders stay on your computer.

You don't need `secrets.py`: the clock asks for your Wi-Fi network on screen. To put the network on the clock ahead of time instead, copy `secrets.example.py` to `secrets.py`, fill it in and copy it to the Presto too. The clock re-syncs with NTP every 6 hours to correct drift.

## Configuration

`config.py` says where the clock gets its data from and how it looks. The defaults are the original author's servers:

| Setting | What it's for | Set to `None` and… |
|---|---|---|
| `ZONES_URL` | A fresh `zones.json` about once a week | the clock keeps using the `zones.json` you copied to it |
| `DETECT_URL` | The time zone for the clock's IP address, when it joins a network | you pick the time zone on screen |
| `MOON_URL` | A moon picture every 6 hours (format in `moon.py`) | there's no moon |
| `UPDATE_URL` | Where over-the-air updates are downloaded from (below) | you update over USB |
| `IOT_THING` | Alexa: the AWS IoT thing the clock follows | (only used once `certs/` holds a certificate) |

Everything else works without any of them.

You're welcome to keep the defaults, but they're one person's servers, with no promise that they'll stay up. Like any website, they see your clock's IP address. The moon pictures run through the end of 2030; after that, the moon stops appearing.

### Changing how it looks

These are in `config.py` too:

| Setting | Default | What it does |
|---|---|---|
| `HOUR_24` | `False` | `True`: 24-hour time (09:36, 21:36) |
| `MOON_SOUTH` | `False` | `True`: turns the moon the way it looks from the southern hemisphere, where it's upside down compared with the north |
| `MOON_TINT` | `True` | `True`: the moon is drawn in the digits' color. `False`: in its own colors |
| `DIM_START`, `DIM_STOP` | `21`, `5` | When the clock dims each night, and when it stops: hours from 0 (midnight) to 23. Use the same hour for both and it never dims |

Copy `config.py` to the Presto and restart the clock for a change to take effect.

Alexa can change all of these except `MOON_TINT` ([Alexa](#alexa)). The clock remembers what she set until you change that setting in `config.py`; after that, `config.py` wins.

Swiping steps through the colors in `COLORS`, near the top of `main.py`.

## Gestures

| Gesture | Action |
|---|---|
| Swipe left from the right edge | Next color |
| Swipe right from the left edge | Previous color |
| Swipe down from the top edge | Settings: Wi-Fi and Time zone |

Tapping does nothing, so a sleepy bump won't change anything. The exception: when Alexa has turned the screen off, any touch turns it back on.

## Alexa

"Alexa, set the bedroom clock to blue", "…turn off the bedroom clock", "…set the bedroom clock to 50 percent" (backlight), "…set the bedroom clock display to dim / bright / auto", and "Alexa, turn on clock sync". She can also change the [settings above](#changing-how-it-looks): "Alexa, turn on twenty four hour time on the bedroom clock", "…turn on southern hemisphere on the bedroom clock", "…set dim start to 10 PM on the bedroom clock" and "…set dim stop to 6 AM on the bedroom clock". The clock follows its AWS IoT Device Shadow over MQTT (`alexa.py`, `mqtt.py`), which an Alexa Smart Home skill updates. This needs your own AWS account and Amazon developer account; the design, and what to set up on the AWS and Alexa side, are in [docs/alexa-architecture.md](docs/alexa-architecture.md).

The clock's certificate and key go in `certs/` (git-ignored): `tools/iot_certs.sh` makes the key and downloads the certificate, and `python3 tools/run_iot_test.py` copies them to the Presto and checks the connection. Without `certs/`, the clock works as before, without voice control.

## Updating over Wi-Fi

Once `boot.py` and `update.py` are on the clock (copied over USB once), update it from your computer without unplugging it:

```
CLOCK_BUCKET=your-site-bucket python3 tools/publish_update.py
```

The script uploads the clock's files to the S3 bucket that serves `UPDATE_URL` (each named by its SHA-256, so they can be cached for good), then asks the clock for the update through its Device Shadow, the same way Alexa changes its color, and waits until the clock reports the new version. The clock downloads only the files that changed, checks each against its hash, shows "Updating..." and restarts. The version is the git commit (`git describe`); uncommitted edits are sent too, marked `-dirty`. `--dry-run` lists what would be sent.

- **A bad update rolls itself back.** A new version is on trial until it has run for 2 minutes. If it crashes or hangs, unplug the clock and plug it back in: `boot.py` (which `main.py` runs first) sees it never got that far and puts the previous files back (kept in `backup/`). The shadow's `updateError` says it rolled back.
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

Compares `timezone.py` with Python's own time zone library for every zone through 2035, and checks the time zone lookup, the moon picture, the display settings and over-the-air updates.

## Troubleshooting

- **The computer can't find the Presto.** Try another USB cable, since charge-only ones are common. On Linux, your user may need to be in the `dialout` group.
- **"Failed to access" or the port is busy.** Another program is using the connection. Quit Thonny, or disconnect the Presto in your editor.
- **The screen is blank or frozen.** Connecting from a computer stops the clock, so unplug it and plug it back in. If that doesn't help, `mpremote run main.py` shows any error message. A missing module usually means a file wasn't copied, or the Presto has the wrong firmware.
- **Your Wi-Fi network isn't in the list.** Check that it's a 2.4 GHz network.
- **The time zone is wrong.** It's a guess from your IP address, so a VPN can fool it. Swipe down from the top and tap **Time zone**.
- **There's no moon.** It needs Wi-Fi, and appears shortly after the clock sets its time. If a download fails, the clock tries again in 10 minutes.
- **To start over** as if the clock were new:

  ```
  mpremote rm :wifi.json :settings.json + reset
  ```

## License

The code is under the [MIT License](LICENSE). The `OpenSans-*.af` fonts are [Open Sans](https://github.com/googlefonts/opensans), converted for PicoVector, under the [SIL Open Font License](OpenSans-LICENSE.txt).
