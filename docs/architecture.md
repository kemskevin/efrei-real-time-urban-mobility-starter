# Architecture technique

## 1. Vue d'ensemble

```mermaid
flowchart LR
  subgraph Sources["Sources publiques"]
    DOTT["Dott GBFS<br/>free_bike_status"]
    METEO["Open-Meteo<br/>météo de Paris"]
  end

  subgraph CI["vm-ci · 192.168.213.10"]
    GIT["Dépôt GitHub<br/>branche dev"] -->|pollSCM 2 min| JENKINS["Jenkins<br/>Jenkinsfile"]
    JENKINS -->|analyse + couverture| SONAR["SonarQube<br/>Quality Gate"]
    SONAR -->|webhook verdict| JENKINS
  end

  HUB[("Docker Hub<br/>drkems/mobility-*<br/>tag build-sha")]
  JENKINS -->|docker push| HUB
  JENKINS -->|ssh deploy + kubectl apply| K8S

  subgraph K8S["vm-k8s · 192.168.213.20 · K3s · namespace mobility"]
    ETL["CronJob etl<br/>toutes les 5 min"]
    PG[("PostgreSQL<br/>StatefulSet · PVC 2 Gi<br/>état courant + journal")]
    CASS[("Cassandra × 3<br/>StatefulSet · PVC 5 Gi × 3<br/>RF=3 · snapshots")]
    API["API FastAPI<br/>Deployment × 2<br/>:30800"]
    UI["Tableau de bord Streamlit<br/>Deployment × 2<br/>:30501"]
    ETL -->|upsert, 1 transaction| PG
    ETL -->|LOCAL_QUORUM, TTL 7 j| CASS
    API --> PG
    API --> CASS
    UI -->|HTTP JSON uniquement| API
  end

  subgraph MON["namespace monitoring"]
    PROM["Prometheus<br/>:30900"] --> GRAF["Grafana<br/>:30300"]
  end
  PROM -.->|/metrics| API
  PROM -.->|kube-state-metrics, cAdvisor, node-exporter| K8S

  DOTT --> ETL
  METEO --> ETL
  HUB -.->|image pull| K8S
```

Le schéma `architecture.png` de ce dossier est la vue **conceptuelle** fournie
avec le sujet. Le schéma ci-dessus décrit ce qui est **réellement déployé**.

## 2. Infrastructure

| Machine | Rôle | Système | Ressources |
|---|---|---|---|
| `vm-ci` (192.168.213.10) | Intégration continue : Jenkins 2.580 (natif), SonarQube Community + PostgreSQL 16 (Docker Compose), Docker 29 pour construire les images | Ubuntu 26.04 LTS ARM64 | 4 vCPU, 5 Go, 26 Go |
| `vm-k8s` (192.168.213.20) | Cluster Kubernetes **K3s** v1.37 à un nœud : application, bases, supervision | Ubuntu 26.04 LTS ARM64 | 4 vCPU, 9 Go, 30 Go |

Les deux VM tournent sous VMware Fusion (Mac Apple Silicon), sur le réseau NAT
`192.168.213.0/24`. La séparation CI / cluster reproduit la situation réelle :
Jenkins ne déploie pas « chez lui », il agit à distance par SSH avec un
utilisateur dédié (`deploy`), comme il le ferait sur un VPS.

Images Docker : `python:3.14-slim` en ARM64, construites sur `vm-ci` et
publiées sur Docker Hub :
- [drkems/mobility-backend](https://hub.docker.com/r/drkems/mobility-backend)
- [drkems/mobility-etl](https://hub.docker.com/r/drkems/mobility-etl)
- [drkems/mobility-frontend](https://hub.docker.com/r/drkems/mobility-frontend)

## 3. Flux de données

1. **Extraction** (`data_pipeline/extract.py`) : véhicules Dott (`free_bike_status`),
   types de véhicules, météo Open-Meteo. Jusqu'à 3 tentatives avec attente
   exponentielle sur les erreurs réseau. La météo est facultative : sans elle,
   le passage continue.
2. **Transformation** (`transform.py`) : contrôle des bornes et des types,
   suppression des doublons, conversions (batterie en %, autonomie en km),
   niveau de batterie (`critique` < 20 %, `faible` < 40 %, `correct`),
   disponibilité (*ni réservé ni désactivé*), âge de la donnée.
   Voir [`donnees.md`](donnees.md).
3. **Chargement** (`run.py`) : d'abord **Cassandra** (une ligne par véhicule
   et par snapshot, partition = heure), puis **PostgreSQL** dans **une seule
   transaction** : état courant (upsert + suppression des véhicules disparus)
   et ligne `ingestion_runs` avec le statut final (`success` / `partial` /
   `failed`). Voir [`stockage.md`](stockage.md).
4. **Exposition** : l'API FastAPI lit PostgreSQL (état courant, KPI,
   statistiques, historique par passage) et Cassandra (snapshots d'une heure).
   Voir [`api.md`](api.md).
5. **Présentation** : le tableau de bord Streamlit n'appelle **que** l'API.
   Voir [`dashboard.md`](dashboard.md).

Environ 5 100 véhicules sont ingérés toutes les 5 minutes, soit environ
1,5 million de lignes de snapshots par jour dans Cassandra, gardées 7 jours (TTL).

## 4. Pourquoi deux bases ?

| | PostgreSQL | Cassandra |
|---|---|---|
| Question | « Quel est l'état **maintenant** ? » | « Comment la flotte a-t-elle **évolué** ? » |
| Données | ~5 100 lignes (une par véhicule), réécrites à chaque passage | Croissance continue, une ligne par véhicule et par snapshot |
| Forces utilisées | Filtres libres, agrégats (`FILTER`, `width_bucket`), transaction, contraintes `CHECK` | Écritures massives, réplication RF=3, expiration automatique (TTL), lecture par partition |
| Haute disponibilité | 1 réplica (limite assumée) | 3 nœuds, tolère la perte d'un nœud en `QUORUM` |

## 5. Objets Kubernetes (`k8s/`)

| Fichier | Objets | Points clés |
|---|---|---|
| `00-namespace.yaml` | Namespace `mobility` | Isolation de l'application |
| `10-postgres.yaml` | Service, StatefulSet | PVC 2 Gi, sonde `pg_isready`, utilisateur 999, identifiants par Secret |
| `20-cassandra.yaml` | Service **headless**, StatefulSet 3 réplicas | PVC 5 Gi par pod, `nodetool drain` à l'arrêt, heap 512 Mo, limite 1,5 Gi |
| `30-backend.yaml` | Deployment 2 réplicas, Service NodePort 30800 | Rolling update `maxUnavailable: 0`, sondes liveness / readiness séparées |
| `40-etl-cronjob.yaml` | CronJob `*/5 * * * *` | `concurrencyPolicy: Forbid`, délai max 240 s, Jobs nettoyés après 1 h |
| `50-frontend.yaml` | Deployment 2 réplicas, Service NodePort 30501 | `sessionAffinity: ClientIP` (état Streamlit en mémoire du pod) |

Hors Git : le Secret `postgres-credentials` (namespace `mobility`) et le
Secret `grafana-admin` (namespace `monitoring`). Voir [`installation.md`](installation.md).

Choix communs : `enableServiceLinks: false` (voir incident dans
`stockage.md`), conteneurs non-root, requêtes et limites CPU / mémoire sur
chaque conteneur, annotation `change-cause` = tag du build (historique des
révisions lisible).

## 6. Exposition réseau

| Service | Port | Accès |
|---|---|---|
| Tableau de bord | 30501 | `http://192.168.213.20:30501` |
| API (+ Swagger `/docs`) | 30800 | `http://192.168.213.20:30800` |
| Grafana | 30300 | `http://192.168.213.20:30300` |
| Prometheus | 30900 | `http://192.168.213.20:30900` |
| PostgreSQL, Cassandra | — | Internes au cluster uniquement (ClusterIP / headless) |
| Jenkins | 8080 | `http://192.168.213.10:8080` |
| SonarQube | 9000 | `http://192.168.213.10:9000` |

Les bases ne sont jamais exposées hors du cluster. Seuls l'API, le tableau de
bord et la supervision le sont.

## 7. Limites connues

- **Un seul nœud Kubernetes** : les 3 nœuds Cassandra et les 2 réplicas des
  Deployments tournent sur la même VM. La réplication est réelle, mais elle ne
  protège pas d'une panne de la machine. Sur un vrai cluster, des règles
  d'anti-affinité répartiraient les pods.
- **Déploiement sur VM locale** et non sur un VPS : la chaîne (SSH, `kubectl`,
  NodePort) serait identique sur un VPS. Seule l'adresse `K8S_HOST` du
  Jenkinsfile changerait.
- **PostgreSQL sans réplica** : une panne interrompt les vues courantes
  (l'API passe en 503 et est retirée du Service), sans perte de données
  grâce au volume persistant.
- **Profil AppArmor `Unconfined`** pour le conteneur PostgreSQL, à cause d'une
  incompatibilité du noyau 7.0 de la VM (voir `stockage.md`). La correction
  propre, un profil AppArmor dédié, demande un accès administrateur au nœud.
- **Pas de TLS** sur les services exposés : acceptable sur le réseau privé
  des VM, pas en production (Ingress + certificats).
