# Fog Mode Hackathon Demo Kit

## What is implemented

Fog Mode is a local, simulated railway operations decision-support demo. It
uses deterministic, rule-based risk, conflict, projection, scenario, and
recommendation engines. It does not use a trained machine-learning model,
live railway telemetry, live weather, or production railway infrastructure.
Recommendations and scenario outcomes are estimates; the application does not
execute railway actions.

## Architecture

```mermaid
flowchart LR
    Operator[Operator]
    UI[Static HTML / CSS / JavaScript dashboard]
    API[FastAPI on localhost:8000]
    Risk[Risk assessment and projections]
    Network[Conflict detection and network analytics]
    Scenario[Snapshot-based scenario engine]
    Optimizer[Advisory recommendation optimizer]
    Twin[Tick-based Digital Twin]
    Handlers[Lambda-style shared handlers]
    Repository[Storage abstraction]
    Files[Local JSON files - default]
    DynamoDB[DynamoDB Local - optional]
    Reports[Local report files]
    SAM[AWS SAM template - not deployed]

    Operator --> UI
    UI --> API
    API --> Handlers
    Handlers --> Risk
    Handlers --> Network
    API --> Scenario
    Scenario --> Risk
    Scenario --> Network
    Scenario --> Optimizer
    API --> Twin
    Twin --> Risk
    Twin --> Network
    Twin --> Optimizer
    API --> Repository
    Repository --> Files
    Repository -. optional local service .-> DynamoDB
    API --> Reports
    SAM -. future deployment preparation .-> Handlers
```

The scenario engine deep-copies the current stored train snapshot, applies
scenario inputs to that copy, recalculates risk and conflicts, then saves only
the scenario result to scenario history. It does not save modified trains.
Targeted delay propagation is based on detected shared schedule/resource
conflicts and is capped at 30 additional minutes per affected train. A selected
high-priority train is protected from incoming simulated propagation, and its
recommendations are listed first; this is a scenario assumption, not a real
dispatch rule.

## Technology and local setup

- Python 3.12, FastAPI, Uvicorn, Pydantic, and boto3.
- Static HTML, CSS, and JavaScript frontend.
- JSON file storage by default; DynamoDB Local is optional.
- No AWS account, credentials, paid API, Docker, or Java is needed for normal
  local development.

From the project directory, start the backend:

```bash
python3 -m pip install -r backend/requirements.txt
cd backend
python3 -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

In another terminal, from the project directory, start the frontend:

```bash
python3 -m http.server 5500 --bind 127.0.0.1 --directory frontend
```

Open `http://127.0.0.1:5500`. API docs are at
`http://127.0.0.1:8000/docs`. See [README.md](./README.md) for environment
configuration, optional DynamoDB Local instructions, and API routes.

## Presentation outline

1. **Problem and objective (30 seconds):** Low visibility, delays, and shared
   railway resources can interact. Fog Mode demonstrates how an operator could
   inspect those interactions using simulated data.
2. **Architecture (40 seconds):** Show the local dashboard, FastAPI backend,
   shared rule-based engines, JSON persistence, and optional DynamoDB Local.
   Emphasize that the SAM template is preparation only and is not deployed.
3. **Risk and conflicts (45 seconds):** Show train-level risk factors,
   network conflicts, fixed-visibility projections, and their explanations.
4. **Digital Twin (60 seconds):** Start the fictional network, inject fog,
   observe speed constraints, risk/conflict changes, alerts, and timeline
   events, then restore visibility and reset.
5. **What-if scenarios and decisions (60 seconds):** Select a scenario, choose
   a train for additional delay and optionally mark a high-priority train.
   Compare the baseline and copied scenario, inspect any propagated delay and
   newly detected conflicts, then review advisory optimizer candidates.
6. **Validation and limitations (30 seconds):** State the tested suite count
   from the latest run. Clarify that the network and data are simulated,
   projections are rule-based rather than ML, and no operational action is
   executed.

## Four-minute demonstration script

### 0:00–0:25 — Introduce the application

> “Fog Mode is a local railway risk decision-support demonstration. All train
> and environmental data shown here are simulated. Risk projections are
> deterministic rules, not machine-learning predictions, and recommendations
> are not executed.”

Start the app using the commands above. Point out the `LOCAL MODE` indicator.

### 0:25–1:10 — Inspect the network

Open **Overview**, then **Network Map**. Select a train and show its simulated
route and risk details. Note that the map is a schematic, not geographic
tracking.

### 1:10–2:00 — Demonstrate the Digital Twin

Open **Digital Twin**, press **Start**, and let a few ticks advance. Select
**Dense fog** and apply the environment event. Point to changed train speeds,
network risk, active alerts, projections, and the event timeline. Select normal
conditions to demonstrate visibility recovery, then **Pause** and **Reset**.

### 2:00–2:40 — Explain risk and conflicts

Open **Risk Intelligence**. Show a conflict explanation, train-level factor
breakdown, and the current/moderate/dense/extreme rule-based projection
comparison. State that these are illustrative estimates, not safety
certification.

### 2:40–3:35 — Run an isolated scenario

Open **Scenario Simulator**. Select **Sudden Train Delay**, choose a delay
target, and optionally select a high-priority train. Press **Run simulation**.
Compare baseline and scenario risk, delay, affected trains/sections, conflicts,
and any schedule-based propagation. Explain that propagation is capped and
depends on the generated schedule; zero propagation is also a valid result.
Review the optimizer candidates, which are advisory only. Run a second preset
if time allows and point to **Scenario history**.

### 3:35–4:00 — Close with decision support and limitations

Open **Decision Centre** and show a recommendation’s reason, risk before/after,
and operational trade-off. Finish by confirming that the UI remains in local
simulation mode, no AWS resources were deployed, no paid services are required,
and no action was sent to a railway system.

## Deployment and demonstration limits

- The normal application path is local and file-backed.
- DynamoDB Local is an optional development integration; it requires the
  official local service and is not needed for the demo.
- `template.yaml` is future AWS SAM infrastructure code, not a deployed stack.
  AWS deployment may incur charges and has not been tested or performed.
- The railway network is fictional, event generation may vary between
  dashboard refreshes, and results are not a substitute for railway operating
  rules, dispatch systems, or safety validation.
