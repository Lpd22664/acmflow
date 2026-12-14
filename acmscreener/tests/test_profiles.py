from datetime import datetime, timedelta

import httpx
import pytest
from textual.widgets import Input

from acmscreener import opening
from acmscreener.app import Desk
from acmscreener.core import ET, calendar
from acmscreener.demo import START, demo_scan
from acmscreener.market import Market
from acmscreener.opening import OpeningFeed, observe, volume_windows
from acmscreener.profiles import CLASSIC, DEFAULTS, FIRST, PROFILES, advance, evaluate

RULES = PROFILES[FIRST]
MIN = timedelta(minutes=1)


def example():
    return demo_scan({}, RULES, {}, 0)["rows"][0]


@pytest.mark.parametrize(
    "overrides",
    [
        {"stale": True},
        {"common": False},
        {"open": 52},
        {"atr": 0},
        {"high5": 51},
        {"opening_rvol": 1.49},
        {"prior_high": 50.21},
        {"last_high": 50.22},
        {"vwap": 50.17},
        {"bid": 50},
        {"ask": 50.14},
        {"sector_rs": 0},
        {"adv": 19e6},
        {"price": 4.99},
        {"ask": float("nan")},
        {"ask": 50.23, "bid": 50.22},
    ],
)
def test_ignore_late_illiquid_or_unconfirmed(overrides):
    assert evaluate({**example(), **overrides}, None, START, RULES) is None


def test_states_and_restart():
    data = {}
    for step in range(12):
        data = demo_scan(data, RULES, {}, step)

    def states(symbol):
        return [e["state"] for e in data["history"] if e["symbol"] == symbol]

    assert states("DEMO") == ["Watch", "Triggered", "Expired"]
    assert states("SAMPLE") == ["Watch", "Triggered", "Invalidated"]
    assert states("TEST") == ["Watch", "Extended"]
    assert states("MOCK") == ["Watch", "Invalidated"]
    assert states("EXAMPLE") == ["Watch", "Expired"]
    assert data["rows"] == []


def test_no_backfilling_or_duplicate_alerts():
    data = demo_scan({}, RULES, {}, 1)
    assert "DEMO" not in [q["symbol"] for q in data["rows"]]
    initial = demo_scan({}, RULES, {}, 0)
    triggered = demo_scan(initial, RULES, {}, 1)
    assert demo_scan(triggered, RULES, {}, 1)["history"] == triggered["history"]
    assert not demo_scan(initial, RULES, {}, 2)["rows"]
    assert not advance([], initial, START + MIN, RULES, {})[0]
    q = example()
    for extra in [{"rvol": 1}, {"price": 50.19}, {"ask": 50.34, "bid": 50.33}]:
        update = dict(q, price=50.22, last_high=50.26, ask=50.23, bid=50.21)
        update.update(extra)
        assert evaluate(update, q, START + MIN, RULES)["state"] in ("Extended", "Invalidated")


def test_rank_limit_and_filters():
    obs = [dict(example(), symbol=f"X{i}", rvol=i + 1) for i in range(30)]
    rows, _ = advance(obs, {}, START, RULES, {})
    assert len(rows) == 20 and rows[0]["symbol"] == "X29"
    assert not advance(obs, {}, START, RULES, {"side": "Short"})[0]
    assert not advance(obs, {}, START, RULES, {"adv": 101})[0]


def bars(start, n, v=100, price=50.16):
    return [
        {
            "t": (start + MIN * i).isoformat(),
            "o": 50,
            "h": max(50.2, price),
            "l": 49.9,
            "c": price,
            "vw": 50.05,
            "v": v,
        }
        for i in range(n)
    ]


def test_windows_no_lookahead():
    raw = bars(START, 8)
    raw[-1]["h"] = 10000
    raw[-1]["v"] = 10000
    normal = volume_windows(raw, START)
    assert normal[:5] == [500, 500, 500, 10400, None]
    q = observe({"normal": normal, "atr": 1, "previous": 50}, raw, START, START + 7 * MIN)
    assert q["rvol"] == 1 and q["high5"] == 50.2 and q["last_high"] == 50.2
    assert not observe({"normal": normal}, raw[1:], START, START + 7 * MIN)
    assert not observe({}, raw, START, START + 4 * MIN)


@pytest.mark.asyncio
async def test_sip_pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(opening, "CONFIG", tmp_path)
    (tmp_path / "universe.csv").write_text("symbol,sector\nDEMO,Technology services\nBAD,Unknown\n")
    market = Market(tmp_path / "daily", True)
    await market.client.aclose()
    market.keys = {"APCA-API-KEY-ID": "test"}
    now = START.replace(minute=35, second=6)
    days = calendar().sessions_in_range("2026-10-01", "2026-12-04")[-20:]
    age = 1
    count = 0

    async def request(req):
        nonlocal count
        p = req.url.params
        assert p["feed"] == "sip" and req.headers["APCA-API-KEY-ID"] == "test"
        if req.url.path.endswith("/quotes/latest"):
            return httpx.Response(
                200,
                json={
                    "quotes": {
                        "DEMO": {
                            "t": (now - timedelta(seconds=age)).isoformat(),
                            "bp": 50.15,
                            "ap": 50.17,
                        }
                    }
                },
            )
        assert p["adjustment"] == "split"
        names = p["symbols"].split(",")
        if p["timeframe"] == "1Day":
            count += 1
            if "page_token" not in p:
                return httpx.Response(200, json={"bars": {}, "next_page_token": "next"})
            assert p["page_token"] == "next"
            data = [
                {
                    "t": datetime.combine(d.date(), datetime.min.time(), tzinfo=ET).isoformat(),
                    "c": 50,
                    "h": 50.5,
                    "l": 49.5,
                    "v": 1e6,
                }
                for d in days
            ]
            return httpx.Response(200, json={"bars": {s: data for s in names}})
        start = datetime.fromisoformat(p["start"])
        n = round((datetime.fromisoformat(p["end"]) - start).total_seconds() / 60)
        live = start.date() == now.date()
        return httpx.Response(
            200,
            json={
                "bars": {
                    s: bars(start, n, 200 if live else 100, 50.16 if s == "DEMO" else 50) for s in names
                }
            },
        )

    market.client = httpx.AsyncClient(transport=httpx.MockTransport(request))
    try:
        feed = OpeningFeed(market, lambda: now)
        d = await feed.scan({}, RULES, {}, lambda _: None)
        assert len(d["rows"]) == 1 and d["rows"][0]["opening_rvol"] == 2
        assert d["rows"][0]["atr"] == 1 and d["rows"][0]["adv"] == 50e6
        assert d["rows"][0]["state"] == "Watch"
        now += MIN
        age = 16
        feed = OpeningFeed(market, lambda: now)
        d = await feed.scan(d, RULES, {}, lambda _: None)
        assert count == 2 and d["rows"] == [] and d["history"][-1]["state"] == "Expired"
        now = now.replace(hour=10, minute=30)
        assert not (await feed.scan(d, RULES, {}, lambda _: None))["rows"]
    finally:
        await market.client.aclose()


@pytest.mark.asyncio
async def test_no_keys_no_fallback(tmp_path):
    market = Market(tmp_path / "daily", True)
    try:
        with pytest.raises(ValueError, match="Alpaca SIP"):
            await OpeningFeed(market).scan({}, RULES, {}, print)
    finally:
        await market.client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (145, 40)])
async def test_demo_controls(tmp_path, size):
    app = Desk(tmp_path, tmp_path / "vault", demo=True)
    async with app.run_test(size=size) as p:
        await p.pause()
        assert app.profile == FIRST and len(app.symbols()) == 5
        await p.press("r")
        assert app.quotes["DEMO"]["state"] == "Triggered"
        await p.press("l", "escape", "s", "enter")
        assert app.profile == CLASSIC and app.quotes["DEMO"]["score"] is not None
        await p.press("s", "down", "down", "enter")
        assert len(app.symbols()) == 2
        await p.press("f")
        name = app.screen.query_one("#name", Input)
        name.value = "My custom"
        app.screen.query_one("#open_rvol", Input).value = "2.3"
        name.focus()
        await p.press("enter")
        assert app.profile == "My custom" and app.symbols() == ["DEMO"]
        assert app.offline and not app.market.keys
        await p.press("4", "1", "tab", "escape", "r")


@pytest.mark.asyncio
async def test_profile_persistence_and_cache_isolation(tmp_path):
    app = Desk(tmp_path, tmp_path / "vault", offline=True)
    async with app.run_test() as pilot:
        app.filter_changed({"side": "Long", "name": "Longs"})
        classic = app.screen_file
        app.choose_profile(FIRST)
        assert app.filters == {} and app.screen_file != classic
        app.filter_changed({**DEFAULTS, "name": "Custom", "side": "Short"})
        path = app.screen_file
        await pilot.pause()
    app = Desk(tmp_path, tmp_path / "vault", offline=True)
    async with app.run_test():
        assert app.profile == "Custom" and app.filters == {"side": "Short"} and path == app.screen_file
        app.choose_profile(CLASSIC)
        assert app.preset == "Longs" and app.filters == {"side": "Long"}


def test_replay_compares_same_tape_with_lag():
    from acmscreener.replay import replay

    def tape():
        for minute in range(1, 110):
            for s in ["SPY", "XLK", "DEMO"]:
                price = 50 if s != "DEMO" else 50.16 if minute <= 5 else 50.23 if minute <= 7 else 50.65
                yield {
                    "symbol": s,
                    "end": (START.replace(minute=30) + minute * MIN).isoformat(),
                    "o": 50,
                    "c": price,
                    "l": 49.9,
                    "h": max(price, 50.2),
                    "vw": 50.05,
                    "v": 200,
                    "bid": price - 0.01,
                    "ask": price + 0.01,
                    "mean5": 500,
                    "atr": 1,
                    "previous": 50,
                    "adv": 50e6,
                    "etf": "XLK",
                }

    result = replay(tape(), 0)["results"]
    assert result["First Break / Watch"]["target"] == 1
    assert result["First Break / Triggered"]["target"] == 1
    assert result["Opening volume"]["target"] == 1
    assert result["Classic"]["target"] == 1
    assert result["Classic + 15m delay"]["timeout"] == 1
    assert replay(tape(), 25)["results"]["First Break / Triggered"]["stop"] == 1


def test_range_break_frozen_boundary_and_clock():
    rules = PROFILES["Range Break"]
    end = START.replace(hour=11, minute=30)
    raw = bars(end - 21 * MIN, 21)
    raw[0]["h"] = 50.21
    for b in raw[-5:]:
        b["v"] = 200
    meta = {"symbol": "TEST", "previous": 50, "adv": 50e6, "atr": 1, "common": True}
    q = opening.range_observation(meta, raw, end)
    q.update(bid=50.15, ask=50.17, sector_rs=0.2)
    assert q["rvol"] == 2
    watch = evaluate(q, None, end, rules)
    assert watch["state"] == "Watch" and watch["level"] == 50.21
    raw.extend(bars(end, 1, 300, 50.24))
    next_q = opening.range_observation(meta, raw, end + MIN)
    next_q.update(bid=50.23, ask=50.25, sector_rs=0.2)
    assert next_q["high5"] == 50.2
    trigger = evaluate(next_q, watch, end + MIN, rules)
    assert trigger["state"] == "Triggered" and trigger["level"] == 50.21
    assert evaluate(next_q, None, end + MIN, rules) is None
    assert opening.range_observation(meta, raw[2:], end + MIN) is None
    assert not evaluate(q, None, end.replace(hour=10, minute=29), rules)
    assert evaluate(q, None, end.replace(hour=10), rules)
    assert evaluate(q, None, end.replace(hour=15, minute=49), rules)
    assert not evaluate(q, None, end.replace(hour=15, minute=50), rules)
    assert not evaluate(q, None, datetime(2026, 11, 27, 12, 50, tzinfo=ET), rules)


@pytest.mark.asyncio
async def test_range_demo_and_custom(tmp_path):
    app = Desk(tmp_path, tmp_path / "vault", demo=True)
    async with app.run_test() as pilot:
        await pilot.press("s", "r", "a", "n", "g", "e", "enter")
        assert app.profile == "Range Break" and app.quotes["DEMO"]["state"] == "Watch"
        await pilot.press("r")
        assert app.quotes["DEMO"]["state"] == "Triggered"
        await pilot.press("f")
        app.screen.query_one("#name", Input).value = "Midday"
        app.screen.query_one("#name", Input).focus()
        await pilot.press("enter")
        assert app.rolling and app.profile == "Midday"


@pytest.mark.asyncio
async def test_range_feed_rescans_outside_morning_pool(tmp_path):
    market = Market(tmp_path / "daily", True)
    market.keys = {"APCA-API-KEY-ID": "test"}
    now = START.replace(hour=11, minute=30, second=7)
    feed = OpeningFeed(market, lambda: now)
    feed.day = now.date()
    feed.pool = {"SPY"}
    feed.baselines = {
        s: {
            "symbol": s,
            "sector": "Technology services",
            "common": s == "TEST",
            "atr": 1,
            "previous": 50,
            "adv": 50e6,
            "etf": "XLK",
        }
        for s in ("TEST", "SPY", "XLK")
    }

    async def samples(symbols, start, end):
        result = {s: bars(start, 21, price=50) for s in symbols}
        result["TEST"] = bars(start, 21)
        for b in result["TEST"][-5:]:
            b["v"] = 200
        return result

    async def quotes(path, **params):
        return {"quotes": {"TEST": {"t": now.isoformat(), "bp": 50.15, "ap": 50.17}}}

    feed.bars = samples
    feed.get = quotes
    try:
        data = await feed.scan({}, PROFILES["Range Break"], {}, lambda _: None)
        assert data["rows"][0]["symbol"] == "TEST"
        assert data["rows"][0]["rvol"] == 2
        assert data["rows"][0]["rolling"]
    finally:
        await market.client.aclose()
