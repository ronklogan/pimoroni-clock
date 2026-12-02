Use Thonny to connect to and edit the source files.

Copy secrets.example.py to `secrets.py` and edd the WifI network name and password. Also set `TIMEZONE_OFFSET` to your standard (winter) UTC offset, e.g. `-8` for Pacific. Daylight saving time is applied automatically using US rules (`USE_US_DST = True`), and the clock re-syncs with NTP every 6 hours to correct drift.