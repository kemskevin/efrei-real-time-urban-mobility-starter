# Données sources et règles de transformation

Ce document décrit les sources de données du projet, leur structure **réellement observée**, et les règles de nettoyage et de transformation appliquées par le pipeline ETL (`data_pipeline/`). Chaque règle est justifiée par une observation ou par la spécification GBFS.

---

## 1. Sources

| Source | Flux utilisé | URL | Authentification |
|---|---|---|---|
| Dott — GBFS v2 Paris | Découverte des flux | `https://gbfs.api.ridedott.com/public/v2/paris/gbfs.json` | Aucune |
| Dott — GBFS v2 Paris | `free_bike_status` (véhicules géolocalisés) | URL fournie par le flux de découverte | Aucune |
| Dott — GBFS v2 Paris | `vehicle_types` (référentiel des types) | URL fournie par le flux de découverte | Aucune |
| Open-Meteo | Météo actuelle à Paris (48.8566, 2.3522) | `https://api.open-meteo.com/v1/forecast` | Aucune |

Les URL des flux Dott ne sont pas codées en dur : elles sont lues dans le flux de découverte `gbfs.json`, comme le prévoit la norme GBFS.

Le flux de découverte publie 8 flux. Seuls deux sont utilisés :

| Flux publié | Utilisé | Raison |
|---|---|---|
| `free_bike_status` | ✅ | Source principale : véhicules géolocalisés |
| `vehicle_types` | ✅ | Référentiel des types (libellé, autonomie maximale) |
| `station_information`, `station_status` | ❌ | Décrivent des points virtuels et non des stations physiques |
| `geofencing_zones` | ❌ | Zones de circulation et de stationnement : hors périmètre (piste d'amélioration pour la carte) |
| `system_information` | ❌ | Métadonnées de l'opérateur |
| `system_pricing_plans` | ❌ | Tarification : hors périmètre |
| `gbfs_versions` | ❌ | Versions de la norme GBFS disponibles |

---

## 2. Méthode d'observation

La structure a été analysée avec le script `scripts/explore_sources.py` (versionné pour que l'analyse soit reproductible) :

```bash
python scripts/explore_sources.py
```

Le script charge le flux `free_bike_status` dans un DataFrame pandas et affiche : types des colonnes, valeurs nulles, min / max / médiane des champs numériques, répartition des champs catégoriels, doublons sur `bike_id`, et contenu du flux `vehicle_types`.

**Date de l'observation :** 4 décembre 2026, collecte d'environ 14 h 22 (heure de Paris).

> Les constats ci-dessous décrivent **un instantané**. Ils ne garantissent pas le comportement futur de la source : les règles de la section 4 s'appliquent donc même aux cas qui n'ont pas été observés (valeurs nulles, doublons…).

---

## 3. Structure observée

### 3.1 Flux `free_bike_status`

Exemple d'enregistrement brut (identifiants tronqués) :

```json
{
  "bike_id": "fd639b6a-…",
  "current_range_meters": 61864,
  "current_fuel_percent": 0.81,
  "is_disabled": false,
  "is_reserved": false,
  "last_reported": 1796389895,
  "lat": 48.866351,
  "lon": 2.338694,
  "pricing_plan_id": "ce196b51-…",
  "rental_uris": { "android": "https://go.ridedott.com/…", "ios": "https://go.ridedott.com/…" },
  "vehicle_type_id": "dott_bicycle"
}
```

| Champ | Type observé | Nulls | Valeurs observées | Interprétation |
|---|---|---|---|---|
| `bike_id` | texte (UUID) | 0 | 5 043 valeurs uniques | Identifiant du véhicule |
| `vehicle_type_id` | texte | 0 | `dott_bicycle` (100 %) | Clé vers le flux `vehicle_types` |
| `lat` | float | 0 | 48.811 → 48.931 | Latitude WGS84 |
| `lon` | float | 0 | 2.223 → 2.461 | Longitude WGS84 |
| `current_fuel_percent` | float | 0 | 0.09 → 1.0 (médiane 0.54) | **Ratio** de charge de la batterie, entre 0 et 1 |
| `current_range_meters` | float | 0 | 2 400 → 77 330 (médiane 39 576) | Autonomie estimée, en mètres |
| `is_disabled` | booléen | 0 | `False` (100 %) | Véhicule hors service |
| `is_reserved` | booléen | 0 | `False` (100 %) | Véhicule réservé |
| `last_reported` | entier | 0 | 1796387059 → 1796390524 | Timestamp Unix **en secondes** (UTC) |
| `pricing_plan_id` | texte | 0 | — | Plan tarifaire (non exploité) |
| `rental_uris` | objet | 0 | liens Android / iOS | Liens de location (non exploités) |

**Volume :** 5 043 véhicules dans un instantané.

### 3.2 Flux `vehicle_types`

```json
{
  "vehicle_type_id": "dott_bicycle",
  "form_factor": "bicycle",
  "propulsion_type": "electric_assist",
  "max_range_meters": 100000,
  "pricing_plan_ids": ["ce196b51-…"]
}
```

Un seul type est publié : vélo à assistance électrique, d'une autonomie maximale de 100 km.

### 3.3 Open-Meteo

Réponse observée le 4 décembre 2026 (métadonnées abrégées) :

```json
{
  "latitude": 48.853382,
  "longitude": 2.355208,
  "utc_offset_seconds": 3600,
  "timezone": "Europe/Paris",
  "elevation": 36.0,
  "current_units": {
    "time": "iso8601", "interval": "seconds",
    "temperature_2m": "°C", "relative_humidity_2m": "%",
    "precipitation": "mm", "wind_speed_10m": "km/h"
  },
  "current": {
    "time": "2026-12-04T14:15",
    "interval": 900,
    "temperature_2m": 8.2,
    "relative_humidity_2m": 83,
    "precipitation": 0.0,
    "wind_speed_10m": 4.8
  }
}
```

| Champ | Type | Unité | Valeur observée | Interprétation |
|---|---|---|---|---|
| `current.time` | texte ISO 8601 | heure locale de Paris, **sans fuseau** | `2026-12-04T14:15` | Début de l'intervalle de mesure |
| `current.interval` | entier | secondes | `900` | Les données « actuelles » sont agrégées par tranches de 15 minutes |
| `current.temperature_2m` | float | °C | `8.2` | Température à 2 m du sol |
| `current.relative_humidity_2m` | entier | % | `83` | Humidité relative |
| `current.precipitation` | float | mm | `0.0` | Précipitations sur l'intervalle |
| `current.wind_speed_10m` | float | km/h | `4.8` | Vent à 10 m du sol |

**Constats :**
- **Coordonnées renvoyées ≠ coordonnées demandées** : la requête porte sur (48.8566, 2.3522), la réponse sur (48.853382, 2.355208). Open-Meteo renvoie le point le plus proche de sa grille de calcul, à quelques centaines de mètres près : c'est sans importance pour une météo à l'échelle de Paris.
- **Heure locale sans fuseau** : `current.time` est exprimé en heure de Paris (paramètre `timezone=Europe/Paris`, décalage de `utc_offset_seconds` = 3600 s en hiver) mais sans indication de fuseau dans la chaîne. Le pipeline le convertit en UTC à l'aide de `utc_offset_seconds`, pour rester cohérent avec les dates Dott, stockées en UTC.
- **Granularité de 15 minutes** : deux passages du pipeline au cours du même quart d'heure reçoivent la même météo. C'est normal et cela n'est pas traité comme un doublon.
- Les unités sont fournies par l'API (`current_units`) : elles sont vérifiées plutôt que supposées.

---

## 4. Constats et décisions

### 4.1 Aucun véhicule désactivé ni réservé

100 % des véhicules ont `is_disabled = False` et `is_reserved = False`. La norme GBFS autorise un opérateur à ne pas publier ses véhicules réservés ou hors service ; Dott semble ne publier que les véhicules louables.

**Conséquences :**
- les indicateurs « désactivés » et « réservés » du tableau de bord affichent probablement 0. C'est le reflet fidèle de la source, pas une erreur ;
- le code et les tests gèrent quand même les cas `True`, car le flux peut évoluer.

### 4.2 Un seul type de véhicule

Le filtre « type de véhicule » est implémenté de façon générique à partir du flux `vehicle_types` : il proposera automatiquement de nouvelles options si Dott publie d'autres types (trottinettes, etc.).

### 4.3 Fraîcheur des données

Les `last_reported` d'un même instantané s'étalent sur environ 58 minutes : chaque véhicule remonte sa position à son propre rythme. Le pipeline calcule donc l'âge de chaque donnée (`data_age_min`) au lieu de supposer qu'elles sont toutes récentes.

### 4.4 Volumétrie et stockage

| Fréquence de collecte | Lignes / heure | Lignes / jour | Lignes / jour avec RF=3 |
|---|---|---|---|
| Toutes les 5 min | ≈ 60 500 | ≈ 1,45 million | ≈ 4,4 millions |
| Toutes les 10 min | ≈ 30 300 | ≈ 726 000 | ≈ 2,2 millions |

**Décisions :**
- les partitions Cassandra sont découpées **par heure**, ce qui donne des partitions d'environ 30 000 à 60 000 lignes ;
- un TTL limite la durée de rétention des snapshots dans Cassandra (`default_time_to_live`), pour ne pas saturer les volumes persistants ;
- la carte utilise un regroupement des marqueurs (MarkerCluster), car afficher 5 000 marqueurs individuels serait illisible et lent.

### 4.5 Colonnes non conservées

`pricing_plan_id` et `rental_uris` ne servent à aucun indicateur. `rental_uris` est en plus un objet imbriqué. Ces deux colonnes sont supprimées dès la transformation.

---

## 5. Règles de transformation

Elles sont appliquées dans cet ordre par `data_pipeline/transform.py`. Chaque règle correspond à une fonction testée dans `tests/test_transform.py`.

| # | Règle | Fonction | Justification |
|---|---|---|---|
| 1 | Garder uniquement les colonnes utiles ; renommer `bike_id` → `vehicle_id` | `transform_vehicles` | Les colonnes de tarification et de location ne servent pas à l'analyse |
| 2 | Batterie : ratio × 100, arrondi à 0,1. Valeur hors de [0 ; 1] ou non numérique → valeur manquante (NaN) | `normalize_battery` | La norme GBFS définit `current_fuel_percent` comme un ratio entre 0 et 1 ; les valeurs observées le confirment (0,09 → 1,0). Une valeur aberrante est rendue visible plutôt que corrigée en silence |
| 3 | Autonomie : mètres ÷ 1 000, arrondi à 0,1. Valeur négative, supérieure à `max_range_meters` ou non numérique → NaN | `range_to_km` | L'autonomie maximale déclarée par Dott est de 100 km |
| 4 | Date : timestamp Unix (s) → datetime UTC. Ajout de `data_age_min` = heure de collecte − `last_reported`, en minutes | `parse_last_reported`, `compute_data_age_min` | Les valeurs observées sont des secondes ; les dates sont stockées en UTC pour éviter les ambiguïtés de fuseau horaire |
| 5 | Coordonnées : la ligne est **rejetée** si lat ou lon est nulle, ou en dehors de la zone lat 48,75 → 49,00 et lon 2,15 → 2,55. Une ligne sans identifiant `bike_id` est aussi rejetée. Le nombre de rejets est loggué | `filter_valid_coordinates` | Un véhicule sans position valide ne peut pas être affiché sur la carte. La zone couvre Paris et la petite couronne, ce qui inclut toutes les positions observées |
| 6 | Doublons : un seul enregistrement par `vehicle_id`, celui dont `last_reported` est le plus récent | `deduplicate` | Garantit l'unicité de la clé primaire dans PostgreSQL |
| 7 | Booléens manquants (`is_disabled`, `is_reserved`) → `False` | `clean_bool` | Hypothèse prudente : un état non renseigné est considéré comme normal |
| 8 | Disponibilité : `is_available = non is_disabled ET non is_reserved` | `compute_availability` | Règle métier simplifiée (voir section 6) |
| 9 | Niveau de batterie : < 20 % → `critique` ; de 20 % à moins de 40 % → `faible` ; 40 % et plus → `correct` ; NaN → `inconnu` | `battery_level` | Seuils fixés par le cahier des charges |
| 10 | Type : jointure avec `vehicle_types` pour ajouter `form_factor` et `propulsion_type`. Type inconnu → `inconnu` (le véhicule est conservé) | `index_vehicle_types` | Fournit un libellé lisible pour le filtre du tableau de bord |
| 11 | Ajout de `snapshot_ts`, l'horodatage UTC de la collecte, identique pour toutes les lignes d'un même passage du pipeline | `transform_vehicles` | Sert de clé temporelle pour l'historique dans Cassandra |

### 5.1 Schéma de sortie

| Colonne | Type | Exemple |
|---|---|---|
| `vehicle_id` | texte | `fd639b6a-…` |
| `vehicle_type` | texte | `dott_bicycle` |
| `form_factor` | texte | `bicycle` |
| `propulsion_type` | texte | `electric_assist` |
| `lat`, `lon` | float | `48.866351`, `2.338694` |
| `battery_pct` | float, 0–100 (ou NaN) | `81.0` |
| `range_km` | float (ou NaN) | `61.9` |
| `is_disabled`, `is_reserved`, `is_available` | booléen | `False`, `False`, `True` |
| `battery_level` | texte | `correct` |
| `last_reported` | datetime UTC | `2026-12-04T13:11:35Z` |
| `data_age_min` | float | `11.2` |
| `snapshot_ts` | datetime UTC | `2026-12-04T13:22:30Z` |

### 5.2 Données météo

Pour chaque passage du pipeline, les données météo sont enregistrées avec l'ingestion, dans la table `ingestion_runs` :

| Source | Colonne stockée | Transformation |
|---|---|---|
| `current.time` + `utc_offset_seconds` | `weather_time` (datetime UTC) | Heure locale − décalage → UTC |
| `current.temperature_2m` | `temperature_c` | Aucune |
| `current.relative_humidity_2m` | `humidity_pct` | Aucune |
| `current.precipitation` | `precipitation_mm` | Aucune |
| `current.wind_speed_10m` | `wind_kmh` | Aucune |

Une valeur absente ou non numérique est stockée comme `NULL`.

---

## 6. Règle de disponibilité : limites

Un véhicule est considéré comme **disponible** s'il n'est ni désactivé ni réservé.

Il s'agit d'une **estimation** à partir des indicateurs publiés, et **non d'une garantie de disponibilité commerciale**. Un véhicule « disponible » peut en pratique :
- avoir une batterie trop faible pour être loué ;
- se trouver dans une zone où le stationnement est interdit ;
- avoir été loué depuis sa dernière remontée (`last_reported` jusqu'à une heure plus tôt).

---

## 7. Gestion des erreurs et indisponibilités

| Situation | Comportement du pipeline |
|---|---|
| Erreur réseau ou code HTTP d'erreur sur Dott | 3 tentatives, avec une attente croissante entre elles (1 s, puis 2 s). En cas d'échec définitif, le passage est enregistré comme `failed` et rien n'est écrit en base |
| Réponse qui n'est pas du JSON, ou structure inattendue | Exception `GBFSError`, traitée comme une erreur réseau |
| Open-Meteo indisponible | Les véhicules sont **quand même** ingérés ; les champs météo sont enregistrés à `NULL` et l'incident est loggué |
| Flux `vehicle_types` indisponible | Les véhicules sont conservés avec le type `inconnu` |
| Lignes invalides (coordonnées) | Rejetées ; leur nombre est loggué et enregistré dans le résumé du passage |

Chaque passage du pipeline enregistre un résumé : nombre de véhicules reçus, valides et rejetés, statut, et durée.

---

## 8. Conditions d'utilisation

- **Dott GBFS** : flux public, sans clé. La fréquence de collecte (toutes les 5 ou 10 min) reste raisonnable par rapport à la fréquence de mise à jour du flux.
- **Open-Meteo** : API gratuite pour un usage non commercial, avec attribution : « Weather data by Open-Meteo.com ». Cette attribution est affichée sur le tableau de bord.
