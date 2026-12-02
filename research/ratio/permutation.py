"""Permutation test of the gold/silver ratio playbook (Timothy Masters' method; added Dec 1 2026).

Question: did the ratio's real history reward the three-thirds playbook more than a history made of
the same moves in random order would have?

Shuffling the weekly (or monthly) moves of the ratio keeps the start, the end and every single move,
but destroys any tendency of the ratio to swing back toward a middle (mean reversion), which is the
edge the playbook relies on. If the playbook does about as well on shuffled histories, its result
came from the ratio's overall range and drift, not from swings it can count on.

Two versions, 1,000 shuffles each:
  fixed     the playbook lines 81/86/90 -> 72/66/60, unchanged, on every shuffled path.
  selected  on every path (real and shuffled) pick the best lines from a grid, the way someone
            looking at that chart could have. This charges for the lines having been chosen after
            seeing the real history, so it is the stricter test.
p = (1 + shuffled paths scoring at least the real score) / (1 + shuffles). Lower is better; under 0.05
means fewer than 1 in 20 shuffled histories did as well.

Score = ounces of gold at the end per 1 oz at the start (holding gold = 1.00), ETF cost 0.25% per
conversion, same engine and pairing as ratio_backtest.py (verified below). Small samples: the real
histories have only 3 to 14 trades, so a pass is weak evidence and a fail is informative.
"""
import csv
import itertools
import json
import os

import numpy as np

from ratio_backtest import tranche_machine

HERE = os.path.dirname(os.path.abspath(__file__))
COST = 0.0025
SHUFFLES = 1000
PLAYBOOK_BUY = (81.0, 86.0, 90.0)
PLAYBOOK_SELL = (72.0, 66.0, 60.0)
rng = np.random.default_rng(42)


def grid():
    """Line sets someone could plausibly have picked: first buy line 69-87, buy spacing 3/4.5/6,
    first sell line 6/9/12 below the first buy line, sell spacing 3/6/9. Plus the playbook itself."""
    rows = []
    for b1, bg, drop, sg in itertools.product((69, 72, 75, 78, 81, 84, 87), (3, 4.5, 6), (6, 9, 12), (3, 6, 9)):
        s1 = b1 - drop
        rows.append(((b1, b1 + bg, b1 + 2 * bg), (s1, s1 - sg, s1 - 2 * sg)))
    rows.append((PLAYBOOK_BUY, PLAYBOOK_SELL))
    buy = np.array([r[0] for r in rows], dtype=float)
    sell = np.array([r[1] for r in rows], dtype=float)
    return buy, sell


def run_many(r, buy, sell, cost=COST):
    """tranche_machine for many line sets at once (rows of buy/sell). Same rules: three thirds,
    LIFO pairing (81->60, 86->66, 90->72), sell checked before buy, each third can repeat."""
    sell_by_slot = sell[:, ::-1]
    gold = np.full(buy.shape, 1 / 3)
    silv = np.zeros(buy.shape)
    keep = 1 - cost
    for x in r:
        s = (silv > 0) & (x <= sell_by_slot)
        b = ~s & (gold > 0) & (x >= buy)
        gold = np.where(s, silv / x * keep, gold)
        silv = np.where(s, 0.0, silv)
        silv = np.where(b, gold * x * keep, silv)
        gold = np.where(b, 0.0, gold)
    return gold.sum(axis=1) + silv.sum(axis=1) / r[-1]


def shuffled(r):
    steps = np.diff(np.log(r))
    return r[0] * np.exp(np.concatenate([[0.0], np.cumsum(rng.permutation(steps))]))


def weekly():
    rows = list(csv.DictReader(open(os.path.join(HERE, "merged_weekly.csv"))))
    return np.array([float(x["ratio"]) for x in rows]), rows[0]["date"], rows[-1]["date"]


def monthly(a="1972-01", b="2026-10"):
    path = os.path.join(HERE, "..", "..", "history", "long", "pink_metals_monthly.csv")
    rows = [x for x in csv.DictReader(open(path))
            if a <= x["month"] <= b and x["gold_usd_oz"] and x["silver_usd_oz"]]
    return np.array([float(x["gold_usd_oz"]) / float(x["silver_usd_oz"]) for x in rows]), rows[0]["month"], rows[-1]["month"]


def p_value(real, shuffled_scores):
    return (1 + int((np.asarray(shuffled_scores) >= real - 1e-12).sum())) / (1 + len(shuffled_scores))


def test(r, label):
    buy, sell = grid()
    pb = len(buy) - 1  # playbook row

    # The vectorized engine must match ratio_backtest.tranche_machine exactly.
    T = len(r)
    ref = tranche_machine(r, np.tile(PLAYBOOK_BUY, (T, 1)), np.tile(PLAYBOOK_SELL, (T, 1)), COST)[0][-1]
    real_all = run_many(r, buy, sell)
    assert abs(real_all[pb] - ref) < 1e-9, (real_all[pb], ref)

    real_fixed = float(real_all[pb])
    best = int(np.argmax(real_all))
    real_best = float(real_all[best])
    fixed, selected = [], []
    for _ in range(SHUFFLES):
        scores = run_many(shuffled(r), buy, sell)
        fixed.append(scores[pb])
        selected.append(scores.max())
    fixed, selected = np.array(fixed), np.array(selected)
    trades = len(tranche_machine(r, np.tile(PLAYBOOK_BUY, (T, 1)), np.tile(PLAYBOOK_SELL, (T, 1)), COST)[1])
    return {
        "label": label,
        "bars": T,
        "playbookTrades": trades,
        "fixed": {
            "real": round(real_fixed, 3),
            "shuffledMedian": round(float(np.median(fixed)), 3),
            "shuffledP5": round(float(np.percentile(fixed, 5)), 3),
            "shuffledP95": round(float(np.percentile(fixed, 95)), 3),
            "shuffledBeatGold": round(float((fixed > 1.0).mean()), 3),
            "p": round(p_value(real_fixed, fixed), 4),
        },
        "selected": {
            "realBest": round(real_best, 3),
            "realBestLines": {"buy": buy[best].tolist(), "sell": sell[best].tolist()},
            "shuffledMedianBest": round(float(np.median(selected)), 3),
            "shuffledP95Best": round(float(np.percentile(selected, 95)), 3),
            "p": round(p_value(real_best, selected), 4),
            "gridSize": len(buy),
        },
    }


if __name__ == "__main__":
    out = []
    r, a, b = weekly()
    out.append(test(r, f"Weekly {a} to {b}"))
    r, a, b = monthly()
    out.append(test(r, f"Monthly {a} to {b}"))
    for a, b in (("1972-01", "1991-12"), ("1992-01", "2011-12"), ("2012-01", "2026-10")):
        r, _, _ = monthly(a, b)
        out.append(test(r, f"Monthly {a} to {b}"))
    json.dump(out, open(os.path.join(HERE, "permutation_results.json"), "w"), indent=1)
    for o in out:
        f, s = o["fixed"], o["selected"]
        print(f"{o['label']} ({o['playbookTrades']} playbook trades)")
        print(f"   fixed    real {f['real']} | shuffled median {f['shuffledMedian']} (5th-95th {f['shuffledP5']}-{f['shuffledP95']}),"
              f" beat gold {100 * f['shuffledBeatGold']:.0f}% | p = {f['p']}")
        print(f"   selected real best {s['realBest']} {s['realBestLines']} | shuffled median best {s['shuffledMedianBest']}"
              f" (95th {s['shuffledP95Best']}) | p = {s['p']}")
