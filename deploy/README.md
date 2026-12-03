# Deployment runbook

The migration Job is intentionally excluded from the main Kustomizations.
Run it and wait for completion before applying API, WebSocket, and worker
Deployments.

The checked-in host name and registry in the DOKS overlay are placeholders.
Replace `events.example.com`, `registry.digitalocean.com/ticketbooking/app`, and
`registry.digitalocean.com/ticketbooking/frontend` before deployment.

## Required secrets

Create the namespace and one application Secret. Use URL-safe PostgreSQL
credentials because the password is embedded in connection URLs.

```sh
kubectl apply -f deploy/kubernetes/base/namespace.yaml

kubectl -n ticketbooking create secret generic ticketbooking-secrets \
  --from-literal=postgres-database="$POSTGRES_DB" \
  --from-literal=postgres-user="$POSTGRES_USER" \
  --from-literal=postgres-password="$POSTGRES_PASSWORD" \
  --from-literal=database-url="$DATABASE_URL" \
  --from-literal=postgres-exporter-dsn="$POSTGRES_EXPORTER_DSN" \
  --from-file=jwt-private-key="$JWT_PRIVATE_KEY_FILE" \
  --from-file=jwt-public-key="$JWT_PUBLIC_KEY_FILE" \
  --from-literal=grafana-admin-user="$GRAFANA_ADMIN_USER" \
  --from-literal=grafana-admin-password="$GRAFANA_ADMIN_PASSWORD"
```

The two URLs have different schemes:

```text
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@postgres:5432/DATABASE
POSTGRES_EXPORTER_DSN=postgresql://USER:PASSWORD@postgres:5432/DATABASE?sslmode=disable
```

Never commit a rendered Secret or real TLS/JWT key.

## Minikube

Build both images and load them into minikube. This works with any container
runtime.

```sh
minikube start
minikube addons enable metrics-server
docker build -t ticketbooking-app:dev .
docker build -f frontend/Dockerfile -t ticketbooking-frontend:dev .
minikube image load ticketbooking-app:dev ticketbooking-frontend:dev
```

Start PostgreSQL and Redis before migration:

```sh
kubectl apply -n ticketbooking -f deploy/kubernetes/base/configmap.yaml
kubectl apply -n ticketbooking -f deploy/kubernetes/base/postgres.yaml
kubectl apply -n ticketbooking -f deploy/kubernetes/base/redis.yaml
kubectl -n ticketbooking rollout status statefulset/postgres --timeout=5m
kubectl -n ticketbooking rollout status statefulset/redis --timeout=5m
```

Run and verify the migration:

```sh
kubectl -n ticketbooking delete job ticketbooking-migrate --ignore-not-found
kubectl set image -f deploy/kubernetes/base/migration.yaml \
  migrate=ticketbooking-app:dev --local -o yaml |
  kubectl apply -n ticketbooking -f -
kubectl -n ticketbooking wait --for=condition=complete job/ticketbooking-migrate --timeout=5m
kubectl -n ticketbooking logs job/ticketbooking-migrate
```

Only then apply the workloads:

```sh
kubectl apply -k deploy/kubernetes/overlays/minikube
kubectl -n ticketbooking rollout status deployment/api --timeout=5m
kubectl -n ticketbooking rollout status deployment/websocket --timeout=5m
kubectl -n ticketbooking rollout status deployment/worker --timeout=5m
```

API, WebSocket, and frontend NodePorts are `30080`, `30081`, and `30082`. To
use the site, forward the frontend to the origin in `CORS_ALLOWED_ORIGINS`, then
open `http://localhost:5173`; nginx proxies the API and WebSocket traffic.

```sh
kubectl -n ticketbooking port-forward svc/frontend 5173:8080
```

## DOKS

Create a VPC-native cluster with Kubernetes 1.33 or later, which the managed
Gateway needs. The subnets are DigitalOcean's documented examples; they must not
overlap your other networks and cannot be changed later. Choose region, size,
and count for your budget. Pod requests add up to about 2 CPUs.

```sh
doctl kubernetes cluster create ticketbooking --region tor1 --version "$K8S_VERSION" \
  --node-pool "name=default;size=s-2vcpu-4gb;count=3" \
  --cluster-subnet "192.168.0.0/16" --service-subnet "172.16.0.0/19"
```

Install the [metrics server](https://marketplace.digitalocean.com/apps/kubernetes-metrics-server)
from the DigitalOcean Marketplace; without it the autoscalers have no CPU data.
Wait until `kubectl top nodes` reports values.

Before applying:

1. Push the application and frontend images to DigitalOcean Container Registry.
2. Replace the image repository/tag and public host name in the DOKS overlay.
3. Create `ticketbooking-tls` in the `ticketbooking` namespace, or configure the
   approved certificate controller to create it.
4. Confirm that the cluster provides the `cilium` GatewayClass and
   `do-block-storage` StorageClass.
5. If you changed `--cluster-subnet`, set `TRUSTED_PROXY_CIDRS` in the DOKS
   overlay to the same range.

Apply PostgreSQL and Redis, wait, and then run the same migration sequence
using the immutable registry image:

```sh
kubectl apply -f deploy/kubernetes/base/namespace.yaml
kubectl apply -n ticketbooking -f deploy/kubernetes/base/configmap.yaml
kubectl apply -n ticketbooking -f deploy/kubernetes/base/postgres.yaml
kubectl apply -n ticketbooking -f deploy/kubernetes/base/redis.yaml
kubectl -n ticketbooking rollout status statefulset/postgres --timeout=5m
kubectl -n ticketbooking rollout status statefulset/redis --timeout=5m
kubectl -n ticketbooking delete job ticketbooking-migrate --ignore-not-found
kubectl set image -f deploy/kubernetes/base/migration.yaml \
  migrate="$APP_IMAGE" --local -o yaml |
  kubectl apply -n ticketbooking -f -
kubectl -n ticketbooking wait --for=condition=complete job/ticketbooking-migrate --timeout=5m
kubectl apply -k deploy/kubernetes/overlays/doks
```

Do not raise API or WebSocket HPA maxima until the PostgreSQL connection
budget has been recalculated.

## Demo data

Seed after the workloads are ready, on minikube or DOKS. Generate the passwords
once, keep `.env.seed` private, and set `APP_IMAGE` to the deployed image
(`ticketbooking-app:dev` on minikube).

```sh
uv run python -m app.cli.seed credentials
kubectl -n ticketbooking create secret generic ticketbooking-seed --from-env-file=.env.seed
kubectl -n ticketbooking delete job ticketbooking-seed --ignore-not-found
kubectl set image -f deploy/kubernetes/base/seed.yaml \
  seed="$APP_IMAGE" --local -o yaml |
  kubectl apply -n ticketbooking -f -
kubectl -n ticketbooking wait --for=condition=complete job/ticketbooking-seed --timeout=5m
kubectl -n ticketbooking logs job/ticketbooking-seed
```

The Job can be repeated; it adds only what is missing. To restore the original
demo state, change `args` in `seed.yaml` to `[all, --reset, --yes]` and run it
again. A reset deletes all application data.

## Validation

```sh
kubectl -n ticketbooking get pods,svc,pvc
kubectl -n ticketbooking get gateway,httproute,hpa,pdb,networkpolicy
kubectl -n ticketbooking port-forward service/prometheus 9090:9090
kubectl -n ticketbooking port-forward service/grafana 3000:3000
```

Login limits count attempts per client address. Sign in from two different
networks and confirm that both public prefixes appear below. A single private
prefix means `TRUSTED_PROXY_CIDRS` does not cover the Gateway, so everyone shares
one limit of 10 logins per minute; set it to the range shown.

```sh
kubectl -n ticketbooking exec postgres-0 -- sh -c 'psql -U "$POSTGRES_USER" \
  -d "$POSTGRES_DB" -c "SELECT DISTINCT last_ip_prefix FROM auth_sessions"'
```

On DOKS, `kubectl -n ticketbooking get hpa` should show a CPU percentage rather
than `<unknown>`.

Prometheus should show all five jobs as up: `api`, `websocket`, `worker`,
`postgres`, and `redis`.
