# Stockage : PostgreSQL et Cassandra

## 1. Rôle de chaque base

| | PostgreSQL | Cassandra |
|---|---|---|
| Contenu | **État courant** de la flotte (dernière position, batterie… de chaque véhicule) + **journal** des passages du pipeline | **Historique** : un instantané de chaque véhicule à chaque passage |
| Volume | ≈ 5 000 lignes (`vehicles_current`) + 1 ligne / 5 min (`ingestion_runs`) | ≈ 60 000 lignes / heure, ≈ 1,45 million / jour (×3 avec RF=3) |
| Requêtes | Filtres combinés (batterie < 20 %, disponible, type…), agrégats (KPI), tri | Lecture d'une **période** (« tous les véhicules entre 14 h et 15 h ») |
| Pourquoi ce choix | Relationnel : contraintes (`CHECK`, clé étrangère), index, `UPSERT`, transactions | Écritures massives et rapides, réplication sur plusieurs nœuds, expiration automatique (TTL) |
| Déploiement | StatefulSet 1 réplica + volume persistant 2 Gi | StatefulSet **3 nœuds** + un volume persistant 5 Gi par nœud |

Les deux bases ne se répliquent **pas** entre elles : c'est le pipeline ETL qui
alimente explicitement l'une et l'autre à chaque passage.

## 2. Schéma PostgreSQL (`database/postgres/schema.sql`)

### `ingestion_runs` : une ligne par passage du pipeline

`run_id`, `ingested_at`, `status` (`success` / `partial` / `failed`), `error`,
compteurs (`received`, `vehicle_count`, `rejected`, `duplicates_removed`,
`available_count`, `critical_count`), moyennes (`avg_battery`, `avg_range_km`),
météo (`weather_time`, `temperature_c`, `humidity_pct`, `precipitation_mm`,
`wind_kmh`), `snapshots_written` (lignes écrites dans Cassandra), `duration_s`.

Sert à : la date et le statut de la dernière ingestion, les courbes d'évolution
(batterie moyenne, nombre de véhicules critiques) et le suivi des pannes.
Index sur `ingested_at DESC` (requête « dernier passage », historique par période).

### `vehicles_current` : un véhicule = une ligne

Clé primaire `vehicle_id` ; colonnes issues de la transformation (voir
`docs/donnees.md`, § 5.1) ; `run_id` = passage qui a écrit la ligne (clé
étrangère vers `ingestion_runs`).
Contraintes : `battery_pct` entre 0 et 100, `range_km` ≥ 0, booléens non nuls.
Index sur `battery_pct` et `is_available` (filtres du tableau de bord).

### Alimentation (une transaction par passage)

1. `CREATE TABLE IF NOT EXISTS …` (le schéma se crée tout seul au premier passage) ;
2. `INSERT INTO ingestion_runs … RETURNING run_id` ;
3. `INSERT INTO vehicles_current … ON CONFLICT (vehicle_id) DO UPDATE` (**upsert**) ;
4. `DELETE FROM vehicles_current WHERE run_id <> <passage courant>` : retire les
   véhicules absents du dernier flux.

Tout est dans **une seule transaction** : en cas d'erreur, rien n'est écrit
(rollback) et le tableau de bord continue d'afficher l'état précédent, cohérent.
Si le flux est vide ou si l'extraction a échoué, seule la ligne `ingestion_runs`
est écrite : on ne vide pas l'état courant sur une anomalie.

## 3. Schéma Cassandra (`database/cassandra/schema.cql`)

```sql
CREATE KEYSPACE IF NOT EXISTS mobility
    WITH replication = {'class': 'NetworkTopologyStrategy', 'dc1': 3};

CREATE TABLE IF NOT EXISTS mobility.vehicle_snapshots (
    bucket_hour text, snapshot_ts timestamp, vehicle_id text,
    vehicle_type text, lat double, lon double, battery_pct float, range_km float,
    is_disabled boolean, is_reserved boolean, is_available boolean,
    battery_level text, last_reported timestamp,
    PRIMARY KEY ((bucket_hour), snapshot_ts, vehicle_id)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC, vehicle_id ASC)
   AND default_time_to_live = 604800;
```

### Modéliser à partir de la requête

En Cassandra, on ne fait ni jointure ni filtre libre : la table est conçue pour
la requête qu'elle doit servir, ici « les snapshots d'une période ».

- **Clé de partition `bucket_hour`** (`'2026-12-06T14'`) : toutes les lignes
  d'une même heure sont stockées ensemble, sur les mêmes 3 nœuds. Lire une heure
  = lire **une** partition. Une partition par heure contient ≈ 60 000 lignes :
  une partition par jour en contiendrait ≈ 1,45 million (trop gros, déséquilibré).
- **Clés de clustering `snapshot_ts DESC, vehicle_id`** : tri à l'intérieur de
  la partition (le plus récent en premier) et unicité d'une ligne
  (un véhicule n'apparaît qu'une fois par snapshot).
- **TTL de 7 jours** (`default_time_to_live`) : les lignes expirent seules ;
  la taille des volumes reste bornée sans tâche de purge.

Requête type :

```sql
SELECT * FROM mobility.vehicle_snapshots
 WHERE bucket_hour = '2026-12-06T14'
   AND snapshot_ts >= '2026-12-06 14:00:00+0000' AND snapshot_ts < '2026-12-06 14:30:00+0000';
```

### Réplication et cohérence

- **RF = 3** (`CASSANDRA_RF`) : chaque ligne existe sur les 3 nœuds.
  En local, sur un nœud unique, on utilise RF = 1.
- Écritures en **`LOCAL_QUORUM`** (`CASSANDRA_WRITE_CONSISTENCY`) : 2 réplicas
  sur 3 doivent confirmer. L'écriture réussit avec un nœud en panne, et une
  lecture en `QUORUM` voit toujours la dernière écriture (2 + 2 > 3).
- Le keyspace est créé avec le RF configuré au **premier** passage ; pour le
  changer ensuite : `ALTER KEYSPACE mobility WITH replication = {...}` puis
  `nodetool repair`.

Les tests de panne (ONE / QUORUM / ALL avec 1 ou 2 nœuds arrêtés) sont décrits
et commentés dans [`docs/cassandra-tests.md`](cassandra-tests.md).

### Écriture

Requête **préparée** (analysée une seule fois par Cassandra) et envoi en
parallèle (`execute_concurrent_with_args`, 64 requêtes simultanées) : ≈ 5 000
lignes par passage. Le pilote est configuré `TokenAware` : chaque écriture est
envoyée directement à un nœud qui possède la partition.

## 4. Statut d'un passage

L'ETL écrit **d'abord dans Cassandra, puis dans PostgreSQL**, pour que la ligne
`ingestion_runs` enregistre le statut final :

| Cas | Statut | État courant (PostgreSQL) | Historique (Cassandra) | Code retour |
|---|---|---|---|---|
| Tout fonctionne | `success` | mis à jour | écrit | 0 |
| Cassandra indisponible | `partial` | mis à jour | non écrit (erreur journalisée) | 1 |
| API Dott indisponible | `failed` | inchangé | non écrit | 1 |
| PostgreSQL indisponible | `failed` | inchangé | écrit si Cassandra disponible | 1 |

Le code retour 1 fait apparaître le Job en échec dans Kubernetes
(`kubectl -n mobility get jobs`), ce qui permet de détecter la panne.

## 5. Exploitation (sur vm-k8s)

### Secret des identifiants (une seule fois, hors Git)

```bash
kubectl -n mobility create secret generic postgres-credentials \
  --from-literal=POSTGRES_USER=mobility \
  --from-literal=POSTGRES_DB=mobility \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)"
```

Le mot de passe est généré aléatoirement, n'est jamais affiché ni commité ; le
StatefulSet PostgreSQL et le CronJob ETL le lisent via `envFrom: secretRef`.

### Vérifications

```bash
# Bases prêtes, cluster Cassandra à 3 nœuds « UN » (Up / Normal)
kubectl -n mobility get pods,pvc
kubectl -n mobility exec cassandra-0 -- nodetool status

# Lancer un passage sans attendre le CronJob
kubectl -n mobility create job --from=cronjob/etl etl-manuel
kubectl -n mobility logs -f job/etl-manuel

# Contenu de PostgreSQL
kubectl -n mobility exec postgres-0 -- sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "SELECT run_id, ingested_at, status, vehicle_count, snapshots_written FROM ingestion_runs ORDER BY run_id DESC LIMIT 5"'

# Contenu de Cassandra (partition de l'heure courante, en UTC)
kubectl -n mobility exec cassandra-0 -- cqlsh -e \
  "SELECT count(*) FROM mobility.vehicle_snapshots WHERE bucket_hour = '$(date -u +%Y-%m-%dT%H)'"
```

### Preuve de fonctionnement

`docs/preuves/15-stockage-verification.txt` : pods et volumes, `nodetool status`
(3 nœuds `UN`, 100 % des données chacun avec RF=3), log d'un passage déclenché
par le CronJob, journal `ingestion_runs`, état courant par niveau de batterie,
nombre de lignes par snapshot lu en `QUORUM`, et `nodetool getendpoints` montrant
que la partition de l'heure est détenue par les 3 nœuds.

### Incident rencontré au premier déploiement

**Symptôme** : `postgres-0` et `cassandra-0` jamais prêts, redémarrés en boucle
par la liveness probe ; `kubectl logs` vide ; `kubectl top pods` : 1 CPU entier
consommé pour 1 Mi de mémoire.

**Diagnostic, en deux temps :**

1. `kubectl exec … -- ps` montrait un seul processus,
   `gosu postgres docker-entrypoint.sh …`, bloqué à 100 % CPU. `gosu` sert aux
   images officielles à passer de root à l'utilisateur de la base.
   → Correction : lancer les conteneurs directement sous l'utilisateur de la base
   (`securityContext: runAsUser: 999`, `runAsGroup: 999`, `fsGroup: 999`) ; le
   script d'entrée saute alors `gosu`, et plus aucune base ne tourne en root.
   Cassandra a démarré ; PostgreSQL non.
2. Les logs PostgreSQL indiquaient `could not signal for checkpoint: Permission
   denied`, et le journal du noyau (`journalctl -k`) :
   `apparmor="DENIED" operation="signal" profile="cri-containerd.apparmor.d"
   … peer="cri-containerd.apparmor.d//&unconfined"`.
   Le profil AppArmor que containerd (K3s) applique aux conteneurs autorise les
   signaux entre processus d'un même conteneur, mais sur ce noyau (Linux 7.0,
   AppArmor 5) les processus portent une étiquette « empilée » que la règle ne
   reconnaît pas : **tous les signaux internes au conteneur sont refusés**.
   PostgreSQL (un processus par connexion, piloté par signaux) ne peut pas
   fonctionner ; `gosu` (écrit en Go, qui utilise des signaux internes) bouclait
   pour la même raison. Cassandra (un seul processus Java) n'est pas concerné.

**Correction retenue** : profil AppArmor levé pour le **seul** conteneur
PostgreSQL (`appArmorProfile: Unconfined`), qui reste non-root et sans
élévation de privilèges (`allowPrivilegeEscalation: false`). Le volume, laissé
incohérent par les redémarrages (base encore vide), a été recréé.

**Correction propre, à faire avec un accès root à vm-k8s** : charger un profil
AppArmor dérivé de celui de containerd, avec une règle de signal acceptant
l'étiquette empilée, et le référencer (`appArmorProfile: type: Localhost`) au
lieu de `Unconfined`.

### Incident : `POSTGRES_PORT=tcp://…` au premier passage du CronJob

**Symptôme** : `ValueError: invalid literal for int() with base 10:
'tcp://10.43.211.213:5432'` au chargement de la configuration.

**Cause** : par défaut, Kubernetes injecte dans chaque pod des variables
« docker links » pour chaque Service du namespace (`<SERVICE>_PORT`,
`<SERVICE>_SERVICE_HOST`…). Le Service s'appelant `postgres`, il crée
`POSTGRES_PORT=tcp://<ip>:5432`, qui écrase notre variable de configuration.

**Correction** : `enableServiceLinks: false` dans le pod du CronJob (la
découverte se fait par DNS, `postgres` / `cassandra-N.cassandra`) et
`POSTGRES_PORT: "5432"` explicite.

### Limites connues

- Sur un K3s mono-nœud, les 3 nœuds Cassandra sont 3 processus distincts (3 JVM,
  3 volumes, 3 adresses) sur **la même machine** : la réplication est réelle au
  niveau Cassandra, mais une panne de la VM arrête tout. En production, on les
  répartirait sur 3 machines (règle d'anti-affinité).
- PostgreSQL a un seul réplica : pas de haute disponibilité (une réplique en
  lecture ou un opérateur comme CloudNativePG serait l'étape suivante).
- Classe de stockage `local-path` avec `reclaimPolicy: Delete` : supprimer un
  PVC supprime ses données.
