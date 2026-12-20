import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Protocol


class AlertStore(Protocol):
    def update_active(self, alerts: list[dict[str, object]]) -> list[dict[str, object]]:
        ...

    def list_alerts(self) -> list[dict[str, object]]:
        ...

    def acknowledge(self, alert_id: str) -> dict[str, object] | None:
        ...


class LocalJSONAlertStore:
    def __init__(self, path: Path | None = None):
        configured_path = os.getenv("FOG_MODE_ALERT_STORE_PATH")
        self.path = path or (
            Path(configured_path)
            if configured_path
            else Path(__file__).resolve().parents[1] / "data" / "alerts.json"
        )
        self._lock = Lock()

    def update_active(self, alerts: list[dict[str, object]]) -> list[dict[str, object]]:
        with self._lock:
            records = self._read()
            by_id = {record["id"]: record for record in records}
            current_ids = set()

            for alert in alerts:
                alert_id = str(alert["id"])
                current_ids.add(alert_id)
                existing = by_id.get(alert_id)
                if existing:
                    was_acknowledged = existing.get("acknowledged", False)
                    acknowledged_at = existing.get("acknowledged_at")
                    existing.update(alert)
                    existing["acknowledged"] = was_acknowledged
                    existing["acknowledged_at"] = acknowledged_at
                    existing["active"] = True
                    existing["last_seen"] = alert["timestamp"]
                else:
                    record = {
                        **alert,
                        "created_at": alert["timestamp"],
                        "last_seen": alert["timestamp"],
                        "acknowledged": False,
                        "acknowledged_at": None,
                        "active": True,
                    }
                    records.append(record)
                    by_id[alert_id] = record

            for record in records:
                if record["id"] not in current_ids:
                    record["active"] = False

            self._write(records)
            return self._sort(records)

    def list_alerts(self) -> list[dict[str, object]]:
        with self._lock:
            return self._sort(self._read())

    def acknowledge(self, alert_id: str) -> dict[str, object] | None:
        with self._lock:
            records = self._read()
            for record in records:
                if record["id"] == alert_id:
                    record["acknowledged"] = True
                    record["acknowledged_at"] = datetime.now(
                        timezone.utc
                    ).isoformat(timespec="seconds")
                    self._write(records)
                    return dict(record)
            return None

    def _read(self) -> list[dict[str, object]]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ValueError(f"Alert history at {self.path} must contain a JSON list")
        return data

    def _write(self, records: list[dict[str, object]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        temporary_path.write_text(
            json.dumps(records, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary_path.replace(self.path)

    @staticmethod
    def _sort(records: list[dict[str, object]]) -> list[dict[str, object]]:
        return sorted(
            (dict(record) for record in records),
            key=lambda record: str(record.get("last_seen", "")),
            reverse=True,
        )
