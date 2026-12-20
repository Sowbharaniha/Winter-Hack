import unittest
from datetime import datetime

from simulator import generate_train_event, generate_train_events


class GenerateTrainEventTests(unittest.TestCase):
    def test_event_has_valid_dashboard_fields(self):
        event = generate_train_event()
        self.assertTrue(event["train_id"])
        self.assertIsInstance(event["visibility"], int)
        self.assertIsInstance(event["speed"], int)
        self.assertIsInstance(event["temperature"], float)
        self.assertIsInstance(event["humidity"], int)
        self.assertTrue(event["location"])
        self.assertGreaterEqual(len(event["route_stops"]), 2)
        self.assertEqual(event["route_stops"][0], event["source"])
        self.assertEqual(event["route_stops"][-1], event["destination"])
        self.assertIn(event["location"], event["route_stops"])
        self.assertIsInstance(event["delay_minutes"], int)
        self.assertIn(event["weather_condition"], {"CLEAR", "MIST", "FOGGY", "HEAVY_FOG", "RAIN"})
        self.assertIn(event["track_condition"], {"NORMAL", "DAMP", "RESTRICTED"})
        self.assertIn(event["operational_status"], {"SAFE", "TIGHT", "AT RISK", "CRITICAL"})
        self.assertIn("breakdown", event["risk_assessment"])
        self.assertIsNotNone(datetime.fromisoformat(event["timestamp"]).tzinfo)

    def test_simulator_returns_distinct_trains_for_network_view(self):
        events = generate_train_events()
        self.assertGreaterEqual(len(events), 6)
        self.assertEqual(len({event["train_id"] for event in events}), len(events))


if __name__ == "__main__":
    unittest.main()
