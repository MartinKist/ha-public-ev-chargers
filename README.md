# Public EV Chargers for Home Assistant

Live availability of **public EV charging stations in Germany** as Home Assistant
entities, independent of the operator. Pick any charging location on a map, by
address or by its ID, and get a device with:

- the number of **available charge points**,
- a binary sensor **available** (at least one charge point is free),
- one **state sensor per charge point** (`available`, `charging`, `blocked`,
  `reserved`, `out_of_order`, `unknown`),
- diagnostics: **status last updated** and **realtime data outdated**.

Notifications are left to your own automations; a ready-made
[blueprint](#blueprint-notify-me-once-when-a-charger-becomes-available) covers the
common case "tell me once when charger X is free".

Data comes from the [MobiData BW Open ChargePoint DataBase (OCPDB)](https://api.mobidata-bw.de/ocpdb/documentation/public.html),
which aggregates the German AFIR realtime feeds (e-clearing.net, EnBW, Tesla,
Wirelane, ecoMovement, chargecloud, …) and the Bundesnetzagentur register.
No account and no API key are needed.

## Installation

### HACS (custom repository)

1. HACS → ⋮ → **Custom repositories** → add
   `https://github.com/MartinKist/ha-public-ev-chargers`, type **Integration**.
2. Install **Public EV Chargers** and restart Home Assistant.

### Manual

Copy `custom_components/public_ev_chargers` into the `custom_components` folder
of your Home Assistant configuration and restart.

Requires Home Assistant 2025.8 or newer.

## Setup

1. **Settings → Devices & services → Add integration → Public EV Chargers.**
   Set the update interval (default 120 s) and the stale threshold (default 72 h,
   see [Unknown and outdated data](#unknown-and-outdated-data)). There is only one
   entry; all charging locations live inside it.
2. On the integration's page click **Add charging location** and choose:
   - **Search on the map**: pick a point and a radius (default: your home, 500 m).
   - **Search by address or operator**: street, postal code, city and/or operator;
     parts of names work (`Gronsdorfer`, `SWM`).
   - **Enter the OCPDB location ID**, e.g. `361596`.

   Search results show the operator, number of charge points, maximum power,
   distance and whether the location delivers live data. Locations without live
   status (only static register data) are hidden unless you tick
   *Include locations without live status*.
3. Repeat for more locations. To remove one, delete its entry under the
   integration; its device and entities are removed with it.

Update interval and stale threshold can be changed later under **Configure**.

## Entities

Per charging location (one device, named after the address):

| Entity | Type | State |
| --- | --- | --- |
| Available | binary sensor | `on` = at least one charge point available, `off` = none available, `unknown` = no charge point has a trustworthy state |
| Available charge points | sensor | number, `unknown` if no charge point has a trustworthy state |
| Charge point *EVSE-ID* | enum sensor, one per charge point | `available`, `charging`, `blocked`, `reserved`, `out_of_order`, `unknown` |
| Status last updated | timestamp sensor (diagnostic) | latest status change of any charge point |
| Realtime data outdated | binary sensor, problem (diagnostic) | `on` if any charge point lacks fresh realtime data |

Attributes of *Available* and *Available charge points*: `location_id`, `address`,
`latitude`, `longitude`, `operator`, `source`, `total_charge_points`,
`available_charge_points`, one `<state>_count` per state, `max_power_kw`,
`connector_standards`, `status_last_updated`, `realtime_data_outdated`,
`outdated_charge_points`, `source_realtime_outdated`, `navigation_url`
(Google Maps directions).

Attributes of a charge point sensor: `evse_id`, `uid`, `raw_status` (as delivered
by the source), `status_last_updated`, `realtime_data_outdated`, `max_power_kw`,
`connectors` (standard, format, power type, max power).

Raw OCPDB statuses map as follows:

| OCPDB status | State |
| --- | --- |
| `AVAILABLE` | `available` |
| `CHARGING` | `charging` |
| `BLOCKED` | `blocked` |
| `RESERVED` | `reserved` |
| `OUTOFORDER`, `INOPERATIVE` | `out_of_order` |
| `UNKNOWN`, `STATIC`, `PLANNED`, anything new | `unknown` |
| `REMOVED` | charge point is hidden (no entity; an existing entity is removed) |

Charge points that show up later get an entity automatically.

## Unknown and outdated data

The integration never reports a charge point as available unless the data is
trustworthy. A charge point is `unknown` when

- the source reports `UNKNOWN`, or only has static data (`STATIC`, e.g. the
  Bundesnetzagentur register),
- its status carries no timestamp,
- its status has not changed for longer than the **stale threshold**
  (option, default 72 h, `0` disables this check), or
- the realtime feed of its source is not healthy (the OCPDB source list reports
  it as not `ACTIVE`, or it has not delivered updates within the stale threshold).

`unknown` charge points are not counted. If no charge point of a location has a
trustworthy state, *Available charge points* and *Available* are `unknown`, never
`0` / `off`.

Why 72 h: OCPDB's `status_last_updated` is the time of the last status *change*.
A quiet charger can legitimately stay `AVAILABLE` for a day or a weekend, while a
charger that has reported `AVAILABLE` for weeks usually has a dead feed. Lower the
threshold if you prefer to be stricter.

If the API cannot be reached, all entities become **unavailable** (not `0`). If
only one location fails (e.g. it was deleted from the OCPDB), only its entities
become unavailable.

## Blueprint: notify me once when a charger becomes available

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FMartinKist%2Fha-public-ev-chargers%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fpublic_ev_chargers%2Fnotify_when_available.yaml)

HACS does not install blueprints; import it with the button above or from
`blueprints/automation/public_ev_chargers/notify_when_available.yaml`.

1. Create a toggle helper (**Settings → Devices & services → Helpers → Toggle**),
   e.g. `input_boolean.charger_alarm`.
2. Create an automation from the blueprint: choose the location's *Available*
   binary sensor, the helper, a timeout (default 4 h) and the notification action.
3. Turn the helper on when you are looking for a charger.

As soon as the location is available (or immediately, if it already is when you
arm it), the notification runs once and the helper is turned off. After the
timeout the helper is turned off without notification. `unknown` never triggers.

Templates in the notification can use `charger_name`, `free_count`, `address` and
`navigation_url`, for example with the companion app:

```yaml
action: notify.mobile_app_my_phone
data:
  title: Charger available
  message: "{{ charger_name }}: {{ free_count }} charge point(s) available."
  data:
    url: "{{ navigation_url }}"
    clickAction: "{{ navigation_url }}"
    push:
      interruption-level: time-sensitive
```

The timeout uses a `for:` trigger, which Home Assistant does not keep across a
restart; after a restart the helper stays on until the next notification or until
you turn it off.

## Own automations

Trigger on the binary sensor; `to: "on"` ignores `unknown` and `unavailable`:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.gronsdorfer_strasse_2_munchen_available
    to: "on"
```

Or on the count, e.g. "at least two free":

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.gronsdorfer_strasse_2_munchen_available_charge_points
    above: 1
```

## Limitations

- **Germany-focused.** The OCPDB also contains some Swiss data, but coverage
  outside Germany is not a goal.
- **Data quality depends on the operator.** Some locations deliver no realtime
  status at all, some report `UNKNOWN` permanently, and the same physical station
  often exists twice: once from the Bundesnetzagentur register (static, different
  ID) and once from a realtime feed. Add the one with live data.
- **IDs can change.** If a source is re-imported into the OCPDB, its location IDs
  may change; the old location then becomes unavailable and has to be added again.
- **One request per location** per update cycle (the API has no multi-ID query),
  plus the source list every 15 minutes. Keep the interval reasonable.

## Development

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt ruff
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

Tests use recorded API answers in `tests/fixtures/`. CI runs hassfest, the HACS
validation, ruff and pytest.

## Data license and attribution

Charging data: MobiData BW Open ChargePoint DataBase and its sources (e.g. e-clearing.net, Bundesnetzagentur),
licensed under the [Datenlizenz Deutschland – Namensnennung – Version 2.0](https://www.govdata.de/dl-de/by-2-0)
unless stated otherwise per source (see the OCPDB `sources` endpoint). The
attribution is included in every entity.

This project is not affiliated with MobiData BW or any charging operator.

Code: [MIT License](LICENSE).
