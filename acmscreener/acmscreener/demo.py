"""Deterministic, isolated terminal walkthrough. Uses the live decision engine."""

from datetime import datetime, timedelta

from .core import ET, score
from .opening import snapshot

START = datetime(2026, 12, 7, 9, 38, tzinfo=ET)


def demo_scan(previous, rules, filters, step):
    rolling = rules["engine"] == "range"
    end = (START.replace(hour=11, minute=30) if rolling else START) + timedelta(minutes=step)
    quotes = []
    for i, (s, volume, sign) in enumerate(
        [("DEMO", 2.4, 1), ("SAMPLE", 2.2, -1), ("TEST", 1.9, 1), ("MOCK", 1.8, -1), ("EXAMPLE", 1.6, 1)]
    ):
        level = 50.2 if sign > 0 else 49.8
        offsets = (
            (-0.04, 0.03, 0.06, 0.12),
            (-0.07, -0.04, 0.02, -0.01),
            (-0.06, 0.16, 0.18, 0.2),
            (-0.05, -0.08, -0.18, -0.2),
            (-0.09, -0.08, -0.07, -0.06),
        )[i]
        offset = offsets[min(step, 3)]
        if rolling and i == 4 and offset < -0.08:
            offset = -0.07
        price = round(level + offset * sign, 2)
        q = {
            "symbol": s,
            "name": "Simulated equity",
            "sector": "Technology services",
            "etf": "XLK",
            "cap": 8e9,
            "common": True,
            "stale": False,
            "adv": 100e6,
            "atr": 1,
            "open": 50,
            "previous": 50,
            "price": price,
            "volume": 500000,
            "dollars": price * 500000,
            "change": (price / 50 - 1) * 100,
            "rs": (price / 50 - 1) * 100,
            "sector_rs": sign * 0.25,
            "gap": 0,
            "expansion": 0.3,
            "session": "Opening",
            "high5": 50.2 if sign > 0 else 50.1,
            "low5": 49.9 if sign > 0 else 49.8,
            "vwap": 50,
            "prior_high": 50.2 if sign > 0 else 50.1,
            "prior_low": 49.9 if sign > 0 else 49.8,
            "last_high": price + 0.005,
            "last_low": price - 0.005,
            "bid": price - 0.01,
            "ask": price + 0.01,
            "stamp": end.isoformat(),
            "stamp_kind": "Minute close",
            "score": None,
            "side": "Long" if sign > 0 else "Short",
            "rvol": volume,
            "opening_rvol": volume,
            "rv_kind": "Simulated",
            "quote_time": end.isoformat(),
        }
        if rolling:
            q.update(
                rolling=True, session="Midday", gap=None, rv_kind="Simulated · 5m pace / preceding 15m"
            )
        quotes.append(q)
    status = "Demo · R next minute · L history · S profiles · loops after 12 minutes"
    data = (
        snapshot(previous, rules, filters, end, end, quotes, {}, len(quotes), status, True)
        if rules["engine"] != "classic"
        else None
    )
    if data is None:
        for q in quotes:
            score(q)
        data = {
            "time": end.isoformat(),
            "day": str(end.date()),
            "session": "Opening",
            "rows": quotes,
            "indices": {},
            "events": [],
            "matched": len(quotes),
            "universe": len(quotes),
            "missing": 0,
            "feed": "SIMULATION",
            "status": "Demo · S profiles · R next minute",
        }
    return data
