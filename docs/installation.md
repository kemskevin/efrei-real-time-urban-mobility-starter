# Installation, configuration et sécurité

Ce document permet de **reconstruire toute la plateforme** à partir du dépôt :
deux VM, la chaîne CI/CD, le cluster, l'application et la supervision.
Remplacer `192.168.213.x` par le sous-réseau de sa propre installation.

## 1. Prérequis

| Élément | Version utilisée | Remarque |
|---|---|---|
| Hyperviseur | VMware Fusion (Mac Apple Silicon) | Tout hyperviseur, ou deux VPS, convient |
| Système des VM | Ubuntu Server 26.04 LTS **ARM64** | Images Docker construites pour l'architecture des VM |
| `vm-ci` | 4 vCPU, 5 Go RAM, 26 Go | Jenkins + SonarQube + builds Docker |
| `vm-k8s` | 4 vCPU, 9 Go RAM, 30 Go | K3s, 3 nœuds Cassandra (~0,9 Go chacun), supervision (~1,2 Go) |
| Comptes | GitHub (fork du starter), Docker Hub (+ access token) | |

Réseau : NAT partagé, IP fixes `192.168.213.10` (vm-ci) et `192.168.213.20`
(vm-k8s), accès SSH par clé depuis le poste de travail.

## 2. vm-k8s : cluster Kubernetes

```bash
# K3s (Kubernetes léger : containerd, CoreDNS, provisionneur de volumes local-path)
curl -sfL https://get.k3s.io | sh -
mkdir -p ~/.kube && sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config && sudo chown $USER ~/.kube/config
echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc && source ~/.bashrc
kubectl get nodes                 # vm-k8s   Ready
kubectl get storageclass          # local-path (default)

# Helm (installation de la supervision)
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash

# Utilisateur dédié au déploiement, utilisé par Jenkins
sudo adduser --disabled-password --gecos "" deploy
sudo mkdir -p /home/deploy/.kube /home/deploy/.ssh
sudo cp /etc/rancher/k3s/k3s.yaml /home/deploy/.kube/config
sudo chown -R deploy:deploy /home/deploy/.kube /home/deploy/.ssh
```

### Secrets de l'application (une seule fois, hors Git)

```bash
kubectl apply -f k8s/00-namespace.yaml
kubectl -n mobility create secret generic postgres-credentials \
  --from-literal=POSTGRES_USER=mobility \
  --from-literal=POSTGRES_DB=mobility \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 24)"
```

Le mot de passe est généré aléatoirement et n'est jamais affiché : PostgreSQL,
l'API et l'ETL le lisent dans ce Secret (`envFrom`). Le Secret de Grafana est
créé à l'étape 5.

## 3. vm-ci : Docker, SonarQube, Jenkins

```bash
# Docker (script officiel) et outils Python
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
sudo apt install -y python3-venv python3-pip git

# SonarQube (Elasticsearch interne : réglage noyau obligatoire)
echo "vm.max_map_count=524288" | sudo tee /etc/sysctl.d/99-sonarqube.conf && sudo sysctl --system
```

`~/sonarqube/docker-compose.yml`, **hors du dépôt** : services
`sonarqube:community` (port 9000) et `postgres:16`, mot de passe de la base dans
`~/sonarqube/.env` (généré par `openssl rand -hex 16`). Puis
`docker compose up -d`.

Configuration de SonarQube (`http://192.168.213.10:9000`) :
1. Projet `urban-mobility` (création manuelle).
2. Jeton d'analyse global (*My Account → Security*), à placer dans Jenkins.
3. Quality Gate **« Mobility QG »**, associé au projet (conditions dans [`tests-qualite.md`](tests-qualite.md)).
4. Webhook vers Jenkins : `http://192.168.213.10:8080/sonarqube-webhook/`.
   Sans lui, l'étape « Quality Gate » attend jusqu'à l'expiration du délai.

Jenkins (installation native, paquet APT LTS, Java 21) :

```bash
sudo apt install -y fontconfig openjdk-21-jre
# + dépôt APT Jenkins LTS (procédure officielle jenkins.io), puis :
sudo apt install -y jenkins
sudo usermod -aG docker jenkins && sudo systemctl restart jenkins
```

Plugins : *SonarQube Scanner*, *SSH Agent*, *Pipeline: Stage View* (en plus
des plugins suggérés). Paramétrage, credentials et job :
[`pipeline.md`](pipeline.md#3-configuration-de-jenkins).

## 4. Premier déploiement

Tout le reste est automatique. Le premier `git push` sur `dev` (ou *Build Now*
dans Jenkins) exécute le pipeline, qui construit et publie les 3 images puis
applique `k8s/*.yaml`. Vérification :

```bash
kubectl -n mobility get pods,svc,pvc
kubectl -n mobility exec cassandra-0 -- nodetool status          # 3 nœuds UN
curl -s http://192.168.213.20:30800/api/health                   # {"status":"ok", "version":"<build>-<sha>", …}
```

Le CronJob alimente les bases toutes les 5 minutes. Pour lancer un passage
sans attendre :

```bash
kubectl -n mobility create job --from=cronjob/etl etl-manuel
```

## 5. Supervision

```bash
kubectl create namespace monitoring
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --version 94.5.0 -n monitoring -f monitoring/values.yaml --wait
kubectl apply -k monitoring/
```

Détails et lecture du mot de passe : [`monitoring/README.md`](../monitoring/README.md).

## 6. Développement local

Chaque composant se lance seul ; seul l'ETL a besoin des bases.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt \
  -r backend/requirements.txt -r data_pipeline/requirements.txt -r frontend/requirements-python.txt

pytest --cov                                   # 219 tests, sans aucune base ni réseau

# Tableau de bord local branché sur l'API déployée
API_URL=http://192.168.213.20:30800 streamlit run frontend/app.py

# API locale (PostgreSQL / Cassandra accessibles, sinon /api/health répond 503)
cp .env.example .env                           # puis adapter ; .env n'est jamais commité
set -a; source .env; set +a
uvicorn backend.app.main:app --reload          # http://localhost:8000/docs
python -m data_pipeline.run                    # un passage de l'ETL
```

## 7. Variables d'environnement

Toutes les valeurs viennent de l'environnement : `.env` en local (modèle
`.env.example`), manifests et Secrets dans Kubernetes. Aucune n'est codée
dans les images.

### Communes à l'ETL et à l'API

| Variable | Défaut | En production (K8s) | Rôle |
|---|---|---|---|
| `POSTGRES_HOST` | `localhost` | `postgres` (Service) | Hôte PostgreSQL |
| `POSTGRES_PORT` | `5432` | `5432` | Port |
| `POSTGRES_DB` | `mobility` | Secret `postgres-credentials` | Base |
| `POSTGRES_USER` | `mobility` | Secret `postgres-credentials` | Utilisateur |
| `POSTGRES_PASSWORD` | *(vide)* | Secret `postgres-credentials` | **Secret** : jamais dans Git |
| `CASSANDRA_HOSTS` | `localhost` | `cassandra-0.cassandra,cassandra-1.cassandra,cassandra-2.cassandra` | Points de contact (liste) |
| `CASSANDRA_PORT` | `9042` | `9042` | Port CQL |
| `CASSANDRA_KEYSPACE` | `mobility` | `mobility` | Keyspace |
| `CASSANDRA_DC` | `dc1` | `dc1` | Datacenter local (politique de répartition) |

### ETL (`data_pipeline/`)

| Variable | Défaut | En production | Rôle |
|---|---|---|---|
| `CASSANDRA_RF` | `1` | `3` | Facteur de réplication à la création du keyspace |
| `CASSANDRA_WRITE_CONSISTENCY` | `LOCAL_QUORUM` | `LOCAL_QUORUM` | Niveau de cohérence des écritures |
| `SNAPSHOT_TTL_S` | `604800` | `604800` | Durée de conservation des snapshots (7 jours) |
| `WEATHER_LATITUDE` / `WEATHER_LONGITUDE` | `48.8566` / `2.3522` | idem | Point météo (Paris) |
| `ETL_RETRY_ATTEMPTS` | `3` | `3` | Tentatives par appel d'API |
| `ETL_RETRY_BASE_DELAY` | `1` | `1` | Attente initiale entre tentatives (s), doublée à chaque fois |
| `LOG_LEVEL` | `INFO` | `INFO` | Niveau de journalisation |

### API (`backend/`)

| Variable | Défaut | En production | Rôle |
|---|---|---|---|
| `APP_VERSION` | `dev` | tag du build (`21-13f7589`) | Renvoyée par `/api/health`, vérifiée par Jenkins |
| `CASSANDRA_READ_CONSISTENCY` | `LOCAL_QUORUM` | `LOCAL_QUORUM` | Niveau de cohérence des lectures |
| `POSTGRES_POOL_MAX` | `5` | `5` | Connexions maximum par pod |

### Tableau de bord (`frontend/`)

| Variable | Défaut | En production | Rôle |
|---|---|---|---|
| `API_URL` | `http://localhost:8000` | `http://backend:8000` | Adresse de l'API (seule source de données) |
| `API_TIMEOUT_S` | `10` | `10` | Délai maximum d'un appel |
| `DASHBOARD_REFRESH_S` | `60` | `60` | Période d'actualisation automatique |
| `APP_VERSION` | `dev` | tag du build | Affichée dans la barre latérale |

## 8. Sécurité

| Règle | Mise en œuvre |
|---|---|
| Aucun secret dans Git | `.env`, `*.pem`, `*.key`, `kubeconfig*` dans `.gitignore`. `.env.example` ne contient que des valeurs factices. Vérification : `git log -p \| grep -iE "password\|token\|secret\|PRIVATE KEY"` ne renvoie que des noms de variables |
| Secrets de l'application | Secrets Kubernetes créés à la main, mots de passe aléatoires jamais affichés |
| Secrets de la CI | Credentials Jenkins (`dockerhub`, `k8s-deploy-ssh`, jeton SonarQube) : injectés par `withCredentials` / `sshagent` / `withSonarQubeEnv`, masqués dans les logs. Docker Hub : **access token**, pas le mot de passe |
| Images | Aucune configuration ni secret copié dans les images. Utilisateur non-root (uid 10001). Images minimales `python:3.14-slim` |
| Moindre privilège | Jenkins déploie avec l'utilisateur `deploy`, par une clé SSH dédiée qui ne vit que dans Jenkins. Conteneurs non-root, `allowPrivilegeEscalation: false` pour PostgreSQL |
| Mot de passe dans les objets | `repr=False` sur les champs mot de passe des classes de configuration : jamais dans les logs ni les traces d'erreur |
| Requêtes SQL / CQL | Texte fixe et paramètres liés (`%(param)s`, requêtes préparées) : pas d'injection possible. Identifiants (keyspace, DC) validés par expression régulière |
| Bases non exposées | PostgreSQL et Cassandra joignables uniquement depuis le cluster |
| GitHub | Dépôt poussé par clé SSH dédiée à vm-ci, sans jeton d'accès personnel |

Points d'attention restants : services exposés en HTTP sans authentification
(réseau privé de TP), PostgreSQL en AppArmor `Unconfined` (voir
[`architecture.md`](architecture.md#7-limites-connues)).
