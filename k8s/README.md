# Manifests Kubernetes (namespace `mobility`)

Appliqués par Jenkins (étape « Déploiement Kubernetes ») sur le cluster **K3s**
de `vm-k8s`. Les marqueurs `__DOCKERHUB_USER__` et `__IMAGE_TAG__` sont
remplacés dans une copie, jamais dans le dépôt.

| Fichier | Objets |
|---|---|
| `00-namespace.yaml` | Namespace `mobility` |
| `10-postgres.yaml` | StatefulSet PostgreSQL 17 (PVC 2 Gi), Service interne |
| `20-cassandra.yaml` | StatefulSet Cassandra 4.1 × 3 (PVC 5 Gi chacun), Service headless |
| `30-backend.yaml` | Deployment API × 2, probes liveness / readiness, Service NodePort 30800 |
| `40-etl-cronjob.yaml` | CronJob ETL toutes les 5 minutes |
| `50-frontend.yaml` | Deployment tableau de bord × 2, Service NodePort 30501 |

Le Secret `postgres-credentials` est créé à la main, hors Git :
[`docs/installation.md`](../docs/installation.md#secrets-de-lapplication-une-seule-fois-hors-git).
Architecture : [`docs/architecture.md`](../docs/architecture.md#5-objets-kubernetes-k8s).
Déploiement et rollback : [`docs/deploiement-rollback.md`](../docs/deploiement-rollback.md).
