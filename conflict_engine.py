import hashlib
import math
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Mapping


DEFAULT_PLATFORM_OCCUPANCY_MINUTES = 15
DEFAULT_MINIMUM_BUFFER_MINUTES = 5
DEFAULT_MOVEMENT_SEPARATION_MINUTES = 10
DEFAULT_VISIBILITY_RESTRICTION_THRESHOLD_M = 300
DEFAULT_RESTRICTED_SPEED_LIMIT_KMH = 60


def detect_train_conflicts(
    trains: list[Mapping[str, object]],
    platform_occupancy_minutes: int = DEFAULT_PLATFORM_OCCUPANCY_MINUTES,
    minimum_buffer_minutes: int = DEFAULT_MINIMUM_BUFFER_MINUTES,
    movement_separation_minutes: int = DEFAULT_MOVEMENT_SEPARATION_MINUTES,
    *,
    platform_turnaround_minutes: int | None = None,
    visibility_restriction_threshold_m: int = DEFAULT_VISIBILITY_RESTRICTION_THRESHOLD_M,
    restricted_speed_limit_kmh: int = DEFAULT_RESTRICTED_SPEED_LIMIT_KMH,
) -> list[dict[str, object]]:
    if not isinstance(trains, list):
        raise TypeError("trains must be a list")
    if any(not isinstance(train, Mapping) for train in trains):
        raise TypeError("each train must be an object")

    occupancy_minutes = (
        platform_occupancy_minutes
        if platform_turnaround_minutes is None
        else platform_turnaround_minutes
    )
    for name, value in (
        ("platform_occupancy_minutes", occupancy_minutes),
        ("minimum_buffer_minutes", minimum_buffer_minutes),
        ("movement_separation_minutes", movement_separation_minutes),
        ("visibility_restriction_threshold_m", visibility_restriction_threshold_m),
        ("restricted_speed_limit_kmh", restricted_speed_limit_kmh),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")

    conflicts: list[dict[str, object]] = []
    train_by_id: dict[str, Mapping[str, object]] = {}
    for train in trains:
        train_id = _required_string(train, "train_id")
        if train_id in train_by_id:
            raise ValueError(f"duplicate train_id: {train_id}")
        train_by_id[train_id] = train
        buffer = _required_number(train, "schedule_buffer_minutes")
        scheduled = _arrival_time(train, "scheduled_arrival", "estimated_arrival")
        estimated = _arrival_time(train, "estimated_arrival")

        if buffer < minimum_buffer_minutes:
            conflicts.append(
                _conflict(
                    "INSUFFICIENT_BUFFER",
                    "SCHEDULING_BUFFER",
                    "HIGH" if buffer <= 2 else "MEDIUM",
                    [train_id],
                    scheduled,
                    estimated + timedelta(minutes=occupancy_minutes),
                    {
                        "buffer_deficit_minutes": round(
                            minimum_buffer_minutes - buffer, 1
                        ),
                        "affected_train_count": 1,
                    },
                    f"Train {train_id} has a {buffer:g}-minute schedule buffer; "
                    f"the configured minimum is {minimum_buffer_minutes} minutes.",
                    ["Increase scheduling buffer", "Prioritize the train"],
                    identity_resource="schedule-buffer",
                    buffer_minutes=buffer,
                    minimum_buffer_minutes=minimum_buffer_minutes,
                )
            )

        visibility = _optional_number(train, "visibility")
        speed = _optional_number(train, "speed")
        restricted_track = str(train.get("track_condition", "")).upper() == "RESTRICTED"
        visibility_restricted = (
            visibility is not None
            and speed is not None
            and visibility <= visibility_restriction_threshold_m
            and speed > restricted_speed_limit_kmh
        )
        track_restricted = (
            restricted_track
            and speed is not None
            and speed > restricted_speed_limit_kmh
        )
        if visibility_restricted or track_restricted:
            visibility_value = visibility if visibility is not None else -1
            speed_value = speed if speed is not None else 0
            severity = (
                "CRITICAL"
                if visibility_value >= 0 and visibility_value <= 100
                else "HIGH"
            )
            conflicts.append(
                _conflict(
                    "VISIBILITY_RESTRICTION",
                    "VISIBILITY_AND_OPERATING_RESTRICTION",
                    severity,
                    [train_id],
                    scheduled,
                    estimated + timedelta(minutes=occupancy_minutes),
                    {
                        "visibility_m": visibility,
                        "speed_kmh": speed,
                        "speed_limit_kmh": restricted_speed_limit_kmh,
                        "affected_train_count": 1,
                    },
                    f"Train {train_id} exceeds the configured operating-speed "
                    "threshold under reduced visibility or restricted-track conditions.",
                    ["Reduce speed", "Hold for operator review"],
                    identity_resource="visibility-speed-rule",
                    visibility_threshold_m=visibility_restriction_threshold_m,
                    track_condition=train.get("track_condition"),
                )
            )

    windows = {
        train_id: _arrival_window(train, occupancy_minutes)
        for train_id, train in train_by_id.items()
    }

    for (first_id, first), (second_id, second) in combinations(
        sorted(train_by_id.items()), 2
    ):
        first_window = windows[first_id]
        second_window = windows[second_id]
        overlap = _overlap_minutes(first_window, second_window)
        first_site = _site(first)
        second_site = _site(second)
        same_site = first_site == second_site
        same_platform = (
            same_site
            and first.get("platform_number") is not None
            and first.get("platform_number") == second.get("platform_number")
        )
        shared_segments = _shared_upcoming_segments(first, second)
        first_scheduled = _arrival_time(first, "scheduled_arrival", "estimated_arrival")
        second_scheduled = _arrival_time(second, "scheduled_arrival", "estimated_arrival")
        first_estimated = _arrival_time(first, "estimated_arrival")
        second_estimated = _arrival_time(second, "estimated_arrival")

        if same_platform and overlap > 0:
            platform_number = first["platform_number"]
            conflicts.append(
                _conflict(
                    "PLATFORM_CONFLICT",
                    "PLATFORM_RESOURCE",
                    "CRITICAL" if overlap >= 10 else "HIGH",
                    [first_id, second_id],
                    min(first_scheduled, second_scheduled),
                    max(
                        first_scheduled + timedelta(minutes=occupancy_minutes),
                        second_scheduled + timedelta(minutes=occupancy_minutes),
                    ),
                    {
                        "overlap_minutes": round(overlap, 1),
                        "affected_train_count": 2,
                    },
                    f"Trains {first_id} and {second_id} have overlapping "
                    f"arrival windows at {first_site} platform {platform_number}.",
                    ["Reassign a platform", "Increase scheduling buffer"],
                    identity_resource=f"{first_site}:platform:{platform_number}",
                    platform_number=platform_number,
                    station=first_site,
                    arrival_window_basis="estimated arrival plus configured occupancy",
                )
            )

        common_resources = _shared_resources(first, second, shared_segments)
        movement_resources = sorted(
            {
                *(f"track:{segment}" for segment in shared_segments),
                *(resource for resource in common_resources if resource.startswith("shared:")),
            }
        )
        eta_gap = abs(
            (first_estimated - second_estimated).total_seconds()
        ) / 60
        if eta_gap <= movement_separation_minutes:
            for resource in movement_resources:
                conflicts.append(
                    _conflict(
                        "POTENTIAL_MOVEMENT_CONFLICT",
                        "TRACK_RESOURCE",
                        "HIGH" if eta_gap <= 3 else "MEDIUM",
                        [first_id, second_id],
                        min(first_scheduled, second_scheduled),
                        max(first_scheduled, second_scheduled)
                        + timedelta(minutes=occupancy_minutes),
                        {
                            "estimated_arrival_gap_minutes": round(eta_gap, 1),
                            "affected_train_count": 2,
                        },
                        f"Trains {first_id} and {second_id} share an upcoming "
                        f"operational resource ({resource}) and their estimated arrivals are "
                        f"{eta_gap:.1f} minutes apart.",
                        ["Hold the lower-priority train", "Increase scheduling buffer"],
                        identity_resource=resource,
                        resource_id=resource,
                        shared_segments=shared_segments,
                        confidence="HEURISTIC",
                    )
                )

        earlier, later = (
            (first, second)
            if first_scheduled <= second_scheduled
            else (second, first)
        )
        earlier_id = first_id if earlier is first else second_id
        later_id = second_id if later is second else first_id
        earlier_scheduled = _arrival_time(
            earlier, "scheduled_arrival", "estimated_arrival"
        )
        later_scheduled = _arrival_time(later, "scheduled_arrival", "estimated_arrival")
        earlier_estimated = _arrival_time(earlier, "estimated_arrival")
        scheduled_was_clear = (
            earlier_scheduled + timedelta(minutes=occupancy_minutes)
            <= later_scheduled
        )
        delay_overlap = _overlap_minutes(
            (
                earlier_estimated,
                earlier_estimated + timedelta(minutes=occupancy_minutes),
            ),
            (
                later_scheduled,
                later_scheduled + timedelta(minutes=occupancy_minutes),
            ),
        )
        if (
            common_resources
            and scheduled_was_clear
            and earlier_estimated > earlier_scheduled
            and delay_overlap > 0
        ):
            resource = sorted(common_resources)[0]
            conflicts.append(
                _conflict(
                    "DELAY_PROPAGATION",
                    "SCHEDULE_PROPAGATION",
                    "HIGH" if delay_overlap >= 10 else "MEDIUM",
                    [earlier_id, later_id],
                    later_scheduled,
                    later_scheduled + timedelta(minutes=delay_overlap),
                    {
                        "propagated_delay_minutes": round(delay_overlap, 1),
                        "affected_train_count": 1,
                    },
                    f"Train {earlier_id}'s delayed arrival is forecast to overlap "
                    f"the scheduled window for train {later_id} on {resource}.",
                    ["Hold or resequence the affected train", "Increase scheduling buffer"],
                    identity_resource=f"delay:{resource}",
                    resource_id=resource,
                    delayed_train_id=earlier_id,
                    affected_train_id=later_id,
                    propagated_delay_minutes=round(delay_overlap, 1),
                )
            )

    return sorted(
        conflicts,
        key=lambda item: (
            {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}.get(
                str(item["severity"]), 4
            ),
            str(item["conflict_type"]),
            tuple(item["train_ids"]),
            str(item["conflict_id"]),
        ),
    )


def _arrival_window(
    train: Mapping[str, object], occupancy_minutes: int
) -> tuple[datetime, datetime]:
    eta = _arrival_time(train, "estimated_arrival")
    return eta, eta + timedelta(minutes=occupancy_minutes)


def _arrival_time(
    train: Mapping[str, object],
    field: str,
    fallback_field: str | None = None,
) -> datetime:
    value = train.get(field)
    if value is None and fallback_field is not None:
        value = train.get(fallback_field)
    return _parse_timestamp(value, field)


def _parse_timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be an ISO 8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _overlap_minutes(
    first: tuple[datetime, datetime], second: tuple[datetime, datetime]
) -> float:
    overlap_start = max(first[0], second[0])
    overlap_end = min(first[1], second[1])
    return max(0, (overlap_end - overlap_start).total_seconds() / 60)


def _shared_upcoming_segments(
    first: Mapping[str, object], second: Mapping[str, object]
) -> list[str]:
    return sorted(_upcoming_segments(first) & _upcoming_segments(second))


def _upcoming_segments(train: Mapping[str, object]) -> set[str]:
    route = train.get("route_stops")
    location = train.get("location")
    if (
        not isinstance(route, list)
        or len(route) < 2
        or not isinstance(location, str)
        or location not in route
    ):
        return set()
    current_index = route.index(location)
    return {
        "--".join(sorted((str(left), str(right))))
        for left, right in zip(route[current_index:], route[current_index + 1 :])
    }


def _shared_resources(
    first: Mapping[str, object],
    second: Mapping[str, object],
    shared_segments: list[str],
) -> set[str]:
    resources = {f"track:{segment}" for segment in shared_segments}
    if (
        _site(first) == _site(second)
        and first.get("platform_number") is not None
        and first.get("platform_number") == second.get("platform_number")
    ):
        resources.add(f"{_site(first)}:platform:{first['platform_number']}")
    first_resources = first.get("operational_resources", [])
    second_resources = second.get("operational_resources", [])
    if isinstance(first_resources, list) and isinstance(second_resources, list):
        first_names = {
            resource
            for resource in first_resources
            if isinstance(resource, str) and resource
        }
        second_names = {
            resource
            for resource in second_resources
            if isinstance(resource, str) and resource
        }
        resources.update(
            f"shared:{resource}"
            for resource in first_names & second_names
        )
    return resources


def _site(train: Mapping[str, object]) -> str:
    value = train.get("destination") or train.get("location") or "UNSPECIFIED"
    return str(value)


def _required_string(train: Mapping[str, object], field: str) -> str:
    value = train.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _required_number(train: Mapping[str, object], field: str) -> float:
    value = train.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return float(value)


def _optional_number(train: Mapping[str, object], field: str) -> float | None:
    value = train.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return float(value)


def _conflict(
    conflict_type: str,
    category: str,
    severity: str,
    train_ids: list[str],
    window_start: datetime,
    window_end: datetime,
    estimated_impact: dict[str, object],
    explanation: str,
    suggested_resolutions: list[str],
    *,
    identity_resource: str,
    **details: object,
) -> dict[str, object]:
    normalized_ids = sorted(train_ids)
    identity = "|".join((conflict_type, ",".join(normalized_ids), identity_resource))
    conflict_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    scheduled_window = {
        "start": window_start.isoformat(timespec="minutes"),
        "end": window_end.isoformat(timespec="minutes"),
    }
    return {
        "conflict_id": f"conflict-{conflict_id}",
        "conflict_type": conflict_type,
        "category": category,
        "severity": severity,
        "train_ids": normalized_ids,
        "scheduled_time_window": scheduled_window,
        "estimated_impact": estimated_impact,
        "explanation": explanation,
        "suggested_resolution": "; ".join(suggested_resolutions),
        "recommended_actions": suggested_resolutions,
        "description": explanation,
        **details,
    }
