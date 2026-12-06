# Tableau de bord métier (Streamlit)

URL : `http://192.168.213.20:30501` (Service NodePort, 2 pods).

Choix : **option A, Python** (Streamlit + Pandas + Plotly + PyDeck), le langage
de tout le reste du projet. Le tableau de bord **ne lit aucune base** : toutes les
données passent par l'API FastAPI (`API_URL=http://backend:8000` dans le cluster).

## 1. Organisation du code (`frontend/`)

| Fichier | Rôle | Testé par |
|---|---|---|
| `api_client.py` | Seul point de contact avec l'API : un appel par endpoint, pagination de `/api/vehicles`, toute erreur réseau/HTTP devient `ApiError` avec un message lisible | `tests/test_frontend_client.py` (fausse session HTTP) |
| `logic.py` | Logique pure : filtres → paramètres de l'API, seuils et couleurs de batterie, fraîcheur de l'ingestion, mise en forme pour les graphiques et la carte | `tests/test_frontend_logic.py` |
| `app.py` | Interface Streamlit (mise en page uniquement) | `tests/test_frontend_app.py` (AppTest : la page est réellement exécutée avec une fausse API) |

Couverture : 100 % sur `frontend/`. Les tests AppTest vérifient ce que voit
l'utilisateur : 8 KPI, 7 graphiques, 1 carte, filtres envoyés à l'API, cas
« critiques », API injoignable, Cassandra indisponible, données anciennes.

## 2. Exigences du cahier des charges

| Exigence | Réalisation | Endpoint |
|---|---|---|
| **8 indicateurs** | Véhicules, disponibles, taux de disponibilité, batterie moyenne, critiques (< 20 %), désactivés, réservés, autonomie moyenne | `/api/kpis` |
| **Graphique 1** | Répartition des niveaux de batterie (anneau rouge / orange / vert) | `/api/stats/battery-distribution` |
| **Graphique 2** | Batterie par tranche de 10 %, chaque barre colorée par niveau | idem |
| **Graphique 3** | Distribution des autonomies (tranches de 10 km) | `/api/stats/range-distribution` |
| **Graphique 4** | Répartition des statuts (disponibles / réservés / désactivés) | `/api/stats/status` |
| **Graphique 5** | Évolution de la batterie moyenne | `/api/history` (PostgreSQL) |
| **Graphique 6** | Évolution du nombre de véhicules critiques | idem |
| **Graphique 7** | Batterie min / moyenne / max à chaque snapshot d'une heure | `/api/history/snapshots` (**Cassandra**) |
| **Carte** | PyDeck, ~5 000 points colorés par niveau, info-bulle au survol, **fiche détail au clic** | `/api/vehicles`, `/api/vehicles/{id}` |
| **Couleurs** | Critique < 20 % rouge, faible 20–40 % orange, correct ≥ 40 % vert, inconnu gris | niveau calculé par l'ETL |
| **Filtres** | Seuil de batterie (intervalle), autonomie minimale, disponibilité, type (liste lue dans l'API), période de l'historique | paramètres communs de l'API |
| **Cas d'usage < 20 %** | Interrupteur « 🔴 Véhicules critiques uniquement » en tête de la barre latérale : KPI, carte, graphiques et liste (triée par batterie croissante, export CSV) ne montrent plus que les véhicules critiques | `battery_level=critique` |
| **Actualisation** | Automatique toutes les 60 s (désactivable) + bouton « Actualiser maintenant » | — |
| **Dernière ingestion** | Bandeau : date et heure (Paris), ancienneté, n° de passage, statut, météo. Orange si statut ≠ `success` ou données de plus de 15 min | `/api/ingestion/latest` |

Règle de disponibilité (affichée en aide sur le filtre) : *disponible = ni réservé
ni désactivé*. C'est une estimation à partir du flux GBFS, pas une garantie
commerciale.

## 3. Choix techniques

- **Cache de 30 s** (`st.cache_data`) sur chaque appel à l'API : un clic ou un
  rafraîchissement ne relance pas une requête identique. Le bouton
  « Actualiser maintenant » vide le cache. Les erreurs ne sont jamais mises en cache.
- **Rafraîchissement par fragment** (`st.fragment(run_every=60)`) : seule la
  zone principale est recalculée ; les filtres de la barre latérale ne bougent pas.
- **PyDeck plutôt que Folium** : Folium crée un élément HTML par marqueur et
  devient lent au-delà de quelques centaines de points ; PyDeck dessine les
  5 000 véhicules en WebGL et Streamlit renvoie l'objet cliqué
  (`on_select="rerun"`), ce qui donne la fiche détail sans composant tiers.
- **Mode dégradé** : si Cassandra tombe, seul le graphique 7 affiche
  « historique momentanément indisponible » ; tout le reste fonctionne
  (même logique que la readiness de l'API).
- **Heure de Paris** à l'affichage ; l'API et les bases restent en UTC.

## 4. Déploiement

- Image `drkems/mobility-frontend:<build>-<sha>` construite par Jenkins (même
  boucle `IMAGES` que l'API et l'ETL), utilisateur non-root.
- `k8s/50-frontend.yaml` : Deployment 2 réplicas en rolling update
  (`maxUnavailable: 0`), sondes sur `/_stcore/health` (sonde intégrée à Streamlit).
- Service NodePort 30501 avec **`sessionAffinity: ClientIP`** : Streamlit garde
  l'état de chaque utilisateur (filtres, fichier CSV à télécharger) dans la
  mémoire du pod ; le même navigateur doit donc toujours retomber sur le même pod.
- Jenkins attend `rollout status deployment/frontend` puis vérifie
  `/_stcore/health`. La barre latérale affiche la version du tableau de bord et
  celle de l'API (traçabilité).

## 5. Lancer en local

```bash
pip install -r frontend/requirements-python.txt
API_URL=http://192.168.213.20:30800 streamlit run frontend/app.py
```

## 6. Preuves

- `docs/preuves/17-dashboard-verification.txt` : pods, Service, historique de
  déploiement, sonde de santé, et exécution réelle de `app.py` contre l'API
  déployée (8 KPI, 7 graphiques, carte, cas « < 20 % »).
- Captures d'écran à ajouter (`docs/preuves/18-…` et suivantes) : vue
  générale, carte avec fiche détail ouverte, vue « critiques », historique.
