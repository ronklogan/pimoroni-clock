Use Thonny to connect to and edit the source files.

Copy secrets.example.py to `secrets.py` and edd the WifI network name and password. Also set `TIMEZONE_OFFSET` to your standard (winter) UTC offset, e.g. `-8` for Pacific. Daylight saving time is applied automatically using US rules (`USE_US_DST = True`), and the clock re-syncs with NTP every 6 hours to correct drift.

Copy `wifi_setup.py` to the Presto alongside `main.py`. To change Wi-Fi without a computer, swipe down from the top of the screen: pick a network, type the password and tap Join. The network is saved on the Presto in `wifi.json`, which takes priority over `secrets.py`. If the clock can't connect at startup, it opens the same screen automatically.

To change the clock color, swipe left from the right edge for the next color, or right from the left edge for the previous one. Tapping does nothing, so a sleepy bump won't change anything.
