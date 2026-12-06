# Monitoring technique : Prometheus et Grafana

| Outil | URL | Rôle |
|---|---|---|
| Grafana | `http://192.168.213.20:30300` → *Supervision Mobility* | Tableau de bord de supervision |
| Prometheus | `http://192.168.213.20:30900` | Collecte, stockage (3 jours), évaluation des alertes |

Installation et fichiers : [`monitoring/README.md`](../monitoring/README.md).
Preuves : [`preuves/19-monitoring-verification.txt`](preuves/19-monitoring-verification.txt).

## 1. Tableau de bord métier ou supervision technique ?

| | Tableau de bord **métier** (Streamlit, :30501) | Supervision **technique** (Grafana, :30300) |
|---|---|---|
| Public | Opérateur de la flotte | Équipe d'exploitation (ops / DevOps) |
| Question | « Quels véhicules recharger ? Où sont-ils ? » | « L'application fonctionne-t-elle, et va-t-elle continuer ? » |
| Données | Véhicules, batterie, autonomie (PostgreSQL / Cassandra via l'API) | Pods, requêtes HTTP, latence, mémoire, CPU, état du pipeline (Prometheus) |
| Exemple d'alerte | 534 véhicules sous 20 % | Un nœud Cassandra ne répond plus |

Les deux se complètent : si le tableau de bord métier affiche des données
anciennes, Grafana dit pourquoi (pipeline en échec, Cassandra en panne, pod
redémarré en boucle…).

## 2. Architecture

```
            ┌───────────── namespace monitoring ─────────────┐
            │  Prometheus ──(lit toutes les 30 s)──► cibles   │
  Grafana ◄─┤      ▲  règles d'alerte (PrometheusRule)         │
            │  Prometheus Operator : transforme ServiceMonitor │
            │  et PrometheusRule en configuration Prometheus   │
            └────────────────────────────────────────────────┘
 cibles :  API /metrics (2 pods) · kube-state-metrics (état des objets K8s)
           kubelet / cAdvisor (CPU, mémoire par conteneur) · node-exporter (machine)
```

- **Modèle « pull »** : Prometheus va lire `/metrics` sur chaque cible. Une
  cible qui ne répond pas devient `up = 0` : l'absence de réponse est
  elle-même une information. En mode « push », un service en panne se tairait,
  tout simplement.
- **ServiceMonitor** (`monitoring/servicemonitor-backend.yaml`) : on ne liste
  pas les IP des pods. On déclare « les pods derrière le Service `backend`,
  port `http`, chemin `/metrics` ». L'opérateur suit les pods à mesure qu'ils
  sont recréés (rolling update, panne).
- Stack installée avec le chart officiel `kube-prometheus-stack` (version
  figée 94.5.0). Valeurs versionnées dans `monitoring/values.yaml`, tableau de
  bord et alertes versionnés et appliqués par `kubectl apply -k monitoring/`.

## 3. Métriques de l'API (`backend/app/metrics.py`)

| Métrique | Type | Contenu |
|---|---|---|
| `http_requests_total{method, handler, status}` | Counter | Requêtes par route et par classe de code (`2xx`, `4xx`, `5xx`) |
| `http_request_duration_seconds{method, handler}` | Histogram | Durée de traitement (p50 / p95 / p99 calculés par Prometheus) |
| `mobility_dependency_up{dependency}` | Gauge | 1 si PostgreSQL / Cassandra répond au contrôle de `/api/health` |
| `mobility_last_ingestion_timestamp_seconds` | Gauge | Date du dernier passage du pipeline |
| `mobility_last_success_timestamp_seconds` | Gauge | Date du dernier passage **réussi** |
| `mobility_last_ingestion_status{status}` | Gauge | 1 pour le statut courant (`success`, `partial`, `failed`) |
| `mobility_last_ingestion_vehicles` / `…_snapshots_written` | Gauge | Volumes du dernier passage |

Choix de conception :
- `handler` est le **modèle** de route (`/api/vehicles/{vehicle_id}`), pas
  l'URL réelle. Sinon, chaque identifiant de véhicule créerait une nouvelle
  série et ferait exploser la mémoire de Prometheus (problème de *cardinalité*).
- Les métriques du pipeline sont lues dans `ingestion_runs` **au moment de la
  collecte** (collecteur personnalisé). L'ETL est un CronJob qui s'arrête après
  chaque passage : il ne peut pas exposer de `/metrics` lui-même.
- Le contrôle Cassandra de `/api/health` lit maintenant une partition du
  keyspace au niveau `LOCAL_QUORUM`. Avant, il lisait `system.local`, qui
  répondait même avec un seul nœud sur trois (limite relevée au scénario 4 de
  [`cassandra-tests.md`](cassandra-tests.md)).
- Toutes ces métriques sont testées (`tests/test_api_metrics.py`).

## 4. Tableau de bord « Supervision Mobility » (25 panneaux)

| Ligne | Panneaux | Permet d'identifier |
|---|---|---|
| **Disponibilité des services** | Pods prêts de l'API (x/2) et du tableau de bord (x/2), nœuds Cassandra prêts (x/3), PostgreSQL prêt, bases vues par l'API, pods non prêts | **un pod indisponible**, **une instance Cassandra non joignable** |
| **Pipeline de données** | Ancienneté de la dernière ingestion (orange > 10 min, rouge > 15 min), dernier passage réussi, véhicules, snapshots écrits dans Cassandra | ETL arrêté ou dégradé |
| **API** | Requêtes/s par route, taux d'erreurs 4xx / 5xx, latence p50 / p95 / p99 | Erreurs, lenteur |
| **Ressources** | CPU et mémoire par pod, **mémoire utilisée / limite** (rouge > 90 %), CPU / mémoire / disque de la machine, redémarrages | **une dégradation des ressources** (fuite mémoire avant OOMKill, saturation de la VM) |
| **Cassandra** | Nœuds prêts / demandés dans le temps, mémoire de chaque nœud | Historique des pannes |

Requêtes PromQL représentatives :

```promql
kube_statefulset_status_replicas_ready{namespace="mobility", statefulset="cassandra"}
time() - max(mobility_last_ingestion_timestamp_seconds)
histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{namespace="mobility"}[5m])))
max by (pod) (container_memory_working_set_bytes{namespace="mobility", container!=""})
  / max by (pod) (kube_pod_container_resource_limits{namespace="mobility", resource="memory"})
```

Chaque requête du tableau de bord a été exécutée sur Prometheus après
déploiement : toutes renvoient des données (preuve, section 3).

## 5. Alertes (`monitoring/alerts.yaml`)

| Alerte | Condition | Gravité |
|---|---|---|
| `ApiIndisponible` | aucun pod de l'API disponible (1 min) | critique |
| `PodNonPret` | pod en cours d'exécution mais pas prêt (5 min) | avertissement |
| `CassandraNoeudIndisponible` | moins de 3 nœuds prêts (1 min) : `ALL` impossible | avertissement |
| `CassandraQuorumPerdu` | moins de 2 nœuds prêts : `QUORUM` impossible | critique |
| `BaseInjoignableDepuisApi` | `mobility_dependency_up = 0` (2 min) | critique |
| `IngestionEnRetard` | aucun passage réussi depuis 15 min | avertissement |
| `IngestionDegradee` | dernier passage `partial` ou `failed` (10 min) | avertissement |
| `ErreursApi` | plus de 5 % de réponses 5xx (5 min) | avertissement |
| `RedemarragesFrequents` | plus de 3 redémarrages en 1 h | avertissement |
| `MemoireProcheLimite` | plus de 90 % de la limite mémoire (10 min) | avertissement |
| `NoeudMemoireFaible` | moins de 10 % de mémoire libre sur la machine | avertissement |

La durée `for:` évite les fausses alertes : un pod qui redémarre en 20 s pendant
un rolling update ne doit pas réveiller l'astreinte. Alertmanager (envoi par
mail / Slack) n'est pas déployé : les alertes sont visibles dans Prometheus
(*Alerts*) et dans Grafana. Le chart ajoute aussi ses propres règles
Kubernetes, par exemple `KubeJobFailed`.

## 6. Démonstration : panne Cassandra vue par la supervision

Exécutée le 2026-12-06 (preuve complète, section « Panne Cassandra ») :

| Moment | Nœuds Cassandra prêts | `mobility_dependency_up{cassandra}` | `/api/health` | Alertes |
|---|---|---|---|---|
| 20:43 état initial | 3 | 1 | `ok` | aucune |
| 20:45 `scale --replicas=2` | **2** | 1 (QUORUM encore possible) | `ok` | `CassandraNoeudIndisponible` **firing** |
| 20:48 `scale --replicas=1` | **1** | **0** | **`degraded`** | + `CassandraQuorumPerdu` **firing**, `BaseInjoignableDepuisApi` pending |
| 20:50 `scale --replicas=3` | 3 | 1 | `ok` | aucune (résolues) |

Interprétation : la supervision distingue les deux niveaux de gravité vus dans
les tests de cohérence. Avec 2 nœuds, le service est intact mais la redondance
est perdue : avertissement. Avec 1 nœud, l'historique est réellement
indisponible : critique, et l'API se déclare `degraded`. Pendant cette
minute, les 503 de `/api/history/snapshots` apparaissent dans le taux d'erreurs
5xx (≈ 0,9 % sur 5 min).

Autre détection réelle : `KubeJobFailed` s'est déclenchée sur le CronJob ETL
de 20:00, lancé pendant les tests Cassandra. Ce passage s'est terminé en
`partial`, et l'ETL sort alors en code 1 pour que Kubernetes marque le Job en
échec. C'est voulu : un passage dégradé doit être visible.

## 7. Incident d'installation

Première tentative : installation par le contrôleur Helm intégré à K3s (objet
`HelmChart`, entièrement déclaratif). Le Job d'installation échouait sur
`lookup prometheus-community.github.io … no such host`, alors que le DNS
fonctionnait dans les autres pods.

Diagnostic : avec la même image, `nslookup` résolvait le nom mais `helm`
(résolveur Go) échouait. Cela n'arrivait qu'avec le profil restreint du Job
(non-root, système de fichiers en lecture seule, seccomp). Un pod root
identique fonctionnait. C'est la même famille de problème que l'incident
AppArmor de PostgreSQL (noyau 7.0 de la VM, voir `stockage.md`).

Solution retenue : `helm upgrade --install` lancé depuis vm-k8s, dont le DNS
fonctionne, avec les valeurs versionnées dans `monitoring/values.yaml`. Le
résultat est identique et reste reproductible.

## 8. Limites et pistes

- Prometheus et Grafana sont exposés en NodePort sans TLS. Acceptable sur le
  réseau privé des VM, pas en production (Ingress + TLS + authentification).
- Pas de métriques internes Cassandra (latences de lecture/écriture, compactions,
  indices en attente). Piste : un exportateur JMX en sidecar des pods Cassandra.
- Pas d'Alertmanager : en production, il enverrait les alertes critiques à la personne d'astreinte.
- La supervision tourne sur le même cluster que l'application : si la VM
  tombe, la supervision tombe avec elle. En production, la supervision
  externe ou un « dead man's switch » couvre ce cas.
