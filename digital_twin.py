import copy
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Mapping
from uuid import uuid4

from alert_engine import build_alert_candidates
from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk, fog_intensity_from_visibility
from network_engine import summarize_network
from recommendation_engine import generate_recommendations
from risk_projection_engine import project_network_risk
from simulator import TRAINS


ENVIRONMENTS = {
    "NORMAL": {
        "visibility_m": 1200,
        "weather_condition": "CLEAR",
        "track_condition": "NORMAL",
        "fog_intensity": 0,
        "speed_limit_kmh": 100,
    },
    "MODERATE_FOG": {
        "visibility_m": 350,
        "weather_condition": "MIST",
        "track_condition": "DAMP",
        "fog_intensity": 45,
        "speed_limit_kmh": 60,
    },
    "DENSE_FOG": {
        "visibility_m": 150,
        "weather_condition": "FOGGY",
        "track_condition": "DAMP",
        "fog_intensity": 75,
        "speed_limit_kmh": 45,
    },
    "EXTREME_FOG": {
        "visibility_m": 70,
        "weather_condition": "HEAVY_FOG",
        "track_condition": "RESTRICTED",
        "fog_intensity": 95,
        "speed_limit_kmh": 30,
    },
}

STATION_COORDINATES = {
    "Chennai": [890, 100],
    "Katpadi": [730, 210],
    "Salem": [560, 355],
    "Erode": [435, 460],
    "Coimbatore": [300, 555],
    "Mettupalayam": [350, 665],
    "Jolarpettai": [650, 290],
    "Bengaluru": [520, 405],
    "Tiruppur": [365, 520],
    "Villupuram": [755, 310],
    "Madurai": [600, 650],
    "Tiruchirappalli": [645, 520],
    "Mangaluru": [135, 480],
}
SECTION_DURATIONS = {
    "Chennai--Katpadi": 6,
    "Erode--Salem": 5,
    "Coimbatore--Erode": 5,
    "Mettupalayam--Erode": 6,
    "Jolarpettai--Katpadi": 5,
    "Bengaluru--Jolarpettai": 8,
    "Coimbatore--Tiruppur": 4,
    "Salem--Tiruppur": 5,
    "Chennai--Villupuram": 7,
    "Salem--Villupuram": 8,
    "Madurai--Tiruchirappalli": 6,
    "Tiruchirappalli--Villupuram": 7,
    "Chennai--Salem": 10,
    "Erode--Mangaluru": 9,
    "Mangaluru--Salem": 10,
}
PLATFORMS_PER_STATION = 6
HISTORY_LIMIT = 1000


class DigitalTwinSimulation:
    def __init__(
        self,
        data_dir: Path | None = None,
        *,
        clock=None,
    ):
        configured_dir = os.getenv("FOG_MODE_DATA_DIR")
        self.data_dir = data_dir or (
            Path(configured_dir)
            if configured_dir
            else Path(__file__).resolve().parents[1] / "data"
        )
        self.state_path = self.data_dir / "digital_twin.json"
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._propagated_pairs: set[str] = set()
        self._history: list[dict[str, object]] = []
        self._state = self._load_state() or self._new_state()
        self._state.setdefault("alerts", [])
        self._state.setdefault("active_alert_ids", [])
        self._recalculate()
        self._persist()

    def start(self) -> dict[str, object]:
        with self._lock:
            if not self._state["running"]:
                self._state["running"] = True
                self._emit("SIMULATION_STARTED", "Digital twin simulation started.")
                self._persist()
            return self.snapshot()

    def pause(self) -> dict[str, object]:
        with self._lock:
            if self._state["running"]:
                self._state["running"] = False
                self._emit("SIMULATION_PAUSED", "Digital twin simulation paused.")
                self._persist()
            return self.snapshot()

    def resume(self) -> dict[str, object]:
        return self.start()

    def set_speed(self, speed: float) -> dict[str, object]:
        if (
            isinstance(speed, bool)
            or not isinstance(speed, (int, float))
            or speed not in (0.5, 1, 2, 5)
        ):
            raise ValueError("speed must be one of 0.5, 1, 2, or 5")
        with self._lock:
            self._state["simulation_speed"] = float(speed)
            self._emit(
                "SIMULATION_SPEED_CHANGED",
                f"Simulation tick rate set to {speed}x.",
                speed=float(speed),
            )
            self._persist()
            return self.snapshot()

    def reset(self) -> dict[str, object]:
        with self._lock:
            prior = self._state
            if prior.get("tick", 0) or prior.get("events"):
                self._history.append(
                    {
                        "simulation_id": prior["simulation_id"],
                        "ended_at": prior["simulation_time"],
                        "ticks": prior["tick"],
                        "event_count": len(prior["events"]),
                        "final_metrics": prior["metrics"],
                    }
                )
                self._history = self._history[-HISTORY_LIMIT:]
            self._propagated_pairs.clear()
            self._state = self._new_state()
            self._recalculate()
            self._emit("SIMULATION_RESET", "Simulation reset to the normal baseline.")
            self._persist()
            return self.snapshot()

    def advance(self, ticks: int = 1) -> dict[str, object]:
        if isinstance(ticks, bool) or not isinstance(ticks, int) or not 1 <= ticks <= 120:
            raise ValueError("ticks must be an integer between 1 and 120")
        with self._lock:
            if not self._state["running"]:
                raise ValueError("simulation must be started or resumed before advancing")
            for _ in range(ticks):
                self._advance_one_tick()
            self._persist()
            return self.snapshot()

    def inject_environment(
        self, condition: str | None = None, visibility_m: int | None = None
    ) -> dict[str, object]:
        if condition is None and visibility_m is None:
            raise ValueError("provide a supported condition or visibility_m")
        if condition is not None:
            condition = condition.upper()
            if condition not in ENVIRONMENTS:
                raise ValueError(
                    "condition must be NORMAL, MODERATE_FOG, DENSE_FOG, or EXTREME_FOG"
                )
        if visibility_m is not None and (
            isinstance(visibility_m, bool)
            or not isinstance(visibility_m, int)
            or not 50 <= visibility_m <= 2000
        ):
            raise ValueError("visibility_m must be an integer between 50 and 2000")
        if visibility_m is not None:
            condition = _condition_for_visibility(visibility_m)

        with self._lock:
            previous = self._state["environment"]
            previous_risk = int(self._state["metrics"].get("network_risk_score", 0))
            environment = dict(ENVIRONMENTS[condition])
            if visibility_m is not None:
                environment["visibility_m"] = visibility_m
                environment["fog_intensity"] = fog_intensity_from_visibility(
                    visibility_m
                )
                if visibility_m > 500:
                    environment.update(
                        weather_condition="CLEAR",
                        track_condition="NORMAL",
                        speed_limit_kmh=100,
                    )
                elif visibility_m > 200:
                    environment.update(
                        weather_condition="MIST",
                        track_condition="DAMP",
                        speed_limit_kmh=60,
                    )
                elif visibility_m > 100:
                    environment.update(
                        weather_condition="FOGGY",
                        track_condition="DAMP",
                        speed_limit_kmh=45,
                    )
                else:
                    environment.update(
                        weather_condition="HEAVY_FOG",
                        track_condition="RESTRICTED",
                        speed_limit_kmh=30,
                    )
            self._state["environment"] = {
                "condition": condition,
                **environment,
                "simulated": True,
            }
            if environment["visibility_m"] < previous["visibility_m"]:
                self._emit(
                    "VISIBILITY_DETERIORATED",
                    f"Simulated visibility deteriorated to {environment['visibility_m']} m.",
                )
            elif environment["visibility_m"] > previous["visibility_m"]:
                self._emit(
                    "VISIBILITY_RECOVERED",
                    f"Simulated visibility recovered to {environment['visibility_m']} m.",
                )
            else:
                self._emit(
                    "ENVIRONMENT_CHANGED",
                    f"Simulated conditions changed to {condition.replace('_', ' ').lower()}.",
                )
            self._update_train_speeds()
            self._recalculate()
            self._emit_new_conflicts()
            if condition != "NORMAL":
                self._state["comparisons"]["fog_affected"] = {
                    "metrics": copy.deepcopy(self._state["metrics"]),
                    "captured_at": self._state["simulation_time"],
                    "condition": condition,
                    "outcome_type": "ACTUAL_SIMULATED_STATE",
                }
            self._record_risk_change(previous_risk)
            self._record_recommendations()
            self._refresh_alerts()
            self._persist()
            return self.snapshot()

    def inject_delay(self, train_id: str, delay_minutes: int) -> dict[str, object]:
        if not isinstance(train_id, str) or not train_id:
            raise ValueError("train_id must be a non-empty string")
        if (
            isinstance(delay_minutes, bool)
            or not isinstance(delay_minutes, int)
            or not 1 <= delay_minutes <= 180
        ):
            raise ValueError("delay_minutes must be an integer between 1 and 180")
        with self._lock:
            previous_risk = int(self._state["metrics"].get("network_risk_score", 0))
            train = self._find_train(train_id)
            if train["status"] == "ARRIVED":
                raise ValueError("cannot inject a delay into an arrived train")
            train["hold_remaining_minutes"] += delay_minutes
            train["delay_origin"] = {
                "type": "OPERATOR_INJECTED",
                "train_id": train_id,
                "delay_minutes": delay_minutes,
            }
            self._emit(
                "DELAY_DETECTED",
                f"Injected a simulated {delay_minutes}-minute delay.",
                [train_id],
                origin_train_id=train_id,
                delay_minutes=delay_minutes,
            )
            self._recalculate()
            self._emit_new_conflicts()
            self._record_risk_change(previous_risk)
            self._record_recommendations()
            self._refresh_alerts()
            self._persist()
            return self.snapshot()

    def compare_recommendations(self) -> dict[str, object]:
        with self._lock:
            trains = self._engine_trains()
            conflicts = detect_train_conflicts(trains)
            recommendations = generate_recommendations(trains, conflicts)
            before_metrics = copy.deepcopy(self._state["metrics"])
            estimated_trains = copy.deepcopy(trains)
            action_applied = None
            for recommendation in recommendations:
                selected = next(
                    (
                        candidate
                        for candidate in recommendation["candidate_interventions"]
                        if candidate["recommended_action"]
                        == recommendation["recommended_action"]
                    ),
                    None,
                )
                if (
                    not recommendation["action_feasible"]
                    or not recommendation["simulation_complete"]
                    or selected is None
                ):
                    continue
                changed = _apply_recommendation(estimated_trains, recommendation, selected)
                if changed is None:
                    continue
                after_conflicts = detect_train_conflicts(estimated_trains)
                baseline_ids = {item["conflict_id"] for item in conflicts}
                if any(
                    item["conflict_id"] not in baseline_ids for item in after_conflicts
                ):
                    estimated_trains = copy.deepcopy(trains)
                    continue
                for train in estimated_trains:
                    assessment = assess_train_risk(train)
                    train["risk_assessment"] = assessment
                    train["operational_status"] = assessment["status"]
                candidate_network = summarize_network(
                    estimated_trains, after_conflicts
                )
                candidate_metrics = _metrics(
                    estimated_trains, after_conflicts, candidate_network
                )
                network_improved = (
                    candidate_metrics["network_risk_score"]
                    < before_metrics["network_risk_score"]
                    or (
                        candidate_metrics["network_risk_score"]
                        == before_metrics["network_risk_score"]
                        and candidate_metrics["conflict_count"]
                        < before_metrics["conflict_count"]
                    )
                )
                if not network_improved:
                    estimated_trains = copy.deepcopy(trains)
                    continue
                action_applied = {
                    "train_id": recommendation["train_id"],
                    "action": recommendation["recommended_action"],
                    "advisory_only": True,
                }
                break

            for train in estimated_trains:
                assessment = assess_train_risk(train)
                train["risk_assessment"] = assessment
                train["operational_status"] = assessment["status"]
            after_conflicts = detect_train_conflicts(estimated_trains)
            after_network = summarize_network(estimated_trains, after_conflicts)
            after_metrics = _metrics(estimated_trains, after_conflicts, after_network)
            comparison = {
                "outcome_type": "ESTIMATED_COUNTERFACTUAL",
                "simulated": True,
                "actions_applied_to_live_simulation": False,
                "action": action_applied,
                "before": before_metrics,
                "after": after_metrics,
                "explanation": (
                    "This is an estimated counterfactual on a copied snapshot; "
                    "it does not alter the live twin state."
                    if action_applied
                    else "No feasible intervention passed the network conflict checks. "
                    "The estimate is unchanged; no action was applied to the live twin."
                ),
            }
            self._state["comparisons"]["recommendation_estimate"] = comparison
            if action_applied:
                self._emit(
                    "RECOMMENDATION_GENERATED",
                    f"Estimated intervention for train {action_applied['train_id']}: "
                    f"{action_applied['action']}.",
                    [action_applied["train_id"]],
                    advisory_only=True,
                )
            self._persist()
            return copy.deepcopy(comparison)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            state = copy.deepcopy(self._state)
            state["comparisons"]["current"] = {
                "metrics": copy.deepcopy(state["metrics"]),
                "captured_at": state["simulation_time"],
                "condition": state["environment"]["condition"],
                "outcome_type": "ACTUAL_SIMULATED_STATE",
            }
            occupants: dict[str, list[dict[str, object]]] = {}
            for train in state["trains"]:
                assignment = train.get("platform_assignment")
                if train.get("current_station") and isinstance(assignment, dict):
                    occupants.setdefault(str(train["current_station"]), []).append(
                        {
                            "train_id": train["train_id"],
                            "platform": assignment["platform"],
                        }
                    )
            for station in state["network"]["stations"]:
                station_occupants = occupants.get(station["name"], [])
                station["occupied_platforms"] = station_occupants
                station["occupied_platform_count"] = len(station_occupants)
            section_occupants = {
                str(train["section_id"]): str(train["train_id"])
                for train in state["trains"]
                if train["section_id"] is not None
            }
            for section in state["network"]["sections"]:
                section["occupied_by"] = section_occupants.get(section["section_id"])
            return state

    def history(self) -> dict[str, object]:
        with self._lock:
            return {
                "simulated": True,
                "simulation_history": copy.deepcopy(self._history),
                "events": copy.deepcopy(self._state["events"]),
            }

    def comparison(self) -> dict[str, object]:
        with self._lock:
            comparisons = copy.deepcopy(self._state["comparisons"])
            comparisons["current"] = {
                "metrics": copy.deepcopy(self._state["metrics"]),
                "captured_at": self._state["simulation_time"],
                "condition": self._state["environment"]["condition"],
                "outcome_type": "ACTUAL_SIMULATED_STATE",
            }
            return {"simulated": True, "comparisons": comparisons}

    def _new_state(self) -> dict[str, object]:
        started = _utc(self._clock())
        trains = []
        for index, template in enumerate(TRAINS):
            route = list(template["route_stops"])
            nominal_duration = sum(
                _section_duration(left, right) for left, right in zip(route, route[1:])
            )
            target_speed = 70
            trains.append(
                {
                    "train_id": template["train_id"],
                    "train_name": template["train_name"],
                    "route": route,
                    "route_index": 0,
                    "current_station": route[0],
                    "current_position": {
                        "station": route[0],
                        "section_id": None,
                        "progress": 0,
                    },
                    "section_id": None,
                    "section_elapsed_minutes": 0,
                    "target_speed_kmh": target_speed,
                    "current_speed_kmh": 0,
                    "speed": target_speed,
                    "scheduled_arrival": (
                        started
                        + timedelta(minutes=nominal_duration + (index % 4) * 18)
                    ).isoformat(timespec="seconds"),
                    "estimated_arrival": (
                        started
                        + timedelta(minutes=nominal_duration + (index % 4) * 18)
                    ).isoformat(timespec="seconds"),
                    "delay_minutes": 0,
                    "schedule_buffer_minutes": 10,
                    "platform_assignment": {
                        "station": route[0],
                        "platform": index % PLATFORMS_PER_STATION + 1,
                    },
                    "planned_platform": (index % PLATFORMS_PER_STATION) + 1,
                    "status": "AT_STATION",
                    "hold_remaining_minutes": 0,
                    "dwell_remaining_minutes": 0,
                    "delay_origin": None,
                    "visibility": ENVIRONMENTS["NORMAL"]["visibility_m"],
                    "fog_intensity": 0,
                    "weather_condition": "CLEAR",
                    "track_condition": "NORMAL",
                    "platform_available": True,
                    "risk_assessment": {},
                }
            )
        sections = _build_sections()
        stations = [
            {
                "name": name,
                "x": coords[0],
                "y": coords[1],
                "platform_count": PLATFORMS_PER_STATION,
            }
            for name, coords in STATION_COORDINATES.items()
        ]
        state = {
            "simulated": True,
            "simulation_id": str(uuid4()),
            "simulation_time": started.isoformat(timespec="seconds"),
            "tick": 0,
            "running": False,
            "simulation_speed": 1,
            "environment": {
                "condition": "NORMAL",
                **ENVIRONMENTS["NORMAL"],
                "simulated": True,
            },
            "network": {"name": "Fog Mode Demonstration Network", "stations": stations, "sections": sections},
            "trains": trains,
            "conflicts": [],
            "network_assessment": {},
            "metrics": {},
            "risk_projections": {},
            "alerts": [],
            "active_alert_ids": [],
            "events": [],
            "comparisons": {
                "baseline": None,
                "fog_affected": None,
                "recommendation_estimate": None,
            },
        }
        return state

    def _advance_one_tick(self) -> None:
        before_risk = int(self._state["metrics"].get("network_risk_score", 0))
        self._state["tick"] += 1
        self._state["simulation_time"] = (
            _parse_time(self._state["simulation_time"]) + timedelta(minutes=1)
        ).isoformat(timespec="seconds")
        occupied_sections = {
            train["section_id"]
            for train in self._state["trains"]
            if train["section_id"] is not None
        }
        trains = sorted(
            self._state["trains"], key=lambda item: str(item["train_id"])
        )
        for train in trains:
            self._advance_train(train, occupied_sections)
        self._recalculate()
        propagated = self._propagate_delays()
        if propagated:
            self._recalculate()
        self._emit_new_conflicts()
        self._record_risk_change(before_risk)
        self._record_recommendations()
        self._refresh_alerts()

    def _advance_train(
        self, train: dict[str, object], occupied_sections: set[str]
    ) -> None:
        prior_status = str(train["status"])
        if train["status"] == "ARRIVED":
            train["current_speed_kmh"] = 0
            return
        if train["hold_remaining_minutes"] > 0:
            train["hold_remaining_minutes"] -= 1
            train["current_speed_kmh"] = 0
            train["status"] = "HELD"
            return
        if train["dwell_remaining_minutes"] > 0:
            train["dwell_remaining_minutes"] -= 1
            train["current_speed_kmh"] = 0
            train["status"] = "DWELLING"
            return

        next_station_index = int(train["route_index"]) + 1
        route = train["route"]
        if train["section_id"] is not None:
            section = next(
                item
                for item in self._state["network"]["sections"]
                if item["section_id"] == train["section_id"]
            )
            travel_duration = self._effective_section_duration(section, train)
            train["section_elapsed_minutes"] += 1
            train["current_speed_kmh"] = self._effective_speed(train)
            train["status"] = "MOVING"
            if train["section_elapsed_minutes"] >= travel_duration:
                station = route[next_station_index]
                platform = self._free_platform(station, str(train["train_id"]))
                if platform is None:
                    train["section_elapsed_minutes"] = travel_duration
                    train["status"] = "WAITING_FOR_PLATFORM"
                    train["current_speed_kmh"] = 0
                    if prior_status != "WAITING_FOR_PLATFORM":
                        self._emit(
                            "PLATFORM_CONFLICT_DETECTED",
                            f"Train is waiting for an available simulated platform at {station}.",
                            [str(train["train_id"])],
                        )
                    return
                occupied_sections.discard(str(train["section_id"]))
                train["section_id"] = None
                train["section_elapsed_minutes"] = 0
                train["route_index"] = next_station_index
                train["current_station"] = station
                train["platform_assignment"] = {
                    "station": station,
                    "platform": platform,
                }
                train["current_position"] = {
                    "station": station,
                    "section_id": None,
                    "progress": 0,
                }
                train["dwell_remaining_minutes"] = 1
                if next_station_index == len(route) - 1:
                    train["status"] = "ARRIVED"
                    train["dwell_remaining_minutes"] = 0
                    train["current_speed_kmh"] = 0
                    self._emit(
                        "TRAIN_ARRIVED",
                        f"Train arrived at its destination station {station}.",
                        [str(train["train_id"])],
                    )
                else:
                    train["status"] = "DWELLING"
                    self._emit(
                        "TRAIN_ARRIVED_AT_STATION",
                        f"Train arrived at simulated station {station}.",
                        [str(train["train_id"])],
                    )
            else:
                duration = max(1, int(travel_duration))
                train["current_position"] = {
                    "station": None,
                    "section_id": train["section_id"],
                    "progress": min(1, train["section_elapsed_minutes"] / duration),
                }
            return

        if next_station_index >= len(route):
            train["status"] = "ARRIVED"
            train["current_speed_kmh"] = 0
            return
        section_id = _section_id(route[next_station_index - 1], route[next_station_index])
        if section_id in occupied_sections:
            train["status"] = "WAITING_FOR_SECTION"
            train["current_speed_kmh"] = 0
            if prior_status != "WAITING_FOR_SECTION":
                self._emit(
                    "TRAIN_WAITING_FOR_SECTION",
                    f"Train is waiting for simulated section {section_id} to clear.",
                    [str(train["train_id"])],
                )
            return
        occupied_sections.add(section_id)
        train["section_id"] = section_id
        train["current_station"] = None
        train["platform_assignment"] = {
            "station": route[next_station_index],
            "platform": train["planned_platform"],
        }
        train["current_speed_kmh"] = self._effective_speed(train)
        train["status"] = "MOVING"
        train["section_elapsed_minutes"] = 1
        train["current_position"] = {
            "station": None,
            "section_id": section_id,
            "progress": min(
                1,
                train["section_elapsed_minutes"]
                / max(
                    1,
                    self._effective_section_duration(
                        next(
                            item
                            for item in self._state["network"]["sections"]
                            if item["section_id"] == section_id
                        ),
                        train,
                    ),
                ),
            ),
        }
        self._emit(
            "TRAIN_DEPARTED",
            f"Train departed {route[next_station_index - 1]} on simulated section {section_id}.",
            [str(train["train_id"])],
        )

    def _propagate_delays(self) -> bool:
        changed = False
        for conflict in self._state["conflicts"]:
            if conflict["conflict_type"] != "DELAY_PROPAGATION":
                continue
            origin = str(conflict["delayed_train_id"])
            affected = str(conflict["affected_train_id"])
            pair = f"{origin}:{affected}"
            if pair in self._propagated_pairs:
                continue
            self._propagated_pairs.add(pair)
            train = self._find_train(affected)
            amount = min(5, int(conflict.get("propagated_delay_minutes", 0)))
            if amount <= 0 or train["status"] == "ARRIVED":
                continue
            train["hold_remaining_minutes"] += amount
            train["delay_origin"] = {
                "type": "PROPAGATED",
                "train_id": origin,
                "delay_minutes": amount,
            }
            self._emit(
                "DELAY_PROPAGATED",
                f"Train {origin}'s delay propagated {amount} simulated minutes to train {affected}.",
                [origin, affected],
                origin_train_id=origin,
                affected_train_id=affected,
                propagated_delay_minutes=amount,
            )
            changed = True
        return changed

    def _recalculate(self) -> None:
        environment = self._state["environment"]
        for train in self._state["trains"]:
            train["visibility"] = environment["visibility_m"]
            train["fog_intensity"] = environment["fog_intensity"]
            train["weather_condition"] = environment["weather_condition"]
            train["track_condition"] = environment["track_condition"]
            train["platform_available"] = train["status"] != "WAITING_FOR_PLATFORM"
            if train["status"] == "MOVING":
                train["current_speed_kmh"] = self._effective_speed(train)
            effective_speed = self._effective_speed(train)
            train["speed"] = effective_speed
            eta = self._estimate_arrival(train)
            train["estimated_arrival"] = eta.isoformat(timespec="seconds")
            schedule = _parse_time(train["scheduled_arrival"])
            train["delay_minutes"] = max(
                0, math.ceil((eta - schedule).total_seconds() / 60)
            )
            train["timestamp"] = self._state["simulation_time"]
            assessment = assess_train_risk(train)
            train["risk_assessment"] = assessment
            train["operational_status"] = assessment["status"]
        engine_trains = self._engine_trains()
        conflicts = detect_train_conflicts(engine_trains)
        network = summarize_network(engine_trains, conflicts)
        self._state["conflicts"] = conflicts
        self._state["network_assessment"] = network
        self._state["metrics"] = _metrics(engine_trains, conflicts, network)
        self._state["risk_projections"] = project_network_risk(engine_trains)
        if self._state["comparisons"]["baseline"] is None:
            self._state["comparisons"]["baseline"] = {
                "metrics": copy.deepcopy(self._state["metrics"]),
                "captured_at": self._state["simulation_time"],
                "condition": "NORMAL",
                "outcome_type": "BASELINE_SIMULATED",
            }

    def _refresh_alerts(self) -> None:
        alerts = build_alert_candidates(
            self._engine_trains(), self._state["conflicts"]
        )
        current_ids = {str(alert["id"]) for alert in alerts}
        previous_ids = set(self._state.get("active_alert_ids", []))
        for alert in alerts:
            alert["active"] = True
            alert["simulated"] = True
            alert.setdefault("train_ids", [alert["train_id"]])
            if alert["id"] not in previous_ids:
                self._emit(
                    "ALERT_GENERATED",
                    f"{alert['severity']} simulated alert: {alert['message']}",
                    list(alert["train_ids"]),
                    alert_id=alert["id"],
                    category=alert["category"],
                    severity=alert["severity"],
                )
        for resolved_id in sorted(previous_ids - current_ids):
            self._emit(
                "ALERT_RESOLVED",
                f"Simulated alert {resolved_id} is no longer active.",
                alert_id=resolved_id,
            )
        self._state["alerts"] = alerts
        self._state["active_alert_ids"] = sorted(current_ids)

    def _engine_trains(self) -> list[dict[str, object]]:
        result = []
        for train in self._state["trains"]:
            record = copy.deepcopy(train)
            record["destination"] = record["route"][-1]
            record["source"] = record["route"][0]
            record["route_stops"] = list(record["route"])
            record["location"] = record["current_station"] or record["route"][
                int(record["route_index"])
            ]
            record["platform_number"] = int(record["planned_platform"])
            record["schedule_buffer_minutes"] = 10
            record["operational_resources"] = []
            record["risk_assessment"] = copy.deepcopy(train["risk_assessment"])
            result.append(record)
        return result

    def _estimate_arrival(self, train: Mapping[str, object]) -> datetime:
        if train["status"] == "ARRIVED":
            return _parse_time(self._state["simulation_time"])
        speed = max(1, self._effective_speed(train))
        remaining = max(0, int(train["hold_remaining_minutes"]))
        remaining += max(0, int(train["dwell_remaining_minutes"]))
        route = train["route"]
        route_index = int(train["route_index"])
        if train["section_id"] is not None:
            section = next(
                item
                for item in self._state["network"]["sections"]
                if item["section_id"] == train["section_id"]
            )
            duration = self._effective_section_duration(section, train)
            remaining += max(0, duration - int(train["section_elapsed_minutes"]))
            route_index += 1
        for left, right in zip(route[route_index:], route[route_index + 1 :]):
            remaining += self._effective_section_duration(
                {
                    "travel_minutes": _section_duration(left, right),
                },
                train,
            )
        return _parse_time(self._state["simulation_time"]) + timedelta(
            minutes=remaining
        )

    def _effective_speed(self, train: Mapping[str, object]) -> int:
        return min(
            int(train["target_speed_kmh"]),
            int(self._state["environment"]["speed_limit_kmh"]),
        )

    def _effective_section_duration(
        self, section: Mapping[str, object], train: Mapping[str, object]
    ) -> int:
        target = max(1, int(train["target_speed_kmh"]))
        speed = max(1, self._effective_speed(train))
        return max(1, math.ceil(int(section["travel_minutes"]) * target / speed))

    def _free_platform(self, station: str, train_id: str) -> int | None:
        used = {
            int(train["platform_assignment"]["platform"])
            for train in self._state["trains"]
            if train["train_id"] != train_id
            and train["current_station"] == station
            and isinstance(train.get("platform_assignment"), dict)
        }
        return next(
            (
                platform
                for platform in range(1, PLATFORMS_PER_STATION + 1)
                if platform not in used
            ),
            None,
        )

    def _update_train_speeds(self) -> None:
        for train in self._state["trains"]:
            if train["status"] != "MOVING":
                continue
            next_speed = self._effective_speed(train)
            if train["current_speed_kmh"] != next_speed:
                train["current_speed_kmh"] = next_speed
                self._emit(
                    "TRAIN_SPEED_ADJUSTED",
                    f"Simulated operating speed changed to {next_speed} km/h under "
                    f"{self._state['environment']['condition'].replace('_', ' ').lower()} conditions.",
                    [str(train["train_id"])],
                    speed_kmh=next_speed,
                )

    def _emit_new_conflicts(self) -> None:
        previous_ids = set(self._state.get("last_conflict_ids", []))
        for conflict in self._state["conflicts"]:
            conflict_id = str(conflict["conflict_id"])
            if conflict_id in previous_ids:
                continue
            self._emit(
                "PLATFORM_CONFLICT_DETECTED"
                if conflict["conflict_type"] == "PLATFORM_CONFLICT"
                else "NETWORK_CONFLICT_DETECTED",
                str(conflict["explanation"]),
                list(conflict["train_ids"]),
                conflict_id=conflict_id,
                severity=conflict["severity"],
                conflict_type=conflict["conflict_type"],
            )
        self._state["last_conflict_ids"] = [
            str(item["conflict_id"]) for item in self._state["conflicts"]
        ]

    def _record_risk_change(self, previous: int | None = None) -> None:
        if previous is None:
            previous = int(self._state["metrics"].get("network_risk_score", 0))
        current = int(self._state["metrics"].get("network_risk_score", 0))
        if current == previous:
            return
        direction = "increased" if current > previous else "decreased"
        self._emit(
            f"RISK_{direction.upper()}",
            f"Network risk {direction} from {previous} to {current}.",
            risk_before=previous,
            risk_after=current,
        )

    def _record_recommendations(self) -> None:
        if not self._state["conflicts"] and not any(
            int(train["risk_assessment"]["risk_score"]) >= 50
            for train in self._state["trains"]
        ):
            return
        recommendations = generate_recommendations(
            self._engine_trains(), self._state["conflicts"]
        )
        for recommendation in recommendations:
            if not recommendation["action_feasible"]:
                continue
            key = (
                recommendation["train_id"],
                recommendation["recommended_action"],
                recommendation["risk_before"],
            )
            emitted = self._state.setdefault("recommendation_event_keys", [])
            if key in [tuple(item) for item in emitted]:
                continue
            emitted.append(list(key))
            self._emit(
                "RECOMMENDATION_GENERATED",
                f"Advisory: {recommendation['recommended_action']}.",
                [recommendation["train_id"]],
                advisory_only=True,
                recommendation_id=recommendation["recommendation_id"],
            )

    def _find_train(self, train_id: str) -> dict[str, object]:
        train = next(
            (item for item in self._state["trains"] if item["train_id"] == train_id),
            None,
        )
        if train is None:
            raise ValueError(f"unknown train_id: {train_id}")
        return train

    def _emit(
        self,
        event_type: str,
        message: str,
        train_ids: list[str] | None = None,
        **details: object,
    ) -> None:
        event = {
            "event_id": str(uuid4()),
            "timestamp": self._state["simulation_time"],
            "tick": self._state["tick"],
            "event_type": event_type,
            "message": message,
            "train_ids": train_ids or [],
            "simulated": True,
            **details,
        }
        self._state["events"].append(event)
        self._state["events"] = self._state["events"][-HISTORY_LIMIT:]

    def _persist(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(
                {
                    "state": self._state,
                    "history": self._history,
                    "propagated_pairs": sorted(self._propagated_pairs),
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        temporary.replace(self.state_path)

    def _load_state(self) -> dict[str, object] | None:
        if not self.state_path.exists():
            return None
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Could not load digital twin state: {error}") from error
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("state"), dict)
            or not isinstance(payload.get("history", []), list)
        ):
            raise ValueError("Digital twin state file has an invalid structure")
        self._history = payload.get("history", [])
        self._propagated_pairs = set(payload.get("propagated_pairs", []))
        return payload["state"]

def _build_sections() -> list[dict[str, object]]:
    edges = {
        tuple(sorted((left, right)))
        for train in TRAINS
        for left, right in zip(train["route_stops"], train["route_stops"][1:])
    }
    return [
        {
            "section_id": _section_id(left, right),
            "from": left,
            "to": right,
            "travel_minutes": _section_duration(left, right),
            "occupied_by": None,
        }
        for left, right in sorted(edges)
    ]


def _section_id(left: str, right: str) -> str:
    endpoints = sorted((left, right))
    return f"{endpoints[0]}--{endpoints[1]}"


def _section_duration(left: str, right: str) -> int:
    return SECTION_DURATIONS.get(_section_id(left, right), 6)


def _condition_for_visibility(visibility_m: int) -> str:
    if visibility_m <= 100:
        return "EXTREME_FOG"
    if visibility_m <= 200:
        return "DENSE_FOG"
    if visibility_m <= 500:
        return "MODERATE_FOG"
    return "NORMAL"


def _parse_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("simulation timestamp must be an ISO 8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("simulation timestamp must be an ISO 8601 string") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _metrics(
    trains: list[Mapping[str, object]],
    conflicts: list[Mapping[str, object]],
    network_assessment: Mapping[str, object],
) -> dict[str, object]:
    occupied_platforms = sum(
        train.get("current_station") is not None for train in trains
    )
    platform_capacity = len(STATION_COORDINATES) * PLATFORMS_PER_STATION
    return {
        "active_train_count": sum(
            train.get("status") != "ARRIVED" for train in trains
        ),
        "completed_train_count": sum(
            train.get("status") == "ARRIVED" for train in trains
        ),
        "delayed_train_count": sum(
            int(train.get("delay_minutes", 0)) > 0 for train in trains
        ),
        "total_network_delay_minutes": sum(
            int(train.get("delay_minutes", 0)) for train in trains
        ),
        "conflict_count": len(conflicts),
        "critical_train_count": sum(
            int(train["risk_assessment"]["risk_score"]) >= 75 for train in trains
        ),
        "average_risk": round(
            sum(int(train["risk_assessment"]["risk_score"]) for train in trains)
            / max(1, len(trains)),
            1,
        ),
        "network_risk_score": network_assessment["network_risk_score"],
        "platform_utilization_percent": round(
            100 * occupied_platforms / max(1, platform_capacity)
        ),
        "occupied_platforms": occupied_platforms,
        "platform_capacity": platform_capacity,
    }


def _apply_recommendation(
    trains: list[dict[str, object]],
    recommendation: Mapping[str, object],
    candidate: Mapping[str, object],
) -> dict[str, object] | None:
    train_id = recommendation.get("train_id")
    train = next((item for item in trains if item["train_id"] == train_id), None)
    if train is None:
        return None
    if "estimated_speed_after_kmh" in candidate:
        train["speed"] = candidate["estimated_speed_after_kmh"]
    elif "suggested_platform" in candidate:
        train["platform_number"] = candidate["suggested_platform"]
        train["platform_available"] = True
    elif str(candidate.get("recommended_action", "")).startswith(
        "Increase scheduling buffer"
    ):
        train["schedule_buffer_minutes"] = min(
            30, float(train["schedule_buffer_minutes"]) + 10
        )
    elif str(candidate.get("recommended_action", "")).startswith("Hold train"):
        delay = float(candidate["expected_delay_impact_minutes"])
        train["delay_minutes"] = float(train["delay_minutes"]) + delay
        train["estimated_arrival"] = (
            _parse_time(train["estimated_arrival"]) + timedelta(minutes=delay)
        ).isoformat(timespec="seconds")
    else:
        return None
    return train


digital_twin = DigitalTwinSimulation()
