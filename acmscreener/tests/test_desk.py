import asyncio
import json
from datetime import datetime, timedelta

import pytest

from acmscreener import research
from acmscreener.app import Desk
from acmscreener.core import ET, rank, score
from acmscreener.market import Market
from acmscreener.research import Store, atomic


def quote(s, volume=4000):
    q = {
        "symbol": s,
        "name": "Test Co",
        "volume": volume,
        "price": 20,
        "side": "Long",
        "change": 3,
        "sector": "Software",
        "gap": 4,
        "rs": 2,
        "cap": 8e9,
        "common": True,
        "stale": False,
        "session": "Opening",
        "rvol": 2,
        "expansion": 1,
        "adv": 20e6,
        "dollars": 20 * volume,
        "atr": 2,
        "vwap": 20,
        "rv_kind": "Test",
        "feed": "fixture",
    }
    score(q)
    return q


def test_rank():
    a, b = quote("AA"), quote("BB")
    assert [x["symbol"] for x in rank([b, a], {})] == ["AA", "BB"]
    assert not rank(
        [
            dict(a, price=4.99),
            dict(b, adv=19999999),
            dict(a, stale=True),
            dict(b, common=False),
            dict(a, adv=None),
        ],
        {},
    )
    assert not rank([dict(a, rvol=None)], {"rvol": 0})
    assert not rank([a], {"sector": "Industrial"})
    assert rank([a], {"side": "Long", "cap_min": 2000, "cap_max": 10000, "price": 5, "adv": 20})


@pytest.mark.asyncio
async def test_volume_matching(tmp_path):
    market = Market(tmp_path / "daily", True)
    try:
        dt = datetime(2026, 12, 7, 8, 10, tzinfo=ET)
        for i, v in enumerate([100, 200, 600]):
            rows = {"AA": quote("AA", v)}
            market.matched_volume(rows, dt + timedelta(days=i), "Pre")
        last = {"AA": quote("AA", 800)}
        market.matched_volume(last, dt + timedelta(days=3), "Pre")
        assert last["AA"]["rvol"] == 4
        market.matched_volume(last, dt + timedelta(days=3), "Pre")
        assert last["AA"]["rvol"] == 4
    finally:
        await market.client.aclose()


def seed(tmp_path):
    stamp = datetime.now(ET).isoformat()
    data = {
        "time": stamp,
        "session": "Opening",
        "day": stamp[:10],
        "rows": [quote("AA"), quote("BB")],
        "feed": "fixture",
        "indices": {},
        "events": [],
        "universe": 2,
        "matched": 2,
        "missing": 0,
    }
    atomic(tmp_path / "cache/screen.json", json.dumps(data))


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (120, 35), (160, 40)])
async def test_review_flow(tmp_path, monkeypatch, size):
    seed(tmp_path)
    fake = tmp_path / "codex"
    fake.write_text("""#!/usr/bin/env python3
import sys,json,pathlib
args=sys.argv
assert args[args.index('-m')+1]=='gpt-6.2-sol'
assert 'model_reasoning_effort="medium"' in args and 'read-only' in args
assert 'web_search="live"' in args
schema=json.load(open(args[args.index('--output-schema')+1]))
packet=json.loads(sys.stdin.read().split('\\nDATA\\n')[-1])
output={k:'Example '+packet['symbol'] for k in schema['required']}
if 'status' in output:output['status']='watch'
pathlib.Path(args[args.index('--output-last-message')+1]).write_text(json.dumps(output))
""")
    fake.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + ":/usr/bin")
    app = Desk(tmp_path, tmp_path / "vault", public=True, offline=True)
    async with app.run_test(size=size) as p:
        await p.pause()
        app.offline = False
        app.stale = False
        await p.press("space", "down", "space")
        assert list(app.marked) == ["AA", "BB"]
        app.quotes["BB"]["score"] = 99
        assert app.symbols() == ["AA", "BB"]
        await p.press("enter")
        await app.runner
        assert len(app.reports) == 2 and not app.failed
        await p.press("space", "enter")
        assert app.full and app.version["symbol"] == "BB"
        await p.press("slash", "w", "h", "y", "enter")
        await p.pause()
        await app.runner
        assert len(app.store.thread(app.version["path"])) == 1
        await p.press("escape", "3", "enter", "right", "right", "escape", "1", "f")
        await p.press("escape", "2", "plus", "a", "a", "escape", "4", "tab")
        assert app.page == 3
    assert len(list((tmp_path / "vault" / "Research").glob("*/*.md"))) == 2
    store = Store(tmp_path / "reindexed", tmp_path / "vault")
    assert set(store.latest()) == {"AA", "BB"}
    store.db.close()


@pytest.mark.asyncio
async def test_cancel_and_failure(tmp_path, monkeypatch):
    seed(tmp_path)
    started = asyncio.Event()

    async def fake(snapshot, *args):
        if snapshot["symbol"] == "BB":
            raise ValueError("Bad response")
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(research, "review", fake)
    app = Desk(tmp_path, tmp_path / "vault", public=True, offline=True)
    async with app.run_test() as p:
        await p.pause()
        app.offline = False
        app.stale = False
        await p.press("space", "down", "space", "enter")
        await asyncio.wait_for(started.wait(), 1)
        await p.press("x", "enter")
        await asyncio.wait_for(app.runner, 1)
        assert not app.reports and app.failed == {"BB": "Bad response"}
