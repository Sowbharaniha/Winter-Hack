import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Mapping

from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk


CONFLICT_PENALTIES = {"CRITICAL": 15, "HIGH": 10, "MEDIUM": 5, "LOW": 2}
PLATFORM_OCCUPANCY_MINUTES = 15
DEFAULT_PLATFORM_COUNT = 8
MAX_RECOMMENDATION_BUFFER_MINUTES = 30


def generate_recommendations(
    trains: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]] | None = None,
    *,
    platform_count: int = DEFAULT_PLATFORM_COUNT,
    restricted_speed_limit_kmh: int = 60,
    speed_reduction_kmh: int = 15,
    hold_minutes: int = 10,
    buffer_increase_minutes: int = 10,
    maximum_buffer_minutes: int = MAX_RECOMMENDATION_BUFFER_MINUTES,
) -> list[dict[str, object]]:
    if not isinstance(trains, list) or any(
        not isinstance(train, Mapping) for train in trains
    ):
        raise TypeError("trains must be a list of objects")
    if conflicts is not None and (
        not isinstance(conflicts, list)
        or any(not isinstance(conflict, Mapping) for conflict in conflicts)
    ):
        raise TypeError("conflicts must be a list of objects")
    for name, value in (
        ("platform_count", platform_count),
        ("restricted_speed_limit_kmh", restricted_speed_limit_kmh),
        ("speed_reduction_kmh", speed_reduction_kmh),
        ("hold_minutes", hold_minutes),
        ("buffer_increase_minutes", buffer_increase_minutes),
        ("maximum_buffer_minutes", maximum_buffer_minutes),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")

    baseline_conflicts = detect_train_conflicts(
        trains, restricted_speed_limit_kmh=restricted_speed_limit_kmh
    )
    if conflicts is not None and _conflict_ids(conflicts) != _conflict_ids(
        baseline_conflicts
    ):
        raise ValueError("conflicts do not match the supplied train data")
    if conflicts is not None and _conflict_ids(conflicts) != _conflict_ids(
        baseline_conflicts
    ):
        raise ValueError("conflicts do not match the supplied train data")

    recommendations = []
    for train_index, train in enumerate(trains):
        train_id = str(train.get("train_id", ""))
        if not train_id:
            raise ValueError("train event is missing required field: train_id")
        base_assessment = assess_train_risk(train)
        related = [
            conflict
            for conflict in baseline_conflicts
            if train_id in conflict["train_ids"]
        ]
        risk_before = _risk_with_conflicts(base_assessment, related)
        if risk_before < 30 and not related:
            continue

        candidates = _build_candidates(
            trains,
            train_index,
            related,
            risk_before,
            platform_count=platform_count,
            restricted_speed_limit_kmh=restricted_speed_limit_kmh,
            speed_reduction_kmh=speed_reduction_kmh,
            hold_minutes=hold_minutes,
            buffer_increase_minutes=buffer_increase_minutes,
            maximum_buffer_minutes=maximum_buffer_minutes,
        )
        beneficial = [
            candidate
            for candidate in candidates
            if candidate["feasible"] and candidate["risk_after"] < risk_before
        ]
        selected = max(
            beneficial,
            key=lambda candidate: (
                int(candidate["conflicts_resolved"]) * 20
                + int(candidate["risk_reduction"])
                - float(candidate["expected_delay_impact_minutes"]) * 0.5,
                -int(candidate["priority"]),
            ),
            default=None,
        )
        if selected is None:
            selected = {
                "recommended_action": "Request operator review before intervention",
                "reason": (
                    "No candidate intervention both reduces the train's estimated "
                    "risk and avoids introducing new detected conflicts."
                ),
                "risk_before": risk_before,
                "risk_after": risk_before,
                "risk_reduction": 0,
                "expected_delay_impact_minutes": 0,
                "conflicts_resolved": 0,
                "new_conflicts": [],
                "feasible": False,
                "simulation_complete": False,
                "operational_trade_offs": [
                    "No operational change is recommended by this rule-based estimate."
                ],
                "priority": 99,
            }

        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        candidate_summaries = [
            {key: value for key, value in candidate.items() if key != "priority"}
            for candidate in sorted(candidates, key=lambda item: int(item["priority"]))
        ]
        reason = str(selected["reason"])
        recommendation = {
            "recommendation_id": _recommendation_id(
                train_id,
                str(selected["recommended_action"]),
                risk_before,
                related,
            ),
            "train_id": train_id,
            "reason": reason,
            "problem": reason,
            "explanation": reason,
            "detected_risk": {
                "risk_score": risk_before,
                "base_risk_score": base_assessment["risk_score"],
                "status": base_assessment["status"],
                "conflicts": [conflict["conflict_type"] for conflict in related],
            },
            "recommended_action": selected["recommended_action"],
            "expected_impact": _impact_text(selected),
            "expected_benefit": _impact_text(selected),
            "expected_delay_impact_minutes": selected[
                "expected_delay_impact_minutes"
            ],
            "conflicts_resolved": selected["conflicts_resolved"],
            "new_conflicts": selected["new_conflicts"],
            "action_feasible": bool(selected["feasible"]),
            "risk_reduction": selected["risk_reduction"],
            "simulation_complete": bool(selected["simulation_complete"]),
            "operational_trade_offs": selected["operational_trade_offs"],
            "risk_before": risk_before,
            "risk_after": selected["risk_after"],
            "candidate_interventions": candidate_summaries,
            "timestamp": timestamp,
            "action_simulated_only": True,
            "advisory_only": True,
        }
        recommendations.append(recommendation)

    return sorted(
        recommendations,
        key=lambda item: (-int(item["risk_before"]), str(item["train_id"])),
    )


def _build_candidates(
    trains: list[Mapping[str, object]],
    train_index: int,
    conflicts: list[Mapping[str, object]],
    risk_before: int,
    *,
    platform_count: int,
    restricted_speed_limit_kmh: int,
    speed_reduction_kmh: int,
    hold_minutes: int,
    buffer_increase_minutes: int,
    maximum_buffer_minutes: int,
) -> list[dict[str, object]]:
    train = trains[train_index]
    candidates: list[dict[str, object]] = []
    speed = _number(train, "speed")
    has_visibility_restriction = any(
        conflict["conflict_type"] == "VISIBILITY_RESTRICTION"
        for conflict in conflicts
    )

    if speed > 45:
        target_speed = (
            min(speed - speed_reduction_kmh, restricted_speed_limit_kmh)
            if has_visibility_restriction
            else max(0, speed - speed_reduction_kmh)
        )
        speed_delay = _estimated_speed_delay(train, speed, target_speed)
        if speed_delay is None:
            candidates.append(
                _infeasible_candidate(
                    "Reduce operational speed",
                    "A speed-change delay cannot be estimated without valid observation and arrival timestamps.",
                    risk_before=risk_before,
                    priority=1,
                )
            )
        else:
            changed = dict(train)
            changed["speed"] = target_speed
            _shift_estimated_arrival(changed, speed_delay)
            changed["delay_minutes"] = _number(train, "delay_minutes") + speed_delay
            candidate = _evaluate_candidate(
                trains,
                train_index,
                changed,
                conflicts,
                risk_before,
                (
                    f"Reduce operational speed to {int(target_speed)} km/h"
                    if has_visibility_restriction
                    else f"Reduce operational speed by {speed_reduction_kmh} km/h"
                ),
                "Risk and arrival-window effects are recalculated after changing speed. "
                "The delay estimate assumes current speed remains representative over "
                "the remaining time to arrival.",
                speed_delay,
                ["Estimated travel time may increase; the estimated arrival is shifted."],
                priority=1,
                restricted_speed_limit_kmh=restricted_speed_limit_kmh,
            )
            candidate["estimated_speed_after_kmh"] = target_speed
            candidates.append(candidate)

    if any(
        conflict["conflict_type"]
        in {"PLATFORM_CONFLICT", "POTENTIAL_MOVEMENT_CONFLICT", "DELAY_PROPAGATION"}
        for conflict in conflicts
    ):
        changed = dict(train)
        changed["delay_minutes"] = _number(train, "delay_minutes") + hold_minutes
        _shift_estimated_arrival(changed, hold_minutes)
        candidates.append(
            _evaluate_candidate(
                trains,
                train_index,
                changed,
                conflicts,
                risk_before,
                f"Hold train for {hold_minutes} minutes and review sequence",
                "The estimated arrival is shifted by the hold duration and all affected "
                "network conflicts are recalculated.",
                hold_minutes,
                ["Adds estimated delay; a dispatcher must verify the revised sequence."],
                priority=2,
                restricted_speed_limit_kmh=restricted_speed_limit_kmh,
            )
        )

    platform_conflicts = [
        conflict
        for conflict in conflicts
        if conflict["conflict_type"] == "PLATFORM_CONFLICT"
    ]
    if platform_conflicts or train.get("platform_available") is False:
        alternate = _find_available_platform(train, trains, platform_count)
        if alternate is None:
            candidates.append(
                _infeasible_candidate(
                    "Reassign to a non-conflicting platform",
                    "No alternate platform is available for the complete estimated arrival window.",
                    risk_before=risk_before,
                    priority=3,
                )
            )
        else:
            changed = dict(train)
            changed["platform_number"] = alternate
            changed["platform_available"] = True
            candidate = _evaluate_candidate(
                trains,
                train_index,
                changed,
                conflicts,
                risk_before,
                "Reassign to a non-conflicting platform",
                f"Platform {alternate} is clear in the estimated arrival window; "
                "the complete conflict set is recalculated.",
                0,
                ["Platform suitability and station operating constraints require operator confirmation."],
                priority=3,
                restricted_speed_limit_kmh=restricted_speed_limit_kmh,
            )
            candidate["suggested_platform"] = alternate
            candidates.append(candidate)

    buffer = _number(train, "schedule_buffer_minutes")
    if buffer < maximum_buffer_minutes:
        changed = dict(train)
        changed["schedule_buffer_minutes"] = min(
            maximum_buffer_minutes, buffer + buffer_increase_minutes
        )
        candidates.append(
            _evaluate_candidate(
                trains,
                train_index,
                changed,
                conflicts,
                risk_before,
                f"Increase scheduling buffer by {buffer_increase_minutes} minutes",
                "Risk and buffer-conflict effects are recalculated with the proposed buffer.",
                0,
                ["May require a timetable adjustment and can reduce schedule capacity."],
                priority=4,
                restricted_speed_limit_kmh=restricted_speed_limit_kmh,
            )
        )

    if _number(train, "delay_minutes") > 0 or any(
        conflict["conflict_type"] == "DELAY_PROPAGATION"
        for conflict in conflicts
    ):
        candidates.append(
            _infeasible_candidate(
                "Prioritize train and review arrival sequence",
                "Priority changes require a network-level timetable and precedence model; "
                "the available input does not establish that change or its effects.",
                risk_before=risk_before,
                priority=5,
            )
        )

    if not candidates:
        candidates.append(
            _infeasible_candidate(
                "Continue monitoring",
                "No intervention trigger is present under the configured rules.",
                risk_before=risk_before,
                priority=6,
            )
        )
    return candidates


def _evaluate_candidate(
    trains: list[Mapping[str, object]],
    train_index: int,
    changed_train: Mapping[str, object],
    baseline_conflicts: list[Mapping[str, object]],
    risk_before: int,
    action: str,
    reason: str,
    delay_impact: float,
    trade_offs: list[str],
    *,
    priority: int,
    restricted_speed_limit_kmh: int,
) -> dict[str, object]:
    projected = [dict(train) for train in trains]
    projected[train_index] = dict(changed_train)
    resulting_conflicts = detect_train_conflicts(
        projected, restricted_speed_limit_kmh=restricted_speed_limit_kmh
    )
    baseline_by_id = {str(conflict["conflict_id"]): conflict for conflict in baseline_conflicts}
    resulting_by_id = {str(conflict["conflict_id"]): conflict for conflict in resulting_conflicts}
    new_conflicts = [
        _conflict_summary(conflict)
        for conflict_id, conflict in resulting_by_id.items()
        if conflict_id not in baseline_by_id
    ]
    train_id = str(changed_train["train_id"])
    resulting_related = [
        conflict
        for conflict in resulting_conflicts
        if train_id in conflict["train_ids"]
    ]
    before_related = [
        conflict
        for conflict in baseline_conflicts
        if train_id in conflict["train_ids"]
    ]
    resolved_ids = {
        str(conflict["conflict_id"]) for conflict in before_related
    } - {
        str(conflict["conflict_id"]) for conflict in resulting_related
    }
    after_assessment = assess_train_risk(changed_train)
    risk_after = _risk_with_conflicts(after_assessment, resulting_related)
    no_new_conflicts = not new_conflicts
    risk_reduction = risk_before - risk_after
    return {
        "recommended_action": action,
        "reason": reason,
        "risk_before": risk_before,
        "risk_after": risk_after,
        "risk_reduction": risk_reduction,
        "expected_delay_impact_minutes": round(delay_impact, 1),
        "conflicts_resolved": len(resolved_ids),
        "new_conflicts": new_conflicts,
        "feasible": no_new_conflicts,
        "simulation_complete": True,
        "operational_trade_offs": trade_offs,
        "priority": priority,
    }


def _infeasible_candidate(
    action: str, reason: str, *, risk_before: int, priority: int
) -> dict[str, object]:
    return {
        "recommended_action": action,
        "reason": reason,
        "risk_before": risk_before,
        "risk_after": risk_before,
        "risk_reduction": 0,
        "expected_delay_impact_minutes": 0,
        "conflicts_resolved": 0,
        "new_conflicts": [],
        "feasible": False,
        "simulation_complete": False,
        "operational_trade_offs": [reason],
        "priority": priority,
    }


def _estimated_speed_delay(
    train: Mapping[str, object], speed_before: float, speed_after: float
) -> float | None:
    if speed_before <= 0 or speed_after <= 0:
        return None
    observed_at = _parse_timestamp(train.get("timestamp"))
    estimated_arrival = _parse_timestamp(train.get("estimated_arrival"))
    if observed_at is None or estimated_arrival is None:
        return None
    remaining_minutes = max(
        0, (estimated_arrival - observed_at).total_seconds() / 60
    )
    return max(0, remaining_minutes * (speed_before / speed_after - 1))


def _shift_estimated_arrival(
    train: dict[str, object], delay_minutes: float
) -> None:
    estimated_arrival = _parse_timestamp(train.get("estimated_arrival"))
    if estimated_arrival is None:
        raise ValueError("estimated_arrival must be an ISO 8601 timestamp")
    train["estimated_arrival"] = (
        estimated_arrival + timedelta(minutes=delay_minutes)
    ).isoformat(timespec="seconds")


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _find_available_platform(
    train: Mapping[str, object],
    trains: list[Mapping[str, object]],
    platform_count: int,
) -> int | None:
    current = train.get("platform_number")
    if not isinstance(current, int) or isinstance(current, bool):
        current = 0
    station = train.get("destination") or train.get("location")
    target_window = _arrival_window(train)
    occupied: set[int] = set()
    for other in trains:
        if other.get("train_id") == train.get("train_id"):
            continue
        if station and (other.get("destination") or other.get("location")) != station:
            continue
        platform = other.get("platform_number")
        if not isinstance(platform, int) or isinstance(platform, bool):
            continue
        other_window = _arrival_window(other)
        if target_window is None or other_window is None:
            occupied.add(platform)
        elif _windows_overlap(target_window, other_window):
            occupied.add(platform)
    for platform in range(1, platform_count + 1):
        if platform != current and platform not in occupied:
            return platform
    return None


def _arrival_window(
    train: Mapping[str, object],
) -> tuple[datetime, datetime] | None:
    arrival = _parse_timestamp(train.get("estimated_arrival"))
    if arrival is None:
        arrival = _parse_timestamp(train.get("scheduled_arrival"))
    if arrival is None:
        return None
    return arrival, arrival + timedelta(minutes=PLATFORM_OCCUPANCY_MINUTES)


def _windows_overlap(
    first: tuple[datetime, datetime], second: tuple[datetime, datetime]
) -> bool:
    return max(first[0], second[0]) < min(first[1], second[1])


def _risk_with_conflicts(
    assessment: Mapping[str, object], conflicts: list[Mapping[str, object]]
) -> int:
    penalty = sum(_conflict_penalty(conflict) for conflict in conflicts)
    return min(100, int(assessment["risk_score"]) + penalty)


def _conflict_penalty(conflict: Mapping[str, object]) -> int:
    return CONFLICT_PENALTIES.get(str(conflict.get("severity", "")).upper(), 0)


def _conflict_ids(conflicts: list[Mapping[str, object]]) -> set[str]:
    return {
        str(conflict["conflict_id"])
        for conflict in conflicts
        if isinstance(conflict.get("conflict_id"), str)
    }


def _conflict_summary(conflict: Mapping[str, object]) -> dict[str, object]:
    return {
        "conflict_id": conflict["conflict_id"],
        "conflict_type": conflict["conflict_type"],
        "severity": conflict["severity"],
        "train_ids": conflict["train_ids"],
    }


def _number(train: Mapping[str, object], field: str) -> float:
    value = train.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return float(value)


def _recommendation_id(
    train_id: str,
    action: str,
    risk_before: int,
    conflicts: list[Mapping[str, object]],
) -> str:
    conflict_ids = sorted(str(conflict.get("conflict_id", "")) for conflict in conflicts)
    material = f"{train_id}|{action}|{risk_before}|{','.join(conflict_ids)}"
    return f"{train_id}-{hashlib.sha256(material.encode()).hexdigest()[:16]}"


def _impact_text(candidate: Mapping[str, object]) -> str:
    if not candidate.get("simulation_complete", False):
        return (
            "No intervention passed the risk-reduction and no-new-conflict checks. "
            f"Estimated risk remains {candidate['risk_before']}; request operator "
            "review. No action has been simulated or executed."
        )
    new_count = len(candidate["new_conflicts"])
    return (
        f"Estimated risk changes from {candidate['risk_before']} to "
        f"{candidate['risk_after']}; {candidate['conflicts_resolved']} detected "
        f"conflict(s) would be resolved and {new_count} new conflict(s) would be "
        "introduced in the simulated snapshot. This is advisory only; no action "
        "has been executed."
    )
