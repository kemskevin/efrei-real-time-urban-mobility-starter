# API FastAPI

Swagger : `http://192.168.213.20:30800/docs`. Lancement local :
`uvicorn backend.app.main:app --reload`.

| Fichier | Rôle |
|---|---|
| `app/main.py` | Application, cycle de vie (connexions), middleware de métriques, `/metrics` |
| `app/routers/` | Routes : `health`, `vehicles`, `stats`, `history` |
| `app/repository.py` | Requêtes SQL / CQL à texte fixe et paramètres liés |
| `app/database.py` | Pool PostgreSQL, session Cassandra (`LOCAL_QUORUM`) |
| `app/schemas.py` | Modèles Pydantic des réponses |
| `app/metrics.py` | Métriques Prometheus (requêtes, latence, état des bases, dernier passage) |
| `app/config.py`, `app/dependencies.py` | Configuration et injection de dépendances |

Endpoints et codes de réponse : [`docs/api.md`](../docs/api.md).
Métriques : [`docs/monitoring.md`](../docs/monitoring.md).
