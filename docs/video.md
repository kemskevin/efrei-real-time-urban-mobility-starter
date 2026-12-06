# Plan de la vidéo (10 minutes)

Démonstration **réelle**, dans l'ordre demandé par le cahier des charges (§ 7.2).

## Préparation (avant d'enregistrer)

- Ouvrir les onglets :
  - tableau de bord `:30501` ;
  - Jenkins `:8080` (job `urban-mobility`) ;
  - SonarQube `:9000` ;
  - Docker Hub (`drkems/mobility-backend`, onglet *Tags*) ;
  - Grafana `:30300` (*Supervision Mobility*, période « 1 h ») ;
  - Prometheus `:30900`, page *Alerts*.
- Un terminal sur **vm-k8s** (`export KUBECONFIG=~/.kube/config`), un sur **vm-ci** dans le dépôt.
- Préparer un petit commit sans risque, par exemple une phrase dans `docs/video.md`.
- Vérifier : `kubectl -n mobility get pods` tout `Running`, `nodetool status` 3 × `UN`.

## Déroulé

| Temps | Séquence | À montrer / dire |
|---|---|---|
| 0:00–1:00 | **Projet et architecture** | Schéma de [`architecture.md`](architecture.md) : sources → ETL toutes les 5 min → PostgreSQL (état courant) + Cassandra (historique RF=3) → API → tableau de bord ; à côté, la chaîne CI/CD et la supervision |
| 1:00–3:00 | **Tableau de bord métier** | Bandeau de dernière ingestion ; 8 KPI ; carte (couleurs, clic → fiche) ; filtres batterie / autonomie / disponibilité ; **interrupteur « < 20 % »** (KPI, carte et liste ne montrent plus que les critiques, export CSV) ; onglet Historique (PostgreSQL + Cassandra). Rappeler : tout passe par l'API |
| 3:00–4:00 | **Commit → Jenkins** | `git commit` + `git push` sur vm-ci ; le build démarre seul (Poll SCM) ; parcourir les étapes pendant qu'il tourne |
| 4:00–5:00 | **Tests et SonarQube** | Onglet *Tests* (219) ; SonarQube : Quality Gate *Passed*, couverture ≈ 98 %, conditions de « Mobility QG » ; capture du build #13 **bloqué** par le Quality Gate |
| 5:00–6:00 | **Docker Hub et déploiement** | Nouveau tag `<build>-<sha>` sur Docker Hub ; `kubectl -n mobility get pods,svc,pvc` ; `curl …:30800/api/health` renvoie ce même tag ; `kubectl rollout history deployment/backend` ; rappeler le rollback (`rollout undo`) |
| 6:00–8:30 | **Cassandra** | `nodetool status mobility` (3 × UN, 100 % chacun) ; `DESCRIBE KEYSPACE` (RF=3) ; RF ≠ CL ; **en direct** : `scale --replicas=2` puis `CONSISTENCY ALL` échoue / `QUORUM` passe ; `--replicas=1` puis `QUORUM` échoue / `ONE` passe ; expliquer R + W > RF et la lecture périmée du scénario 5 ([`cassandra-tests.md`](cassandra-tests.md)) |
| 8:30–9:30 | **Prometheus et Grafana** | Pendant la panne : panneau « Nœuds Cassandra prêts » à 2 puis 1, alertes `CassandraNoeudIndisponible` / `CassandraQuorumPerdu`, API en `degraded` ; latence, erreurs, mémoire par pod ; différence métier / technique. Remettre `--replicas=3` |
| 9:30–10:00 | **Bilan** | Chaîne complète du commit à la production ; limites : un seul nœud K8s, VM locale plutôt que VPS, pas de TLS ; pistes : anti-affinité, Ingress TLS, Alertmanager, exportateur JMX Cassandra |

## Commandes de la séquence Cassandra

```bash
kubectl -n mobility exec cassandra-0 -- nodetool status mobility
kubectl -n mobility exec cassandra-0 -- cqlsh -e "DESCRIBE KEYSPACE mobility" | head -2

kubectl -n mobility scale statefulset cassandra --replicas=2
kubectl -n mobility exec cassandra-0 -- cqlsh -e "CONSISTENCY ALL; SELECT count(*) FROM mobility.cl_test;"      # échec
kubectl -n mobility exec cassandra-0 -- cqlsh -e "CONSISTENCY QUORUM; SELECT count(*) FROM mobility.cl_test;"   # succès

kubectl -n mobility scale statefulset cassandra --replicas=1
kubectl -n mobility exec cassandra-0 -- cqlsh -e "CONSISTENCY QUORUM; SELECT count(*) FROM mobility.cl_test;"   # échec
kubectl -n mobility exec cassandra-0 -- cqlsh -e "CONSISTENCY ONE; SELECT count(*) FROM mobility.cl_test;"      # succès

kubectl -n mobility scale statefulset cassandra --replicas=3        # ~3 min pour revenir à 3 × UN
```

Attention : ne pas pousser de commit pendant la panne. Le déploiement
réappliquerait `replicas: 3` au milieu de la démonstration.
