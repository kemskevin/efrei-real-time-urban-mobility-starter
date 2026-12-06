"""Tableau de bord métier — flotte Dott à Paris.

Lancement (depuis la racine du dépôt) :
    API_URL=http://192.168.213.20:30800 streamlit run frontend/app.py

Toutes les données viennent de l'API FastAPI (frontend/api_client.py) :
rien n'est codé en dur, rien n'est lu directement dans les bases.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# « streamlit run frontend/app.py » ne place que frontend/ dans le chemin d'import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import plotly.express as px  # noqa: E402
import pydeck as pdk  # noqa: E402
import streamlit as st  # noqa: E402

from frontend import logic  # noqa: E402
from frontend.api_client import ApiClient, ApiError  # noqa: E402

REFRESH_S = int(os.getenv("DASHBOARD_REFRESH_S", "60"))
CACHE_TTL_S = 30
APP_VERSION = os.getenv("APP_VERSION", "dev")
MAP_LAYER = "vehicles"

st.set_page_config(page_title="Mobilité urbaine — Dott Paris", page_icon="🛴", layout="wide")


@st.cache_resource
def get_client() -> ApiClient:
    return ApiClient.from_env()


@st.cache_data(ttl=CACHE_TTL_S, show_spinner=False)
def fetch(endpoint: str, **kwargs):
    """Appel à l'API mis en cache 30 s : les rafraîchissements et les clics
    ne relancent pas une requête identique à chaque fois. Les erreurs ne sont
    jamais mises en cache."""
    return getattr(get_client(), endpoint)(**kwargs)


def bar(df, x, y, title, color=None, labels=None):
    fig = px.bar(df, x=x, y=y, color=color, title=title, labels=labels or {},
                 color_discrete_map={logic.LEVEL_LABELS[k]: v for k, v in logic.LEVEL_COLORS.items()},
                 category_orders={color: [logic.LEVEL_LABELS[k] for k in logic.LEVEL_ORDER]} if color else None)
    fig.update_layout(margin={"t": 50, "b": 10}, showlegend=bool(color), legend_title_text="")
    return fig


# --- Barre latérale : filtres ----------------------------------------------
def sidebar() -> tuple[dict, str, bool]:
    st.sidebar.title("🛴 Flotte Dott — Paris")
    critical_only = st.sidebar.toggle("🔴 Véhicules critiques uniquement (< 20 %)", key="critical_only",
                                      help="Cas d'usage : véhicules à recharger en priorité")
    st.sidebar.header("Filtres")
    battery = st.sidebar.slider("Batterie (%)", 0, 100, (0, 100), key="battery",
                                disabled=critical_only)
    range_min = st.sidebar.slider("Autonomie minimale (km)", 0, 100, 0, step=5, key="range_min")
    availability = st.sidebar.radio("Disponibilité", logic.AVAILABILITY_OPTIONS, horizontal=True,
                                    key="availability",
                                    help="Disponible = ni réservé ni désactivé (estimation, pas une garantie)")
    vehicle_type = st.sidebar.selectbox("Type de véhicule", logic.type_options(fetch("vehicle_types")),
                                        key="vehicle_type")
    period = st.sidebar.selectbox("Période de l'historique", list(logic.PERIODS), index=2, key="period")

    st.sidebar.header("Actualisation")
    auto = st.sidebar.toggle(f"Automatique (toutes les {REFRESH_S} s)", value=True, key="auto")
    if st.sidebar.button("🔄 Actualiser maintenant", width="stretch"):
        st.cache_data.clear()
    health = fetch("health")
    st.sidebar.caption(f"Tableau de bord {APP_VERSION} · API {health['version']} "
                       f"· PostgreSQL {health['postgres']} · Cassandra {health['cassandra']}")
    params = logic.filter_params(battery, range_min, availability, vehicle_type, critical_only)
    return params, period, auto


# --- Bandeau : dernière ingestion -----------------------------------------
def ingestion_banner(now: datetime) -> None:
    run = fetch("latest_ingestion")
    if run is None:
        st.warning("Aucune ingestion enregistrée : le pipeline n'a pas encore tourné.")
        return
    fresh = logic.freshness(run["ingested_at"], now)
    weather = (f" · Météo : {logic.fmt_number(run.get('temperature_c'), '°C', 1)}, "
               f"vent {logic.fmt_number(run.get('wind_kmh'), 'km/h')}, "
               f"pluie {logic.fmt_number(run.get('precipitation_mm'), 'mm', 1)}")
    text = (f"**Dernière ingestion : {fresh['when']:%d/%m/%Y à %H:%M:%S}** ({fresh['label']}) · "
            f"passage n° {run['run_id']} · statut **{run['status']}**{weather}")
    if fresh["stale"]:
        st.warning(f"{text}\n\nDonnées anciennes : le pipeline n'a pas tourné depuis plus de "
                   f"{logic.STALE_AFTER_MIN} min.")
    elif run["status"] != "success":
        st.warning(f"{text}\n\n{run.get('error') or ''}")
    else:
        st.success(text)


# --- Indicateurs ------------------------------------------------------------
def kpi_row(params: dict) -> None:
    k = fetch("kpis", params=params)
    rate = logic.availability_rate(k)
    cells = [
        ("Véhicules", logic.fmt_number(k["total"]), None),
        ("Disponibles", logic.fmt_number(k["available"]), "Ni réservés ni désactivés"),
        ("Taux de disponibilité", logic.fmt_number(rate, "%", 1), None),
        ("Batterie moyenne", logic.fmt_number(k["avg_battery"], "%", 1), None),
        ("Critiques (< 20 %)", logic.fmt_number(k["critical"]), "À recharger en priorité"),
        ("Désactivés", logic.fmt_number(k["disabled"]), None),
        ("Réservés", logic.fmt_number(k["reserved"]), None),
        ("Autonomie moyenne", logic.fmt_number(k["avg_range_km"], "km", 1), None),
    ]
    for row in (cells[:4], cells[4:]):
        for col, (label, value, helptext) in zip(st.columns(4), row):
            col.metric(label, value, help=helptext, border=True)


# --- Carte ------------------------------------------------------------------
def map_tab(params: dict) -> None:
    df = logic.vehicles_frame(fetch("all_vehicles", params=params))
    st.caption(" · ".join(f":{c}[●] {logic.LEVEL_LABELS[lvl]}" for lvl, c in
                          (("critique", "red"), ("faible", "orange"), ("correct", "green"),
                           ("inconnu", "gray")))
               + f" — {logic.fmt_number(len(df))} véhicules affichés")
    if df.empty:
        st.info("Aucun véhicule ne correspond aux filtres.")
        return
    lat, lon = logic.map_center(df)
    layer = pdk.Layer(
        "ScatterplotLayer", id=MAP_LAYER,
        data=df[["vehicle_id", "lat", "lon", "battery_pct", "range_km", "level_label", "color"]],
        get_position=["lon", "lat"], get_fill_color="color", get_radius=20,
        radius_min_pixels=2, radius_max_pixels=8, pickable=True, auto_highlight=True,
    )
    deck = pdk.Deck(
        layers=[layer], initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=11.5),
        tooltip={"html": "<b>{level_label}</b><br/>Batterie : {battery_pct} %<br/>"
                         "Autonomie : {range_km} km<br/><i>Cliquer pour la fiche</i>"},
    )
    map_col, card_col = st.columns([3, 1])
    with map_col:
        event = st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object",
                                key="map", height=560)
    with card_col:
        vehicle_detail(logic.selected_vehicle_id(event, MAP_LAYER))


def vehicle_detail(vehicle_id: str | None) -> None:
    st.subheader("Fiche véhicule")
    if vehicle_id is None:
        st.caption("Cliquez sur un véhicule de la carte pour afficher sa fiche.")
        return
    vehicle = fetch("vehicle", vehicle_id=vehicle_id)
    if vehicle is None:
        st.info("Ce véhicule n'est plus dans le dernier flux.")
        return
    with st.container(border=True):
        for label, value in logic.vehicle_card(vehicle):
            st.markdown(f"**{label}** : {value}")


# --- Répartitions -----------------------------------------------------------
def distribution_tab(params: dict) -> None:
    battery = fetch("battery_distribution", params=params)
    ranges = fetch("range_distribution", params=params)
    status = fetch("status", params=params)
    left, right = st.columns(2)
    levels = logic.levels_frame(battery)
    fig = px.pie(levels, names="niveau", values="count", hole=0.5,
                 title="Répartition des niveaux de batterie", color="niveau",
                 color_discrete_map={logic.LEVEL_LABELS[k]: v for k, v in logic.LEVEL_COLORS.items()})
    left.plotly_chart(fig, key="chart_levels")
    right.plotly_chart(bar(logic.buckets_frame(battery), "label", "count",
                           "Batterie par tranche de 10 %", color="niveau",
                           labels={"label": "Batterie (%)", "count": "Véhicules"}), key="chart_battery")
    left, right = st.columns(2)
    left.plotly_chart(bar(logic.buckets_frame(ranges, colored=False), "label", "count",
                          "Distribution des autonomies",
                          labels={"label": "Autonomie", "count": "Véhicules"}), key="chart_ranges")
    right.plotly_chart(bar(logic.status_frame(status), "statut", "count", "Répartition des statuts",
                           labels={"statut": "", "count": "Véhicules"}), key="chart_status")
    if battery.get("unknown"):
        st.caption(f"{battery['unknown']} véhicule(s) sans niveau de batterie connu.")


# --- Historique ---------------------------------------------------------------
def history_tab(period: str, now: datetime) -> None:
    start, end = logic.period_bounds(period, now)
    df = logic.history_frame(fetch("history", start=start, end=end))
    st.caption("Indicateurs globaux enregistrés à chaque passage du pipeline (PostgreSQL), "
               "non affectés par les filtres.")
    if df.empty:
        st.info("Pas encore d'historique sur cette période.")
    else:
        left, right = st.columns(2)
        left.plotly_chart(px.line(df, x="ingested_at", y="avg_battery", markers=True,
                                  title="Évolution de la batterie moyenne",
                                  labels={"ingested_at": "", "avg_battery": "Batterie moyenne (%)"}),
                          key="chart_hist_battery")
        fig = px.area(df, x="ingested_at", y="critical_count", title="Évolution des véhicules critiques",
                      labels={"ingested_at": "", "critical_count": "Véhicules < 20 %"})
        fig.update_traces(line_color=logic.LEVEL_COLORS["critique"])
        right.plotly_chart(fig, key="chart_hist_critical")
    snapshots_section(now)


def snapshots_section(now: datetime) -> None:
    st.subheader("Snapshots détaillés (Cassandra)")
    hours = logic.recent_hours(now)
    hour = hours[st.selectbox("Heure", list(hours), key="snapshot_hour")]
    try:
        df = logic.snapshots_frame(fetch("snapshots", hour=hour))
    except ApiError as exc:
        if exc.status == 503:
            st.info("Historique Cassandra momentanément indisponible ; le reste du tableau de bord "
                    "fonctionne (mode dégradé).")
            return
        raise
    if df.empty:
        st.info("Aucun snapshot pour cette heure.")
        return
    fig = px.line(df, x="snapshot_ts", y=["min_battery", "avg_battery", "max_battery"], markers=True,
                  title="Batterie min / moyenne / max à chaque snapshot",
                  labels={"snapshot_ts": "", "value": "Batterie (%)", "variable": ""})
    st.plotly_chart(fig, key="chart_snapshots")


# --- Liste --------------------------------------------------------------------
def list_tab(params: dict) -> None:
    df = logic.vehicles_frame(fetch("all_vehicles", params=params))
    table = df[["vehicle_id", "vehicle_type", "battery_pct", "range_km", "level_label",
                "is_available", "last_reported", "lat", "lon"]]
    st.download_button("⬇️ Exporter en CSV", table.to_csv(index=False).encode("utf-8"),
                       file_name="vehicules.csv", mime="text/csv")
    st.dataframe(table, hide_index=True, height=520, column_config={
        "vehicle_id": "Identifiant", "vehicle_type": "Type",
        "battery_pct": st.column_config.ProgressColumn("Batterie", format="%d %%",
                                                       min_value=0, max_value=100),
        "range_km": st.column_config.NumberColumn("Autonomie (km)", format="%.1f"),
        "level_label": "Niveau", "is_available": "Disponible",
        "last_reported": st.column_config.DatetimeColumn("Dernier signal", format="DD/MM HH:mm"),
    })


# --- Page -------------------------------------------------------------------
def main() -> None:
    try:
        params, period, auto = sidebar()
    except ApiError as exc:
        st.error(f"Impossible de joindre l'API : {exc}")
        st.stop()

    @st.fragment(run_every=REFRESH_S if auto else None)
    def dashboard() -> None:
        now = datetime.now(timezone.utc)
        st.title("Supervision de la flotte Dott — Paris")
        try:
            ingestion_banner(now)
            if params.get("battery_level") == "critique":
                st.error("Vue « véhicules critiques » : batterie inférieure à 20 %, triés du plus faible "
                         "au plus fort dans l'onglet Liste.")
            kpi_row(params)
            tabs = st.tabs(["🗺️ Carte", "📊 Répartitions", "📈 Historique", "📋 Liste"])
            with tabs[0]:
                map_tab(params)
            with tabs[1]:
                distribution_tab(params)
            with tabs[2]:
                history_tab(period, now)
            with tabs[3]:
                list_tab(params)
        except ApiError as exc:
            st.error(f"Erreur de l'API : {exc}")
        st.caption(f"Page générée le {logic.to_local(now.isoformat()):%d/%m/%Y %H:%M:%S}")

    dashboard()


main()
