# ACMScreener

Install from this directory in a Python 3.11+ virtual environment with `python -m pip install .`. The app follows Noctalia's generated Kitty theme when available.

Run `acmscreener` or `acmscreen` in a terminal. The inspector sits beside the table at 104 columns and above. In a smaller terminal, use Tab for the inspector or Enter for a full-page view. Press ? for the keyboard guide.

## Navigation

Press **Ctrl+K** or click **Actions** to search commands available in the current view. Type part of a label, use ↑/↓ and press Enter. Esc cancels. The profile name, numbered tabs and bottom shortcuts are clickable. Press **S** to search profiles or **P** for Classic presets.

Use **1–4** to jump directly to a page. Left and right switch pages from a list and move between sections when reading a review. **Home** and **End** jump to the first and last symbol. **Tab** switches to details, where ↑/↓ scroll and **J/K** still change symbols. With symbols marked, Tab cycles batch actions instead. **Esc** clears a selection, closes details, clears search or returns to Screener, one step at a time.

## Screening profiles

Run `acmscreener --demo` to walk through a synthetic session. Press **R** for the next minute. The demo loops, uses temporary storage and never reads trading credentials, requests reviews or contacts data providers.

From the Screener tab press **S** to select a profile. The desk remembers your choice. Only the selected profile scans. Existing users start on Classic and retain their presets.

| Profile | Selection logic | Data |
| --- | --- | --- |
| Classic | Existing momentum shortlist and score | Delayed public scan |
| First Break | 1.5× opening and confirmation volume, opening range ≤ 0.4 ATR | Alpaca SIP |
| First Break · Selective | 2× for both volume tests, range ≤ 0.3 ATR | Alpaca SIP |
| Range Break | Rolling 20-minute consolidation and rising volume from 10:30 ET | Alpaca SIP |

**F** edits breakout thresholds, side, sector, liquidity and price filters. Enter a new name to save a copy. Reusing a custom name updates it. A blank name on a built-in creates or updates Custom First Break. **D** removes the selected custom profile after confirmation. Built-ins are protected. Classic keeps its existing **P** presets and **F** filters. Clear a multi-selection with Esc before switching.

### Live setup

Use the same environment variables or settings file as the Classic Alpaca overlay below. Both breakout strategies require access to **real-time SIP** minute bars and quotes, including historical bars. It polls the read-only Alpaca stocks API and never sends orders. IEX-only access, `--public`, `--offline` and delayed data cannot issue breakout alerts. No subscription is purchased by the app.

For First Break, select the profile before 09:30 ET. From 04:00 on trading days it prepares the prior 20 sessions and 14 mornings of volume history. This can take several minutes on a broad universe. The first run each day caches baselines in `~/.cache/acmscreener/opening/baselines.json`. Remove just that cache file and restart to reload a changed universe during the same session.

By default TradingView supplies US common-share membership (including its $5 floor), names, sectors and cap. Discovery bypasses the Classic mover shortlist. Sector-to-ETF assignments are approximations. Unmapped sectors are excluded. For a curated universe or when the public endpoint is unavailable, supply `~/.config/acmscreener/universe.csv` containing US common shares with these columns. The file replaces discovery. The ETF override, name and cap in dollars are optional. The example illustrates the format.

```csv
symbol,sector,etf,name,cap
AAPL,Information Technology,XLK,Apple,
```

### Range Break rules

Press **S**, type **range** and press Enter at or after 10:30 ET. This profile runs until ten minutes before the scheduled US market close, usually 15:50 ET. The switch is manual. It can start midway through a session with no morning scan. It loads the same daily liquidity and ATR history and checks all eligible shares every minute.

The prior 20 complete minutes define the high and low. The latest minute is excluded from that range. A Watch requires a range at most 0.35 ATR wide, price within 0.08 ATR of an unbroken edge, and a move of at most one ATR from the previous close. Volume per minute over the latest five minutes must reach 1.3× the pace of the preceding 15 minutes. The latest 20-minute VWAP and return relative to the sector ETF must agree on direction.

The boundary freezes at Watch. A first close through it needs 1.5× volume pace and a fresh quote within the extension limit. The same spread, expiry and failed-break controls as First Break apply. After retirement a symbol must wait 21 minutes for a new range. These thresholds are experimental.

### First Break rules

* From 09:35 until 10:30 ET, evaluate completed minute bars shortly after each minute. Use the first five regular-session minutes as the fixed opening range. Require at least $5 at open and now, $20m prior 20-session average daily turnover and an absolute opening gap ≤ 0.5 prior 14-session average true range (ATR).
* Opening and rolling volume divide each five-minute total by the mean for the identical five minutes on the previous 14 sessions. Missing required bars or reference windows suppress a setup. Session VWAP weights minute VWAP by volume. Sector strength compares open-to-current percentage returns. SPY is contextual.
* **Watch** requires an untouched upper boundary within 0.10 ATR, a close above VWAP and outperformance of the mapped sector ETF. Mirror for shorts. Require a positive spread ≤ 0.10% of midpoint and a quote no older than 15 seconds. The current ask for longs or bid for shorts must still be in range at first discovery.
* **Triggered** requires a previously shortlisted Watch and a first one-minute close beyond the boundary with sufficient rolling volume and executable-side quote confirmation. Both close and quote must be within 0.10 ATR of the boundary. The terminal notifies once per symbol, profile configuration and session. A mid-session start cannot backfill missed breaks.
* Prioritise fresh triggers, then rolling relative volume and proximity in ATR units. Show at most 20. Failed first attempts, lost alignment, excessive extension, missing observations and dropped candidates retire the setup. Watches expire after ten minutes, triggers after two, and all setups end at the cutoff. A close back inside cancels a trigger. The list may be empty.
* Press **L** for the session history. Each configuration has its own cache and local transition log under `~/.local/share/acmscreener/signals/YYYY-MM-DD/`. Logs contain signal time, observation time, quote, level and reason. Retired events show the last available observation when current data is missing. Stale snapshots are labelled. No overnight alerts or automatic orders.

These thresholds are unvalidated research hypotheses. The opening-volume idea draws on [Zarattini, Barbon and Aziz](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4729284). The additional filters and advance watch are experimental. Shorts remain research-only.

### Historical comparison

Run `python -m acmscreener.replay observations.csv --bps 5` on timestamp-ordered minute observations. No historical dataset is bundled. Use one row per symbol and minute from 09:31 through 11:15 ET for the morning comparison or through the close for Range Break, including SPY and each referenced sector ETF. Supply a point-in-time common-share universe, including delistings. All values must be available at the indicated time and on a consistent split basis.

```csv
end,symbol,o,h,l,c,v,vw,bid,ask,previous,adv,atr,mean5,etf,typical
```

* `end` is the offset-aware ISO minute **end**, e.g. `2026-12-07T09:35:00-05:00`. The six bar fields are open, high, low, close, shares and minute VWAP. Supply fresh bid and ask samples as of that end. Blank quotes are missing.
* `previous` is the prior close. For equities include prior dollar ADV20, ATR14, `mean5` (same-clock historical five-minute volume mean from 09:35 onwards) and sector ETF. Optional `typical` is price times 30-day average volume and defaults to ADV20. ETF rows can leave equity-specific fields empty.
* Range Break uses the supplied recent bars after 10:30 ET and needs no mean5 values then. Only the first watch and trigger per symbol per day are scored. Late signals without sufficient follow-up are marked incomplete. The morning comparison uses a common liquid universe and minute cadence. It applies Classic discovery and scoring with the same rolling RVOL, simulates a separate 15-minute display delay, ranks opening-volume leaders with direction from session change, and evaluates each built-in First Break profile separately for Watches and triggers. It cannot reproduce vendor-specific delays or partial feeds.
* Count each symbol once per cohort per day. Enter on the next minute's executable-side quote. Sample the opposite quote for 30 minutes, applying the configured adverse slippage per side. A +0.30 ATR move before −0.15 ATR is a hit. Timeouts count as misses. Missing quote paths are reported separately and excluded from hit rate. Mean net ATR includes spread and slippage. Minute samples miss intraminute touches. Fees, impact, borrow and fill probability are unmodelled. This is a signal comparison, not portfolio P&L.

## Everyday use

- **1 Screener** — Arrow keys or J/K move. Press Space on one or several names. The list order freezes during selection. Enter starts the displayed number of new GPT-6.2 Sol Medium reviews, one at a time. Tab cycles through review, watchlist, metric comparison and clear. Esc clears the selection. With nothing marked, Enter opens the latest report or the ticker details. Use P for presets, F to edit and save filters, / to filter by ticker and R to refresh. A named filter can be updated by saving it again.
- **2 Watchlist** — W toggles a tracked symbol, + adds one and N edits a local note. While open, the watchlist polls Nasdaq every 30 seconds for the focused symbol and up to 14 others. Watch quotes have their own timestamp. The separate scan snapshot drives the ranking.
- **3 Reviews** — / searches tickers, F filters the inbox, H opens version history. Enter reads a report. Left and right move between Summary, Full, Sources, History and Discuss. PgUp/PgDn scroll. In a full report, / opens a follow-up prompt. Submitting a question starts one more Sol Medium request. U offers a fresh review for a symbol with a current scan. X opens cancellation controls. Failed jobs can be requested again. Q exits, with a prompt if research is active.
- **4 Market** — Benchmark and sector ETFs, coverage, data status and the Nasdaq earnings calendar. All times are Eastern.

## Classic data and ranking

The public screen polls TradingView's US scanner about every 90 seconds and assumes a 15-minute delay. Public endpoints may throttle or change. The header shows the delayed session clock. A closed market shows the last regular session. Premarket and postmarket use the provider's session aggregates. Their timestamp is the session start, so individual print freshness is unknown. A failed refresh keeps the previous snapshot marked stale. Use `--offline` for the cached screen and research archive only.

The screen starts with common shares on Nasdaq, NYSE and NYSE American at or above $5. Discovery uses price moves, relative volume, turnover and approximate 30-day liquidity to shortlist up to 32 per side, plus tracked names. Nasdaq daily history verifies the hard $20M average turnover floor using the previous 20 sessions' close × volume. Missing histories are excluded. The top 20 are drawn from this verified shortlist. Short ideas are research-only because borrow availability is unknown.

The original six weights are preserved. Component scales are a reconstruction in `acmscreener/core.py`. RVOL saturates at 4×, directional gap at 8%, directional outperformance at 5 percentage points and range at 2 ATR. Liquidity awards up to 10 points each for log-scaled historical and current turnover. The final 10 points combine a top-20 activity flag and data coverage. Ties use turnover then ticker. The directional label follows session change relative to the reference close. The score has no demonstrated profitability.

Regular hours initially use the provider's latest five-minute relative volume at time. Closed sessions use daily relative volume. While running, ACMScreener builds a local history of cumulative volumes in matching five-minute buckets. After three prior comparable sessions it uses their median, with up to 20 sessions. Extended hours initially show RVOL as unavailable. Missing inputs are marked with a dash and the inspector reports score coverage. No missing RVOL can pass a minimum RVOL filter.

Optional Alpaca IEX last trades appear separately during exchange hours. Supply APCA_API_KEY_ID and APCA_API_SECRET_KEY in the environment or point alpaca_env in ~/.config/acmscreener/settings.toml to a dotenv file. ALPACA_API_KEY and ALPACA_API_SECRET are also supported. The Classic overlay only uses read-only market data snapshots. A 401 or 403 disables the overlay until restart. Use `--public` to skip credential loading.

## Research and storage

Codex CLI must be signed in and have access to gpt-6.2-sol. Each explicitly requested analysis uses Medium reasoning, read-only mode, live web search and a structured response. There is no model fallback. The request contains the ticker snapshot, benchmark moves, prior review when available and the current question with recent discussion. Research priority and market direction are distinct. Model-generated citations and claims require review. The app has no order entry.

A Sol review under 15 minutes old can be reused when the feed, session and direction match and price has moved less than 1%. This is a usage-saving heuristic. Use U after a news event. Concurrent requests for the same ticker are deduplicated within the app. Cancelling a running request may still incur usage.

New reviews are written under ~/Sync/Obsidian/Trading/ACMScreen/Research/YYYY-MM-DD. The archive index, read state, saved presets, notes and discussion live in ~/.local/share/acmscreener/desk.db. Existing reports and the initial watchlist are imported without editing originals. The scan and market history live under ~/.cache/acmscreener.

## Development

Use Python 3.11+ and a virtual environment. Install with `python -m pip install -e . pytest pytest-asyncio`. Run `python -m pytest -q`. Tests use simulated Codex responses and temporary storage.
