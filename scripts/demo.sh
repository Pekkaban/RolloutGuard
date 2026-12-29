#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for tool in docker kind kubectl python3; do
  command -v "$tool" >/dev/null || { echo "Install $tool first" >&2; exit 1; }
done
name="rolloutguard-$(python3 -c 'import secrets; print(secrets.token_hex(5))')"
work=$(mktemp -d)
export KUBECONFIG="$work/config"
ctx="kind-$name"
ns=rolloutguard
k() { kubectl --context "$ctx" -n "$ns" "$@"; }
created=0
cleanup() {
  status=$?
  trap - EXIT
  set +e
  if [[ $created == 1 ]]; then
    if [[ $status != 0 ]]; then
      k get pods,svc -o wide
      k get events --sort-by=.lastTimestamp | tail -25
      k logs deployment/prometheus --tail=30
      k logs deployment/candidate --tail=20
    fi
    if [[ ${KEEP_CLUSTER:-0} == 1 ]]; then
      echo "Inspect with: export KUBECONFIG=$KUBECONFIG"
      echo "Prometheus: kubectl -n $ns port-forward service/prometheus 9090:9090"
      echo "Cleanup: kind delete cluster --name $name --kubeconfig $KUBECONFIG"
      exit "$status"
    fi
    kind delete cluster --name "$name" --kubeconfig "$KUBECONFIG" || status=1
  fi
  rm -f "$KUBECONFIG"
  rmdir "$work" || true
  exit "$status"
}
trap cleanup EXIT
docker build -t rolloutguard:lab .
kind create cluster --name "$name" --kubeconfig "$KUBECONFIG" --wait 100s
created=1
kind load docker-image rolloutguard:lab --name "$name"
kubectl --context "$ctx" create namespace "$ns"
k create configmap monitoring --from-file=monitoring/prometheus.yml --from-file=monitoring/rules.yml
k apply -f k8s/prometheus.yaml -f k8s/live.yaml
for slot in stable candidate; do
  sed "s/__SLOT__/$slot/g" k8s/quotes.yaml.in | k apply -f -
done
for app in stable candidate prometheus; do
  k rollout status "deployment/$app" --timeout=150s
done
k exec deployment/prometheus -- /bin/promtool check config /etc/prometheus/prometheus.yml
python3 -m rg.release --context "$ctx"
