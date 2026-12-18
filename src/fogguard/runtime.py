"""Pluggable backends: in-memory (offline demo/tests) or real AWS (boto3)."""
from __future__ import annotations

import json
import os


class MemoryStore:
    def __init__(self):
        self.items: dict[str, dict] = {}

    def get(self, trip_id):
        d = self.items.get(trip_id)
        return json.loads(json.dumps(d)) if d else None

    def put(self, trip_id, doc):
        self.items[trip_id] = json.loads(json.dumps(doc))

    def list_ids(self):
        return list(self.items)


class DynamoStore:
    """One item per trip: {trip_id, doc: <json string>} (avoids Decimal issues)."""

    def __init__(self, table_name):
        import boto3
        self.table = boto3.resource("dynamodb").Table(table_name)

    def get(self, trip_id):
        item = self.table.get_item(Key={"trip_id": trip_id}).get("Item")
        return json.loads(item["doc"]) if item else None

    def put(self, trip_id, doc):
        self.table.put_item(Item={"trip_id": trip_id, "doc": json.dumps(doc)})

    def list_ids(self):
        resp = self.table.scan(ProjectionExpression="trip_id")
        return [i["trip_id"] for i in resp.get("Items", [])]


class LocalBus:
    """Synchronous stand-in for EventBridge."""

    def __init__(self):
        self.events: list[dict] = []

    def emit(self, detail_type, detail):
        self.events.append({"detail-type": detail_type, "detail": detail})
        from . import handlers
        handlers.evaluate_connection({"detail-type": detail_type, "detail": detail})


class EventBridgeBus:
    def __init__(self, bus_name):
        import boto3
        self.client, self.bus = boto3.client("events"), bus_name

    def emit(self, detail_type, detail):
        self.client.put_events(Entries=[{
            "Source": "fogguard.ingest", "DetailType": detail_type,
            "Detail": json.dumps(detail), "EventBusName": self.bus}])


class LocalNotifier:
    def __init__(self):
        self.log: list[dict] = []

    def publish(self, alert):
        self.log.append(alert)


class SnsNotifier:
    def __init__(self, topic_arn):
        import boto3
        self.client, self.arn = boto3.client("sns"), topic_arn

    def publish(self, alert):
        self.client.publish(TopicArn=self.arn, Subject=alert["subject"][:100],
                            Message=json.dumps(alert))


class Runtime:
    def __init__(self, store, bus, notifier):
        self.store, self.bus, self.notifier = store, bus, notifier


_rt: Runtime | None = None


def use_local() -> Runtime:
    global _rt
    _rt = Runtime(MemoryStore(), LocalBus(), LocalNotifier())
    return _rt


def current() -> Runtime:
    global _rt
    if _rt is None:
        if os.environ.get("FOGGUARD_TABLE"):
            _rt = Runtime(DynamoStore(os.environ["FOGGUARD_TABLE"]),
                          EventBridgeBus(os.environ["FOGGUARD_BUS"]),
                          SnsNotifier(os.environ["FOGGUARD_TOPIC_ARN"]))
        else:
            use_local()
    return _rt
