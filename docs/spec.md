# Climate Controller : spécification fonctionnelle et technique

Dec 18, 2026 · @Pierrick

## Contexte et périmètre

Climate Controller est une intégration custom Home Assistant (domaine `climate_controller`, cible HA 2026.12.2) qui pilote pièce par pièce des splits de pompe à chaleur, en tenant compte d’une chaudière gaz à radiateurs qu’elle ne commande pas, et en appliquant des sécurités strictes.

> **Décision du 19/12/2026** : l’intégration ne pilote plus la chaudière. Elle ne lui envoie aucune commande ; la chaudière fonctionne sur son propre thermostat d’ambiance. Sous le seuil PAC/chaudière, les splits des pièces qui ont aussi des radiateurs s’effacent et laissent la chaudière chauffer ; les pièces à split seul restent chauffées par leurs splits.

**Ce que l’intégration fait**

- Expose une entité `climate` virtuelle par pièce, qui devient le seul point de pilotage pour l’utilisateur.
- Décide pour chaque pièce si ses splits chauffent ou s’effacent devant les radiateurs (source `split` ou `boiler`), selon la température extérieure, le planning, l’absence et l’état des splits.
- Applique un planning jour/nuit avec presets, gère l’absence déclarée par une automatisation de l’utilisateur (l’alarme n’est pas lue) et anticipe la chauffe par un préchauffage appris.
- Coordonne les splits d’un même groupe extérieur (multi-split) : un seul mode chaud ou froid par compresseur.
- Arrête les splits défaillants ; dans une pièce à radiateurs, la chaudière prend alors le relais d’elle-même.
- Applique les sécurités : fenêtres, cycles minimaux, hors gel, overrides manuels, capteurs indisponibles.
- Journalise chaque décision avec sa raison dans le journal d’activité (logbook) de HA.
- Restaure tout son état après un redémarrage.

**Hors périmètre (v1)**

- Pilotage direct des compresseurs extérieurs : ils s’arrêtent seuls quand plus aucun split du groupe ne demande.
- Surplus solaire : non géré.
- Climatisation automatique : en été, la clim est lancée à la main ; l’intégration n’applique alors que les sécurités et le planning.
- Notifications d’alerte : aucune. L’intégration n’envoie aucune notification : l’heure de retour est fournie par une automatisation existante.
- Pilotage de la chaudière : aucun. Ni mode, ni consigne, ni veille, ni détection de défaillance de la chaudière ; elle suit son propre thermostat.
- Têtes thermostatiques connectées : absentes.

**Conventions**

- Code, identifiants, clés de configuration et logs techniques en anglais.
- Interface en anglais par défaut, avec une traduction française complète (`translations/en.json`, `translations/fr.json`).
- Températures en °C, durées en minutes sauf mention contraire.

## Glossaire et modèle de données

Le modèle repose sur cinq objets configurés par l’utilisateur : la configuration globale, les groupes compresseur, les pièces, les presets et les plannings.

| Terme | Définition |
| --- | --- |
| Pièce (room) | Zone pilotée, avec sa sonde de température, ses éventuels splits, la présence ou non de radiateurs, ses capteurs fenêtre. |
| Split | Unité intérieure de PAC, exposée dans HA comme une entité `climate`. Une pièce peut en avoir plusieurs. Chaque split est piloté par trois entités : un interrupteur (marche/arrêt), son entité climate (mode et consigne, jamais pour l’éteindre) et une entité fan (preset du ventilateur). |
| Groupe compresseur (compressor group) | Ensemble des splits branchés sur une même unité extérieure (multi-split). Le groupe porte le verrou de mode. |
| Chaudière (boiler) | Chaudière gaz à radiateurs, régulée par son propre thermostat d’ambiance (dans le salon). L’intégration ne la commande pas et ne lit pas son état. |
| Source | Ce qui chauffe une pièce à un instant donné : `split` (l’intégration pilote les splits), `boiler` (splits arrêtés, chauffage laissé aux radiateurs et au thermostat de la chaudière) ou `none`. |
| Consigne cible (target) | Température voulue pour la pièce, issue du planning, d’un preset, de l’absence ou d’un override. |
| Preset | Profil nommé de consignes (ex. confort, nuit, réduit). Paramétrable. |
| Planning (schedule) | Suite de plages horaires par jour de semaine, chacune associée à un preset. Un planning global par défaut, surchargeable par pièce. |
| Seuil PAC/chaudière (balance point) | Température extérieure sous laquelle les splits s’effacent dans les pièces à radiateurs. Hystérésis 0,3 °C. |
| Override | Changement fait hors de l’intégration sur un split (télécommande, app, tableau de bord). Respecté pendant une durée fixe. |
| Ne pas déranger (DND) | Mode par pièce, avec durée : l’intégration ne touche plus aux splits de la pièce ; les radiateurs éventuels continuent sur le thermostat de la chaudière. |
| Mode été | Actif quand l’extérieur dépasse 21 °C : le chauffage est coupé, la clim n’est jamais lancée automatiquement. |
| Hors gel | Plancher absolu de 12 °C, prioritaire sur toute autre règle. |
| Défaillance (fault) | Splits d’une pièce indisponibles, ou température de la pièce qui ne monte pas d’au moins 0,2 °C en 30 min de chauffe. Réessai automatique après 120 min. |

**Relations**

- Une pièce a 0 à n splits et des radiateurs ou non. Elle doit avoir au moins l’un des deux.
- Un split appartient à exactement un groupe compresseur. Un groupe compte 1 à n splits, éventuellement dans plusieurs pièces.
- Une pièce référence un planning (le global par défaut) ; chaque plage d’un planning référence un preset.

## Configuration

Tout se configure dans l’interface : un config flow crée l’instance avec les réglages globaux, puis les groupes compresseur et les pièces sont ajoutés comme sous-entrées (config subentries), et les presets, plannings et paramètres avancés se règlent dans l’options flow. Aucun YAML n’est requis.

### Config flow initial (une instance)

1. **Global** : nom de l’installation, sonde de température extérieure (`sensor`), entité météo de secours (`weather`). Aucune entité chaudière.
2. **Absence** : rien à configurer. L’intégration ne lit pas l’alarme ; l’absence est déclarée par les actions `set_absence` / `end_absence`, l’interrupteur ou l’entité d’heure de retour de l’intégration (décision du 20/12/2026).
3. **Seuils** : seuil PAC/chaudière, seuil mode été, température hors gel.

La validation vérifie que les entités existent et ont le bon domaine. Une seule instance est autorisée par défaut.

### Sous-entrée « Groupe compresseur »

- Nom du groupe (ex. « Extérieur nord »).
- Liste des splits branchés sur ce compresseur. Pour chaque split : son nom, son interrupteur (`switch`, marche/arrêt), son entité `climate` (mode et consigne) et son entité `fan` (preset du ventilateur).
- Option : mode chaud/froid courant forcé manuellement (sinon déduit des splits actifs).

Un split ne peut appartenir qu’à un seul groupe ; le formulaire le refuse sinon.

### Sous-entrée « Pièce »

- Nom, zone HA (`area`) optionnelle.
- Sonde de température (`sensor`, obligatoire).
- Splits de la pièce (parmi ceux déclarés dans les groupes), 0 à n.
- Aussi chauffée par des radiateurs (chaudière sur son propre thermostat) : oui/non.
- Capteurs fenêtre (`binary_sensor`, 0 à n). Pas de capteur de présence.
- Planning : le global ou un planning dédié.
- Surcharges optionnelles : consigne réduite d’absence, durée d’override, durée DND par défaut.

Une pièce doit avoir au moins un split ou des radiateurs.

### Options flow (menu)

- **Global** : modifier les entités et seuils du config flow.
- **Presets** : créer, renommer, supprimer un preset et fixer sa consigne. Presets livrés : `comfort` 20 °C, `night` 16 °C, `eco` 16 °C (absence), `frost` 12 °C.
- **Plannings** : un planning global par défaut et des plannings nommés. Chaque planning = plages `HH:MM → preset` par jour ou groupe de jours (lun-ven, sam-dim, tous).
- **Avancé** : tous les paramètres du tableau ci-dessous.

### Exemples de plannings visés

| Pièce | Plages | Hors plages |
| --- | --- | --- |
| Chambre | 18 °C le jour | 16 °C la nuit |
| Salle de bain | 21 °C de 06:00 à 08:30 et de 18:00 à 20:30 | 19 °C |
| Pièce de vie | 20 °C le jour | 16 °C la nuit |

Ces exemples imposent que les presets soient libres (pas seulement jour/nuit) et qu’un planning accepte plus de deux plages par jour.

### Paramètres globaux et valeurs par défaut

| Paramètre | Clé | Défaut |
| --- | --- | --- |
| Seuil PAC/chaudière | `balance_point` | 2 °C |
| Hystérésis du seuil | `balance_hysteresis` | 0,3 °C |
| Seuil mode été | `summer_threshold` | 21 °C |
| Hors gel | `frost_temp` | 12 °C |
| Offset de consigne des splits (surchargeable par pièce) | `split_setpoint_offset` | +2 °C |
| Cycle minimal (marche et arrêt) | `min_cycle_min` | 30 min |
| Fenêtre : délai avant coupure | `window_open_delay_s` | 30 s |
| Fenêtre : délai de reprise | `window_close_delay_s` | 180 s |
| Durée d’un override | `override_duration_min` | 120 min |
| Durée DND par défaut | `dnd_default_duration_min` | 90 min (1 h 30) |
| Absence courte / longue | `long_absence_h` | 8 h |
| Consigne réduite en absence | `absence_temp` | 16 °C |
| Période de contrôle de défaillance | `fault_check_min` | 30 min |
| Hausse minimale par période | `fault_min_rise` | 0,2 °C |
| Compresseur partagé : écart à la consigne pour démarrer (0 = désactivé) | `share_margin` | 0,1 °C |
| Délai de réessai après défaillance | `fault_retry_min` | 120 min |
| Tolérance consigne atteinte (largeur de la plage) | `target_tolerance` | 0,3 °C |
| Arrêt de la chauffe au-dessus de la consigne | `stop_above_target` | 0,3 °C |
| Pas de réévaluation | `tick_s` | 60 s |

## Entités et actions exposées

L’intégration crée un appareil (device) par pièce, un par groupe compresseur et un appareil « Climate Controller » global. L’entité `climate` de pièce est la commande principale ; les autres entités rendent les décisions visibles.

### Par pièce

| Entité | Type | Rôle |
| --- | --- | --- |
| `climate.<room>` | climate | Thermostat virtuel. Modes HVAC `auto` (suit le planning), `heat` (consigne manuelle maintenue), `off`. Presets = presets configurés. Attributs : source active, raison, fin d’override, fin de DND. |
| `sensor.<room>_active_source` | sensor (enum) | `split`, `boiler` (laissé au thermostat de la chaudière), `none`. |
| `sensor.<room>_decision` | sensor (enum) | Raison courante : `schedule`, `preheat`, `away_short`, `away_long`, `override`, `dnd`, `window`, `frost`, `summer`, `fault_fallback`, `sensor_unavailable`, `min_cycle_hold`. |
| `sensor.<room>_target` | sensor (°C) | Consigne effective après application de toutes les règles. |
| `sensor.<room>_next_preheat` | sensor (timestamp) | Heure prévue du début de préchauffage. |
| `sensor.<room>_heat_rate_split` | sensor (°C/h) | Vitesse de chauffe apprise, à la température extérieure courante. Diagnostic. |
| `binary_sensor.<room>_window` | binary\_sensor | Fenêtre considérée ouverte (après les délais). |
| `binary_sensor.<room>_split_fault` | binary\_sensor (problem) | Défaillance constatée, avec l’heure du prochain réessai en attribut. |
| `switch.<room>_do_not_disturb` | switch | Active le DND pour la durée réglée. Se coupe seul à échéance. |
| `number.<room>_dnd_duration` | number (min) | Durée appliquée à la prochaine activation du DND. |
| `button.<room>_cancel_override` | button | Rend la main au planning immédiatement. |

### Par groupe compresseur

| Entité | Type | Rôle |
| --- | --- | --- |
| `sensor.<group>_mode` | sensor (enum) | Mode verrouillé du groupe : `heat`, `cool`, `idle`. |
| `sensor.<group>_active_splits` | sensor | Nombre de splits en demande. |

### Global

| Entité | Type | Rôle |
| --- | --- | --- |
| `switch.climate_controller_pause` | switch | Pause globale : l’intégration n’envoie plus aucune commande (hors gel excepté). |
| `sensor.climate_controller_outdoor_temp` | sensor (°C) | Température extérieure retenue (sonde ou météo de secours), avec la provenance en attribut. |
| `sensor.climate_controller_heat_strategy` | sensor (enum) | `heat_pump`, `boiler` (sous le seuil : splits effacés dans les pièces à radiateurs), `summer`. |
| `sensor.climate_controller_presence` | sensor (enum) | `home`, `away_short`, `away_long`, `away_unknown_return`. |
| `select.climate_controller_fan_preset` | select | Preset de ventilateur global, appliqué à tous les splits, le même en chauffage et en climatisation. Défaut : auto. Options = presets communs à toutes les entités `fan` des splits. |
| `datetime.climate_controller_return_time` | datetime | Heure de retour prévue, modifiable à la main. |
| `binary_sensor.climate_controller_summer_mode` | binary\_sensor | Mode été actif. |

### Actions (services)

- `climate_controller.set_return_time` (`return_time` ou `duration`) : fixe l’heure de retour, utilisée par la quick action mobile.
- `climate_controller.set_dnd` (`entity_id`, `duration`) et `climate_controller.clear_dnd`.
- `climate_controller.clear_override` (`entity_id`).
- `climate_controller.reset_learning` (`entity_id`, `source` optionnel, `split` seulement).

Toutes les entités ont un `unique_id` stable et une `translation_key`, pour que leur nom suive la langue de HA.

## Moteur de décision

Chaque pièce est réévaluée toutes les 60 s et à chaque changement d’état d’une entité suivie ; la première règle applicable dans l’ordre de priorité ci-dessous fixe la consigne et l’intention de la pièce, puis l’arbitrage global choisit les sources et applique les contraintes matérielles.

### Cycle d’évaluation

1. **Collecte** : températures (pièce, extérieur), fenêtres, absence déclarée et heure de retour, état des splits, timers en cours (override, DND, cycles, défaillance).
2. **Intention par pièce** : application des règles par priorité, résultat = consigne cible + mode demandé (`heat`, `off`, `hands_off`) + raison.
3. **Arbitrage global** : choix de la source par pièce (splits ou effacement devant les radiateurs), verrou de mode par groupe compresseur.
4. **Contraintes** : cycles minimaux, hystérésis, délais de fenêtre. Une action bloquée est reportée, pas abandonnée.
5. **Actionnement** : appels `climate.set_hvac_mode` et `climate.set_temperature` seulement si l’état voulu diffère de l’état réel, en suivant la séquence de commande d’un split décrite plus bas.
6. **Journal** : une entrée logbook par changement d’intention ou d’action, avec la raison.

### Règles par priorité (de la plus forte à la plus faible)

1. **Hors gel** : si la pièce passe sous 12 °C, ses splits chauffent vers 12 °C + 0,5 °C quelle que soit la stratégie, même fenêtre ouverte, en DND, en été ou en absence. Les cycles minimaux restent respectés pour l’arrêt, pas pour le démarrage.
2. **Sonde de pièce indisponible** : la pièce passe en sécurité. Les équipements de la pièce sont réglés à la consigne réduite de 16 °C (plus l’offset pour les splits) et régulent sur leur propre sonde interne ; l’apprentissage est suspendu pour la pièce.
3. **Fenêtre ouverte** : ouverte depuis 30 s, la pièce est coupée (splits `off`). Reprise 3 min après la fermeture de la dernière fenêtre. Le compresseur n’est jamais piloté : il s’arrête seul.
4. **Mode été** (extérieur au-dessus de 21 °C) : aucune chauffe. Une clim lancée à la main dans une pièce est conservée ; l’intégration lui applique alors les sécurités (fenêtre, cycles, verrou de mode), sans planning pour l’instant ni arrêt à la fin d’un override.
5. **Ne pas déranger** : l’intégration ne touche plus aux splits de la pièce. Si la pièce a des radiateurs, ils continuent sur le thermostat de la chaudière ; sinon la pièce n’est plus chauffée par l’intégration (hors gel excepté).
6. **Override manuel** : un changement fait hors de l’intégration sur un équipement de la pièce est respecté pendant la durée configurée. L’équipement concerné n’est plus commandé ; la pièce reste suivie pour le hors gel et le journal.
7. **Absence** : courte (moins de 8 h), consigne réduite 16 °C partout, splits autorisés seulement si la stratégie est PAC (sauf pièces à split seul). Longue (8 h ou plus), consigne réduite, puis les splits anticipent la remise en température pour l’heure de retour, quand ils sont la source de la pièce. La chaudière, elle, suit son propre thermostat (à régler par l’utilisateur ou ses automatisations, voir `examples/absence/`). `end_absence` avant l’heure prévue rend la main au planning immédiatement.
8. **Préchauffage** : si la prochaine plage plus chaude (ou l’heure de retour) commence dans un délai inférieur ou égal au temps de chauffe prédit, la consigne de cette plage s’applique dès maintenant.
9. **Planning** : consigne du preset de la plage courante.

### Règles transverses

- **Hystérésis de régulation** : la chauffe s’arrête quand la pièce atteint la consigne plus 0,3 °C (`stop_above_target`), et reprend quand elle repasse 0,3 °C (`target_tolerance`) sous ce point d’arrêt. Avec 20 °C : arrêt à 20,3 °C, reprise sous 20,0 °C (décidé le 21/12/2026 ; avant : 19,7 à 20,0 °C).
- **Cycles minimaux** : un équipement démarré par l’intégration reste en marche au moins 30 min, et un équipement arrêté reste arrêté au moins 30 min, sauf hors gel (démarrage) et fenêtre (arrêt), qui passent outre.
- **Consigne envoyée au split** : la consigne de la pièce plus un offset de 2 °C (paramétrable, surchargeable par pièce), car la sonde interne du split ne mesure pas la température réelle de la pièce. Exemple : pièce à 20 °C, split réglé à 22 °C. L’intégration régule sur la sonde de la pièce par marche/arrêt ; l’offset évite que le split se coupe de lui-même avant que la pièce soit à consigne. En climatisation, aucun offset n’est appliqué.
- **Idempotence** : aucun appel de service si l’état demandé est déjà en place, pour ne pas user les équipements ni polluer le journal.
- **Arrondi de la consigne des splits** : la consigne envoyée est arrondie au pas accepté par l’unité (attribut `target_temp_step`, ou pas réglé sur le split, 0,5 °C par défaut), vers le haut en chauffage, puis bornée à ses `min_temp` / `max_temp`. La comparaison avec l’état réel et la détection d’override se font sur cette valeur arrondie.
- **Appels de service bornés** : un appel aux équipements sans réponse en 15 s est abandonné et noté au journal ; les splits sont commandés en parallèle, si bien qu’une unité lente ne retarde pas les autres pièces.
- **Compresseur partagé** : quand le compresseur d’un groupe tourne déjà (ou démarre) pour une pièce, une autre pièce du même groupe dont la source est le split et qui est à au moins 0,1 °C (`share_margin`) sous son point d’arrêt (consigne + 0,3 °C) démarre maintenant au lieu de démarrer seule un peu plus tard. Le verrou de mode, la plage silence, le DND, les fenêtres et les overrides s’appliquent comme d’habitude.

### Pause globale

L’interrupteur `switch.climate_controller_pause` suspend tout pilotage : tant qu’il est à `on`, l’intégration n’envoie aucune commande aux splits (la chaudière n’est de toute façon jamais commandée).

- Seul le hors gel reste actif, conformément à sa priorité absolue.
- Le moteur continue d’évaluer : les entités de décision et le journal montrent ce qu’il aurait fait (« en pause : aurait démarré le split »).
- Les échéances en cours (overrides, DND, absence, défaillances) continuent de courir ; l’apprentissage est suspendu.
- À la sortie de pause, l’état réel des équipements est repris comme point de départ, sans le compter comme override, et les cycles minimaux s’appliquent.
- L’état de pause est sauvegardé et restauré au redémarrage.

### Commande d’un split

Un split se commande par trois entités aux rôles stricts : l’interrupteur allume et éteint, l’entité `climate` règle le mode et la consigne sans jamais servir à éteindre, l’entité `fan` applique le preset de ventilateur global.

| Entité | Sert à | Ne sert jamais à |
| --- | --- | --- |
| `switch` du split | Marche et arrêt | — |
| `climate` du split | Mode (`heat`, `cool`) et consigne (cible pièce + offset) | Éteindre (`hvac_mode: off` n’est jamais envoyé) |
| `fan` du split | Preset de ventilateur (global) | Marche et arrêt |

**Mise en marche**

1. `switch` : `on`, puis attente de la confirmation de l’état `on` (30 s au plus). Sans confirmation, rien d’autre n’est envoyé et la mise en marche est retentée à l’évaluation suivante.
2. `climate` : mode voulu, puis consigne (cible pièce + offset), si différents de l’état réel.
3. `fan` : preset de ventilateur global, s’il diffère.

**Arrêt** : `switch` à `off` uniquement. Le mode, la consigne et le preset du ventilateur sont laissés tels quels.

**En marche** : un changement de consigne ou de mode passe par `climate` ; un changement du preset global est appliqué à tous les splits en marche pilotés par l’intégration.

**Règles associées**

- Le split est considéré en marche quand son interrupteur est `on` ; les cycles minimaux se mesurent sur l’interrupteur.
- Le split est indisponible si l’une de ses trois entités l’est.
- Un changement manuel sur l’une des trois entités (interrupteur, mode, consigne, preset du ventilateur) est un override du split.
- Pendant un DND ou un override, aucune des trois entités n’est commandée, y compris le preset du ventilateur.

## Choix de la source et coordination multi-split

La source d’une pièce dépend d’une stratégie globale fixée par la température extérieure, puis des équipements de la pièce et de leur santé ; les splits d’un même compresseur ne fonctionnent jamais dans des modes opposés.

### Stratégie globale

| Température extérieure | Stratégie |
| --- | --- |
| Au-dessus de 21 °C | `summer` : pas de chauffe |
| Au-dessus du seuil + 0,3 °C | `heat_pump` |
| Sous le seuil − 0,3 °C | `boiler` |
| Entre les deux | stratégie précédente conservée |

La température extérieure vient de la sonde configurée ; si elle est indisponible, de l’entité météo locale. Le passage d’une stratégie à l’autre est journalisé et n’arrête un équipement qu’en respectant son cycle minimal. Le seuil été de 21 °C utilise aussi une hystérésis de 0,3 °C.

### Source par type de pièce

| Pièce équipée de | Stratégie `heat_pump` | Stratégie `boiler` |
| --- | --- | --- |
| Split et radiateurs | Split | Splits arrêtés, radiateurs sur le thermostat de la chaudière (`boiler`) |
| Split seul | Split | Split |
| Radiateurs seuls | `boiler` (rien à piloter) | `boiler` (rien à piloter) |

### Bascules et défaillances

- **Split défaillant** : ses splits sont arrêtés ; si la pièce a des radiateurs, elle est laissée à la chaudière (`boiler`), quelle que soit la stratégie.
- **Hors gel** : les splits chauffent, même sous le seuil.
- **DND** : splits non commandés ; la pièce est laissée aux radiateurs si elle en a (voir Moteur de décision).
- **Absence courte** : pièces à split seul, split conservé à 16 °C quelle que soit la stratégie ; pièces à radiateurs, splits autorisés seulement en stratégie `heat_pump`.
- **Absence longue** : splits selon la stratégie, avec remise en température avant le retour quand ils sont la source.
- **Aucune source utilisable** : la pièce passe en `none`, le journal en donne la raison, le hors gel reste surveillé.

### Chaudière (non pilotée)

L’intégration ne commande pas la chaudière : aucun appel de service, aucune consigne de veille, aucune protection anti-court-cycle ni détection de défaillance de la chaudière, puisqu’elle n’y touche plus. La chaudière suit son propre thermostat d’ambiance (dans le salon).

- Une pièce à radiateurs dont la source est `boiler` n’est jamais « en demande » pour l’intégration : ses splits restent arrêtés et le journal l’indique (« chauffage laissé au thermostat de la chaudière »).
- Au-dessus du seuil, la chaudière peut tourner en même temps que les splits si son thermostat le demande ; l’intégration ne l’en empêche pas.
- Le hors gel des pièces est assuré par les splits ; celui des pièces à radiateurs seuls dépend du thermostat de la chaudière.
- Les entités, réglages et événements liés au pilotage de la chaudière (v0.1) sont supprimés ; les entités `boiler_fault` et `heat_rate_boiler` existantes sont retirées du registre à la mise à jour.

### Verrou de mode par groupe compresseur

- Chaque groupe a un mode verrouillé : `heat`, `cool` ou `idle`. Il prend le mode du premier split actif et revient à `idle` quand tous les splits du groupe sont arrêtés.
- L’intégration ne démarre jamais un split dans le mode opposé au verrou. La demande est mise en attente et journalisée ; la pièce est laissée aux radiateurs si elle en a.
- Si un utilisateur crée un conflit à la main (ex. clim lancée alors qu’un autre split du groupe chauffe), le choix manuel est respecté : l’intégration arrête les splits du groupe qu’elle pilotait dans le mode opposé et le journalise.
- L’intégration ne commande jamais l’unité extérieure. Elle s’arrête seule quand plus aucun split ne demande.

## Planning, absences, DND et overrides

Le planning donne la consigne de base de chaque pièce ; l’absence, le DND et les overrides la modifient pour une durée bornée, puis rendent toujours la main au planning.

### Planning et presets

- Un planning global par défaut s’applique à toute pièce sans planning dédié.
- Une plage = jour(s), heure de début, preset. Elle dure jusqu’à la plage suivante, y compris au-delà de minuit.
- Le nombre de plages par jour est libre, ce qui couvre la salle de bain (deux plages à 21 °C et une base à 19 °C).
- Une transition de plage efface les consignes manuelles posées sur le thermostat virtuel (voir plus bas), pas les overrides ni le DND.

### Commandes sur le thermostat virtuel

- **Changer la consigne** : consigne manuelle valable jusqu’à la prochaine transition du planning.
- **Choisir un preset** : même durée de validité.
- **Mode `heat`** : consigne manuelle maintenue sans limite, planning ignoré pour la pièce.
- **Mode `off`** : pièce arrêtée, hors gel toujours actif.
- **Mode `auto`** : retour au planning.

Ces commandes passent par l’intégration et ne sont donc pas des overrides.

### Absence

> **Décision du 20/12/2026** : l’intégration ne prend plus l’alarme en compte. Armer l’alarme ne change rien au chauffage : le planning continue comme si quelqu’un était là. L’absence est gérée par une automatisation séparée de l’utilisateur (exemple : `examples/absence/climate_absence.yaml`).

1. L’absence démarre seulement quand on la déclare : action `climate_controller.set_absence` (heure de retour `return_time`, ou `duration`, ou rien = retour inconnu), interrupteur `switch.climate_controller_absence`, ou saisie de `datetime.climate_controller_return_time`. `set_return_time` reste accepté (même effet que `set_absence` avec une heure). Une heure de retour passée est refusée.
2. Absence de moins de 8 h : `away_short`. Consigne 16 °C, splits conservés si la stratégie est PAC (ou si la pièce n’a que des splits). Préchauffage avant le retour avec les splits.
3. Absence de 8 h ou plus : `away_long`. Consigne 16 °C, puis remise en température anticipée par les splits pour l’heure de retour, selon le temps de chauffe appris, quand les splits sont la source de la pièce (pas sous le seuil dans une pièce à radiateurs).
4. Retour inconnu : règles d’absence courte, puis longue au bout de 8 h, sans remise en température anticipée ; l’absence dure jusqu’à `end_absence`.
5. À l’heure de retour, l’absence se termine d’elle-même et le planning reprend. `end_absence` (ou l’interrupteur) y met fin plus tôt.
6. Automatisation d’exemple : à l’armement de l’alarme, notification mobile avec une action « Heure de retour » qui ouvre la vue `absence` du tableau de bord (date et heure, Valider, Annuler). Valider appelle `set_absence` et met le thermostat Netatmo de la chaudière (entité de l’intégration Netatmo, pas celle de HomeKit qui n’a que `off` / `heat`) en `away` avec heure de fin (`netatmo.set_preset_mode_with_end_datetime`) : l’heure de fin est l’heure de retour ; Netatmo anticipe lui-même la remise en température et reprend son planning seul. Désarmement anticipé ou Annuler : `end_absence` et chaudière sur son planning.

### Ne pas déranger (DND)

- Activé par `switch.<room>_do_not_disturb` ou l’action `set_dnd`, pour la durée de `number.<room>_dnd_duration`.
- Pendant le DND, aucun appel de service n’est envoyé aux splits de la pièce, y compris l’arrêt. Les radiateurs éventuels restent sur le thermostat de la chaudière.
- À l’échéance, le switch repasse à `off`, l’état réel des splits est repris comme point de départ et le moteur réapplique ses règles (cycles minimaux compris).

### Overrides manuels

- **Détection** : l’intégration envoie toutes ses commandes avec son propre `Context` HA. Un changement de marche/arrêt, de mode, de consigne ou de preset de ventilateur d’un équipement suivi, venant d’un autre contexte (télécommande, app du fabricant, tableau de bord HA), est un override.
- **Effet** : l’équipement concerné n’est plus commandé pendant la durée configurée (fixe, non prolongée par un nouveau changement, sauf si celui-ci est un nouvel override, qui relance la durée).
- **Fin** : à l’échéance, par `button.<room>_cancel_override` ou l’action `clear_override`. Le moteur reprend la main en respectant les cycles minimaux.
- Un changement d’état sans action humaine (split qui revient de `unavailable`, dégivrage) n’est pas un override.

## Préchauffage adaptatif et apprentissage

Le préchauffage démarre la chauffe juste assez tôt pour que la pièce atteigne sa consigne au début de la plage de confort ou à l’heure de retour, à partir d’une vitesse de chauffe des splits apprise par pièce et par tranche de température extérieure.

### Modèle

Pour chaque couple (pièce, source) l’intégration tient une table de tranches de température extérieure de 2 °C (de −10 °C à +22 °C, les extrêmes regroupant tout ce qui dépasse). Chaque tranche stocke :

- la vitesse de chauffe `rate` en °C/h (moyenne mobile exponentielle) ;
- le temps mort `dead_time` en minutes, entre le démarrage et la première hausse de 0,2 °C ;
- le nombre d’échantillons retenus.

Une tranche sans échantillon emprunte la valeur interpolée des tranches voisines, puis la valeur par défaut (2 °C/h, temps mort 10 min). Tant qu’une tranche a moins de 3 échantillons, sa valeur est mélangée à la valeur par défaut au prorata du nombre d’échantillons.

### Calcul de l’heure de début

```latex
t_{start} = t_{target} - \left( dead\_time + \frac{T_{target} - T_{room}}{rate(T_{ext})} \right) \times 1{,}1
```

- La marge de 10 % est paramétrable. La durée est bornée à 4 h (paramétrable).
- `rate` est celui des splits : seuls eux préchauffent.
- `T_ext` est la température **prévue** : moyenne des prévisions horaires de l’entité météo (`weather.get_forecasts`, rafraîchies toutes les 30 min) sur les 6 h précédant l’heure visée, ou la température extérieure actuelle s’il n’y a pas de prévision.
- Le calcul est refait à chaque évaluation : si la pièce se refroidit plus vite que prévu, le préchauffage avance.
- L’heure prévue est publiée dans `sensor.<room>_next_preheat`.

### Collecte des échantillons

Un épisode de chauffe commence quand une source démarre avec un écart d’au moins 1 °C à la consigne, et se termine à l’atteinte de la consigne ou à l’arrêt de la source. Il est retenu s’il dure au moins 20 min et s’il n’a subi aucune perturbation :

- fenêtre ouverte, override, DND, sonde indisponible ;
- changement de source en cours d’épisode ;
- température extérieure variant de plus de 4 °C pendant l’épisode.

Vitesse retenue = hausse de température divisée par (durée − temps mort). Mise à jour de la tranche par moyenne mobile exponentielle, coefficient 0,3.

### Qualité

Après chaque préchauffage, l’écart entre l’heure d’atteinte réelle et l’heure visée est enregistré (20 derniers par pièce). Il alimente les diagnostics et le journal, et permettra plus tard d’ajuster la marge automatiquement.

## Sécurités et défaillances

Chaque sécurité a une détection, une réaction et une condition de sortie précises ; aucune ne déclenche de notification, toutes sont visibles dans le journal et dans les entités de diagnostic.

| Situation | Détection | Réaction | Sortie |
| --- | --- | --- | --- |
| Hors gel | Pièce sous 12 °C | Splits en chauffe vers 12,5 °C, prioritaire sur tout | Pièce à 12,5 °C, retour à la règle suivante |
| Fenêtre ouverte | Un capteur fenêtre `on` depuis 30 s | Splits de la pièce `off` | Toutes les fenêtres fermées depuis 3 min |
| Cycle trop court | Marche ou arrêt depuis moins de 30 min | Action reportée et journalisée (`min_cycle_hold`) | Fin du délai |
| Sonde de pièce indisponible | `unavailable` ou `unknown` depuis 5 min | Pièce en sécurité : équipements à 16 °C sur leur sonde interne, apprentissage suspendu | Sonde de retour depuis 2 min |
| Sonde extérieure indisponible | `unavailable` ou `unknown` depuis 5 min | Température de l’entité météo locale | Sonde de retour |
| Sonde extérieure et météo indisponibles | Les deux absentes | Dernière stratégie conservée, apprentissage suspendu | Une des deux revient |
| Split indisponible | Entité `unavailable` depuis 5 min | Défaillance immédiate, splits arrêtés, pièce laissée aux radiateurs si possible | Réessai 2 h plus tard |
| Split inefficace | Split en marche, pièce en demande, température de la pièce qui n’a pas gagné 0,2 °C en 30 min | Défaillance, splits arrêtés, pièce laissée aux radiateurs si possible | Réessai 2 h plus tard |
| Conflit de mode d’un groupe | Demande d’un mode opposé au verrou | Demande refusée, pièce laissée aux radiateurs si possible | Groupe revenu à `idle` |

### Cycle de défaillance

1. Les splits de la pièce sont marqués défaillants, `binary_sensor.<room>_split_fault` passe à `on`, avec la cause et l’heure du réessai.
2. Les splits sont arrêtés ; la pièce est laissée aux radiateurs si elle en a.
3. Après 2 h, les splits sont réessayés si la stratégie la désigne toujours. Le contrôle de progression repart.
4. Si elle atteint la consigne, la défaillance est levée. Sinon, retour à l’étape 1.

Le contrôle de progression note la température de la pièce au démarrage de la source, puis vérifie toutes les 30 min qu’elle a gagné au moins 0,2 °C (sinon défaillance), en repartant de la nouvelle température à chaque contrôle réussi. Il ne court que pendant que la source tourne et que la pièce est en demande ; une fenêtre ouverte, un override ou un DND le remettent à zéro.

### Ce que les sécurités ne font jamais

- Commander une unité extérieure.
- Lancer la climatisation.
- Envoyer une notification d’alerte.

## Journal d’activité et diagnostics

Chaque décision qui change quelque chose est écrite dans le journal d’activité de HA, rattachée à l’entité `climate` de la pièce et formulée pour être comprise sans ouvrir les logs techniques.

### Journal d’activité (logbook)

- L’intégration déclare un `logbook.py` qui décrit son événement `climate_controller_decision`. Chaque événement porte : pièce, action, source, consigne, code de raison, paramètres de la raison.
- Le texte affiché est traduit (anglais, français) à partir du code de raison et de ses paramètres.
- Une entrée n’est écrite qu’au changement d’intention ou d’action, jamais à chaque évaluation.

Exemples de messages (français) :

- « Chambre : split arrêté, fenêtre ouverte depuis 30 s. »
- « Salon : préchauffage lancé à 05:12 avec les splits pour 20 °C à 07:00 (1,4 °C/h appris à 6 °C extérieur). »
- « Bureau : split défaillant, la température ne monte pas (+0,1 °C en 30 min). Splits arrêtés, chauffage laissé au thermostat de la chaudière, réessai à 16:40. »
- « Salle de bain : arrêt différé de 12 min, cycle minimal de 30 min. »
- « Groupe Nord : clim refusée pour la Chambre, le groupe est en chauffage. »
- « Absence longue jusqu’à 18:00 : consigne 16 °C, remise en température par les splits à 15:35. »

### Diagnostics

Le téléchargement des diagnostics (`diagnostics.py`, config entry et appareil) contient, entités anonymisées si demandé :

- la configuration complète (sans donnée personnelle, appareils mobiles masqués) ;
- l’état courant de chaque pièce : intention, raison, source, timers (override, DND, cycles, fenêtre, défaillance) ;
- l’état des groupes compresseur ;
- les tables d’apprentissage et les 20 derniers écarts de préchauffage par pièce ;
- les 200 dernières décisions en mémoire (tampon circulaire), avec horodatage et entrées du moteur.

Les entités de diagnostic (vitesse apprise, défaillances, raison) ont `entity_category: diagnostic`. Les logs techniques (`logging`) restent en anglais, au niveau `debug` pour le détail des évaluations.

## Persistance et redémarrage

Tout l’état décisionnel est sauvegardé dans un fichier `Store` HA par instance et restauré au démarrage, avec des échéances en heure absolue (UTC) pour qu’un redémarrage ne prolonge ni ne raccourcisse rien.

### Contenu sauvegardé

| Donnée | Détail |
| --- | --- |
| Overrides | Équipement, pièce, heure de fin |
| DND | Pièce, heure de fin, durée choisie |
| Absence | État, heure d’armement, heure de retour, source de l’heure de retour |
| Consignes manuelles | Consigne ou preset posé sur le thermostat virtuel, mode HVAC de chaque pièce |
| Cycles | Dernière mise en marche et dernier arrêt de chaque équipement par l’intégration |
| Défaillances | Source, cause, début, heure du réessai |
| Groupes compresseur | Mode verrouillé |
| Stratégie | Dernière stratégie globale (pour l’hystérésis) |
| Apprentissage | Tables par pièce et source, écarts de préchauffage |
| Épisode en cours | Ignoré au redémarrage : un épisode coupé n’est pas retenu |

### Règles

- Fichier `.storage/climate_controller.<entry_id>`, avec un numéro de version et une migration à chaque changement de format.
- Écriture différée de 30 s après chaque changement (`async_delay_save`) et écriture forcée à l’arrêt de HA.
- Au démarrage, les échéances déjà passées sont traitées comme expirées et journalisées une fois.
- Le moteur attend que HA soit démarré et laisse 2 min aux entités suivies pour devenir disponibles avant d’envoyer une commande ; seul le hors gel peut agir pendant ce délai.
- L’état réel des équipements au démarrage est repris tel quel ; un écart avec l’état attendu n’est pas compté comme override.
- La suppression d’une pièce ou d’un groupe efface ses données ; l’action `reset_learning` efface seulement l’apprentissage.

## Architecture du code proposée

Le cœur est un moteur de décision en Python pur, sans import de Home Assistant : il reçoit un instantané de l’état et rend une liste d’actions avec leurs raisons, ce qui le rend testable scénario par scénario.

> Schéma d'architecture (le moteur pur décide, le coordinator et l'actuator parlent à HA, 8 composants) : voir la [version en ligne de la spec](https://claude.ai/artifact/U97bFqrYUMdLp8rY5cotk4).

Le coordinator assemble l’entrée à partir des entités suivies, le moteur décide, l’actuator envoie les commandes marquées de son Context ; seuls ces deux composants parlent à HA.

### Arborescence

```
custom_components/climate_controller/
  __init__.py          setup/unload de l'entrée, plateformes, actions
  manifest.json        config_flow, iot_class calculated
  const.py             clés, défauts, codes de raison
  config_flow.py       config flow, sous-entrées pièce et groupe, options flow
  coordinator.py       écoute des états, tick, instantané, boucle de décision
  actuator.py          appels de service idempotents avec Context propre
  absence.py           absence déclarée par action, heure de retour
  overrides.py         détection par Context, échéances
  storage.py           Store versionné, migrations, sauvegarde différée
  logbook.py           description des événements de décision
  diagnostics.py       export de l'état et de l'apprentissage
  entity.py            entité de base (device_info, translation_key)
  climate.py  sensor.py  binary_sensor.py  switch.py
  number.py   button.py  datetime.py
  services.yaml  strings.json  icons.json
  translations/en.json  translations/fr.json
  engine/
    models.py          dataclasses : RoomConfig, GroupConfig, Snapshot, RoomIntent, Action
    rules.py           règles par priorité
    arbitration.py     stratégie, choix de source, verrou de mode
    constraints.py     cycles minimaux, hystérésis, délais fenêtre
    schedule.py        plannings et presets
    faults.py          défaillances et réessais
    learning.py        tranches, épisodes, calcul de préchauffage
tests/
  engine/              un fichier par règle, horloge simulée
  test_config_flow.py  test_restore.py  test_diagnostics.py
```

### Choix techniques

- **Coordinator maison** plutôt que `DataUpdateCoordinator` : l’intégration est événementielle (`async_track_state_change_event`) avec un tick de 60 s (`async_track_time_interval`), pas un polling d’API.
- **Moteur fonctionnel** : `decide(snapshot, config, persisted_state, now) -> Decision` sans effet de bord ; l’heure est toujours passée en paramètre.
- **Sous-entrées de configuration** (config subentries) pour les pièces et les groupes compresseur, chacune créant son appareil.
- **Anti-rebond** : plusieurs événements rapprochés déclenchent une seule évaluation (`Debouncer`, 2 s).
- **Aucune dépendance PyPI** : `requirements` vide.
- **Qualité** : typage strict, `ruff`, `mypy`, `hassfest` et HACS validation en CI une fois le dépôt créé.

## Critères d’acceptation et tests

Le moteur de décision est du Python pur, sans dépendance à HA, ce qui permet de tester chaque scénario ci-dessous avec une horloge simulée ; les tests d’intégration utilisent `pytest-homeassistant-custom-component` avec des entités `climate` et `sensor` factices.

| Scénario | Résultat attendu |
| --- | --- |
| Extérieur 8 °C, seuil 2 °C, pièce split + radiateurs en demande | Split en marche, aucune commande à la chaudière |
| Extérieur 0 °C, pièce split + radiateurs | Splits arrêtés (après leur cycle minimal), source `boiler` ; pièce à split seul toujours chauffée par son split |
| Extérieur passe de 2,2 °C à 1,8 °C | Stratégie inchangée (hystérésis), bascule sous 1,7 °C |
| Fenêtre ouverte 20 s puis fermée | Aucune action |
| Fenêtre ouverte 31 s | Splits de la pièce `off` ; reprise 3 min après fermeture |
| Split démarré il y a 10 min, consigne atteinte | Arrêt différé de 20 min, raison `min_cycle_hold` |
| Pièce à 11,8 °C, fenêtre ouverte, DND actif | Chauffe hors gel lancée |
| Split en marche 30 min sans que la pièce gagne 0,2 °C | Défaillance, splits arrêtés, pièce laissée aux radiateurs, réessai 2 h plus tard |
| Télécommande change la consigne d’un split | Override : split non commandé pendant la durée configurée |
| DND 2 h sur une pièce split + radiateurs | Aucune commande aux splits, pièce laissée aux radiateurs, fin automatique |
| Absence déclarée, retour dans 4 h, extérieur 0 °C | `away_short`, 16 °C, splits arrêtés dans les pièces à radiateurs |
| Absence déclarée, retour dans 30 h | `away_long`, splits relancés avant le retour selon l’apprentissage (au-dessus du seuil) |
| Désarmement 3 h avant l’heure prévue | Retour immédiat au planning |
| Clim lancée à la main pendant qu’un split du groupe chauffe | Clim respectée, splits du groupe pilotés en chauffe arrêtés, entrée au journal |
| Extérieur 23 °C | Aucune chauffe, aucune clim lancée |
| Redémarrage de HA pendant un DND et un override | Les deux reprennent avec leur heure de fin d’origine |
| Sonde extérieure indisponible | Température météo utilisée, provenance visible en attribut |
| Préchauffage salle de bain pour 06:00 à 21 °C | `next_preheat` calculé, consigne atteinte à 06:00 ± 15 min après 2 semaines d’apprentissage |

Couverture visée : 100 % des règles du moteur, et un test du config flow, de l’options flow, de la restauration et des diagnostics. Les fichiers de traduction sont validés par `hassfest`.

## Questions ouvertes

Ces points ne sont pas tranchés ; la spec applique la proposition indiquée en attendant ta réponse.

- [ ] **Seuil PAC/chaudière** : décidé, 2 °C par défaut.
- [ ] **Durée d’override par défaut** : décidé, 120 min (le DND est fixé à 1 h 30 par défaut).
- [ ] **Pièce en sécurité (sonde indisponible)** : décidé, équipements à 16 °C (réduit) sur leur sonde interne.
- [ ] **Capteur de présence** : décidé, aucun capteur de présence n’est utilisé.
- [ ] **Pas de réponse à la notification d’absence** : décidé, règles d’absence courte tant que l’heure n’est pas connue, puis absence longue au bout de 8 h, sans remise en température anticipée (retour détecté au désarmement).
- [ ] **Absence courte sous le seuil dans une pièce à split seul** : décidé, split conservé à 16 °C (la pièce n’a pas d’autre source).
- [ ] **Clim manuelle et planning** : décidé pour la v1, le planning n’agit pas sur une clim lancée à la main (à revoir plus tard).
- [ ] **Offset des splits en climatisation** : décidé, aucun offset en mode froid.
- [ ] **Consigne posée sur le thermostat virtuel** : valable jusqu’à la prochaine transition du planning (proposition) ou pour la durée d’override ?
- [x] **Pilotage de la chaudière** : décidé le 19/12, plus aucun pilotage. Sous le seuil, les splits s’effacent dans les pièces à radiateurs.
- [ ] **Conflit de mode créé à la main** : décidé, le choix humain gagne et l’intégration arrête ses splits opposés.
