import os
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Any, Protocol
from urllib.parse import urlparse

from storage import LocalJSONAlertStore


TABLE_NAMES = {
    "trains": "Trains",
    "alerts": "Alerts",
    "scenarios": "ScenarioHistory",
    "recommendations": "Recommendations",
}
TABLE_ENV_NAMES = {
    "trains": "FOG_MODE_TRAINS_TABLE",
    "alerts": "FOG_MODE_ALERTS_TABLE",
    "scenarios": "FOG_MODE_SCENARIO_HISTORY_TABLE",
    "recommendations": "FOG_MODE_RECOMMENDATIONS_TABLE",
}


class Repository(Protocol):
    def save_trains(self, trains: list[dict[str, object]]) -> list[dict[str, object]]:
        ...

    def list_trains(self) -> list[dict[str, object]]:
        ...

    def delete_train(self, train_id: str) -> bool:
        ...

    def update_active(
        self, alerts: list[dict[str, object]]
    ) -> list[dict[str, object]]:
        ...

    def list_alerts(self) -> list[dict[str, object]]:
        ...

    def acknowledge(self, alert_id: str) -> dict[str, object] | None:
        ...

    def save_scenario(self, scenario: dict[str, object]) -> None:
        ...

    def list_scenarios(self) -> list[dict[str, object]]:
        ...

    def save_recommendations(
        self, recommendations: list[dict[str, object]]
    ) -> None:
        ...

    def list_recommendations(self) -> list[dict[str, object]]:
        ...

    def status(self) -> dict[str, object]:
        ...


class LocalFileRepository:
    def __init__(self, data_dir: Path | None = None):
        configured_dir = os.getenv("FOG_MODE_DATA_DIR")
        self.data_dir = data_dir or (
            Path(configured_dir)
            if configured_dir
            else Path(__file__).resolve().parents[1] / "data"
        )
        alert_path = Path(
            os.getenv("FOG_MODE_ALERT_STORE_PATH", str(self.data_dir / "alerts.json"))
        )
        self._alerts = LocalJSONAlertStore(alert_path)
        self._lock = Lock()

    def save_trains(self, trains: list[dict[str, object]]) -> list[dict[str, object]]:
        with self._lock:
            records = self._read_records("trains.json")
            by_id = {str(record["train_id"]): record for record in records}
            for train in trains:
                record = dict(train)
                assessment = record.get("risk_assessment")
                if isinstance(assessment, dict):
                    record["risk_score"] = assessment.get("risk_score")
                record["status"] = record.get(
                    "operational_status", record.get("status", "UNKNOWN")
                )
                by_id[str(record["train_id"])] = record
            self._write_records("trains.json", list(by_id.values()))
            return self._sort(by_id.values(), "train_id")

    def list_trains(self) -> list[dict[str, object]]:
        with self._lock:
            return self._sort(self._read_records("trains.json"), "train_id")

    def delete_train(self, train_id: str) -> bool:
        with self._lock:
            records = self._read_records("trains.json")
            retained = [
                record for record in records if str(record.get("train_id")) != train_id
            ]
            if len(retained) == len(records):
                return False
            self._write_records("trains.json", retained)
            return True

    def update_active(
        self, alerts: list[dict[str, object]]
    ) -> list[dict[str, object]]:
        return self._alerts.update_active(alerts)

    def list_alerts(self) -> list[dict[str, object]]:
        return self._alerts.list_alerts()

    def acknowledge(self, alert_id: str) -> dict[str, object] | None:
        return self._alerts.acknowledge(alert_id)

    def save_scenario(self, scenario: dict[str, object]) -> None:
        with self._lock:
            records = self._read_records("scenario_history.json")
            by_id = {str(record["scenario_id"]): record for record in records}
            by_id[str(scenario["scenario_id"])] = dict(scenario)
            self._write_records("scenario_history.json", list(by_id.values()))

    def list_scenarios(self) -> list[dict[str, object]]:
        with self._lock:
            return self._sort(
                self._read_records("scenario_history.json"), "timestamp", reverse=True
            )

    def save_recommendations(
        self, recommendations: list[dict[str, object]]
    ) -> None:
        with self._lock:
            records = self._read_records("recommendations.json")
            by_id = {
                str(record["recommendation_id"]): record for record in records
            }
            for recommendation in recommendations:
                by_id[str(recommendation["recommendation_id"])] = dict(recommendation)
            self._write_records("recommendations.json", list(by_id.values()))

    def list_recommendations(self) -> list[dict[str, object]]:
        with self._lock:
            return self._sort(
                self._read_records("recommendations.json"), "timestamp", reverse=True
            )

    def status(self) -> dict[str, object]:
        return {
            "mode": "LOCAL MODE",
            "storage_backend": "local-file",
            "aws_configured": False,
            "aws_connected": False,
            "storage_connected": True,
        }

    def _read_records(self, filename: str) -> list[dict[str, object]]:
        path = self.data_dir / filename
        if not path.exists():
            return []
        import json

        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, list) or not all(
            isinstance(record, dict) for record in payload
        ):
            raise ValueError(f"Stored records at {path} must be a JSON list of objects")
        return payload

    def _write_records(self, filename: str, records: list[dict[str, object]]) -> None:
        import json

        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / filename
        temporary_path = path.with_suffix(f"{path.suffix}.tmp")
        temporary_path.write_text(
            json.dumps(records, indent=2, sort_keys=True), encoding="utf-8"
        )
        temporary_path.replace(path)

    @staticmethod
    def _sort(
        records: Any, field: str, reverse: bool = False
    ) -> list[dict[str, object]]:
        return sorted(
            (dict(record) for record in records),
            key=lambda record: str(record.get(field, "")),
            reverse=reverse,
        )


class DynamoDBRepository:
    def __init__(
        self,
        resource: Any,
        mode: str,
        endpoint_url: str | None,
        table_names: dict[str, str] | None = None,
    ):
        self.mode = mode
        self.endpoint_url = endpoint_url
        names = table_names or {
            key: os.getenv(TABLE_ENV_NAMES[key], value)
            for key, value in TABLE_NAMES.items()
        }
        self._tables = {
            key: resource.Table(name)
            for key, name in names.items()
        }
        self._connected = False

    def save_trains(self, trains: list[dict[str, object]]) -> list[dict[str, object]]:
        for train in trains:
            item = dict(train)
            assessment = item.get("risk_assessment")
            if isinstance(assessment, dict):
                item["risk_score"] = assessment.get("risk_score")
            item["status"] = item.get(
                "operational_status", item.get("status", "UNKNOWN")
            )
            self._put("trains", item)
        return self.list_trains()

    def list_trains(self) -> list[dict[str, object]]:
        return self._scan("trains", "train_id")

    def delete_train(self, train_id: str) -> bool:
        response = self._tables["trains"].delete_item(
            Key={"train_id": train_id},
            ReturnValues="ALL_OLD",
        )
        self._connected = True
        return bool(response.get("Attributes"))

    def update_active(
        self, alerts: list[dict[str, object]]
    ) -> list[dict[str, object]]:
        records = self.list_alerts()
        by_id = {
            str(record.get("id", record.get("alert_id"))): record for record in records
        }
        current_ids = set()

        for alert in alerts:
            alert_id = str(alert["id"])
            current_ids.add(alert_id)
            existing = by_id.get(alert_id)
            if existing:
                item = dict(existing)
                was_acknowledged = item.get("acknowledged", False)
                acknowledged_at = item.get("acknowledged_at")
                item.update(alert)
                item["acknowledged"] = was_acknowledged
                item["acknowledged_at"] = acknowledged_at
                item["active"] = True
                item["last_seen"] = alert["timestamp"]
            else:
                item = {
                    **alert,
                    "created_at": alert["timestamp"],
                    "last_seen": alert["timestamp"],
                    "acknowledged": False,
                    "acknowledged_at": None,
                    "active": True,
                }
            item["alert_id"] = alert_id
            self._put("alerts", item)
            by_id[alert_id] = item

        for alert_id, item in by_id.items():
            if alert_id not in current_ids and item.get("active"):
                item["active"] = False
                item["alert_id"] = alert_id
                self._put("alerts", item)
        return self._sort(by_id.values(), "last_seen", reverse=True)

    def list_alerts(self) -> list[dict[str, object]]:
        return self._scan("alerts", "last_seen", reverse=True)

    def acknowledge(self, alert_id: str) -> dict[str, object] | None:
        table = self._tables["alerts"]
        response = table.get_item(Key={"alert_id": alert_id})
        item = response.get("Item")
        if item is None:
            return None
        item = _from_dynamodb(item)
        item["id"] = alert_id
        from datetime import datetime, timezone

        item["acknowledged"] = True
        item["acknowledged_at"] = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        )
        self._put("alerts", item)
        return item

    def save_scenario(self, scenario: dict[str, object]) -> None:
        self._put("scenarios", scenario)

    def list_scenarios(self) -> list[dict[str, object]]:
        return self._scan("scenarios", "timestamp", reverse=True)

    def save_recommendations(
        self, recommendations: list[dict[str, object]]
    ) -> None:
        for recommendation in recommendations:
            self._put("recommendations", recommendation)

    def list_recommendations(self) -> list[dict[str, object]]:
        return self._scan("recommendations", "timestamp", reverse=True)

    def status(self) -> dict[str, object]:
        is_aws = self.mode == "aws"
        connected = is_aws and self._connected
        return {
            "mode": (
                "AWS CONNECTED"
                if connected
                else "AWS CONFIGURED"
                if is_aws
                else "LOCAL MODE"
            ),
            "storage_backend": "dynamodb-aws" if is_aws else "dynamodb-local",
            "aws_configured": is_aws,
            "aws_connected": connected,
            "storage_connected": self._connected,
        }

    def _put(self, table_name: str, item: dict[str, object]) -> None:
        self._tables[table_name].put_item(Item=_to_dynamodb(item))
        self._connected = True

    def _scan(
        self, table_name: str, sort_field: str, reverse: bool = False
    ) -> list[dict[str, object]]:
        table = self._tables[table_name]
        records = []
        scan_args: dict[str, object] = {}
        while True:
            response = table.scan(**scan_args)
            records.extend(_from_dynamodb(item) for item in response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            scan_args["ExclusiveStartKey"] = last_key
        self._connected = True
        return self._sort(records, sort_field, reverse=reverse)

    @staticmethod
    def _sort(
        records: Any, field: str, reverse: bool = False
    ) -> list[dict[str, object]]:
        return sorted(
            (dict(record) for record in records),
            key=lambda record: str(record.get(field, "")),
            reverse=reverse,
        )


def _to_dynamodb(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: _to_dynamodb(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_dynamodb(item) for item in value]
    return value


def _from_dynamodb(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _from_dynamodb(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb(item) for item in value]
    return value


_repository: Repository | None = None
_repository_lock = Lock()


def get_repository() -> Repository:
    global _repository
    if _repository is not None:
        return _repository
    with _repository_lock:
        if _repository is None:
            _repository = _create_repository()
    return _repository


def _create_repository() -> Repository:
    backend = os.getenv("FOG_MODE_STORAGE_BACKEND", "file").strip().lower()
    if backend in {"file", "json"}:
        return LocalFileRepository()
    if backend != "dynamodb":
        raise ValueError("FOG_MODE_STORAGE_BACKEND must be 'file' or 'dynamodb'")

    mode = os.getenv("FOG_MODE_DYNAMODB_MODE", "local").strip().lower()
    if mode not in {"local", "aws"}:
        raise ValueError("FOG_MODE_DYNAMODB_MODE must be 'local' or 'aws'")
    endpoint_url = os.getenv("FOG_MODE_DYNAMODB_ENDPOINT_URL")
    if mode == "local":
        endpoint_url = endpoint_url or "http://127.0.0.1:8001"
        hostname = urlparse(endpoint_url).hostname
        if hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("local DynamoDB endpoint must use a loopback host")
    elif endpoint_url and urlparse(endpoint_url).hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise ValueError("AWS mode cannot use a local DynamoDB endpoint")
    elif mode == "aws" and endpoint_url:
        hostname = urlparse(endpoint_url).hostname or ""
        if not hostname.endswith(".amazonaws.com"):
            raise ValueError("AWS mode endpoint must be an AWS DynamoDB endpoint")

    try:
        import boto3
    except ImportError as error:
        raise RuntimeError(
            "DynamoDB storage requires boto3; install backend/requirements.txt"
        ) from error

    region = os.getenv("AWS_DEFAULT_REGION", os.getenv("AWS_REGION", "us-east-1"))
    resource_options: dict[str, object] = {
        "region_name": region,
        "endpoint_url": endpoint_url,
    }
    if mode == "local":
        resource_options["aws_access_key_id"] = "local"
        resource_options["aws_secret_access_key"] = "local"
    resource = boto3.resource("dynamodb", **resource_options)
    return DynamoDBRepository(resource, mode, endpoint_url)
