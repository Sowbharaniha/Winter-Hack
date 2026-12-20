from collections.abc import Mapping

from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk
from network_engine import summarize_network


PROJECTION_SCENARIOS = (
    {
        "condition": "CURRENT",
        "label": "Current conditions",
        "visibility_m": None,
        "fog_intensity": None,
        "weather_condition": None,
    },
    {
        "condition": "MODERATE_FOG",
        "label": "Moderate fog",
        "visibility_m": 350,
        "fog_intensity": 60,
        "weather_condition": "MIST",
    },
    {
        "condition": "DENSE_FOG",
        "label": "Dense fog",
        "visibility_m": 150,
        "fog_intensity": 85,
        "weather_condition": "FOGGY",
    },
    {
        "condition": "EXTREME_FOG",
        "label": "Extreme fog",
        "visibility_m": 70,
        "fog_intensity": 100,
        "weather_condition": "HEAVY_FOG",
    },
)


def project_network_risk(
    trains: list[Mapping[str, object]],
) -> dict[str, object]:
    if not isinstance(trains, list) or any(
        not isinstance(train, Mapping) for train in trains
    ):
        raise TypeError("trains must be a list of objects")

    scenario_results = []
    train_results: dict[str, dict[str, object]] = {}
    for scenario in PROJECTION_SCENARIOS:
        projected = []
        for train in trains:
            changed = dict(train)
            if scenario["condition"] != "CURRENT":
                changed.update(
                    {
                        "visibility": scenario["visibility_m"],
                        "fog_intensity": scenario["fog_intensity"],
                        "weather_condition": scenario["weather_condition"],
                    }
                )
            assessment = assess_train_risk(changed)
            changed["risk_assessment"] = assessment
            changed["operational_status"] = assessment["status"]
            projected.append(changed)

            train_id = str(train.get("train_id", "UNKNOWN"))
            item = train_results.setdefault(
                train_id,
                {
                    "train_id": train_id,
                    "train_name": str(train.get("train_name", train_id)),
                    "projections": [],
                },
            )
            item["projections"].append(
                {
                    "condition": scenario["condition"],
                    "label": scenario["label"],
                    "visibility_m": changed["visibility"],
                    "risk_score": assessment["risk_score"],
                    "status": assessment["status"],
                }
            )

        conflicts = detect_train_conflicts(projected)
        summary = summarize_network(projected, conflicts)
        scenario_results.append(
            {
                "condition": scenario["condition"],
                "label": scenario["label"],
                "visibility_m": (
                    min(int(train["visibility"]) for train in projected)
                    if scenario["condition"] == "CURRENT" and projected
                    else scenario["visibility_m"]
                ),
                "network_risk_score": summary["network_risk_score"],
                "average_risk": summary["average_risk"],
                "conflict_count": summary["conflict_count"],
                "risk_distribution": summary["risk_distribution"],
            }
        )

    rows = []
    scenario_order = {item["condition"]: index for index, item in enumerate(PROJECTION_SCENARIOS)}
    for train in train_results.values():
        projections = sorted(
            train["projections"],
            key=lambda item: scenario_order[str(item["condition"])],
        )
        current_risk = int(projections[0]["risk_score"])
        for projection in projections:
            projection["risk_change"] = int(projection["risk_score"]) - current_risk
        rows.append(
            {
                **train,
                "current_risk": current_risk,
                "projections": projections,
            }
        )

    rows.sort(key=lambda item: str(item["train_id"]))
    return {
        "method": "DETERMINISTIC_RULE_BASED",
        "machine_learning": False,
        "disclaimer": (
            "Rule-based projections reuse the weighted risk engine with fixed "
            "visibility and weather assumptions. They are not machine-learning "
            "predictions or real-world safety forecasts."
        ),
        "scenarios": scenario_results,
        "trains": rows,
    }
