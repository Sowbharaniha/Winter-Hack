import json
import math
import os
from numbers import Real
from typing import Mapping


DEFAULT_RISK_WEIGHTS = {
    "visibility": 0.35,
    "fog_intensity": 0.10,
    "speed": 0.10,
    "delay": 0.10,
    "platform": 0.05,
    "schedule_buffer": 0.05,
    "track": 0.10,
    "weather": 0.15,
}
LEGACY_RISK_FACTORS = set(DEFAULT_RISK_WEIGHTS) - {"fog_intensity"}


def load_risk_weights(raw: str | None = None) -> dict[str, float]:
    configured = raw if raw is not None else os.getenv("FOG_MODE_RISK_WEIGHTS")
    if not configured:
        return dict(DEFAULT_RISK_WEIGHTS)

    try:
        values = json.loads(configured)
    except json.JSONDecodeError as error:
        raise ValueError("FOG_MODE_RISK_WEIGHTS must be valid JSON") from error
    if not isinstance(values, dict):
        raise ValueError("FOG_MODE_RISK_WEIGHTS must be a JSON object")
    if set(values) == LEGACY_RISK_FACTORS:
        values = {**values, "fog_intensity": 0}
    elif set(values) != set(DEFAULT_RISK_WEIGHTS):
        raise ValueError(
            "FOG_MODE_RISK_WEIGHTS must define exactly: "
            + ", ".join(DEFAULT_RISK_WEIGHTS)
        )

    weights = {}
    for factor, value in values.items():
        if isinstance(value, bool) or not isinstance(value, Real):
            raise ValueError(f"risk weight for {factor} must be a number")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"risk weight for {factor} must be finite and non-negative")
        weights[factor] = float(value)

    total = sum(weights.values())
    if total <= 0:
        raise ValueError("at least one risk weight must be greater than zero")
    return {factor: weight / total for factor, weight in weights.items()}


RISK_WEIGHTS = load_risk_weights()


def assess_fog(event: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(event, Mapping):
        raise TypeError("event must be a mapping")

    values = {}
    for field in ("visibility", "speed"):
        if field not in event:
            raise ValueError(f"event is missing required field: {field}")
        value = event[field]
        if isinstance(value, bool) or not isinstance(value, Real):
            raise TypeError(f"{field} must be a number")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{field} must be a finite, non-negative number")
        values[field] = value

    visibility = values["visibility"]
    speed = values["speed"]

    if visibility <= 100:
        fog_level = "SEVERE"
        risk_score = 85
    elif visibility <= 200:
        fog_level = "HIGH"
        risk_score = 70
    elif visibility <= 500:
        fog_level = "MEDIUM"
        risk_score = 40
    else:
        fog_level = "LOW"
        risk_score = 10

    if speed > 70:
        risk_score += 15
    risk_score = min(risk_score, 100)

    if risk_score >= 80:
        recommendation = "Critical: Reduce speed and issue immediate alert"
    elif risk_score >= 60:
        recommendation = "High risk: Reduce speed and monitor visibility"
    elif risk_score >= 30:
        recommendation = "Moderate risk: Monitor weather conditions"
    else:
        recommendation = "Low risk: Normal monitoring"

    return {
        "fog_level": fog_level,
        "risk_score": risk_score,
        "recommendation": recommendation,
    }


def assess_train_risk(event: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(event, Mapping):
        raise TypeError("event must be a mapping")

    visibility = _number(event, "visibility")
    fog_intensity = (
        _number(event, "fog_intensity")
        if "fog_intensity" in event
        else fog_intensity_from_visibility(visibility)
    )
    if fog_intensity > 100:
        raise ValueError("fog_intensity must be between 0 and 100")
    speed = _number(event, "speed")
    delay = _number(event, "delay_minutes")
    buffer = _number(event, "schedule_buffer_minutes")
    platform_available = event.get("platform_available")
    if not isinstance(platform_available, bool):
        raise TypeError("platform_available must be a boolean")

    track_condition = event.get("track_condition")
    track_scores = {"NORMAL": 5, "DAMP": 45, "RESTRICTED": 95}
    if track_condition not in track_scores:
        raise ValueError("track_condition must be NORMAL, DAMP, or RESTRICTED")

    weather_condition = event.get("weather_condition")
    weather_scores = {
        "CLEAR": 5,
        "MIST": 35,
        "FOGGY": 70,
        "HEAVY_FOG": 100,
        "RAIN": 55,
    }
    if weather_condition not in weather_scores:
        raise ValueError("unsupported weather_condition")

    effective_delay = max(0, delay - buffer)
    factor_scores = {
        "visibility": _visibility_score(visibility),
        "fog_intensity": _fog_intensity_score(fog_intensity),
        "speed": _speed_score(speed),
        "delay": _delay_score(effective_delay),
        "platform": 10 if platform_available else 100,
        "schedule_buffer": _buffer_score(buffer),
        "track": track_scores[track_condition],
        "weather": weather_scores[weather_condition],
    }
    contributions = {
        name: round(score * RISK_WEIGHTS[name], 1)
        for name, score in factor_scores.items()
    }
    risk_score = min(100, max(0, round(sum(contributions.values()))))
    if risk_score < 30:
        status = "SAFE"
        recommendation = "Maintain normal operations and routine monitoring."
    elif risk_score < 50:
        status = "TIGHT"
        recommendation = "Maintain the schedule buffer and monitor visibility."
    elif risk_score < 75:
        status = "AT RISK"
        recommendation = "Reduce speed and review the operating plan."
    else:
        status = "CRITICAL"
        recommendation = "Hold for operator review or reduce speed immediately."

    labels = {
        "visibility": f"{visibility:g} m visibility",
        "fog_intensity": f"{fog_intensity:g}% fog intensity",
        "speed": f"{speed:g} km/h",
        "delay": f"{effective_delay:g} min effective delay",
        "platform": "Available" if platform_available else "Unavailable",
        "schedule_buffer": f"{buffer:g} min buffer",
        "track": track_condition.replace("_", " ").title(),
        "weather": weather_condition.replace("_", " ").title(),
    }
    breakdown = [
        {
            "factor": name,
            "factor_score": factor_scores[name],
            "weight": RISK_WEIGHTS[name],
            "contribution": contributions[name],
            "input": labels[name],
        }
        for name in RISK_WEIGHTS
    ]

    return {
        "risk_score": risk_score,
        "status": status,
        "recommendation": recommendation,
        "breakdown": breakdown,
    }


def build_decision(event: Mapping[str, object]) -> dict[str, object] | None:
    current = assess_train_risk(event)
    if current["risk_score"] < 30:
        return None

    adjusted_event = dict(event)
    if not event["platform_available"]:
        action = "Reassign to an available platform"
        reason = "The assigned platform is unavailable."
        adjusted_event["platform_available"] = True
    elif event["visibility"] <= 200 or event["speed"] > 70:
        action = "Reduce operational speed to 45 km/h"
        reason = "Low visibility or current speed increases operational exposure."
        adjusted_event["speed"] = min(float(event["speed"]), 45)
    elif event["delay_minutes"] > 15:
        action = "Add 10 minutes of scheduling buffer"
        reason = "The current delay exceeds the preferred operating buffer."
        adjusted_event["schedule_buffer_minutes"] = (
            float(event["schedule_buffer_minutes"]) + 10
        )
    else:
        action = "Reduce operational speed by 10 km/h"
        reason = "A lower speed provides additional operating margin."
        adjusted_event["speed"] = max(0, float(event["speed"]) - 10)

    after = assess_train_risk(adjusted_event)
    return {
        "train_id": event["train_id"],
        "problem": reason,
        "recommended_action": action,
        "reason": current["recommendation"],
        "expected_benefit": (
            f"Estimated risk changes from {current['risk_score']} to "
            f"{after['risk_score']} if the recommendation is applied."
        ),
        "risk_before": current["risk_score"],
        "risk_after": after["risk_score"],
        "action_simulated_only": True,
    }


def _number(event: Mapping[str, object], field: str) -> float:
    if field not in event:
        raise ValueError(f"event is missing required field: {field}")
    value = event[field]
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{field} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be a finite, non-negative number")
    return float(value)


def _visibility_score(visibility: float) -> int:
    if visibility <= 100:
        return 100
    if visibility <= 200:
        return 85
    if visibility <= 500:
        return 55
    if visibility <= 1000:
        return 25
    return 5


def fog_intensity_from_visibility(visibility: float) -> int:
    return max(0, min(100, round((1000 - visibility) / 9)))


def _fog_intensity_score(fog_intensity: float) -> int:
    if fog_intensity <= 10:
        return 5
    if fog_intensity <= 30:
        return 20
    if fog_intensity <= 50:
        return 40
    if fog_intensity <= 70:
        return 65
    if fog_intensity <= 85:
        return 85
    return 100


def _speed_score(speed: float) -> int:
    if speed >= 90:
        return 100
    if speed >= 75:
        return 80
    if speed >= 55:
        return 55
    if speed >= 35:
        return 30
    return 10


def _delay_score(delay: float) -> int:
    if delay <= 2:
        return 5
    if delay <= 5:
        return 20
    if delay <= 15:
        return 50
    if delay <= 30:
        return 75
    return 100


def _buffer_score(buffer: float) -> int:
    if buffer <= 2:
        return 100
    if buffer <= 5:
        return 70
    if buffer <= 10:
        return 40
    return 15
