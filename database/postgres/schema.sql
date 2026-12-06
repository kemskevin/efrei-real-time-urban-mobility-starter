-- PostgreSQL : ÉTAT COURANT de la flotte + journal des passages du pipeline.
-- Exécuté à chaque passage de l'ETL (idempotent grâce à IF NOT EXISTS).

-- Un enregistrement par passage du pipeline (succès, partiel ou échec).
-- Sert aux graphiques d'évolution et à « date de dernière ingestion ».
CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id             BIGSERIAL PRIMARY KEY,
    ingested_at        TIMESTAMPTZ NOT NULL,
    status             TEXT        NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    error              TEXT,
    received           INTEGER     NOT NULL DEFAULT 0,
    vehicle_count      INTEGER     NOT NULL DEFAULT 0,
    rejected           INTEGER     NOT NULL DEFAULT 0,
    duplicates_removed INTEGER     NOT NULL DEFAULT 0,
    available_count    INTEGER     NOT NULL DEFAULT 0,
    critical_count     INTEGER     NOT NULL DEFAULT 0,
    avg_battery        REAL,
    avg_range_km       REAL,
    weather_time       TIMESTAMPTZ,
    temperature_c      REAL,
    humidity_pct       REAL,
    precipitation_mm   REAL,
    wind_kmh           REAL,
    snapshots_written  INTEGER     NOT NULL DEFAULT 0,
    duration_s         REAL
);

CREATE INDEX IF NOT EXISTS idx_ingestion_runs_ingested_at
    ON ingestion_runs (ingested_at DESC);

-- Dernier état connu de chaque véhicule présent dans le dernier flux.
-- Clé primaire = vehicle_id : l'ETL fait un UPSERT (INSERT ... ON CONFLICT).
CREATE TABLE IF NOT EXISTS vehicles_current (
    vehicle_id      TEXT PRIMARY KEY,
    vehicle_type    TEXT             NOT NULL,
    form_factor     TEXT             NOT NULL,
    propulsion_type TEXT             NOT NULL,
    lat             DOUBLE PRECISION NOT NULL,
    lon             DOUBLE PRECISION NOT NULL,
    battery_pct     REAL CHECK (battery_pct BETWEEN 0 AND 100),
    range_km        REAL CHECK (range_km >= 0),
    is_disabled     BOOLEAN          NOT NULL,
    is_reserved     BOOLEAN          NOT NULL,
    is_available    BOOLEAN          NOT NULL,
    battery_level   TEXT             NOT NULL,
    last_reported   TIMESTAMPTZ,
    data_age_min    REAL,
    snapshot_ts     TIMESTAMPTZ      NOT NULL,
    run_id          BIGINT           NOT NULL REFERENCES ingestion_runs (run_id)
);

-- Filtres les plus fréquents du tableau de bord (seuil batterie, disponibilité)
CREATE INDEX IF NOT EXISTS idx_vehicles_current_battery   ON vehicles_current (battery_pct);
CREATE INDEX IF NOT EXISTS idx_vehicles_current_available ON vehicles_current (is_available);
