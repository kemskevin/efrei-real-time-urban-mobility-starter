# Pipeline Jenkins

Fichier : [`Jenkinsfile`](../Jenkinsfile) (pipeline déclaratif, à la racine du dépôt).
Job Jenkins : `urban-mobility` sur `http://192.168.213.10:8080`.

## 1. Déclenchement

- **Poll SCM** `H/2 * * * *` : Jenkins interroge GitHub toutes les ~2 minutes
  et lance un build à chaque nouveau commit sur `dev`. Un webhook GitHub
  serait plus réactif, mais `vm-ci` est derrière le NAT du poste et n'est pas
  joignable depuis Internet.
- `disableConcurrentBuilds()` : un seul déploiement à la fois. Un deuxième
  commit attend la fin du build en cours.
- `timeout(30 min)`, `timestamps()`, 20 derniers builds conservés.

## 2. Étapes

```
Checkout → Préparation → Tests → Analyse SonarQube → Quality Gate
→ Build Docker → Publication Docker Hub → Déploiement Kubernetes → Vérification
```

| # | Étape | Ce qu'elle fait | Échec si… |
|---|---|---|---|
| 1 | **Checkout** | Récupère le commit ; calcule `IMAGE_TAG = <n° de build>-<SHA court>` (ex. `21-13f7589`) | — |
| 2 | **Préparation** | Environnement virtuel Python, installation des dépendances des 3 composants et des outils de test | dépendance introuvable |
| 3 | **Tests** | `pytest --cov` : 219 tests, rapport `coverage.xml` (pour SonarQube) et `reports/junit.xml` (publié dans Jenkins, onglet *Tests*) | un test échoue |
| 4 | **Analyse SonarQube** | `sonar-scanner` avec `sonar-project.properties` ; version analysée = `IMAGE_TAG` | erreur d'analyse |
| 5 | **Quality Gate** | `waitForQualityGate abortPipeline: true` : attend le verdict que SonarQube envoie par webhook | **Quality Gate refusé → pipeline arrêté** |
| 6 | **Build Docker** | Boucle sur `IMAGES = backend:backend etl:data_pipeline frontend:frontend` : une image par composant, taguée `IMAGE_TAG` et `latest`, `APP_VERSION` injectée | Dockerfile en erreur |
| 7 | **Publication Docker Hub** | `docker login` avec le credential `dockerhub` (access token), `docker push` des deux tags | authentification refusée |
| 8 | **Déploiement Kubernetes** | Remplace `__DOCKERHUB_USER__` et `__IMAGE_TAG__` dans des **copies** des manifests (`build/k8s/`), les copie par SSH sur vm-k8s (utilisateur `deploy`), `kubectl apply`, puis attend `rollout status` de l'API et du tableau de bord (180 s max.) | pods jamais prêts |
| 9 | **Vérification** | `/api/health` doit renvoyer **exactement** la version construite ; tableau de bord `/_stcore/health` = `ok` ; `/metrics` expose des métriques ; affiche l'état des objets du namespace | mauvaise version en ligne |
| — | `post` | `docker logout`, `docker image prune` (le disque de vm-ci reste propre) ; message de succès ou d'échec | — |

Règle centrale : **une étape en échec arrête tout ce qui suit**. Des tests
rouges ou un Quality Gate refusé empêchent la construction des images. La
version en production ne change donc pas.
Preuve : `preuves/03-jenkins-qg-bloque.png`, où le build #13 a été bloqué par
19 problèmes de qualité. Ils ont été corrigés et le build suivant est passé.

## 3. Configuration de Jenkins

### Credentials (*Manage Jenkins → Credentials → System → Global*)

Noms uniquement : les valeurs ne sont stockées que dans le coffre de Jenkins.

| ID | Type | Contenu (non versionné) | Utilisé par |
|---|---|---|---|
| `dockerhub` | Username with password | Utilisateur Docker Hub + **access token** Docker Hub | Publication Docker Hub (`withCredentials`) |
| `k8s-deploy-ssh` | SSH Username with private key | Utilisateur `deploy` + clé privée dédiée, dont la clé publique est dans `~deploy/.ssh/authorized_keys` sur vm-k8s | Déploiement et vérification (`sshagent`) |
| `sonar-token` | Secret text | Jeton d'analyse SonarQube | Serveur SonarQube (`withSonarQubeEnv`) |

### Outils et serveurs

| Réglage | Valeur |
|---|---|
| *System → SonarQube servers* | Nom `sonarqube`, URL `http://localhost:9000`, jeton `sonar-token` |
| *Tools → SonarQube Scanner* | Nom `sonar-scanner`, installation automatique |
| Utilisateur système `jenkins` | Membre du groupe `docker` (construction des images) |

### Job

*New Item → Pipeline* `urban-mobility` → *Pipeline script from SCM* → Git →
URL du dépôt, branche `*/dev`, chemin `Jenkinsfile`. Un premier *Build Now*
enregistre le déclencheur Poll SCM.

### Variables du Jenkinsfile (non secrètes)

| Variable | Valeur | Rôle |
|---|---|---|
| `DOCKERHUB_USER` | `drkems` | Espace Docker Hub des images |
| `IMAGES` | `backend:backend etl:data_pipeline frontend:frontend` | `nom:dossier du Dockerfile` : ajouter une image = ajouter un mot |
| `K8S_HOST` | `192.168.213.20` | Cluster cible (seule valeur à changer pour un VPS) |
| `DEPLOY_USER` | `deploy` | Utilisateur SSH de déploiement |
| `APP_URL` / `DASHBOARD_URL` | `:30800` / `:30501` | Vérifications après déploiement |

## 4. Traçabilité

Le même tag relie le commit, le build Jenkins, l'analyse SonarQube, les images
Docker Hub, la révision Kubernetes (`change-cause`) et la version renvoyée par
l'application. Tableau détaillé, rolling update et procédures de rollback :
[`deploiement-rollback.md`](deploiement-rollback.md).

Images publiées :
- [drkems/mobility-backend](https://hub.docker.com/r/drkems/mobility-backend/tags)
- [drkems/mobility-etl](https://hub.docker.com/r/drkems/mobility-etl/tags)
- [drkems/mobility-frontend](https://hub.docker.com/r/drkems/mobility-frontend/tags)

## 5. Pourquoi ces choix

- **Images taguées `build-sha` et non `latest` seul** : `latest` ne dit pas
  quel code tourne et rend le rollback impossible à cibler. Le tag unique
  permet de revenir exactement à une version.
- **Manifests copiés puis modifiés dans `build/`** : les fichiers suivis par Git
  gardent leurs marqueurs (`__IMAGE_TAG__`). Le dépôt n'est jamais modifié
  par le pipeline.
- **Vérification de la version après déploiement** : `rollout status` prouve
  que des pods sont prêts, pas que ce sont les bons. Comparer `/api/health` au
  tag construit le prouve.
- **Un seul Jenkinsfile pour 3 images** : la boucle sur `IMAGES` évite de
  dupliquer les étapes, et ajouter un composant tient en une ligne.
