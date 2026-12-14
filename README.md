# ACMFlow V2

ACMFlow V2 is a TradingView Pine Script v6 reaction map for discretionary market context. It clusters confirmed, observable price-location references into bounded reaction zones; it does not place orders or issue buy/sell recommendations.

> **Research software, not investment advice.** The included market-mode priors are theory-selected for forward testing. They are not optimised, validated, or evidence of a profitable trading edge.

## What is included

- `ACMflow_v2_alpha.pine` — the Pine v6 overlay indicator (v0.3.3).
- `research/` — reproducible event definitions, registered research contract, self-contained studies, and source-contract tests. Historical data is not included; see `research/README.md`.

The indicator separates detection, scoring and rendering; uses confirmed bars and causal higher-timeframe handling; caps chart objects; and keeps display toggles from changing model output. It supports auto/manual market modes for futures, ETFs, equities and crypto.

## Companion apps

- [ACMScreener](acmscreener/README.md) screens US equities in the terminal and supports optional Alpaca IEX prices and Codex reviews.
- [Noctalia TradingView](noctalia-tradingview/DESKTOP.md) applies Noctalia colours to charts in a local copy of TradingView Desktop.

## Run the research tests

Python 3.11+ is recommended.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s research/tests -v
```

The Pine source-contract tests run locally. TradingView remains the authoritative environment for compiler and chart-runtime validation.

## Use in TradingView

Open `ACMflow_v2_alpha.pine`, paste it into the TradingView Pine Editor, save, and add it to a chart. Start with the default Auto mode. Treat every displayed zone as context to investigate, not as a trade instruction.

## Licence

The Pine source carries the Mozilla Public License 2.0 notice. See the [MPL 2.0](https://www.mozilla.org/MPL/2.0/) for its terms.
