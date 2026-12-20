# Fog Mode

Fog Mode is a local railway-operations demonstration. It simulates train and
weather conditions, calculates weighted train risk in the FastAPI backend,
detects simulated network conflicts, provides operator recommendations, and
persists its local records. The default configuration uses JSON files and does
not require AWS credentials, an AWS account, or DynamoDB Local.

For the architecture diagram, hackathon presentation outline, and a timed
demonstration workflow, see [HACKATHON_DEMO.md](./HACKATHON_DEMO.md).

## Requirements

- Python 3.12 (Python 3.10+ should also work)
- The packages listed in `backend/requirements.txt`

## Run the backend

From the project directory:

```bash
python3 -m pip install -r backend/requirements.txt
cd backend
python3 -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

The API listens at `http://127.0.0.1:8000`. Interactive API documentation is
available at `http://127.0.0.1:8000/docs`.

## Run the dashboard

In a second terminal, from the project directory:

```bash
python3 -m http.server 5500 --bind 127.0.0.1 --directory frontend
```

Open `http://127.0.0.1:5500`. The dashboard fetches a simulated snapshot from
`http://127.0.0.1:8000/dashboard-data` when it loads or when Refresh Data is
clicked. Train snapshots, alerts, recommendations, and scenario comparisons
are persisted before being returned.

## Dashboard functionality

- Overview KPIs, searchable and filterable train monitoring, weighted risk
  charts, environmental conditions, and priority alerts.
- The Network Map draws the simulated station routes, lets you select a train
  from the map, roster, or selector, and shows its current simulated station
  and operating details. Its layout is schematic, not geographic; it does not
  use real coordinates or live train tracking.
- The Railway Digital Twin runs a separate, tick-driven simulation over a
  fictional network. It reserves shared track sections and station platforms,
  applies visibility-based speed limits, recalculates existing train risk and
  network conflicts, produces simulated alerts, and records departure, arrival,
  delay, conflict, risk, visibility-recovery, and alert events. Rule-based risk
  projections reuse the existing projection engine. Start, pause, resume, reset,
  speed control, fog injection, and train-delay injection are available in the
  Digital Twin view. This is a local demonstration model, not a live railway
  connection or safety-validation system.
- Digital Twin state and event history persist in `data/digital_twin.json`
  (or under `FOG_MODE_DATA_DIR`). Recommendation comparisons run against a
  copied snapshot and are labeled as estimates; they do not modify the live
  twin state or execute operational actions.
- Separate views for monitoring, risk-factor breakdown, scenario simulation,
  decisions, alert history, analytics, and local system settings.
- Scenario presets and controls for fog, visibility, speed, additional delay,
  delay-target train, optional high-priority train, weather, track conditions,
  and platform availability. A scenario reads a copied current train snapshot;
  it never overwrites train records. Delay propagation is schedule/resource
  based and capped at 30 added minutes per affected train. Recommendations
  remain advisory. Each comparison is saved separately as scenario history.
- Local alert history and acknowledgement are stored in
  `data/alerts.json`. Override its location with
  `FOG_MODE_ALERT_STORE_PATH` if needed.
- The risk weights are centralized in `backend/fog_engine.py` and returned by
  the API for display. Risk classification and recommendations are calculated
  by the backend. Optionally set `FOG_MODE_RISK_WEIGHTS` to a JSON object with
  the exact factor names shown in the System Settings view; provided weights
  are validated and normalized at startup.
- Railway network intelligence identifies overlapping platform and track
  windows, short schedule buffers, delay propagation, and configured
  visibility/speed restrictions. The default turnaround, buffer, movement
  separation, and optimizer constraints are documented in the backend
  engines and can be overridden through their function or handler inputs.
- Risk projections compare current conditions with fixed moderate, dense, and
  extreme fog assumptions. They are deterministic rule-based estimates, not
  machine-learning predictions or real-world safety forecasts. The decision
  optimizer compares advisory interventions and reports estimated risk,
  conflict, delay, and operational trade-offs; it never changes train data or
  executes an action.
- Conflict heatmaps, affected-train rankings, platform utilization, and delay
  propagation are calculated from the current simulated network snapshot.
  Station capacity defaults to eight platforms for this illustrative metric.
- The analytics delay trend is a synthetic demonstration series derived from
  the current sample, not recorded historical railway data.
- Train, alert, scenario, and recommendation storage supports local files and
  optional DynamoDB; report storage supports local files and an optional S3
  adapter. File-backed storage is the default. The current mode is reported as
  `LOCAL MODE`, `AWS CONFIGURED`, or `AWS CONNECTED`. Local file storage and
  DynamoDB Local both report `LOCAL MODE`; AWS is only reported as connected
  after a successful operation against an AWS-mode DynamoDB endpoint. The
  health endpoint reports degraded status and DynamoDB-backed API operations
  return HTTP 503 when the configured DynamoDB service is unavailable.

## Optional DynamoDB Local

DynamoDB Local is optional. The default file-backed setup above works without
Docker, Java, AWS credentials, or cloud access.

1. Install Docker Desktop if it is not already available.
2. From the project directory, start the official Amazon DynamoDB Local image:

   ```bash
   docker compose up -d dynamodb-local
   ```

   The host port is **8001** (FastAPI remains on 8000). Data is persisted in
   `data/dynamodb/`.
3. Install Python dependencies if needed, then initialize the local tables:

   ```bash
   python3 -m pip install -r backend/requirements.txt
   cd backend
   FOG_MODE_STORAGE_BACKEND=dynamodb FOG_MODE_DYNAMODB_MODE=local python3 init_dynamodb.py
   ```
4. Start FastAPI in that terminal with local DynamoDB selected:

   ```bash
   FOG_MODE_STORAGE_BACKEND=dynamodb \
   FOG_MODE_DYNAMODB_MODE=local \
   FOG_MODE_DYNAMODB_ENDPOINT_URL=http://127.0.0.1:8001 \
   python3 -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
   ```

   Start the frontend separately using the command in “Run the dashboard.”

The DynamoDB adapter uses dummy credentials only for the loopback local
endpoint. It never uses real or hard-coded AWS credentials. DynamoDB Local
stores trains, alerts, scenario history, and recommendations in the four
configured tables. `backend/init_dynamodb.py` is idempotent and refuses remote
endpoints.

## Lambda and AWS SAM preparation

The five modules under `backend/handlers/` expose validated Lambda entrypoints
and are also invoked directly by FastAPI, so the business calculations are
shared. `template.yaml` defines deployment-ready SAM resources, API Gateway
routes, DynamoDB tables/indexes, and table-scoped IAM policies. **The template
has not been deployed and creates no AWS resources.** AWS deployment can incur
charges and is outside this local-only setup.

## API endpoints

- `GET /` — API status
- `GET /health` — health status
- `GET /train-event` — one simulated train event
- `GET /fog-assessment` — event and fog assessment
- `GET /trains` — the current simulated train network
- `GET /train-conflicts` — conflicts and network-wide risk assessment
- `GET /risk-projections` — current, moderate-fog, dense-fog, and extreme-fog
  rule-based risk projections
- `POST /digital-twin/start`, `/pause`, `/resume`, and `/reset` — control the
  local Digital Twin session
- `POST /digital-twin/tick` — advance 1–120 simulation minutes while running
- `POST /digital-twin/speed` — persist the simulation tick rate (0.5x, 1x, 2x,
  or 5x)
- `GET /digital-twin/state` — current simulated network, train, risk, and
  occupancy state, active alerts, metrics, and rule-based projections
- `GET /digital-twin/comparison` — baseline, fog-affected, current, and
  counterfactual outcome snapshots
- `GET /digital-twin/events` — chronological simulation event timeline
- `POST /digital-twin/environment` — inject a supported fog condition or
  visibility value
- `POST /digital-twin/delay` — inject a bounded delay for a train
- `POST /digital-twin/compare-recommendations` — estimate a feasible
  intervention on a copied network snapshot without changing live state
- `GET /digital-twin/history` — completed simulation session summaries and
  event history
- `GET /alerts` — active alerts and persisted history; supports `severity` and
  `active_only` query parameters
- `POST /alerts/{alert_id}/acknowledge` — acknowledge an alert
- `GET /recommendations` — deterministic decision suggestions
- `GET /analytics` — analytics for the current simulated sample
- `POST /scenario` — calculate a temporary before/after scenario. Optional
  `delay_train_id` targets the additional delay to one train; without it, the
  additional delay applies to all trains. Optional `priority_train_id` protects
  that train from incoming simulated delay propagation and surfaces its
  recommendations first. Neither input executes timetable changes.
- `GET /scenario-history` — stored scenario comparisons
- `GET /recommendation-history` — stored operator recommendations
- `GET /dashboard-data` — all dashboard data in one response

## Run backend tests

From the project directory:

```bash
python3 -m unittest discover -s backend -p 'test_*.py' -v
```

The tests cover deterministic risk scoring, conflict detection, Lambda-style
invocation, file-backed persistence, mocked DynamoDB table creation and record
operations, API integration, advisory intervention comparisons, network
analytics, risk projections, report-storage adapters, and Digital Twin
movement, arrivals, exclusive resource occupancy, fog changes, delay
propagation, pause/resume/reset, persistence, and scenario-copy isolation,
targeted delays, priority handling, and optimizer output. A live DynamoDB Local
connection requires Docker Desktop; no DynamoDB service or AWS resource is
started by the test suite.