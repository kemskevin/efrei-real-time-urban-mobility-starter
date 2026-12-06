# Tests, couverture et Quality Gate

## 1. Stratégie

Les tests s'exécutent **sans base de données ni réseau** : en quelques
secondes, dans Jenkins comme sur un poste. Chaque dépendance externe est
remplacée par un faux à la frontière du code :

| Dépendance réelle | Remplacée par | Où |
|---|---|---|
| API Dott / Open-Meteo | réponses HTTP simulées (`monkeypatch`) | `test_extract.py`, `test_dott_api.py`, `test_weather_api.py` |
| PostgreSQL / Cassandra (ETL) | fausses connexions qui enregistrent les requêtes | `test_load_postgres.py`, `test_load_cassandra.py`, `test_run.py` |
| Repositories (API) | `app.dependency_overrides` de FastAPI | `test_api_routes.py`, `test_api_health.py` |
| Pilotes de base (API) | fausses fabriques de pool / cluster | `test_backend_data.py` |
| API (tableau de bord) | faux `ApiClient._get` ; la page Streamlit est **réellement exécutée** (`streamlit.testing.AppTest`) | `test_frontend_app.py` |

Ce découpage est possible parce que le code isole les accès externes
(repository, client HTTP, loaders), ce qui est aussi une qualité d'architecture.

## 2. Inventaire (219 tests)

| Fichier | Tests | Couvre |
|---|---|---|
| `test_transform.py` | 35 | Règles métier : bornes, conversions, niveaux de batterie, disponibilité, doublons, données invalides |
| `test_extract.py` | 12 | Tentatives avec attente exponentielle, erreurs réseau, météo facultative |
| `test_loading.py` | 11 | Conversion des types pandas / numpy vers les pilotes |
| `test_load_postgres.py` | 9 | Requêtes, transaction, erreurs PostgreSQL |
| `test_load_cassandra.py` | 16 | Schéma, partition horaire, TTL, identifiants validés, écritures concurrentes, erreurs |
| `test_run.py` | 18 | Orchestration : statuts `success` / `partial` / `failed`, ordre de chargement, code retour |
| `test_api_routes.py` | 24 | Tous les endpoints, filtres, pagination, 404 / 422 / 503 |
| `test_api_health.py` | 7 | Liveness, readiness (`ok` / `degraded` / `unavailable`), version, OpenAPI |
| `test_api_metrics.py` | 10 | Métriques Prometheus : routes, erreurs 5xx, état des bases, dernier passage |
| `test_backend_data.py` | 19 | Repositories (SQL / CQL), pool PostgreSQL, session Cassandra, pannes |
| `test_frontend_logic.py` | 31 | Filtres envoyés à l'API, seuils et couleurs, fraîcheur, mise en forme |
| `test_frontend_client.py` | 11 | Client HTTP : pagination, erreurs lisibles, API injoignable |
| `test_frontend_app.py` | 11 | Page complète : 8 KPI, 7 graphiques, carte, cas « < 20 % », API en panne, mode dégradé |
| `test_dott_api.py`, `test_weather_api.py` | 5 | Clients du starter |

```bash
pytest --cov --cov-report=xml:coverage.xml --cov-report=term --junitxml=reports/junit.xml
```

## 3. Couverture

| Périmètre | Couverture |
|---|---|
| `backend/` (API) | **100 %** |
| `data_pipeline/` (ETL) | **100 %** |
| `frontend/` (tableau de bord) | **100 %** |
| `starter/api/` (clients fournis) | 69–79 % |
| **Total mesuré dans SonarQube** | **≈ 98 %** (seuil exigé : 80 %) |

Configuration :
- `.coveragerc` : une seule racine (`source = .`) et des chemins relatifs, que
  SonarQube retrouve sans ambiguïté. Les tests, l'environnement virtuel et
  `scripts/` (scripts d'exploration et de tests manuels) ne sont pas mesurés.
- `sonar-project.properties` : `sonar.coverage.exclusions=starter/main.py`.
  C'est le programme de démonstration du starter, que le pipeline n'utilise
  pas. Il reste **analysé** (bugs, failles), il n'est seulement pas compté
  dans la couverture.

## 4. Analyse SonarQube

| Réglage | Valeur |
|---|---|
| Projet | `urban-mobility` |
| Code analysé | `backend`, `data_pipeline`, `starter`, `frontend` |
| Code de test | `tests` |
| Version de Python | 3.14 |
| Exclus de l'analyse | `__pycache__`, Dockerfiles, `requirements*.txt` |
| Version de l'analyse | tag du build (`-Dsonar.projectVersion=$IMAGE_TAG`) : l'onglet *Activity* relie chaque analyse à un build |

### Quality Gate « Mobility QG »

Évalué sur le **nouveau code** (depuis la version précédente), en plus de la
couverture globale suivie dans le tableau de bord :

| Condition | Échec si |
|---|---|
| Couverture du nouveau code | < 80 % |
| Lignes dupliquées (nouveau code) | > 3 % |
| Nouveaux problèmes | > 0 |
| Security Hotspots revus | < 100 % |
| Notes fiabilité / sécurité / maintenabilité | pire que A |

« Nouveaux problèmes > 0 » est plus strict que le minimum demandé : tout
problème signalé doit être corrigé (ou justifié) avant de pouvoir déployer.

### Exemple de blocage réel

Le build #13 a été **arrêté à l'étape Quality Gate** (`preuves/03-jenkins-qg-bloque.png`) :
- 18 champs `Optional` sans valeur par défaut explicite dans les modèles Pydantic ;
- un nettoyage après `yield` qui pouvait être sauté (cycle de vie de l'API).

Corrections : valeurs par défaut explicites, `try/finally` autour du `yield`.
Le build suivant est passé et a déployé. La version en production n'a pas
changé entre-temps.

### Bonnes pratiques appliquées pour rester au vert

- Requêtes SQL à **texte fixe** avec paramètres : pas de SQL construit par
  concaténation, ce qui serait un Security Hotspot.
- Pas d'URL `http://` codée en dur hors `localhost` dans le code source (les
  adresses viennent de l'environnement).
- Fonctions courtes, modules à responsabilité unique, pas de code dupliqué
  (boucle `IMAGES` dans le Jenkinsfile, filtres SQL communs, logique du
  tableau de bord séparée de l'affichage).

## 5. Preuves

| Capture | Contenu |
|---|---|
| `preuves/04-jenkins-tests.png` | Résultats des tests publiés dans Jenkins |
| `preuves/05-sonarqube-overview.png` | Tableau de bord SonarQube : Quality Gate *Passed*, couverture |
| `preuves/06-sonarqube-qg-conditions.png` | Conditions de « Mobility QG » |
| `preuves/07-sonarqube-activity.png` | Historique des analyses, une par build |
| `preuves/03-jenkins-qg-bloque.png` | Pipeline arrêté par le Quality Gate |
