# Swarm Sentinel

<p align="center">
  <img src="docs/media/swarm-sentinel-hero.svg" alt="Swarm Sentinel hero banner" width="100%">
</p>

<p align="center">
  <strong>Production-grade diagnostics for Docker Swarm clusters.</strong>
</p>

<p align="center">
  Swarm Sentinel inspects live Swarm state, detects common failure patterns, and turns them into plain-English diagnoses with exact remediation commands.
</p>

## Overview

Swarm Sentinel is a lightweight diagnostic console for Docker Swarm. It is built around practical failure cases seen in real operations: replicas stuck at `0/N`, restart loops, overlay network breakage, placement mismatches, registry pull failures, and host networking issues that surface as task churn.

Instead of bouncing between `docker service ps`, node inspection, network inspection, and container logs, the tool pulls those signals into a single interface with structured diagnosis and copy-paste commands.

## Demo

<p align="center">
  <img src="docs/media/service-grid-demo.svg" alt="Swarm Sentinel dashboard overview" width="100%">
</p>

<p align="center">
  <img src="docs/media/diagnosis-panel-demo.svg" alt="Swarm Sentinel diagnosis panel" width="100%">
</p>

## Features

- Live service inventory with healthy, degraded, and critical states
- Replica visibility with desired vs running counts
- Rule-based diagnosis engine for common Swarm failure patterns
- Plain-English issue explanations with exact investigation and fix commands
- Recent failing task logs surfaced inline
- Auto-refresh every 30 seconds plus manual scan
- Static no-build dashboard served by FastAPI or opened directly
- No external APIs, no database, and no persistent state

## Built-In Diagnostic Rules

The rule engine lives in `api/diagnostics.py` and currently detects:

- `0/N` replica failures with pending or starting network setup errors, flagged as a likely `bridge-nf-call-iptables` or `br_netfilter` host issue
- Restart loops when a service has more than 3 failed task restarts in the last 10 minutes
- Overlay network and Swarm DNS warning signals
- Resource and placement constraint mismatches such as `no suitable node`
- Image pull and registry authentication failures such as `pull access denied` and `manifest unknown`

Each rule returns structured evidence, a likely root cause, and exact shell commands to investigate or remediate the problem.

## Tech Stack

- API: FastAPI, Docker Python SDK, Pydantic
- Dashboard: vanilla HTML, CSS, and JavaScript
- Runtime model: live Docker queries only, no database

## Repository Layout

```text
swarm-sentinel/
├── api/
│   ├── app.py
│   ├── docker_client.py
│   ├── diagnostics.py
│   ├── schemas.py
│   └── requirements.txt
├── dashboard/
│   ├── index.html
│   ├── style.css
│   └── dashboard.js
├── docs/
│   └── media/
├── Dockerfile
├── docker-compose.yml
└── README.md
```

## Quick Start

### Run With Docker Compose

Requirements:

- Docker installed and running
- The Docker engine must be part of an active Swarm for cluster diagnostics

Start the app:

```bash
docker-compose up --build
```

Open `http://localhost:8002`.

The Compose setup mounts `/var/run/docker.sock` into the container so Swarm Sentinel can inspect the host Swarm directly.

### Run Locally With Uvicorn

Requirements:

- Python 3.11 or newer
- Docker daemon running locally
- Access to `/var/run/docker.sock`

Install dependencies:

```bash
cd api
pip install -r requirements.txt
```

Start the app:

```bash
uvicorn app:app --host 0.0.0.0 --port 8002 --reload
```

Open `http://localhost:8002`.

If you open `dashboard/index.html` directly with `file://`, the dashboard will call `http://localhost:8002` by default.

## Live Testing Against Swarm

Initialize Swarm if needed:

```bash
docker swarm init
```

Create a healthy service:

```bash
docker service create --name demo-web --replicas 2 nginx:alpine
```

Create a restart-looping service:

```bash
docker service create --name demo-crash --restart-condition any alpine:3.20 sh -c "echo crashing && exit 1"
```

Create an image pull failure:

```bash
docker service create --name demo-bad-image definitely-not-real-image:latest
```

Inspect what Swarm sees:

```bash
docker service ls
docker service ps demo-web --no-trunc
docker service ps demo-crash --no-trunc
docker service ps demo-bad-image --no-trunc
```

The dashboard should discover those services automatically and surface the expected diagnosis.

## API Endpoints

- `GET /api/services`
- `GET /api/services/{service_name}/diagnose`
- `GET /api/services/{service_name}/tasks`
- `GET /api/health-summary`
- `POST /api/scan`

If Docker is unreachable, socket permissions are wrong, or the engine is not in active Swarm mode, the API returns a clear JSON error instead of crashing.

## Extending Diagnostics

1. Open `api/diagnostics.py`.
2. Add a new `detect_*` function that accepts the shared service/task context.
3. Return an `Issue` when the rule matches, otherwise return `None`.
4. Append the function to the `RULES` list.

The new rule will automatically appear in the diagnosis endpoint and dashboard.

## Operational Notes

- For full cluster visibility, run Swarm Sentinel on a Swarm manager node.
- The app is read-only. It does not modify the cluster.
- The tool is intended for diagnosis and faster triage, not automated remediation.

## Security

- Swarm Sentinel reads directly from the Docker daemon through `/var/run/docker.sock`.
- Docker socket access is highly sensitive and should be treated as privileged infrastructure access.
- Do not expose this app directly to the public internet without adding authentication, network restrictions, and a reverse proxy strategy you trust.
- The default `docker-compose.yml` is intended for local or internal-only deployment on trusted networks.
- If you publish this repository, publish the code only. Do not treat the default deployment as safe for public unauthenticated hosting.

## License

MIT
