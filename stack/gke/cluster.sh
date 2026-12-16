#!/usr/bin/env bash
# Match me on GKE: the infrastructure, and the time boxes that keep it cheap.
#
#   gke/cluster.sh setup              one-time: APIs, network, IAM, registries, secrets, the cluster and its node pools
#   gke/cluster.sh up [hours=2]       scale the CPU pool to 2 nodes and set the cluster's deadline (then gke/deploy.sh)
#   gke/cluster.sh gpu [minutes=60]   allow the GPU pool one spot L4 node and run the real models until the GPU deadline
#   gke/cluster.sh gpu-off            stub models again, GPU node released
#   gke/cluster.sh down               everything to zero now: GPU off, CPU pool 0 nodes, the load balancer deleted
#   gke/cluster.sh allow-me           re-allow your current IP (control plane + the site's load balancer)
#   gke/cluster.sh ui                 port-forward Grafana :3000, Jaeger :16686, Prometheus :9090 to this laptop
#   gke/cluster.sh status             nodes, pods, deadlines, what it costs while up
#   gke/cluster.sh destroy            delete the cluster (disks, data and the load balancer go with it)
#
# Design (why each piece is there):
#   network   own VPC + subnet with secondary ranges for pods/services; nodes have NO public IPs and there is NO NAT:
#             nothing in the cluster can reach the internet. Images come from Artifact Registry (ours, plus a remote
#             repository that proxies Docker Hub) and Google APIs through Private Google Access. Models are baked
#             into the GPU image at build time, so serving needs no downloads.
#   access    the control plane only accepts kubectl from your IP (authorized networks); the only public entry is one
#             L4 load balancer for the site + API, whose firewall admits only your IP (loadBalancerSourceRanges).
#             Grafana, Jaeger and Prometheus have no external address at all: `ui` port-forwards them.
#   identity  nodes run as a dedicated service account with only log/metric writing and image pulling. Pods use
#             Workload Identity: a Kubernetes service account is granted exactly one Secret Manager secret, or (the
#             deadline job) a custom role that can only resize node pools. No keys anywhere.
#   secrets   Secret Manager, mounted as files by GKE's Secret Manager add-on (CSI). Never in images, git or env.
#   pods      Dataplane V2 enforces NetworkPolicies: each namespace denies all ingress, then allows the exact flows.
#   cost      spot nodes; the CPU pool and the GPU pool scale to zero; a CronJob in the cluster enforces the deadlines
#             (laptop on or off), and the budget kill switch also zeroes node pools and deletes load balancers.
set -euo pipefail
export PATH="$HOME/google-cloud-sdk/bin:$PATH"
HERE=$(cd "$(dirname "$0")" && pwd)
PROJECT=${PROJECT:?set PROJECT to your GCP project id}; REGION=${REGION:-us-central1}; ZONE=${ZONE:-us-central1-a}; CLUSTER=${CLUSTER:-matchme}
NET=matchme-vpc; SUBNET=matchme-$REGION; NODE_SA=gke-nodes@$PROJECT.iam.gserviceaccount.com
LAB=${SLM_LAB_DIR:-$HOME/portfolio/slm-lab}
G="gcloud --project $PROJECT"
my_ip() { curl -s https://api.ipify.org; }
pnum() { $G projects describe "$PROJECT" --format="value(projectNumber)"; }
creds() { $G container clusters get-credentials "$CLUSTER" --zone "$ZONE" >/dev/null 2>&1; }
principal() { echo "principal://iam.googleapis.com/projects/$(pnum)/locations/global/workloadIdentityPools/$PROJECT.svc.id.goog/subject/ns/$1/sa/$2"; }
secret() {  # secret <name> <value>: create once (an existing secret keeps its value)
  $G secrets describe "$1" >/dev/null 2>&1 || printf '%s' "$2" | $G secrets create "$1" --replication-policy=user-managed --locations="$REGION" --data-file=- >/dev/null
}
grant_secret() {  # grant_secret <secret> <namespace> <ksa>
  $G secrets add-iam-policy-binding "$1" --member "$(principal "$2" "$3")" --role roles/secretmanager.secretAccessor >/dev/null
}
deadline() {  # deadline <key> <epoch>: the in-cluster CronJob (ops/deadline) acts on it
  # create it only if missing: re-applying it would reset the other deadline to 0 (= no deadline)
  kubectl -n ops get configmap deadlines >/dev/null 2>&1 || \
    kubectl -n ops create configmap deadlines --from-literal=cluster_end=0 --from-literal=gpu_end=0 >/dev/null
  kubectl -n ops patch configmap deadlines --type merge -p "{\"data\":{\"$1\":\"$2\"}}" >/dev/null
}

case "${1:-status}" in
setup)
  IP=$(my_ip); echo "your IP: $IP"
  $G services enable container.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
    secretmanager.googleapis.com compute.googleapis.com iam.googleapis.com >/dev/null

  # --- network: private, no NAT
  $G compute networks describe $NET >/dev/null 2>&1 || $G compute networks create $NET --subnet-mode custom >/dev/null
  $G compute networks subnets describe $SUBNET --region $REGION >/dev/null 2>&1 || \
    $G compute networks subnets create $SUBNET --network $NET --region $REGION --range 10.10.0.0/20 \
      --secondary-range pods=10.20.0.0/16,services=10.30.0.0/20 --enable-private-ip-google-access >/dev/null

  # --- registries: our images, and a Docker Hub proxy (private nodes can't reach Docker Hub themselves)
  $G artifacts repositories describe matchme --location $REGION >/dev/null 2>&1 || \
    $G artifacts repositories create matchme --location $REGION --repository-format docker --description "Match me images" >/dev/null
  $G artifacts repositories describe dockerhub --location $REGION >/dev/null 2>&1 || \
    $G artifacts repositories create dockerhub --location $REGION --repository-format docker --mode remote-repository \
      --remote-docker-repo DOCKER-HUB --description "Docker Hub, proxied" >/dev/null

  # --- node identity: least privilege (not the default compute account, which is a project Editor)
  $G iam service-accounts describe $NODE_SA >/dev/null 2>&1 || $G iam service-accounts create gke-nodes --display-name "GKE nodes (matchme)" >/dev/null
  for role in roles/logging.logWriter roles/monitoring.metricWriter roles/monitoring.viewer \
              roles/stackdriver.resourceMetadata.writer roles/artifactregistry.reader; do
    $G projects add-iam-policy-binding $PROJECT --member serviceAccount:$NODE_SA --role $role --condition None >/dev/null
  done

  # --- secrets (values generated here; the SLM token is the one slm-lab/.env already uses)
  set -a; source "$LAB/.env"; set +a
  secret slm-server-token "$SLM_SERVER_TOKEN"
  secret postgres-password "$(openssl rand -hex 24)"
  secret grafana-admin "$(openssl rand -hex 16)"
  secret ip-salt "$(openssl rand -hex 16)"

  # --- the cluster: zonal (covered by GKE's free tier management credit), private nodes, Dataplane V2, Workload Identity
  if ! $G container clusters describe $CLUSTER --zone $ZONE >/dev/null 2>&1; then
    $G container clusters create $CLUSTER --zone $ZONE --release-channel regular \
      --network $NET --subnetwork $SUBNET --enable-ip-alias --cluster-secondary-range-name pods --services-secondary-range-name services \
      --enable-private-nodes --enable-master-authorized-networks --master-authorized-networks "$IP/32" \
      --enable-dataplane-v2 --workload-pool "$PROJECT.svc.id.goog" --enable-secret-manager \
      --enable-shielded-nodes --shielded-secure-boot --shielded-integrity-monitoring \
      --service-account $NODE_SA --machine-type e2-standard-2 --spot --num-nodes 2 --disk-type pd-standard --disk-size 30 \
      --logging SYSTEM --monitoring SYSTEM --no-enable-managed-prometheus \
      --labels app=matchme,purpose=demo
  fi
  # GPU pool: one spot L4 at most, in whichever zone has one; empty unless `gpu` opens it
  $G container node-pools describe gpu --cluster $CLUSTER --zone $ZONE >/dev/null 2>&1 || \
    $G container node-pools create gpu --cluster $CLUSTER --zone $ZONE --node-locations us-central1-a,us-central1-b,us-central1-c \
      --machine-type g2-standard-4 --accelerator type=nvidia-l4,count=1,gpu-driver-version=latest --spot \
      --num-nodes 0 --enable-autoscaling --total-min-nodes 0 --total-max-nodes 1 --location-policy ANY \
      --service-account $NODE_SA --disk-type pd-balanced --disk-size 80 --shielded-secure-boot --shielded-integrity-monitoring \
      --node-labels pool=gpu --labels app=matchme,purpose=serve
  creds

  # --- Workload Identity grants: each pod gets exactly what it reads
  grant_secret slm-server-token matchme slm-server
  grant_secret slm-server-token matchme slm-lab
  grant_secret slm-server-token matchme shadow-scorer
  grant_secret postgres-password data postgres
  grant_secret postgres-password matchme gateway
  grant_secret postgres-password matchme dataset-sink
  grant_secret postgres-password matchme shadow-scorer
  grant_secret ip-salt matchme gateway
  grant_secret grafana-admin observability grafana
  # the deadline job: a custom role that can read the cluster and resize its node pools, nothing else
  $G iam roles describe gkeDeadline >/dev/null 2>&1 || $G iam roles create gkeDeadline --title "GKE deadline: resize node pools" \
    --permissions container.clusters.get,container.clusters.update,container.operations.get >/dev/null
  # (through a Google service account the pod impersonates: works for every API, including GKE's own)
  DL_SA=gke-deadline@$PROJECT.iam.gserviceaccount.com
  $G iam service-accounts describe $DL_SA >/dev/null 2>&1 || $G iam service-accounts create gke-deadline --display-name "GKE deadline job" >/dev/null
  $G projects add-iam-policy-binding $PROJECT --member serviceAccount:$DL_SA --role "projects/$PROJECT/roles/gkeDeadline" --condition None >/dev/null
  $G iam service-accounts add-iam-policy-binding $DL_SA --role roles/iam.workloadIdentityUser \
    --member "serviceAccount:$PROJECT.svc.id.goog[ops/deadline]" >/dev/null
  echo "setup done. Next: gke/build.sh, then gke/cluster.sh up 2 && gke/deploy.sh"
  ;;

up)
  H=${2:-2}; creds
  $G container clusters resize $CLUSTER --zone $ZONE --node-pool default-pool --num-nodes 2 --quiet >/dev/null
  END=$(( $(date +%s) + H * 3600 ))
  kubectl get ns ops >/dev/null 2>&1 && deadline cluster_end $END
  echo "CPU pool: 2 spot nodes until $(date -r $END '+%H:%M') (the ops/deadline CronJob scales it to 0 then). Next: gke/deploy.sh"
  ;;

gpu)
  M=${2:-60}; creds
  END=$(( $(date +%s) + M * 60 ))
  deadline gpu_end $END
  $G container clusters update $CLUSTER --zone $ZONE --node-pool gpu --enable-autoscaling --total-min-nodes 0 --total-max-nodes 1 \
    --location-policy ANY --quiet >/dev/null
  kubectl -n matchme scale deployment slm-server-gpu --replicas 1
  echo "GPU until $(date -r $END '+%H:%M'): a spot L4 node is being requested (~5-10 min with the image pull)."
  echo "Traffic stays on the stub until the real server is Ready, then moves over."
  if kubectl -n matchme rollout status deployment slm-server-gpu --timeout=25m; then
    kubectl -n matchme patch service slm-server -p '{"spec":{"selector":{"app":"slm-server","mode":"real"}}}' >/dev/null
    echo "real models serving (service slm-server -> mode=real)"
  else
    echo "the GPU server isn't ready after 25 min (no spot L4?); still on the stub. gke/cluster.sh gpu-off to stop trying."
  fi
  ;;

gpu-off)
  creds
  kubectl -n matchme patch service slm-server -p '{"spec":{"selector":{"app":"slm-server","mode":"stub"}}}'
  kubectl -n matchme scale deployment slm-server-gpu --replicas 0
  $G container clusters update $CLUSTER --zone $ZONE --node-pool gpu --no-enable-autoscaling --quiet >/dev/null 2>&1 || true
  $G container clusters resize $CLUSTER --zone $ZONE --node-pool gpu --num-nodes 0 --quiet >/dev/null
  deadline gpu_end 0
  echo "GPU off: stub models, GPU pool at 0 nodes."
  ;;

down)
  creds || true
  kubectl -n matchme scale deployment slm-server-gpu --replicas 0 >/dev/null 2>&1 || true
  kubectl -n matchme delete service edge --ignore-not-found >/dev/null 2>&1 || true   # the load balancer bills by the hour
  $G container clusters update $CLUSTER --zone $ZONE --node-pool gpu --no-enable-autoscaling --quiet >/dev/null 2>&1 || true
  for pool in gpu default-pool; do $G container clusters resize $CLUSTER --zone $ZONE --node-pool $pool --num-nodes 0 --quiet >/dev/null; done
  echo "down: 0 nodes, no load balancer. Left: the control plane (free tier), disks (~\$0.50/month), images (~\$1/month)."
  ;;

allow-me)
  IP=$(my_ip)
  $G container clusters update $CLUSTER --zone $ZONE --enable-master-authorized-networks --master-authorized-networks "$IP/32" >/dev/null
  creds
  kubectl -n matchme patch service edge -p "{\"spec\":{\"loadBalancerSourceRanges\":[\"$IP/32\"]}}" 2>/dev/null || true
  echo "allowed $IP (control plane + site load balancer)"
  ;;

ui)
  creds
  echo "Grafana http://127.0.0.1:3000  Jaeger http://127.0.0.1:16686  Prometheus http://127.0.0.1:9090   (Ctrl-C closes)"
  echo "Grafana login: admin / \$($G secrets versions access latest --secret grafana-admin)"
  kubectl -n observability port-forward svc/grafana 3000:3000 >/dev/null &
  kubectl -n observability port-forward svc/jaeger 16686:16686 >/dev/null &
  kubectl -n observability port-forward svc/prometheus 9090:9090 >/dev/null &
  trap 'kill $(jobs -p) 2>/dev/null' EXIT INT TERM; wait
  ;;

status)
  $G container clusters describe $CLUSTER --zone $ZONE --format="value(status,currentMasterVersion)" 2>/dev/null || { echo "no cluster"; exit 0; }
  $G container node-pools list --cluster $CLUSTER --zone $ZONE --format="table(name,config.machineType,config.spot,autoscaling.enabled)"
  creds
  kubectl get nodes -o wide 2>/dev/null | awk '{print $1,$2,$5,$6}' | column -t
  kubectl -n ops get configmap deadlines -o jsonpath='{.data}' 2>/dev/null | python3 -c "
import json,sys,time
d=json.loads(sys.stdin.read() or '{}')
for k,v in d.items(): v=int(v); print(f'  {k}: ' + ('off' if v==0 else time.strftime('%H:%M', time.localtime(v)) + (' (passed)' if v<time.time() else '')))" || true
  kubectl get pods -A -l 'app.kubernetes.io/part-of=matchme' -o wide 2>/dev/null | awk '{print $1,$2,$3,$4,$5,$8}' | column -t
  kubectl -n matchme get service edge -o jsonpath='{"site: http://"}{.status.loadBalancer.ingress[0].ip}{"\n"}' 2>/dev/null || true
  echo "cost while up: ~\$0.05/h (2 spot e2-standard-2 + disks) + ~\$0.03/h load balancer; GPU adds ~\$0.30/h"
  ;;

destroy)
  read -r -p "Delete cluster $CLUSTER and everything in it (Postgres and Kafka data too)? Type the cluster name: " a
  [ "$a" = "$CLUSTER" ] || { echo "not deleted"; exit 1; }
  $G container clusters delete $CLUSTER --zone $ZONE --quiet
  ;;
*) sed -n 2,12p "$0"; exit 1 ;;
esac
