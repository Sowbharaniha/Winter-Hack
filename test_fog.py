import unittest

from fog_engine import (
    RISK_WEIGHTS,
    assess_fog,
    assess_train_risk,
    build_decision,
    load_risk_weights,
)


class AssessFogTests(unittest.TestCase):
    def test_required_risk_scenarios(self):
        scenarios = [
            (50, 80, "SEVERE", 100),
            (150, 50, "HIGH", 70),
            (350, 50, "MEDIUM", 40),
            (800, 50, "LOW", 10),
        ]
        for visibility, speed, expected_level, expected_score in scenarios:
            with self.subTest(visibility=visibility, speed=speed):
                result = assess_fog({"visibility": visibility, "speed": speed})
                self.assertEqual(result["fog_level"], expected_level)
                self.assertEqual(result["risk_score"], expected_score)
                self.assertIn("recommendation", result)

    def test_rejects_missing_or_invalid_measurements(self):
        with self.assertRaisesRegex(ValueError, "visibility"):
            assess_fog({"speed": 50})
        with self.assertRaisesRegex(TypeError, "visibility"):
            assess_fog({"visibility": "50", "speed": 50})
        with self.assertRaisesRegex(ValueError, "speed"):
            assess_fog({"visibility": 50, "speed": -1})

    def test_weighted_risk_is_repeatable_and_explains_factors(self):
        event = {
            "train_id": "12675",
            "visibility": 150,
            "speed": 90,
            "delay_minutes": 25,
            "schedule_buffer_minutes": 3,
            "platform_available": False,
            "weather_condition": "FOGGY",
            "track_condition": "RESTRICTED",
        }
        first = assess_train_risk(event)
        second = assess_train_risk(event)
        self.assertEqual(first, second)
        self.assertEqual(len(first["breakdown"]), len(RISK_WEIGHTS))
        self.assertEqual(sum(RISK_WEIGHTS.values()), 1)
        self.assertIn(first["status"], {"SAFE", "TIGHT", "AT RISK", "CRITICAL"})

    def test_fog_density_contributes_to_risk_and_legacy_weights_still_load(self):
        event = {
            "visibility": 1000,
            "fog_intensity": 0,
            "speed": 45,
            "delay_minutes": 0,
            "schedule_buffer_minutes": 15,
            "platform_available": True,
            "weather_condition": "CLEAR",
            "track_condition": "NORMAL",
        }
        clear_risk = assess_train_risk(event)
        dense_risk = assess_train_risk({**event, "fog_intensity": 100})
        legacy = load_risk_weights(
            '{"visibility": 4, "speed": 1, "delay": 1, "platform": 1, '
            '"schedule_buffer": 1, "track": 1, "weather": 1}'
        )

        self.assertGreater(dense_risk["risk_score"], clear_risk["risk_score"])
        fog_factor = next(
            item for item in dense_risk["breakdown"] if item["factor"] == "fog_intensity"
        )
        self.assertGreater(fog_factor["contribution"], 0)
        self.assertEqual(legacy["fog_intensity"], 0)
        self.assertAlmostEqual(sum(legacy.values()), 1)

    def test_decision_estimates_change_without_mutating_event(self):
        event = {
            "train_id": "12675",
            "visibility": 80,
            "speed": 100,
            "delay_minutes": 20,
            "schedule_buffer_minutes": 3,
            "platform_available": True,
            "weather_condition": "HEAVY_FOG",
            "track_condition": "RESTRICTED",
        }
        before = dict(event)
        decision = build_decision(event)
        self.assertIsNotNone(decision)
        self.assertEqual(event, before)
        self.assertTrue(decision["action_simulated_only"])
        self.assertIn("risk_after", decision)

    def test_custom_risk_weights_are_validated_and_normalized(self):
        weights = load_risk_weights(
            '{"visibility": 4, "speed": 1, "delay": 1, "platform": 1, '
            '"schedule_buffer": 1, "track": 1, "weather": 1}'
        )
        self.assertAlmostEqual(sum(weights.values()), 1)
        self.assertAlmostEqual(weights["visibility"], 0.4)
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            load_risk_weights("not-json")


if __name__ == "__main__":
    unittest.main()
