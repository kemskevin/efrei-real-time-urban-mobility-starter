#!/usr/bin/env bash
# Tests de réplication et de cohérence Cassandra (cahier des charges, § 5.8).
#
# Joue les 5 scénarios obligatoires sur le cluster réel (StatefulSet 3 nœuds,
# keyspace mobility en RF=3) et consigne, pour chaque opération : la commande,
# le niveau de cohérence, l'état des nœuds et le résultat (succès / erreur exacte).
#
# Les pannes sont simulées en réduisant le StatefulSet (kubectl scale) : un
# « kubectl delete pod » ne suffirait pas, le StatefulSet recréerait le pod
# immédiatement. Le cluster est TOUJOURS remis à 3 nœuds en fin de script.
#
# Usage (sur vm-k8s) :  ./cassandra_consistency_tests.sh | tee cassandra-tests.log
set -u

NS=mobility
KS=mobility
TABLE=$KS.cl_test
API=http://localhost:30800
RUN=$(date -u +%H%M)                       # suffixe : ids uniques à chaque exécution

k() { kubectl -n "$NS" "$@"; }
title() { printf '\n\n==================== %s ====================\n' "$*"; }
note() { printf '\n# %s\n' "$*"; }

# Requête CQL : cql <pod coordinateur> <niveau> <requête>
cql() {
  local pod=$1 level=$2 query=$3 out code
  printf '\n[coordinateur %s · CONSISTENCY %s]\n  %s\n' "$pod" "$level" "$query"
  out=$(k exec "$pod" -- env HOME=/tmp cqlsh -e "CONSISTENCY $level; $query" 2>&1)
  code=$?
  printf '%s\n' "$out" | grep -v -e '^Consistency level set' -e '^[[:space:]]*$' | sed 's/^/    /'
  if [ $code -ne 0 ] || printf '%s' "$out" | grep -qE 'Error|Unavailable|NoHostAvailable|Timeout'; then
    echo "  => ÉCHEC"
  else
    echo "  => SUCCÈS"
  fi
}

write() { cql "$1" "$2" "INSERT INTO $TABLE (id, value, written_at) VALUES ('$3', '$4', toTimestamp(now()));"; }
read_row() { cql "$1" "$2" "SELECT id, value, writetime(value) AS ts FROM $TABLE WHERE id = '$3';"; }

# Nombre de nœuds UN vus par un pod (cassandra-0 par défaut)
up_count() { k exec "${1:-cassandra-0}" -- nodetool status "$KS" 2>/dev/null | grep -c '^UN'; }

status() {
  local pod=${1:-cassandra-0}
  printf '\n$ kubectl exec %s -- nodetool status %s   (UN = en service, DN = arrêté)\n' "$pod" "$KS"
  k exec "$pod" -- nodetool status "$KS" 2>&1 | grep -E '^(--|UN|DN|UJ|UL|DL)' | sed 's/^/    /'
}

# Isole cassandra-2 : les deux autres coupent leur gossip, cassandra-2 les voit DN.
# Une lecture en ONE coordonnée par cassandra-2 ne peut alors lire QUE sa copie locale.
isolate_c2() {
  local p i
  for p in cassandra-0 cassandra-1; do
    printf '$ kubectl exec %s -- nodetool disablegossip\n' "$p"; k exec "$p" -- nodetool disablegossip
  done
  for i in $(seq 1 60); do [ "$(up_count cassandra-2)" = "1" ] && break; sleep 2; done
  status cassandra-2
}

rejoin_c2() {
  local p i
  for p in cassandra-0 cassandra-1; do
    printf '$ kubectl exec %s -- nodetool enablegossip\n' "$p"; k exec "$p" -- nodetool enablegossip
  done
  for i in $(seq 1 60); do [ "$(up_count cassandra-2)" = "3" ] && break; sleep 2; done
  status cassandra-2
}

# La ligne est-elle physiquement présente sur le disque d'un nœud ?
local_copy() {
  local pod=$1 id=$2 files
  k exec "$pod" -- nodetool flush "$KS" cl_test
  printf '\n$ kubectl exec %s -- nodetool getsstables %s cl_test %s\n' "$pod" "$KS" "$id"
  files=$(k exec "$pod" -- nodetool getsstables "$KS" cl_test "$id" 2>&1)
  if [ -n "$files" ]; then printf '%s\n' "$files" | sed 's/^/    /'; echo "  => copie présente sur $pod"
  else echo "  => AUCUNE copie sur $pod"; fi
}

scale_to() {
  local n=$1 i
  printf '\n$ kubectl -n %s scale statefulset cassandra --replicas=%s\n' "$NS" "$n"
  k scale statefulset cassandra --replicas="$n"
  for i in 2 1; do
    [ "$i" -ge "$n" ] && k wait --for=delete "pod/cassandra-$i" --timeout=300s >/dev/null 2>&1
  done
  [ "$n" -gt 1 ] && k rollout status statefulset/cassandra --timeout=900s >/dev/null
  for i in $(seq 1 60); do                 # le gossip doit voir exactement n nœuds UN
    [ "$(up_count)" = "$n" ] && break
    sleep 5
  done
  status
}

cleanup() {                                 # quoi qu'il arrive : handoff réactivé, 3 nœuds
  for p in cassandra-0 cassandra-1; do
    k exec "$p" -- nodetool enablegossip >/dev/null 2>&1
    k exec "$p" -- nodetool enablehandoff >/dev/null 2>&1
  done
  if [ "$(k get statefulset cassandra -o jsonpath='{.spec.replicas}')" != "3" ]; then
    note "Nettoyage : remise à 3 nœuds"; scale_to 3
  fi
}
trap cleanup EXIT

title "Préparation  ($(date -u '+%Y-%m-%d %H:%M:%S') UTC)"
k exec cassandra-0 -- env HOME=/tmp cqlsh -e "DESCRIBE KEYSPACE $KS" 2>/dev/null | grep 'CREATE KEYSPACE'
k exec cassandra-0 -- env HOME=/tmp cqlsh -e \
  "CREATE TABLE IF NOT EXISTS $TABLE (id text PRIMARY KEY, value text, written_at timestamp);"
echo "Table de test : $TABLE   (suffixe des identifiants : $RUN)"
status

# -----------------------------------------------------------------------------
title "Scénario 1 — cluster sain (3 nœuds sur 3)"
for level in ONE QUORUM ALL; do
  id="s1-${level,,}-$RUN"
  write cassandra-0 "$level" "$id" "v1"
  read_row cassandra-0 "$level" "$id"
done
printf '\n$ nodetool getendpoints %s cl_test s1-one-%s   (nœuds qui détiennent la ligne)\n' "$KS" "$RUN"
k exec cassandra-0 -- nodetool getendpoints "$KS" cl_test "s1-one-$RUN" | sed 's/^/    /'

# -----------------------------------------------------------------------------
title "Scénario 2 — un nœud indisponible (2 nœuds sur 3)"
scale_to 2
for level in ONE QUORUM ALL; do
  id="s2-${level,,}-$RUN"
  write cassandra-0 "$level" "$id" "v1"
  read_row cassandra-0 "$level" "$id"
done
note "Lecture d'une ligne écrite AVANT la panne, en ALL"
read_row cassandra-0 ALL "s1-all-$RUN"
note "Préparation du scénario 3 : écriture en ONE pendant la panne"
write cassandra-0 ONE "s3-pendant-panne-$RUN" "ecrit-pendant-la-panne"
sleep 12                                   # les indices sont écrits sur disque toutes les 10 s
printf '\n$ nodetool listpendinghints   (indices gardés pour le nœud arrêté)\n'
k exec cassandra-0 -- nodetool listpendinghints 2>&1 | sed 's/^/    /'

# -----------------------------------------------------------------------------
title "Scénario 3 — retour du nœud"
scale_to 3
note "Attente de la livraison des indices (hinted handoff)"
for i in $(seq 1 24); do
  k exec cassandra-0 -- nodetool listpendinghints 2>&1 | grep -qi 'not have any pending hints' && break
  sleep 5
done
printf '\n$ nodetool listpendinghints\n'
k exec cassandra-0 -- nodetool listpendinghints 2>&1 | sed 's/^/    /'
note "La ligne écrite pendant la panne est-elle arrivée sur cassandra-2 (via les indices) ?"
local_copy cassandra-2 "s3-pendant-panne-$RUN"
note "Lecture en ONE sur cassandra-2 isolé (seule sa copie locale peut répondre)"
isolate_c2
read_row cassandra-2 ONE "s3-pendant-panne-$RUN"
rejoin_c2
printf '\n$ nodetool repair -full %s cl_test   (anti-entropie : convergence complète)\n' "$KS"
k exec cassandra-2 -- nodetool repair -full "$KS" cl_test 2>&1 | tail -3 | sed 's/^/    /'

# -----------------------------------------------------------------------------
title "Scénario 4 — deux nœuds indisponibles (1 nœud sur 3)"
scale_to 1
for level in ONE QUORUM ALL; do
  id="s4-${level,,}-$RUN"
  write cassandra-0 "$level" "$id" "v1"
  read_row cassandra-0 "$level" "$id"
done
note "Données écrites avant la panne, lues en ONE sur le seul nœud restant"
read_row cassandra-0 ONE "s1-quorum-$RUN"

note "Effet sur l'application"
printf '\n$ curl %s/api/health\n    ' "$API"; curl -s "$API/api/health"; echo
printf '\n$ curl %s/api/history/snapshots\n    ' "$API"
curl -s -w '   -> HTTP %{http_code}' "$API/api/history/snapshots"; echo
printf '\n$ kubectl create job --from=cronjob/etl etl-panne-%s   (passage du pipeline)\n' "$RUN"
k create job --from=cronjob/etl "etl-panne-$RUN" >/dev/null
k wait --for=condition=complete --timeout=200s "job/etl-panne-$RUN" >/dev/null 2>&1 \
  || k wait --for=condition=failed --timeout=5s "job/etl-panne-$RUN" >/dev/null 2>&1
k logs "job/etl-panne-$RUN" 2>&1 | tail -8 | sed 's/^/    /'
printf '\n$ curl %s/api/ingestion/latest   (statut enregistré dans PostgreSQL)\n    ' "$API"
curl -s "$API/api/ingestion/latest" | python3 -c \
  'import json,sys; r=json.load(sys.stdin); print({k: r[k] for k in ("run_id","status","error","vehicle_count","snapshots_written")})'
k delete job "etl-panne-$RUN" >/dev/null

scale_to 3

# -----------------------------------------------------------------------------
title "Scénario 5 — cohérence : lecture après écriture selon le niveau"
note "Valeur initiale v1 écrite en ALL (3 réplicas à jour)"
ID5="s5-$RUN"
write cassandra-0 ALL "$ID5" "v1"
note "Hinted handoff désactivé sur cassandra-0 et cassandra-1 : le nœud arrêté ne sera PAS rattrapé automatiquement"
for p in cassandra-0 cassandra-1; do printf '$ kubectl exec %s -- nodetool disablehandoff\n' "$p"; k exec "$p" -- nodetool disablehandoff; done
scale_to 2
note "Mise à jour v2 en QUORUM pendant que cassandra-2 est arrêté (2 réplicas sur 3 : OK)"
write cassandra-0 QUORUM "$ID5" "v2"
scale_to 3
note "cassandra-2 isolé : lecture en ONE = sa seule copie, restée à v1 (W=2 + R=1 = 3, pas > RF)"
isolate_c2
read_row cassandra-2 ONE "$ID5"
rejoin_c2
note "Lecture en QUORUM : 2 réplicas sur 3 ; au moins un a v2 (W=2 + R=2 = 4 > RF) -> toujours à jour"
read_row cassandra-2 QUORUM "$ID5"
note "Lecture en ALL : les 3 réplicas comparés, écart détecté -> read repair de cassandra-2"
read_row cassandra-2 ALL "$ID5"
note "cassandra-2 de nouveau isolé : sa copie locale est désormais v2"
isolate_c2
read_row cassandra-2 ONE "$ID5"
rejoin_c2
for p in cassandra-0 cassandra-1; do k exec "$p" -- nodetool enablehandoff; done
echo "Hinted handoff réactivé."

title "Fin  ($(date -u '+%Y-%m-%d %H:%M:%S') UTC)"
status
