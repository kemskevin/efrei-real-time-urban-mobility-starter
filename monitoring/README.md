# Monitoring (Prometheus + Grafana)

Supervision **technique** du projet. Explications, choix et résultats :
[`docs/monitoring.md`](../docs/monitoring.md).

| Fichier | Rôle |
|---|---|
| `values.yaml` | Valeurs du chart `kube-prometheus-stack` 94.5.0 : Prometheus, Grafana, Prometheus Operator, kube-state-metrics, node-exporter |
| `servicemonitor-backend.yaml` | Déclare `/metrics` de l'API comme cible de Prometheus |
| `alerts.yaml` | 11 règles d'alerte (`PrometheusRule`) : disponibilité, Cassandra, pipeline, performance |
| `dashboards/mobility-supervision.json` | Tableau de bord Grafana « Supervision Mobility » (25 panneaux), versionné |
| `kustomization.yaml` | Regroupe les trois objets ci-dessus ; le tableau de bord devient une ConfigMap chargée automatiquement par Grafana |

## Installation (sur vm-k8s)

```bash
# 1. Mot de passe admin de Grafana : aléatoire, dans un Secret, jamais dans Git
kubectl create namespace monitoring
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"

# 2. La stack
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --version 94.5.0 -n monitoring -f monitoring/values.yaml --wait

# 3. Nos objets : cible API, alertes, tableau de bord
kubectl apply -k monitoring/
```

## Accès

| Outil | URL |
|---|---|
| Grafana | `http://192.168.213.20:30300` (utilisateur `admin`) → *Dashboards → Supervision Mobility* |
| Prometheus | `http://192.168.213.20:30900` (*Status → Targets*, *Alerts*) |

Lire le mot de passe Grafana :

```bash
kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d; echo
```

## Modifier le tableau de bord

Grafana recharge la ConfigMap : modifier `dashboards/mobility-supervision.json`
(ou exporter le JSON depuis Grafana, *Share → Export*), puis
`kubectl apply -k monitoring/`.
