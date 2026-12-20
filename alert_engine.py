from typing import Mapping

from repositories import Repository, get_repository


alert_store: Repository = get_repository()


def build_alert_candidates(
    events: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]] | None = None,
) -> list[dict[str, object]]:
    if not isinstance(events, list) or any(
        not isinstance(event, Mapping) for event in events
    ):
        raise TypeError("events must be a list of objects")
    alerts = []
    for event in events:
        for field in (
            "train_id",
            "timestamp",
            "risk_assessment",
            "delay_minutes",
            "platform_available",
            "visibility",
        ):
            if field not in event:
                raise ValueError(f"train event is missing required field: {field}")
        train_id = str(event["train_id"])
        timestamp = str(event["timestamp"])
        risk = event["risk_assessment"]
        if not isinstance(risk, Mapping):
            raise TypeError("event risk_assessment must be a mapping")

        score = risk["risk_score"]
        status = str(risk["status"])
        recommendation = str(risk["recommendation"])
        if score >= 30:
            severity = "CRITICAL" if score >= 75 else "HIGH" if score >= 50 else "WARNING"
            alerts.append(
                _alert(
                    train_id,
                    "RISK",
                    severity,
                    f"Train risk is {score}/100 ({status}).",
                    recommendation,
                    timestamp,
                )
            )

        delay = event["delay_minutes"]
        if delay > 15:
            alerts.append(
                _alert(
                    train_id,
                    "DELAY",
                    "HIGH" if delay > 30 else "WARNING",
                    f"Train is delayed by {delay} minutes.",
                    "Prioritize the train and review its schedule buffer.",
                    timestamp,
                )
            )

        if not event["platform_available"]:
            if "platform_number" not in event:
                raise ValueError(
                    "train event is missing required field: platform_number"
                )
            alerts.append(
                _alert(
                    train_id,
                    "PLATFORM",
                    "CRITICAL" if score >= 75 else "HIGH",
                    f"Platform {event['platform_number']} is unavailable.",
                    "Assign an available platform before arrival.",
                    timestamp,
                )
            )

        if event["visibility"] <= 200:
            alerts.append(
                _alert(
                    train_id,
                    "VISIBILITY",
                    "CRITICAL" if event["visibility"] <= 100 else "HIGH",
                    f"Visibility is reduced to {event['visibility']} metres.",
                    "Reduce speed and monitor visibility before release.",
                    timestamp,
                )
            )
    for conflict in conflicts or []:
        if not isinstance(conflict, Mapping):
            raise TypeError("each conflict must be an object")
        for field in (
            "conflict_type",
            "severity",
            "description",
            "recommended_actions",
        ):
            if field not in conflict:
                raise ValueError(f"conflict is missing required field: {field}")
        train_ids = conflict.get("train_ids")
        if not isinstance(train_ids, list) or not train_ids:
            raise ValueError("conflict train_ids must be a non-empty list")
        event_timestamps = [
            str(event["timestamp"])
            for event in events
            if str(event["train_id"]) in train_ids
        ]
        if not event_timestamps:
            raise ValueError("conflict references a train that is not in the event list")
        conflict_type = str(conflict["conflict_type"])
        severity = str(conflict["severity"])
        timestamp = max(event_timestamps)
        train_id = str(train_ids[0])
        alert = _alert(
            train_id,
            "CONFLICT",
            severity,
            str(conflict["description"]),
            "; ".join(str(action) for action in conflict["recommended_actions"]),
            timestamp,
        )
        alert["id"] = (
            f"{'-'.join(str(item) for item in sorted(train_ids))}-"
            f"conflict-{conflict_type.lower()}"
        )
        alert["conflict_type"] = conflict_type
        alert["train_ids"] = train_ids
        alerts.append(alert)
    return alerts


def refresh_alert_history(
    events: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]] | None = None,
) -> list[dict[str, object]]:
    return alert_store.update_active(build_alert_candidates(events, conflicts))


def acknowledge_alert(alert_id: str) -> dict[str, object] | None:
    return alert_store.acknowledge(alert_id)


def _alert(
    train_id: str,
    category: str,
    severity: str,
    message: str,
    recommended_action: str,
    timestamp: str,
) -> dict[str, object]:
    return {
        "id": f"{train_id}-{category.lower()}",
        "train_id": train_id,
        "category": category,
        "severity": severity,
        "message": message,
        "description": message,
        "recommended_action": recommended_action,
        "timestamp": timestamp,
    }
