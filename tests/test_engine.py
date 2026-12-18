from fogguard import engine
from fogguard.engine import DEFAULT, assess, confidence, decide, new_state, recommend_backups, ts

T1, T2 = ts("2026-12-18T08:30:00+00:00"), ts("2026-12-18T08:42:00+00:00")
TRIP = {"station": "Reading", "destination": "Bristol Temple Meads", "leg1_arr": T1, "leg2_dep": T2,
        "leg1_platform": "3", "leg2_service": "GW102", "buffer_s": 300}


def tele(delay, age=0, **kw):
    return {"delay_s": delay, "reported_at": T1 - 600 - age, "avg_gap_s": 0, **kw}


def at(delay, age=0, **kw):
    return assess(TRIP, tele(delay, age, **kw), T1 - 600)


def test_confidence_decays_monotonically():
    vals = [confidence(a) for a in (0, 60, 300, 900, 3600)]
    assert vals[0] == 1.0 and vals == sorted(vals, reverse=True) and vals[-1] < 0.01
    assert confidence(None) == 0.0


def test_patchy_history_lowers_confidence():
    assert confidence(60, avg_gap_s=900) < confidence(60, avg_gap_s=60)


def test_levels_for_fresh_data():
    assert at(0)["level"] == "SAFE"
    assert at(380)["level"] == "WATCH"
    assert at(480)["level"] == "AT_RISK"
    assert at(900)["level"] == "MISSED"


def test_staleness_widens_uncertainty_without_changing_delay():
    fresh, stale = at(180), at(180, age=900)
    assert fresh["level"] == "SAFE" and stale["level"] in ("WATCH", "AT_RISK")
    assert stale["conf"] < fresh["conf"] and stale["sigma_s"] > fresh["sigma_s"]


def test_platform_change_consumes_buffer():
    assert at(240, platform="3")["level"] == "SAFE"
    changed = at(240, platform="1")
    assert changed["platform_changed"] and changed["slack_s"] == at(240)["slack_s"] - 150
    assert RANK(changed["level"]) > RANK("SAFE")


def RANK(x):
    return engine.RANK[x]


def test_no_telemetry_is_zero_confidence():
    a = assess(TRIP, None, T1 - 600)
    assert a["conf"] == 0.0 and a["level"] in ("SAFE", "WATCH")


def test_departure_passed_is_certain_miss():
    a = assess(TRIP, tele(0), T2 + 1)
    assert a["level"] == "MISSED" and a["certain"]


def run(levels_by_time, conf=1.0):
    """levels_by_time: [(now, level)] -> list of alert dicts (None if none)."""
    st, out = new_state(), []
    for now, lvl in levels_by_time:
        d = decide(st, {"level": lvl, "conf": conf, "certain": False}, now)
        st = d["state"]
        out.append(d["alert"])
    return out, st


def test_hysteresis_ignores_flapping():
    seq = [(i * 60, "AT_RISK" if i % 2 else "SAFE") for i in range(12)]
    alerts, st = run(seq)
    assert not any(alerts) and st["level"] == "SAFE"


def test_sustained_risk_alerts_once_then_recovery_sends_all_clear():
    seq = [(0, "SAFE"), (60, "AT_RISK"), (120, "AT_RISK"), (180, "AT_RISK"), (240, "AT_RISK")]
    alerts, st = run(seq)
    assert [a and a["level"] for a in alerts] == [None, None, None, "AT_RISK", None]
    alerts2, _ = run(seq + [(300, "SAFE"), (360, "SAFE"), (420, "SAFE")])
    assert [a["kind"] for a in alerts2 if a][-1] == "ALL_CLEAR"


def test_missed_escalates_immediately_and_bypasses_cooldown():
    seq = [(0, "AT_RISK"), (100, "AT_RISK"), (130, "MISSED")]
    alerts, _ = run(seq)
    assert alerts[1]["level"] == "AT_RISK" and alerts[2]["level"] == "MISSED"


def test_stale_telemetry_suppresses_risk_alert_but_not_certain_miss():
    alerts, _ = run([(0, "AT_RISK"), (120, "AT_RISK")], conf=0.1)
    assert not any(alerts)
    d = decide(None, {"level": "MISSED", "conf": 0.0, "certain": True}, 10)
    assert d["alert"]["level"] == "MISSED"


def test_watch_never_alerts():
    alerts, _ = run([(0, "WATCH"), (200, "WATCH"), (400, "WATCH")])
    assert not any(alerts)


def test_backups_ranked_and_filtered():
    a = at(900)  # arrives 08:45 + 5 min transfer -> can board from 08:50
    ids = [b["id"] for b in recommend_backups(TRIP, a, limit=5)]
    assert "GW102" not in ids and ids[0] == "GW104" and "GW210" not in ids
    arrs = [b["arr"] for b in recommend_backups(TRIP, a, limit=5)]
    assert arrs == sorted(arrs)


def test_backups_keep_original_when_still_catchable():
    b = recommend_backups(TRIP, at(0), limit=3)
    assert b[0]["id"] == "GW102" and b[0]["original"]
