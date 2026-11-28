#!/usr/bin/env python3
"""Shannon's demon on gold and silver (social-media input 23, Nov 28 2026).

Claim: holding two volatile assets at fixed weights and rebalancing harvests their swings
("volatility as fuel"). Test on World Bank monthly gold and silver prices, 1972-2026
(history/long/pink_metals_monthly.csv) and weekly prices 2012-2026 (research/ratio/merged_weekly.csv).

Strategies (no costs unless noted; metals pay no income, cash earns nothing here, which is conservative
for the cash version):
  - 100% gold, 100% silver (buy and hold)
  - 50/50 gold+silver, never rebalanced
  - 50/50 gold+silver rebalanced monthly / quarterly / yearly, and with 0.5% cost per trade
  - 50/50 gold+cash and silver+cash rebalanced monthly (Shannon's original setup)
Reported: growth per year (CAGR), and the 'rebalancing bonus' = rebalanced minus never-rebalanced.
Halves: 1972-1998 and 1999-2026. Writes research/shannon_backtest.json.
"""
import csv
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load_monthly():
    rows = []
    for r in csv.DictReader(open(os.path.join(HERE, "..", "history", "long", "pink_metals_monthly.csv"))):
        keys = {k.lower(): k for k in r}
        d = r[keys.get("date") or keys.get("month") or list(r)[0]]
        g = r[[k for k in r if "gold" in k.lower()][0]]
        s = r[[k for k in r if "silver" in k.lower()][0]]
        try:
            rows.append((d, float(g), float(s)))
        except ValueError:
            continue
    return rows


def load_weekly():
    out = []
    for r in csv.DictReader(open(os.path.join(HERE, "ratio", "merged_weekly.csv"))):
        try:
            out.append((r["date"], float(r["gold"]), float(r["silver"])))
        except (ValueError, KeyError):
            continue
    return out


def run(rows, wa, every, cost=0.0, cash=False, asset=1):
    """wa = weight in asset A (gold, or the single asset when cash=True); rest in B (silver) or cash."""
    a0 = rows[0][1] if not cash or asset == 1 else rows[0][2]
    b0 = rows[0][2]
    va, vb = wa, 1 - wa
    for i in range(1, len(rows)):
        pa = rows[i][1] if not cash or asset == 1 else rows[i][2]
        pa_prev = rows[i - 1][1] if not cash or asset == 1 else rows[i - 1][2]
        va *= pa / pa_prev
        if not cash:
            vb *= rows[i][2] / rows[i - 1][2]
        tot = va + vb
        if every and i % every == 0:
            traded = abs(va - wa * tot)
            tot -= 2 * cost * traded
            va, vb = wa * tot, (1 - wa) * tot
    return va + vb


def cagr(mult, n, per_year):
    return round(100 * (mult ** (per_year / n) - 1), 2)


def summary(rows, per_year, label):
    n = len(rows) - 1
    res = {"period": f"{rows[0][0]} to {rows[-1][0]}", "points": len(rows)}
    res["gold only"] = cagr(rows[-1][1] / rows[0][1], n, per_year)
    res["silver only"] = cagr(rows[-1][2] / rows[0][2], n, per_year)
    hold = run(rows, 0.5, 0)
    res["50/50 never rebalanced"] = cagr(hold, n, per_year)
    m = 1 if per_year == 12 else 4
    for name, every in (("monthly", m), ("quarterly", 3 * m), ("yearly", 12 * m)):
        v = run(rows, 0.5, every)
        res[f"50/50 rebalanced {name}"] = cagr(v, n, per_year)
        res[f"bonus {name} (pts/yr)"] = round(cagr(v, n, per_year) - cagr(hold, n, per_year), 2)
    res["50/50 rebalanced monthly, 0.5% cost per trade"] = cagr(run(rows, 0.5, m, cost=0.005), n, per_year)
    res["gold+cash 50/50 monthly"] = cagr(run(rows, 0.5, m, cash=True, asset=1), n, per_year)
    res["silver+cash 50/50 monthly"] = cagr(run(rows, 0.5, m, cash=True, asset=2), n, per_year)
    # volatility of monthly log changes of the ratio (the 'fuel')
    lr = [math.log((rows[i][1] / rows[i][2]) / (rows[i - 1][1] / rows[i - 1][2])) for i in range(1, len(rows))]
    mu = sum(lr) / len(lr)
    res["ratio volatility per year (%)"] = round(100 * math.sqrt(sum((x - mu) ** 2 for x in lr) / len(lr) * per_year), 1)
    return res


def main():
    mon = load_monthly()
    mon = [r for r in mon if r[0] >= "1972"]
    half = next(i for i, r in enumerate(mon) if r[0] >= "1999")
    out = {"monthly_all": summary(mon, 12, "all"),
           "monthly_1972_1998": summary(mon[:half + 1], 12, "early"),
           "monthly_1999_2026": summary(mon[half:], 12, "late"),
           "weekly_2012_2026": summary(load_weekly(), 52, "weekly"),
           "label": "non-blind; no taxes; metals ETFs' fees (about 0.1-0.5%/yr) not included"}
    json.dump(out, open(os.path.join(HERE, "shannon_backtest.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
