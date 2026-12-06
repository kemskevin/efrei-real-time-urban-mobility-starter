# API FastAPI

Documentation interactive (Swagger) : `http://192.168.213.20:30800/docs`
(schéma OpenAPI : `/openapi.json`).

## 1. Architecture en couches (`backend/app/`)

| Fichier | Rôle |
|---|---|
| `main.py` | Création de l'application, cycle de vie (ouverture / fermeture des accès aux bases), gestion des erreurs |
| `routers/` | Endpoints : validation des paramètres, codes HTTP (`health`, `vehicles`, `stats`, `history`) |
| `schemas.py` | Modèles Pydantic : forme des réponses et des filtres, documentés dans Swagger |
| `repository.py` | **Seul** endroit contenant du SQL / CQL |
| `database.py` | Pool de connexions PostgreSQL, session Cassandra ; toute panne devient `DatabaseUnavailable` |
| `dependencies.py` | Injection (`Depends`) des repositories dans les routers |
| `config.py` | Configuration lue dans l'environnement (mot de passe : Secret Kubernetes) |

Intérêt : les routers ne connaissent que les repositories. En test, ceux-ci sont
remplacés par des faux (`app.dependency_overrides`) : tous les endpoints sont
testés sans base de données (`tests/test_api_routes.py`).

## 2. Endpoints

| Méthode et chemin | Source | Rôle |
|---|---|---|
| `GET /api/health/live` | — | **Liveness** : le processus répond (ne teste pas les bases) |
| `GET /api/health` | PG + Cassandra | **Readiness** : `ok` / `degraded` (200) ou `unavailable` (503), + version déployée |
| `GET /api/vehicles` | PostgreSQL | Liste filtrée et paginée (`limit` 1–5000, `offset`), triée par batterie croissante |
| `GET /api/vehicles/{vehicle_id}` | PostgreSQL | Fiche d'un véhicule (404 si inconnu) |
| `GET /api/kpis` | PostgreSQL | Total, disponibles, batterie moyenne, critiques (< 20 %), désactivés, réservés, autonomie moyenne |
| `GET /api/stats/battery-distribution` | PostgreSQL | 10 tranches de 10 % + véhicules sans valeur + nombre par niveau |
| `GET /api/stats/range-distribution` | PostgreSQL | 10 tranches de 10 km |
| `GET /api/stats/status` | PostgreSQL | Disponibles / réservés / désactivés |
| `GET /api/vehicle-types` | PostgreSQL | Types présents (liste du filtre « type ») |
| `GET /api/history?start=&end=` | PostgreSQL | Un point par passage du pipeline (défaut : 24 dernières heures) |
| `GET /api/ingestion/latest` | PostgreSQL | Dernier passage (statut, erreur, météo) et date du dernier succès |
| `GET /api/history/snapshots?hour=` | **Cassandra** | Snapshots d'une heure (`2026-12-06T18`) : nombre de véhicules, batterie moyenne / min / max |

### Filtres communs

`/api/vehicles`, `/api/kpis` et `/api/stats/*` acceptent les mêmes filtres :

| Paramètre | Effet |
|---|---|
| `battery_min`, `battery_max` (0–100) | Batterie dans l'intervalle |
| `range_min` (km) | Autonomie minimale |
| `available` (`true`/`false`) | Ni réservé ni désactivé |
| `vehicle_type` | Ex. `dott_bicycle` |
| `battery_level` | `critique`, `faible`, `correct`, `inconnu` |

Cas d'usage « véhicules à recharger en priorité » :
`/api/vehicles?battery_level=critique` et `/api/kpis?battery_level=critique`.

### Requêtes SQL sans injection possible

Les filtres optionnels ne construisent pas de requête dynamique : chaque condition
est écrite `(%(param)s IS NULL OR colonne >= %(param)s)`. Un filtre absent vaut
`NULL`, la condition est alors toujours vraie. Le texte SQL est fixe et les
valeurs passent uniquement en paramètres.

## 3. Codes de réponse

| Code | Quand |
|---|---|
| 200 | Succès (y compris santé `degraded`) |
| 404 | Véhicule inconnu, aucune ingestion enregistrée |
| 422 | Paramètre invalide (batterie hors 0–100, `battery_min` > `battery_max`, `limit` hors bornes, heure mal formée, période inversée…) |
| 503 | Base indisponible : `{"detail": "PostgreSQL indisponible"}` ou `"Cassandra indisponible"` |

## 4. Santé : pourquoi deux sondes, et pourquoi Cassandra ne coupe pas l'API

- **Liveness** (`/api/health/live`) : si elle échoue, Kubernetes **redémarre** le
  conteneur. Elle ne teste pas les bases : une panne de PostgreSQL ferait sinon
  redémarrer en boucle tous les pods de l'API, sans rien réparer.
- **Readiness** (`/api/health`) : si elle échoue, Kubernetes **retire** le pod du
  Service (il ne reçoit plus de trafic) sans le tuer.
  - PostgreSQL indisponible → 503 : aucune vue courante ne peut fonctionner.
  - Cassandra indisponible → 200 `degraded` : seul `/api/history/snapshots`
    répond 503 ; le tableau de bord reste utilisable.
- La réponse contient `version` (tag de l'image) : l'étape « Vérification » de
  Jenkins s'en sert pour confirmer que la version construite est bien en ligne.

## 5. Exemples

```bash
API=http://192.168.213.20:30800
curl -s $API/api/health
curl -s "$API/api/kpis"
curl -s "$API/api/kpis?battery_level=critique"
curl -s "$API/api/vehicles?battery_max=20&available=true&limit=3"
curl -s "$API/api/stats/battery-distribution"
curl -s "$API/api/ingestion/latest"
curl -s "$API/api/history/snapshots"                    # heure courante (UTC)
curl -s -o /dev/null -w "%{http_code}\n" "$API/api/vehicles?battery_min=80&battery_max=20"   # 422
```
