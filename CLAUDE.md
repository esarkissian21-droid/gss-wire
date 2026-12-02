# gss-wire: map for Claude
<!-- For humans: added Dec 1 2026. Keep this file short (well under 200 lines). Folder-specific rules go in
     .claude/rules/, procedures in skills, hard "never" rules in hooks (.claude/settings.json). -->

Personal news wire and research bench for a gold, silver and US-stock plan. The owner's investing rules live in the
"My Investing Playbook" skill; this file covers the repo only.

## Where things live
- wire.py, market_watch.py: alerts (GitHub Actions, every 20 minutes). Log: wire_log.jsonl. State: state.json.
- digest.py: Sunday digest and scoring of the blind forward test.
- screens.py: weekly SEC screens and the Grade A list, written to history/screens/.
- forward/: the blind forward test. rules_frozen.json (v1, Nov 22 2026) and ledger.jsonl are frozen.
- strategies_engine.py, strategies/: strategy definitions and their ledger.
- research/: one question per script, its results JSON beside it. research/ratio/: gold/silver ratio work.
- history/: price data (history/data daily, history/long monthly since 1960).
- config.json: watchlist, shortlist, calendar, watch settings. tests/: run `python3 -m pytest -q`.

## Never
- Never edit forward/rules_frozen.json or forward/ledger.jsonl by hand. New rules get a new versioned file with its
  own start week; v1 keeps running. A hook blocks Claude's edits to these two files.
- Never commit secrets: the repo may be public. Secrets live in GitHub Actions secrets.
- Never add trade execution, broker keys or exchange keys. This repo researches and alerts; the owner places trades.

## How to work here
- Every number comes from code in this repo, run here, not from arithmetic in chat. Name the script and results file.
- Score metal results in ounces of gold, stock results against SPY.
- Research standards: .claude/rules/research.md (loads when you touch research/, strategies/ or forward/).
- The wire bot commits to main every 20 minutes: work on a branch and expect main to move.
