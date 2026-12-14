"""Replay time-ordered one-minute observations. See README for the CSV contract."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import groupby
from math import isfinite
from statistics import fmean

from .core import ET, eligible, hours, rank, score
from .market import discover
from .opening import SECTORS, observe, range_observation
from .profiles import CLASSIC, PROFILES, advance

MINUTE = timedelta(minutes=1)


def classic(rows):
    pool = [q for q in rows if eligible(q, {})]
    candidates = discover({q["symbol"]: q for q in rows}, pool)
    for q in candidates.values():
        if q["adv"] >= 20e6:
            score(q)
    return rank(candidates.values(), {})


def outcome(tape, when, q, bps):
    """Enter one minute after display. Measure only observable bid/ask samples."""
    sign = 1 if q["side"] == "Long" else -1
    entry = None
    for i in range(1, 32):
        quote = tape.get((when + MINUTE * i, q["symbol"]))
        if not quote:
            return "incomplete", None
        bid, ask = quote
        if not 0 < bid < ask:
            return "incomplete", None
        if not entry:
            entry = (ask if sign > 0 else bid) * (1 + sign * bps / 10000)
        exit_price = (bid if sign > 0 else ask) * (1 - sign * bps / 10000)
        move = sign * (exit_price - entry) / q["atr"]
        if move >= 0.30:
            return "target", move
        if move <= -0.15:
            return "stop", move
    return "timeout", move


def replay_day(day, source):
    session = hours(day)
    if not session:
        raise ValueError(f"No trading session on {day}")
    start = session[0]
    series = defaultdict(list)
    means = defaultdict(lambda: [None] * 56)
    states = {}
    tape = {}
    signals = {}

    def emit(profile, rows, display):
        for q in rows:
            signals.setdefault((profile, q["symbol"]), (display, q))

    for end, group in groupby(source, key=lambda r: r["end"]):
        count = int((end - start).total_seconds() / 60)
        if count <= 0:
            continue
        current = {}
        for r in group:
            s = r["symbol"]
            if s in current:
                raise ValueError(f"Duplicate {s} at {end}")
            current[s] = r
            if r["bid"] and r["ask"]:
                tape[end, s] = float(r["bid"]), float(r["ask"])
            if end < session[1] - 10 * MINUTE and r.get("o"):
                series[s].append(
                    {
                        "t": (end - MINUTE).isoformat(),
                        **{k: float(r[k]) for k in ("o", "h", "l", "c", "v", "vw")},
                    }
                )
                if count >= 60:
                    series[s] = series[s][-21:]
                if 5 <= count < 60 and r["mean5"]:
                    means[s][count - 5] = float(r["mean5"])
        rolling = count >= 60
        if count < 5 or end >= session[1] - 10 * MINUTE:
            continue
        data = {}
        for s, r in current.items():
            meta = {
                "symbol": s,
                "previous": float(r["previous"]),
                "common": s not in SECTORS and s != "SPY",
            }
            if meta["common"]:
                meta.update(
                    normal=means[s],
                    adv=float(r["adv"]),
                    atr=float(r["atr"]),
                    etf=r["etf"],
                    sector=r["etf"],
                    typical=float(r.get("typical") or r["adv"]),
                )
                if not meta["atr"] > 0 or meta["adv"] < 20e6 or meta["etf"] not in SECTORS:
                    continue
            q = (
                range_observation(meta, series[s], end)
                if rolling
                else observe(meta, series[s], start, end)
            )
            if q:
                data[s] = q
        observations = []
        for s, q in data.items():
            if not q["common"] or q["etf"] not in data or "SPY" not in data or (end, s) not in tape:
                continue
            bid, ask = tape[end, s]
            if not 0 < bid < ask or q["price"] < 5:
                continue
            q.update(
                bid=bid,
                ask=ask,
                quote_time=end.isoformat(),
                rs=q["change"] - data["SPY"]["change"],
                sector_rs=q["since_open"] - data[q["etf"]]["since_open"],
            )
            observations.append(q)
        # All controls receive the same eligible observations. Isolate Classic's in-place scoring.
        if not rolling:
            legacy = classic([q.copy() for q in observations])
            emit(CLASSIC, legacy, end)
            emit("Classic + 15m delay", legacy, end + 15 * MINUTE)
            emit(
                "Opening volume",
                sorted(
                    (q for q in observations if q["opening_rvol"] >= 1.5),
                    key=lambda q: (-q["opening_rvol"], q["symbol"]),
                )[:20],
                end,
            )
        for name, rules in PROFILES.items():
            if rules["engine"] != ("range" if rolling else "break"):
                continue
            rows, history = advance(observations, states.get(name, {}), end, rules, {})
            states[name] = {"rows": rows, "history": history, "day": str(day)}
            for status in ("Watch", "Triggered"):
                emit(name + " / " + status, (q for q in rows if q["state"] == status), end)
    return signals, tape


def timed(records):
    previous = None
    for row in records:
        end = datetime.fromisoformat(row["end"])
        if not end.tzinfo or end.second or end.microsecond or (previous and end < previous):
            raise ValueError("Expected ascending offset-aware minute ends")
        previous = end.astimezone(ET)
        yield {**row, "end": previous}


def replay(records, bps=5):
    if not isfinite(bps) or not 0 <= bps < 10000:
        raise ValueError("Invalid slippage in basis points")
    groups = defaultdict(list)
    sessions = 0
    for day, source in groupby(timed(records), key=lambda r: r["end"].date()):
        sessions += 1
        signals, tape = replay_day(day, source)
        for (name, _), (when, q) in signals.items():
            groups[name].append(outcome(tape, when, q, bps))
    summary = {}
    for name, events in groups.items():
        net = [v for _, v in events if v is not None]
        counts = {
            key: sum(k == key for k, _ in events) for key in ("target", "stop", "timeout", "incomplete")
        }
        summary[name] = {
            **counts,
            "signals": len(events),
            "hit_rate": counts["target"] / len(net) if net else None,
            "mean_net_atr": fmean(net) if net else None,
        }
    return {"sessions": sessions, "slippage_bps_per_side": bps, "results": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=argparse.FileType("r"))
    parser.add_argument(
        "--bps", type=float, default=5, help="Adverse slippage per side, in basis points"
    )
    args = parser.parse_args()
    print(json.dumps(replay(csv.DictReader(args.csv_file), args.bps), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
