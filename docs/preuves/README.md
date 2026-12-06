# Preuves de fonctionnement

Captures d'écran (`.png`) et sorties de commandes réellement exécutées (`.txt`),
classées par livrable du cahier des charges (§ 7).

| Livrable | Preuve | Contenu |
|---|---|---|
| **Pipeline Jenkins** | `01-jenkins-stage-view.png` | Vue des étapes, builds successifs au vert |
| | `02-jenkins-build-auto.png` | Build déclenché automatiquement par un commit (Poll SCM) |
| | `03-jenkins-qg-bloque.png` | Build arrêté par le Quality Gate : rien n'est déployé |
| **Tests et SonarQube** | `04-jenkins-tests.png` | Résultats JUnit publiés dans Jenkins |
| | `05-sonarqube-overview.png` | Quality Gate *Passed*, couverture ≥ 80 % |
| | `06-sonarqube-qg-conditions.png` | Conditions de « Mobility QG » |
| | `07-sonarqube-activity.png` | Une analyse par build, versionnée par le tag |
| **Images Docker** | `08-dockerhub-tags.png` | Tags `build-sha` + `latest` sur Docker Hub |
| **Déploiement Kubernetes** | `11-k8s-etat.txt` | Pods, Services, volumes du namespace `mobility` |
| | `12-rollout-history.txt` | Révisions reliées aux builds Jenkins (`change-cause`) |
| | `13-rolling-update.txt` | Mise à jour sans interruption observée pod par pod |
| | `14-rollback.txt` | `kubectl rollout undo` et retour à la version précédente |
| **API** | `09-api-health.png`, `10-swagger.png` | Santé + version, documentation Swagger |
| | `16-api-verification.txt` | Chaque endpoint interrogé sur l'API déployée, cas d'erreur 404 / 422 |
| **Stockage** | `15-stockage-verification.txt` | CronJob, journal des passages, données dans PostgreSQL et Cassandra, réplicas |
| **Dashboard métier** | `17-dashboard-verification.txt` | Déploiement, et page exécutée contre l'API réelle : 8 KPI, 7 graphiques, carte, cas « < 20 % » |
| | `20-dashboard-vue-generale.png` | Bandeau de dernière ingestion, 8 KPI, carte |
| | `21-dashboard-fiche-vehicule.png` | Fiche d'un véhicule ouverte par clic sur la carte |
| | `22-dashboard-critiques.png` | Interrupteur « Véhicules critiques (< 20 %) » activé |
| | `23-dashboard-historique.png` | Évolutions (PostgreSQL) et snapshots (Cassandra) |
| **Cassandra** | `18-cassandra-tests.txt` | Journal complet des 5 scénarios ONE / QUORUM / ALL (commandes, `nodetool`, erreurs exactes) |
| **Monitoring** | `19-monitoring-verification.txt` | Cibles Prometheus, règles d'alerte, chaque requête du tableau de bord Grafana, panne Cassandra détectée |
| | `24-grafana-supervision.png` | Tableau de bord Grafana « Supervision Mobility » |
| | `25-grafana-panne-cassandra.png` | Panne d'un nœud : « Nœuds Cassandra prêts » à 2, API et bases toujours OK |
| | `26-prometheus-targets.png` | Cibles Prometheus toutes `UP`, dont l'API (`mobility/backend`, 2/2) |
