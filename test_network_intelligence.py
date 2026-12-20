import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk
from network_engine import summarize_network
from recommendation_engine import generate_recommendations
from risk_projection_engine import project_network_risk
import app as fastapi_app


BASE_ARRIVAL = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)


def make_train(
    train_id,
    scheduled_offset=0,
    arrival_offset=0,
    platform=1,
    *,
    buffer=10,
    visibility=1000,
    speed=50,
    location="Alpha",
    destination="Charlie",
    route=None,
):
    scheduled = BASE_ARRIVAL + timedelta(minutes=scheduled_offset)
    estimated = BASE_ARRIVAL + timedelta(minutes=arrival_offset)
    train = {
        "train_id": train_id,
        "train_name": f"Train {train_id}",
        "source": "Origin",
        "destination": destination,
        "location": location,
        "route_stops": route or ["Alpha", "Bravo", "Charlie"],
        "timestamp": (BASE_ARRIVAL - timedelta(minutes=30)).isoformat(),
        "scheduled_arrival": scheduled.isoformat(),
        "estimated_arrival": estimated.isoformat(),
        "schedule_buffer_minutes": buffer,
        "platform_number": platform,
        "platform_available": True,
        "operational_resources": [],
        "visibility": visibility,
        "fog_intensity": 0,
        "speed": speed,
        "delay_minutes": max(0, arrival_offset - scheduled_offset),
        "weather_condition": "CLEAR",
        "track_condition": "NORMAL",
    }
    train["risk_assessment"] = assess_train_risk(train)
    train["operational_status"] = train["risk_assessment"]["status"]
    return train


class NetworkIntelligenceTests(unittest.TestCase):
    def test_platform_overlap_and_buffer_conflicts_include_stable_details(self):
        trains = [
            make_train("P1", platform=4, buffer=2),
            make_train("P2", arrival_offset=5, platform=4),
        ]

        conflicts = detect_train_conflicts(trains)
        by_type = {item["conflict_type"]: item for item in conflicts}

        self.assertIn("PLATFORM_CONFLICT", by_type)
        self.assertIn("INSUFFICIENT_BUFFER", by_type)
        platform = by_type["PLATFORM_CONFLICT"]
        self.assertEqual(platform["train_ids"], ["P1", "P2"])
        self.assertEqual(platform["category"], "PLATFORM_RESOURCE")
        self.assertEqual(platform["severity"], "CRITICAL")
        self.assertIn("start", platform["scheduled_time_window"])
        self.assertIn("overlap_minutes", platform["estimated_impact"])
        self.assertTrue(platform["suggested_resolution"])
        self.assertEqual(by_type["INSUFFICIENT_BUFFER"]["severity"], "HIGH")
        repeated_platform_conflict = next(
            item
            for item in detect_train_conflicts(trains)
            if item["conflict_type"] == "PLATFORM_CONFLICT"
        )
        self.assertEqual(platform["conflict_id"], repeated_platform_conflict["conflict_id"])

    def test_multiple_conflicts_include_visibility_and_movement_risks(self):
        trains = [
            make_train("M1", platform=2, buffer=1, visibility=70, speed=90),
            make_train(
                "M2", arrival_offset=4, platform=2, route=["Alpha", "Bravo", "Charlie"]
            ),
        ]

        conflict_types = {item["conflict_type"] for item in detect_train_conflicts(trains)}

        self.assertTrue(
            {
                "INSUFFICIENT_BUFFER",
                "VISIBILITY_RESTRICTION",
                "PLATFORM_CONFLICT",
                "POTENTIAL_MOVEMENT_CONFLICT",
            }.issubset(conflict_types)
        )

    def test_delayed_train_propagates_into_later_scheduled_window(self):
        trains = [
            make_train("D1", scheduled_offset=0, arrival_offset=20, platform=1),
            make_train("D2", scheduled_offset=30, arrival_offset=30, platform=2),
        ]

        conflicts = detect_train_conflicts(trains)
        propagated = next(
            item
            for item in conflicts
            if item["conflict_type"] == "DELAY_PROPAGATION"
        )

        self.assertEqual(propagated["delayed_train_id"], "D1")
        self.assertEqual(propagated["affected_train_id"], "D2")
        self.assertGreater(propagated["propagated_delay_minutes"], 0)
        self.assertEqual(propagated["severity"], "MEDIUM")

    def test_shared_operational_resource_is_detected(self):
        first = make_train("R1", platform=1)
        second = make_train("R2", arrival_offset=5, platform=2)
        first["route_stops"] = ["Alpha", "Charlie"]
        second["route_stops"] = ["Delta", "Echo"]
        first["operational_resources"] = ["single-track-zone-7"]
        second["operational_resources"] = ["single-track-zone-7"]

        conflicts = detect_train_conflicts([first, second])

        self.assertTrue(
            any(
                item["conflict_type"] == "POTENTIAL_MOVEMENT_CONFLICT"
                and item["resource_id"] == "shared:single-track-zone-7"
                for item in conflicts
            )
        )

    def test_separated_trains_have_no_conflicts(self):
        trains = [
            make_train("N1", platform=1, buffer=10),
            make_train(
                "N2",
                scheduled_offset=30,
                arrival_offset=30,
                platform=1,
                buffer=10,
            ),
        ]

        self.assertEqual(detect_train_conflicts(trains), [])

    def test_turnaround_and_minimum_buffer_rules_are_configurable(self):
        trains = [
            make_train("C1", platform=3, buffer=2),
            make_train(
                "C2",
                scheduled_offset=12,
                arrival_offset=12,
                platform=3,
                buffer=2,
            ),
        ]

        default_conflicts = detect_train_conflicts(trains)
        configured_conflicts = detect_train_conflicts(
            trains,
            platform_turnaround_minutes=10,
            minimum_buffer_minutes=2,
        )

        self.assertTrue(
            any(item["conflict_type"] == "PLATFORM_CONFLICT" for item in default_conflicts)
        )
        self.assertEqual(configured_conflicts, [])

    def test_projection_is_repeatable_and_increases_with_assumed_fog(self):
        train = make_train("F1", visibility=1200, speed=80)

        first = project_network_risk([train])
        second = project_network_risk([train])
        first_projection = first["trains"][0]["projections"]
        scores = [item["risk_score"] for item in first_projection]

        self.assertEqual(first, second)
        self.assertEqual(first["method"], "DETERMINISTIC_RULE_BASED")
        self.assertFalse(first["machine_learning"])
        self.assertEqual(
            [item["condition"] for item in first_projection],
            ["CURRENT", "MODERATE_FOG", "DENSE_FOG", "EXTREME_FOG"],
        )
        self.assertEqual(scores, sorted(scores))
        self.assertTrue(first["disclaimer"])
        json.dumps(first)

    def test_optimizer_reports_candidate_tradeoffs_and_infeasible_platform(self):
        trains = [
            make_train("O1", platform=1, buffer=10),
            make_train("O2", arrival_offset=2, platform=1, buffer=10),
            *[
                make_train(
                    f"O{platform + 1}",
                    arrival_offset=2,
                    platform=platform,
                    buffer=10,
                )
                for platform in range(2, 9)
            ],
        ]
        conflicts = detect_train_conflicts(trains)

        recommendation = next(
            item
            for item in generate_recommendations(trains, conflicts)
            if item["train_id"] == "O1"
        )
        platform_option = next(
            item
            for item in recommendation["candidate_interventions"]
            if item["recommended_action"] == "Reassign to a non-conflicting platform"
        )

        self.assertFalse(platform_option["feasible"])
        self.assertGreaterEqual(recommendation["risk_before"], 0)
        self.assertGreaterEqual(recommendation["risk_after"], 0)
        self.assertIn("conflicts_resolved", recommendation)
        self.assertIn("expected_delay_impact_minutes", recommendation)
        self.assertTrue(recommendation["advisory_only"])
        self.assertTrue(recommendation["action_simulated_only"])
        if recommendation["recommended_action"].startswith("Request operator review"):
            self.assertFalse(recommendation["action_feasible"])
            self.assertFalse(recommendation["simulation_complete"])
        self.assertIn("executed", recommendation["expected_impact"].lower())
        self.assertEqual(recommendation["new_conflicts"], [])
        self.assertTrue(
            all(
                not candidate["feasible"] or candidate["new_conflicts"] == []
                for candidate in recommendation["candidate_interventions"]
            )
        )

    def test_platform_reassignment_is_verified_against_the_network(self):
        trains = [
            make_train(
                "PF1",
                platform=4,
                arrival_offset=0,
                location="A1",
                route=["A1", "Station"],
            ),
            make_train(
                "PF2",
                platform=4,
                arrival_offset=10,
                location="A2",
                route=["A2", "Station"],
            ),
        ]
        conflicts = detect_train_conflicts(trains)

        recommendation = next(
            item
            for item in generate_recommendations(trains, conflicts)
            if item["train_id"] == "PF1"
        )
        platform_candidate = next(
            item
            for item in recommendation["candidate_interventions"]
            if item["recommended_action"] == "Reassign to a non-conflicting platform"
        )

        self.assertTrue(platform_candidate["feasible"])
        self.assertNotEqual(platform_candidate["suggested_platform"], 4)
        self.assertEqual(platform_candidate["conflicts_resolved"], 1)
        self.assertEqual(platform_candidate["new_conflicts"], [])
        self.assertLess(platform_candidate["risk_after"], platform_candidate["risk_before"])

    def test_hold_recommendation_recalculates_all_arrival_conflicts(self):
        trains = [
            make_train(
                "H1",
                platform=1,
                arrival_offset=0,
                buffer=10,
                location="A1",
                destination="Station",
                route=["A1", "Station"],
            ),
            make_train(
                "H2",
                platform=1,
                arrival_offset=10,
                buffer=10,
                location="A2",
                destination="Station",
                route=["A2", "Station"],
            ),
            *[
                make_train(
                    f"H{platform + 1}",
                    platform=platform,
                    arrival_offset=10,
                    buffer=10,
                    location=f"A{platform + 1}",
                    destination="Station",
                    route=[f"A{platform + 1}", "Station"],
                )
                for platform in range(2, 9)
            ],
        ]
        conflicts = detect_train_conflicts(trains)

        recommendation = next(
            item
            for item in generate_recommendations(
                trains, conflicts, hold_minutes=25
            )
            if item["train_id"] == "H1"
        )

        self.assertTrue(
            recommendation["recommended_action"].startswith("Hold train for 25")
        )
        self.assertLess(recommendation["risk_after"], recommendation["risk_before"])
        self.assertEqual(recommendation["conflicts_resolved"], 1)
        self.assertEqual(recommendation["new_conflicts"], [])

    def test_buffer_intervention_resolves_detected_buffer_conflict(self):
        train = make_train("B1", buffer=1)
        conflicts = detect_train_conflicts([train])

        recommendation = generate_recommendations([train], conflicts)[0]
        buffer_candidate = next(
            item
            for item in recommendation["candidate_interventions"]
            if item["recommended_action"].startswith("Increase scheduling buffer")
        )

        self.assertTrue(buffer_candidate["feasible"])
        self.assertLess(buffer_candidate["risk_after"], buffer_candidate["risk_before"])
        self.assertEqual(buffer_candidate["conflicts_resolved"], 1)
        self.assertEqual(buffer_candidate["new_conflicts"], [])

    def test_speed_intervention_respects_configured_visibility_limit(self):
        train = make_train("S1", visibility=100, speed=90)
        conflicts = detect_train_conflicts([train])

        recommendation = generate_recommendations(
            [train],
            conflicts,
            restricted_speed_limit_kmh=50,
            speed_reduction_kmh=10,
        )[0]
        speed_option = next(
            candidate
            for candidate in recommendation["candidate_interventions"]
            if candidate["recommended_action"].startswith("Reduce operational speed")
        )

        self.assertEqual(speed_option["estimated_speed_after_kmh"], 50)
        self.assertTrue(speed_option["feasible"])
        self.assertLess(speed_option["risk_after"], speed_option["risk_before"])
        self.assertEqual(speed_option["conflicts_resolved"], 1)
        self.assertEqual(speed_option["new_conflicts"], [])

    def test_optimizer_rejects_invalid_configuration(self):
        with self.assertRaisesRegex(ValueError, "platform_count"):
            generate_recommendations([], platform_count=0)

    def test_optimizer_labels_non_improving_intervention_as_unverified(self):
        train = make_train(
            "U1",
            visibility=100,
            speed=30,
            buffer=30,
        )
        recommendation = generate_recommendations([train], [])[0]

        self.assertFalse(recommendation["action_feasible"])
        self.assertFalse(recommendation["simulation_complete"])
        self.assertEqual(recommendation["risk_before"], recommendation["risk_after"])
        self.assertIn("request operator review", recommendation["expected_impact"])

    def test_network_assessment_includes_heatmap_utilization_and_delay_effects(self):
        trains = [
            make_train("A1", scheduled_offset=0, arrival_offset=20, platform=1),
            make_train("A2", scheduled_offset=30, arrival_offset=30, platform=2),
        ]
        conflicts = detect_train_conflicts(trains)

        summary = summarize_network(trains, conflicts)

        self.assertTrue(summary["conflict_heatmap"])
        self.assertTrue(summary["most_affected_trains"])
        self.assertTrue(summary["platform_utilization"])
        self.assertTrue(summary["delay_propagation"])
        self.assertIn("risk_distribution", summary)

    def test_risk_projection_endpoint_is_registered_and_uses_same_engine(self):
        route = next(
            route
            for route in fastapi_app.app.routes
            if getattr(route, "path", None) == "/risk-projections"
        )
        self.assertIn("GET", route.methods)
        with patch.object(fastapi_app, "_persist_trains", side_effect=lambda rows: rows):
            result = fastapi_app.get_risk_projections()
        self.assertTrue(result["simulated"])
        self.assertEqual(result["method"], "DETERMINISTIC_RULE_BASED")
        self.assertEqual(len(result["scenarios"]), 4)


if __name__ == "__main__":
    unittest.main()
