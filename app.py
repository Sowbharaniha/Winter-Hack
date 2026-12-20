from collections.abc import Callable, Mapping

from botocore.exceptions import BotoCoreError
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from fog_engine import RISK_WEIGHTS, assess_fog
from handlers import (
    alert_generation,
    decision_recommendation,
    risk_assessment,
    scenario_simulation,
    train_conflict_detection,
)
from digital_twin import digital_twin
from models import (
    DigitalTwinDelayInput,
    DigitalTwinEnvironmentInput,
    DigitalTwinSpeedInput,
    DigitalTwinTickInput,
    ScenarioInput,
)
from repositories import get_repository
from risk_projection_engine import project_network_risk
from simulator import generate_train_event, generate_train_events


app = FastAPI(title="Fog Mode Railway Operations Intelligence")


@app.exception_handler(BotoCoreError)
def handle_storage_unavailable(
    _request: Request, _error: BotoCoreError
) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                "Configured DynamoDB storage is unavailable. "
                "Check the endpoint and table initialization."
            )
        },
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5500",
        "http://127.0.0.1:5500",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    storage_status = get_repository().status()
    return {
        "status": "running",
        "message": "Fog Mode API is ready",
        **storage_status,
    }


@app.get("/health")
def health():
    storage_status = get_repository().status()
    return {
        "status": "healthy" if storage_status["storage_connected"] else "degraded",
        **storage_status,
    }


@app.get("/train-event")
def get_train_event():
    return _save_train_event(_assess_event(generate_train_event()))


@app.get("/trains")
def get_trains():
    trains = _persist_trains(_assess_events(generate_train_events()))
    assessment = _conflict_assessment(trains)
    return {
        "simulated": True,
        "trains": trains,
        "conflicts": assessment["conflicts"],
        "network_assessment": assessment["network_assessment"],
    }


@app.get("/fog-assessment")
def fog_assessment():
    event = _save_train_event(_assess_event(generate_train_event()))
    return {
        "simulated": True,
        "train_data": event,
        "fog_assessment": assess_fog(event),
        "risk_assessment": event["risk_assessment"],
    }


@app.get("/alerts")
def get_alerts(
    severity: str | None = Query(default=None),
    active_only: bool = Query(default=True),
):
    trains = _persist_trains(_assess_events(generate_train_events()))
    conflicts = _conflict_assessment(trains)["conflicts"]
    history = _refresh_alerts(trains, conflicts)
    alerts = [
        alert
        for alert in history
        if (not active_only or alert["active"])
        and (severity is None or alert["severity"] == severity.upper())
    ]
    lead_train = trains[0]
    return {
        "simulated": True,
        "train_data": lead_train,
        "fog_assessment": assess_fog(lead_train),
        "alerts": alerts,
        "history": history,
    }


@app.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: str):
    alert = get_repository().acknowledge(alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"acknowledged": True, "alert": alert}


@app.get("/recommendations")
def get_recommendations():
    trains = _persist_trains(_assess_events(generate_train_events()))
    conflicts = _conflict_assessment(trains)["conflicts"]
    recommendations = _recommendations(trains, conflicts)
    repository = get_repository()
    repository.save_recommendations(recommendations)
    saved = {
        recommendation["recommendation_id"]: recommendation
        for recommendation in repository.list_recommendations()
    }
    return {
        "simulated": True,
        "recommendations": [
            saved[recommendation["recommendation_id"]]
            for recommendation in recommendations
        ],
    }


@app.get("/analytics")
def get_analytics():
    trains = _persist_trains(_assess_events(generate_train_events()))
    assessment = _conflict_assessment(trains)
    conflicts = assessment["conflicts"]
    alerts = _refresh_alerts(trains, conflicts)
    return {
        "simulated": True,
        **_analytics_snapshot(trains, alerts, assessment["network_assessment"]),
    }


@app.post("/scenario")
def run_scenario(scenario: ScenarioInput):
    stored_trains = get_repository().list_trains()
    before_trains = _assess_events(stored_trains or generate_train_events())
    result = _invoke_handler(
        scenario_simulation.handle,
        {"trains": before_trains, "scenario": scenario.model_dump()},
    )
    scenario_record = result.pop("scenario_record")
    get_repository().save_scenario(scenario_record)
    result["scenario_id"] = scenario_record["scenario_id"]
    result["simulated"] = True
    result["notice"] = (
        "Scenario results are temporary and do not change train data. "
        "The comparison was saved to scenario history."
    )
    return result


@app.get("/scenario-history")
def get_scenario_history():
    return {"scenarios": get_repository().list_scenarios()}


@app.get("/recommendation-history")
def get_recommendation_history():
    return {"recommendations": get_repository().list_recommendations()}


@app.get("/train-conflicts")
def get_train_conflicts():
    trains = _persist_trains(_assess_events(generate_train_events()))
    return {
        "simulated": True,
        **_conflict_assessment(trains),
    }


@app.get("/risk-projections")
def get_risk_projections():
    trains = _persist_trains(_assess_events(generate_train_events()))
    return {
        "simulated": True,
        **project_network_risk(trains),
    }


@app.post("/digital-twin/start")
def start_digital_twin():
    return digital_twin.start()


@app.post("/digital-twin/pause")
def pause_digital_twin():
    return digital_twin.pause()


@app.post("/digital-twin/resume")
def resume_digital_twin():
    return digital_twin.resume()


@app.post("/digital-twin/reset")
def reset_digital_twin():
    return digital_twin.reset()


@app.post("/digital-twin/tick")
def advance_digital_twin(tick: DigitalTwinTickInput):
    return _digital_twin_call(digital_twin.advance, tick.ticks)


@app.post("/digital-twin/speed")
def set_digital_twin_speed(speed: DigitalTwinSpeedInput):
    return _digital_twin_call(digital_twin.set_speed, speed.speed)


@app.get("/digital-twin/state")
def get_digital_twin_state():
    return digital_twin.snapshot()


@app.get("/digital-twin/comparison")
def get_digital_twin_comparison():
    return digital_twin.comparison()


@app.get("/digital-twin/events")
def get_digital_twin_events():
    history = digital_twin.history()
    return {"simulated": True, "events": history["events"]}


@app.post("/digital-twin/environment")
def inject_digital_twin_environment(event: DigitalTwinEnvironmentInput):
    return _digital_twin_call(
        digital_twin.inject_environment, event.condition, event.visibility_m
    )


@app.post("/digital-twin/delay")
def inject_digital_twin_delay(event: DigitalTwinDelayInput):
    return _digital_twin_call(
        digital_twin.inject_delay, event.train_id, event.delay_minutes
    )


@app.post("/digital-twin/compare-recommendations")
def compare_digital_twin_recommendations():
    return _digital_twin_call(digital_twin.compare_recommendations)


@app.get("/digital-twin/history")
def get_digital_twin_history():
    return digital_twin.history()


@app.get("/dashboard-data")
def get_dashboard_data():
    repository = get_repository()
    trains = _persist_trains(_assess_events(generate_train_events()))
    assessment = _conflict_assessment(trains)
    conflicts = assessment["conflicts"]
    alerts = _refresh_alerts(trains, conflicts)
    recommendations = _recommendations(trains, conflicts)
    repository.save_recommendations(recommendations)
    saved_recommendations = {
        recommendation["recommendation_id"]: recommendation
        for recommendation in repository.list_recommendations()
    }
    recommendations = [
        saved_recommendations[recommendation["recommendation_id"]]
        for recommendation in recommendations
    ]
    lead_train = max(
        trains, key=lambda train: train["risk_assessment"]["risk_score"]
    )
    return {
        "simulated": True,
        "system": {
            **repository.status(),
            "risk_weights": RISK_WEIGHTS,
        },
        "train_data": lead_train,
        "trains": trains,
        "summary": assessment["network_assessment"],
        "network_assessment": assessment["network_assessment"],
        "conflicts": conflicts,
        "fog_assessment": assess_fog(lead_train),
        "risk_assessment": lead_train["risk_assessment"],
        "alerts": [alert for alert in alerts if alert["active"]],
        "alert_history": alerts,
        "recommendations": recommendations,
        "risk_projections": project_network_risk(trains),
        "analytics": _analytics_snapshot(
            trains, alerts, assessment["network_assessment"]
        ),
    }


def _assess_event(event: dict[str, object]) -> dict[str, object]:
    assessed = dict(event)
    result = _invoke_handler(risk_assessment.handle, assessed)
    assessed["risk_assessment"] = result["risk_assessment"]
    assessed["operational_status"] = assessed["risk_assessment"]["status"]
    return assessed


def _assess_events(events: list[dict[str, object]]) -> list[dict[str, object]]:
    return [_assess_event(event) for event in events]


def _persist_trains(trains: list[dict[str, object]]) -> list[dict[str, object]]:
    return get_repository().save_trains(trains)


def _save_train_event(event: dict[str, object]) -> dict[str, object]:
    saved = get_repository().save_trains([event])
    matching = next(
        (train for train in saved if train.get("train_id") == event["train_id"]),
        None,
    )
    if matching is None:
        raise RuntimeError("Storage did not return the saved train event")
    return matching


def _conflict_assessment(
    trains: list[dict[str, object]],
) -> dict[str, object]:
    return _invoke_handler(train_conflict_detection.handle, {"trains": trains})


def _refresh_alerts(
    trains: list[dict[str, object]],
    conflicts: list[dict[str, object]],
) -> list[dict[str, object]]:
    result = _invoke_handler(
        alert_generation.handle, {"trains": trains, "conflicts": conflicts}
    )
    alerts = result.get("alerts")
    if not isinstance(alerts, list):
        raise HTTPException(status_code=500, detail="Invalid alert handler result")
    return get_repository().update_active(alerts)


def _invoke_handler(
    handler: Callable[[Mapping[str, object]], dict[str, object]],
    event: dict[str, object],
) -> dict[str, object]:
    result = handler(event)
    if result.get("ok") is not True:
        error = result.get("error")
        message = (
            str(error.get("message", "Invalid request"))
            if isinstance(error, dict)
            else "Invalid request"
        )
        raise HTTPException(status_code=422, detail=message)
    data = result.get("data")
    if not isinstance(data, dict):
        raise HTTPException(status_code=500, detail="Handler returned invalid data")
    return data


def _digital_twin_call(
    handler: Callable[..., dict[str, object]], *args: object
) -> dict[str, object]:
    try:
        return handler(*args)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _risk_distribution(trains: list[dict[str, object]]) -> dict[str, int]:
    return {
        status: sum(train["operational_status"] == status for train in trains)
        for status in ("SAFE", "TIGHT", "AT RISK", "CRITICAL")
    }


def _status_distribution(trains: list[dict[str, object]]) -> dict[str, int]:
    return _risk_distribution(trains)


def _recommendations(
    trains: list[dict[str, object]],
    conflicts: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    result = _invoke_handler(
        decision_recommendation.handle,
        {"trains": trains, "conflicts": conflicts or []},
    )
    recommendations = result["recommendations"]
    if not isinstance(recommendations, list):
        raise HTTPException(status_code=500, detail="Invalid recommendation handler result")
    return recommendations


def _alert_severity_counts(alerts: list[dict[str, object]]) -> dict[str, int]:
    return {
        severity: sum(
            alert["severity"] == severity and alert["active"] for alert in alerts
        )
        for severity in ("CRITICAL", "HIGH", "WARNING", "INFO")
    }


def _analytics_snapshot(
    trains: list[dict[str, object]],
    alerts: list[dict[str, object]],
    network_assessment: dict[str, object],
) -> dict[str, object]:
    category_counts = {
        category: sum(alert.get("category") == category for alert in alerts)
        for category in ("RISK", "DELAY", "PLATFORM", "VISIBILITY", "CONFLICT")
    }
    return {
        "risk_distribution": _risk_distribution(trains),
        "status_distribution": _status_distribution(trains),
        "network_assessment": network_assessment,
        "conflict_heatmap": network_assessment.get("conflict_heatmap", []),
        "most_affected_trains": network_assessment.get("most_affected_trains", []),
        "risk_distribution": network_assessment.get("risk_distribution", {}),
        "platform_utilization": network_assessment.get("platform_utilization", []),
        "delay_propagation": network_assessment.get("delay_propagation", []),
        "conflict_count": network_assessment["conflict_count"],
        "visibility_risk": [
            {
                "train_id": train["train_id"],
                "visibility": train["visibility"],
                "risk_score": train["risk_assessment"]["risk_score"],
            }
            for train in trains
        ],
        "delay_by_train": [
            {"train_id": train["train_id"], "delay_minutes": train["delay_minutes"]}
            for train in trains
        ],
        "delay_trend": _simulated_delay_trend(trains),
        "alert_severity_counts": _alert_severity_counts(alerts),
        "alert_history_frequency": category_counts,
    }


def _simulated_delay_trend(trains: list[dict[str, object]]) -> dict[str, object]:
    average_delay = (
        sum(train["delay_minutes"] for train in trains) / len(trains) if trains else 0
    )
    offsets = (3, 1, 4, 2, -1, 0)
    return {
        "source": "synthetic demonstration series",
        "periods": ["-5h", "-4h", "-3h", "-2h", "-1h", "now"],
        "average_delay_minutes": [
            round(max(0, average_delay + offset), 1) for offset in offsets
        ],
    }
