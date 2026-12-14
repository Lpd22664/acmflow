"""First Break data pipeline. TradingView supplies security metadata only, never signal prices."""

import asyncio
import csv
import itertools
import json
import re
import time
from collections import deque
from datetime import datetime, timedelta
from statistics import fmean

from .core import ET, calendar, hours, phase
from .market import CONFIG
from .profiles import advance, opening_ok
from .research import atomic

SECTORS = {
    "XLK": ("Technology services", "Electronic technology", "Information Technology"),
    "XLF": ("Finance", "Financials"),
    "XLV": ("Health services", "Health technology", "Health Care"),
    "XLE": ("Energy minerals", "Energy"),
    "XLB": ("Non-energy minerals", "Process industries", "Materials"),
    "XLI": ("Producer manufacturing", "Industrial services", "Transportation", "Industrials"),
    "XLU": ("Utilities",),
    "XLC": ("Communications", "Communication Services"),
    "XLP": ("Consumer non-durables", "Consumer Staples"),
    "XLY": ("Consumer durables", "Consumer services", "Retail trade", "Consumer Discretionary"),
    "XLRE": ("Real Estate",),
}
SECTOR_ETF = {sector.casefold(): etf for etf, sectors in SECTORS.items() for sector in sectors}
INDICES = ["SPY", *SECTORS]


def daily_stats(bars, days):
    by_day = {datetime.fromisoformat(b["t"]).astimezone(ET).date(): b for b in bars}
    if not all(d in by_day for d in days):
        return None
    ordered = [by_day[d] for d in days]
    ranges = [max(b["h"], a["c"]) - min(b["l"], a["c"]) for a, b in itertools.pairwise(ordered)]
    return {
        "previous": ordered[-1]["c"],
        "adv": fmean(b["c"] * b["v"] for b in ordered),
        "atr": fmean(ranges[-14:]),
    }


def minute_map(bars, start, count):
    result = {}
    for bar in bars:
        t = datetime.fromisoformat(bar["t"]).astimezone(ET)
        delta = (t - start).total_seconds()
        if 0 <= delta < 60 * count and delta % 60 == 0:
            result[int(delta / 60)] = bar
    return result


def volume_windows(bars, start):
    minutes = minute_map(bars, start, 60)
    return [
        sum(minutes[j]["v"] for j in range(i - 4, i + 1))
        if all(j in minutes for j in range(i - 4, i + 1))
        else None
        for i in range(4, 60)
    ]


def observe(meta, bars, start, end):
    count = int((end - start).total_seconds() // 60)
    series = minute_map(bars, start, count)
    if count < 5 or len(series) != count:
        return None
    ordered = [series[i] for i in range(count)]
    op, last = ordered[0]["o"], ordered[-1]
    price = last["c"]
    volume = sum(b["v"] for b in ordered)
    if min(op, price, volume, meta["previous"]) <= 0:
        return None
    base = dict(
        meta,
        price=price,
        open=op,
        change=100 * (price / meta["previous"] - 1),
        gap=100 * (op / meta["previous"] - 1),
        since_open=100 * (price / op - 1),
        volume=volume,
        dollars=price * volume,
        session=phase(end),
        side="Long" if price >= meta["previous"] else "Short",
        stale=False,
        stamp=end.isoformat(),
        stamp_kind="Minute close",
        score=None,
        rs=None,
        rvol=None,
        vwap=sum(b["vw"] * b["v"] for b in ordered) / volume,
        expansion=None,
        rv_kind="5m / 14 same-time windows",
    )
    normal = base.pop("normal", None)
    if normal is None:
        return base
    if not normal[0] or not normal[count - 5]:
        return None
    first = ordered[:5]
    before = ordered[:-1] if count > 5 else first
    base.update(
        high5=max(b["h"] for b in first),
        low5=min(b["l"] for b in first),
        prior_high=max(b["h"] for b in before),
        prior_low=min(b["l"] for b in before),
        last_high=last["h"],
        last_low=last["l"],
        opening_rvol=sum(b["v"] for b in first) / normal[0],
        rvol=sum(b["v"] for b in ordered[-5:]) / normal[count - 5],
        expansion=(max(b["h"] for b in ordered) - min(b["l"] for b in ordered)) / meta["atr"],
    )
    return base


def range_observation(meta, bars, end):
    """Freeze the preceding 20 minutes as the candidate range. Test the latest close separately."""
    start = end - timedelta(minutes=21)
    series = minute_map(bars, start, 21)
    if len(series) != 21:
        return None
    ordered = [series[i] for i in range(21)]
    box = ordered[:-1]
    base = sum(b["v"] for b in ordered[1:16])
    if base <= 0:
        return None
    q = observe(
        {k: v for k, v in meta.items() if k != "normal"}, ordered[1:], start + timedelta(minutes=1), end
    )
    if not q:
        return None
    high = max(b["h"] for b in box)
    low = min(b["l"] for b in box)
    ratio = 3 * sum(b["v"] for b in ordered[-5:]) / base
    q.update(
        rolling=True,
        gap=None,
        high5=high,
        low5=low,
        prior_high=high,
        prior_low=low,
        last_high=ordered[-1]["h"],
        last_low=ordered[-1]["l"],
        opening_rvol=ratio,
        rvol=ratio,
        rv_kind="5m pace / preceding 15m",
        expansion=(high - low) / meta["atr"] if meta.get("atr") else None,
    )
    return q


class OpeningFeed:
    def __init__(self, market, clock=lambda: datetime.now(ET)):
        self.market = market
        self.clock = clock
        self.requests = deque()
        self.limit = asyncio.Semaphore(4)
        self.cache = market.folder.parent / "opening"
        self.baselines = {}
        self.pool = None
        self.day = None
        self.has_opening = False

    async def get(self, path, **params):
        async with self.limit:
            while len(self.requests) >= 175:
                wait = 60 - (time.monotonic() - self.requests[0])
                if wait > 0:
                    await asyncio.sleep(wait)
                else:
                    self.requests.popleft()
            self.requests.append(time.monotonic())
            response = await self.market.client.get(
                "https://data.alpaca.markets/v2/stocks/" + path,
                headers=self.market.keys,
                params=dict(params, feed="sip"),
                timeout=20,
            )
            if response.status_code in (401, 403):
                raise ValueError("Alpaca SIP access required · check keys and real-time entitlement")
            response.raise_for_status()
            return response.json()

    async def batches(self, symbols, fetch):
        names = sorted(symbols)
        chunks = [names[i : i + 100] for i in range(0, len(names), 100)]
        tasks = [asyncio.create_task(fetch(chunk)) for chunk in chunks]
        try:
            parts = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return {s: v for part in parts for s, v in part.items()}

    async def bars(self, symbols, start, end, timeframe="1Min"):
        async def batch(chunk):
            params = {
                "symbols": ",".join(chunk),
                "timeframe": timeframe,
                "start": start.isoformat(),
                "end": (end - timedelta(seconds=1)).isoformat(),
                "limit": 10000,
                "adjustment": "split",
            }
            data = {}
            while True:
                page = await self.get("bars", **params)
                for s, bars in (page["bars"] or {}).items():
                    data.setdefault(s, []).extend(bars)
                token = page.get("next_page_token")
                if not token:
                    return data
                params["page_token"] = token

        return await self.batches(symbols, batch)

    async def universe(self):
        path = CONFIG / "universe.csv"
        if path.is_file():
            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
        else:
            # Do not use the delayed move, RVOL, or liquidity shortlist.
            raw = await self.market.universe([])
            rows = [
                {
                    "symbol": s,
                    "name": r["description"],
                    "cap": r["market_cap_basic"],
                    "sector": r["sector"],
                }
                for s, r in raw.items()
                if r["type"] == "stock" and r["subtype"] == "common"
            ]
        result = {}
        for r in rows:
            s = (r["symbol"] or "").strip().upper()
            sector = (r["sector"] or "").strip()
            etf = r.get("etf") or SECTOR_ETF.get(sector.casefold())
            if etf in SECTORS and s not in INDICES and re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,11}", s):
                result[s] = {
                    "symbol": s,
                    "name": r.get("name") or s,
                    "sector": sector,
                    "etf": etf,
                    "cap": float(r.get("cap") or 0),
                    "common": True,
                }
        if not result:
            raise ValueError("No common shares with mapped sectors · check universe.csv")
        return result

    async def prepare(self, start, progress, rolling=False):
        if self.day == start.date() and (rolling or self.has_opening):
            return
        path = self.cache / "baselines.json"
        if path.exists():
            saved = json.loads(path.read_text())
            if saved["day"] == str(start.date()):
                self.has_opening = True
                self.baselines = saved["symbols"]
                self.day, self.pool = start.date(), None
                return
        progress("Loading common shares and sector mappings…")
        meta = await self.universe()
        for s in INDICES:
            meta[s] = {"symbol": s, "name": s, "sector": "ETF", "cap": 0, "common": False}
        cal = calendar()
        days = [
            d.date()
            for d in cal.sessions_in_range(str(start.date() - timedelta(days=45)), str(start.date()))[
                :-1
            ]
        ][-20:]
        progress(f"Checking prior 20 sessions for {len(meta):,} symbols…")
        previous = await self.bars(
            meta, hours(days[0])[0].replace(hour=0, minute=0), start.replace(hour=0, minute=0), "1Day"
        )
        stats = {}
        for s, info in meta.items():
            daily = daily_stats(previous.get(s, []), days)
            if daily and (s in INDICES or (daily["adv"] >= 20e6 and daily["atr"] > 0)):
                stats[s] = {**info, **daily}
        if "SPY" not in stats or not stats.keys() - set(INDICES):
            raise ValueError("Insufficient Alpaca daily history for screening")
        if rolling:
            self.day, self.pool, self.baselines, self.has_opening = start.date(), None, stats, False
            return
        samples = {s: [] for s in stats if s not in INDICES}
        for i, day in enumerate(days[-14:], 1):
            op = hours(day)[0]
            progress(
                f"First Break · matching 5m volume by minute · session {i}/14 · {len(samples):,} shares"
            )
            bars = await self.bars(samples, op, op + timedelta(hours=1))
            for s, windows in samples.items():
                windows.append(volume_windows(bars.get(s, []), op))
        for s, windows in samples.items():
            stats[s]["normal"] = [fmean(values) if all(values) else None for values in zip(*windows)]
        self.has_opening = True
        atomic(path, json.dumps({"day": str(start.date()), "symbols": stats}))
        self.day, self.pool, self.baselines = start.date(), None, stats

    async def scan(self, previous, rules, filters, progress):
        rolling = rules["engine"] == "range"
        if not self.market.keys:
            raise ValueError("Alpaca SIP keys required · S profiles · try acmscreener --demo")
        now = self.clock()
        session = hours(now.date())
        if not session:
            return closed(now, previous, "US market closed")
        start, close = session
        handoff = start + timedelta(hours=1)
        cutoff = close - timedelta(minutes=10) if rolling else handoff
        if rolling and now < handoff:
            return closed(now, previous, "Range Break starts 10:30 ET · S for First Break")
        if now >= cutoff or now.hour < 4:
            msg = (
                "Window closed · 09:35–10:30 ET"
                if not rolling
                else f"Range Break closed · 10:30–{cutoff:%H:%M} ET"
            )
            if not rolling and handoff <= now < close - timedelta(minutes=10):
                msg += " · S for Range Break"
            return closed(now, previous, msg)
        await self.prepare(start, progress, rolling)
        end = self.clock().replace(second=0, microsecond=0)
        if end >= cutoff:
            return closed(end, previous, "Screening window closed")
        if end < start + timedelta(minutes=5):
            return closed(end, previous, "Baselines ready · first watch at 09:35 ET")
        if self.clock().second < 5:
            raise ValueError("Waiting for completed minute bars…")
        if self.clock().second > 35:
            raise ValueError("Waiting for next minute close · alerts paused")
        progress("Checking completed minutes and fresh SIP quotes…")
        names = self.baselines if rolling or self.pool is None else self.pool
        bars = await self.bars(names, end - timedelta(minutes=21) if rolling else start, end)
        tracked = {q["symbol"] for q in previous.get("rows", [])}
        indices, pool = {}, {}
        candidates = set()
        for s in names:
            meta = self.baselines[s]
            if rolling:
                q = range_observation(meta, bars.get(s, []), end)
                if q and s in INDICES:
                    indices[s] = q
                elif q and (s in tracked or opening_ok(q, rules)):
                    pool[s] = q
                continue
            if s not in INDICES:
                # A missing rolling baseline must not permanently remove an opening candidate.
                first = observe(meta, bars.get(s, []), start, start + timedelta(minutes=5))
                if not first or not opening_ok(first, rules):
                    continue
                candidates.add(s)
            q = observe(meta, bars.get(s, []), start, end)
            if not q:
                continue
            if s in INDICES:
                indices[s] = q
            else:
                pool[s] = q
        if "SPY" not in indices:
            raise ValueError("Missing current SPY minutes · alerts paused")
        for q in indices.values():
            q["rs"] = q["change"] - indices["SPY"]["change"]

        async def latest(chunk):
            return (await self.get("quotes/latest", symbols=",".join(chunk)))["quotes"]

        quotes = await self.batches(pool, latest)
        now = self.clock()
        if not 0 <= (now - end).total_seconds() <= 35:
            raise ValueError("Minute data delayed · waiting for next close")
        observations = []
        for s, q in pool.items():
            quote = quotes.get(s)
            if not quote or q["etf"] not in indices:
                continue
            dt = datetime.fromisoformat(quote["t"]).astimezone(ET)
            if not 0 <= (now - dt).total_seconds() <= 15:
                continue
            q.update(
                bid=quote["bp"],
                ask=quote["ap"],
                quote_time=dt.isoformat(),
                rs=q["change"] - indices["SPY"]["change"],
                sector_rs=q["since_open"] - indices[q["etf"]]["since_open"],
            )
            observations.append(q)
        # Recheck the whole universe at each new profile and while opening data settles.
        if not rolling and end >= start + timedelta(minutes=6):
            self.pool = candidates | (self.baselines.keys() & set(INDICES))
        return snapshot(
            previous,
            rules,
            filters,
            end,
            now,
            observations,
            indices,
            len(self.baselines),
            f"{len(pool)} setups · {len(observations)} with current quotes & sector",
        )


def snapshot(previous, rules, filters, end, now, observations, indices, total, status, demo=False):
    rows, history = advance(observations, previous, end, rules, filters)
    for event in history:
        event.setdefault("observed", now.isoformat())
    return {
        "time": now.isoformat(),
        "asof": end.isoformat(),
        "day": str(end.date()),
        "session": phase(end),
        "rows": rows,
        "history": history,
        "indices": indices,
        "events": [],
        "matched": len(observations),
        "universe": total,
        "missing": 0,
        "feed": "SIMULATION" if demo else "Alpaca SIP · 1m",
        "status": status,
        "engine": rules.get("engine", "break"),
    }


def closed(now, previous, status):
    return snapshot(previous, {}, {}, now, now, [], {}, 0, status)
