"""Session-aware ranking. Component scales are reconstructed from the July notes."""

import math
from datetime import timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PRESETS = {
    "All liquid": {},
    "Momentum long": {"side": "Long"},
    "Momentum short": {"side": "Short"},
    "Small cap": {"cap_min": 300, "cap_max": 2000},
    "Mid cap": {"cap_min": 2000, "cap_max": 10000},
    "Large cap": {"cap_min": 10000},
    "Premarket gaps": {"session": "Pre"},
    "Opening drive": {"session": "Opening"},
    "Intraday trend": {"session": "Intraday"},
}
WEIGHTS = {
    "Relative volume": 25,
    "Gap": 20,
    "Liquidity": 20,
    "vs SPY": 15,
    "Range / ATR": 10,
    "Activity & coverage": 10,
}


@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars

    return exchange_calendars.get_calendar("XNYS")


@lru_cache(maxsize=60)
def hours(day):
    cal = calendar()
    if not cal.is_session(str(day)):
        return None
    return (
        cal.session_open(str(day)).tz_convert(ET).to_pydatetime(),
        cal.session_close(str(day)).tz_convert(ET).to_pydatetime(),
    )


def phase(now):
    op = hours(now.date())
    if not op or now.hour < 4 or now.hour >= 20:
        return "Closed"
    start, end = op
    if now < start:
        return "Pre"
    if now >= end:
        return "Post"
    if now < start + timedelta(minutes=30):
        return "Opening"
    if now >= end - timedelta(minutes=10):
        return "Closing"
    if now.hour < 11 or now.hour == 11 and now.minute < 30:
        return "Morning"
    return "Midday" if now.hour < 14 else "Afternoon"


def eligible(q, filters):
    if not q.get("common") or q.get("stale") or q["price"] < max(5, filters.get("price", 5)):
        return False
    if not any(q.get(k) for k in ("change", "gap", "volume")):
        return False
    if q["price"] > filters.get("max_price", math.inf):
        return False
    if filters.get("sector", "").casefold() not in q["sector"].casefold():
        return False
    cap_filter = "cap_min" in filters or "cap_max" in filters
    if cap_filter and (
        not q["cap"]
        or not filters.get("cap_min", 0) <= q["cap"] / 1e6 < filters.get("cap_max", math.inf)
    ):
        return False
    if "gap" in filters and (q["gap"] is None or abs(q["gap"]) < filters["gap"]):
        return False
    if "rvol" in filters and (q["rvol"] is None or q["rvol"] < filters["rvol"]):
        return False
    if filters.get("side") and q["side"] != filters["side"]:
        return False
    session = filters.get("session")
    if session == "Intraday":
        return q["session"] in ("Morning", "Midday", "Afternoon", "Closing")
    return not session or q["session"] == session


def score(q):
    """Missing inputs earn no points. Coverage is reported alongside the raw score."""

    def points(value, scale, weight):
        if value is None:
            return None
        return round(min(1, max(0, value / scale)) * weight, 1)

    sign = 1 if q["side"] == "Long" else -1
    adv = q["adv"]
    dv = q["dollars"]
    rvol = q["rvol"]
    gap = q["gap"]
    rs = q["rs"]
    scores = [
        points(rvol, 4, 25),
        points(sign * gap if gap is not None else None, 8, 20),
        round(points(math.log10(adv / 1e6), 3, 10) + points(math.log10(max(1, dv / 1e5)), 4, 10), 1),
        points(sign * rs if rs is not None else None, 5, 15),
        points(q["expansion"], 2, 10),
        (5 if q.get("mover") else 0)
        + (5 if all(v is not None for v in (rvol, rs, gap, q["expansion"])) else 0),
    ]
    q["parts"] = dict(zip(WEIGHTS, scores))
    q["score"] = round(sum(x for x in scores if x is not None), 1)
    q["coverage"] = sum(w for w, v in zip(WEIGHTS.values(), scores) if v is not None)


def rank(rows, filters):
    matches = [
        q
        for q in rows
        if eligible(q, filters)
        and (q.get("adv") or 0) >= max(20, filters.get("adv", 20)) * 1e6
        and q.get("score") is not None
    ]
    return sorted(matches, key=lambda q: (-q["score"], -q["dollars"], q["symbol"]))[:20]
