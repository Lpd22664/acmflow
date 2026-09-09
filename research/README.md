# Research scope

The repository contains the Pine indicator, a registered causal research
contract, fixture-based event tests, and the self-contained Python studies.
Historical OHLCV data is not distributed: configure `data_root` and
`es_data_root` in `research_contract.json` with locally licensed data before
running a data-backed study.

Two early workspace-specific experiment runners are deliberately excluded from
version control because they depended on unrecovered shared scripts outside the
project. Their pure causal zone-construction logic is retained in
`zone_helpers.py` and covered by the local tests. This repository makes no
claim that any experimental family produced a validated trading edge.
