# Climate Controller

Custom [Home Assistant](https://www.home-assistant.io/) integration (domain `climate_controller`) that drives heat pump splits (multi-split outdoor units) room by room, in a home that also has a gas boiler with radiators. The boiler is never commanded: it runs on its own thermostat.

For each room it decides whether the splits heat, based on the day/night schedule, absences (set by your own automation), outdoor temperature and room needs, with adaptive preheating, multi-split mode locking and safety rules (open windows, frost protection, manual overrides, unavailable sensors). Below the heat pump / boiler balance point, the splits of rooms that also have radiators step aside and leave the heating to the boiler; rooms with splits only keep their splits.

The functional and technical specification (in French) is in [docs/spec.md](docs/spec.md).

## Status

v0.2.0: the boiler is no longer controlled (decided 2026-12-19). Target: Home Assistant 2026.12 (tests run against the latest `pytest-homeassistant-custom-component`).

## Installation

1. Copy `custom_components/climate_controller` into your Home Assistant `config/custom_components/` folder (or add this repository to HACS as a custom integration repository).
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Climate Controller**.

## Configuration

Everything is configured in the UI, in this order:

1. **Integration**: outdoor temperature sensor, fallback weather entity, thresholds (balance point 2 °C, summer 21 °C, frost 12 °C).
2. **Compressor groups** (`+ Add compressor group` on the integration page): one per outdoor unit.
3. **Splits**: name, group, and the split's three entities: `switch` (on/off), `climate` (mode and setpoint, never used to turn off), `fan` (fan preset, optional).
4. **Rooms**: temperature sensor, splits, also heated by radiators or not, window sensors, schedule, optional **quiet hours** (for example 22:00 → 07:00 in a bedroom: the room's splits never run, not even for preheating; radiators, if any, keep heating on the boiler's thermostat; frost protection and a split started by hand are the only exceptions), optional per-room overrides.
5. **Options** (Configure):
   - *Entities and thresholds*.
   - *Presets*, one `name: temperature` per line. Shipped: `comfort: 20`, `night: 16`, `eco: 16`, `frost: 12`.
   - *Schedules*, one line per group of days, for example a bathroom:

     ```
     all 06:00 bath, 08:30 bath_base, 18:00 bath, 20:30 bath_base
     ```

     or a living room `mon-fri 06:30 comfort, 22:00 night` / `sat-sun 08:00 comfort, 23:00 night`. Days: `mon`…`sun` (or `lun`…`dim`), ranges, `all`, `weekdays`, `weekend`.
   - *Advanced*: every parameter of the spec (min cycles, window delays, override and DND durations, fault delays, preheat margin…).

Brand images (icon and logo, light and dark) ship in `custom_components/climate_controller/brand/` and are used by Home Assistant 2026.3 and later.

## Entities and actions

Per room: `climate` virtual thermostat (`auto` follows the schedule, `heat` keeps a manual target, `off`), active source, decision reason, effective target, next preheat, learned split heat rate, window, split fault, do-not-disturb switch and duration, cancel-override button.
Per compressor group: locked mode and running splits. Global: pause switch, absence switch, outdoor temperature (with origin), heat strategy, presence, fan preset select, return time.

Actions: `climate_controller.set_absence` (optional `return_time` or `duration`), `end_absence`, `set_return_time` (kept from 0.2, same as `set_absence` with a time), `set_dnd`, `clear_dnd`, `clear_override`, `reset_learning`.

Every decision is written to the logbook, in English or French, with its reason. The integration sends no notification.

## Absence

The integration does not read the alarm: arming it leaves the schedule running as if someone were home. An absence starts only when you say so, with `set_absence`, the absence switch or the return time entity, and ends by itself at the return time (or with `end_absence` / the switch). Less than 8 h away: reduced target (16 °C); 8 h or more: reduced target, then the splits preheat for the return time. Without a return time, the absence turns long after 8 h and lasts until you end it.

[`examples/absence/climate_absence.yaml`](examples/absence/climate_absence.yaml) is a package that does the rest with your alarm and the boiler's thermostat:

1. Alarm armed away: push notification "Return time", which opens the `absence` view of the example dashboard (date and time of return, **Validate**, **Cancel absence**).
2. Validate: `set_absence` with that time, and the boiler's Netatmo thermostat goes to `away` with an end time (`netatmo.set_preset_mode_with_end_datetime`), so Netatmo itself puts it back on its schedule, even if Home Assistant is down. Use the entity of the Netatmo integration: the HomeKit one only offers `off` / `heat`.
3. That end time is two hours before the return (configurable), so the boiler thermostat is back on its schedule so the house is warm on time; the integration ends its absence at the return time.
4. Alarm disarmed early, or **Cancel absence**: everything back to the schedule now.

Replace the ids marked `REPLACE` (alarm, phone, boiler thermostat, dashboard path). The alarm and return time entity options of 0.2 are no longer used.

## Split control details

- Switching on: the switch first, then, once it confirms `on` (30 s at most), mode, setpoint and fan preset.
- The setpoint is rounded up to the step the unit accepts (its `target_temp_step`, or the step set on the split, for example 1 °C for units driven through Matter) and kept within its min/max.
- A call that gets no answer within 15 s is abandoned and logged; splits are driven in parallel.
- Fault: running splits whose room does not gain 0.2 °C in 30 min are faulty (both values configurable); a room with radiators is then left to the boiler.
- Compressor sharing: when a group's compressor already runs, another room of the group within 0.1 °C of its target starts now.
- Preheating uses the hourly forecast of the weather entity when available.

## Example dashboard

[`examples/dashboard.yaml`](examples/dashboard.yaml) is a ready-to-paste dashboard (standard cards only): global status (outdoor temperature, strategy, presence, absence, return time, pause, fan preset, logbook), an `absence` view for the return time and, per room, the thermostat, active source, effective target, decision, next preheat, the split's switch and climate entities, window, do-not-disturb and cancel-override.

1. **Settings → Dashboards → Add dashboard → New dashboard from scratch**.
2. Open it, **⋮ → Edit dashboard → ⋮ → Raw configuration editor**, paste the file, save.
3. Replace `salon` / `chambre` with your room names and `switch.split_*` / `climate.split_*` with your split entities (the ids in the file assume Home Assistant in French). Duplicate a room section for each extra room.

## Boiler

The integration sends nothing to the boiler and does not read it: the boiler runs on its own room thermostat. In a room with radiators, the `boiler` source means "splits off, heating left to the boiler's thermostat". Frost protection still uses the splits, whatever the outdoor temperature. Upgrading from 0.1 removes the old `boiler_fault` and `heat_rate_boiler` entities; the boiler entity and reference room saved in 0.1 are ignored.

## Choices made where the spec left room

- Splits are their own subentry type (with a group selector) rather than a list inside the group form, so each split can be edited on its own.
- An open window stops the room's splits even during DND or an override (the window rule has a higher priority).
- Room sensor unavailable in summer mode: no heating (instead of heating at 16 °C).
- A heating split stopped because someone started cooling on the same outdoor unit is stopped at once, without waiting for its minimum cycle.
- Open questions of the spec use its proposals: a manual target lasts until the next schedule transition.

## Development

```bash
python -m venv venv && . venv/bin/activate
pip install -r requirements_test.txt
pytest                       # engine scenarios + HA integration tests
ruff check . && mypy custom_components
python scripts/gen_translations.py   # regenerate strings.json / translations
```

The decision engine (`custom_components/climate_controller/engine/`) is pure Python with no Home Assistant import: `decide(config, snapshot, state) -> Decision`. Scenario tests in `tests/engine/` drive it with a simulated clock.
