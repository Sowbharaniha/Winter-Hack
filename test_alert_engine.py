import tempfile
import unittest
from pathlib import Path

from alert_engine import build_alert_candidates
from storage import LocalJSONAlertStore


class AlertEngineTests(unittest.TestCase):
    def test_builds_risk_delay_platform_and_visibility_alerts(self):
        event = {
            "train_id": "12675",
            "timestamp": "2026-12-19T10:00:00+00:00",
            "visibility": 80,
            "delay_minutes": 40,
            "platform_number": 3,
            "platform_available": False,
            "risk_assessment": {
                "risk_score": 90,
                "status": "CRITICAL",
                "recommendation": "Hold for operator review.",
            },
        }
        alerts = build_alert_candidates([event])
        self.assertEqual(
            {alert["category"] for alert in alerts},
            {"RISK", "DELAY", "PLATFORM", "VISIBILITY"},
        )
        self.assertEqual(len({alert["id"] for alert in alerts}), len(alerts))
        self.assertTrue(all(alert["timestamp"] for alert in alerts))

    def test_local_store_deduplicates_and_persists_acknowledgement(self):
        event = {
            "train_id": "12675",
            "timestamp": "2026-12-19T10:00:00+00:00",
            "visibility": 80,
            "delay_minutes": 0,
            "platform_number": 2,
            "platform_available": True,
            "risk_assessment": {
                "risk_score": 90,
                "status": "CRITICAL",
                "recommendation": "Hold for operator review.",
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            store = LocalJSONAlertStore(Path(directory) / "alerts.json")
            candidates = build_alert_candidates([event])
            first = store.update_active(candidates)
            second = store.update_active(candidates)
            self.assertEqual(len(first), len(second))

            acknowledged = store.acknowledge("12675-risk")
            self.assertIsNotNone(acknowledged)
            self.assertTrue(acknowledged["acknowledged"])
            refreshed = store.update_active(candidates)
            self.assertTrue(
                next(alert for alert in refreshed if alert["id"] == "12675-risk")[
                    "acknowledged"
                ]
            )
            reloaded = LocalJSONAlertStore(Path(directory) / "alerts.json")
            self.assertTrue(
                next(
                    alert
                    for alert in reloaded.list_alerts()
                    if alert["id"] == "12675-risk"
                )["acknowledged"]
            )


if __name__ == "__main__":
    unittest.main()
