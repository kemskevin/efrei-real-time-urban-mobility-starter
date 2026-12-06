# Documentation du projet

Ordre de lecture conseillé : de la donnée à la production.

| # | Document | Contenu |
|---|---|---|
| 1 | [`architecture.md`](architecture.md) | Architecture **réellement déployée** (schéma Mermaid), infrastructure, flux, réseau, limites |
| 2 | [`donnees.md`](donnees.md) | Sources Dott / Open-Meteo, observation, règles de transformation, disponibilité |
| 3 | [`stockage.md`](stockage.md) | PostgreSQL (état courant) et Cassandra (historique) : modèles, réplication, cohérence |
| 4 | [`api.md`](api.md) | API FastAPI : endpoints, filtres, codes de réponse, sondes |
| 5 | [`dashboard.md`](dashboard.md) | Tableau de bord Streamlit (option A) |
| 6 | [`tests-qualite.md`](tests-qualite.md) | Tests, couverture, SonarQube, Quality Gate |
| 7 | [`pipeline.md`](pipeline.md) | Pipeline Jenkins étape par étape, credentials |
| 8 | [`deploiement-rollback.md`](deploiement-rollback.md) | Traçabilité des versions, rolling update, rollback |
| 9 | [`cassandra-tests.md`](cassandra-tests.md) | Tests ONE / QUORUM / ALL avec nœuds arrêtés |
| 10 | [`monitoring.md`](monitoring.md) | Prometheus, Grafana, alertes |
| 11 | [`installation.md`](installation.md) | Reconstruire la plateforme, variables d'environnement, sécurité |
| — | [`preuves/`](preuves/README.md) | Captures et journaux de vérification, classés par livrable |
| — | [`video.md`](video.md) | Plan de la vidéo de démonstration |

`architecture.png` est le schéma **conceptuel** fourni avec le sujet ;
`architecture.md` décrit ce qui tourne réellement.
