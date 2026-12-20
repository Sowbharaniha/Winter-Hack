from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Mapping


DEFAULT_PLATFORM_COUNT_PER_STATION = 8
DEFAULT_PLATFORM_OCCUPANCY_MINUTES = 15


def summarize_network(
    trains: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]] | None = None,
    platform_count_per_station: int = DEFAULT_PLATFORM_COUNT_PER_STATION,
) -> dict[str, object]:
    conflicts = conflicts or []
    intelligence = build_network_analytics(
        trains, conflicts, platform_count_per_station
    )
    scores = []
    statuses = []
    delays = []
    visibility = []
    contributions: dict[str, float] = defaultdict(float)
    critical_trains = []

    for train in trains:
        if not isinstance(train, Mapping):
            raise TypeError("each train must be an object")
        assessment = train.get("risk_assessment")
        if not isinstance(assessment, Mapping):
            raise ValueError("each train must include a risk_assessment object")
        score = _number(assessment.get("risk_score"), "risk_score")
        status = str(train.get("operational_status", assessment.get("status", "UNKNOWN")))
        scores.append(score)
        statuses.append(status)
        delays.append(_number(train.get("delay_minutes", 0), "delay_minutes"))
        visibility.append(_number(train.get("visibility", 0), "visibility"))
        if score >= 50:
            critical_trains.append(
                {
                    "train_id": str(train.get("train_id", "UNKNOWN")),
                    "risk_score": score,
                    "status": status,
                }
            )
        breakdown = assessment.get("breakdown", [])
        if isinstance(breakdown, list):
            for factor in breakdown:
                if isinstance(factor, Mapping):
                    name = str(factor.get("factor", "unknown"))
                    contributions[name] += _number(
                        factor.get("contribution", 0), f"{name} contribution"
                    )

    count = len(trains)
    average_risk = round(sum(scores) / count) if count else 0
    max_risk = max(scores, default=0)
    penalty = min(
        20,
        sum(
            {"CRITICAL": 8, "HIGH": 5, "MEDIUM": 2, "LOW": 1}.get(
                str(conflict.get("severity")), 0
            )
            for conflict in conflicts
        ),
    )
    network_risk = min(100, max(0, round(average_risk * 0.7 + max_risk * 0.3 + penalty)))
    status_counts = {
        status: statuses.count(status)
        for status in ("SAFE", "TIGHT", "AT RISK", "CRITICAL")
    }
    return {
        "active_trains": count,
        "safe_trains": status_counts["SAFE"],
        "tight_trains": status_counts["TIGHT"],
        "at_risk_trains": status_counts["AT RISK"],
        "critical_trains": status_counts["CRITICAL"],
        "average_risk": average_risk,
        "network_risk_score": network_risk,
        "network_conflict_penalty": penalty,
        "average_delay_minutes": round(sum(delays) / count, 1) if count else 0,
        "current_visibility": min(visibility) if visibility else 0,
        "conflict_count": len(conflicts),
        "most_critical_trains": sorted(
            critical_trains,
            key=lambda train: (-float(train["risk_score"]), str(train["train_id"])),
        )[:5],
        "main_risk_contributors": [
            {"factor": factor, "total_contribution": round(value, 1)}
            for factor, value in sorted(
                contributions.items(), key=lambda item: (-item[1], item[0])
            )[:5]
        ],
        **intelligence,
    }


def build_network_analytics(
    trains: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]],
    platform_count_per_station: int = DEFAULT_PLATFORM_COUNT_PER_STATION,
) -> dict[str, object]:
    if (
        isinstance(platform_count_per_station, bool)
        or not isinstance(platform_count_per_station, int)
        or platform_count_per_station < 1
    ):
        raise ValueError("platform_count_per_station must be a positive integer")

    train_by_id = {
        str(train.get("train_id", "UNKNOWN")): train
        for train in trains
        if isinstance(train, Mapping)
    }
    conflict_counts: dict[str, int] = defaultdict(int)
    affected: dict[str, set[str]] = defaultdict(set)
    heatmap: dict[tuple[str, str], dict[str, object]] = {}
    delay_propagation = []

    for conflict in conflicts:
        if not isinstance(conflict, Mapping):
            continue
        category = str(conflict.get("category", conflict.get("conflict_type", "OTHER")))
        raw_train_ids = conflict.get("train_ids", [])
        train_ids = (
            [
                str(train_id)
                for train_id in raw_train_ids
                if isinstance(train_id, (str, int))
            ]
            if isinstance(raw_train_ids, list)
            else []
        )
        for train_id in set(train_ids):
            conflict_counts[train_id] += 1
            affected[train_id].add(str(conflict.get("conflict_id", category)))

        station = conflict.get("station")
        if not isinstance(station, str) or not station:
            stations = sorted(
                {
                    str(train_by_id[train_id].get("destination"))
                    for train_id in train_ids
                    if train_id in train_by_id
                    and train_by_id[train_id].get("destination")
                }
            )
            station = ", ".join(stations) if stations else "Network"
        key = (station, category)
        cell = heatmap.setdefault(
            key,
            {
                "station": station,
                "category": category,
                "count": 0,
                "train_ids": set(),
                "severity": "LOW",
            },
        )
        cell["count"] = int(cell["count"]) + 1
        cell["train_ids"].update(train_ids)
        if _severity_rank(conflict.get("severity")) > _severity_rank(cell["severity"]):
            cell["severity"] = str(conflict.get("severity"))

        if conflict.get("conflict_type") == "DELAY_PROPAGATION":
            delay_propagation.append(
                {
                    "conflict_id": conflict.get("conflict_id"),
                    "delayed_train_id": conflict.get("delayed_train_id"),
                    "affected_train_id": conflict.get("affected_train_id"),
                    "estimated_impact_minutes": conflict.get(
                        "propagated_delay_minutes", 0
                    ),
                    "resource_id": conflict.get("resource_id"),
                }
            )

    most_affected = [
        {
            "train_id": train_id,
            "conflict_count": len(affected[train_id]),
            "risk_score": _train_risk(train_by_id.get(train_id, {})),
        }
        for train_id in conflict_counts
    ]
    most_affected.sort(
        key=lambda item: (
            -int(item["conflict_count"]),
            -float(item["risk_score"]),
            str(item["train_id"]),
        )
    )

    status_names = ("SAFE", "TIGHT", "AT RISK", "CRITICAL")
    risk_distribution = {
        status: sum(
            str(train.get("operational_status", _train_status(train))) == status
            for train in trains
            if isinstance(train, Mapping)
        )
        for status in status_names
    }
    return {
        "risk_distribution": risk_distribution,
        "conflict_heatmap": [
            {**cell, "train_ids": sorted(cell["train_ids"])}
            for _, cell in sorted(heatmap.items())
        ],
        "most_affected_trains": most_affected[:8],
        "platform_utilization": _platform_utilization(
            trains, platform_count_per_station
        ),
        "delay_propagation": sorted(
            delay_propagation,
            key=lambda item: (
                str(item.get("delayed_train_id")),
                str(item.get("affected_train_id")),
            ),
        ),
    }


def _platform_utilization(
    trains: list[Mapping[str, object]], platform_count_per_station: int
) -> list[dict[str, object]]:
    station_windows: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
    station_arrivals: dict[str, int] = defaultdict(int)
    for train in trains:
        if not isinstance(train, Mapping):
            continue
        station = train.get("destination") or train.get("location")
        arrival_value = train.get("estimated_arrival") or train.get("scheduled_arrival")
        if not isinstance(station, str) or not station or not isinstance(arrival_value, str):
            continue
        try:
            arrival = datetime.fromisoformat(arrival_value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if arrival.tzinfo is None:
            arrival = arrival.replace(tzinfo=timezone.utc)
        arrival = arrival.astimezone(timezone.utc)
        station_windows[station].append((arrival, 1))
        station_windows[station].append(
            (arrival + timedelta(minutes=DEFAULT_PLATFORM_OCCUPANCY_MINUTES), -1)
        )
        station_arrivals[station] += 1

    rows = []
    for station, events in sorted(station_windows.items()):
        concurrent = 0
        peak = 0
        for _, change in sorted(events, key=lambda event: (event[0], event[1])):
            concurrent += change
            peak = max(peak, concurrent)
        rows.append(
            {
                "station": station,
                "scheduled_arrivals": station_arrivals[station],
                "peak_concurrent_arrivals": peak,
                "platform_capacity": platform_count_per_station,
                "utilization_percent": min(
                    100, round(peak / platform_count_per_station * 100)
                ),
            }
        )
    return rows


def _train_risk(train: Mapping[str, object]) -> int:
    assessment = train.get("risk_assessment")
    if not isinstance(assessment, Mapping):
        return 0
    score = assessment.get("risk_score", 0)
    return int(score) if isinstance(score, (int, float)) else 0


def _train_status(train: Mapping[str, object]) -> str:
    assessment = train.get("risk_assessment")
    if isinstance(assessment, Mapping):
        return str(assessment.get("status", "UNKNOWN"))
    return "UNKNOWN"


def _severity_rank(severity: object) -> int:
    return {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}.get(
        str(severity).upper(), 0
    )


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be numeric")
    return float(value)
