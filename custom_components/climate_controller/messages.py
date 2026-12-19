"""Human-readable logbook messages (English, French)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

REASONS = {
    "en": {
        "schedule": "schedule",
        "manual": "manual setting",
        "manual_off": "turned off",
        "preheat": "preheating",
        "away_short": "short absence",
        "away_long": "long absence",
        "override": "manual override",
        "dnd": "do not disturb",
        "window": "window open",
        "frost": "frost protection",
        "summer": "summer mode",
        "fault_fallback": "fallback after a fault",
        "sensor_unavailable": "room sensor unavailable (safety)",
        "min_cycle_hold": "minimum cycle",
        "quiet_hours": "quiet hours (splits off)",
    },
    "fr": {
        "schedule": "planning",
        "manual": "réglage manuel",
        "manual_off": "arrêtée",
        "preheat": "préchauffage",
        "away_short": "absence courte",
        "away_long": "absence longue",
        "override": "override manuel",
        "dnd": "ne pas déranger",
        "window": "fenêtre ouverte",
        "frost": "hors gel",
        "summer": "mode été",
        "fault_fallback": "bascule après défaillance",
        "sensor_unavailable": "sonde indisponible (sécurité)",
        "min_cycle_hold": "cycle minimal",
        "quiet_hours": "plage silence (splits arrêtés)",
    },
}
SOURCES = {
    "en": {"split": "split", "boiler": "boiler", "none": "no source"},
    "fr": {"split": "split", "boiler": "chaudière", "none": "aucune source"},
}
CAUSES = {
    "en": {"unavailable": "unavailable", "no_progress": "room temperature not rising"},
    "fr": {"unavailable": "indisponible", "no_progress": "la température de la pièce ne monte pas"},
}

TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "window_open": "window open for {delay_s} s: room stopped",
        "window_closed": "windows closed for {delay_s} s: heating resumes",
        "split_fault": "split fault ({cause}), retry at {retry_at}",
        "split_retry": "retrying the split after a fault",
        "split_fault_cleared": "split fault cleared, target reached",
        "override": "{split} changed outside the integration ({detail}): not controlled until {until}",
        "override_end": "override ended, back to automatic control",
        "override_cleared": "override cancelled, back to the schedule",
        "dnd_start": "do not disturb for {minutes} min",
        "dnd_end": "do not disturb ended",
        "dnd_expired_while_stopped": "do not disturb expired while Home Assistant was stopped",
        "group_conflict": "{group}: cooling started by hand, heating splits stopped",
        "strategy": "strategy: {strategy} (outdoor {outdoor} °C)",
        "absence_start": "absence started",
        "absence_end": "absence ended",
        "return_time_set": "return time set to {return_time}",
        "presence": "presence: {presence}",
        "manual_cleared": "schedule transition: manual setting cleared",
        "preheat_start": "preheating with the splits for {target} °C at {goal}",
        "preheat_reached": "preheating reached its target ({deviation_min} min from the goal)",
        "learned": "learned heat rate {rate} °C/h (dead time {dead_time} min)",
        "learning_reset": "learning reset",
        "pause": "paused: no more commands (frost protection excepted)",
        "compressor_share": "starts now with the compressor already running (target {target} °C)",
        "call_timeout": "{entity}: no answer to {service} within 15 s, skipped",
        "call_failed": "{entity}: {service} failed",
        "resume": "resumed",
    },
    "fr": {
        "window_open": "fenêtre ouverte depuis {delay_s} s : pièce coupée",
        "window_closed": "fenêtres fermées depuis {delay_s} s : reprise",
        "split_fault": "split défaillant ({cause}), réessai à {retry_at}",
        "split_retry": "nouvel essai du split après défaillance",
        "split_fault_cleared": "défaillance du split levée, consigne atteinte",
        "override": "{split} modifié hors de l'intégration ({detail}) : plus piloté jusqu'à {until}",
        "override_end": "fin de l'override, retour au pilotage automatique",
        "override_cleared": "override annulé, retour au planning",
        "dnd_start": "ne pas déranger pendant {minutes} min",
        "dnd_end": "fin du ne pas déranger",
        "dnd_expired_while_stopped": "ne pas déranger expiré pendant l'arrêt de Home Assistant",
        "group_conflict": "{group} : clim lancée à la main, splits en chauffage arrêtés",
        "strategy": "stratégie : {strategy} (extérieur {outdoor} °C)",
        "absence_start": "début d'absence",
        "absence_end": "fin d'absence",
        "return_time_set": "heure de retour fixée à {return_time}",
        "presence": "présence : {presence}",
        "manual_cleared": "transition du planning : réglage manuel effacé",
        "preheat_start": "préchauffage lancé avec les splits pour {target} °C à {goal}",
        "preheat_reached": "préchauffage : consigne atteinte ({deviation_min} min d'écart)",
        "learned": "vitesse de chauffe apprise {rate} °C/h (temps mort {dead_time} min)",
        "learning_reset": "apprentissage réinitialisé",
        "pause": "en pause : plus aucune commande (hors gel excepté)",
        "compressor_share": "démarre maintenant avec le compresseur déjà en marche (consigne {target} °C)",
        "call_timeout": "{entity} : pas de réponse à {service} en 15 s, abandonné",
        "call_failed": "{entity} : échec de {service}",
        "resume": "reprise du pilotage",
    },
}


def _time(value: Any) -> Any:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        return dt_util.as_local(value).strftime("%H:%M")
    return value


def describe(code: str, params: dict[str, Any], language: str) -> str:
    """Translate one decision event."""
    lang = "fr" if language.lower().startswith("fr") else "en"
    p = dict(params)
    for key in ("until", "retry_at", "return_time", "goal"):
        if key in p:
            p[key] = _time(p[key]) if p[key] else "?"
    if "cause" in p:
        p["cause"] = CAUSES[lang].get(p["cause"], p["cause"])
    if p.get("source"):
        p["source"] = SOURCES[lang].get(p["source"], p["source"])
    if code == "override":
        p["detail"] = (
            ", ".join(
                f"{k} → {v}" for k, v in params.items() if k in ("state", "hvac_mode", "temperature", "preset_mode")
            )
            or "?"
        )
    if code == "room":
        return _describe_room(p, lang)
    template = TEMPLATES[lang].get(code)
    if template is None:
        return code
    try:
        return template.format(**p)
    except (KeyError, IndexError):
        return template


def _describe_room(p: dict[str, Any], lang: str) -> str:
    reason = REASONS[lang].get(p.get("reason", ""), p.get("reason", ""))
    source = p.get("source") or ""
    target = p.get("target")
    heating = p.get("heating")
    to_boiler = p.get("source") == SOURCES[lang]["boiler"]
    if lang == "fr":
        text = f"{reason} : " + (
            f"chauffe via {source} vers {target} °C"
            if heating
            else (
                "chauffage laissé au thermostat de la chaudière"
                if to_boiler
                else (f"consigne {target} °C, {source}" if target is not None else "pas de chauffe")
            )
        )
        if p.get("paused"):
            text = "en pause, aurait : " + text
    else:
        text = f"{reason}: " + (
            f"heating with {source} to {target} °C"
            if heating
            else (
                "heating left to the boiler's own thermostat"
                if to_boiler
                else (f"target {target} °C, {source}" if target is not None else "no heating")
            )
        )
        if p.get("paused"):
            text = "paused, would: " + text
    return text
