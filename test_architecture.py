import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from botocore.exceptions import EndpointConnectionError
from conflict_engine import detect_train_conflicts
from fog_engine import assess_train_risk
from handlers import (
    alert_generation,
    decision_recommendation,
    risk_assessment,
    scenario_simulation,
    train_conflict_detection,
)
from models import ScenarioInput
from recommendation_engine import generate_recommendations
from report_storage import LocalFileReportStorage, S3ReportStorage
from repositories import DynamoDBRepository, LocalFileRepository
from scenario_engine import simulate_scenario
from simulator import generate_train_events
from init_dynamodb import create_tables
import app as fastapi_app


class FakeTable:
    def __init__(self, key_name):
        self.key_name = key_name
        self.items = {}

    def put_item(self, Item):
        self.items[str(Item[self.key_name])] = dict(Item)

    def scan(self, **kwargs):
        return {"Items": list(self.items.values())}

    def get_item(self, Key):
        item = self.items.get(str(Key[self.key_name]))
        return {"Item": dict(item)} if item else {}

    def delete_item(self, Key, ReturnValues):
        item = self.items.pop(str(Key[self.key_name]), None)
        return {"Attributes": item} if item and ReturnValues == "ALL_OLD" else {}


class FakeDynamoResource:
    def __init__(self):
        key_names = {
            "Trains": "train_id",
            "Alerts": "alert_id",
            "ScenarioHistory": "scenario_id",
            "Recommendations": "recommendation_id",
        }
        self.tables = {name: FakeTable(key) for name, key in key_names.items()}

    def Table(self, name):
        return self.tables[name]


class FakeDynamoClient:
    def __init__(self):
        self.table_names = set()

    def list_tables(self):
        return {"TableNames": sorted(self.table_names)}

    def create_table(self, **definition):
        self.table_names.add(definition["TableName"])

    def get_waiter(self, name):
        return SimpleNamespace(wait=lambda **kwargs: None)


class FakeS3Client:
    def __init__(self):
        self.objects = {}

    def put_object(self, **parameters):
        self.objects[(parameters["Bucket"], parameters["Key"])] = parameters["Body"]

    def get_object(self, **parameters):
        from io import BytesIO

        return {
            "Body": BytesIO(
                self.objects[(parameters["Bucket"], parameters["Key"])]
            )
        }


class LocalArchitectureTests(unittest.TestCase):
    def test_conflicts_find_platform_buffer_and_shared_route_movements(self):
        eta = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)
        route = ["Alpha", "Bravo", "Charlie"]
        trains = [
            {
                "train_id": "T1",
                "location": "Alpha",
                "route_stops": route,
                "schedule_buffer_minutes": 2,
                "platform_number": 4,
                "estimated_arrival": eta.isoformat(),
            },
            {
                "train_id": "T2",
                "location": "Alpha",
                "route_stops": route,
                "schedule_buffer_minutes": 8,
                "platform_number": 4,
                "estimated_arrival": (eta + timedelta(minutes=5)).isoformat(),
            },
        ]

        conflicts = detect_train_conflicts(trains)
        conflict_types = {conflict["conflict_type"] for conflict in conflicts}

        self.assertEqual(
            conflict_types,
            {
                "INSUFFICIENT_BUFFER",
                "PLATFORM_CONFLICT",
                "POTENTIAL_MOVEMENT_CONFLICT",
            },
        )
        self.assertTrue(all(conflict["severity"] for conflict in conflicts))

    def test_multiple_delayed_arrivals_create_platform_conflict(self):
        eta = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)
        trains = [
            {
                "train_id": "D1",
                "schedule_buffer_minutes": 10,
                "platform_number": 2,
                "scheduled_arrival": (eta - timedelta(minutes=40)).isoformat(),
                "estimated_arrival": eta.isoformat(),
            },
            {
                "train_id": "D2",
                "schedule_buffer_minutes": 10,
                "platform_number": 2,
                "scheduled_arrival": (eta - timedelta(minutes=35)).isoformat(),
                "estimated_arrival": (eta + timedelta(minutes=5)).isoformat(),
            },
        ]

        conflicts = detect_train_conflicts(trains)

        self.assertTrue(
            any(conflict["conflict_type"] == "PLATFORM_CONFLICT" for conflict in conflicts)
        )

    def test_network_assessment_reports_risk_and_contributors(self):
        trains = generate_train_events()
        assessment = train_conflict_detection.handle({"trains": trains})

        self.assertTrue(assessment["ok"])
        network = assessment["data"]["network_assessment"]
        self.assertGreaterEqual(network["network_risk_score"], 0)
        self.assertLessEqual(network["network_risk_score"], 100)
        self.assertTrue(network["main_risk_contributors"])

    def test_scenario_handler_preserves_baseline_train_data(self):
        trains = generate_train_events()
        original = json.loads(json.dumps(trains))
        scenario = ScenarioInput(
            scenario="Extreme Fog",
            fog_intensity=100,
            visibility=70,
            train_speed=90,
            train_delay=35,
            platform_available=False,
            weather_condition="HEAVY_FOG",
            track_condition="RESTRICTED",
        )

        result = scenario_simulation.handle(
            {"trains": trains, "scenario": scenario.model_dump()}
        )

        self.assertTrue(result["ok"])
        self.assertEqual(trains, original)
        self.assertEqual(len(result["data"]["trains"]), len(trains))
        self.assertIn("network_risk_change", result["data"]["network_impact"])
        self.assertIn("scenario_record", result["data"])
        self.assertIn("recommendations", result["data"])
        self.assertIn("train_changes", result["data"])

    def test_scenario_delay_targets_one_train_and_propagates_on_a_copy(self):
        trains = self._scenario_train_pair()
        original = json.loads(json.dumps(trains))
        target_id = trains[0]["train_id"]

        result = simulate_scenario(
            trains,
            ScenarioInput(
                scenario="Targeted delay",
                fog_intensity=0,
                visibility=1200,
                train_speed=50,
                train_delay=30,
                delay_train_id=target_id,
                platform_available=True,
                weather_condition="CLEAR",
                track_condition="NORMAL",
            ).model_dump(),
        )

        self.assertEqual(trains, original)
        self.assertEqual(result["trains"][0]["delay_minutes"], 40)
        self.assertEqual(result["train_changes"][0]["delay_change_minutes"], 30)
        self.assertGreater(result["trains"][1]["delay_minutes"], 0)
        self.assertTrue(result["delay_propagation"])
        self.assertTrue(
            all(item["source_train_id"] == target_id for item in result["delay_propagation"])
        )
        self.assertLessEqual(
            max(item["delay_minutes"] for item in result["delay_propagation"]),
            30,
        )
        self.assertTrue(result["network_impact"]["affected_sections"])
        self.assertTrue(
            all(item["advisory_only"] for item in result["recommendations"])
        )

    def test_priority_train_is_protected_from_propagated_delay(self):
        trains = self._scenario_train_pair()
        priority_id = trains[1]["train_id"]
        result = simulate_scenario(
            trains,
            ScenarioInput(
                scenario="Priority train",
                fog_intensity=0,
                visibility=1200,
                train_speed=50,
                train_delay=30,
                delay_train_id=trains[0]["train_id"],
                priority_train_id=priority_id,
                platform_available=True,
                weather_condition="CLEAR",
                track_condition="NORMAL",
            ).model_dump(),
        )

        prioritized = next(
            train for train in result["trains"] if train["train_id"] == priority_id
        )
        self.assertEqual(prioritized["operational_priority"], "HIGH")
        self.assertEqual(prioritized["delay_minutes"], 0)
        self.assertEqual(result["delay_propagation"], [])
        self.assertEqual(result["priority_train_id"], priority_id)

    def test_scenario_delay_is_additional_when_applied_to_all_trains(self):
        trains = self._scenario_train_pair()
        result = simulate_scenario(
            trains,
            ScenarioInput(
                train_delay=5,
                fog_intensity=0,
                visibility=1200,
                train_speed=50,
                platform_available=True,
                weather_condition="CLEAR",
                track_condition="NORMAL",
            ).model_dump(),
        )

        self.assertEqual(
            [
                train["delay_minutes"] - baseline["delay_minutes"]
                for train, baseline in zip(result["trains"], trains)
            ],
            [5, 5],
        )

    def test_scenario_rejects_unknown_target_or_priority_train(self):
        trains = self._scenario_train_pair()
        scenario = ScenarioInput().model_dump()
        scenario["delay_train_id"] = "UNKNOWN"

        with self.assertRaisesRegex(ValueError, "delay_train_id"):
            simulate_scenario(trains, scenario)

        scenario["delay_train_id"] = None
        scenario["priority_train_id"] = "UNKNOWN"
        with self.assertRaisesRegex(ValueError, "priority_train_id"):
            simulate_scenario(trains, scenario)

    @staticmethod
    def _scenario_train_pair():
        trains = generate_train_events()[:2]
        start = datetime(2026, 12, 20, 10, tzinfo=timezone.utc)
        for index, train in enumerate(trains):
            arrival = start + timedelta(minutes=10 if index == 0 else 40)
            baseline_delay = 10 if index == 0 else 0
            train.update(
                {
                    "location": "Alpha",
                    "destination": "Charlie",
                    "route_stops": ["Alpha", "Bravo", "Charlie"],
                    "scheduled_arrival": arrival.isoformat(),
                    "estimated_arrival": (
                        arrival + timedelta(minutes=baseline_delay)
                    ).isoformat(),
                    "delay_minutes": baseline_delay,
                    "schedule_buffer_minutes": 10,
                    "platform_number": index + 1,
                    "platform_available": True,
                    "visibility": 1200,
                    "fog_intensity": 0,
                    "speed": 50,
                    "weather_condition": "CLEAR",
                    "track_condition": "NORMAL",
                }
            )
            train["risk_assessment"] = assess_train_risk(train)
            train["operational_status"] = train["risk_assessment"]["status"]
        return trains

    def test_all_handlers_return_structured_results(self):
        trains = generate_train_events()
        conflicts = detect_train_conflicts(trains)
        event = trains[0]

        risk = risk_assessment.handle(event)
        conflict = train_conflict_detection.handle({"trains": trains})
        recommendations = decision_recommendation.handle(
            {"trains": trains, "conflicts": conflicts}
        )
        alerts = alert_generation.handle({"trains": trains, "conflicts": conflicts})

        for result in (risk, conflict, recommendations, alerts):
            self.assertTrue(result["ok"])
            self.assertIsInstance(result["data"], dict)

    def test_conflict_recommendations_are_estimates_not_executed_actions(self):
        train = generate_train_events()[0]
        train.update(
            {
                "visibility": 1000,
                "fog_intensity": 0,
                "speed": 50,
                "delay_minutes": 0,
                "schedule_buffer_minutes": 10,
                "platform_available": True,
                "weather_condition": "CLEAR",
                "track_condition": "NORMAL",
                "location": "A",
                "destination": "C",
                "route_stops": ["A", "B", "C"],
            }
        )
        train["risk_assessment"] = assess_train_risk(train)
        other = dict(train)
        other.update(
            {
                "train_id": "TEST-OTHER",
                "location": "X",
                "route_stops": ["X", "Y"],
                "estimated_arrival": (
                    datetime.fromisoformat(train["estimated_arrival"])
                    + timedelta(minutes=10)
                ).isoformat(),
            }
        )
        conflicts = detect_train_conflicts([train, other])

        recommendation = next(
            item
            for item in generate_recommendations([train, other], conflicts)
            if item["train_id"] == train["train_id"]
        )

        self.assertEqual(
            recommendation["recommended_action"],
            "Reassign to a non-conflicting platform",
        )
        self.assertEqual(
            recommendation["risk_before"],
            min(100, train["risk_assessment"]["risk_score"] + 10),
        )
        self.assertIn("explanation", recommendation)
        self.assertEqual(recommendation["new_conflicts"], [])
        self.assertTrue(recommendation["action_simulated_only"])
        self.assertIn("executed", recommendation["expected_impact"].lower())

    def test_lambda_entrypoint_returns_structured_json_and_validation_errors(self):
        event = {
            "visibility": 800,
            "speed": 50,
            "delay_minutes": 0,
            "schedule_buffer_minutes": 10,
            "platform_available": True,
            "weather_condition": "CLEAR",
            "track_condition": "NORMAL",
        }
        successful = risk_assessment.lambda_handler(event)
        invalid = risk_assessment.lambda_handler({"visibility": "bad"})

        self.assertEqual(successful["statusCode"], 200)
        self.assertIn("risk_assessment", json.loads(successful["body"]))
        self.assertEqual(invalid["statusCode"], 422)
        self.assertIn("detail", json.loads(invalid["body"]))

    def test_alert_lambda_reports_malformed_train_records_clearly(self):
        response = alert_generation.lambda_handler(
            {"trains": [{}], "conflicts": []}
        )
        body = json.loads(response["body"])

        self.assertEqual(response["statusCode"], 422)
        self.assertIn("train event is missing required field: train_id", body["detail"])

    def test_dashboard_and_scenario_api_use_persisted_records(self):
        with tempfile.TemporaryDirectory() as directory:
            repository = LocalFileRepository(Path(directory))
            original_get_repository = fastapi_app.get_repository
            fastapi_app.get_repository = lambda: repository
            try:
                dashboard = fastapi_app.get_dashboard_data()
                persisted_dashboard_trains = repository.list_trains()
                scenario = fastapi_app.run_scenario(
                    ScenarioInput(
                        scenario="Normal Conditions",
                        fog_intensity=10,
                        visibility=1600,
                        train_speed=45,
                        train_delay=0,
                        platform_available=True,
                        weather_condition="CLEAR",
                        track_condition="NORMAL",
                    )
                )
            finally:
                fastapi_app.get_repository = original_get_repository

            self.assertEqual(len(repository.list_trains()), 8)
            self.assertEqual(repository.list_trains(), persisted_dashboard_trains)
            self.assertEqual(dashboard["trains"], persisted_dashboard_trains)
            self.assertEqual(dashboard["system"]["mode"], "LOCAL MODE")
            self.assertFalse(dashboard["system"]["aws_connected"])
            self.assertTrue(scenario["scenario_id"])
            self.assertEqual(len(repository.list_scenarios()), 1)
            self.assertTrue(dashboard["network_assessment"]["network_risk_score"] >= 0)

    def test_dynamodb_repository_persists_all_requested_record_types(self):
        resource = FakeDynamoResource()
        repository = DynamoDBRepository(resource, "local", "http://127.0.0.1:8001")
        train = generate_train_events()[0]
        saved_trains = repository.save_trains([train])
        alert = {
            "id": "T1-risk",
            "train_id": "T1",
            "severity": "HIGH",
            "description": "Elevated simulated risk",
            "timestamp": "2026-12-20T10:00:00+00:00",
        }
        repository.update_active([alert])
        acknowledged = repository.acknowledge("T1-risk")
        scenario = {
            "scenario_id": "scenario-1",
            "scenario_name": "Dense Fog",
            "input_conditions": {"visibility": 100},
            "baseline_results": {"network_risk_score": 30},
            "simulated_results": {"network_risk_score": 70},
            "timestamp": "2026-12-20T10:00:00+00:00",
        }
        recommendation = {
            "recommendation_id": "rec-1",
            "train_id": train["train_id"],
            "risk_before": 70,
            "risk_after": 50,
            "recommended_action": "Reduce speed",
            "explanation": "Visibility is low.",
            "timestamp": "2026-12-20T10:00:00+00:00",
        }
        repository.save_scenario(scenario)
        repository.save_recommendations([recommendation])

        self.assertEqual(saved_trains[0]["train_id"], train["train_id"])
        updated_train = dict(train)
        updated_train["speed"] = 12
        repository.save_trains([updated_train])
        updated = next(
            item
            for item in repository.list_trains()
            if item["train_id"] == train["train_id"]
        )
        self.assertEqual(updated["speed"], 12)
        self.assertTrue(repository.delete_train(train["train_id"]))
        self.assertFalse(repository.delete_train(train["train_id"]))
        self.assertFalse(
            any(item["train_id"] == train["train_id"] for item in repository.list_trains())
        )
        self.assertEqual(repository.list_scenarios(), [scenario])
        self.assertEqual(repository.list_recommendations(), [recommendation])
        self.assertTrue(acknowledged["acknowledged"])
        self.assertFalse(repository.status()["aws_connected"])
        self.assertEqual(repository.status()["mode"], "LOCAL MODE")

    def test_file_repository_train_crud_and_duplicate_alerts(self):
        train = generate_train_events()[0]
        with tempfile.TemporaryDirectory() as directory:
            repository = LocalFileRepository(Path(directory))
            repository.save_trains([train])
            self.assertEqual(repository.list_trains()[0]["train_id"], train["train_id"])

            updated_train = dict(train)
            updated_train["speed"] = 12
            repository.save_trains([updated_train])
            self.assertEqual(repository.list_trains()[0]["speed"], 12)
            self.assertTrue(repository.delete_train(train["train_id"]))
            self.assertFalse(repository.delete_train(train["train_id"]))
            self.assertEqual(repository.list_trains(), [])

            alert = {
                "id": "AUDIT-risk",
                "train_id": "AUDIT",
                "severity": "HIGH",
                "message": "Duplicate alert test",
                "timestamp": "2026-12-20T10:00:00+00:00",
            }
            repository.update_active([alert])
            repository.update_active([alert])
            self.assertEqual(len(repository.list_alerts()), 1)

    def test_storage_errors_are_reported_as_service_unavailable(self):
        response = fastapi_app.handle_storage_unavailable(
            None,
            EndpointConnectionError(endpoint_url="http://127.0.0.1:8001"),
        )
        body = json.loads(response.body)
        self.assertEqual(response.status_code, 503)
        self.assertIn("DynamoDB storage is unavailable", body["detail"])

        with patch.object(
            risk_assessment,
            "get_repository",
            side_effect=EndpointConnectionError(
                endpoint_url="http://127.0.0.1:8001"
            ),
        ):
            result = risk_assessment.lambda_handler(
                {
                    "train_id": "AUDIT",
                    "visibility": 800,
                    "speed": 50,
                    "delay_minutes": 0,
                    "schedule_buffer_minutes": 10,
                    "platform_available": True,
                    "weather_condition": "CLEAR",
                    "track_condition": "NORMAL",
                }
            )
        self.assertEqual(result["statusCode"], 503)

    def test_health_reports_degraded_when_storage_is_unavailable(self):
            repository = SimpleNamespace(
                status=lambda: {
                    "mode": "LOCAL MODE",
                    "storage_backend": "dynamodb-local",
                    "aws_configured": False,
                    "aws_connected": False,
                    "storage_connected": False,
                }
            )
            original_get_repository = fastapi_app.get_repository
            fastapi_app.get_repository = lambda: repository
            try:
                response = fastapi_app.health()
            finally:
                fastapi_app.get_repository = original_get_repository

            self.assertEqual(response["status"], "degraded")
            self.assertFalse(response["storage_connected"])

    def test_cloud_status_requires_a_successful_storage_operation(self):
        resource = FakeDynamoResource()
        repository = DynamoDBRepository(resource, "aws", None)
        self.assertEqual(repository.status()["mode"], "AWS CONFIGURED")
        self.assertFalse(repository.status()["aws_connected"])

        repository.save_trains([generate_train_events()[0]])

        self.assertEqual(repository.status()["mode"], "AWS CONNECTED")
        self.assertTrue(repository.status()["aws_connected"])

    def test_dynamodb_table_initializer_is_local_and_idempotent(self):
        client = FakeDynamoClient()
        fake_boto3 = SimpleNamespace(client=lambda *args, **kwargs: client)
        with patch.dict(sys.modules, {"boto3": fake_boto3}):
            created = create_tables("http://127.0.0.1:8001")
            repeated = create_tables("http://127.0.0.1:8001")

        self.assertEqual(
            set(created), {"Trains", "Alerts", "ScenarioHistory", "Recommendations"}
        )
        self.assertEqual(repeated, [])
        with self.assertRaisesRegex(ValueError, "local DynamoDB"):
            create_tables("https://dynamodb.us-east-1.amazonaws.com")

    def test_file_repository_and_report_storage_survive_reopening(self):
        train = generate_train_events()[0]
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "records"
            first = LocalFileRepository(data_dir)
            first.save_trains([train])
            first.save_scenario(
                {
                    "scenario_id": "scenario-2",
                    "scenario_name": "Fog",
                    "timestamp": "2026-12-20T10:00:00+00:00",
                }
            )
            first.save_recommendations(
                [
                    {
                        "recommendation_id": "rec-2",
                        "train_id": train["train_id"],
                        "timestamp": "2026-12-20T10:00:00+00:00",
                    }
                ]
            )
            reopened = LocalFileRepository(data_dir)
            report_store = LocalFileReportStorage(Path(directory) / "reports")
            report_store.save("report-1", {"source": "simulated"})

            self.assertEqual(reopened.list_trains()[0]["train_id"], train["train_id"])
            self.assertEqual(reopened.list_scenarios()[0]["scenario_id"], "scenario-2")
            self.assertEqual(
                reopened.list_recommendations()[0]["recommendation_id"], "rec-2"
            )
            self.assertEqual(report_store.load("report-1"), {"source": "simulated"})

    def test_s3_report_adapter_uses_injected_client_without_cloud_access(self):
        client = FakeS3Client()
        storage = S3ReportStorage("reports-bucket", client)

        object_url = storage.save("sample-1", {"risk": 45})

        self.assertEqual(object_url, "s3://reports-bucket/reports/sample-1.json")
        self.assertEqual(storage.load("sample-1"), {"risk": 45})


if __name__ == "__main__":
    unittest.main()
