# Dashboard – Real-Time Urban Mobility Intelligence

> **Choix retenu : option A (Streamlit).** Démarrage depuis la racine du dépôt :
> `API_URL=http://192.168.213.20:30800 streamlit run frontend/app.py`.
> Détails, correspondance avec le cahier des charges et choix techniques :
> [`docs/dashboard.md`](../docs/dashboard.md).

Le développement du tableau de bord interactif est obligatoire.

Vous choisissez librement une des deux technologies suivantes.

## Option A – Python

Technologies recommandées :

- Streamlit : interface interactive ;
- Pandas : manipulation des données ;
- Plotly : graphiques interactifs ;
- Folium ou PyDeck : cartographie interactive.

### Installation

```bash
pip install -r frontend/requirements-python.txt
```

### Démarrage

```bash
streamlit run frontend/app.py
```

Le fichier `app.py` est à créer par vos soins.

## Option B – JavaScript

Technologies recommandées :

- React : interface utilisateur ;
- JavaScript : langage de développement (TypeScript facultatif) ;
- Recharts : graphiques interactifs ;
- React Leaflet : cartographie interactive ;
- Tailwind CSS : mise en forme (facultatif).

Vous organisez librement son application React.

## Exigences fonctionnelles communes

Quelle que soit la technologie choisie, le dashboard doit proposer :

- Les 8 indicateurs KPI définis dans le cahier des charges ;
- Les 7 graphiques demandés ;
- Une carte interactive de Paris affichant les véhicules ;
- Des couleurs permettant de distinguer les niveaux de batterie ;
- Des filtres interactifs ;
- Une actualisation périodique des données ;
- L'affichage de la date et de l'heure de la dernière ingestion.

## Règles importantes

- Une seule technologie de dashboard doit être développée.
- Les données métier ne doivent pas être codées en dur.
- Le dashboard doit consommer le backend FastAPI.
- Les données doivent provenir du pipeline et des stockages prévus dans le projet.
- Les deux options sont évaluées selon les mêmes critères fonctionnels et qualitatifs.
- Le choix entre Python et JavaScript n'entraîne aucune pénalité dans la notation.
