# Cassandra : réplication RF=3 et tests de cohérence

Tests **réellement exécutés** le 2026-12-06 (20:04 → 20:12 UTC) sur le cluster
Kubernetes de `vm-k8s`, par le script
[`scripts/cassandra_consistency_tests.sh`](../scripts/cassandra_consistency_tests.sh).
Journal brut complet : [`preuves/18-cassandra-tests.txt`](preuves/18-cassandra-tests.txt)
(commandes, sorties de `nodetool`, messages d'erreur exacts).

## 1. Configuration

| Élément | Valeur | Où |
|---|---|---|
| Déploiement | StatefulSet `cassandra`, **3 réplicas** (`cassandra-0/1/2`), Cassandra 4.1 | `k8s/20-cassandra.yaml` |
| Stockage | Un volume persistant de 5 Gi **par pod** (`volumeClaimTemplates`) | idem |
| Découverte | Service **headless** `cassandra` (`clusterIP: None`) : chaque pod a un nom DNS stable `cassandra-N.cassandra` ; seed = `cassandra-0` (premier nœud, par lequel les autres rejoignent le cluster) | idem |
| Keyspace | `CREATE KEYSPACE mobility WITH replication = {'class': 'NetworkTopologyStrategy', 'dc1': '3'}` | `database/cassandra/schema.cql` |
| Topologie | 1 datacenter `dc1`, 1 rack, 16 tokens virtuels par nœud | `nodetool status` |

Vérification avec les outils Cassandra (début du journal) :

```
$ nodetool status mobility
--  Address     Load      Tokens  Owns (effective)  Host ID                               Rack
UN  10.42.0.88  5.64 MiB  16      100.0%            f3905b61-…  rack1
UN  10.42.0.91  5.81 MiB  16      100.0%            f3236820-…  rack1
UN  10.42.0.41  4.99 MiB  16      100.0%            1cd85c73-…  rack1

$ nodetool getendpoints mobility cl_test s1-one-2004
10.42.0.41
10.42.0.91
10.42.0.88
```

`Owns (effective) = 100 %` pour chaque nœud et `getendpoints` renvoie 3 adresses :
avec RF=3 sur 3 nœuds, **chaque nœud possède une copie de chaque ligne**.

## 2. RF et niveau de cohérence : deux notions distinctes

- **Facteur de réplication (RF)** : *combien de copies* de chaque donnée existent.
  Propriété du keyspace, fixée une fois (ici 3).
- **Niveau de cohérence (CL)** : *combien de réplicas doivent répondre* pour
  qu'**une** requête réussisse. Choisi à chaque requête par le client.

| CL | Réponses requises (RF=3) | Panne tolérée |
|---|---|---|
| `ONE` | 1 | 2 nœuds |
| `QUORUM` | 2 (majorité : ⌊3/2⌋ + 1) | 1 nœud |
| `ALL` | 3 | aucune |

**Règle R + W > RF** : si le nombre de réplicas lus (R) plus le nombre de
réplicas écrits (W) dépasse RF, les deux ensembles ont au moins un réplica en
commun, et la lecture voit forcément la dernière écriture.
`QUORUM` + `QUORUM` : 2 + 2 = 4 > 3 ✔. `ONE` + `ONE` : 1 + 1 = 2 ≤ 3 ✘.

## 3. Protocole

- Table de test dédiée : `mobility.cl_test (id text PRIMARY KEY, value text, written_at timestamp)`.
  Chaque opération lit aussi `writetime(value)` (horodatage de l'écriture, en µs).
- Requêtes passées avec `cqlsh` dans un pod (`CONSISTENCY <niveau>; <requête>`).
- **Panne d'un nœud** : `kubectl scale statefulset cassandra --replicas=N`.
  Un `kubectl delete pod` ne suffit pas : le StatefulSet recrée le pod
  immédiatement. Réduire le nombre de réplicas arrête les pods de plus haut
  numéro (`cassandra-2`, puis `cassandra-1`). Au retour, chaque pod retrouve
  **son** volume, et donc ses données.
- **Lecture locale forcée** (scénarios 3 et 5) : `nodetool disablegossip` sur
  cassandra-0 et cassandra-1. cassandra-2 les voit alors `DN`, et une lecture en
  `ONE` qu'il coordonne ne peut lire que sa copie locale.
- Le script remet **toujours** le cluster à 3 nœuds, gossip et hinted handoff
  actifs, même s'il est interrompu (`trap EXIT`).

## 4. Résultats

### Scénario 1 — cluster sain (3 nœuds UN)

| Opération | CL | Résultat |
|---|---|---|
| Écriture puis lecture `s1-one` | ONE | ✔ / ✔ `v1` |
| Écriture puis lecture `s1-quorum` | QUORUM | ✔ / ✔ `v1` |
| Écriture puis lecture `s1-all` | ALL | ✔ / ✔ `v1` |

**Interprétation** : avec 3 réplicas vivants, tous les niveaux sont
satisfaisables. La seule différence est la latence : `ALL` attend le réplica le
plus lent.

### Scénario 2 — un nœud indisponible (cassandra-2 `DN`, 2 nœuds UN)

| Opération | CL | Résultat |
|---|---|---|
| Écriture puis lecture `s2-one` | ONE | ✔ / ✔ |
| Écriture puis lecture `s2-quorum` | QUORUM | ✔ / ✔ |
| Écriture `s2-all` | ALL | ✘ `Unavailable: Cannot achieve consistency level ALL` (`required_replicas: 3, alive_replicas: 2`) |
| Lecture `s2-all` | ALL | ✘ même erreur |
| Lecture de `s1-all`, écrite **avant** la panne | ALL | ✘ même erreur |

**Interprétation** : `QUORUM` (2 sur 3) tolère la perte d'un nœud. `ALL`
échoue **immédiatement** : le coordinateur sait par le gossip qu'un réplica est
`DN`, il refuse la requête sans attendre de timeout (`Unavailable`, pas
`Timeout`). Une donnée ancienne, présente sur les 2 nœuds vivants, n'est pas
non plus lisible en `ALL` : le niveau porte sur le nombre de réplicas qui
répondent, pas sur l'existence de la donnée.

### Scénario 3 — retour du nœud

Pendant la panne du scénario 2, la ligne `s3-pendant-panne` a été écrite en
`ONE` : cassandra-2 ne l'a donc pas reçue.

| Étape | Résultat |
|---|---|
| `kubectl scale … --replicas=3` | cassandra-2 `UN` en ~1 min, **même Host ID** (`f3236820…`), nouvelle IP : c'est le même nœud, qui a retrouvé son volume |
| `nodetool getsstables mobility cl_test s3-pendant-panne` **sur cassandra-2, avant tout repair** | ✔ ligne présente dans `nb-6-big-Data.db` |
| Lecture en `ONE` sur cassandra-2 **isolé** (les 2 autres `DN` de son point de vue) | ✔ `ecrit-pendant-la-panne` : lue sur sa propre copie |
| `nodetool repair -full mobility cl_test` | ✔ `Repair completed successfully` |

**Interprétation** : la ligne est arrivée sur cassandra-2 sans réparation
manuelle, grâce au **hinted handoff**. Le coordinateur a gardé un « indice » de
l'écriture manquée et l'a rejoué au retour du nœud (fenêtre par défaut : 3 h).
`nodetool repair` (anti-entropie par arbres de Merkle) garantit ensuite la
convergence complète, y compris pour une panne plus longue que la fenêtre des
indices.
Remarque : `nodetool listpendinghints` n'a pas listé l'indice pendant la panne.
La preuve du mécanisme est la présence de la ligne sur cassandra-2 avant le repair.

### Scénario 4 — deux nœuds indisponibles (cassandra-1 et cassandra-2 `DN`)

| Opération | CL | Résultat |
|---|---|---|
| Écriture puis lecture `s4-one` | ONE | ✔ / ✔ |
| Écriture / lecture `s4-quorum` | QUORUM | ✘ / ✘ `Cannot achieve consistency level QUORUM` (`required_replicas: 2, alive_replicas: 1`) |
| Écriture / lecture `s4-all` | ALL | ✘ / ✘ `Cannot achieve consistency level ALL` (`required_replicas: 3, alive_replicas: 1`) |
| Lecture de `s1-quorum`, écrite avant la panne | ONE | ✔ `v1` |

**Effet sur l'application** (même état du cluster) :

| Composant | Comportement observé |
|---|---|
| API `/api/health` | `200 {"status":"ok", …, "cassandra":"ok"}` : le contrôle lit `system.local`, une table locale au nœud, qui répond donc |
| API `/api/history/snapshots` (lecture en `LOCAL_QUORUM`) | `503 {"detail":"Cassandra indisponible (NoHostAvailable)"}` |
| Tableau de bord | Graphique des snapshots remplacé par « mode dégradé », le reste reste utilisable |
| ETL (écriture en `LOCAL_QUORUM`) | Passage **`PARTIAL`** (run 19) : PostgreSQL à jour (5 171 véhicules), 0 snapshot Cassandra, erreur exacte enregistrée dans `ingestion_runs` |

**Interprétation** : avec un seul réplica, seul `ONE` fonctionne. On reste
disponible, mais sans aucune garantie de cohérence. L'application a été conçue
pour ce cas : l'historique Cassandra est secondaire, l'état courant (PostgreSQL)
continue d'être servi, et l'incident est tracé.
Limite relevée : la santé de l'API disait `cassandra: ok` alors que les requêtes
`LOCAL_QUORUM` échouaient. **Corrigé depuis** : le contrôle lit une partition
du keyspace au niveau `LOCAL_QUORUM`, et l'API passe en `degraded` avec un seul
nœud (vérifié en direct, voir [`monitoring.md`](monitoring.md) § 6).

### Scénario 5 — cohérence : lecture après écriture selon le niveau

| Étape | État | CL | Résultat |
|---|---|---|---|
| Écriture `s5 = v1` | 3 UN | ALL | ✔ : les 3 réplicas ont `v1` |
| `nodetool disablehandoff` sur cassandra-0 et 1 | — | — | le nœud arrêté ne sera pas rattrapé par les indices |
| Arrêt de cassandra-2, écriture `s5 = v2` | 2 UN | QUORUM | ✔ : `v2` sur 2 réplicas, cassandra-2 garde `v1` |
| Retour de cassandra-2, **isolé**, lecture | 3 UN (cassandra-2 seul de son point de vue) | **ONE** | ⚠ **`v1`** (writetime …835619654) : **lecture périmée** |
| Réintégration, lecture coordonnée par cassandra-2 | 3 UN | **QUORUM** | ✔ **`v2`** (writetime …845800287) |
| Lecture | 3 UN | ALL | ✔ `v2` : écart détecté entre réplicas → **read repair** |
| cassandra-2 de nouveau isolé, lecture | — | ONE | ✔ `v2` : sa copie a été corrigée |

**Interprétation** :
- **W = QUORUM (2) + R = ONE (1) = 3, pas > RF** : la lecture peut tomber sur le
  seul réplica qui n'a pas reçu l'écriture. C'est ce qui a été observé
  (`v1` alors que `v2` était validée). C'est la **cohérence à terme** :
  disponible et rapide, pas toujours à jour.
- **W = QUORUM + R = QUORUM = 4 > RF** : au moins un des deux réplicas lus a
  `v2`. Cassandra garde la valeur au **writetime le plus récent**
  (*last write wins*). La lecture est toujours à jour, quel que soit le couple
  de réplicas interrogé.
- Quand un coordinateur constate un écart entre réplicas, il renvoie la bonne
  valeur et **corrige** le réplica en retard (read repair). Avec le hinted
  handoff et `nodetool repair`, c'est le troisième mécanisme de convergence.

Remarque de méthode : lors d'un premier essai sans isolement, la lecture en
`ONE` coordonnée par cassandra-2 avait été servie par **un autre** réplica.
La trace (`TRACING ON`) montrait `Executing single-partition query` sur
10.42.0.43. Le coordinateur choisit le réplica le plus réactif (*dynamic snitch*),
pas forcément le sien. L'isolement par `disablegossip` rend l'observation
déterministe.

## 5. Synthèse

| Nœuds UN | ONE | QUORUM | ALL |
|---|---|---|---|
| 3 / 3 | ✔ | ✔ | ✔ |
| 2 / 3 | ✔ | ✔ | ✘ |
| 1 / 3 | ✔ | ✘ | ✘ |

- **ONE** : disponibilité maximale, cohérence à terme (lectures périmées possibles).
- **QUORUM** : le bon compromis. Il tolère un nœud en panne et, utilisé en
  lecture **et** en écriture, garantit de lire la dernière valeur.
- **ALL** : cohérence la plus forte, mais la moindre panne bloque lectures et écritures.

**Choix du projet** : écritures de l'ETL et lectures de l'API en `LOCAL_QUORUM`
(équivalent de `QUORUM` dans un seul datacenter). Les snapshots historiques
restent cohérents et le système tolère la perte d'un nœud. En cas de perte de
deux nœuds, l'application dégrade proprement au lieu de servir des données
incertaines.

**Limites** :
- Les niveaux de cohérence ne remplacent pas une stratégie applicative de
  gestion des conflits. Cassandra résout tout par *last write wins* sur
  l'horodatage : deux écritures concurrentes ne sont pas fusionnées, et des
  horloges désynchronisées peuvent faire perdre une mise à jour. Ici, le risque
  est faible : chaque snapshot est une nouvelle ligne (clé `snapshot_ts`,
  `vehicle_id`), jamais une mise à jour.
- Les 3 pods Cassandra tournent sur **la même VM** (`vm-k8s`). La réplication
  entre 3 nœuds Cassandra distincts est réelle, mais une panne de la VM les
  arrêterait tous. En production, une règle d'anti-affinité placerait chaque
  pod sur une machine différente.

## 6. Rejouer les tests

```bash
scp scripts/cassandra_consistency_tests.sh vm-k8s:~
ssh vm-k8s './cassandra_consistency_tests.sh | tee cassandra-tests.log'   # ~9 min
```

Pendant les scénarios 2, 4 et 5, les passages de l'ETL sont marqués `partial`
(comportement attendu), puis repassent en `success` dès que le cluster est
revenu à 3 nœuds. Vérifié après les tests : run 20 `success`, 5 168 snapshots.
