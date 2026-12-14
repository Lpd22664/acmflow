"""Public discovery, daily liquidity verification, and optional IEX observations."""

import asyncio
import json
import os
import re
import sqlite3
import statistics
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from dotenv import dotenv_values

from .core import ET, calendar, eligible, phase, score

BENCHMARKS = [
    "SPY",
    "QQQ",
    "IWM",
    "XLK",
    "XLF",
    "XLY",
    "XLP",
    "XLC",
    "XLI",
    "XLV",
    "XLE",
    "XLU",
    "XLB",
    "XLRE",
]
FIELDS = [
    "name",
    "description",
    "exchange",
    "type",
    "subtype",
    "sector",
    "market_cap_basic",
    "close",
    "open",
    "high",
    "low",
    "volume",
    "change",
    "gap",
    "ATR",
    "VWAP|5",
    "time|1",
    "relative_volume_intraday|5",
    "relative_volume_10d_calc",
    "average_volume_30d_calc",
    "premarket_time",
    "premarket_volume",
    "premarket_close",
    "premarket_change",
    "premarket_high",
    "premarket_low",
    "postmarket_time",
    "postmarket_close",
    "postmarket_change",
    "postmarket_volume",
    "postmarket_high",
    "postmarket_low",
    "update_mode",
]
CONFIG = Path.home() / ".config/acmscreener"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def credentials():
    path = CONFIG / "settings.toml"
    settings = tomllib.loads(path.read_text()) if path.exists() else {}
    env = Path(settings.get("alpaca_env", CONFIG / ".env")).expanduser()
    values = {**(dotenv_values(env, interpolate=False) if env.exists() else {}), **os.environ}
    key = values.get("APCA_API_KEY_ID") or values.get("ALPACA_API_KEY")
    secret = values.get("APCA_API_SECRET_KEY") or values.get("ALPACA_API_SECRET")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret} if key and secret else {}


def number(value):
    return float(str(value).replace(",", "").replace("$", ""))


def from_feed(row, session, day, now):
    ext = {"Pre": "premarket_", "Post": "postmarket_"}.get(session, "")
    price = row[ext + "close"]
    change = row[ext + "change"]
    volume = row[ext + "volume"]
    stamp = row[ext + "time" if ext else "time|1"]
    if not price or not stamp or change is None or volume is None:
        return None
    dt = datetime.fromtimestamp(stamp, ET)
    if dt.date() != day:
        return None
    high, low = row[ext + "high"], row[ext + "low"]
    atr = row["ATR"]
    rv = (
        None
        if ext
        else row["relative_volume_10d_calc" if session == "Closed" else "relative_volume_intraday|5"]
    )
    stale = not ext and session != "Closed" and (now - dt).total_seconds() > 1500
    return {
        "symbol": row["name"],
        "name": row["description"] or row["name"],
        "sector": row["sector"] or "Unknown",
        "cap": row["market_cap_basic"],
        "price": price,
        "volume": volume,
        "dollars": price * volume,
        "change": change,
        "gap": change if ext else row["gap"],
        "side": "Long" if change >= 0 else "Short",
        "common": row["type"] == "stock" and row["subtype"] == "common",
        "rvol": rv,
        "rv_kind": (
            "Daily / 10d"
            if session == "Closed"
            else "5m / same time"
            if not ext
            else "No extended baseline"
        ),
        "expansion": (high - low) / atr if high and low and atr else None,
        "atr": atr,
        "vwap": None if ext else row["VWAP|5"],
        "session": session,
        "stamp": dt.isoformat(),
        "stamp_kind": "Session start" if ext else "Last 1m bar",
        "stale": stale,
        "adv": None,
        "rs": None,
        "score": None,
        "typical": price * (row["average_volume_30d_calc"] or 0),
    }


def discover(quotes, pool):
    for q in pool:
        q["mover"] = False
    for metric in ("change", "dollars"):
        for q in sorted(
            (x for x in quotes.values() if x["common"]), key=lambda q: abs(q[metric]), reverse=True
        )[:20]:
            q["mover"] = True

    def priority(q):
        return (
            min(abs(q["change"]), 12)
            + min(q["rvol"] or 0, 8)
            + min(q["dollars"] / 1e7, 5)
            + min(q["typical"] / 1e8, 3)
        )

    liquid = [q for q in pool if q["typical"] >= 10e6 or q["dollars"] >= 20e6 or not q["typical"]]
    selected = {}
    for side in ("Long", "Short"):
        group = sorted((q for q in liquid if q["side"] == side), key=priority, reverse=True)
        selected.update({q["symbol"]: q for q in group[:32]})
    return selected


class Market:
    def __init__(self, folder, public=False):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.keys = {} if public else credentials()
        self.alpaca = ""
        self.client = httpx.AsyncClient(timeout=12, headers={"User-Agent": UA})
        self.limit = asyncio.Semaphore(6)
        self.events = []
        self.event_time = 0
        self.event_day = None

    def matched_volume(self, quotes, cut, session):
        """Retain the first cumulative volume observed per five-minute bucket per day."""
        if session == "Closed":
            return
        bucket = (cut.hour * 60 + cut.minute) // 5
        date = str(cut.date())
        db = sqlite3.connect(self.folder.parent / "volumes.db")
        try:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS samples(
                    session TEXT, bucket INTEGER, day TEXT, observations TEXT,
                    PRIMARY KEY(session,bucket,day))""")
                prior = db.execute(
                    """SELECT observations FROM samples WHERE session=? AND bucket=?
                             AND day<? ORDER BY day DESC LIMIT 20""",
                    (session, bucket, date),
                )
                history = [json.loads(row[0]) for row in prior]
                observed = {s: q["volume"] for s, q in quotes.items() if not q["stale"]}
                db.execute(
                    "INSERT OR IGNORE INTO samples VALUES (?,?,?,?)",
                    (session, bucket, date, json.dumps(observed, separators=(",", ":"))),
                )
                db.execute("DELETE FROM samples WHERE day<?", (str(cut.date() - timedelta(days=45)),))
        finally:
            db.close()
        for s, q in quotes.items():
            baseline = [d[s] for d in history if s in d]
            if len(baseline) >= 3 and statistics.median(baseline) > 0:
                q["rvol"] = q["volume"] / statistics.median(baseline)
                q["rv_kind"] = f"Cumulative / median · {len(baseline)} sessions"
            elif session in ("Pre", "Post"):
                q["rv_kind"] = f"Building baseline · {len(baseline)}/3 sessions"

    async def universe(self, watch):
        payload = {
            "columns": FIELDS,
            "filter": [
                {"left": "exchange", "operation": "in_range", "right": ["NYSE", "NASDAQ", "AMEX"]},
                {"left": "type", "operation": "equal", "right": "stock"},
                {"left": "subtype", "operation": "equal", "right": "common"},
                {"left": "close", "operation": "egreater", "right": 5},
            ],
            "range": [0, 10000],
        }

        async def fetch(body):
            r = await self.client.post("https://scanner.tradingview.com/america/scan", json=body)
            r.raise_for_status()
            return [dict(zip(FIELDS, x["d"])) for x in r.json()["data"]]

        tickers = [
            f"{ex}:{s}" for ex in ("AMEX", "NASDAQ", "NYSE") for s in set(BENCHMARKS) | set(watch)
        ]
        rows, extra = await asyncio.gather(
            fetch(payload), fetch({"columns": FIELDS, "symbols": {"tickers": tickers}})
        )
        return {x["name"]: x for x in rows + extra if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,11}", x["name"])}

    async def baseline(self, symbol, day, prior_date):
        path = self.folder / (symbol + ".json")
        try:
            if path.exists():
                data = json.loads(path.read_text())
                if data["date"] == str(day):
                    return data["adv"]
        except (KeyError, ValueError, OSError):
            pass
        async with self.limit:
            try:
                r = await self.client.get(
                    f"https://api.nasdaq.com/api/quote/{symbol}/historical",
                    params={
                        "assetclass": "stocks",
                        "fromdate": str(day - timedelta(days=48)),
                        "limit": 45,
                    },
                )
                r.raise_for_status()
                bars = r.json()["data"]["tradesTable"]["rows"]
                days = {datetime.strptime(b["date"], "%m/%d/%Y").date(): b for b in bars}
                dates = sorted((d for d in days if d < day), reverse=True)[:20]
                if len(dates) < 20 or dates[0] != prior_date:
                    return None
                adv = statistics.mean(
                    number(days[d]["close"]) * number(days[d]["volume"]) for d in dates
                )
                path.write_text(json.dumps({"date": str(day), "adv": adv}))
                return adv
            except (httpx.HTTPError, TypeError, ValueError, KeyError, OSError):
                return None

    async def earnings(self, day):
        if time.time() - self.event_time < 1800 and self.event_day == day:
            return
        try:
            r = await self.client.get(
                "https://api.nasdaq.com/api/calendar/earnings", params={"date": str(day)}
            )
            r.raise_for_status()
            entries = r.json()["data"]["rows"] or []
            self.events = [
                (
                    e["symbol"],
                    (e.get("time") or "unspecified").replace("time-", ""),
                    e.get("epsForecast") or "—",
                )
                for e in entries
            ]
            self.event_time = time.time()
            self.event_day = day
        except (httpx.HTTPError, TypeError, ValueError, KeyError):
            self.events = []

    async def watch_quotes(self, symbols):
        async def fetch(symbol):
            try:
                kind = "etf" if symbol in BENCHMARKS else "stocks"
                async with self.limit:
                    response = await self.client.get(
                        f"https://api.nasdaq.com/api/quote/{symbol}/info",
                        params={"assetclass": kind},
                        timeout=8,
                    )
                response.raise_for_status()
                data = response.json()["data"]["primaryData"]
                timestamp = datetime.strptime(
                    data["lastTradeTimestamp"], "%b %d, %Y %I:%M %p ET"
                ).replace(tzinfo=ET)
                return symbol, {
                    "price": number(data["lastSalePrice"]),
                    "change": number(data["percentageChange"].rstrip("%")),
                    "stamp": timestamp.isoformat(),
                    "realtime": data["isRealTime"],
                    "bid": data.get("bidPrice"),
                    "ask": data.get("askPrice"),
                }
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                return symbol, None

        return dict(await asyncio.gather(*(fetch(s) for s in symbols)))

    async def iex(self, quotes, session, now):
        if not self.keys or session == "Closed":
            return
        if not 8 <= now.hour < 17:
            self.alpaca = "IEX outside hours"
            return
        try:
            r = await self.client.get(
                "https://data.alpaca.markets/v2/stocks/snapshots",
                headers=self.keys,
                params={"symbols": ",".join(quotes), "feed": "iex"},
            )
            if r.status_code in (401, 403):
                self.alpaca = f"IEX {r.status_code} · public fallback"
                self.keys = {}
                return
            r.raise_for_status()
            count = 0
            for sym, item in r.json().items():
                trade = item.get("latestTrade") or {}
                if sym in quotes and trade.get("t") and trade.get("p"):
                    dt = datetime.fromisoformat(trade["t"]).astimezone(ET)
                    if 0 <= (now - dt).total_seconds() < 180:
                        quotes[sym]["iex"] = [trade["p"], dt.isoformat()]
                        count += 1
            self.alpaca = f"IEX partial · {count} fresh"
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            self.alpaca = "IEX unavailable"

    async def scan(self, watch, filters, progress, retain=()):
        now = datetime.now(ET)
        progress("Discovering US common shares…")
        rows = await self.universe(watch)
        bench = rows["SPY"]
        cut = now - timedelta(minutes=15)
        session = phase(cut)
        day = cut.date()
        if session == "Closed":
            day = (
                calendar()
                .date_to_session(str((cut - timedelta(hours=4)).date()), direction="previous")
                .date()
            )
        if (session == "Pre" and not bench.get("premarket_close")) or (
            session == "Post" and not bench.get("postmarket_close")
        ):
            raise ValueError("Extended session data unavailable")
        quotes = {}
        for sym, row in rows.items():
            q = from_feed(row, session, day, cut)
            if q:
                quotes[sym] = q
        spy = quotes.get("SPY")
        if not spy or spy["stale"]:
            raise ValueError("Waiting for a current SPY reference")
        self.matched_volume(quotes, cut, session)
        for q in quotes.values():
            q["rs"] = q["change"] - spy["change"]
        pool = [q for q in quotes.values() if eligible(q, filters)]
        if not pool and not filters and len(quotes) < 20:
            raise ValueError("Insufficient market coverage")
        # Discovery is cheap. Verify the hard 20-day gate only on shortlisted names.
        selected = discover(quotes, pool)
        selected.update({s: quotes[s] for s in [*watch, *retain] if s in quotes})
        progress(f"{len(pool):,} matched · checking 20-day turnover on {len(selected)} symbols…")
        prev = calendar().previous_session(str(day)).date()

        async def verify(q):
            if not q["common"]:
                return
            q["adv"] = await self.baseline(q["symbol"], day, prev)
            if q["adv"] and q["adv"] >= 20e6:
                score(q)

        indices = {s: quotes[s] for s in BENCHMARKS if s in quotes}
        await asyncio.gather(
            self.earnings(day),
            self.iex({**selected, **indices}, session, now),
            *(verify(q) for q in selected.values()),
        )
        missing = sum(q["common"] and q["adv"] is None for q in selected.values())
        if missing and missing == len([q for q in selected.values() if q["common"]]):
            raise ValueError("Nasdaq liquidity history unavailable")
        return {
            "rows": list(selected.values()),
            "indices": indices,
            "events": self.events,
            "day": str(day),
            "asof": cut.isoformat(),
            "session": session,
            "time": now.isoformat(),
            "matched": len(pool),
            "universe": len(rows),
            "missing": missing,
            "alpaca": self.alpaca,
            "feed": "TradingView · 15m delayed",
        }
