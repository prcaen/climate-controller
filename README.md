# Climate Controller

Custom [Home Assistant](https://www.home-assistant.io/) integration (domain `climate_controller`) that drives a multi-room heating and cooling setup combining heat pump splits (multi-split outdoor units) and a gas boiler.

For each room it picks the right heat source based on the day/night schedule, absences (alarm), outdoor temperature and room needs, with adaptive preheating, multi-split mode locking, boiler anti-short-cycling and safety rules (open windows, frost protection, manual overrides, unavailable sensors).

The functional and technical specification (in French) is in [docs/spec.md](docs/spec.md).

## Status

v0.1.0, first implementation of the spec. Target: Home Assistant 2026.12 (tests run against the latest `pytest-homeassistant-custom-component`).

## Installation

1. Copy `custom_components/climate_controller` into your Home Assistant `config/custom_components/` folder (or add this repository to HACS as a custom integration repository).
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Climate Controller**.

## Configuration

Everything is configured in the UI, in this order:

1. **Integration**: outdoor temperature sensor, fallback weather entity, boiler `climate` entity (optional), alarm panel and its "away" states, optional `datetime` / `input_datetime` holding the return time, thresholds (balance point 2 °C, summer 21 °C, frost 12 °C).
2. **Compressor groups** (`+ Add compressor group` on the integration page): one per outdoor unit.
3. **Splits**: name, group, and the split's three entities: `switch` (on/off), `climate` (mode and setpoint, never used to turn off), `fan` (fan preset, optional).
4. **Rooms**: temperature sensor, splits, heated by the boiler or not, window sensors, schedule, optional **quiet hours** (for example 22:00 → 07:00 in a bedroom: the room's splits never run, not even for preheating; the boiler heats the room if it has radiators; frost protection and a split started by hand are the only exceptions), optional per-room overrides.
5. **Options** (Configure):
   - *Entities and thresholds*, including **the room of the boiler's thermostat** (the living room). Defaults to the first room heated by the boiler.
   - *Presets*, one `name: temperature` per line. Shipped: `comfort: 20`, `night: 16`, `eco: 16`, `frost: 12`.
   - *Schedules*, one line per group of days, for example a bathroom:

     ```
     all 06:00 bath, 08:30 bath_base, 18:00 bath, 20:30 bath_base
     ```

     or a living room `mon-fri 06:30 comfort, 22:00 night` / `sat-sun 08:00 comfort, 23:00 night`. Days: `mon`…`sun` (or `lun`…`dim`), ranges, `all`, `weekdays`, `weekend`.
   - *Advanced*: every parameter of the spec (min cycles, window delays, override and DND durations, fault delays, preheat margin…).

Brand images (icon and logo, light and dark) ship in `custom_components/climate_controller/brand/` and are used by Home Assistant 2026.3 and later.

## Entities and actions

Per room: `climate` virtual thermostat (`auto` follows the schedule, `heat` keeps a manual target, `off`), active source, decision reason, effective target, next preheat, learned heat rates, window, split/boiler faults, do-not-disturb switch and duration, cancel-override button.
Per compressor group: locked mode and running splits. Global: pause switch, outdoor temperature (with origin), heat strategy, presence, fan preset select, return time.

Actions: `climate_controller.set_return_time` (`return_time` or `duration`, for your own "when are you back?" notification automation), `set_dnd`, `clear_dnd`, `clear_override`, `reset_learning`.

Every decision is written to the logbook, in English or French, with its reason. The integration sends no notification.

## Split control details

- Switching on: the switch first, then, once it confirms `on` (30 s at most), mode, setpoint and fan preset.
- The setpoint is rounded up to the step the unit accepts (its `target_temp_step`, or the step set on the split, for example 1 °C for units driven through Matter) and kept within its min/max.
- A call that gets no answer within 15 s is abandoned and logged; splits are driven in parallel.
- Fault: a running source whose room does not gain 0.2 °C in 30 min is faulty (both values configurable).
- Compressor sharing: when a group's compressor already runs, another room of the group within 0.1 °C of its target starts now.
- Preheating uses the hourly forecast of the weather entity when available.

## Example dashboard

[`examples/dashboard.yaml`](examples/dashboard.yaml) is a ready-to-paste dashboard (standard cards only): global status (outdoor temperature, strategy, presence, return time, pause, fan preset, logbook) and, per room, the thermostat, active source, effective target, decision, next preheat, the split's switch and climate entities, window, do-not-disturb and cancel-override.

1. **Settings → Dashboards → Add dashboard → New dashboard from scratch**.
2. Open it, **⋮ → Edit dashboard → ⋮ → Raw configuration editor**, paste the file, save.
3. Replace `salon` / `chambre` with your room names and `switch.split_*` / `climate.split_*` with your split entities (the ids in the file assume Home Assistant in French). Duplicate a room section for each extra room.

## Boiler protection

The boiler never changes state (heating ↔ standby) less than 30 minutes after the previous change, with no exception (not even frost protection or an open window). A manual change on the boiler restarts the counter, which is persisted across restarts. The boiler is never sent `off`: standby is a 12 °C setpoint.

## Choices made where the spec left room

- Splits are their own subentry type (with a group selector) rather than a list inside the group form, so each split can be edited on its own.
- The boiler's reference room is chosen in the options, because rooms are created after the initial setup.
- An open window stops the room's splits even during DND or an override (the window rule has a higher priority).
- Room sensor unavailable in summer mode: no heating (instead of heating at 16 °C).
- A heating split stopped because someone started cooling on the same outdoor unit is stopped at once, without waiting for its minimum cycle.
- Open questions of the spec use its proposals: reference room off / window open → boiler setpoint is that room's schedule target; a manual target lasts until the next schedule transition; split + boiler room below the balance point → boiler only.

## Development

```bash
python -m venv venv && . venv/bin/activate
pip install -r requirements_test.txt
pytest                       # engine scenarios + HA integration tests
ruff check . && mypy custom_components
python scripts/gen_translations.py   # regenerate strings.json / translations
```

The decision engine (`custom_components/climate_controller/engine/`) is pure Python with no Home Assistant import: `decide(config, snapshot, state) -> Decision`. Scenario tests in `tests/engine/` drive it with a simulated clock.
