import math
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Mapping
from uuid import uuid4

from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk
from network_engine import summarize_network
from recommendation_engine import generate_recommendations


MAX_PROPAGATED_DELAY_PER_TRAIN_MINUTES = 30


def simulate_scenario(
    trains: list[Mapping[str, object]], scenario: Mapping[str, object]
) -> dict[str, object]:
    if not isinstance(trains, list) or not trains:
        raise ValueError("trains must be a non-empty list")
    if not isinstance(scenario, Mapping):
        raise TypeError("scenario must be an object")

    baseline_trains = [deepcopy(dict(train)) for train in trains]
    scenario_data = dict(scenario)
    train_ids = {str(train.get("train_id", "")) for train in baseline_trains}
    delay_train_id = scenario_data.get("delay_train_id")
    priority_train_id = scenario_data.get("priority_train_id")
    for field, selected_id in (
        ("delay_train_id", delay_train_id),
        ("priority_train_id", priority_train_id),
    ):
        if selected_id is not None and (
            not isinstance(selected_id, str) or selected_id not in train_ids
        ):
            raise ValueError(f"{field} must reference a train in the supplied snapshot")

    before_conflicts = detect_train_conflicts(baseline_trains)
    baseline_summary = summarize_network(baseline_trains, before_conflicts)
    after_trains = []
    for train in baseline_trains:
        train_id = str(train["train_id"])
        if delay_train_id is None:
            delay_minutes = int(train.get("delay_minutes", 0)) + int(
                scenario_data["train_delay"]
            )
        elif train_id == delay_train_id:
            delay_minutes = int(train.get("delay_minutes", 0)) + int(
                scenario_data["train_delay"]
            )
        else:
            delay_minutes = int(train.get("delay_minutes", 0))
        after_trains.append(
            _apply_scenario(
                train,
                scenario_data,
                delay_minutes=delay_minutes,
                priority_train_id=priority_train_id,
            )
        )

    delay_propagation = []
    if delay_train_id is not None and int(scenario_data["train_delay"]) > 0:
        delay_propagation = _propagate_scenario_delay(
            after_trains,
            str(delay_train_id),
            str(priority_train_id) if priority_train_id is not None else None,
        )

    after_conflicts = detect_train_conflicts(after_trains)
    after_summary = summarize_network(after_trains, after_conflicts)
    train_changes = _compare_trains(baseline_trains, after_trains)
    affected_trains = [
        item for item in train_changes if item["affected"]
    ]
    affected_train_ids = {str(item["train_id"]) for item in affected_trains}
    affected_sections = _affected_sections(after_trains, after_conflicts, affected_train_ids)
    before_conflict_ids = {str(item["conflict_id"]) for item in before_conflicts}
    after_conflict_ids = {str(item["conflict_id"]) for item in after_conflicts}
    new_conflicts = [
        item for item in after_conflicts if item["conflict_id"] not in before_conflict_ids
    ]
    resolved_conflicts = [
        item for item in before_conflicts if item["conflict_id"] not in after_conflict_ids
    ]
    recommendations = generate_recommendations(after_trains, after_conflicts)
    if priority_train_id is not None:
        recommendations.sort(
            key=lambda item: (
                str(item["train_id"]) != str(priority_train_id),
                -int(item["risk_before"]),
                str(item["train_id"]),
            )
        )
    scenario_id = str(uuid4())
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return {
        "scenario": scenario_data,
        "before": baseline_summary,
        "after": after_summary,
        "trains": after_trains,
        "conflicts": after_conflicts,
        "network_impact": {
            "network_risk_change": (
                after_summary["network_risk_score"]
                - baseline_summary["network_risk_score"]
            ),
            "average_risk_change": (
                after_summary["average_risk"] - baseline_summary["average_risk"]
            ),
            "conflict_count_change": (
                after_summary["conflict_count"] - baseline_summary["conflict_count"]
            ),
            "new_conflict_count": len(new_conflicts),
            "resolved_conflict_count": len(resolved_conflicts),
            "total_delay_before_minutes": sum(
                int(train.get("delay_minutes", 0)) for train in baseline_trains
            ),
            "total_delay_after_minutes": sum(
                int(train.get("delay_minutes", 0)) for train in after_trains
            ),
            "affected_train_count": len(affected_trains),
            "affected_train_ids": sorted(affected_train_ids),
            "affected_section_count": len(affected_sections),
            "affected_sections": affected_sections,
            "propagated_delay_minutes": sum(
                int(item["delay_minutes"]) for item in delay_propagation
            ),
        },
        "train_changes": train_changes,
        "delay_propagation": delay_propagation,
        "recommendations": recommendations,
        "priority_train_id": priority_train_id,
        "priority_rule": (
            "The selected train is not assigned incoming propagated delay and its "
            "recommendations are listed first. No timetable action is executed."
            if priority_train_id is not None
            else "No train priority override was selected."
        ),
        "notice": (
            "Scenario results are temporary. Baseline train data was not modified; "
            "only this scenario history record was saved. Recommendations are "
            "advisory estimates and no operational action was executed. "
            + (
                "The selected priority train is protected from estimated incoming "
                "delay propagation as an explicit scenario assumption."
                if priority_train_id is not None
                else ""
            )
        ),
        "scenario_record": {
            "scenario_id": scenario_id,
            "scenario_name": str(scenario_data.get("scenario", "Custom Scenario")),
            "input_conditions": scenario_data,
            "baseline_results": {
                "summary": baseline_summary,
                "trains": baseline_trains,
                "conflicts": before_conflicts,
            },
            "simulated_results": {
                "summary": after_summary,
                "trains": after_trains,
                "conflicts": after_conflicts,
                "train_changes": train_changes,
                "delay_propagation": delay_propagation,
                "recommendations": recommendations,
                "network_impact": {
                    "affected_train_count": len(affected_trains),
                    "affected_train_ids": sorted(affected_train_ids),
                    "affected_sections": affected_sections,
                    "new_conflict_count": len(new_conflicts),
                    "resolved_conflict_count": len(resolved_conflicts),
                },
            },
            "timestamp": timestamp,
        },
    }


def _apply_scenario(
    train: dict[str, object],
    scenario: Mapping[str, object],
    *,
    delay_minutes: int,
    priority_train_id: object,
) -> dict[str, object]:
    changed = deepcopy(train)
    train_id = str(train.get("train_id", ""))
    changed.update(
        {
            "fog_intensity": scenario["fog_intensity"],
            "visibility": scenario["visibility"],
            "speed": scenario["train_speed"],
            "delay_minutes": delay_minutes,
            "platform_available": scenario["platform_available"],
            "weather_condition": scenario["weather_condition"],
            "track_condition": scenario["track_condition"],
            "operational_priority": (
                "HIGH" if train_id == priority_train_id else "NORMAL"
            ),
        }
    )
    scheduled_arrival = changed.get("scheduled_arrival")
    if not isinstance(scheduled_arrival, str):
        raise ValueError("each train must include scheduled_arrival")
    try:
        scheduled = datetime.fromisoformat(scheduled_arrival.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("scheduled_arrival must be an ISO 8601 timestamp") from error
    if scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=timezone.utc)
    changed["estimated_arrival"] = (
        scheduled + timedelta(minutes=int(scenario["train_delay"]))
    ).isoformat(timespec="minutes")
    changed["risk_assessment"] = assess_train_risk(changed)
    changed["operational_status"] = changed["risk_assessment"]["status"]
    return changed


def _propagate_scenario_delay(
    trains: list[dict[str, object]],
    delayed_train_id: str,
    priority_train_id: str | None,
) -> list[dict[str, object]]:
    train_by_id = {str(train["train_id"]): train for train in trains}
    source_by_train = {delayed_train_id: delayed_train_id}
    propagated_by_train: dict[str, int] = {}
    processed_pairs: set[tuple[str, str]] = set()
    propagation = []

    for _ in range(len(trains)):
        conflicts = detect_train_conflicts(trains)
        changed = False
        for conflict in conflicts:
            if conflict["conflict_type"] != "DELAY_PROPAGATION":
                continue
            origin = str(conflict["delayed_train_id"])
            affected = str(conflict["affected_train_id"])
            pair = (origin, affected)
            if pair in processed_pairs:
                continue
            processed_pairs.add(pair)
            source = source_by_train.get(origin)
            if source is None or affected == priority_train_id:
                continue

            remaining = MAX_PROPAGATED_DELAY_PER_TRAIN_MINUTES - propagated_by_train.get(
                affected, 0
            )
            requested = math.ceil(float(conflict["propagated_delay_minutes"]))
            delay = min(max(0, requested), remaining)
            if delay <= 0:
                continue

            train = train_by_id[affected]
            try:
                estimated = datetime.fromisoformat(
                    str(train["estimated_arrival"]).replace("Z", "+00:00")
                )
            except ValueError as error:
                raise ValueError(
                    f"train {affected} has an invalid estimated_arrival"
                ) from error
            if estimated.tzinfo is None:
                estimated = estimated.replace(tzinfo=timezone.utc)
            train["estimated_arrival"] = (
                estimated + timedelta(minutes=delay)
            ).isoformat(timespec="minutes")
            train["delay_minutes"] = int(train.get("delay_minutes", 0)) + delay
            train["delay_origin"] = {
                "type": "SCENARIO_PROPAGATED",
                "train_id": source,
                "from_train_id": origin,
                "delay_minutes": delay,
            }
            assessment = assess_train_risk(train)
            train["risk_assessment"] = assessment
            train["operational_status"] = assessment["status"]
            source_by_train[affected] = source
            propagated_by_train[affected] = (
                propagated_by_train.get(affected, 0) + delay
            )
            propagation.append(
                {
                    "source_train_id": source,
                    "delayed_train_id": origin,
                    "affected_train_id": affected,
                    "delay_minutes": delay,
                    "resource_id": conflict.get("resource_id"),
                    "conflict_id": conflict["conflict_id"],
                    "estimated": True,
                }
            )
            changed = True
        if not changed:
            break
    return propagation


def _compare_trains(
    before_trains: list[dict[str, object]],
    after_trains: list[dict[str, object]],
) -> list[dict[str, object]]:
    before_by_id = {str(train["train_id"]): train for train in before_trains}
    results = []
    for after in after_trains:
        train_id = str(after["train_id"])
        before = before_by_id[train_id]
        risk_before = int(before["risk_assessment"]["risk_score"])
        risk_after = int(after["risk_assessment"]["risk_score"])
        delay_before = int(before.get("delay_minutes", 0))
        delay_after = int(after.get("delay_minutes", 0))
        reasons = []
        if risk_before != risk_after:
            reasons.append("risk")
        if delay_before != delay_after:
            reasons.append("delay")
        if before.get("speed") != after.get("speed"):
            reasons.append("speed")
        if before.get("platform_available") != after.get("platform_available"):
            reasons.append("platform")
        if after.get("operational_priority") == "HIGH":
            reasons.append("priority")
        if before.get("visibility") != after.get("visibility"):
            reasons.append("visibility")
        results.append(
            {
                "train_id": train_id,
                "train_name": str(after.get("train_name", train_id)),
                "risk_before": risk_before,
                "risk_after": risk_after,
                "risk_change": risk_after - risk_before,
                "delay_before_minutes": delay_before,
                "delay_after_minutes": delay_after,
                "delay_change_minutes": delay_after - delay_before,
                "operational_priority": after.get("operational_priority", "NORMAL"),
                "affected": bool(reasons),
                "affected_reasons": reasons,
            }
        )
    return results


def _affected_sections(
    trains: list[dict[str, object]],
    conflicts: list[dict[str, object]],
    affected_train_ids: set[str],
) -> list[str]:
    sections = {
        str(section)
        for conflict in conflicts
        for section in conflict.get("shared_segments", [])
    }
    for train in trains:
        if str(train["train_id"]) not in affected_train_ids:
            continue
        route = train.get("route_stops")
        if not isinstance(route, list):
            continue
        location = train.get("location")
        start = route.index(location) if isinstance(location, str) and location in route else 0
        sections.update(
            "--".join(sorted((str(left), str(right))))
            for left, right in zip(route[start:], route[start + 1 :])
        )
    return sorted(sections)
