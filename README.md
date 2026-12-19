# Climate Controller

Custom [Home Assistant](https://www.home-assistant.io/) integration (domain `climate_controller`) that drives a multi-room heating and cooling setup combining heat pump splits (multi-split outdoor units) and a gas boiler.

For each room it picks the right heat source based on the day/night schedule, absences (alarm), outdoor temperature and room needs, with adaptive preheating, multi-split mode locking, boiler anti-short-cycling and safety rules (open windows, frost protection, manual overrides, unavailable sensors).

## Status

Design phase. The functional and technical specification (in French) is in [docs/spec.md](docs/spec.md).

Target: Home Assistant 2026.12.
