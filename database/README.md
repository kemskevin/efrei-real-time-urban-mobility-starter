# Stockage des données

| Fichier | Rôle |
|---|---|
| `postgres/schema.sql` | Tables `ingestion_runs` (journal des passages) et `vehicles_current` (état courant) |
| `cassandra/schema.cql` | Keyspace `mobility` et table `vehicle_snapshots` (historique, partition par heure) |

Les deux schémas sont **appliqués par l'ETL** à chaque passage (`IF NOT EXISTS`,
donc sans effet s'ils existent déjà) : aucune étape d'initialisation manuelle.

Les choix de modélisation (rôle de chaque base, clés de partition et de
clustering, réplication, cohérence, statut des passages) sont expliqués dans
[`docs/stockage.md`](../docs/stockage.md).
