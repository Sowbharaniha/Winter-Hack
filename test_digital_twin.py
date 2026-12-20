import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from digital_twin import DigitalTwinSimulation
import app as fastapi_app


FIXED_TIME = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


class DigitalTwinTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.twin = DigitalTwinSimulation(
            Path(self.temporary_directory.name), clock=lambda: FIXED_TIME
        )

    def test_multiple_trains_move_without_sharing_a_track_section(self):
        self.twin.start()
        snapshot = self.twin.advance(3)
        moving = [
            train["section_id"]
            for train in snapshot["trains"]
            if train["section_id"] is not None
        ]

        self.assertGreater(len(moving), 1)
        self.assertEqual(len(moving), len(set(moving)))
        self.assertEqual(snapshot["tick"], 3)
        self.assertTrue(
            any(event["event_type"] == "TRAIN_DEPARTED" for event in snapshot["events"])
        )

    def test_train_arrives_and_emits_arrival_event(self):
        self.twin._state["trains"] = [
            next(
                train
                for train in self.twin._state["trains"]
                if train["train_id"] == "12675"
            )
        ]
        self.twin._recalculate()
        self.twin.start()
        for _ in range(80):
            snapshot = self.twin.advance()
            if snapshot["trains"][0]["status"] == "ARRIVED":
                break

        self.assertEqual(snapshot["trains"][0]["status"], "ARRIVED")
        self.assertEqual(snapshot["trains"][0]["current_station"], "Coimbatore")
        self.assertTrue(
            any(event["event_type"] == "TRAIN_ARRIVED" for event in snapshot["events"])
        )

    def test_fog_deterioration_restricts_speed_and_reassesses_risk(self):
        self.twin.start()
        self.twin.advance(2)
        normal = self.twin.snapshot()
        fog = self.twin.inject_environment("EXTREME_FOG")

        moving_before = {
            train["train_id"]: train["current_speed_kmh"]
            for train in normal["trains"]
            if train["status"] == "MOVING"
        }
        moving_after = {
            train["train_id"]: train["current_speed_kmh"]
            for train in fog["trains"]
            if train["status"] == "MOVING"
        }
        self.assertTrue(moving_after)
        self.assertTrue(all(speed == 30 for speed in moving_after.values()))
        self.assertTrue(
            all(
                fog_train["risk_assessment"]["risk_score"]
                >= normal_train["risk_assessment"]["risk_score"]
                for normal_train, fog_train in zip(normal["trains"], fog["trains"])
            )
        )
        self.assertTrue(
            any(
                event["event_type"] == "VISIBILITY_DETERIORATED"
                for event in fog["events"]
            )
        )

    def test_visibility_recovery_updates_state_and_emits_recovery_event(self):
        self.twin.inject_environment("EXTREME_FOG")
        recovered = self.twin.inject_environment("NORMAL")

        self.assertEqual(recovered["environment"]["visibility_m"], 1200)
        self.assertTrue(
            any(
                event["event_type"] == "VISIBILITY_RECOVERED"
                for event in recovered["events"]
            )
        )

    def test_tick_refreshes_simulated_alerts_and_projection_results(self):
        self.twin.start()
        snapshot = self.twin.advance()

        self.assertTrue(snapshot["alerts"])
        self.assertTrue(all(alert["simulated"] for alert in snapshot["alerts"]))
        self.assertTrue(
            any(event["event_type"] == "ALERT_GENERATED" for event in snapshot["events"])
        )
        self.assertFalse(snapshot["risk_projections"]["machine_learning"])
        self.assertEqual(
            [item["condition"] for item in snapshot["risk_projections"]["scenarios"]],
            ["CURRENT", "MODERATE_FOG", "DENSE_FOG", "EXTREME_FOG"],
        )

    def test_active_completed_and_delayed_counts_are_in_network_metrics(self):
        self.twin._state["trains"][0]["status"] = "ARRIVED"
        self.twin._state["trains"][1]["scheduled_arrival"] = (
            FIXED_TIME - timedelta(minutes=5)
        ).isoformat()
        self.twin._recalculate()
        metrics = self.twin.snapshot()["metrics"]

        self.assertEqual(metrics["active_train_count"], 7)
        self.assertEqual(metrics["completed_train_count"], 1)
        self.assertEqual(metrics["delayed_train_count"], 1)

    def test_speed_and_comparison_are_persisted_and_exposed(self):
        changed = self.twin.set_speed(2)
        reloaded = DigitalTwinSimulation(
            Path(self.temporary_directory.name), clock=lambda: FIXED_TIME
        )
        comparison = reloaded.comparison()

        self.assertEqual(changed["simulation_speed"], 2)
        self.assertEqual(reloaded.snapshot()["simulation_speed"], 2)
        self.assertEqual(
            comparison["comparisons"]["current"]["outcome_type"],
            "ACTUAL_SIMULATED_STATE",
        )
        self.assertIn("current", reloaded.snapshot()["comparisons"])
        with self.assertRaisesRegex(ValueError, "speed must be one of"):
            self.twin.set_speed(3)

    def test_injected_delay_propagates_once_with_origin(self):
        self.twin.start()
        self.twin.inject_delay("12675", 30)
        snapshot = self.twin.advance()
        propagated = [
            event
            for event in snapshot["events"]
            if event["event_type"] == "DELAY_PROPAGATED"
        ]
        self.assertTrue(propagated)
        self.assertTrue(
            all(event["origin_train_id"] == "12675" for event in propagated)
        )
        self.assertTrue(
            all(event["affected_train_id"] in event["train_ids"] for event in propagated)
        )
        self.twin.advance(10)
        later = [
            event
            for event in self.twin.snapshot()["events"]
            if event["event_type"] == "DELAY_PROPAGATED"
        ]
        self.assertEqual(
            len(
                {
                    (event["origin_train_id"], event["affected_train_id"])
                    for event in later
                }
            ),
            len(later),
        )

    def test_platform_conflict_is_reported_without_double_allocating_platforms(self):
        trains = self.twin._state["trains"]
        first = next(train for train in trains if train["train_id"] == "12675")
        second = next(train for train in trains if train["train_id"] == "16127")
        first["planned_platform"] = 1
        second["planned_platform"] = 1
        second["estimated_arrival"] = first["estimated_arrival"]
        self.twin._recalculate()
        snapshot = self.twin.snapshot()

        self.assertTrue(
            any(
                conflict["conflict_type"] == "PLATFORM_CONFLICT"
                and set(conflict["train_ids"]) == {"12675", "16127"}
                for conflict in snapshot["conflicts"]
            )
        )
        for station in snapshot["network"]["stations"]:
            platforms = [
                row["platform"] for row in station["occupied_platforms"]
            ]
            self.assertEqual(len(platforms), len(set(platforms)))

    def test_pause_resume_reset_and_history(self):
        self.twin.start()
        self.twin.advance(2)
        paused = self.twin.pause()
        self.assertFalse(paused["running"])
        with self.assertRaisesRegex(ValueError, "must be started or resumed"):
            self.twin.advance()

        self.twin.resume()
        self.twin.advance()
        reset = self.twin.reset()
        self.assertEqual(reset["tick"], 0)
        self.assertFalse(reset["running"])
        self.assertEqual(reset["environment"]["condition"], "NORMAL")
        self.assertTrue(self.twin.history()["simulation_history"])

    def test_invalid_simulation_events_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "condition must be"):
            self.twin.inject_environment("UNSUPPORTED")
        with self.assertRaisesRegex(ValueError, "visibility_m"):
            self.twin.inject_environment(visibility_m=20)
        with self.assertRaisesRegex(ValueError, "unknown train_id"):
            self.twin.inject_delay("missing", 5)
        with self.assertRaisesRegex(ValueError, "delay_minutes"):
            self.twin.inject_delay("12675", 0)
        with self.assertRaisesRegex(ValueError, "ticks"):
            self.twin.advance(0)

    def test_repeated_ticks_and_persisted_state_are_stable(self):
        self.twin.start()
        first = self.twin.advance()
        second = self.twin.advance()
        self.assertEqual(second["tick"], first["tick"] + 1)
        self.assertTrue(
            any(
                after["current_position"] != before["current_position"]
                for before, after in zip(first["trains"], second["trains"])
            )
        )

        reloaded = DigitalTwinSimulation(
            Path(self.temporary_directory.name), clock=lambda: FIXED_TIME
        )
        self.assertEqual(reloaded.snapshot()["tick"], second["tick"])
        self.assertEqual(reloaded.history()["events"], second["events"])

    def test_recommendation_comparison_does_not_change_live_train_data(self):
        before = self.twin.snapshot()
        comparison = self.twin.compare_recommendations()
        after = self.twin.snapshot()
        self.assertEqual(comparison["outcome_type"], "ESTIMATED_COUNTERFACTUAL")
        self.assertFalse(comparison["actions_applied_to_live_simulation"])
        if comparison["action"]:
            self.assertTrue(
                comparison["after"]["network_risk_score"]
                < comparison["before"]["network_risk_score"]
                or (
                    comparison["after"]["network_risk_score"]
                    == comparison["before"]["network_risk_score"]
                    and comparison["after"]["conflict_count"]
                    < comparison["before"]["conflict_count"]
                )
            )
        else:
            self.assertEqual(comparison["after"], comparison["before"])
        self.assertEqual(
            [train["current_position"] for train in before["trains"]],
            [train["current_position"] for train in after["trains"]],
        )

    def test_feasible_recommendation_is_recalculated_on_a_copy(self):
        train = self.twin._state["trains"][0]
        self.twin._state["trains"] = [train]
        train["target_speed_kmh"] = 100
        train["schedule_buffer_minutes"] = 2
        self.twin.inject_environment("EXTREME_FOG")
        before_position = self.twin.snapshot()["trains"][0]["current_position"]

        comparison = self.twin.compare_recommendations()
        after = self.twin.snapshot()

        self.assertIsNotNone(comparison["action"])
        self.assertTrue(
            comparison["after"]["network_risk_score"]
            < comparison["before"]["network_risk_score"]
        )
        self.assertEqual(comparison["after"]["conflict_count"], 0)
        self.assertFalse(comparison["actions_applied_to_live_simulation"])
        self.assertEqual(after["trains"][0]["current_position"], before_position)

    def test_fastapi_registers_digital_twin_routes(self):
        routes = {
            (route.path, method)
            for route in fastapi_app.app.routes
            for method in (getattr(route, "methods", None) or set())
        }
        expected = {
            ("/digital-twin/start", "POST"),
            ("/digital-twin/pause", "POST"),
            ("/digital-twin/resume", "POST"),
            ("/digital-twin/reset", "POST"),
            ("/digital-twin/tick", "POST"),
            ("/digital-twin/speed", "POST"),
            ("/digital-twin/state", "GET"),
            ("/digital-twin/comparison", "GET"),
            ("/digital-twin/events", "GET"),
            ("/digital-twin/environment", "POST"),
            ("/digital-twin/delay", "POST"),
            ("/digital-twin/compare-recommendations", "POST"),
            ("/digital-twin/history", "GET"),
        }
        self.assertTrue(expected.issubset(routes))


if __name__ == "__main__":
    unittest.main()
