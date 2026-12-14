# ACMScreener

Install from this directory in a Python 3.11+ virtual environment with `python -m pip install .`. The app follows Noctalia's generated Kitty theme when available.

Run `acmscreener` or `acmscreen` in a terminal. The inspector sits beside the table at 104 columns and above. In a smaller terminal, use Tab for the inspector or Enter for a full-page view. Press ? for the keyboard guide.

## Everyday use

- **1 Screener** — Arrow keys or J/K move. Press Space on one or several names. The list order freezes during selection. Enter starts the displayed number of new GPT-6.2 Sol Medium reviews, one at a time. Tab cycles through review, watchlist, metric comparison and clear. Esc clears the selection. With nothing marked, Enter opens the latest report or the ticker details. Use P for presets, F to edit and save filters, / to filter by ticker and R to refresh. A named filter can be updated by saving it again.
- **2 Watchlist** — W toggles a tracked symbol, + adds one and N edits a local note. While open, the watchlist polls Nasdaq every 30 seconds for the focused symbol and up to 14 others. Watch quotes have their own timestamp. The separate scan snapshot drives the ranking.
- **3 Reviews** — / searches tickers, F filters the inbox, H opens version history. Enter reads a report. Left and right move between Summary, Full, Sources, History and Discuss. PgUp/PgDn scroll. In a full report, / opens a follow-up prompt. Submitting a question starts one more Sol Medium request. U offers a fresh review for a symbol with a current scan. X opens cancellation controls. Failed jobs can be requested again. Q exits, with a prompt if research is active.
- **4 Market** — Benchmark and sector ETFs, coverage, data status and the Nasdaq earnings calendar. All times are Eastern.

## Data and ranking

The public screen polls TradingView's US scanner about every 90 seconds and assumes a 15-minute delay. Public endpoints may throttle or change. The header shows the delayed session clock. A closed market shows the last regular session. Premarket and postmarket use the provider's session aggregates. Their timestamp is the session start, so individual print freshness is unknown. A failed refresh keeps the previous snapshot marked stale. Use `--offline` for the cached screen and research archive only.

The screen starts with common shares on Nasdaq, NYSE and NYSE American at or above $5. Discovery uses price moves, relative volume, turnover and approximate 30-day liquidity to shortlist up to 32 per side, plus tracked names. Nasdaq daily history verifies the hard $20M average turnover floor using the previous 20 sessions' close × volume. Missing histories are excluded. The top 20 are drawn from this verified shortlist. Short ideas are research-only because borrow availability is unknown.

The original six weights are preserved. Component scales are a reconstruction in `acmscreener/core.py`. RVOL saturates at 4×, directional gap at 8%, directional outperformance at 5 percentage points and range at 2 ATR. Liquidity awards up to 10 points each for log-scaled historical and current turnover. The final 10 points combine a top-20 activity flag and data coverage. Ties use turnover then ticker. The directional label follows session change relative to the reference close. The score has no demonstrated profitability.

Regular hours initially use the provider's latest five-minute relative volume at time. Closed sessions use daily relative volume. While running, ACMScreener builds a local history of cumulative volumes in matching five-minute buckets. After three prior comparable sessions it uses their median, with up to 20 sessions. Extended hours initially show RVOL as unavailable. Missing inputs are marked with a dash and the inspector reports score coverage. No missing RVOL can pass a minimum RVOL filter.

Optional Alpaca IEX last trades appear separately during exchange hours. Supply APCA_API_KEY_ID and APCA_API_SECRET_KEY in the environment or point alpaca_env in ~/.config/acmscreener/settings.toml to a dotenv file. ALPACA_API_KEY and ALPACA_API_SECRET are also supported. Only the read-only market data snapshots endpoint is used. A 401 or 403 disables the overlay until restart. Use `--public` to skip credential loading.

## Research and storage

Codex CLI must be signed in and have access to gpt-6.2-sol. Each explicitly requested analysis uses Medium reasoning, read-only mode, live web search and a structured response. There is no model fallback. The request contains the ticker snapshot, benchmark moves, prior review when available and the current question with recent discussion. Research priority and market direction are distinct. Model-generated citations and claims require review. The app has no order entry.

A Sol review under 15 minutes old can be reused when the feed, session and direction match and price has moved less than 1%. This is a usage-saving heuristic. Use U after a news event. Concurrent requests for the same ticker are deduplicated within the app. Cancelling a running request may still incur usage.

New reviews are written under ~/Sync/Obsidian/Trading/ACMScreen/Research/YYYY-MM-DD. The archive index, read state, saved presets, notes and discussion live in ~/.local/share/acmscreener/desk.db. Existing reports and the initial watchlist are imported without editing originals. The scan and market history live under ~/.cache/acmscreener.

## Development

Use Python 3.11+ and a virtual environment. Install with `python -m pip install -e . pytest pytest-asyncio`. Run `python -m pytest -q`. Tests use simulated Codex responses and temporary storage.
