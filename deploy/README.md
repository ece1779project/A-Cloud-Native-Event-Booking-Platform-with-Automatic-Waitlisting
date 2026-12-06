# Deployment runbook

The migration Job is intentionally excluded from the main Kustomizations.
Run it and wait for completion before applying API, WebSocket, and worker
Deployments.

The DOKS overlay is set to the live cluster: registry
`registry.digitalocean.com/ece1779-ticketbooking`, host
`209.38.12.247.sslip.io`, and Spaces bucket `ece1779-ticketbooking-backups`
in `nyc3`. The host name is the load balancer IP on [sslip.io](https://sslip.io).
If that IP changes, update the host name, `CORS_ALLOWED_ORIGINS`, and the
certificate.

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

Create the backup Secret. On DOKS use a Spaces key limited to the backup bucket.
On minikube any two values work; they also configure the local S3 container.

```sh
kubectl -n ticketbooking create secret generic ticketbooking-backup \
  --from-literal=access-key-id="$BACKUP_S3_ACCESS_KEY_ID" \
  --from-literal=secret-access-key="$BACKUP_S3_SECRET_ACCESS_KEY"
```

Never commit a rendered Secret or real TLS/JWT key. Backups do not contain
Secrets: keep a copy outside the cluster and outside the backup bucket.

## Minikube

Build the three images and load them into minikube. This works with any container
runtime.

```sh
minikube start
minikube addons enable metrics-server
docker build -t ticketbooking-app:dev .
docker build -f frontend/Dockerfile -t ticketbooking-frontend:dev .
docker build -t ticketbooking-backup:dev deploy/backup
minikube image load ticketbooking-app:dev ticketbooking-frontend:dev ticketbooking-backup:dev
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
and count for your budget.

One node is enough if it holds every Pod at the autoscaling maximum: requests
add up to 1.9 CPUs and 2.9 GiB at minimum replicas, and about 2.6 CPUs and
3.8 GiB with three API and gateway replicas, a rolling update, and a backup
running, before system Pods. An `s-2vcpu-4gb` node is too small; its Pods would
stay `Pending`. With one node, replicas survive a failed Pod but not a failed
node, and a node upgrade needs a surge node.

```sh
doctl kubernetes cluster create ticketbooking --region tor1 --version "$K8S_VERSION" \
  --node-pool "name=default;size=s-4vcpu-8gb;count=1" \
  --cluster-subnet "192.168.0.0/16" --service-subnet "172.16.0.0/19"
```

Install the [metrics server](https://marketplace.digitalocean.com/apps/kubernetes-metrics-server)
from the DigitalOcean Marketplace; without it the autoscalers have no CPU data.
Wait until `kubectl top nodes` reports values.

Before applying:

1. Push the application, frontend, and backup images to DigitalOcean Container
   Registry. Build for `linux/amd64`. Three repositories need a paid registry plan.
2. Replace the image repositories/tags and public host name in the DOKS overlay.
3. Create `ticketbooking-tls` in the `ticketbooking` namespace, or configure the
   approved certificate controller to create it.
4. Confirm that the cluster provides the `cilium` GatewayClass and
   `do-block-storage` StorageClass.
5. If you changed `--cluster-subnet`, set `TRUSTED_PROXY_CIDRS` in the DOKS
   overlay to the same range.
6. Create a private Spaces bucket in another region than the cluster, with
   versioning and CDN off, and a key with read/write/delete on that bucket only.
   Set the endpoint and bucket in the DOKS overlay.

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

## Backup and recovery

`database-backup` runs hourly and `database-restore-drill` daily at 08:30 UTC.
Retention (7 days, and always the newest 24) is set in `backup-config`. Run either
now with:

```sh
kubectl -n ticketbooking delete job backup-now drill-now --ignore-not-found
kubectl -n ticketbooking create job --from=cronjob/database-backup backup-now
kubectl -n ticketbooking wait --for=condition=complete job/backup-now --timeout=15m
kubectl -n ticketbooking logs job/backup-now
kubectl -n ticketbooking create job --from=cronjob/database-restore-drill drill-now
kubectl -n ticketbooking wait --for=condition=complete job/drill-now --timeout=30m
kubectl -n ticketbooking logs job/drill-now
```

Other commands run in a tools Pod, which ends by itself after four hours. Set
`BACKUP_IMAGE` to the deployed image (`ticketbooking-backup:dev` on minikube).

```sh
kubectl set image -f deploy/kubernetes/base/backup-tools.yaml \
  dbbackup="$BACKUP_IMAGE" --local -o yaml | kubectl apply -n ticketbooking -f -
kubectl -n ticketbooking wait --for=condition=ready pod/backup-tools --timeout=2m
kubectl -n ticketbooking exec backup-tools -- dbbackup list
kubectl -n ticketbooking exec backup-tools -- dbbackup show latest
```

### Recover damaged or deleted data

1. Stop new backups, so that damage does not become the latest one, then choose
   the last backup from before it. Every later booking will be missing.

   ```sh
   kubectl -n ticketbooking patch cronjob database-backup database-restore-drill \
     -p '{"spec":{"suspend":true}}'
   kubectl -n ticketbooking exec backup-tools -- dbbackup list
   ```

2. Restore into a new database. The site keeps running and the live database is
   not touched. The command fails unless every table, constraint, and trigger
   matches the manifest. A copy that fails this check is kept under its name.

   ```sh
   kubectl -n ticketbooking exec backup-tools -- dbbackup restore "$BACKUP_NAME" recovered
   ```

3. Stop everything that uses the database. An HPA leaves a Deployment at zero.

   ```sh
   kubectl -n ticketbooking scale deployment api websocket worker postgres-exporter --replicas=0
   kubectl -n ticketbooking wait --for=delete pod --timeout=2m \
     -l 'app.kubernetes.io/name in (api,websocket,worker,postgres-exporter)'
   ```

4. Swap the databases. The old one is kept under the name printed, and all users
   are signed out. No Secret changes, because the live name stays the same.

   ```sh
   kubectl -n ticketbooking exec backup-tools -- dbbackup promote recovered --yes
   ```

5. If the backup predates a migration, run the migration Job again. Then start:

   ```sh
   kubectl -n ticketbooking scale deployment api websocket --replicas=2
   kubectl -n ticketbooking scale deployment worker postgres-exporter --replicas=1
   kubectl -n ticketbooking rollout status deployment/api --timeout=3m
   kubectl -n ticketbooking patch cronjob database-backup database-restore-drill \
     -p '{"spec":{"suspend":false}}'
   kubectl -n ticketbooking delete pod backup-tools
   ```

6. Holds and offers whose deadline has passed expire in the first worker scans,
   and the queue is promoted. Account disablements and role changes made after
   the backup are lost: repeat them. Ask users to reload open pages, which ignore
   session versions lower than the ones they have seen.

To roll back, repeat steps 3 to 5 with the `..._replaced_...` name. When it is no
longer needed, drop it with
`kubectl -n ticketbooking exec backup-tools -- dropdb NAME`; this cannot be undone.

### Recover a lost volume or cluster

Create the cluster, Secrets, PostgreSQL, and Redis as above, with the same
database name and user, then apply the overlay and immediately suspend both
CronJobs. PostgreSQL starts empty; a backup of an unmigrated database is refused,
so it cannot become the latest. Then follow *Recover damaged or deleted data*
from step 2, running the migration Job only if the backup predates one. Restore
on PostgreSQL 18, the version in the manifest.

### Notes

- A backup holds email addresses and password hashes. Keep the bucket private.
- `BACKUP_S3_*` keys can delete backups. Someone with access to the cluster's
  Secrets could remove them; the bucket is not write-once.
- Metrics are lost when the Pushgateway restarts, until the next run.
  `DatabaseBackupMissing` fires only if none follows within two hours.

## Validation

```sh
kubectl -n ticketbooking get pods,svc,pvc
kubectl -n ticketbooking get gateway,httproute,hpa,pdb,networkpolicy,cronjob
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

Prometheus should show all six jobs as up: `api`, `websocket`, `worker`,
`postgres`, `redis`, and `pushgateway`.
