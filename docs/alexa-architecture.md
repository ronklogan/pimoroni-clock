# Controlling the Presto clock with Alexa

Design notes for adding voice control to the bedroom clock. Two approaches are covered:

1. **Custom Alexa skill on AWS** (primary plan — learning project)
2. **Home Assistant on a Raspberry Pi** (alternative)

Status: Option 1 is built and working. The clock follows its Device Shadow (`alexa.py`, `mqtt.py`). The AWS side (IoT thing, Lambda, skill) is a CDK stack in the author's infrastructure repo, which isn't public; *Setting up the skill* lists what to build in your own accounts. Updated 2026-12-04.

Below, `<thing>` is the IoT thing's name, `IOT_THING` in `config.py`.

---

## Goals

| Command | Example phrase | Clock behavior |
|---|---|---|
| Change color | "Alexa, set the bedroom clock to blue" | Change the digit/LED hue |
| Dim / bright | "Alexa, set the bedroom clock display to dim" | Override the scheduled dimming (Auto / Bright / Dim) |
| Time refresh | "Alexa, turn on clock sync" *or* "Alexa, ask bedroom clock to sync the time" | Run an NTP sync now |
| Screen on/off (bonus) | "Alexa, turn off the bedroom clock" | Backlight off/on |
| Backlight level (bonus) | "Alexa, set the bedroom clock to 30%" | Set backlight brightness |
| 24-hour time | "Alexa, turn on twenty four hour time on the bedroom clock" | Show 21:36 rather than 9:36 |
| Southern moon | "Alexa, turn on southern hemisphere on the bedroom clock" | Turn the moon the other way up |
| Dimming hours | "Alexa, set dim start to 10 PM on the bedroom clock" (or dim stop) | Change when Auto dims |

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
| **AWS Lambda** | Receives Alexa directives, updates the shadow, returns responses | Must be in **us-east-1** for North America; add the Alexa Smart Home trigger with **skill ID verification**. TypeScript |
| **AWS IoT Core** (us-east-1) | Device identity, MQTT broker, Device Shadow | One Thing, one certificate, one locked-down policy, all named `<thing>` |
| **Device Shadow** | Stores *desired* (from Alexa) and *reported* (from clock) state | Clock gets changes even if it was offline when the command was sent |
| **Presto** | Subscribes to shadow delta, applies changes, reports state | An `alexa` asyncio task beside the clock's others (`alexa.py`), with its own asyncio MQTT client (`mqtt.py`) over `ssl` |
| **CDK** | Infrastructure as code for all of the AWS side | One stack in us-east-1 |

### Shadow document

```json
{
  "state": {
    "desired": { "color": { "hue": 0.66, "saturation": 1.0 } },
    "reported": {
      "power": "ON",
      "color": { "hue": 0.125, "saturation": 1.0 },
      "displayMode": "AUTO",
      "backlight": 0.2,
      "hour24": false,
      "moonSouth": false,
      "dimStart": 21,
      "dimStop": 5,
      "syncRequest": 1796433870,
      "lastSync": 1796433888,
      "seen": 1796433865
    }
  }
}
```

- `power`: `OFF` sets the backlight to 0. A touch turns the screen back on (and does nothing else), and the clock reports `ON`.
- `displayMode`: `AUTO` dims from `dimStart` until `dimStop`; `BRIGHT` and `DIM` override it until set back to `AUTO`.
- `backlight`: 0–1 (Alexa's brightness percentage / 100); the clock keeps it at 0.02 or more.
- `hour24`, `moonSouth`: true or false. `dimStart`, `dimStop`: hours, 0–23; the same hour for both means it never dims. Their starting values are in `config.py`. The clock saves each one with the `config.py` value at the time, so a later edit to `config.py` wins.
- `color`: hue and saturation 0–1, to match the HSV pens in `main.py` (Alexa sends hue in degrees). Edge swipes still step through the four presets and report the new color.
- `syncRequest`: a new value (the Lambda uses the current Unix time) makes the clock sync with NTP now; it reports `lastSync` after every good sync.
- `seen`: refreshed every 5 minutes. The Lambda treats the clock as offline once it's 15 minutes old.
- `update`, `version`, `updateStatus`, `updateError`: over-the-air updates, set by `tools/publish_update.py` rather than the Lambda (README, *Updating over Wi-Fi*). No IoT policy change is needed: they travel on the same shadow topics.
- **Desired holds only changes on their way.** Whenever the clock applies or reports a field, it also sets that field's desired value to null. A desired value equal to the reported one makes no delta and stays, harmlessly.
- **Deltas hold only what changed:** a new hue arrives as `{"color": {"hue": 0.66}}`, so the clock merges it with its current color.
- The clock saves power, color, display mode, backlight and the four settings above in `settings.json`, so they survive a restart. After a restart the screen is on for the setup screens, then a saved "off" applies.
- The first `get` on a new thing answers 404; the clock's first report creates the shadow.

### MQTT topics used by the clock

| Topic | Direction | Purpose |
|---|---|---|
| `$aws/things/<thing>/shadow/get` | clock → AWS | Ask for full state on boot |
| `$aws/things/<thing>/shadow/get/accepted` | AWS → clock | Full shadow reply |
| `$aws/things/<thing>/shadow/update/delta` | AWS → clock | Only the fields where desired ≠ reported |
| `$aws/things/<thing>/shadow/update` | clock → AWS | Publish `reported` state |

### Alexa discovery: endpoints and capabilities

Two endpoints:

**`presto-bedroom-clock`** (display category `LIGHT`, friendly name "Bedroom Clock")
- `Alexa.PowerController`: `powerState`
- `Alexa.BrightnessController`: `brightness` (backlight)
- `Alexa.ColorController`: `color`
- `Alexa.ModeController`, instance `Clock.DisplayMode`, friendly name "Display", values `Auto`, `Bright`, `Dim`
- `Alexa.ToggleController`, instances `Clock.Hour24` ("Twenty four hour time") and `Clock.MoonSouth` ("Southern hemisphere"): `toggleState`
- `Alexa.RangeController`, instances `Clock.DimStart` ("Dim start") and `Clock.DimStop` ("Dim stop"): `rangeValue`, 0–23, with a preset named for each hour ("9 PM")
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

### The Lambda

TypeScript (in the author's infrastructure repo), with vitest tests beside it, bundled by esbuild (nodejs26.x, arm64). It uses `@aws-sdk/client-iot-data-plane`, which the Lambda runtime provides.

| Directive | What it does |
|---|---|
| `Alexa.Discovery` / `Discover` | The two endpoints above |
| `Alexa.Authorization` / `AcceptGrant` | Accepts (needed to enable the skill) |
| `Alexa` / `ReportState` | The clock's reported state |
| `Alexa.PowerController` | `desired.power` = `ON` / `OFF` |
| `Alexa.BrightnessController` (set, adjust) | `desired.backlight` = percent / 100, and `power` = `ON` |
| `Alexa.ColorController` / `SetColor` | `desired.color` = hue / 360, saturation |
| `Alexa.ModeController` / `SetMode` (`Clock.DisplayMode`) | `desired.displayMode` |
| `Alexa.ToggleController` (on, off) | `desired.hour24` or `desired.moonSouth` = true / false |
| `Alexa.RangeController` (set, adjust) | `desired.dimStart` or `desired.dimStop`; adjusting wraps around midnight |
| `Alexa.SceneController` / `Activate` (Clock Sync) | `desired.syncRequest` = now |

- It answers straight away with the new values; the clock applies them within a couple of seconds.
- If the clock's `seen` is more than 15 minutes old (or it has never connected), it answers `ENDPOINT_UNREACHABLE`, so Alexa says the clock isn't responding, and writes nothing. A command never turns up hours later.
- The account-linking token isn't checked: the skill stays in development, private to your developer account, and only that skill may invoke the function.
- Its role allows only `iot:GetThingShadow` and `iot:UpdateThingShadow` on the one thing, plus its own log group.

### AWS resources (one CDK stack, us-east-1)

- **IoT Thing** `<thing>`, **policy** `<thing>`, and the **certificate** and its two attachments. The certificate is signed from a certificate request made by `tools/iot_certs.sh csr`, so its private key only ever exists on the computer and the Presto.
- **Lambda** `alexa-smart-home`, its role and log group (30 days).
- **The skill** (`Alexa::ASK::Skill`), pointing at the Lambda; the permission that lets only it invoke the Lambda; and its **account linking**, set by a custom resource through the Alexa skill management API.
- The IoT data endpoint is per account and region: `aws iot describe-endpoint --endpoint-type iot:Data-ATS --region us-east-1`. The Lambda needs it; `tools/iot_certs.sh fetch` saves it for the clock.
- Not in CloudFormation: the Login with Amazon security profile (developer console), a one-time Login with Amazon sign-in that CloudFormation manages the skill with (kept in Secrets Manager), and enabling the skill in the Alexa app.

Tested on 2026-12-04 by changing each desired field from the Mac with the AWS CLI. Color (including a hue-only delta), display mode, backlight, power off and on, sync, and an unknown field (cleared) each took about 1.7 s, most of it the CLI starting up.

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

Setting up the files:

```
tools/iot_certs.sh csr      # new P-256 key in certs/, and a certificate request; have AWS IoT sign it
tools/iot_certs.sh fetch    # signed certificate, Amazon Root CA 1 (from the macOS keychain) and endpoint into certs/
```

The script's header lists its settings (where the request goes, the certificate ID, the region).

The policy allows only:

| Action | Resource |
|---|---|
| `iot:Connect` | `client/<thing>` |
| `iot:Publish`, `iot:Receive` | `topic/$aws/things/<thing>/shadow/*` |
| `iot:Subscribe` | `topicfilter/$aws/things/<thing>/shadow/*` |

### Security checklist
- [x] IoT policy limited to `iot:Connect` for client ID `<thing>` and publish/subscribe/receive on that Thing's shadow topics only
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
| 1 ✅ | IoT thing, certificate, policy (CDK); connect the Presto; change the shadow from the Mac | `tools/run_iot_test.py` passes |
| 1b ✅ | `alexa.py` and `mqtt.py`: apply color, display mode, power, backlight and sync; report state | Every field round-trips from the AWS CLI |
| 2 ✅ | Lambda for Discovery, Power, Brightness, Color, Mode, Scene, ReportState | 12 vitest tests pass |
| 3 ✅ | The skill and its account linking (CDK), then the one-time console steps (below) | "Alexa, set the bedroom clock to blue" works |
| 4 (optional) | Proactive state reporting: IoT Rule on `reported` changes → Lambda → Alexa Event Gateway (`ChangeReport`) | The Alexa app's tile updates after a swipe |
| 5 (optional) | Custom skill "bedroom clock" for free-form commands | |

### Setting up the skill

The author builds all of this with one CDK stack, plus a runbook for the steps no API covers. Both are in a private repo, so here is what to build in your own AWS and Amazon developer accounts, in this order. Use the same Amazon account as your Echo, and us-east-1 (North America).

1. **The clock's identity in AWS IoT Core.** Pick a thing name and put it in `IOT_THING` in `config.py`. Create the thing, and a policy that allows only what's in the table under *Connection test*. Run `tools/iot_certs.sh csr`, sign the request with `aws iot create-certificate-from-csr --set-as-active`, attach the policy and the thing to the certificate, then run `CERT_ID=<id> tools/iot_certs.sh fetch` and `python3 tools/run_iot_test.py` (copy `alexa.py`, `mqtt.py`, `config.py` and `certs/` to the clock too).
2. **The Lambda** (us-east-1): a Smart Home handler that does what *The Lambda* above describes. Its role may only get and update the thing's shadow. It needs the IoT data endpoint.
3. **A Login with Amazon security profile** ([console](https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html)). Note its client ID and secret.
4. **The skill**: type Smart Home, left in development. Either create it in the [Alexa developer console](https://developer.amazon.com/alexa/console/ask), or with CloudFormation's `Alexa::ASK::Skill`, which acts as your developer account through a Login with Amazon refresh token (scopes `alexa::ask:skills:readwrite alexa::ask:models:readwrite`).
5. **Let the skill invoke the Lambda**, before giving the skill its endpoint: a Lambda permission for principal `alexa-connectedhome.amazon.com` with the skill's ID as the event source token. Alexa refuses an endpoint it can't invoke, so with CloudFormation, create the skill without an endpoint first, then add the permission and the endpoint once its ID is known.
6. **Point the skill at the Lambda** (its ARN as the Smart Home default endpoint).
7. **Account linking**, which a Smart Home skill must have: auth code grant, authorization URI `https://www.amazon.com/ap/oa`, access token URI `https://api.amazon.com/auth/o2/token`, the security profile's client ID and secret, HTTP Basic, scope `profile:user_id`. The skill management API sets it with a PUT to `/v1/skills/{skillId}/stages/development/accountLinkingClient`. Then add the skill's Alexa redirect URLs (`https://pitangui.amazon.com/api/skill/link/<vendor ID>`, and the same on `layla.amazon.com` and `alexa.amazon.co.jp`) to the security profile's Allowed Return URLs.
8. **In the Alexa app**: *More* → *Skills & Games* → *Your Skills* → *Dev* → your skill → *Enable to Use*, sign in, then discover devices. "Bedroom Clock" (a light) and "Clock Sync" (a scene) appear.

Nothing is published: a skill in development works on its developer's own Echo devices. Once it's enabled:

- "Alexa, set the bedroom clock to blue"
- "Alexa, turn off the bedroom clock" (touch the screen to turn it back on)
- "Alexa, set the bedroom clock to 50 percent"
- "Alexa, set the bedroom clock display to dim" / "…to auto"
- "Alexa, turn on twenty four hour time on the bedroom clock"
- "Alexa, turn on southern hemisphere on the bedroom clock"
- "Alexa, set dim start to 10 PM on the bedroom clock" / "…dim stop to 6 AM…"
- "Alexa, turn on clock sync"

If something doesn't work, the Lambda logs every directive to `/aws/lambda/alexa-smart-home` in us-east-1, and the clock prints `alexa:` lines over USB.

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
- ~~Keep the four preset colors for edge swipes, or allow any hue from Alexa?~~ Any hue from Alexa; swipes still step through the presets.
- Should "Bright"/"Dim" overrides expire at the next scheduled change? For now they stay until set back to Auto.
- ~~Does Presto MicroPython TLS handle the AWS cert chain within memory alongside the display buffers?~~ Yes: the connection test ran with 8 MB free and a 1 s handshake. Still to check: memory with the clock face, moon picture and MQTT all running together.
