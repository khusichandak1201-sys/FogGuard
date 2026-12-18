"""FogGuard risk & confidence engine. Pure functions, stdlib only."""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from datetime import datetime, timezone

LEVELS = ["SAFE", "WATCH", "AT_RISK", "MISSED"]
RANK = {n: i for i, n in enumerate(LEVELS)}


@dataclass(frozen=True)
class Config:
    half_life_s: float = 300.0     # confidence halves every 5 min without an update
    base_sigma_s: float = 60.0     # arrival-time uncertainty with a fresh ping
    sigma_growth: float = 0.5      # extra uncertainty (s) per second of staleness
    platform_change_s: float = 150.0
    min_walk_s: float = 60.0       # absolute fastest possible transfer
    safe_p: float = 0.85
    watch_p: float = 0.50
    min_conf: float = 0.30         # below this, risk alerts are suppressed
    cooldown_s: float = 300.0
    confirm_up_s: float = 90.0     # a worse level must persist this long
    confirm_down_s: float = 120.0  # a better level must persist this long
    patchy_gap_s: float = 120.0    # avg gap between pings above this lowers confidence


DEFAULT = Config()


def ts(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def confidence(age_s, avg_gap_s=0.0, cfg: Config = DEFAULT) -> float:
    """0..1. Decays with telemetry age and with patchy (long-gap) update history."""
    if age_s is None:
        return 0.0
    reliability = 1.0 / (1.0 + max(0.0, (avg_gap_s or 0.0) - cfg.patchy_gap_s) / 300.0)
    return round((0.5 ** (max(0.0, age_s) / cfg.half_life_s)) * reliability, 4)


def assess(trip: dict, tele: dict | None, now: float, cfg: Config = DEFAULT) -> dict:
    """trip: leg1_arr, leg2_dep (ISO/epoch), leg1_platform, buffer_s, ...
    tele: delay_s, reported_at, platform (actual arrival platform), avg_gap_s."""
    t1, t2 = ts(trip["leg1_arr"]), ts(trip["leg2_dep"])
    buffer_s = float(trip.get("buffer_s", 300))
    if tele:
        delay = float(tele["delay_s"])
        age = max(0.0, now - ts(tele["reported_at"]))
        plat = tele.get("platform")
        conf = confidence(age, tele.get("avg_gap_s", 0.0), cfg)
    else:
        delay, age, plat, conf = 0.0, None, None, 0.0

    platform_changed = bool(plat) and str(plat) != str(trip.get("leg1_platform"))
    needed = buffer_s + (cfg.platform_change_s if platform_changed else 0.0)
    eta = t1 + delay
    sigma = cfg.base_sigma_s + cfg.sigma_growth * (3600.0 if age is None else min(age, 3600.0))
    slack = t2 - eta - needed
    p_make = _cdf(slack / sigma)

    certain = now >= t2
    if certain:
        level, why = "MISSED", "scheduled departure of leg 2 has passed"
    elif eta + cfg.min_walk_s >= t2 and conf >= cfg.min_conf:
        level, why = "MISSED", "projected arrival leaves under the minimum walking time"
    elif p_make >= cfg.safe_p:
        level, why = "SAFE", f"{p_make:.0%} chance of making it"
    elif p_make >= cfg.watch_p:
        level, why = "WATCH", f"{p_make:.0%} chance of making it; tight or uncertain"
    else:
        level, why = "AT_RISK", f"only {p_make:.0%} chance of making it"

    return {
        "level": level, "why": why, "certain": certain, "conf": conf,
        "p_make": round(p_make, 4), "slack_s": round(slack), "sigma_s": round(sigma),
        "eta": iso(eta), "eta_ts": eta, "needed_s": needed, "delay_s": delay,
        "age_s": None if age is None else round(age), "platform_changed": platform_changed,
        "now": now,
    }


def new_state() -> dict:
    return {"level": "SAFE", "pending_level": None, "pending_since": None,
            "last_alert_level": None, "last_alert_at": None}


def decide(state: dict | None, a: dict, now: float, cfg: Config = DEFAULT) -> dict:
    """Hysteresis + cooldown. Returns {alert, reason, state}."""
    s = dict(state or new_state())
    obs, cur = a["level"], s["level"]
    notes: list[str] = []

    if obs != cur:
        if s["pending_level"] != obs:
            s["pending_level"], s["pending_since"] = obs, now
        need = 0.0 if obs == "MISSED" else (
            cfg.confirm_up_s if RANK[obs] > RANK[cur] else cfg.confirm_down_s)
        held = now - s["pending_since"]
        if held >= need:
            s["level"], s["pending_level"], s["pending_since"] = obs, None, None
            notes.append(f"level {cur} -> {obs}")
        else:
            notes.append(f"debouncing {obs}: held {held:.0f}s of {need:.0f}s needed")
    else:
        s["pending_level"], s["pending_since"] = None, None

    level = s["level"]
    alert = None
    last_rank = RANK[s["last_alert_level"]] if s["last_alert_level"] else -1

    if level in ("AT_RISK", "MISSED"):
        if RANK[level] <= last_rank:
            notes.append("no alert: already warned at this severity or higher")
        elif a["conf"] < cfg.min_conf and not a["certain"]:
            notes.append(f"no alert: telemetry too stale (confidence {a['conf']:.2f} < {cfg.min_conf})")
        else:
            since = None if s["last_alert_at"] is None else now - s["last_alert_at"]
            if level != "MISSED" and since is not None and since < cfg.cooldown_s:
                notes.append(f"no alert: cooldown, {cfg.cooldown_s - since:.0f}s left")
            else:
                alert = {"kind": "RISK", "level": level}
                s["last_alert_level"], s["last_alert_at"] = level, now
                notes.append(f"ALERT {level}" + (" (escalation bypasses cooldown)" if since is not None and since < cfg.cooldown_s else ""))
    elif level == "SAFE" and s["last_alert_level"]:
        alert = {"kind": "ALL_CLEAR", "level": "SAFE"}
        s["last_alert_level"], s["last_alert_at"] = None, now
        notes.append("ALERT all-clear after earlier warning")
    elif level == "WATCH":
        notes.append("monitoring only: WATCH never alerts")
    else:
        notes.append("safe: nothing to report")

    return {"alert": alert, "reason": "; ".join(notes), "state": s}


# ---------- backups ----------
_SCHEDULE = None


def load_schedule() -> list[dict]:
    global _SCHEDULE
    if _SCHEDULE is None:
        path = os.path.join(os.path.dirname(__file__), "data", "schedule.json")
        with open(path) as f:
            _SCHEDULE = json.load(f)
    return _SCHEDULE


def recommend_backups(trip: dict, a: dict, schedule: list[dict] | None = None, limit: int = 3) -> list[dict]:
    """Ranked services from the transfer station to the destination that the
    traveller can still board, earliest destination arrival first."""
    schedule = load_schedule() if schedule is None else schedule
    board_at = a["eta_ts"] + a["needed_s"]
    orig = next((s for s in schedule if s["id"] == trip.get("leg2_service")), None)
    orig_arr = ts(orig["arr"]) if orig else ts(trip["leg2_dep"])
    out = []
    for s in schedule:
        if s["from"] != trip["station"] or s["to"] != trip["destination"]:
            continue
        dep = ts(s["dep"]) + s.get("delay_s", 0)
        if dep < board_at:
            continue
        arr = ts(s["arr"]) + s.get("delay_s", 0)
        out.append({
            "id": s["id"], "operator": s.get("operator", ""), "dep": iso(dep), "arr": iso(arr),
            "platform": s.get("platform"), "wait_s": round(dep - board_at),
            "extra_delay_min": round((arr - orig_arr) / 60),
            "original": s["id"] == trip.get("leg2_service"),
            "tight": dep - board_at < 120, "_arr": arr,
        })
    out.sort(key=lambda x: (x["_arr"], x["dep"]))
    for i, r in enumerate(out):
        r["rank"] = i + 1
        r.pop("_arr")
    return out[:limit]
