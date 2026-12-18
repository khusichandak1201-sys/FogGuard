"""Lambda entry points: ingest_update and evaluate_connection."""
from __future__ import annotations

import json
import time

from . import engine, runtime

MAX_HISTORY = 6
MAX_LOG = 100


def _body(event):
    b = event.get("body", event)
    return json.loads(b) if isinstance(b, str) else b


def _resp(code, obj):
    return {"statusCode": code, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(obj)}


def ingest_update(event, context=None):
    """Accepts patchy updates. Late/out-of-order pings are kept in history but
    never overwrite a newer reading."""
    rt = runtime.current()
    p = _body(event)
    trip_id = p.get("trip_id")
    if not trip_id:
        return _resp(400, {"error": "trip_id required"})
    now = engine.ts(p["now"]) if "now" in p else time.time()

    doc = rt.store.get(trip_id)
    if "trip" in p:
        doc = {"trip": p["trip"], "telemetry": None, "state": engine.new_state(),
               "assessment": None, "decisions": [], "alerts": []}
    elif doc is None:
        return _resp(404, {"error": "unknown trip_id; send 'trip' with the first update"})

    accepted = None
    if "delay_s" in p:
        reported = engine.ts(p.get("reported_at", now))
        tele = doc["telemetry"] or {"history": []}
        tele["history"] = sorted(set(tele["history"] + [reported]))[-MAX_HISTORY:]
        h = tele["history"]
        tele["avg_gap_s"] = (h[-1] - h[0]) / (len(h) - 1) if len(h) > 1 else 0.0
        accepted = tele.get("reported_at") is None or reported >= engine.ts(tele["reported_at"])
        if accepted:
            tele.update(delay_s=float(p["delay_s"]), reported_at=reported,
                        platform=p.get("platform", tele.get("platform")))
        doc["telemetry"] = tele
    rt.store.put(trip_id, doc)

    detail = {"trip_id": trip_id}
    if "now" in p:
        detail["now"] = now
    rt.bus.emit("TelemetryUpdated", detail)
    return _resp(200, {"trip_id": trip_id, "accepted": accepted})


def evaluate_connection(event, context=None):
    """Triggered by EventBridge (telemetry event or 1-minute tick)."""
    rt = runtime.current()
    detail = event.get("detail") or {}
    now = engine.ts(detail["now"]) if "now" in detail else time.time()
    ids = [detail["trip_id"]] if detail.get("trip_id") else rt.store.list_ids()
    results = [r for r in (_evaluate(rt, i, now) for i in ids) if r]
    return {"evaluated": results}


def _evaluate(rt, trip_id, now):
    doc = rt.store.get(trip_id)
    if not doc:
        return None
    trip = doc["trip"]
    a = engine.assess(trip, doc["telemetry"], now)
    a["backups"] = engine.recommend_backups(trip, a)
    d = engine.decide(doc["state"], a, now)
    doc["state"], doc["assessment"] = d["state"], a

    if d["alert"]:
        k = d["alert"]["kind"]
        subject = (f"FogGuard: connection at {trip['station']} looks clear again" if k == "ALL_CLEAR"
                   else f"FogGuard: {a['level'].replace('_', ' ')} for your {trip['station']} connection")
        best = a["backups"][0] if a["backups"] else None
        alert = {**d["alert"], "trip_id": trip_id, "at": engine.iso(now), "subject": subject,
                 "message": a["why"], "confidence": a["conf"], "p_make": a["p_make"],
                 "eta": a["eta"], "platform_changed": a["platform_changed"],
                 "backups": a["backups"]}
        if best and k == "RISK":
            alert["message"] += f". Next option: {best['id']} at {best['dep'][11:16]} (platform {best['platform']})"
        rt.notifier.publish(alert)
        doc["alerts"].append(alert)

    doc["decisions"].append({
        "at": engine.iso(now), "now": now, "observed": a["level"], "level": d["state"]["level"],
        "conf": a["conf"], "p_make": a["p_make"], "reason": d["reason"], "alerted": bool(d["alert"])})
    doc["decisions"] = doc["decisions"][-MAX_LOG:]
    rt.store.put(trip_id, doc)
    return {"trip_id": trip_id, "level": d["state"]["level"], "alerted": bool(d["alert"]),
            "reason": d["reason"]}
