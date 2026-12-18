"""Offline simulator: simulated clock + in-memory AWS stand-ins."""
from __future__ import annotations

import json
import os

from . import engine, handlers, runtime

FIXTURE_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "fixtures")


class Sim:
    TRIP_ID = "demo"

    def __init__(self):
        self.rt = runtime.use_local()
        self.now = 0.0
        self.start = 0.0

    def new_trip(self, trip):
        self.start = self.now = engine.ts(trip["leg1_arr"]) - 1800
        handlers.ingest_update({"trip_id": self.TRIP_ID, "trip": trip, "now": self.now})

    def ingest(self, delay_s, platform=None, age_s=0):
        p = {"trip_id": self.TRIP_ID, "delay_s": delay_s, "now": self.now,
             "reported_at": self.now - age_s}
        if platform:
            p["platform"] = platform
        return json.loads(handlers.ingest_update(p)["body"])

    def advance(self, seconds, step=60):
        """Move the clock, firing the 1-minute scheduled tick like EventBridge would."""
        target = self.now + seconds
        while self.now + step <= target:
            self.now += step
            handlers.evaluate_connection({"detail": {"now": self.now}})
        self.now = target

    def state(self):
        doc = self.rt.store.get(self.TRIP_ID) or {}
        return {**doc, "now": self.now, "now_iso": engine.iso(self.now),
                "sns_log": self.rt.notifier.log}

    def replay(self, fixture):
        self.new_trip(fixture["trip"])
        for ev in sorted(fixture["events"], key=lambda e: e["t"]):
            target = self.start + ev["t"]
            if target > self.now:
                self.advance(target - self.now)
            if "delay_s" in ev:
                self.ingest(ev["delay_s"], ev.get("platform"), ev.get("age_s", 0))
        end = self.start + fixture.get("until", 3000)
        if end > self.now:
            self.advance(end - self.now)
        return self.state()


def load_fixture(name):
    with open(os.path.join(FIXTURE_DIR, f"{name}.json")) as f:
        return json.load(f)


def list_fixtures():
    return sorted(f[:-5] for f in os.listdir(FIXTURE_DIR) if f.endswith(".json"))
