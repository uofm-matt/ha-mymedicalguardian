# MyMedicalGuardian Tracker for Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Release](https://img.shields.io/github/v/release/uofm-matt/ha-mymedicalguardian?include_prereleases&sort=semver)](https://github.com/uofm-matt/ha-mymedicalguardian/releases)
[![Validate](https://github.com/uofm-matt/ha-mymedicalguardian/actions/workflows/validate.yaml/badge.svg)](https://github.com/uofm-matt/ha-mymedicalguardian/actions/workflows/validate.yaml)
[![License](https://img.shields.io/github/license/uofm-matt/ha-mymedicalguardian)](LICENSE)

A Home Assistant integration that turns the [Medical Guardian caregiver portal](https://app.medicalguardian.com/) into HA entities — location, battery, signal, daily steps, on-cradle state, and event-bus alerts on Fall / SOS — for caregivers monitoring a loved one with a [Medical Guardian](https://www.medicalguardian.com/) wearable.

> **Unofficial.** Not affiliated with or endorsed by Medical Guardian. There is no public MG API; this integration signs in with your caregiver-portal credentials and reads the same private JSON API the portal's own web app uses. See [Troubleshooting](#troubleshooting--filing-issues) if it ever stops working.

> **Do not make this your only alert.** Medical Guardian can change its portal at any time, and did in December 2026: versions before 1.1.0 stopped working and could not report a Fall or SOS. Keep Medical Guardian's own text and email alerts switched on, and set up the [stale-data alarm](#stale-data-alarm) below.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=uofm-matt&repository=ha-mymedicalguardian&category=integration) [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=mymedicalguardian)

![Device card with all entities](images/device-card.png)

## What it does

- Shows the wearer on the HA **Map** card
- Powers a **Person** entity (use their photo as the map marker, build automations on their state)
- Fires HA bus events on `Fall`, `SOS`, `On Cradle` and `Off Cradle` for automation within one poll
- Exposes battery %, cell signal label, daily step count, online/charging state — so you can dashboard or alert on any of them

## Supported devices

The integration is agnostic to which Medical Guardian device you have — it reads whatever the caregiver portal shows.

| Device | Portal model string | Confirmed on the new portal (1.1.0) | Notes |
|---|---|---|---|
| MG Mini (Pearl VZ) | `MGMini-Pearl VZ` | Yes | Step counts populated; hourly heartbeat |
| MG Mobile 2.0 | `MGMobile2` | Not yet | Heartbeat, no step data |
| Classic Guardian | `MGClassic` | Not yet | Static unit; battery only, no GPS heartbeats |

If you have a different model and it works (or doesn't), please [open an issue](https://github.com/uofm-matt/ha-mymedicalguardian/issues) with the portal's model string from Diagnostics — happy to add it here.

## Entities

The integration creates one **device** per configured account (named whatever you picked in the config flow — e.g. "Mom") and the entities below. Each entity name auto-prefixes with the device name: `Mom Battery`, `Mom Steps today`, etc.

| Entity | Class | What |
|---|---|---|
| `device_tracker.<title>_location` | `device_tracker` | Latest GPS coords; state is the matching zone or `not_home` |
| `sensor.<title>_event` | `sensor` | What prompted the latest location fix, in the portal's words, e.g. `Heartbeat Check In` |
| `sensor.<title>_last_seen` | `sensor` (timestamp) | When the latest observation was recorded — renders as "5 min ago" |
| `sensor.<title>_battery` | `sensor` (battery, %) | Device battery percentage |
| `sensor.<title>_signal` | `sensor` (diagnostic) | Cell signal label — `"Good"`, `"Fair"`, `"Poor"`, or the literal string `"None"` |
| `sensor.<title>_steps_today` | `sensor` (total_increasing) | Step count for the day |
| `binary_sensor.<title>_online` | `binary_sensor` (connectivity) | `on` if a heartbeat arrived recently (≥90 min, and never less than the poll interval + 30 min) |
| `binary_sensor.<title>_charging` | `binary_sensor` (battery_charging) | `on` while the device sits on its charging cradle |
| `event.<title>_alert` | `event` | Fires on each new event: `Fall`, `SOS`, `On Cradle`, `Off Cradle`, or `Other` with the portal's own name in the `alert_type` attribute. Use this (not `sensor.<title>_event`'s state change) to automate on Fall/SOS |

## Privacy

This integration tracks a person's location, behaviour, and biometrics — please read this **before** you install:

- **Credentials** — your MyGuardian email + password are stored in HA's standard config-entry storage (plain JSON under `/config/.storage/`, protected by your filesystem's permissions). They are not logged and never leave HA except in the outbound sign-in request to `app.medicalguardian.com`.
- **No third parties** — the integration only talks to `app.medicalguardian.com`. No telemetry, no analytics, no cloud sync.
- **HA recorder** — every entity-state change is persisted by HA's recorder. By default that's 10 days, configurable via `recorder.purge_keep_days`. Persisted data includes the wearer's coordinates, address strings as MG geocoded them, event types, battery level, signal label, step count, and timestamps. If your HA database is exfiltrated, that history goes with it.
- **Logs** — the integration's own messages never include the account number or device id. Home Assistant's `httpx` logger prints full request URLs, which do, if you raise it to `info`.
- **HA event bus / Logbook** — the `event.<title>_alert` entity emits Fall / SOS / Cradle events. The event data carries `address`, `location.{latitude, longitude}`, and `observed_at`. These are visible to anyone with access to HA's UI (Developer Tools → Events, Logbook, automations).
- **Diagnostics download** — Settings → Devices & Services → ⋮ → Download diagnostics redacts email, password, the device name/title, address, latitude, longitude. It does **not** redact `battery_percent`, `charging`, `signal_label`, `steps_today`, `device_model`, or any `observed_at` / `observed_raw` timestamps. Those describe the wearer's behaviour over time; treat the file as sensitive even after redaction. The bug-report issue template reminds you to sanitise further before posting publicly.
- **Multi-user HA** — anyone with login access to your HA instance can see all the entity states and attributes above. There is no per-user scoping for caregiver-tracker data.

If you want tighter privacy: shorten `recorder.purge_keep_days`, restrict HA login to a single trusted user, and never paste un-paraphrased diagnostics in a public bug report.

## Installation

### Via HACS (recommended)

1. In HACS, open the **⋮** menu → **Custom repositories**
2. Add `https://github.com/uofm-matt/ha-mymedicalguardian` as type **Integration**
3. Find "MyMedicalGuardian Tracker" in the integrations list, install
4. Restart Home Assistant
5. **Settings → Devices & Services → Add Integration** → search "MyMedicalGuardian Tracker"

Changelogs live in [Releases](https://github.com/uofm-matt/ha-mymedicalguardian/releases).

<details>
<summary>Manual install (without HACS)</summary>

1. Copy `custom_components/mymedicalguardian/` into your HA `config/custom_components/`
2. Restart Home Assistant
3. **Settings → Devices & Services → Add Integration** → "MyMedicalGuardian Tracker"

</details>

## Configuration

The config flow takes:

- **Name** — display title for the device. This prefixes every entity (e.g. `Mom`, `Dad`, `Grandma`). You can rename later via the device card.
- **Email** — the full email address of your MyGuardian login. Since December 2026 the portal does not accept a username
- **Password**

After setup, click **Configure** on the integration card to adjust:

- **Scan interval (minutes)** — default 10, minimum 10, max 120

The integration signs in once, keeps the session, and signs in again when the portal ends it. Credentials are stored in HA's standard config-entry storage and never logged.

To update the password or the display name, use **⋮ → Reconfigure** on the integration card. If you set the integration up with a username, replace it with the email address there or in the sign-in prompt. To track a different account, delete the entry and add it again.

## How data is updated

The device emits a heartbeat with GPS / cell-tower location roughly once an hour. We poll the caregiver portal every 10 min by default. Events (falls, cradle on/off) reach the portal within about a minute of happening, so **expect HA to show one up to about 11 minutes later**, and longer if the wearable has poor cell signal.

This is **not real-time tracking**. If you need second-precision GPS, this is the wrong tool. The integration polls inside HA only; your credentials never leave HA.

## Use cases & example automations

Drop these in your `automations.yaml` (adjust entity IDs to match your install). Each one is intentionally small — wire `script.notify_family` or a `notify` service of your choice into the action.

### Notify on Fall / SOS

```yaml
- alias: "Mom: emergency alert"
  # Two emergencies can arrive in the same poll. The default mode (single) drops
  # the second while the first notification is still sending; queued keeps both.
  mode: queued
  trigger:
    - platform: state
      entity_id: event.mom_alert
      id: live
    # Home Assistant ignores state triggers while it starts, so an emergency found on
    # the first poll after a restart needs this one.
    - platform: homeassistant
      event: start
      id: startup
  variables:
    source: "{{ 'live' if trigger.id == 'live' else 'startup' }}"
    kind: "{{ (trigger.to_state if source == 'live' else states['event.mom_alert']).attributes.event_type | default('') }}"
    fired: "{{ (trigger.to_state if source == 'live' else states['event.mom_alert']).state | default('') }}"
    seen: "{{ (trigger.to_state if source == 'live' else states['event.mom_alert']).attributes.observed_at | default('') }}"
    place: "{{ (trigger.to_state if source == 'live' else states['event.mom_alert']).attributes.address | default('unknown', true) }}"
  condition:
    - "{{ kind in ['Fall', 'SOS'] }}"
    # The entity's state is the time it fired. Home Assistant writes that state again
    # after a restart or a portal outage; without this line the old emergency is
    # announced a second time.
    - >-
      {{ (now() - as_datetime(fired, default=now() - timedelta(days=1))).total_seconds()
      < (60 if source == 'live' else 900) }}
  action:
    - service: notify.family_group
      data:
        title: "🚨 {{ kind }} alert"
        message: >-
          Mom triggered {{ kind }} ({{ seen }}). Last known location: {{ place }}
```

If you copied this example before 1.1.1, copy it again: older ones miss an emergency found while Home Assistant is starting. The portal's events carry no location, so `address` and `location` are the last known fix, which can be an hour old; `location.observed_at` says when it was taken.

### Low-battery warning

```yaml
- alias: "Mom: low battery"
  trigger:
    - platform: numeric_state
      entity_id: sensor.mom_battery
      below: 25
      for: "00:30:00"
  condition:
    - condition: state
      entity_id: binary_sensor.mom_charging
      state: "off"
  action:
    - service: notify.me
      data:
        message: "Mom's MG device is at {{ states('sensor.mom_battery') }} %. Remind her to charge."
```

### Stale-data alarm

```yaml
- alias: "Mom: device offline"
  # Checked on a clock: a sensor that is already unavailable when Home Assistant starts
  # never changes state, so a state trigger would stay silent.
  trigger:
    - platform: time_pattern
      minutes: "/10"
  condition:
    - condition: state
      entity_id: binary_sensor.mom_online
      # off: the device went quiet. unavailable: the integration cannot read the
      # portal, so Fall / SOS alerts are off too.
      state: ["off", "unavailable", "unknown"]
      for: "02:00:00"
    # Remind twice a day until it is fixed.
    - >-
      {{ this.attributes.last_triggered is none
      or now() - this.attributes.last_triggered > timedelta(hours=12) }}
  action:
    - service: notify.me
      data:
        message: "No update from Mom's MG device in over 2 hours. Check the portal."
```

Set this one up. It is the only thing that tells you the alerts above have stopped working. A Home Assistant restart starts the two hours again.

### Zone-crossing notify

```yaml
- alias: "Mom: left home"
  trigger:
    - platform: state
      entity_id: person.mom
      from: "Mom's Apartment"
      not_to: ["unavailable", "unknown"]
  action:
    - service: notify.me
      data:
        message: "Mom left her apartment {{ now() }}. Headed to {{ states('person.mom') }}."
```

### Map / Person tips

<img src="images/map.png" alt="HA Map card with the Person marker over a configured zone" width="420" align="right"/>

1. **Add a Person entity** for the wearer (Settings → People → Add Person), upload their photo, select their `device_tracker.*_location`. The map marker becomes the photo.
2. **Add zones** for places that matter — `Mom's Apartment`, `Mom's Church`, `Doctor`. The device's GPS jitter is ~25–75 m at any fixed address; **40–80 m radii** match tightly (her apartment) and **150–300 m radii** match generously (a campus or shopping center).

<br clear="right"/>

## Known limitations

- **Only one care recipient.** If your MyGuardian login covers multiple wearers, the integration uses the portal's auto-selected default and logs a warning that the others are ignored. Full multi-recipient support is on the roadmap.
- **No on-demand refresh.** The "Ring my device" button on the portal isn't surfaced. Polling is read-only.
- **Polling only.** The portal's web app has a live push channel; this integration does not use it.
- **Private API.** When MG changes the portal, this integration may break. An activity feed that goes missing or changes shape counts as a failed poll rather than as "no alerts", and after an hour of failed polls a Repair issue is raised. If only battery, location or steps cannot be read, those entities go unknown, a warning is logged, and Fall / SOS detection carries on.
- **What has been seen for real.** `Fall`, `On Cradle` and `Off Cradle` were checked against real events. No real SOS button press has been seen: `SOS` is mapped from the names in the portal's own code. An emergency the integration cannot name still fires, as `Fall` if its portal name mentions a fall and as `SOS` otherwise. If you get one with the wrong name, please file an issue with the `alert_type` attribute.
- **`Heart Beat`, `Manual Test` and `Power On` no longer fire.** The new portal does not report them as events. They stay in the entity's list of types so existing automations remain valid.

## Troubleshooting & filing issues

1. **First check the integration log** at Settings → System → Logs (filter `mymedicalguardian`). A failed poll is logged there with its reason.
2. **Download diagnostics** from Settings → Devices & Services → MyMedicalGuardian Tracker → **⋮ → Download diagnostics**. Email, the device name, address and coordinates are redacted automatically, but battery, steps and timestamps are not; see [Privacy](#privacy) before attaching it to a public issue.
3. **Repair UI** — if the portal cannot be read for more than an hour, a repair issue appears in Settings → Repairs with the last error. This is also the canonical sign that something needs your attention.
4. **Open an issue** at [github.com/uofm-matt/ha-mymedicalguardian/issues](https://github.com/uofm-matt/ha-mymedicalguardian/issues) with the diagnostics download, your HA version, and the symptoms.

## Removal

1. **Settings → Devices & Services**, click the MyMedicalGuardian Tracker entry
2. **Delete** the integration; the device and all entities go with it
3. *(optional)* Delete the zones, Person entity, and any automations you tied to it
4. *(only if you installed manually)* `rm -r /config/custom_components/mymedicalguardian/`

Your MyGuardian credentials are wiped from HA's config-entry storage on uninstall.

## License

MIT. See [LICENSE](LICENSE).
