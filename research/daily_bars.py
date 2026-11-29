"""Turn a Yahoo daily chart result into weekly bars built from daily closes.

Yahoo's own weekly bars (interval=1wk&events=div) sometimes include extra dividend rows and
partial-week glitches; that produced a fake edge in rsp_spy_backtest (Nov 2026). Backtests now fetch
interval=1d and call collapse() so every weekly close is the last real daily close of that week.

collapse(j) returns a copy of the chart result with one row per ISO week. Each row is stamped Monday
12:00 UTC of its week (where Yahoo's weekly bars were stamped), so downstream date labelling is unchanged.
Splits/dividend events are passed through untouched.
"""
import datetime as dt


def collapse(j):
    ts = j.get("timestamp") or []
    ind = j.get("indicators") or {}
    quote = (ind.get("quote") or [{}])[0]
    close = quote.get("close") or [None] * len(ts)
    adjl = (ind.get("adjclose") or [{}])[0].get("adjclose")
    weeks = {}
    for i, t in enumerate(ts):
        c = close[i] if i < len(close) else None
        a = adjl[i] if (adjl and i < len(adjl)) else None
        if c is None and a is None:
            continue
        d = dt.datetime.fromtimestamp(t, dt.timezone.utc).date()
        mon = d - dt.timedelta(days=d.weekday())
        weeks[mon] = (c, a)  # later days overwrite: keeps the week's last close
    keys = sorted(weeks)
    stamp = [int(dt.datetime(k.year, k.month, k.day, 12, tzinfo=dt.timezone.utc).timestamp()) for k in keys]
    out = dict(j)
    out["timestamp"] = stamp
    out["indicators"] = {"quote": [{"close": [weeks[k][0] for k in keys]}]}
    if adjl is not None:
        out["indicators"]["adjclose"] = [{"adjclose": [weeks[k][1] for k in keys]}]
    return out
