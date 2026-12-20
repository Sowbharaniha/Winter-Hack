import json
import os
import re
from pathlib import Path
from typing import Any
from typing import Protocol


class ReportStorage(Protocol):
    def save(self, report_id: str, report: dict[str, object]) -> str | Path:
        ...

    def load(self, report_id: str) -> dict[str, object] | None:
        ...


class LocalFileReportStorage:
    def __init__(self, directory: Path | None = None):
        configured_dir = os.getenv("FOG_MODE_REPORT_DIR")
        self.directory = directory or (
            Path(configured_dir)
            if configured_dir
            else Path(__file__).resolve().parents[1] / "data" / "reports"
        )

    def save(self, report_id: str, report: dict[str, object]) -> Path:
        path = self._path(report_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
        )
        temporary_path.replace(path)
        return path

    def load(self, report_id: str) -> dict[str, object] | None:
        path = self._path(report_id)
        if not path.exists():
            return None
        report = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise ValueError(f"Report at {path} must contain a JSON object")
        return report

    def _path(self, report_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", report_id):
            raise ValueError(
                "report_id must contain only letters, numbers, '.', '_' or '-'"
            )
        return self.directory / f"{report_id}.json"


class S3ReportStorage:
    def __init__(self, bucket: str, client: Any = None):
        if not bucket:
            raise ValueError("FOG_MODE_REPORT_BUCKET is required for S3 report storage")
        if client is None:
            try:
                import boto3
            except ImportError as error:
                raise RuntimeError(
                    "S3 report storage requires boto3; install backend/requirements.txt"
                ) from error
            client = boto3.client("s3")
        self.bucket = bucket
        self.client = client

    def save(self, report_id: str, report: dict[str, object]) -> str:
        key = self._key(report_id)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=json.dumps(report, sort_keys=True).encode("utf-8"),
            ContentType="application/json",
        )
        return f"s3://{self.bucket}/{key}"

    def load(self, report_id: str) -> dict[str, object] | None:
        response = self.client.get_object(Bucket=self.bucket, Key=self._key(report_id))
        report = json.loads(response["Body"].read().decode("utf-8"))
        if not isinstance(report, dict):
            raise ValueError(f"S3 report {report_id} must contain a JSON object")
        return report

    def _key(self, report_id: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", report_id):
            raise ValueError(
                "report_id must contain only letters, numbers, '.', '_' or '-'"
            )
        return f"reports/{report_id}.json"


def get_report_storage() -> ReportStorage:
    backend = os.getenv("FOG_MODE_REPORT_STORAGE_BACKEND", "file").strip().lower()
    if backend == "file":
        return LocalFileReportStorage()
    if backend == "s3":
        return S3ReportStorage(os.getenv("FOG_MODE_REPORT_BUCKET", ""))
    raise ValueError("FOG_MODE_REPORT_STORAGE_BACKEND must be 'file' or 's3'")
