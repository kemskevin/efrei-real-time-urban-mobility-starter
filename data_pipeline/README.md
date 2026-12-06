# Pipeline de données (ETL)

Exécuté toutes les 5 minutes par le CronJob `etl` (`k8s/40-etl-cronjob.yaml`),
ou à la main : `python -m data_pipeline.run`.

| Module | Rôle |
|---|---|
| `extract.py` | Appels Dott GBFS et Open-Meteo, tentatives avec attente exponentielle |
| `transform.py` | Validation, conversions (%, km), niveau de batterie, disponibilité, doublons |
| `load_postgres.py` | État courant + journal des passages, en une transaction |
| `load_cassandra.py` | Snapshots partitionnés par heure, `LOCAL_QUORUM`, TTL 7 jours |
| `loading.py` | Conversion des types pandas / numpy vers les pilotes |
| `run.py` | Orchestration, statut `success` / `partial` / `failed`, code retour |
| `config.py` | Configuration lue dans l'environnement |

Règles de transformation : [`docs/donnees.md`](../docs/donnees.md).
Stockage : [`docs/stockage.md`](../docs/stockage.md).
Variables : [`docs/installation.md`](../docs/installation.md#7-variables-denvironnement).
