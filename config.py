# How the clock looks, where it gets its data from, and its AWS IoT identity.
#
# The default servers are the original author's servers, which serve this clock.
# To run your own, change them here. Set a URL to None to turn that feature
# off: the clock works without any of them.

# zones.json (every time zone and its daylight saving rule), checked about once
# a week. None: keep using the copy of zones.json on the clock.
ZONES_URL = "https://www.ronklogan.com/clock/zones.json"

# Answers with the IANA time zone name for the caller's IP address, as plain
# text, or 204 if it can't tell. Used when the clock joins a network.
# None: always ask for the time zone on screen.
DETECT_URL = "https://www.ronklogan.com/clock/timezone"

# A 128 x 128 moon picture for every 6 hours (UTC), raw RGB565 (see moon.py),
# filled in with year, month, day and hour. None: no moon.
MOON_URL = "https://moon.ronklogan.com/{:04d}/{:02d}/{:02d}T{:02d}.rgb565"

# Over-the-air updates: where tools/publish_update.py uploads the clock's files
# (each named by its SHA-256) for the clock to download. Ends in "/".
# None: update over USB only.
UPDATE_URL = "https://www.ronklogan.com/clock/update/"

# True: draw the moon in the digits' color. False: in its own colors.
MOON_TINT = True

# Alexa can change these four as well. Her choice is kept on the clock until
# you change the setting here.
# True: 24-hour time (09:36, 21:36). False: 12-hour (9:36).
HOUR_24 = False
# True: show the moon the way it looks from the southern hemisphere, upside
# down compared with the northern one.
MOON_SOUTH = False
# The clock dims from DIM_START until DIM_STOP, every night: hours from 0
# (midnight) to 23. The same hour for both: it never dims.
DIM_START = 21
DIM_STOP = 5

# Alexa: the AWS IoT thing whose Device Shadow the clock follows, also its MQTT
# client ID. Only used when certs/ holds a certificate (docs/alexa-architecture.md).
IOT_THING = "ronklogan-presto-clock"
