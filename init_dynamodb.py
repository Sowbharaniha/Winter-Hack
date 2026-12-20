import os
from urllib.parse import urlparse


TABLE_DEFINITIONS = [
    {
        "TableName": "Trains",
        "KeySchema": [{"AttributeName": "train_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "train_id", "AttributeType": "S"},
            {"AttributeName": "status", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "StatusIndex",
                "KeySchema": [
                    {"AttributeName": "status", "KeyType": "HASH"},
                    {"AttributeName": "train_id", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": "Alerts",
        "KeySchema": [{"AttributeName": "alert_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "alert_id", "AttributeType": "S"},
            {"AttributeName": "train_id", "AttributeType": "S"},
            {"AttributeName": "timestamp", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "TrainTimestampIndex",
                "KeySchema": [
                    {"AttributeName": "train_id", "KeyType": "HASH"},
                    {"AttributeName": "timestamp", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": "ScenarioHistory",
        "KeySchema": [{"AttributeName": "scenario_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "scenario_id", "AttributeType": "S"},
            {"AttributeName": "scenario_name", "AttributeType": "S"},
            {"AttributeName": "timestamp", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "ScenarioTimestampIndex",
                "KeySchema": [
                    {"AttributeName": "scenario_name", "KeyType": "HASH"},
                    {"AttributeName": "timestamp", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": "Recommendations",
        "KeySchema": [
            {"AttributeName": "recommendation_id", "KeyType": "HASH"}
        ],
        "AttributeDefinitions": [
            {"AttributeName": "recommendation_id", "AttributeType": "S"},
            {"AttributeName": "train_id", "AttributeType": "S"},
            {"AttributeName": "timestamp", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "TrainTimestampIndex",
                "KeySchema": [
                    {"AttributeName": "train_id", "KeyType": "HASH"},
                    {"AttributeName": "timestamp", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
]


def create_tables(endpoint_url: str | None = None) -> list[str]:
    endpoint = endpoint_url or os.getenv(
        "FOG_MODE_DYNAMODB_ENDPOINT_URL", "http://127.0.0.1:8001"
    )
    if urlparse(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("This initializer is restricted to local DynamoDB endpoints")

    try:
        import boto3
    except ImportError as error:
        raise RuntimeError(
            "DynamoDB initialization requires boto3; install backend/requirements.txt"
        ) from error

    client = boto3.client(
        "dynamodb",
        endpoint_url=endpoint,
        region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id="local",
        aws_secret_access_key="local",
    )
    existing = set(client.list_tables().get("TableNames", []))
    created = []
    for definition in TABLE_DEFINITIONS:
        table_name = definition["TableName"]
        if table_name in existing:
            continue
        client.create_table(
            **definition,
            BillingMode="PAY_PER_REQUEST",
        )
        client.get_waiter("table_exists").wait(TableName=table_name)
        created.append(table_name)
    return created


if __name__ == "__main__":
    for table in create_tables():
        print(f"Created {table}")
    print("Local DynamoDB tables are ready.")
