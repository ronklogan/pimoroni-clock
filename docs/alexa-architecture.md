# Controlling the Presto clock with Alexa

Design notes for adding voice control to the bedroom clock. Two approaches are covered:

1. **Custom Alexa skill on AWS** (primary plan — learning project)
2. **Home Assistant on a Raspberry Pi** (alternative)

Status: draft / not yet implemented.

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
   │  Smart Home svc │ ◀───────────────────── │  (us-east-1)          │
   └─────────────────┘     response            │  skill handler        │
            ▲                                   └──────────┬───────────┘
            │ Login with Amazon                            │ UpdateThingShadow / GetThingShadow
            │ (account linking)                            ▼
            │                                   ┌──────────────────────┐
            │                                   │  AWS IoT Core         │
            │                                   │  Thing: presto-clock  │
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
| **AWS Lambda** | Receives Alexa directives, updates the shadow, returns responses | Must be in **us-east-1** for North America; add the Alexa Smart Home trigger with **skill ID verification** |
| **AWS IoT Core** | Device identity, MQTT broker, Device Shadow | One Thing, one certificate, one locked-down policy |
| **Device Shadow** | Stores *desired* (from Alexa) and *reported* (from clock) state | Clock gets changes even if it was offline when the command was sent |
| **Presto** | Subscribes to shadow delta, applies changes, reports state | `umqtt.simple` + `ssl` in MicroPython |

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
- `syncRequest`: a counter. Lambda increments it, and the clock runs `set_time()` when it sees a new value, then reports `lastSync`.
- Hue is stored 0–1 to match the HSV pens in `main.py` (Alexa sends 0–360°; Lambda divides by 360).

### MQTT topics used by the clock

| Topic | Direction | Purpose |
|---|---|---|
| `$aws/things/presto-clock/shadow/get` | clock → AWS | Ask for full state on boot |
| `$aws/things/presto-clock/shadow/get/accepted` | AWS → clock | Full shadow reply |
| `$aws/things/presto-clock/shadow/update/delta` | AWS → clock | Only the fields where desired ≠ reported |
| `$aws/things/presto-clock/shadow/update` | clock → AWS | Publish `reported` state |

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

```
handler(event):
    ns, name = event.directive.header.namespace, .name
    if ns == "Alexa.Discovery":            return discovery_response()
    if ns == "Alexa.Authorization":        return accept_grant_response()   # needed for proactive reporting later
    if name == "ReportState":              return state_report(get_shadow().reported)
    if ns == "Alexa.PowerController":      update_desired(power=ON/OFF)
    if ns == "Alexa.ColorController":      update_desired(color={hue: h/360, saturation: s})
    if ns == "Alexa.BrightnessController": update_desired(backlight=pct/100)
    if ns == "Alexa.ModeController":       update_desired(displayMode=AUTO/BRIGHT/DIM)
    if ns == "Alexa.SceneController":      update_desired(syncRequest=current+1)
    return response_with_new_properties()
```

Python 3 with `boto3` (`iot-data` client: `update_thing_shadow`, `get_thing_shadow`). The Lambda IAM role only needs `iot:UpdateThingShadow` and `iot:GetThingShadow` on the one Thing ARN, plus CloudWatch Logs.

### Clock-side changes (MicroPython)

1. **Certificates on flash:** `certs/device.crt`, `certs/device.key`, `certs/AmazonRootCA1.pem` (add `certs/` to `.gitignore`). If the firmware's `ssl` won't load PEM, convert to DER.
2. **Connect:** `ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)` → `load_cert_chain(cert, key)` → `load_verify_locations(ca)`; `umqtt.simple.MQTTClient(client_id="presto-clock", server="<endpoint>-ats.iot.us-east-1.amazonaws.com", port=8883, keepalive=60, ssl=ctx)`.
3. **On boot:** subscribe to `update/delta` and `get/accepted`, publish to `get`, apply the state.
4. **Main loop:** call `client.check_msg()` (non-blocking) each pass; reconnect with backoff if it raises.
5. **Apply changes:**
   - `color` → regenerate pens from any hue instead of the fixed `COLORS` tuple (screen tap still cycles presets)
   - `displayMode` → `AUTO` uses `is_dim_hour()`, otherwise force `dimmed`
   - `power` / `backlight` → `presto.set_backlight()`
   - `syncRequest` changed → `set_time(False)`
6. **Report** the new state to `shadow/update` after applying, and after a screen tap changes the color.
7. **Settings:** endpoint and thing name go in `secrets.py` next to the Wi-Fi details.

### Security checklist
- [ ] IoT policy limited to `iot:Connect` for client ID `presto-clock` and publish/subscribe/receive on that Thing's shadow topics only
- [ ] Private key never committed (`certs/` in `.gitignore`)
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
| 1 | Create IoT Thing, certificate, policy; connect the Presto; drive it from the **IoT console MQTT test client** | Publishing a shadow change turns the clock blue |
| 2 | Lambda handling Discovery, Power, Color, Mode, Brightness, Scene, ReportState; test with sample directives in the Lambda console | Test events return valid responses and change the shadow |
| 3 | Alexa Smart Home skill + LWA account linking; enable in the Alexa app; discover devices | "Alexa, set the bedroom clock to blue" works |
| 4 (optional) | Proactive state reporting: IoT Rule on `reported` changes → Lambda → Alexa Event Gateway (`ChangeReport`) | Alexa app tile updates when the screen is tapped |
| 5 (optional) | Custom skill "bedroom clock" for free-form commands; infrastructure as code (AWS SAM or CDK) | |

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
- Keep the four preset colors for screen taps, or allow any hue from Alexa? (Plan: any hue from Alexa, tap cycles presets.)
- Should "Bright"/"Dim" overrides expire at the next scheduled change, or stay until set back to Auto?
- Does Presto MicroPython TLS handle the AWS cert chain within memory alongside the display buffers? Phase 1 will tell.
