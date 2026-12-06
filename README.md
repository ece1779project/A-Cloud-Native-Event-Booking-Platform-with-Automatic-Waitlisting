# A Cloud-Native Event Booking Platform with Automatic Waitlisting

ECE1779 Final Report, Team 19

[Team Information](#team-information) · [Video Demo](#video-demo) · [Motivation](#motivation) · [Objectives](#objectives) · [Technical Stack](#technical-stack) · [Features](#features) · [User Guide](#user-guide) · [Development Guide](#development-guide) · [Deployment Information](#deployment-information) · [AI Assistance](#ai-assistance--verification-summary) · [Individual Contributions](#individual-contributions) · [Lessons Learned](#lessons-learned-and-concluding-remarks)

## Team Information

| Name | Student number | Preferred email |
| --- | --- | --- |
| Jiawei Yin| 1009863836 | jiawei.yin@mail.utoronto.ca |
| Jianye Zhou | 1009295638 | jianye.zhou@mail.utoronto.ca |
| Yifeng He | 1004289726 | yifeng.he@mail.utoronto.ca |

## Video Demo

[Demo video](https://youtu.be/UXREc3udUj0)

## Motivation

Popular workshops and course events fill up quickly. When registration opens, many people go for the last few seats at the same moment, and a careless system can give one seat to two people. After that, some people cancel and others never confirm. Someone has to notice the empty seat, find the next person on the list, and wait for a reply. Organizers often do this by hand, so it is slow and easy to get wrong.

We wanted to solve both halves of the problem: booking under heavy competition, and passing released seats on fairly without manual work. It also suits a cloud computing course. Holds, deadlines, and queue positions are long-lived state that must survive restarts, and traffic comes in bursts when registration opens.

## Objectives

We set out to build a website for booking limited seats, where users hold a seat before confirming it and join a waitlist when a session is full. Our main goal was correctness: a session must never be overbooked, and a released seat must always go to the person who has waited longest, even with several API replicas, retried requests, or a crash. We also wanted to run the system properly in the cloud, with persistent storage, scaling, monitoring, and tested backups, and to show changes without refreshing the page. Payment is simulated; real payment, seat maps, and email notifications are out of scope.

## Technical Stack

| Part | Technology |
| --- | --- |
| Backend | Python 3.14, FastAPI, SQLAlchemy, Alembic |
| Frontend | React, TypeScript, Vite, nginx |
| Data | PostgreSQL 18, Redis 8 |
| Containers | Docker, Docker Compose |
| Orchestration | Kubernetes: minikube locally, DigitalOcean Kubernetes (DOKS) in the cloud |
| Cloud storage | DigitalOcean Volumes for data, Spaces for backups |
| Monitoring | Prometheus, Grafana, DigitalOcean metrics |

We chose Kubernetes over Docker Swarm because the project relies on StatefulSets and PersistentVolumeClaims for the databases and on the Horizontal Pod Autoscaler for registration peaks.

The backend runs as three processes: an API, a WebSocket gateway, and a background worker. They share one image and the same booking code.

PostgreSQL makes every seat decision. Each booking locks its session row, so two requests cannot take the same seat. We considered counting seats in Redis for speed, but then two systems would have to agree on the truth. Redis only handles rate limits and notifications, and bookings continue to work without it.

The worker checks PostgreSQL every second for expired holds and free seats. We first planned a message queue for this, but a regular scan needs fewer parts and loses nothing when the worker restarts. The cost is up to about a second of delay.

## Features

An event can have several sessions, such as a morning and an afternoon workshop. Each session has its own seats and its own waitlist.

Attendees browse events and book a seat, which is held for 5 minutes until they confirm it. If a session is full, they can join its waitlist. When a seat is released, the first person in line receives an offer that lasts 10 minutes. If they decline or run out of time, the offer moves to the next person. At any time, a registration is held, waitlisted, offered, confirmed, cancelled, or expired.

Organizers create events, set capacity, and view registrations. Administrators manage accounts and can manage any event.

Several details keep bookings correct. Each booking request carries a unique ID, so a repeated click or a retry after a lost connection does not book twice. A database constraint also stops one person from having two active registrations for a session. If someone confirms just as their hold expires, only one of the two can succeed. A seat released by a cancellation, a decline, or an expired hold goes to the next person in the same database transaction, so a new visitor cannot take it first.

The required technologies are used as follows.

| Requirement | Implementation |
| --- | --- |
| Docker and Compose | One command starts the whole system ([compose.yaml](compose.yaml)) |
| PostgreSQL | Tables, constraints, and triggers managed by [Alembic migrations](migrations) |
| Persistent storage | Docker volumes locally, PersistentVolumeClaims on Kubernetes |
| Kubernetes | Deployments, StatefulSets, Services, health probes ([deploy/kubernetes](deploy/kubernetes)) |
| DigitalOcean | [DOKS configuration](deploy/kubernetes/overlays/doks) with volumes, HTTPS, and scaling |
| Monitoring | Prometheus metrics, a Grafana dashboard, and alerts ([deploy/monitoring](deploy/monitoring)) |

PostgreSQL stores accounts and login sessions, events and their sessions, registrations with every status change, saved results of past requests so that retries are safe, and a record of management actions. The alerts cover overbooking, stalled workers, a high server error rate, and failed or missing backups.

We implemented four advanced features.

**Real-time updates.** After a change is saved, Redis Pub/Sub and WebSockets tell open pages to reload the affected data. The page always reads the actual state from the API. If the connection drops, the browser reconnects by itself and, until then, reloads the event list, seat counts, and My registrations every 10 seconds. A connected page also refreshes every 60 seconds in case a message was lost.

**Security.** Passwords are hashed with Argon2id. Access tokens last 15 minutes, and the refresh token is kept in a cookie that page scripts cannot read. The server checks roles and ownership on every protected request. Logins and bookings are rate limited. In the cloud, traffic uses HTTPS, credentials are stored in Kubernetes Secrets, and network policies protect the databases.

**Auto-scaling and availability.** The API and WebSocket gateway scale from 2 to 3 replicas based on CPU. We stop at 3 because every replica opens up to 10 database connections. At full scale the API, gateway, and worker use at most 70 of PostgreSQL's default 100, which leaves room for rolling updates and maintenance. Health probes and rolling updates keep the service available when a pod is replaced.

**Backup and recovery.** PostgreSQL is backed up to DigitalOcean Spaces every hour. A daily job restores the latest backup into a temporary database and checks it. Recovery is started by an operator and can lose up to about one hour of data.

## User Guide

Open the live URL, or `http://localhost:5173` when running locally. Anyone can browse events. To register, sign in with one of the demo accounts. The passwords for the live site were sent to the TA. For a local run, use the ones in your own `.env.seed`.

| Email | Role |
| --- | --- |
| `demo.admin@example.com` | Administrator |
| `demo.organizer.a@example.com` | Organizer, owns the live demo events |
| `demo.organizer.b@example.com` | Organizer, owns other events |
| `demo.attendee.a@example.com` | Attendee with registrations in every state |
| `demo.attendee.b@example.com` | Attendee with registrations in every state |

Demo holds and offers last 40 days so that they are still there during grading. New bookings use the normal 5- and 10-minute limits. To act as two people at once, use a normal and a private browser window.

### Book a seat

Sign in as Attendee A and open **Live Demo 1: Two-Seat Workshop**. Select **Book seat**, then **Confirm seat** before the countdown ends. No money is charged. **Cancel registration** gives the seat back.

The search box and the **Registration open** filter on the home page help find events. **Kubernetes in Practice** shows open, full, cancelled, and not-yet-open sessions on one page.

![Sessions in different states](doc/images/event-details.png)

### Join a waitlist and receive an offer

1. Open **Live Demo 2: Cancel and Promote** as Attendee A in one window and Attendee B in another. A has the only seat and B is first in line.
2. As A, select **Cancel registration**.
3. B's page changes to `OFFERED` without a refresh. B can confirm or decline.

![An offer arriving live](doc/images/live-offer.png)

To join a queue yourself, open **Cloud Career Panel 2027** as Attendee A and select **Join waitlist** on the Resume Clinic, which is full. **My registrations** lists all your bookings and puts those waiting for your response first.

### Manage events

Sign in as Organizer A and open **Management**. You can create an event, or open the draft **Winter Hackathon 2027** to add a session and publish it. **View roster** shows who is registered and who is waiting.

To see several offers at once, open **Live Demo 3: Grow Capacity** and raise the capacity from 2 to 4. The first two people in line receive offers. Cancelling an event or session requires a reason and ends its registrations.

![Roster with the waitlist](doc/images/organizer-roster.png)

### Manage accounts

Sign in as the administrator and open **Accounts** to change a role or disable an account. Each change needs a reason. Please use one of the guest accounts for testing, since disabling an account signs that person out.

![Account administration](doc/images/admin-accounts.png)

## Development Guide

**Credentials sent to TA.** They are for signing in to the deployed site. For a local run, the steps below generate separate passwords in `.env` and `.env.seed`.

The backend is in `app/`, the website in `frontend/`, database migrations in `migrations/`, deployment and monitoring files in `deploy/`, tests in `tests/`, and design documents in `doc/`.

### Environment setup

Install Docker with Compose, [uv](https://docs.astral.sh/uv/), and, for the frontend tests, Node.js 24.

```sh
git clone https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting.git
cd A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting
uv sync
```

Create `.env` with a random database password and your own JWT key pair. You do not need any keys from us. This replaces any existing `.env`. The other settings have working defaults and are listed in [.env.example](.env.example).

```sh
uv run python - <<'PY'
import secrets
from pathlib import Path
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

key = Ed25519PrivateKey.generate()
private = key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())
public = key.public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo)
text = Path(".env.example").read_text()
for name, value in [
    ("POSTGRES_PASSWORD", secrets.token_hex(16)),
    ("JWT_PRIVATE_KEY", private.decode().strip()),
    ("JWT_PUBLIC_KEY", public.decode().strip()),
]:
    text = text.replace(f"\n{name}=\n", f'\n{name}="{value}"\n')
Path(".env").write_text(text)
PY
```

Create passwords for the demo accounts. They are saved in `.env.seed`, which git ignores.

```sh
uv run python -m app.cli.seed credentials
```

For quick demos, set `HOLD_VALIDITY_SECONDS=30` and `OFFER_VALIDITY_SECONDS=30` in `.env` before starting.

### Start the system and initialize the database

```sh
docker compose up --build -d
docker compose run --rm seed
```

The first command starts everything and runs the database migrations. The second adds the demo accounts and events. It is safe to run again. To return to the original demo data, run the following command. It deletes all existing application data.

```sh
docker compose run --rm seed all --reset --yes
```

The site is at `http://localhost:5173`, the API documentation at `http://localhost:8000/docs`, Prometheus at `http://localhost:9090`, and Grafana at `http://localhost:3000` (login in `.env`).

### Storage

Data is kept in Docker volumes. `docker compose down` keeps them and `docker compose down -v` deletes them. On Kubernetes, PostgreSQL, Redis, Prometheus, and Grafana use PersistentVolumeClaims, which DOKS backs with DigitalOcean Volumes.

### Verify the main features

Start with the live demos in the User Guide. Then check that data survives a full restart; both checks should print the same result:

```sh
docker compose run --rm seed check
docker compose down && docker compose up -d
docker compose run --rm seed check
```

To check monitoring, open the **Ticketbooking overview** dashboard in Grafana. Stop the worker with `docker compose stop worker`; an alert appears in Prometheus after about a minute. Start it again with `docker compose start worker`.

![Grafana dashboard](doc/images/grafana.png)

To check backups, take one and test that it can be restored:

```sh
docker compose run --rm backup backup
docker compose run --rm backup drill
```

### Automated tests

**Backend and frontend.** Start a test database, then run both test suites.

```sh
docker run -d --rm --name booking-test-db -p 55432:5432 -e POSTGRES_USER=test \
  -e POSTGRES_PASSWORD=test -e POSTGRES_DB=booking_test postgres:18
export TEST_DATABASE_URL=postgresql+asyncpg://test:test@127.0.0.1:55432/booking_test
uv run pytest
(cd frontend && npm ci && npm test)
```

**Overbooking.** 100 users compete for 20 seats. In each round they send 1,000 commands in total to book, confirm, cancel, and join the waitlist. This runs 10 rounds.

```sh
ACCEPTANCE_ROUNDS=10 uv run pytest tests/concurrency/test_acceptance.py -k capacity_round -s

# Stop the test database
docker stop booking-test-db
```

**Load test.** 50 users send about 50 requests per second to a 25-seat session for five minutes. 70% are reads and 30% are booking commands. The system must be running with the demo data.

```sh
# Allow 50 users to sign in at once
LOGIN_LIMIT_PER_MINUTE=1000 docker compose up -d --wait api
export LOAD_SESSION_ID=$(uv run python tests/load/prepare.py)
uv run locust -f tests/load/locustfile.py --headless --tags mixed \
  --host http://localhost:8000 --users 50 --spawn-rate 10 --run-time 5m --reset-stats

# Set the login limit back to normal
docker compose up -d --wait api
# Remove the test users: deletes all data and restores the demo data
docker compose run --rm seed all --reset --yes
```

**Results.** We ran these tests on our own computer on 2 December 2026.

| Test | Result |
| --- | --- |
| Overbooking: 100 users, 20 seats, 10 rounds of 1,000 commands | All 10 rounds passed: no overbooking, double booking, or queue jumping |
| Load test: 14,633 requests at 49.7 per second, one API container | 95th percentile 8 ms for reads, 16 ms for new commands; no 5xx or 429 responses, no overbooking |
| Time from a released seat to the next offer (95th percentile) | 1.02 s after expiry, 0.004 s after cancellation |
| PostgreSQL pod deleted on minikube | All registrations and queue positions kept |
| API under load on minikube | Scaled from 2 to 3 replicas |
| Damaged data restored from backup | Recovered, with matching checksums |

The load test ran with the client and server on one Apple M4 Pro, so it does not predict cloud latency. The live site is deployed on DigitalOcean Kubernetes with HTTPS. A backup to Spaces succeeded, and the autoscalers report CPU. A cloud load test has not been run.

### Run on Kubernetes

The [deployment runbook](deploy/README.md) gives the commands for minikube and DOKS. After deploying to minikube, check the pods and volumes, then open the site at `http://localhost:5173`:

```sh
kubectl -n ticketbooking get pods,pvc
kubectl -n ticketbooking port-forward svc/frontend 5173:8080
```

## Deployment Information

**Live URL: https://209.38.12.247.sslip.io**

Our deployment target is DigitalOcean Kubernetes. The [deployment runbook](deploy/README.md) has the full steps.

## AI Assistance & Verification (Summary)

We used AI to explore the architecture, review security choices, configure and debug Docker and Kubernetes, write demo data scripts and tests, and draft documentation, mainly to move faster with tools that were new to us, such as Kubernetes and Prometheus. Its suggestions did not always fit our project. For database backup, it first recommended CloudNativePG with three database nodes and automatic failover. This was a valid design, but it cost about $55 more per month, replaced our planned StatefulSet, and was too complex for the time left. After discussing it, we chose hourly `pg_dump` backups to DigitalOcean Spaces for about $5 more per month, accepting manual recovery and up to about one hour of lost data. We checked this choice by damaging data locally, restoring a backup, and comparing checksums. We checked AI-assisted work with automated tests, Prometheus metrics, and manual testing on Docker Compose and minikube. For example, in the overbooking test 100 users compete for 20 seats over 10 rounds of 1,000 commands, and no round overbooked a session. Examples are in [ai-session.md](ai-session.md).

## Individual Contributions

**Jiawei** (`yinjw00`) worked on booking and the API: the database models, migrations, and triggers ([PR 3](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/3)), the OpenAPI contract ([PR 6](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/6)), authentication, accounts, and rate limiting ([PR 9](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/9)), event management and booking commands ([PR 10](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/10)), and safe retries for management commands ([PR 13](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/13), [PR 14](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/14)).

Most of Jiawei's commits use a misconfigured git email, so GitHub does not count them. To see them:

```sh
git log --author=yinjw --no-merges --oneline
```

**Jianye Zhou** (`Anthony2336`) worked on the waitlist, workers, and backup and recovery: the PRD, the Compose setup ([PR 4](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/4)), waitlist promotion, expiration, and the background worker ([PR 8](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/8)), the decline and leave commands with concurrency and acceptance tests ([PR 12](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/12)), demo data, Redis outage handling and deployment fixes ([PR 16](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/16)), and automated backups with restore checks ([PR 17](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/17)).

**Yifeng He** (`jasonhaha25`) worked on real-time updates and the cloud: the technical design ([PR 1](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/1)), the real-time protocol ([PR 7](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/7)), the WebSocket gateway, frontend, Kubernetes manifests, monitoring, and load scenarios ([PR 11](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/11)), and the final code cleanup ([PR 15](https://github.com/ece1779project/A-Cloud-Native-Event-Booking-Platform-with-Automatic-Waitlisting/pull/15)). Yifeng also deployed the system to DigitalOcean and recorded the final demo video.

## Lessons Learned and Concluding Remarks

The hardest problems to reason about involved time. A request can reach the server before its deadline but wait for a lock until after it. PostgreSQL's `now()` returns the time the transaction started, so it would accept that late request. We now read the clock only after getting the lock.

We also learned to question our own plan. The proposal included a message queue and possibly seat counts in Redis. Once we listed what had to survive a crash, scanning the database covered it, and we had less to build and operate.

Agreeing on the API early let three of us work in parallel. The parts we left vague caused trouble later. For example, we had not decided what a second cancel request should return, and had to change it after merging. Testing against a real PostgreSQL database mattered too, because locks and triggers cannot be tested with mocks.

Some limitations remain. We run a single PostgreSQL instance with no automatic failover. A seat released after registration closes stays empty, because the same deadline applies to bookings and offers. Live updates stop while Redis is down, though bookings continue. There is no sign-up page, so new accounts are created through the API, and alerts are shown in Prometheus but not sent to anyone.

In our concurrency tests the system never sold a seat twice or skipped the person at the front of the line. With more time, we would add email notifications, a CI/CD pipeline, and a standby database.
