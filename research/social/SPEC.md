# Social-data prediction test (frozen 2026-12-19, before any data)

Paper only. Nothing here places a trade. Started because the user asked to "use social media data to make predictions" (Dec 19, 2026), after the Dec 2 decision to drop short-term trading. So the only possible use is a buy-side filter, not a trading strategy.

## Data
- Source: public Bluesky Jetstream firehose (`app.bsky.feed.post` creates), 9-minute sample every 2 hours (12 a day), collected only when the user asks (no scheduled job; user, Dec 19: "no need to automate") into `research/social/counts.jsonl`.
- Counted: cashtags (`$TICKER`) for the 53 tickers frozen in `universe.json`, once per post, plus total posts (the normalizer).
- Known limits: Bluesky is small and not a trader crowd; cashtag counts may be too low for any ticker to qualify. Samples cover about 7.5% of the day.

## The one primary hypothesis (H1: attention spikes reverse)
Based on published work on attention and overreaction (Da, Engelberg and Gao 2011, from memory: attention spikes are followed by short-term price reversal).

- **Daily share** = a ticker's cashtag count / total posts that day (US Eastern date).
- **Event** = a ticker-day with at least 10 cashtag mentions and a share at least 3x its median over the prior 20 sampled days. ETFs (SPY, VTI, QQQ, GLD, SLV) are excluded. After an event, the same ticker can't produce another for 5 trading days.
- **Outcome** = the stock's return minus SPY's, close of the next trading day to close 5 trading days later (Yahoo adjusted closes; Alpha Vantage cross-check on a sample).
- **Test** = one-sided t-test that the mean outcome is below zero.
- **Pass** only if all hold: at least 60 events; p < 0.05; mean outcome -1.0% or worse; the result holds in both halves of the events by date.
- **Scoring date** = the first Sunday run after 60 events exist, or July 1, 2027, whichever is first. If fewer than 60 events by July 1, 2027, the result is "not enough data", not a pass.
- **No peeking**: outcomes are not computed before the scoring date. Data checks (sample count, errors) are allowed.

## What a pass would change
Only one thing: a "social spike" warning in the screen, meaning wait 5 trading days before buying a name that had an event. It never triggers a sale and never a trade.

## Variants tried
1 (this spec). Any change after today must be added here with its date and counted.
