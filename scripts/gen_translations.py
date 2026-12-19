"""Generate strings.json and translations/{en,fr}.json from one table.

Run: python scripts/gen_translations.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "climate_controller"

# key -> (en, fr)
T = {
    # global config
    "outdoor_sensor": ("Outdoor temperature sensor", "Sonde de température extérieure"),
    "weather_entity": ("Fallback weather entity", "Entité météo de secours"),
    "boiler_entity": ("Boiler (climate entity)", "Chaudière (entité climate)"),
    "alarm_entity": ("Alarm panel", "Alarme"),
    "alarm_away_states": ("States meaning 'away'", "États considérés comme « absent »"),
    "return_time_entity": (
        "Return time entity (datetime / input_datetime)",
        "Entité d'heure de retour (datetime / input_datetime)",
    ),
    "balance_point": ("Heat pump / boiler balance point", "Seuil PAC / chaudière"),
    "summer_threshold": ("Summer mode threshold", "Seuil mode été"),
    "frost_temp": ("Frost protection", "Hors gel"),
    "boiler_reference_room": ("Room of the boiler's thermostat", "Pièce du thermostat de la chaudière"),
    # group
    "name": ("Name", "Nom"),
    "forced_mode": ("Mode", "Mode"),
    # split
    "group": ("Compressor group", "Groupe compresseur"),
    "switch_entity": ("On/off switch", "Interrupteur marche/arrêt"),
    "climate_entity": ("Climate entity (mode and setpoint)", "Entité climate (mode et consigne)"),
    "fan_entity": ("Fan entity (fan preset)", "Entité fan (preset ventilateur)"),
    # room
    "area": ("Area", "Zone"),
    "temperature_sensor": ("Room temperature sensor", "Sonde de température de la pièce"),
    "splits": ("Splits", "Splits"),
    "has_boiler": ("Heated by the boiler (radiators)", "Chauffée par la chaudière (radiateurs)"),
    "window_sensors": ("Window sensors", "Capteurs de fenêtre"),
    "schedule": ("Schedule (default if empty)", "Planning (global si vide)"),
    "quiet_start": ("Quiet hours: start (splits never run)", "Plage silence : début (splits jamais en marche)"),
    "quiet_end": ("Quiet hours: end", "Plage silence : fin"),
    "absence_temp": ("Absence target (overrides the global one)", "Consigne d'absence (surcharge)"),
    "split_setpoint_offset": ("Split setpoint offset", "Offset de consigne des splits"),
    "override_duration_min": ("Override duration", "Durée d'un override"),
    "dnd_default_duration_min": ("Default do-not-disturb duration", "Durée « ne pas déranger » par défaut"),
    # advanced
    "balance_hysteresis": ("Balance point hysteresis", "Hystérésis du seuil"),
    "boiler_idle_setpoint": (
        "Boiler standby setpoint (instead of off)",
        "Consigne de veille chaudière (au lieu de off)",
    ),
    "min_cycle_min": ("Split minimum cycle", "Cycle minimal des splits"),
    "boiler_min_cycle_min": (
        "Boiler minimum time between state changes (≥ 30 min)",
        "Délai minimal entre deux changements d'état de la chaudière (≥ 30 min)",
    ),
    "window_open_delay_s": ("Window: delay before stopping", "Fenêtre : délai avant coupure"),
    "window_close_delay_s": ("Window: delay before resuming", "Fenêtre : délai de reprise"),
    "long_absence_h": ("Long absence from", "Absence longue à partir de"),
    "fault_check_min": ("Fault check period", "Période de contrôle de défaillance"),
    "fault_min_rise": ("Minimum rise per check period", "Hausse minimale par période de contrôle"),
    "share_margin": (
        "Compressor sharing: start when this close to the target (0 = off)",
        "Compresseur partagé : démarrer à cet écart de la consigne (0 = désactivé)",
    ),
    "temp_step": (
        "Setpoint step accepted by the unit (default: its own)",
        "Pas de consigne accepté par l'unité (défaut : le sien)",
    ),
    "fault_retry_min": ("Retry delay after a fault", "Délai de réessai après défaillance"),
    "target_tolerance": ("Target tolerance", "Tolérance consigne atteinte"),
    "preheat_margin": ("Preheat safety margin (ratio)", "Marge de préchauffage (ratio)"),
    "preheat_max_split_h": ("Max preheat with a split", "Préchauffage max avec un split"),
    "preheat_max_boiler_h": ("Max preheat with the boiler", "Préchauffage max avec la chaudière"),
    "presets": ("Presets (one 'name: temperature' per line)", "Presets (un « nom: température » par ligne)"),
    "default_schedule": ("Default schedule", "Planning par défaut"),
    "text": ("Slots", "Plages"),
    "delete": ("Delete this schedule", "Supprimer ce planning"),
}


def data(*keys: str, lang: int) -> dict[str, str]:
    return {k: T[k][lang] for k in keys}


ADV = (
    "balance_hysteresis",
    "split_setpoint_offset",
    "boiler_idle_setpoint",
    "min_cycle_min",
    "boiler_min_cycle_min",
    "window_open_delay_s",
    "window_close_delay_s",
    "override_duration_min",
    "dnd_default_duration_min",
    "long_absence_h",
    "absence_temp",
    "fault_check_min",
    "fault_min_rise",
    "share_margin",
    "fault_retry_min",
    "target_tolerance",
    "preheat_margin",
    "preheat_max_split_h",
    "preheat_max_boiler_h",
)
GLOBAL = ("outdoor_sensor", "weather_entity", "boiler_entity")
ABSENCE = ("alarm_entity", "alarm_away_states", "return_time_entity")
THRESH = ("balance_point", "summer_threshold", "frost_temp")
ROOM = (
    "name",
    "area",
    "temperature_sensor",
    "splits",
    "has_boiler",
    "window_sensors",
    "schedule",
    "quiet_start",
    "quiet_end",
    "absence_temp",
    "split_setpoint_offset",
    "override_duration_min",
    "dnd_default_duration_min",
)
SPLIT = ("name", "group", "switch_entity", "climate_entity", "fan_entity", "temp_step")
GROUP = ("name", "forced_mode")

REASONS = {
    "schedule": ("Schedule", "Planning"),
    "manual": ("Manual", "Manuel"),
    "manual_off": ("Off", "Arrêt"),
    "preheat": ("Preheating", "Préchauffage"),
    "away_short": ("Short absence", "Absence courte"),
    "away_long": ("Long absence", "Absence longue"),
    "override": ("Manual override", "Override manuel"),
    "dnd": ("Do not disturb", "Ne pas déranger"),
    "window": ("Window open", "Fenêtre ouverte"),
    "frost": ("Frost protection", "Hors gel"),
    "summer": ("Summer", "Été"),
    "fault_fallback": ("Fault fallback", "Bascule sur défaillance"),
    "sensor_unavailable": ("Sensor unavailable", "Sonde indisponible"),
    "min_cycle_hold": ("Minimum cycle", "Cycle minimal"),
    "quiet_hours": ("Quiet hours", "Plage silence"),
}


def build(lang: int) -> dict:
    en = lang == 0
    sub_common_abort = {"reconfigure_successful": "Saved" if en else "Enregistré"}

    def subentry(
        title_en: str, title_fr: str, fields: tuple[str, ...], desc_en: str, desc_fr: str, errors: dict
    ) -> dict:
        step = {
            "title": title_en if en else title_fr,
            "description": desc_en if en else desc_fr,
            "data": data(*fields, lang=lang),
        }
        return {
            "entry_type": title_en if en else title_fr,
            "initiate_flow": {
                "user": ("Add " if en else "Ajouter : ") + (title_en.lower() if en else title_fr.lower()),
                "reconfigure": "Edit" if en else "Modifier",
            },
            "step": {"user": step, "reconfigure": step},
            "error": errors,
            "abort": sub_common_abort,
        }

    errors_entities = {
        "wrong_domain": "Wrong entity type" if en else "Mauvais type d'entité",
        "entity_not_found": "Entity not found" if en else "Entité introuvable",
    }
    return {
        "config": {
            "step": {
                "user": {
                    "title": "Climate Controller",
                    "description": "Outdoor temperature and boiler." if en else "Température extérieure et chaudière.",
                    "data": data(*GLOBAL, lang=lang),
                },
                "absence": {
                    "title": "Absence" if en else "Absence",
                    "description": (
                        "The alarm drives absences. The return time comes from the set_return_time action or the entity below."
                        if en
                        else "L'alarme pilote les absences. L'heure de retour vient de l'action set_return_time ou de l'entité ci-dessous."
                    ),
                    "data": data(*ABSENCE, lang=lang),
                },
                "thresholds": {"title": "Thresholds" if en else "Seuils", "data": data(*THRESH, lang=lang)},
            },
            "error": errors_entities,
            "abort": {"single_instance_allowed": "Already configured" if en else "Déjà configuré"},
        },
        "config_subentries": {
            "group": subentry(
                "Compressor group",
                "Groupe compresseur",
                GROUP,
                "Splits sharing one outdoor unit never run in opposite modes. 'auto' = mode deduced from running splits.",
                "Les splits d'une même unité extérieure ne tournent jamais dans des modes opposés. « auto » = mode déduit des splits actifs.",
                {},
            ),
            "split": subentry(
                "Split",
                "Split",
                SPLIT,
                "The switch turns the split on and off; the climate entity only sets mode and setpoint; the fan entity gets the global fan preset.",
                "L'interrupteur allume et éteint le split ; l'entité climate règle seulement le mode et la consigne ; l'entité fan reçoit le preset ventilateur global.",
                {
                    **errors_entities,
                    "no_group": "Create a compressor group first" if en else "Créez d'abord un groupe compresseur",
                    "split_already_used": "This split is already declared" if en else "Ce split est déjà déclaré",
                },
            ),
            "room": subentry(
                "Room",
                "Pièce",
                ROOM,
                "A room needs at least one split or the boiler.",
                "Une pièce doit avoir au moins un split ou la chaudière.",
                {
                    **errors_entities,
                    "no_source": "Choose at least one split or the boiler"
                    if en
                    else "Choisissez au moins un split ou la chaudière",
                    "split_in_other_room": "A split belongs to another room"
                    if en
                    else "Un split appartient déjà à une autre pièce",
                    "quiet_incomplete": "Set both the start and the end" if en else "Indiquez le début et la fin",
                },
            ),
        },
        "options": {
            "step": {
                "init": {
                    "title": "Climate Controller",
                    "menu_options": {
                        "global": "Entities and thresholds" if en else "Entités et seuils",
                        "presets": "Presets",
                        "schedules": "Schedules" if en else "Plannings",
                        "advanced": "Advanced" if en else "Avancé",
                    },
                },
                "global": {
                    "title": "Entities and thresholds" if en else "Entités et seuils",
                    "data": data(*GLOBAL, *ABSENCE, *THRESH, "boiler_reference_room", lang=lang),
                },
                "presets": {"title": "Presets", "data": data("presets", lang=lang)},
                "schedules": {
                    "title": "Schedules" if en else "Plannings",
                    "data": {
                        "schedule": "Schedule to edit" if en else "Planning à modifier",
                        "default_schedule": T["default_schedule"][lang],
                    },
                },
                "schedule_edit": {
                    "title": "Schedule" if en else "Planning",
                    "description": (
                        "One line per group of days: `mon-fri 06:00 comfort, 22:00 night`. Days: mon…sun, all, weekdays, weekend. Presets: {presets}. {error}"
                        if en
                        else "Une ligne par groupe de jours : `mon-fri 06:00 comfort, 22:00 night` (ou lun-ven). Jours : mon…sun / lun…dim, all, weekdays, weekend. Presets : {presets}. {error}"
                    ),
                    "data": data("name", "text", "delete", lang=lang),
                },
                "advanced": {"title": "Advanced" if en else "Avancé", "data": data(*ADV, lang=lang)},
            },
            "error": {
                **errors_entities,
                "invalid_presets": "Use one 'name: temperature' per line (lowercase name)"
                if en
                else "Un « nom: température » par ligne (nom en minuscules)",
                "preset_in_use": "A schedule uses a preset that would disappear"
                if en
                else "Un planning utilise un preset supprimé",
                "invalid_schedule": "Invalid schedule" if en else "Planning invalide",
                "last_schedule": "The last schedule cannot be deleted"
                if en
                else "Le dernier planning ne peut pas être supprimé",
            },
        },
        "selector": {
            "alarm_states": {
                "options": {
                    "armed_away": "Armed away" if en else "Armé absent",
                    "armed_vacation": "Armed vacation" if en else "Armé vacances",
                    "armed_custom_bypass": "Armed custom" if en else "Armé personnalisé",
                    "armed_home": "Armed home" if en else "Armé présent",
                    "armed_night": "Armed night" if en else "Armé nuit",
                }
            },
            "forced_mode": {
                "options": {
                    "auto": "Automatic" if en else "Automatique",
                    "heat": "Heat (forced)" if en else "Chauffage (forcé)",
                    "cool": "Cool (forced)" if en else "Climatisation (forcée)",
                }
            },
        },
        "entity": {
            "climate": {"room": {"name": "Thermostat" if en else "Thermostat"}},
            "sensor": {
                "active_source": {
                    "name": "Active source" if en else "Source active",
                    "state": {
                        "split": "Split",
                        "boiler": "Boiler" if en else "Chaudière",
                        "none": "None" if en else "Aucune",
                    },
                },
                "decision": {
                    "name": "Decision" if en else "Décision",
                    "state": {k: v[lang] for k, v in REASONS.items()},
                },
                "target": {"name": "Effective target" if en else "Consigne effective"},
                "next_preheat": {"name": "Next preheat" if en else "Prochain préchauffage"},
                "heat_rate_split": {
                    "name": "Learned heat rate (split)" if en else "Vitesse de chauffe apprise (split)"
                },
                "heat_rate_boiler": {
                    "name": "Learned heat rate (boiler)" if en else "Vitesse de chauffe apprise (chaudière)"
                },
                "group_mode": {
                    "name": "Mode",
                    "state": {
                        "heat": "Heat" if en else "Chauffage",
                        "cool": "Cool" if en else "Climatisation",
                        "idle": "Idle" if en else "Inactif",
                    },
                },
                "active_splits": {"name": "Active splits" if en else "Splits actifs"},
                "outdoor_temp": {"name": "Outdoor temperature" if en else "Température extérieure"},
                "heat_strategy": {
                    "name": "Heat strategy" if en else "Stratégie de chauffe",
                    "state": {
                        "heat_pump": "Heat pump" if en else "PAC",
                        "boiler": "Boiler" if en else "Chaudière",
                        "summer": "Summer" if en else "Été",
                    },
                },
                "presence": {
                    "name": "Presence" if en else "Présence",
                    "state": {
                        "home": "Home" if en else "Présent",
                        "away_short": "Short absence" if en else "Absence courte",
                        "away_long": "Long absence" if en else "Absence longue",
                        "away_unknown_return": "Away, return unknown" if en else "Absent, retour inconnu",
                    },
                },
            },
            "binary_sensor": {
                "window": {"name": "Window" if en else "Fenêtre"},
                "split_fault": {"name": "Split fault" if en else "Défaillance split"},
                "boiler_fault": {"name": "Boiler fault" if en else "Défaillance chaudière"},
                "summer_mode": {"name": "Summer mode" if en else "Mode été"},
            },
            "switch": {
                "do_not_disturb": {"name": "Do not disturb" if en else "Ne pas déranger"},
                "pause": {"name": "Pause"},
            },
            "number": {"dnd_duration": {"name": "Do not disturb duration" if en else "Durée ne pas déranger"}},
            "button": {"cancel_override": {"name": "Cancel override" if en else "Annuler l'override"}},
            "select": {"fan_preset": {"name": "Fan preset" if en else "Preset ventilateur"}},
            "datetime": {"return_time": {"name": "Return time" if en else "Heure de retour"}},
        },
        "exceptions": {
            "not_loaded": {
                "message": "Climate Controller is not loaded" if en else "Climate Controller n'est pas chargé"
            },
            "not_a_room": {
                "message": (
                    "{entity_id} is not a Climate Controller room entity"
                    if en
                    else "{entity_id} n'est pas une entité de pièce de Climate Controller"
                )
            },
        },
        "services": {
            "set_return_time": {
                "name": "Set return time" if en else "Fixer l'heure de retour",
                "description": "Expected return time during an absence."
                if en
                else "Heure de retour prévue pendant une absence.",
                "fields": {
                    "return_time": {
                        "name": "Return time" if en else "Heure de retour",
                        "description": "Date and time." if en else "Date et heure.",
                    },
                    "duration": {
                        "name": "Duration" if en else "Durée",
                        "description": "Or a duration from now." if en else "Ou une durée à partir de maintenant.",
                    },
                },
            },
            "set_dnd": {
                "name": "Do not disturb" if en else "Ne pas déranger",
                "description": "Stop controlling the room's splits; the boiler heats the room."
                if en
                else "Ne plus piloter les splits de la pièce ; la chaudière chauffe la pièce.",
                "fields": {
                    "entity_id": {
                        "name": "Room" if en else "Pièce",
                        "description": "Room thermostat." if en else "Thermostat de la pièce.",
                    },
                    "duration": {
                        "name": "Duration" if en else "Durée",
                        "description": "Default: the room's DND duration."
                        if en
                        else "Par défaut : durée DND de la pièce.",
                    },
                },
            },
            "clear_dnd": {
                "name": "End do not disturb" if en else "Fin du ne pas déranger",
                "description": "End do not disturb now." if en else "Termine le ne pas déranger maintenant.",
                "fields": {
                    "entity_id": {
                        "name": "Room" if en else "Pièce",
                        "description": "Room thermostat." if en else "Thermostat de la pièce.",
                    }
                },
            },
            "clear_override": {
                "name": "Cancel override" if en else "Annuler l'override",
                "description": "Give the room back to the schedule now."
                if en
                else "Rend la main au planning immédiatement.",
                "fields": {
                    "entity_id": {
                        "name": "Room" if en else "Pièce",
                        "description": "Room thermostat." if en else "Thermostat de la pièce.",
                    }
                },
            },
            "reset_learning": {
                "name": "Reset learning" if en else "Réinitialiser l'apprentissage",
                "description": "Forget the learned heat rates of a room."
                if en
                else "Oublie les vitesses de chauffe apprises d'une pièce.",
                "fields": {
                    "entity_id": {
                        "name": "Room" if en else "Pièce",
                        "description": "Room thermostat." if en else "Thermostat de la pièce.",
                    },
                    "source": {
                        "name": "Source",
                        "description": "split or boiler (both if empty)."
                        if en
                        else "split ou boiler (les deux si vide).",
                    },
                },
            },
        },
    }


def main() -> None:
    en, fr = build(0), build(1)
    (ROOT / "translations").mkdir(exist_ok=True)
    for path, content in (
        (ROOT / "strings.json", en),
        (ROOT / "translations" / "en.json", en),
        (ROOT / "translations" / "fr.json", fr),
    ):
        path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
