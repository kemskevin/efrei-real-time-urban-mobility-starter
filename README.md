# Real-Time Urban Mobility Intelligence

**EFREI – M2 DE2 | Intégration et déploiement continu | Projet individuel**

Plateforme de supervision de la flotte de vélos électriques **Dott à Paris** :
collecte toutes les 5 minutes, stockage PostgreSQL + Cassandra, API FastAPI,
tableau de bord Streamlit, et toute la chaîne CI/CD jusqu'au cluster Kubernetes,
avec supervision Prometheus / Grafana.

Chaque `git push` sur `dev` est testé, analysé par SonarQube, construit en
images Docker, publié sur Docker Hub, puis déployé et vérifié sur Kubernetes,
sans intervention manuelle.

## Architecture

```mermaid
flowchart LR
  SRC["Dott GBFS<br/>Open-Meteo"] --> ETL["ETL Python<br/>CronJob 5 min"]
  ETL --> PG[("PostgreSQL<br/>état courant")]
  ETL --> CASS[("Cassandra × 3<br/>historique RF=3")]
  PG --> API["API FastAPI"]
  CASS --> API
  API --> UI["Tableau de bord<br/>Streamlit"]
  GIT["GitHub dev"] --> JK["Jenkins"] --> SQ["SonarQube<br/>Quality Gate"]
  JK --> HUB[("Docker Hub")] --> K8S["K3s"]
  PROM["Prometheus"] -.-> API
  PROM --> GRAF["Grafana"]
```

Schéma détaillé, infrastructure et réseau : [`docs/architecture.md`](docs/architecture.md).

## Accès (réseau de TP)

| Service | URL |
|---|---|
| Tableau de bord métier | http://192.168.213.20:30501 |
| API + Swagger | http://192.168.213.20:30800/docs |
| Santé de l'API | http://192.168.213.20:30800/api/health |
| Grafana (supervision) | http://192.168.213.20:30300 |
| Prometheus | http://192.168.213.20:30900 |
| Jenkins | http://192.168.213.10:8080 (job `urban-mobility`) |
| SonarQube | http://192.168.213.10:9000 (projet `urban-mobility`) |
| Images | [drkems/mobility-backend](https://hub.docker.com/r/drkems/mobility-backend), [-etl](https://hub.docker.com/r/drkems/mobility-etl), [-frontend](https://hub.docker.com/r/drkems/mobility-frontend) |

## Choix techniques

| Domaine | Choix | Pourquoi |
|---|---|---|
| Infrastructure | 2 VM Ubuntu ARM64 (VMware) : `vm-ci` et `vm-k8s` | CI séparée du cluster, déploiement à distance comme sur un VPS |
| Kubernetes | **K3s** (un nœud) | Kubernetes certifié, léger, stockage `local-path` inclus |
| Pipeline de données | Python + Pandas, CronJob toutes les 5 min | Transformations testables, relance et historique gérés par Kubernetes |
| État courant | **PostgreSQL** 17 | Une ligne par véhicule, filtres et agrégats SQL, transaction par passage |
| Historique | **Cassandra** 4.1, 3 nœuds, RF=3, `LOCAL_QUORUM` | Écritures massives de séries temporelles, partition par heure, TTL 7 j |
| API | **FastAPI** | OpenAPI automatique, validation Pydantic, sondes liveness / readiness |
| Tableau de bord | **Option A : Streamlit** + Plotly + PyDeck | Même langage que le reste, données uniquement via l'API |
| Qualité | pytest (219 tests, ≈ 98 %), SonarQube + Quality Gate « Mobility QG » | Le pipeline s'arrête si la qualité n'est pas au niveau |
| CI/CD | Jenkins (Jenkinsfile déclaratif), images taguées `build-sha` | Traçabilité commit → build → image → révision K8s → version servie |
| Supervision | kube-prometheus-stack (Prometheus, Grafana), 11 alertes | Métriques applicatives `/metrics` + état du cluster |

## Structure du dépôt

```text
data_pipeline/   ETL : extraction, transformation, chargement PostgreSQL + Cassandra
database/        Schémas PostgreSQL et Cassandra (appliqués par l'ETL)
backend/         API FastAPI (routes, repositories, métriques Prometheus)
frontend/        Tableau de bord Streamlit (client API, logique, page)
tests/           219 tests pytest, sans base ni réseau
k8s/             Manifests Kubernetes (namespace mobility)
monitoring/      Supervision : valeurs Helm, ServiceMonitor, alertes, tableau de bord Grafana
scripts/         Exploration des sources, tests de cohérence Cassandra
starter/         Clients Dott / Open-Meteo fournis avec le sujet
docs/            Documentation et preuves
Jenkinsfile      Pipeline CI/CD
sonar-project.properties
```

## Démarrage rapide (poste de développement)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt \
  -r backend/requirements.txt -r data_pipeline/requirements.txt -r frontend/requirements-python.txt

pytest --cov                                                    # 219 tests
API_URL=http://192.168.213.20:30800 streamlit run frontend/app.py
```

Reconstruire toute la plateforme (VM, Jenkins, SonarQube, K3s, supervision) :
[`docs/installation.md`](docs/installation.md).

## Documentation

| Document | Contenu |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Architecture réellement déployée, flux, objets Kubernetes, limites |
| [`docs/installation.md`](docs/installation.md) | Installation pas à pas, **variables d'environnement**, sécurité |
| [`docs/donnees.md`](docs/donnees.md) | Sources, observation, règles de transformation et de disponibilité |
| [`docs/stockage.md`](docs/stockage.md) | Modèles PostgreSQL et Cassandra, réplication, cohérence |
| [`docs/api.md`](docs/api.md) | Endpoints, filtres, codes de réponse, sondes de santé |
| [`docs/dashboard.md`](docs/dashboard.md) | Tableau de bord : fonctions, correspondance avec le cahier des charges |
| [`docs/tests-qualite.md`](docs/tests-qualite.md) | Stratégie de test, couverture, SonarQube, Quality Gate |
| [`docs/pipeline.md`](docs/pipeline.md) | Étapes Jenkins, credentials, configuration |
| [`docs/deploiement-rollback.md`](docs/deploiement-rollback.md) | Traçabilité, rolling update, rollback |
| [`docs/cassandra-tests.md`](docs/cassandra-tests.md) | RF=3, tests ONE / QUORUM / ALL avec nœuds en panne |
| [`docs/monitoring.md`](docs/monitoring.md) | Métriques, tableau de bord Grafana, alertes |
| [`docs/preuves/`](docs/preuves/README.md) | Captures et journaux de vérification, par livrable |
| [`docs/video.md`](docs/video.md) | Plan de la démonstration vidéo |

## Sources de données

- **Dott GBFS** (Paris) : `free_bike_status` (véhicules géolocalisés) et
  `vehicle_types`. Flux public sans clé. Les `station_*` décrivent des points
  virtuels et ne sont pas utilisés comme stations physiques.
- **Open-Meteo** : météo actuelle de Paris, rattachée à chaque passage.

`data/sample.json` est un jeu **fictif** fourni avec le sujet. Toutes les
données affichées viennent des API réelles, via les bases et le backend.
Licences et conditions d'utilisation : [`docs/donnees.md`](docs/donnees.md#8-conditions-dutilisation).

## Sécurité

Aucun secret dans Git : mots de passe dans des Secrets Kubernetes générés
aléatoirement, jetons dans le coffre de Jenkins, `.env` ignoré (modèle :
`.env.example`). Détails : [`docs/installation.md`](docs/installation.md#8-sécurité).
