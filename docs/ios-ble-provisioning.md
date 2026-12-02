# iOS app: Bluetooth setup for the Presto clock

Design notes for a custom iOS app that sets up the bedroom clock over Bluetooth LE (Wi-Fi network, password, time zone, DST), the matching MicroPython changes on the Presto, and automatic time zone detection.

Status: draft / not yet implemented.

---

## Goals

- First-time setup with no USB cable or Thonny: pick a Wi-Fi network, enter the password, done.
- Change settings any time from the phone: time zone, DST handling, color, dim hours.
- Time zone and DST handled automatically, for any location, without hard-coded US rules.
- Reasonable security: someone walking past the house can't reconfigure the clock.

---

## Step 0: confirm the firmware supports Bluetooth

The Presto's wireless module (Infineon CYW43439) supports Bluetooth LE, but the MicroPython build has to include it. In Thonny's REPL on the Presto:

```python
import bluetooth
ble = bluetooth.BLE()
ble.active(True)
print(ble.config('mac'))
```

- **Works:** continue with this plan.
- **`ImportError`:** check for a newer Pimoroni Presto firmware release, or build MicroPython for the Presto with Bluetooth enabled. Until then, fall back to the Wi-Fi access-point setup page approach.

Also check the clock's epoch, since the time zone data below uses Unix timestamps:

```python
import time
print(time.gmtime(0)[0])   # 1970 = Unix epoch; 2000 = add 946684800 when comparing to Unix times
```

---

## Overview

```
 ┌──────────────────────────┐        Bluetooth LE (GATT)         ┌──────────────────────────┐
 │  iOS app (SwiftUI)       │ ◀────────────────────────────────▶ │  Presto (MicroPython)    │
 │  CoreBluetooth central   │   commands (JSON, chunked)         │  BLE peripheral          │
 │                          │   status / scan results (notify)   │  settings.json on flash  │
 └──────────────────────────┘                                     └────────────┬─────────────┘
                                                                               │ Wi-Fi
                                                                               ▼
                                                          NTP (time)  +  time zone service (offsets)
```

---

## Bluetooth GATT design

One custom service with four characteristics. Generate real 128-bit UUIDs (`uuidgen` on the Mac) and use them in both the app and the clock.

| Name | UUID (placeholder) | Properties | Purpose |
|---|---|---|---|
| **Presto Setup service** | `7A1E0000-…` | | Advertised so the app can find clocks |
| Device Info | `7A1E0001-…` | read | JSON: firmware version, Wi-Fi status, current SSID, time zone, whether setup is unlocked |
| Command | `7A1E0002-…` | write (with response) | JSON commands from the app, chunked (below) |
| Status | `7A1E0003-…` | notify | JSON replies and events from the clock |
| Wi-Fi Scan | `7A1E0004-…` | notify | Nearby networks found by the clock, one per notification |

### Message framing (chunking)

Bluetooth writes are small: 20 bytes by default, up to about 180 after iOS negotiates a bigger packet size. JSON commands are split into chunks:

```
byte 0     : flags  (bit 0 = last chunk, bit 1 = first chunk)
bytes 1..n : UTF-8 JSON fragment
```

The clock appends fragments until it sees the last-chunk flag, then parses the JSON. Notifications from the clock use the same framing. The app reads `peripheral.maximumWriteValueLength(for: .withResponse)` to size its chunks.

### Commands

| Command | Example | Needs unlock |
|---|---|---|
| `hello` | `{"cmd":"hello"}` → status with device info and a fresh nonce | no |
| `unlock` | `{"cmd":"unlock","pin":"482913"}` | — |
| `scan_wifi` | `{"cmd":"scan_wifi"}` → Wi-Fi Scan notifications | yes |
| `set_wifi` | `{"cmd":"set_wifi","ssid":"Home","password":"…"}` → status `connecting`, then `connected` + IP, or `failed` + reason | yes |
| `set_tz` | `{"cmd":"set_tz","zone":"America/Los_Angeles","transitions":[[1772964000,-25200],[1793523600,-28800]]}` | yes |
| `set_prefs` | `{"cmd":"set_prefs","color_hue":0.66,"dim_on":21,"dim_off":5}` | yes |
| `sync_time` | `{"cmd":"sync_time"}` | yes |
| `reboot` | `{"cmd":"reboot"}` | yes |

Status replies: `{"ok":true,"cmd":"set_wifi","state":"connected","ip":"192.168.1.42"}` or `{"ok":false,"cmd":"set_wifi","error":"auth_failed"}`.

### Security model

The clock advertises over Bluetooth all the time, so the app can always connect and read status. **Changing anything requires unlocking:**

1. The app sends `hello`.
2. The clock shows a random 6-digit PIN on its screen for 2 minutes.
3. The app sends `unlock` with that PIN. Wrong PIN three times locks Bluetooth setup until the next screen tap.
4. Unlock lasts until disconnect or 10 minutes, whichever comes first.

This makes changes require someone physically in the room. Extras to consider later:
- **Encrypt the Wi-Fi password in transit:** derive an AES key from the PIN plus the `hello` nonce (MicroPython has `cryptolib` AES and `hashlib.sha256`). Bluetooth LE link encryption ("pairing") would be better, but MicroPython's pairing support varies by port, so treat it as optional.
- **Remember the phone** after the first unlock (store a random token in iOS Keychain and on the clock) so the PIN is only needed once.

---

## iOS app

Paid developer account: install directly from Xcode (no 7-day expiry) and use **TestFlight** to share with family.

### Project setup
- SwiftUI app, iOS 17+.
- `Info.plist`: `NSBluetoothAlwaysUsageDescription` = "Used to set up and configure your Presto clock."
- Bluetooth needs a real iPhone; the Simulator has no Bluetooth.
- Optional: **AccessorySetupKit** (iOS 18+) gives a system-style "set up accessory" sheet and avoids asking for broad Bluetooth permission. Worth trying after the basic CoreBluetooth version works.

### Structure

```
PrestoSetup/
├── PrestoSetupApp.swift
├── BLE/
│   ├── PrestoUUIDs.swift          // service + characteristic UUIDs
│   ├── BLEManager.swift           // CBCentralManagerDelegate: scan, connect, reconnect
│   ├── PrestoConnection.swift     // CBPeripheralDelegate: discover, write chunks, reassemble notifications
│   └── Framing.swift              // chunk / reassemble helpers
├── Model/
│   ├── Commands.swift             // Codable command + status structs
│   └── TimeZoneTransitions.swift  // builds the transitions table from Foundation
└── Views/
    ├── ClockListView.swift        // nearby clocks
    ├── UnlockView.swift           // enter PIN shown on clock
    ├── WiFiSetupView.swift        // network list from clock scan + password field
    ├── SettingsView.swift         // time zone, color, dim hours, sync now
    └── StatusView.swift           // connection + last result
```

### Key CoreBluetooth flow

```swift
// BLEManager (ObservableObject)
central.scanForPeripherals(withServices: [PrestoUUIDs.service])
// didDiscover → show in list; user taps → central.connect(peripheral)
// didConnect → peripheral.discoverServices([PrestoUUIDs.service])
// didDiscoverCharacteristics → setNotifyValue(true, for: status), setNotifyValue(true, for: wifiScan)
//                             → read deviceInfo, send {"cmd":"hello"}

func send<T: Encodable>(_ command: T) {
    let json = try! JSONEncoder().encode(command)
    let maxChunk = peripheral.maximumWriteValueLength(for: .withResponse) - 1
    for (i, chunk) in json.chunked(into: maxChunk).enumerated() {
        var flags: UInt8 = 0
        if i == 0 { flags |= 0b10 }
        if (i + 1) * maxChunk >= json.count { flags |= 0b01 }
        peripheral.writeValue(Data([flags]) + chunk, for: commandChar, type: .withResponse)
    }
}
// didUpdateValueFor status → Framing reassembles → JSONDecoder → update @Published state
```

Wrap the delegate callbacks in `async` functions with `CheckedContinuation` to keep the views simple.

### Time zone from the phone

The phone already knows its time zone, so no geocoding is needed during setup:

```swift
let tz = TimeZone.current                     // e.g. America/Los_Angeles
var transitions: [[Int]] = [[Int(Date().timeIntervalSince1970), tz.secondsFromGMT()]]
var date = Date()
let end = Calendar.current.date(byAdding: .year, value: 3, to: date)!
while let next = tz.nextDaylightSavingTimeTransition(after: date), next < end {
    transitions.append([Int(next.timeIntervalSince1970), tz.secondsFromGMT(for: next)])
    date = next
}
send(SetTZ(zone: tz.identifier, transitions: transitions))
```

The settings screen defaults to the phone's zone but offers a picker (`TimeZone.knownTimeZoneIdentifiers`).

---

## Clock-side changes (MicroPython)

### 1. Settings file instead of `secrets.py`

`settings.json` on flash, written by the Bluetooth handler:

```json
{
  "wifi": { "ssid": "Home", "password": "…" },
  "tz": {
    "zone": "America/Los_Angeles",
    "transitions": [[1764576000, -28800], [1772964000, -25200], [1793523600, -28800]]
  },
  "prefs": { "color_hue": 0.125, "dim_on": 21, "dim_off": 5 }
}
```

- `settings.py` loads it, falling back to `secrets.py` values on first boot so existing setups keep working.
- Save with write-to-temp-then-rename so a power cut can't corrupt it.

### 2. Time zone offsets from a transitions table

Replaces the hard-coded US rule (`is_dst()` from the DST pull request):

```python
def utc_offset(utc_now, transitions):
    offset = transitions[0][1]
    for start, off in transitions:
        if utc_now >= start:
            offset = off
        else:
            break
    return offset
```

This works for any zone, including ones without DST (a single entry) and ones with odd rules. If the table is running out (the last entry is less than 6 months away), refresh it (see "Automatic time zone" below).

### 3. Wi-Fi connect from settings

Use `network.WLAN(network.STA_IF)` directly with the stored SSID and password instead of `presto.connect()`, which reads `secrets.py`. Report progress to the Bluetooth Status characteristic.

### 4. Bluetooth peripheral: `ble_setup.py`

Uses the low-level `bluetooth` module with an interrupt handler. Heavy work (Wi-Fi connect, writing flash) must not run inside the handler, so it queues complete messages and the main loop handles them.

```python
import bluetooth, json, struct
from micropython import const

_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_GATTS_WRITE = const(3)

SERVICE = bluetooth.UUID("7A1E0000-…")
INFO    = (bluetooth.UUID("7A1E0001-…"), bluetooth.FLAG_READ)
COMMAND = (bluetooth.UUID("7A1E0002-…"), bluetooth.FLAG_WRITE)
STATUS  = (bluetooth.UUID("7A1E0003-…"), bluetooth.FLAG_NOTIFY)
SCAN    = (bluetooth.UUID("7A1E0004-…"), bluetooth.FLAG_NOTIFY)

class SetupService:
    def __init__(self, name="Presto Clock"):
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.irq(self._irq)
        ((self.h_info, self.h_cmd, self.h_status, self.h_scan),) = \
            self.ble.gatts_register_services(((SERVICE, (INFO, COMMAND, STATUS, SCAN)),))
        self.ble.gatts_set_buffer(self.h_cmd, 256)
        self.conn = None
        self.buf = b""
        self.inbox = []          # complete JSON commands for the main loop
        self.unlocked = False
        self.name = name
        self.advertise()

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            self.conn = data[0]
        elif event == _IRQ_CENTRAL_DISCONNECT:
            self.conn, self.unlocked, self.buf = None, False, b""
            self.advertise()
        elif event == _IRQ_GATTS_WRITE and data[1] == self.h_cmd:
            chunk = self.ble.gatts_read(self.h_cmd)
            flags, part = chunk[0], chunk[1:]
            if flags & 0b10:
                self.buf = b""
            self.buf += part
            if flags & 0b01:
                self.inbox.append(self.buf)
                self.buf = b""

    def advertise(self):
        # 128-bit service UUID in the advertisement, name in the scan response (31-byte limit each)
        adv = b"\x02\x01\x06" + bytes((17, 0x07)) + bytes(SERVICE)
        resp = bytes((len(self.name) + 1, 0x09)) + self.name.encode()
        self.ble.gap_advertise(250_000, adv_data=adv, resp_data=resp)

    def notify(self, handle, obj):
        if self.conn is None:
            return
        data = json.dumps(obj).encode()
        size = 19                    # safe default; raise after the MTU exchange
        for i in range(0, len(data), size):
            flags = (0b10 if i == 0 else 0) | (0b01 if i + size >= len(data) else 0)
            self.ble.gatts_notify(self.conn, handle, bytes((flags,)) + data[i:i + size])
```

Main loop addition:

```python
while setup.inbox:
    handle_command(json.loads(setup.inbox.pop(0)))   # unlock check, then set_wifi / set_tz / …
```

`handle_command` checks `unlocked` for protected commands, applies the change, saves `settings.json`, and sends a status notification.

### 5. Screen changes
- Show the PIN full-screen while an unlock is pending.
- Small Bluetooth icon while a phone is connected.
- "Setup needed" screen with instructions when there are no Wi-Fi settings.

### Things to test early
- Bluetooth and Wi-Fi running at the same time (they share one radio chip).
- Memory: Bluetooth stack + TLS + full-resolution display buffers.
- Reconnect after the clock reboots or the phone goes out of range.

---

## Automatic time zone (no phone needed)

**Yes, this is possible.** The Presto has no GPS, so "where am I" comes from one of:
1. **The phone during Bluetooth setup** (most accurate; above).
2. **IP geolocation:** the service sees the clock's public IP and guesses the location. The time zone is almost always right, but it can be wrong behind a VPN or with some ISPs.
3. **Saved coordinates:** latitude/longitude entered once (e.g. from the iOS app) and sent to a reverse lookup.

Then the clock needs the **offset now, whether DST applies, and when the next change happens**. The transitions table above answers all three, so every option below returns that table.

### Option A: public services (quick to try)

| Service | What you send | Gives | Notes |
|---|---|---|---|
| WorldTimeAPI (`worldtimeapi.org/api/ip` or `/api/timezone/<zone>`) | nothing (IP) or a zone name | zone, current offset, DST flag, start/end of the current DST period | Free; has had reliability problems |
| ip-api.com (`/json`) | nothing (IP) | zone name, current offset | Free tier is HTTP-only, non-commercial |
| timeapi.io | zone name or coordinates | zone info including DST start/end | Free |
| GeoNames, TimeZoneDB, Google Time Zone API | coordinates | zone, offsets | Need a free username or API key (Google is paid) |

Third-party APIs change or go away, so treat them as a fallback.

### Option B: your own AWS endpoint (recommended)

A Lambda function URL that you control, using Python's built-in time zone database:

```
GET https://<id>.lambda-url.us-east-1.on.aws/tz?zone=America/Los_Angeles
GET https://<id>.lambda-url.us-east-1.on.aws/tz?lat=47.86&lng=-122.21
→ {"zone":"America/Los_Angeles","now_offset":-28800,"dst":false,
   "transitions":[[1764576000,-28800],[1772964000,-25200],[1793523600,-28800],...]}
```

```python
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from timezonefinder import TimezoneFinder   # offline lat/lng → zone name, bundled with the function

def transitions(zone, years=3, step=timedelta(minutes=15)):
    tz = ZoneInfo(zone)
    t = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    end = t + timedelta(days=365 * years)
    out, prev = [], None
    while t < end:
        off = int(t.astimezone(tz).utcoffset().total_seconds())
        if off != prev:
            out.append([int(t.timestamp()), off])
            prev = off
        t += step
    return out
```

- Package `tzdata` and `timezonefinder` with the function so the time zone rules don't depend on the runtime image.
- When a government changes its DST rules, a `tzdata` update and redeploy fixes every clock with no firmware change.
- Cost: well within Lambda's always-free tier. Set reserved concurrency to 1 to cap any abuse of the public URL.
- Optional later: if no zone or coordinates are given, use the request's source IP with an IP-to-location lookup.

### Clock behavior
1. On boot and once a day (alongside the NTP sync), if online: request the transitions for the stored zone and save them to `settings.json`.
2. If there's no stored zone yet: try the phone (Bluetooth setup), then IP-based lookup.
3. If offline: keep using the saved table. It covers 3 years, so the clock keeps correct time through DST changes even if the internet is down for a long time.
4. Convert Unix timestamps if the clock's epoch is 2000 (see Step 0).

---

## Build plan

| Phase | Work | Done when |
|---|---|---|
| 0 | Confirm `bluetooth` and the epoch on the Presto firmware | REPL check passes |
| 1 | `settings.json` + transitions-table offsets on the clock (load existing `secrets.py` as fallback) | Clock runs from `settings.json` |
| 2 | `ble_setup.py` with `hello` / `unlock` / `set_tz`; test with **nRF Connect** or **LightBlue** on the iPhone | Writing JSON from a generic app changes the time zone |
| 3 | iOS app: scan, connect, unlock, settings screen | App changes time zone and color |
| 4 | Wi-Fi scan + `set_wifi` with connect status | Fresh clock set up entirely from the phone |
| 5 | AWS `/tz` endpoint + daily refresh on the clock | Table refreshes automatically |
| 6 (optional) | PIN-derived password encryption, remembered phones, AccessorySetupKit, TestFlight | |

---

## Open questions
- Should the clock stop advertising over Bluetooth once set up (more private, but the app can only connect after a screen tap)?
- Keep `secrets.py` support long term, or drop it once Bluetooth setup works?
- One app for several clocks (e.g. a second Presto later)? The design supports it; each clock would get a unique name.
