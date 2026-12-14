"""Screen definitions and a causal opening-range state machine. Times are bar ends in ET."""

from datetime import datetime, timedelta
from math import isfinite

from .core import eligible, hours, rank

CLASSIC = "Classic"
LATE = "Range Break"
FIRST = "First Break"
DEFAULTS = {
    "open_rvol": 1.5,
    "break_rvol": 1.5,
    "gap_atr": 0.5,
    "width_atr": 0.4,
    "near_atr": 0.1,
    "spread_pct": 0.1,
}
PROFILES = {
    CLASSIC: {"engine": "classic", "description": "Momentum · original ranking"},
    FIRST: {"engine": "break", "description": "09:35–10:30 ET · opening 5m", **DEFAULTS},
    "First Break · Selective": {
        "engine": "break",
        "description": "2× volume · 0.3 ATR",
        **DEFAULTS,
        "open_rvol": 2,
        "break_rvol": 2,
        "width_atr": 0.3,
    },
    LATE: {
        "engine": "range",
        "description": "10:30 ET onwards · 20m range",
        **DEFAULTS,
        "gap_atr": 1.0,
        "open_rvol": 1.3,
        "width_atr": 0.35,
        "near_atr": 0.08,
    },
}
ACTIVE = ("Watch", "Triggered")


def shortlist(rows, filters, engine):
    if engine == "classic":
        return rank(rows, filters)
    matches = [
        q
        for q in rows
        if q.get("state") in ACTIVE
        and eligible(q, filters)
        and q["adv"] >= max(20, filters.get("adv", 20)) * 1e6
    ]
    return sorted(
        matches,
        key=lambda q: (
            q["state"] != "Triggered",
            -q["rvol"],
            abs(q["distance"]) / q["atr"],
            q["symbol"],
        ),
    )[:20]


def opening_ok(q, rules):
    return (
        q["common"]
        and q["open"] >= 5
        and q["adv"] >= 20e6
        and q["atr"] > 0
        and (
            rules.get("engine") == "range"
            or abs(q["open"] - q["previous"]) <= rules["gap_atr"] * q["atr"] + 1e-9
        )
        and 0 < q["high5"] - q["low5"] <= rules["width_atr"] * q["atr"] + 1e-9
        and q["opening_rvol"] >= rules["open_rvol"]
    )


def evaluate(q, old, end, rules):
    """One fresh observation. Prior extremes exclude the current minute and the opening bar."""
    if rules["engine"] == "range":
        session = hours(end.date())
        if not session or not session[0] + timedelta(hours=1) <= end < session[1] - timedelta(
            minutes=10
        ):
            return None
        cutoff = session[1] - timedelta(minutes=10)
        if old:
            q = dict(q, high5=old["high5"], low5=old["low5"], opening_rvol=old["opening_rvol"])
        if abs(q["price"] - q["previous"]) > rules["gap_atr"] * q["atr"]:
            return None
    elif not (9, 35) <= (end.hour, end.minute) < (10, 30):
        return None
    else:
        cutoff = end.replace(hour=10, minute=30)
    if not opening_ok(q, rules) or q["price"] < 5 or q["stale"]:
        return None
    if not all(isfinite(q[k]) for k in ("bid", "ask", "price", "vwap", "sector_rs", "rvol")):
        return None
    bid, ask = q["bid"], q["ask"]
    if not 0 < bid < ask or (ask - bid) * 200 / (ask + bid) > rules["spread_pct"]:
        return None
    price = q["price"]
    side = old["side"] if old else ("Long" if price > q["vwap"] else "Short")
    sign = 1 if side == "Long" else -1
    level = q["high5"] if sign == 1 else q["low5"]
    if old and (
        level != old["level"]
        or not timedelta(0) <= end - datetime.fromisoformat(old["stamp"]) <= timedelta(minutes=1)
    ):
        return None
    prior = q["prior_high"] if sign == 1 else q["prior_low"]
    extreme = q["last_high"] if sign == 1 else q["last_low"]
    distance = sign * (level - price)
    limit = rules["near_atr"] * q["atr"] + 1e-9
    result = dict(
        q,
        side=side,
        level=level,
        distance=distance,
        stamp=end.isoformat(),
        first_seen=old["first_seen"] if old else end.isoformat(),
    )

    def state(name, reason, expiry):
        return dict(
            result,
            state=name,
            reason=reason,
            expires=expiry,
            age=int((end - datetime.fromisoformat(result["first_seen"])).total_seconds() // 60),
        )

    if old and end >= datetime.fromisoformat(old["expires"]):
        return state("Expired", "Time limit", old["expires"])
    executable = ask if sign == 1 else bid
    live_distance = sign * (level - executable)
    if old and old["state"] == "Triggered":
        if min(distance, live_distance) < -limit:
            return state("Extended", "Beyond extension limit", old["expires"])
        if distance >= 0:
            return state("Invalidated", "Closed back inside range", old["expires"])
        return state("Triggered", old["reason"], old["expires"])
    crossed = sign * (prior - level) > 0
    touched = sign * (extreme - level) > 0
    aligned = sign * (price - q["vwap"]) > 0 and sign * q["sector_rs"] > 0
    if not old:
        if (
            crossed
            or touched
            or not aligned
            or not 0 <= distance <= limit
            or not 0 <= live_distance <= limit
        ):
            return None
        expiry = min(cutoff, end + timedelta(minutes=10)).isoformat()
        return state("Watch", "Near unbroken level", expiry)
    if crossed or not aligned:
        return state("Invalidated", "Prior break or lost alignment", old["expires"])
    if touched:
        if min(distance, live_distance) < -limit:
            return state("Extended", "Beyond extension limit", old["expires"])
        if distance >= 0 or q["rvol"] < rules["break_rvol"] or live_distance >= 0:
            return state("Invalidated", "Failed first break", old["expires"])
        expiry = min(cutoff, end + timedelta(minutes=2)).isoformat()
        return state("Triggered", "First close beyond level", expiry)
    if live_distance < -limit:
        return state("Extended", "Quote beyond extension limit", old["expires"])
    if distance > limit or live_distance > limit:
        return state("Invalidated", "Moved away from level", old["expires"])
    return state("Watch", old["reason"], old["expires"])


def advance(observations, previous, end, rules, filters):
    """Only a previously shortlisted Watch may trigger. Terminal decisions survive restarts."""
    stamp = end.isoformat()
    if previous.get("day") != stamp[:10]:
        previous = {}
    prior = {q["symbol"]: q for q in previous.get("rows", []) if q.get("state") in ACTIVE}
    history = list(previous.get("history", []))
    retired = {event["symbol"] for event in history if event["state"] not in ACTIVE}
    if rules.get("engine") == "range":
        retired = {
            e["symbol"]
            for e in history
            if e["state"] not in ACTIVE
            and end - datetime.fromisoformat(e["stamp"]) < timedelta(minutes=21)
        }
    evaluated = []
    for q in observations:
        s = q["symbol"]
        if s in retired:
            continue
        row = evaluate(q, prior.get(s), end, rules)
        if row:
            evaluated.append(row)
    rows = shortlist(evaluated, filters, "break")
    selected = {q["symbol"] for q in rows}

    def log(q, status, reason):
        history.append(
            {
                "symbol": q["symbol"],
                "side": q["side"],
                "level": q["level"],
                "first_seen": q["first_seen"],
                "stamp": stamp,
                "state": status,
                "price": q["price"],
                "atr": q["atr"],
                "bid": q["bid"],
                "ask": q["ask"],
                "quote_time": q["quote_time"],
                "reason": reason,
            }
        )

    for q in rows:
        if prior.get(q["symbol"], {}).get("state") != q["state"]:
            log(q, q["state"], q["reason"])
    decisions = {q["symbol"]: q for q in evaluated}
    for s, old in prior.items():
        if s in selected:
            continue
        q = decisions.get(s)
        if q and q["state"] not in ACTIVE:
            log(q, q["state"], q["reason"])
        else:
            reason = "Off shortlist" if q else "Missing, stale or ineligible"
            log(old, "Expired", "Time limit" if stamp >= old["expires"] else reason)
    return rows, history
