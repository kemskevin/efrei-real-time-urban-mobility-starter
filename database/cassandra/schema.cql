-- Cassandra : HISTORIQUE des snapshots (gros volume, écritures massives,
-- lectures par période). Exécuté par l'ETL à chaque passage (IF NOT EXISTS).
-- Les marqueurs __KEYSPACE__, __DC__, __RF__ et __TTL__ sont remplacés par
-- data_pipeline/load_cassandra.py à partir de la configuration :
--   RF = 1 pour un nœud unique, RF = 3 sur le cluster Kubernetes.

CREATE KEYSPACE IF NOT EXISTS __KEYSPACE__
    WITH replication = {'class': 'NetworkTopologyStrategy', '__DC__': __RF__};

-- Requête cible : « tous les véhicules observés entre 14 h et 15 h ».
--   Clé de PARTITION  : bucket_hour ('2026-12-06T14') -> une partition par heure
--                        (≈ 60 000 lignes à 5 min d'intervalle : taille maîtrisée).
--   Clés de CLUSTERING : snapshot_ts (tri antichronologique), puis vehicle_id
--                        (unicité d'une ligne dans un même snapshot).
-- default_time_to_live : les lignes expirent automatiquement (rétention bornée).
CREATE TABLE IF NOT EXISTS __KEYSPACE__.vehicle_snapshots (
    bucket_hour   text,
    snapshot_ts   timestamp,
    vehicle_id    text,
    vehicle_type  text,
    lat           double,
    lon           double,
    battery_pct   float,
    range_km      float,
    is_disabled   boolean,
    is_reserved   boolean,
    is_available  boolean,
    battery_level text,
    last_reported timestamp,
    PRIMARY KEY ((bucket_hour), snapshot_ts, vehicle_id)
) WITH CLUSTERING ORDER BY (snapshot_ts DESC, vehicle_id ASC)
   AND default_time_to_live = __TTL__;
