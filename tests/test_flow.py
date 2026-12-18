import json

import pytest

from fogguard import handlers
from fogguard.sim import Sim, list_fixtures, load_fixture


@pytest.mark.parametrize("name", list_fixtures())
def test_fixture_alert_sequence(name):
    fx = load_fixture(name)
    state = Sim().replay(fx)
    assert [a["level"] for a in state["sns_log"]] == fx["expect"]["alerts"]


def test_missed_alert_contains_backups():
    state = Sim().replay(load_fixture("true_missed"))
    missed = state["sns_log"][-1]
    assert missed["level"] == "MISSED" and missed["backups"] and "Next option" in missed["message"]


def test_out_of_order_ping_does_not_overwrite_newer_reading():
    s = Sim()
    s.new_trip(load_fixture("on_time")["trip"])
    s.ingest(120)                       # fresh
    s.advance(60)
    r = s.ingest(900, age_s=300)        # delayed delivery of an older reading
    assert r["accepted"] is False
    assert s.state()["telemetry"]["delay_s"] == 120


def test_unknown_trip_and_bad_payload():
    Sim()
    assert handlers.ingest_update({"body": json.dumps({"delay_s": 1})})["statusCode"] == 400
    assert handlers.ingest_update({"trip_id": "nope", "delay_s": 1})["statusCode"] == 404


def test_tick_with_no_trip_id_evaluates_all_trips():
    s = Sim()
    s.new_trip(load_fixture("on_time")["trip"])
    out = handlers.evaluate_connection({"detail": {"now": s.now + 60}})
    assert len(out["evaluated"]) == 1
