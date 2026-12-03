# A Cloud-Native Event Booking Platform with Automatic Waitlisting

ECE1779 Course Project, Team 19 · Final Report

Attendees hold a seat in a limited-capacity session and confirm it before a deadline. When the session is full they join a first-come-first-served waitlist, and the system offers each released seat to the next person automatically. PostgreSQL decides every seat; Redis and WebSockets only tell browsers when to refresh.

Contents: [Team](#team-information) · [Video](#video-demo) · [Motivation](#motivation) · [Objectives](#objectives) · [Technical stack](#technical-stack) · [Features](#features) · [User guide](#user-guide) · [Development guide](#development-guide) · [Deployment](#deployment-information) · [Contributions](#individual-contributions) · [Lessons learned](#lessons-learned-and-concluding-remarks)

## Team Information

| Name | Student number | Preferred email |
| --- | --- | --- |
| Jiawei (**TODO: full name**) | **TODO** | **TODO** |
| Jianye Zhou | **TODO** | **TODO** |
| Yifeng He | **TODO** | **TODO** |

## Video Demo

**TODO: video URL (2 to 5 minutes).**

## Motivation

University workshops, course activities, and conference sessions often attract more people than they can seat. This creates two problems. When registration opens, many people compete for the last seats at the same moment, and a system that checks availability and then writes the booking as separate steps can sell one seat twice. Later, cancellations and unconfirmed bookings release seats that someone must reassign fairly and quickly. With a form and a spreadsheet, the organizer tracks deadlines, contacts people one by one, and leaves seats empty while others are still waiting.

The platform serves organizers, who need strict capacity and no manual waitlist work, and attendees, who need a fair place in line and a clear answer to "do I have a seat?".

We chose this problem over a flash sale or an auction because state, concurrency, and scaling are part of the problem itself. It has the contention of a flash sale, plus long-lived state that must survive restarts: holds, deadlines, queue order, and offers. Losing that state would cost a real person their seat.

## Objectives

1. **Never overbook.** Held, offered, and confirmed seats never exceed capacity, under any mix of concurrent requests, workers, and replicas.
2. **Reassign seats fairly and automatically.** Every released seat goes to the earliest eligible person waiting, normally within seconds.
3. **Make retries and failures safe.** Lost responses, repeated clicks, and process restarts must not create a second booking or lose a deadline.
4. **Show current state without refreshing**, and recover correct state when a live message is lost.
5. **Run as a cloud-native system**: containers, Kubernetes, persistent volumes, horizontal scaling, monitoring, alerts, and recoverable backups on DigitalOcean.

Payment is simulated. Real payment, seat maps, ticket types, and email notifications are out of scope. The [PRD](doc/PRD.md) lists every rule and acceptance target.

## Technical Stack

| Area | Choice |
| --- | --- |
| Backend | Python 3.14, FastAPI, Pydantic, SQLAlchemy 2 (async), asyncpg, Alembic; pinned with uv |
| Frontend | React 19, TypeScript, Vite, TanStack Query, a client typed from the OpenAPI contract; served by nginx |
| Data | PostgreSQL 18 (authoritative), Redis 8 (rate limits, Pub/Sub, WebSocket tickets) |
| Local environment | Docker and Docker Compose, thirteen long-running services plus on-demand migration and seed |
| Orchestration | **Kubernetes** with Kustomize: minikube locally, DigitalOcean Kubernetes (DOKS) in the cloud |
| Cloud | DOKS, DigitalOcean Volumes, Spaces (backups), Container Registry, Gateway API load balancer with TLS |
| Monitoring | Prometheus, Grafana, PostgreSQL and Redis exporters, alert rules, structured JSON logs, DigitalOcean metrics |
| Testing | pytest, Vitest, Locust, Ruff |

### Architecture

```mermaid
flowchart LR
    browser[Browser: React SPA]
    subgraph cluster[Kubernetes cluster]
        gw[Gateway API: HTTPS and WSS]
        fe[frontend x2]
        api[FastAPI x2-3]
        ws[WebSocket gateway x2-3]
        worker[worker: 4 scans]
        pg[(PostgreSQL StatefulSet + PVC)]
        redis[(Redis StatefulSet + PVC)]
        prom[Prometheus + PVC]
        graf[Grafana + PVC]
        backup[backup and drill CronJobs]
    end
    spaces[(DigitalOcean Spaces)]
    browser --> gw
    gw -->|"/"| fe
    gw -->|"/api/v1"| api
    gw -->|"/ws/v1"| ws
    api -->|transactions| pg
    worker -->|scans and transactions| pg
    ws -->|authorization reads| pg
    api -->|"publish after commit, rate limits"| redis
    worker -->|publish after commit| redis
    redis -->|Pub/Sub| ws
    prom -->|scrape| api & ws & worker
    graf --> prom
    backup -->|consistent dump, drill restore| pg
    backup -->|upload, read back| spaces
```

The API, the WebSocket gateway, and the worker are three commands of one image, so they share the same models, locks, and rules. The frontend is a second image and the backup tool a third.

### Key design decisions

**PostgreSQL is the only authority for seats.** Every write to a session locks its event (`FOR SHARE`) and session (`FOR UPDATE`) through one function, [`app/db/locks.py`](app/db/locks.py), and reads the database clock *after* the lock. A request that waited past its deadline is therefore judged at the time it actually runs. We considered pre-deducting seats in Redis. It adds a second source of truth that must be reconciled, and a row lock per session already serializes exactly the contended work, so we kept it out.

**Workers scan; they hold no timers.** Each second the worker queries PostgreSQL for overdue holds, closed registrations, and free seats with waiters. Nothing is lost on a restart, because pending work is always a query result. We planned a transactional outbox with Redis Streams and dropped it: scanning solved recovery with less machinery. The cost is up to about one second of latency on expiry.

**WebSocket messages are hints.** They carry a session version and a reason, never booking state. The browser refetches through REST and ignores older versions, so a duplicated, reordered, or lost message cannot show wrong data. Redis Pub/Sub is best effort; the client reconciles every 60 seconds while connected and polls every 10 seconds while disconnected.

**The database also enforces the rules.** Partial unique indexes allow one active registration per person and session. Triggers reject illegal state transitions, schedule edits after the first registration, and any change to history or audit rows.

## Features

### Application features

- **Accounts and roles.** Attendee, organizer, and administrator, checked on the server for both role and ownership. Drafts and other people's records return 404, so their existence is not revealed.
- **Events and sessions.** Draft, publish, edit, change capacity, and cancel. Each session has its own capacity, registration window, queue, and time zone. Search, an open-registration filter, and pagination are supported.
- **Holds and simulated payment.** Booking reserves a seat for 5 minutes. A successful simulated payment confirms it; a failed one changes nothing.
- **FIFO waitlist with time-limited offers.** A new arrival can never bypass the queue. An offer reserves a seat for 10 minutes, then passes to the next person. Deadlines never extend past the close of registration.
- **Automatic promotion.** A cancellation, decline, expiry, or capacity increase offers the seat to the queue in the same transaction that released it.
- **Idempotent commands.** Every business write carries an `Idempotency-Key`. A retry replays the stored result, and reuse with different input is rejected.
- **Audit and history.** Every state change and management action is appended with actor, reason, time, and correlation ID.

```mermaid
stateDiagram-v2
    [*] --> HELD: book
    [*] --> WAITLISTED: join waitlist
    WAITLISTED --> OFFERED: seat released
    HELD --> CONFIRMED: pay
    OFFERED --> CONFIRMED: pay
    HELD --> EXPIRED: 5 min
    OFFERED --> EXPIRED: 10 min
    HELD --> CANCELLED: cancel
    OFFERED --> CANCELLED: decline
    WAITLISTED --> CANCELLED: leave or closed
    CONFIRMED --> CANCELLED: cancel
```

### Course requirements

| Requirement | How it is met | Where |
| --- | --- | --- |
| Docker and Compose | Two images; the full stack with health checks starts with one command | [Dockerfile](Dockerfile), [frontend/Dockerfile](frontend/Dockerfile), [compose.yaml](compose.yaml) |
| PostgreSQL | Eight tables, constraints, triggers, Alembic migrations | [migrations](migrations), [app/models](app/models) |
| Persistent storage | Named volumes locally; PersistentVolumeClaims backed by DigitalOcean Volumes on DOKS | [postgres.yaml](deploy/kubernetes/base/postgres.yaml) |
| Orchestration | Kubernetes Deployments, StatefulSets, Services, Jobs, probes, rolling updates | [deploy/kubernetes](deploy/kubernetes) |
| DigitalOcean | DOKS overlay with registry images, Gateway, and TLS | [overlays/doks](deploy/kubernetes/overlays/doks) |
| Monitoring | Application metrics, a provisioned dashboard, alert rules | [deploy/monitoring](deploy/monitoring) |

We implement four advanced features.

**Real-time updates.** After commit, the API or worker publishes to Redis, and any gateway replica forwards the message to subscribed browsers. Connections use single-use 30-second tickets, and private channels are reauthorized before delivery.

**Security.** Argon2id password hashes; 15-minute Ed25519-signed access tokens kept in memory; rotating refresh tokens in an `HttpOnly` cookie with CSRF protection and reuse detection; disabling an account revokes its sessions at once. Rate limits cover logins and registration writes. HTTPS/WSS terminates at the Gateway, credentials live in Kubernetes Secrets, and NetworkPolicies limit who can reach PostgreSQL and Redis.

**Auto-scaling and availability.** HorizontalPodAutoscalers scale the API and gateway from 2 to 3 replicas at 60% CPU. PodDisruptionBudgets, readiness probes, and zero-unavailable rolling updates keep one replica serving. Connection pools are sized for the maximum: (3 API + 3 gateway + 1 worker) × 10 = 70 of PostgreSQL's default 100 connections, 90 while the API and gateway roll at the same time.

**Backup and recovery.** An hourly CronJob dumps PostgreSQL from one consistent snapshot while bookings continue, uploads the dump to a private DigitalOcean Spaces bucket, and reads it back to compare checksums. A manifest records the row count and a checksum of every table at that instant. Retention is 7 days, but the newest 24 backups are never removed. A daily drill restores the latest backup into a temporary database and compares it with the manifest, including constraints, guard triggers, and the capacity rule, so a backup is known to be restorable rather than assumed to be. Restoring always creates a new database; a separate `promote` command swaps it in and keeps the old one for rollback. Results reach Prometheus through a Pushgateway, with a Grafana row and five alerts. Code: [deploy/backup](deploy/backup), [backup.yaml](deploy/kubernetes/base/backup.yaml); design: [TECHNICAL_DESIGN Section 13.6](doc/TECHNICAL_DESIGN.md). Up to about one hour of bookings can be lost, and recovery is started by an operator; this is not high availability.

## User Guide

Open the live URL (see [Deployment Information](#deployment-information)) or `http://localhost:5173`. Events can be browsed without signing in.

### Demo accounts

The seed creates five accounts. **Passwords are not in this repository**; they were sent to the teaching team privately.

| Email | Role | What you see after signing in |
| --- | --- | --- |
| `demo.admin@example.com` | Administrator | All 26 events, every account including a disabled one, a confirmed seat, and a waitlist entry |
| `demo.organizer.a@example.com` | Organizer | 9 events: published, draft, cancelled, ended, and the four live demos |
| `demo.organizer.b@example.com` | Organizer | 17 other events, including an open-offer roster and a draft Organizer A cannot open |
| `demo.attendee.a@example.com` | Attendee | 15 registrations covering all six states |
| `demo.attendee.b@example.com` | Attendee | 14 registrations covering all six states; next in line for the live demos |

Fourteen fictional guests fill the rosters and cannot sign in. Seeded holds and offers stay valid for 40 days so that they survive grading, which is why their countdown is long. Anything you book yourself uses the real 5- and 10-minute limits. Use two browsers, or one normal and one private window, to act as two people.

### Browse and search

The home page lists published events by their nearest session, 20 per page. Enter `seminar` in **Search**, or tick **Registration open**, and select **Apply filters**. **Next** opens the second page. The text beside the navigation shows whether live updates are connected.

![Event list](doc/images/event-list.png)

### Book, confirm, and cancel

1. Sign in as Attendee A and open **Live Demo 1: Two-Seat Workshop**.
2. Select **Book seat**. The status becomes `HELD` with a 5-minute countdown.
3. Select **Confirm seat** (simulated payment; nothing is charged). The status becomes `CONFIRMED`.
4. **Cancel registration** asks for confirmation, then releases the seat.

If you let the countdown run out instead, the worker expires the hold and offers the seat to the queue.

**Kubernetes in Practice** shows the session variants side by side: one with seats, one full, one cancelled with its reason, and one whose registration has not opened, where booking is refused with an explanation.

![Session states](doc/images/event-details.png)

### Waitlist and offers, live

1. Sign in as Attendee A in one browser and Attendee B in another. Open **Live Demo 2: Cancel and Promote** in both. A holds the only seat; B reads "Currently number 1; a seat is not guaranteed."
2. As A, select **Cancel registration**.
3. B's page changes to `OFFERED` without a refresh. B can **Confirm seat** or **Decline offer**.

![Live offer](doc/images/live-offer.png)

In **Live Demo 4: Decline an Offer**, B already has an offer and A is next; decline as B and the offer moves to A. **Leave waitlist** withdraws, and rejoining goes to the end of the line.

### My registrations

Records that need action come first, ordered by deadline. Below them are confirmed and waitlisted records, then ended ones. Cancelled events and sessions are labelled. Confirmed seats of ended events remain; trying to cancel one returns "The session has already started."

![My registrations](doc/images/my-registrations.png)

### Organizer: manage events

1. Sign in as Organizer A and open **Management**.
2. **Create event**, or open the draft **Winter Hackathon 2027**. Edit its details, **Add session**, and select **Publish event**. Sessions can be added in the interface while the event is a draft.
3. Open **Kubernetes in Practice** and select **View roster** on Lab 2 to see counts, names, and queue positions.
4. Open **Live Demo 3: Grow Capacity**, set the capacity from 2 to 4, and select **Update capacity**. The first two waiters, Attendees B and A, receive offers in that order. Reducing capacity below the occupied seats is refused.
5. **Cancel session** and **Cancel event** require a reason, and end every registration.

![Organizer roster](doc/images/organizer-roster.png)

### Administrator: manage accounts

Sign in as the administrator. **Management** lists every organizer's events. **Accounts** changes a role or disables an account, with a required audit reason. Use a guest account for this: disabling signs that person out immediately, and their waitlist entries are skipped at the next promotion. Administrator accounts cannot be changed here.

![Accounts](doc/images/admin-accounts.png)

### API-only functions

The interface has no sign-up page and no button for a failed payment or for an administrator to cancel one registration. These are available in the API. Locally, `http://localhost:8000/docs` documents every endpoint. To register an attendee:

```sh
curl -X POST http://localhost:5173/api/v1/accounts -H 'Content-Type: application/json' \
  -d '{"email":"grader@example.com","display_name":"Grader","password":"choose-12-or-more"}'
```

## Development Guide

**Credentials sent to TA.** The demo-account passwords and deployment secrets are in the encrypted archive emailed to the TA. The local setup below needs none of them; it generates its own.

### 1. Prerequisites

Docker with Compose v2, [uv](https://docs.astral.sh/uv/) (installs Python 3.14 itself), and Node.js 24 for frontend work. The optional Kubernetes step needs minikube and kubectl. Free ports: 3000, 5173, 8000, 8001, 9090, 9100.

```sh
git clone https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting.git
cd A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting
uv sync
```

### 2. Environment configuration

Configuration comes from environment variables, validated at startup by [`app/core/config.py`](app/core/config.py). Create `.env` from the template and fill in a database password and a signing key pair:

```sh
cp .env.example .env
uv run python - <<'PY'
import secrets
from pathlib import Path
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

key = Ed25519PrivateKey.generate()
private = key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())
public = key.public_key().public_bytes(
    s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo
)
env = Path(".env")
text = env.read_text()
for name, value in {
    "POSTGRES_PASSWORD": secrets.token_hex(16),
    "JWT_PRIVATE_KEY": f'"{private.decode().strip()}"',
    "JWT_PUBLIC_KEY": f'"{public.decode().strip()}"',
}.items():
    text = text.replace(f"\n{name}=\n", f"\n{name}={value}\n")
env.write_text(text)
PY
```

Then create `.env.seed` with random demo passwords. Both files are ignored by git and excluded from the images.

```sh
uv run python -m app.cli.seed credentials
```

For a faster demonstration, set `HOLD_VALIDITY_SECONDS=30` and `OFFER_VALIDITY_SECONDS=30` in `.env` before starting. They affect new records only. The other variables are explained in [TECHNICAL_DESIGN Section 13.5](doc/TECHNICAL_DESIGN.md).

### 3. Start the stack and initialize the database

```sh
docker compose up --build -d
docker compose ps
```

A one-shot `migrate` service runs `alembic upgrade head`, and the API, gateway, and worker start only after it succeeds. To run migrations again, use `docker compose run --rm migrate`.

| Service | Address |
| --- | --- |
| Site | `http://localhost:5173` |
| API and interactive docs | `http://localhost:8000/docs` |
| Prometheus | `http://localhost:9090` |
| Grafana | `http://localhost:3000` (`GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` in `.env`) |

### 4. Seed the demo data

```sh
docker compose run --rm seed
```

This runs five scripts in [`app/cli/seed`](app/cli/seed) and prints a summary. `docker compose run --rm seed <step>` runs one of them.

| Step | Creates |
| --- | --- |
| `accounts` | The five sign-in accounts, through bootstrap and audited role changes, and 14 guests |
| `catalog` | 20 events and their sessions in every status |
| `registrations` | Holds, offers, queues, confirmations, and endings on those sessions |
| `history` | One ended event and one with registration closed, with backdated history |
| `playground` | The four live demos |

The scripts call the same services as the API, so the data passes the same locks and checks; only rows dated in the past are inserted directly. Every step is safe to repeat and leaves later changes alone. `docker compose run --rm seed check` prints what each account will see. To restore the original state, the next command **deletes all application data** and seeds again:

```sh
docker compose run --rm seed all --reset --yes
```

Without demo data, set `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` in `.env`, run `docker compose up -d`, and create only an administrator with `docker compose exec api /app/.venv/bin/python -m app.cli.bootstrap_admin`.

### 5. Storage

Compose keeps data in five named volumes: `postgres_data`, `redis_data` (append-only file), `prometheus_data`, `grafana_data`, and `backup_data` (the local stand-in for Spaces). `docker compose down` keeps them; `docker compose down -v` deletes them. On Kubernetes, PostgreSQL (10 GiB) and Redis (2 GiB) are StatefulSets with volume claim templates, and Prometheus and Grafana use PersistentVolumeClaims. The cluster's default StorageClass provisions them; on DOKS this is `do-block-storage`, a DigitalOcean Volume.

### 6. Verify the key workflows

**Application.** Follow the four live demos in the [User Guide](#waitlist-and-offers-live).

**Persistence.** Run the check, recreate every container, and check again. The output must be identical.

```sh
docker compose run --rm seed check
docker compose down && docker compose up -d
docker compose run --rm seed check
```

**History and audit.** Each transition of a promoted attendee, then the management audit:

```sh
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
  SELECT c.change_no, c.from_state, c.to_state, c.reason_code, c.occurred_at
  FROM participation_changes c
  JOIN participations p ON p.id = c.participation_id
  JOIN accounts a ON a.id = p.account_id
  JOIN event_sessions s ON s.id = p.session_id
  WHERE a.email = '"'demo.attendee.a@example.com'"'
    AND s.name = '"'Observability: Metrics Basics'"' ORDER BY 1"'
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT action, reason, occurred_at FROM management_actions ORDER BY occurred_at"'
```

**Promotion latency**, measured from history rows:

```sh
docker compose exec api /app/.venv/bin/python -m app.cli.promotion_report
```

**Monitoring and alerts.** In Prometheus, **Status → Target health** lists six jobs as up. The Grafana dashboard **Ticketbooking overview** shows capacity violations, overdue work, traffic, latency, worker scan age, WebSocket activity, and backup age and results. Stop the worker, and `WorkerScanMetricsMissing` fires under **Alerts** after about a minute:

```sh
docker compose stop worker
docker compose start worker
```

![Grafana dashboard](doc/images/grafana.png)

**Redis outage.** Run `docker compose stop redis`. Sign-in and booking keep working on PostgreSQL with in-process rate limits; a reloaded page reports that the real-time connection is unavailable. `docker compose start redis` restores them.

**Backup and recovery.** Compose backs up at start and every hour to a local S3 container. Back up now, rehearse a restore, then damage the data and recover it:

```sh
docker compose run --rm backup backup
docker compose run --rm backup drill
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "UPDATE accounts SET display_name = '"'damaged'"'"'
docker compose stop api websocket worker postgres-exporter backup
docker compose run --rm --no-deps backup list
docker compose run --rm --no-deps backup restore latest recovered
docker compose run --rm --no-deps backup promote recovered --yes
docker compose up -d
```

The names are back, and everyone must sign in again. The damaged database remains under the name that `promote` prints.

### 7. Automated tests

```sh
docker run -d --rm --name booking-test-db -p 55432:5432 -e POSTGRES_USER=test \
  -e POSTGRES_PASSWORD=test -e POSTGRES_DB=booking_test postgres:18
export TEST_DATABASE_URL=postgresql+asyncpg://test:test@127.0.0.1:55432/booking_test
uv run pytest
uv run ruff check .
ACCEPTANCE_ROUNDS=10 uv run pytest tests/concurrency -s
(cd frontend && npm ci && npm test)
docker build -t ticketbooking-backup:dev deploy/backup
BACKUP_TEST_IMAGE=ticketbooking-backup:dev uv run pytest tests/backup
docker stop booking-test-db
```

Unit, contract, integration, and concurrency tests live in `tests/`. The concurrency suite races independent connections for the last seat, confirmation against expiry, and competing workers. The backup suite runs the real image against its own PostgreSQL and S3 containers and needs no cloud account. [`tests/load`](tests/load/README.md) holds the Locust scenarios.

Results on 2 December 2026, on an Apple M4 Pro with local Docker:

| Check | Result |
| --- | --- |
| Backend suite | **Passed**: 366 tests; Ruff clean |
| Frontend suite | **Passed**: 7 tests |
| Capacity 20, 100 clients, 1,000 commands, 10 rounds | **Passed**: 0 capacity violations, 0 duplicate active registrations, 0 queue jumps |
| Promotion latency, n = 120 each, target P95 ≤ 5 s | **Passed**: P95 1.04 s after expiry, 0.004 s after cancellation |
| Four live demos in two browsers, Compose and minikube | **Passed**: offers appeared within 0.15 s |
| Containers recreated; PostgreSQL Pod deleted on minikube | **Passed**: all registrations, deadlines, and queue numbers identical |
| Booking with Redis stopped (Compose), and with Redis scaled to 0 (minikube) | **Passed**: booked; on Compose the retry replayed the same result; on minikube API Pods stayed ready |
| API autoscaling on minikube, 24 client threads | **Passed**: 2 to 3 replicas at 205% of requested CPU |
| Alert firing after the worker stops | **Passed**: about 70 s |
| Backup suite: snapshot consistency, corruption, failed upload, retention, drill, promote, rollback | **Passed**: 15 tests |
| Damaged data recovered on Compose | **Passed**: 9 s; participations checksum and `seed check` output identical |
| Backup restored into a new, empty PostgreSQL server | **Passed**: participations checksum identical |
| minikube: scheduled backup, backup during API scale-out to 3, drill, NetworkPolicy, restore and promote | **Passed**: recovered in 28 s; participations checksum identical |
| Backup alert rules (`promtool test rules`) | **Passed** |
| Backup to and recovery from DigitalOcean Spaces | **Not yet executed** (**TODO** after deployment) |
| Live-update latency over 100 changes (target P95 ≤ 2 s) | **Not yet executed** |
| DOKS deployment, public TLS, cloud autoscaling, five-minute load test | **Not yet executed** (**TODO** after deployment) |

### 8. Local Kubernetes (minikube)

Follow the *Required secrets*, *Minikube*, and *Demo data* sections of the [deployment runbook](deploy/README.md). In order, they create the namespace and Secret, load the three images, start PostgreSQL and Redis, run the migration Job, apply `deploy/kubernetes/overlays/minikube`, and run the seed Job. Verify with:

```sh
kubectl -n ticketbooking get pods,svc,pvc
kubectl -n ticketbooking delete pod postgres-0
kubectl -n ticketbooking wait --for=condition=ready pod/postgres-0 --timeout=2m
```

Every Pod should be ready and every claim `Bound`, before and after the deletion. To use the interface, forward the frontend and open `http://localhost:5173`; nginx proxies the API and WebSocket traffic.

```sh
kubectl -n ticketbooking port-forward svc/frontend 5173:8080
```

**Redis outage.** Run `kubectl -n ticketbooking scale statefulset redis --replicas=0`. API and worker Pods stay ready and bookings succeed; gateway Pods become unready until Redis is scaled back to 1.

**Autoscaling.** Run `kubectl -n ticketbooking apply -f deploy/kubernetes/overlays/doks/scaling.yaml`, generate load, and watch `kubectl -n ticketbooking get hpa -w`. The runbook enables the metrics-server addon this needs.

**Backup and recovery.** On minikube backups go to an S3 container in the cluster. Run one now, then a drill; the runbook's *Backup and recovery* section has the recovery steps.

```sh
kubectl -n ticketbooking create job --from=cronjob/database-backup backup-now
kubectl -n ticketbooking wait --for=condition=complete job/backup-now --timeout=3m
kubectl -n ticketbooking create job --from=cronjob/database-restore-drill drill-now
kubectl -n ticketbooking wait --for=condition=complete job/drill-now --timeout=3m
kubectl -n ticketbooking logs job/drill-now
```

### Repository layout

| Path | Content |
| --- | --- |
| `app/` | `api`, `services`, `domain`, `db`, `models`, `schemas`, `realtime`, `workers`, `cli`; one image, three processes |
| `frontend/` | React application and nginx configuration |
| `migrations/` | Alembic revisions, including triggers |
| `deploy/` | Kubernetes base and overlays, backup image, monitoring, runbook |
| `tests/` | Unit, contract, integration, concurrency, backup, and load tests |
| `doc/` | [PRD](doc/PRD.md), [technical design](doc/TECHNICAL_DESIGN.md), [database design](doc/DATABASE_DESIGN.md), [OpenAPI](doc/openapi.yaml), proposal |

## Deployment Information

**Live URL: TODO** (deployment pending). **Region, node size, and node count: TODO.**

The plan is one `s-4vcpu-8gb` node. Pods are replicated and scale on it, which covers a failed process or Pod but not the loss of the node. The target is a VPC-native DOKS cluster running Kubernetes 1.33 or later with the managed `cilium` GatewayClass. The exact commands are in the [runbook](deploy/README.md):

1. Create the cluster with `--cluster-subnet 192.168.0.0/16`, which the overlay trusts as the Gateway's address range. Create a registry, install metrics-server for the autoscalers, and push the three images. Create a private Spaces bucket in another region and a key limited to it.
2. Replace the placeholder host name and image names in [`overlays/doks`](deploy/kubernetes/overlays/doks).
3. Create the application Secret, the `ticketbooking-backup` Secret with the Spaces key, the `ticketbooking-tls` certificate, and the `ticketbooking-seed` Secret from `.env.seed`.
4. Start PostgreSQL and Redis, wait for their volumes to bind, and run the migration Job.
5. Apply the overlay, which adds the Gateway, HTTPRoutes, autoscalers, disruption budgets, network policies, and the backup CronJobs.
6. Point DNS at the Gateway address, run the seed Job, and check that `https://<host>/` loads and reports "Live updates connected".
7. Run one backup and one restore drill by hand, and confirm the dump in the Spaces bucket.

PostgreSQL, Redis, Prometheus, and Grafana have no public route. Grafana is reached with `kubectl port-forward`.

<!--
TODO (team): add "## AI Assistance & Verification (Summary)" here and create ai-session.md.
-->

## Individual Contributions

Ownership follows the proposal, and the links lead to the merged work. All members reviewed contracts, tested integration, and prepared the presentation.

**Jiawei** (`yinjw00`) — booking and API. Database layer, models, Alembic migrations, and guard triggers ([PR 3](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/3)); the OpenAPI contract and transaction rules ([PR 6](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/6)); authentication, refresh-token rotation, account administration, and rate limiting ([PR 9](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/9)); event and session management, booking, waitlist join, confirmation, and cancellation ([PR 10](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/10)); code style and idempotent management commands ([PR 13](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/13), [PR 14](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/14)).

**Jianye Zhou** (`Anthony2336`) — waitlist and workers. PRD, database design, and first architecture diagram; uv and Compose setup; project skeleton ([PR 4](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/4)) and database improvements ([PR 5](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/5)); FIFO promotion, expiration, registration closure, the four worker scans, and their metrics ([PR 8](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/8)); decline and leave, release-race tests, the promotion-latency report, and the acceptance rounds ([PR 12](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/12)); demo seed scripts; automated backup and recovery.

**Yifeng He** (`jasonhaha25`) — real-time and cloud. Technical design ([PR 1](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/1)) and real-time protocol ([PR 7](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/7)); WebSocket gateway, tickets, and publisher, the React frontend, Kubernetes manifests, monitoring and alerts, logging and metrics, load scenarios, and the deployment runbook ([PR 11](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/11)); final cleanup ([PR 15](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/15)).

## Lessons Learned and Concluding Remarks

**Put correctness in one place.** Because every write uses one lock function and one clock rule, confirmation racing expiry became an ordering question that a test can settle, rather than a set of special cases. The API and the worker call the same promotion code, so there is only one definition of fair.

**Read the clock after the lock.** PostgreSQL's `now()` is the transaction's start time. A confirmation that waited for a lock could have been accepted after its deadline. Using `clock_timestamp()` after the last blocking lock closed that gap.

**Choose the simplest mechanism that recovers.** Our proposal included an outbox, Redis Streams, and possibly Redis inventory. Writing down what must survive a crash showed that a one-second scan covered all of it, with fewer parts to operate and test.

**Agree on contracts before code.** The OpenAPI file, the Redis channel table, and a message fixture per event type let three people build in parallel. Where the contract was vague, such as what a second cancel should return, we had to change behaviour after it was merged.

**Test against the real database.** Constraint, trigger, and lock behaviour cannot be mocked. Randomized rounds with a logged seed cover interleavings we would not have written by hand, and make a failure repeatable.

### Known limitations

- A single PostgreSQL instance on a single node is a point of failure. Backups limit the loss to about one hour of data, but recovery is manual and there is no automatic failover.
- Backups cover PostgreSQL only. Kubernetes Secrets, TLS certificates, and the Spaces key must be kept elsewhere; Redis and monitoring data are not restored.
- Alerts appear in Prometheus; no Alertmanager sends them to anyone.
- A seat released after registration closes stays empty until the session starts. This follows from using one deadline, and we accepted it.
- While Redis is down, live updates stop and the gateway reports not ready. Bookings continue, but a Redis that hangs instead of refusing connections delays each one by about 4 seconds.
- Login limits use the source IP. If `TRUSTED_PROXY_CIDRS` does not cover the Gateway, all users share one limit; the [runbook](deploy/README.md) has the check.
- Redis Pub/Sub may drop a message; the client reconciles within 60 seconds.

With more time we would add point-in-time recovery, a CI/CD pipeline, email notification of offers, and a sign-up page.

The project met its central goal: under concurrent load the system never sold a seat twice and never skipped the person at the front of the line, and its state survived every restart we tried.
