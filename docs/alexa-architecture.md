# Controlling the Presto clock with Alexa

Design notes for adding voice control to the bedroom clock. Two approaches are covered:

1. **Custom Alexa skill on AWS** (primary plan — learning project)
2. **Home Assistant on a Raspberry Pi** (alternative)

Status: Option 1 is the plan. Phase 1 (the clock talking to AWS IoT Core) is proven by a connection test; nothing else is built yet. Updated 2026-12-04 for the current clock (asyncio tasks, edge-swipe colors) and for building the AWS side in the [website-infra](https://github.com/ronklogan/website-infra) CDK repo.

---

## Goals

| Command | Example phrase | Clock behavior |
|---|---|---|
| Change color | "Alexa, set the bedroom clock to blue" | Change the digit/LED hue |
| Dim / bright | "Alexa, set the bedroom clock display to dim" | Override the scheduled dimming (Auto / Bright / Dim) |
| Time refresh | "Alexa, turn on clock sync" *or* "Alexa, ask bedroom clock to sync the time" | Run an NTP sync now |
| Screen on/off (bonus) | "Alexa, turn off the bedroom clock" | Backlight off/on |
| Backlight level (bonus) | "Alexa, set the bedroom clock to 30%" | Set backlight brightness |

---

## Standard vs. custom commands

Alexa has two kinds of skills, and they handle commands differently.

### Smart Home skill (recommended for this project)
- Uses Amazon's **predefined interfaces**, but you don't need an invocation name: "Alexa, set the bedroom clock to blue" just works.
- Shows up as a device in the Alexa app (tile, routines, groups).
- The interfaces aren't limited to lights. Several of them let **you name the setting**:
  - `Alexa.PowerController`: on/off
  - `Alexa.BrightnessController`: 0–100%
  - `Alexa.ColorController`: named colors → hue/saturation/brightness
  - `Alexa.ModeController`: a named setting with named values (e.g. *Display* = Auto / Bright / Dim)
  - `Alexa.ToggleController`: a named on/off feature (e.g. *Night mode*)
  - `Alexa.RangeController`: a named numeric setting
  - `Alexa.SceneController`: a "scene" you activate ("Alexa, turn on clock sync")
- Phrasing is constrained by the interface (e.g. "set *X* *setting* to *value*").

### Custom skill
- **Any phrasing you define**, but it must be addressed through an invocation name: "Alexa, ask *bedroom clock* to sync the time."
- Doesn't appear as a smart home device.
- Good for one-off actions that don't fit a device model.

### Plan
- **Smart Home skill** for color, display mode, power, and backlight.
- **Time sync** as a `SceneController` endpoint called "Clock Sync" (phase 1). A small custom skill can come later if "ask bedroom clock to…" phrasing is wanted.
- Alexa **Routines** can map any custom phrase to any of the above ("Alexa, bedtime" → display Dim + color Red).

---

## Option 1: Custom Alexa skill on AWS

### Architecture

```
 "Alexa, set the bedroom clock to blue"
            │
            ▼
   ┌─────────────────┐     directive (JSON)    ┌──────────────────────┐
   │  Echo / Alexa   │ ─────────────────────▶ │  AWS Lambda           │
   │  Smart Home svc │ ◀───────────────────── │  (us-east-1, TS)      │
   └─────────────────┘     response            │  skill handler        │
            ▲                                   └──────────┬───────────┘
            │ Login with Amazon                            │ UpdateThingShadow / GetThingShadow
            │ (account linking)                            ▼
            │                                   ┌──────────────────────┐
            │                                   │  AWS IoT Core         │
            │                                   │  Thing + Shadow       │
            │                                   │  Device Shadow        │
            │                                   └──────────┬───────────┘
            │                                              │ MQTT over TLS (port 8883)
            │                                              │ X.509 client certificate
            │                                              ▼
            │                                   ┌──────────────────────┐
            └──── (optional) ChangeReport ───── │  Pimoroni Presto      │
                  via IoT Rule → Lambda         │  MicroPython          │
                                                └──────────────────────┘
```

### Components

| Component | Role | Notes |
|---|---|---|
| **Alexa Developer Console** | Defines the Smart Home skill | Leave it in *development* mode; it works on your own account without publishing |
| **Login with Amazon (LWA)** | Account linking (required for Smart Home skills) | Create a security profile; single user, so no user database needed |
| **AWS Lambda** | Receives Alexa directives, updates the shadow, returns responses | Must be in **us-east-1** for North America; add the Alexa Smart Home trigger with **skill ID verification**. TypeScript, built like the website's other Lambdas |
| **AWS IoT Core** (us-east-1) | Device identity, MQTT broker, Device Shadow | One Thing, one certificate, one locked-down policy, all named `ronklogan-presto-clock` and owned by website-infra |
| **Device Shadow** | Stores *desired* (from Alexa) and *reported* (from clock) state | Clock gets changes even if it was offline when the command was sent |
| **Presto** | Subscribes to shadow delta, applies changes, reports state | An `alexa` asyncio task beside the clock's others; `umqtt.simple` (built into the Presto firmware) over `ssl` |
| **website-infra** | Infrastructure as code for all of the AWS side | A new `ClockAlexa` stack in us-east-1 |

### Shadow document

```json
{
  "state": {
    "desired": {
      "power": "ON",
      "color": { "hue": 0.66, "saturation": 1.0 },
      "displayMode": "AUTO",
      "backlight": 0.2,
      "syncRequest": 17
    },
    "reported": {
      "power": "ON",
      "color": { "hue": 0.66, "saturation": 1.0 },
      "displayMode": "AUTO",
      "dimmedNow": true,
      "backlight": 0.2,
      "syncRequest": 17,
      "lastSync": 1796100000
    }
  }
}
```

- `displayMode`: `AUTO` keeps the existing 21:00–05:00 schedule; `BRIGHT` and `DIM` override it.
- `syncRequest`: a counter. Lambda increments it. When the clock sees a new value it sets `next_sync = 0`, so its `sync` task runs an NTP sync right away, and reports `lastSync` afterwards.
- Hue is stored 0–1 to match the HSV pens in `main.py` (Alexa sends 0–360°; Lambda divides by 360).
- The first `get` on a new thing answers 404 ("No shadow exists"); the clock then reports its current state, which creates the shadow.

### MQTT topics used by the clock

| Topic | Direction | Purpose |
|---|---|---|
| `$aws/things/ronklogan-presto-clock/shadow/get` | clock → AWS | Ask for full state on boot |
| `$aws/things/ronklogan-presto-clock/shadow/get/accepted` | AWS → clock | Full shadow reply |
| `$aws/things/ronklogan-presto-clock/shadow/update/delta` | AWS → clock | Only the fields where desired ≠ reported |
| `$aws/things/ronklogan-presto-clock/shadow/update` | clock → AWS | Publish `reported` state |

### Alexa discovery: endpoints and capabilities

Two endpoints:

**`presto-bedroom-clock`** (display category `LIGHT`, friendly name "Bedroom Clock")
- `Alexa.PowerController`: `powerState`
- `Alexa.BrightnessController`: `brightness` (backlight)
- `Alexa.ColorController`: `color`
- `Alexa.ModeController`, instance `Clock.DisplayMode`, friendly name "Display", values `Auto`, `Bright`, `Dim`
- `Alexa.EndpointHealth`: `connectivity` (from IoT lifecycle/shadow timestamp)
- `Alexa` (base interface)

**`presto-clock-sync`** (display category `SCENE_TRIGGER`, friendly name "Clock Sync")
- `Alexa.SceneController`: `Activate` → increment `syncRequest`

Example ModeController capability in the discovery response:

```json
{
  "type": "AlexaInterface",
  "interface": "Alexa.ModeController",
  "instance": "Clock.DisplayMode",
  "version": "3",
  "properties": { "supported": [{ "name": "mode" }], "retrievable": true, "proactivelyReported": false },
  "capabilityResources": { "friendlyNames": [
    { "@type": "text", "value": { "text": "Display", "locale": "en-US" } } ] },
  "configuration": { "ordered": false, "supportedModes": [
    { "value": "DisplayMode.Auto",   "modeResources": { "friendlyNames": [{ "@type": "text", "value": { "text": "Auto",   "locale": "en-US" } }] } },
    { "value": "DisplayMode.Bright", "modeResources": { "friendlyNames": [{ "@type": "text", "value": { "text": "Bright", "locale": "en-US" } }] } },
    { "value": "DisplayMode.Dim",    "modeResources": { "friendlyNames": [{ "@type": "text", "value": { "text": "Dim",    "locale": "en-US" } }] } }
  ] }
}
```

### Lambda handler outline

TypeScript in website-infra, `lambda/alexa/smartHome/index.ts`, with a vitest test beside it, bundled by esbuild like the other functions (`lib/bundle-lambda.ts`; nodejs26.x, arm64). It uses `@aws-sdk/client-iot-data-plane` (`UpdateThingShadow`, `GetThingShadow`), which the Lambda runtime provides.

```
handler(event):
    const { namespace, name } = event.directive.header
    Alexa.Discovery            -> discovery response (the two endpoints above)
    Alexa.Authorization        -> AcceptGrant response (needed for proactive reporting later)
    Alexa / ReportState        -> state report from the shadow's reported state
    Alexa.PowerController      -> desired.power = ON | OFF
    Alexa.ColorController      -> desired.color = { hue: h / 360, saturation: s }
    Alexa.BrightnessController -> desired.backlight = pct / 100
    Alexa.ModeController       -> desired.displayMode = AUTO | BRIGHT | DIM
    Alexa.SceneController      -> desired.syncRequest = current + 1
    -> response with the new property values
```

The role needs only `iot:UpdateThingShadow` and `iot:GetThingShadow` on the one Thing's ARN, plus its own log group.

### AWS resources (website-infra `ClockAlexa` stack, us-east-1)

- **IoT Thing** `ronklogan-presto-clock`, **policy** `ronklogan-presto-clock`, and the **certificate** and its two attachments. The stack creates them (`lib/clock-alexa-stack.ts`, with a test). The certificate is signed from `iot/ronklogan-presto-clock.csr`, a certificate request made by `tools/iot_certs.sh csr`, so its private key only ever exists on the Mac and the Presto.
- **Lambda** `alexa-smart-home`, its role and log group (30 days), and the permission for the Alexa Smart Home trigger with the skill ID.
- The IoT data endpoint is per account and region: `aws iot describe-endpoint --endpoint-type iot:Data-ATS --region us-east-1`.
- Not in CloudFormation: the Alexa skill and the Login with Amazon security profile (developer console).

### Clock-side changes (MicroPython)

The clock runs as asyncio tasks (`clock`, `touch`, `sync`, `zones`, `moon`; see `main.py`). Alexa control adds one more:

1. **Files on flash**, in `certs/` (kept out of git by `.gitignore`): `device.crt.der`, `device.key.der`, `AmazonRootCA1.der` and `endpoint.txt`. DER loads directly into MicroPython's `ssl`; `tools/run_iot_test.py` copies them over.
2. **Connect:** `ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)` with `verify_mode = CERT_REQUIRED`, `load_verify_locations(cadata=<root CA>)` and `load_cert_chain(<cert>, <key>)`; then an MQTT client with client ID `ronklogan-presto-clock` on port 8883, keepalive 60 s. The connection test used the firmware's `umqtt.simple`, whose sockets block: connecting took about 1 s, which would freeze the clock face for that second. The clock should instead use a small asyncio MQTT client over `asyncio.open_connection(..., ssl=context)`, like `net.py`, so it waits for the network without blocking. Only the DNS lookup and the TLS handshake's math still block; time those before deciding anything else. Reconnect with backoff when the connection drops.
3. **`alexa_task`:** after connecting, subscribe to `update/delta` and `get/accepted` (and `get/rejected` for the first boot), publish to `get`, and apply the state. Then loop: `client.check_msg()` (doesn't wait when nothing has arrived), a `client.ping()` within the keepalive, and `await asyncio.sleep_ms(100)` so the other tasks run. Skip all of it while Wi-Fi is down (`online()`), as the other tasks do. Run it under `keep_running` like the others.
4. **Apply changes:**
   - `color` → any hue, not just the four `COLORS` presets: build the bright, dimmed and shadow pens (and the LED color) for that hue. Edge swipes still step through the presets.
   - `displayMode` → `AUTO` uses `is_dim_hour()` (21:00–05:00); `BRIGHT` and `DIM` set `dimmed` regardless.
   - `power` / `backlight` → `presto.set_backlight()` (0 for off; it's 0.2 today).
   - `syncRequest` changed → `next_sync = 0`.
   - Set `first_render = True` so the face redraws.
5. **Report** the new state to `shadow/update` after applying a change, and after an edge swipe changes the color.
6. **Remember** the color and display mode in `settings.json`, so they survive a restart without the network.
7. **Pauses:** the Wi-Fi and time zone screens block every task while they're up. MQTT keepalive is 60 s, so after a long stay in a setup screen, expect to reconnect.

### Connection test (phase 1)

`tools/iot_test.py` runs on the Presto; `tools/run_iot_test.py` drives it from the Mac:

```
python3 tools/run_iot_test.py /dev/cu.usbmodem1101
```

It copies `certs/` to the Presto, connects to IoT Core, reads the shadow, waits while the Mac sets a random desired color with the AWS CLI, then reports that color back and checks that the shadow has no delta left. Run on 2026-12-04 (MicroPython 1.26 on the Presto, 8 MB free):

| Step | Result |
|---|---|
| TLS (client certificate, server checked against Amazon Root CA 1) + MQTT connect | 1.0 s |
| Subscribe to 5 shadow topics | 0.9 s |
| First shadow `get` | 404, no shadow yet (as expected) |
| Mac changes `desired` → clock receives the delta | 0.84 s, including the AWS CLI's own start-up |
| Clock reports the state; shadow `desired` = `reported` | PASS |

Setting up the files (the AWS resources come from website-infra's `ClockAlexa` stack):

```
tools/iot_certs.sh csr      # new P-256 key in certs/, request in website-infra/iot/ (then deploy ClockAlexa)
tools/iot_certs.sh fetch    # signed certificate, Amazon Root CA 1 (from the macOS keychain) and endpoint into certs/
```

The policy allows only:

| Action | Resource |
|---|---|
| `iot:Connect` | `client/ronklogan-presto-clock` |
| `iot:Publish`, `iot:Receive` | `topic/$aws/things/ronklogan-presto-clock/shadow/*` |
| `iot:Subscribe` | `topicfilter/$aws/things/ronklogan-presto-clock/shadow/*` |

### Security checklist
- [x] IoT policy limited to `iot:Connect` for client ID `ronklogan-presto-clock` and publish/subscribe/receive on that Thing's shadow topics only
- [x] Private key never committed (`certs/` in `.gitignore`), and generated locally rather than by AWS
- [x] Clock checks IoT Core's server certificate (`CERT_REQUIRED` against Amazon Root CA 1)
- [ ] Lambda trigger restricted to the skill ID
- [ ] Lambda role scoped to the single Thing
- [ ] AWS Budget alert (e.g. $1/month)

### Cost (one clock, personal use)
- Alexa skill and Login with Amazon: free
- Lambda: well within the always-free tier (1M requests/month)
- IoT Core: about $0.04/year for 24/7 connection; messages $1 per million
- **Expected total: a few cents a year**

### Build plan

| Phase | Work | Done when |
|---|---|---|
| 1 ✅ | IoT Thing, certificate, policy (website-infra `ClockAlexa`); connect the Presto; change the shadow from the Mac | `tools/run_iot_test.py` passes |
| 1b | `alexa_task` in `main.py`: apply color, display mode, backlight and sync; report state | `aws iot-data update-thing-shadow` turns the clock blue |
| 2 | `ClockAlexa` stack: Lambda handling Discovery, Power, Color, Mode, Brightness, Scene, ReportState, with vitest tests on sample directives | Tests pass; a test event in the Lambda console changes the shadow |
| 3 | Alexa Smart Home skill + LWA account linking; enable in the Alexa app; discover devices | "Alexa, set the bedroom clock to blue" works |
| 4 (optional) | Proactive state reporting: IoT Rule on `reported` changes → Lambda → Alexa Event Gateway (`ChangeReport`) | Alexa app tile updates when the screen is tapped |
| 5 (optional) | Custom skill "bedroom clock" for free-form commands | |

---

## Option 2: Home Assistant on a Raspberry Pi

[Home Assistant](https://www.home-assistant.io/) is a free, open-source smart home hub that runs on your own hardware. A spare Raspberry Pi 4 or 5 running **Home Assistant OS** works well.

### Architecture

```
 Echo ──▶ Alexa ──▶ (Nabu Casa cloud  OR  self-hosted Alexa skill) ──▶ Home Assistant (RPi)
                                                                         │
                                                                         │ Mosquitto MQTT broker (add-on)
                                                                         ▼
                                                                  Pimoroni Presto
```

### Pieces
1. **Home Assistant OS** on the Pi (flash with Raspberry Pi Imager).
2. **Mosquitto broker** add-on plus the MQTT integration.
3. **Presto publishes MQTT Discovery configs** at boot, so entities appear automatically:
   - `light` (JSON schema): on/off, brightness = backlight, `hs` color
   - `select`: Display mode = Auto / Bright / Dim
   - `button`: Sync time
   - Topics like `presto-clock/light/set`, `presto-clock/display_mode/set`, `presto-clock/sync/press`, plus `.../state`
   - No TLS client certs needed on the LAN (use a broker username/password)
4. **Expose to Alexa**, choosing one:
   - **Home Assistant Cloud (Nabu Casa):** paid subscription; easiest; pick which entities Alexa sees
   - **Self-hosted Alexa Smart Home skill:** free, but HA must be reachable from the internet over HTTPS, and it uses the same Lambda/LWA setup as Option 1
   - **Emulated Hue:** local only, but on/off and brightness only (no color or modes); support varies on newer Echos
5. **Voice:** the light gets color, brightness and on/off. A Home Assistant **script** for "Sync time" is exposed to Alexa as a scene ("Alexa, turn on clock sync"). The display mode can be exposed as a mode setting or wrapped in scripts.

### Trade-offs

| | AWS skill (Option 1) | Home Assistant (Option 2) |
|---|---|---|
| Cost | Cents per year | Free (Pi you own) plus optional Nabu Casa subscription |
| Works if internet is down | No | Local automations yes, Alexa voice no |
| Learning value | Lambda, IoT Core, Alexa APIs, X.509/MQTT | Home automation platform, MQTT discovery |
| Effort | Medium–high | Low–medium |
| Other devices | Each needs its own integration | Huge library of integrations (e.g. the outdoor XIAO light) |

---

## Open questions
- Keep the four preset colors for edge swipes, or allow any hue from Alexa? (Plan: any hue from Alexa; swipes still step through the presets.)
- Should "Bright"/"Dim" overrides expire at the next scheduled change, or stay until set back to Auto?
- ~~Does Presto MicroPython TLS handle the AWS cert chain within memory alongside the display buffers?~~ Yes: the connection test ran with 8 MB free and a 1 s handshake. Still to check: memory with the clock face, moon picture and MQTT all running together.
