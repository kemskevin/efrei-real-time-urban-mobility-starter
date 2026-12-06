# Déploiement et rollback

## 1. Chaîne de déploiement

Chaque `git push` sur la branche `dev` déclenche automatiquement le pipeline
Jenkins (scrutation `pollSCM` toutes les ~2 min, la VM n'étant pas joignable
par un webhook GitHub) :

```
Checkout → Préparation → Tests (pytest + couverture) → Analyse SonarQube
→ Quality Gate (bloquant) → Build Docker → Publication Docker Hub
→ Déploiement Kubernetes → Vérification
```

Si une étape échoue (tests rouges, Quality Gate refusé, push refusé…), le
pipeline s'arrête **avant** le déploiement : la version en production ne
change pas.

## 2. Traçabilité d'une version

Chaque build produit un tag unique `<numéro de build>-<SHA court du commit>`,
par exemple `6-76ee147`. Ce même identifiant se retrouve à tous les niveaux :

| Niveau | Où le lire | Valeur observée (build #6) |
|---|---|---|
| Git | `git log --oneline` | commit `76ee147` |
| Jenkins | build #6, « Version construite » | `6-76ee147` |
| SonarQube | projet urban-mobility → Activity | version `6-76ee147` |
| Docker Hub | `drkems/mobility-backend` → Tags | `6-76ee147` (+ `latest`) |
| Kubernetes | image du Deployment | `docker.io/drkems/mobility-backend:6-76ee147` |
| Application | `GET /api/health` | `{"status":"ok","version":"6-76ee147"}` |

Commandes de vérification (sur vm-k8s) :

```bash
kubectl -n mobility get deploy backend -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
curl -s http://192.168.213.20:30800/api/health; echo
kubectl -n mobility exec deploy/backend -- python --version   # Python 3.14.x
```

L'étape « Vérification » du pipeline fait ce contrôle automatiquement : elle
échoue si `/api/health` ne renvoie pas exactement la version construite.

## 3. Mise à jour sans interruption (rolling update)

Le Deployment `backend` (2 réplicas) utilise :

- `maxSurge: 1` : un seul nouveau pod est créé à la fois ;
- `maxUnavailable: 0` : un ancien pod n'est arrêté qu'une fois le nouveau
  **prêt** (readiness probe `/api/health` au vert).

Observé avec `kubectl -n mobility get pods -w` pendant le build #6 :

```
backend-c4b4456dc-mlbvn   0/1   ContainerCreating   0   0s    ← nouveau pod
backend-c4b4456dc-mlbvn   1/1   Running             0   17s   ← prêt
backend-9cbc547d9-lvvvk   1/1   Terminating         0   9h    ← alors seulement, arrêt d'un ancien
backend-c4b4456dc-l464x   0/1   ContainerCreating   0   0s    ← 2e nouveau pod
...
```

Il y a toujours au moins 2 pods prêts : aucune coupure de service.

> Le statut `Error` affiché par les anciens pods à leur arrêt n'est pas un
> plantage : Uvicorn s'arrête proprement sur SIGTERM puis sort avec le code
> 143 (128 + 15), que Kubernetes classe en `Error`.

## 4. Procédures de rollback

### 4.1 Rollback d'urgence : `kubectl rollout undo`

Kubernetes conserve les anciennes révisions du Deployment
(`revisionHistoryLimit: 5`). Revenir à la précédente ne nécessite ni rebuild
ni nouvelle image :

```bash
kubectl -n mobility rollout history deployment/backend      # révisions disponibles
kubectl -n mobility rollout undo deployment/backend          # révision précédente
# ou : kubectl -n mobility rollout undo deployment/backend --to-revision=<N>
kubectl -n mobility rollout status deployment/backend        # attendre la fin
curl -s http://192.168.213.20:30800/api/health; echo         # contrôler la version
```

Test réalisé (sortie complète : `docs/preuves/14-rollback.txt`) :

```
== Avant
{"status":"ok","version":"7-7cd0beb"}
== Rollback : kubectl -n mobility rollout undo deployment/backend
deployment "backend" successfully rolled out
== Après rollback (3 requêtes)
{"status":"ok","version":"6-76ee147"}        ← version précédente, sans rebuild
== Retour à la dernière version : kubectl -n mobility rollout undo deployment/backend
== Final (3 requêtes)
{"status":"ok","version":"7-7cd0beb"}
```

Le rollback est lui aussi un rolling update (même stratégie, sans coupure).

> **Attendre quelques secondes avant de contrôler la version.**
> `rollout status` rend la main dès que les nouveaux pods sont prêts, mais
> un ancien pod en cours d'arrêt peut encore recevoir quelques requêtes le
> temps que kube-proxy mette à jour ses règles. Observé lors d'un premier
> essai : un `curl` immédiat renvoyait encore l'ancienne version. D'où la
> procédure : `rollout status`, pause de 5 s, puis plusieurs requêtes.

**Limites :**

- il **ne repasse pas** par les tests ni par le Quality Gate ;
- il **n'est pas durable** : le prochain build Jenkins redéploie le contenu de
  la branche `dev` ;
- `kubectl` avertit que l'annotation `last-applied-configuration` n'est pas
  mise à jour : elle décrit encore la version appliquée par Jenkins. Sans
  conséquence ici, car Jenkins réapplique toujours des manifests complets,
  mais cela confirme que l'état « officiel » doit rester celui décrit dans Git.

### 4.2 Correction définitive : `git revert`

```bash
git revert <sha-du-commit-fautif>     # crée un commit qui annule le changement
git push origin dev                   # déclenche le pipeline complet
```

La version corrigée repasse par toute la chaîne (tests, Quality Gate, image
taguée, déploiement, vérification). Git, source de vérité, reflète alors la
version réellement en production.

### 4.3 Comparaison

| | `kubectl rollout undo` | `git revert` + push |
|---|---|---|
| Délai | quelques secondes | un cycle CI complet (~1–2 min) |
| Tests + Quality Gate | non | oui |
| Durable | non | oui |
| Usage | rétablir le service en urgence | correction définitive |

En incident : `rollout undo` d'abord pour rétablir le service, puis
`git revert` pour aligner Git sur la version saine.

## 5. Historique des révisions lisible

Le manifest `k8s/30-backend.yaml` porte l'annotation
`kubernetes.io/change-cause: "Jenkins build <tag>"`, renseignée par Jenkins.
`kubectl rollout history` affiche ainsi la version de chaque révision au lieu
de `<none>` :

```
REVISION  CHANGE-CAUSE
5         <none>                    ← déployée avant l'ajout de l'annotation
10        <none>
11        Jenkins build 7-7cd0beb
```

À noter : lors d'un `rollout undo`, la révision restaurée reçoit un **nouveau
numéro** (la révision 6 devient la 8, puis la 10…) ; les numéros ne font que
croître. Les révisions antérieures au build #7 n'ont pas d'annotation, d'où
`<none>`.

## 6. Preuves

Sorties de commandes (texte, dans `docs/preuves/`) :

- `11-k8s-etat.txt` : Deployment, ReplicaSets, pods, Service + `/api/health` ;
- `12-rollout-history.txt` : historique des révisions après le build #7 ;
- `13-rolling-update.txt` : `kubectl get pods -w` pendant le rollback et le retour ;
- `14-rollback.txt` : version avant / après `rollout undo` / après retour.

Captures d'écran :

- `01-jenkins-stage-view.png` : builds #1 à #7 (échecs puis succès) ;
- `02-jenkins-build-auto.png` : build déclenché par un changement de code ;
- `03-jenkins-qg-bloque.png` : build #1 arrêté par le Quality Gate ;
- `04-jenkins-tests.png` : 65 tests, 0 échec ;
- `05-sonarqube-overview.png` : Quality Gate « Passed », couverture ≥ 80 % ;
- `06-sonarqube-qg-conditions.png` : historique du Quality Gate (1 version refusée, 5 validées) ;
- `07-sonarqube-activity.png` : versions analysées ;
- `08-dockerhub-tags.png` : tags `<build>-<sha>` et `latest` ;
- `09-api-health.png` / `10-swagger.png` : API déployée.
