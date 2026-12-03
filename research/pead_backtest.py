#!/usr/bin/env python3
"""Backtest of the speculation idea written Dec 2 2026: post-earnings-announcement drift (PEAD).

Rules (fixed before running; see the user's idea text, Dec 2 2026):
  Universe   US companies (incorporated or headquartered in the US) with $1B+ revenue in the Nov 30 2026 screen.
             Biotech/drug developers (SIC 2834, 2836, 8731) excluded.
  Signal     Earnings surprise in the top 10% of that calendar quarter's announcements AND the stock up over the
             2-day reaction window (close the day after the announcement vs the close the day before).
  Entry      Close of the 2nd trading day after the announcement date.
  Exit       Close 40 trading days after entry, or earlier at the first close 15%+ below entry (stop).
  Skip       Stocks up 15%+ over the 5 trading days before the announcement.
  Cost       0.2% per round trip.
  Benchmark  SPY over the same days (adjusted closes for both, so dividends count on both sides).

Surprise measure: no free history of analyst estimates exists, so this uses the classic academic version
(Bernard & Thomas 1989, "standardized unexpected earnings"): this quarter's diluted EPS minus the same quarter a
year earlier, divided by the standard deviation of the previous 4-8 such changes. Quarterly EPS comes from SEC
XBRL frames (CYyyyyQn, 3-month values); fourth quarters are missing for most companies (10-Ks rarely tag a
standalone Q4), so Q4 announcements are mostly absent. Announcement date = the first 8-K with item 2.02
(results of operations) filed 1-75 days after the quarter ended.

Pre-written pass bar (Dec 2 2026): mean excess return per trade after costs clearly above zero (t-stat > 2,
clustered by month), positive in most years, and still positive without the 5 best trades.

Biases, stated up front: survivorship (only companies alive in Nov 2026), Q4 mostly missing, restated EPS can
leak in through frames, non-blind (the idea was chosen knowing PEAD is a published effect). Results are an
upper bound, not a forecast. Writes research/pead_backtest.json.
"""
import bisect
import datetime as dt
import json
import math
import os
import statistics as st
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
UA_PX = "Mozilla/5.0 (gss-wire research; personal use)"
HOLD, STOP, RUNUP, COST, TOP = 40, -0.15, 0.15, 0.002, 0.10
EXCLUDE_SIC = {"2834", "2836", "8731"}
US = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
         "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def main():
    contact = os.environ.get("SEC_CONTACT", "").strip()
    if not contact:
        print("SEC_CONTACT missing", file=sys.stderr)
        return 1

    def get(url, ua, pause):
        for k in range(4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = r.read()
                time.sleep(pause)
                return data
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise
                time.sleep(3 * (k + 1))
            except Exception:
                time.sleep(3 * (k + 1))
        raise RuntimeError("fetch failed: " + url)

    sec = lambda u: get(u, contact, 0.12)

    # 1. universe from the latest screen (survivorship: today's companies only)
    latest = json.load(open(os.path.join(ROOT, "history", "screens", "latest.json")))
    uni = {t: m for t, m in latest["rows"].items() if m.get("us") and (m.get("revenue") or 0) >= 1e9 and m.get("cik")}
    cik2t = {int(m["cik"]): t for t, m in uni.items()}
    print("universe", len(uni), flush=True)

    # 2. quarterly diluted EPS for everyone from SEC frames
    eps = {}  # cik -> {(y, q): (end_date, value)}
    quarters = [(y, q) for y in range(2009, 2027) for q in range(1, 5) if (y, q) <= (2026, 3)]
    for y, q in quarters:
        got = 0
        for concept in ("EarningsPerShareDiluted", "EarningsPerShareBasic"):
            try:
                fr = json.loads(sec(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{concept}/USD-per-shares/CY{y}Q{q}.json"))
            except Exception:
                continue
            for d in fr.get("data", []):
                c = int(d["cik"])
                if c in cik2t and (y, q) not in eps.setdefault(c, {}):
                    eps[c][(y, q)] = (d["end"], float(d["val"]))
                    got += 1
        print(f"CY{y}Q{q} eps rows {got}", flush=True)

    # 3. announcement dates (8-K item 2.02) and industry/incorporation per company
    ann, meta, sec_fail = {}, {}, 0
    for i, (c, t) in enumerate(sorted(cik2t.items())):
        try:
            sub = json.loads(sec(f"https://data.sec.gov/submissions/CIK{c:010d}.json"))
        except Exception:
            sec_fail += 1
            continue
        meta[c] = {"sic": str(sub.get("sic") or ""), "inc": (sub.get("stateOfIncorporation") or "").upper(),
                   "hq": (((sub.get("addresses") or {}).get("business") or {}).get("stateOrCountry") or "").upper()}
        pages = [sub["filings"]["recent"]]
        for f in sub["filings"].get("files", []):
            if f.get("filingTo", "9999") >= "2009-01-01":
                try:
                    pages.append(json.loads(sec("https://data.sec.gov/submissions/" + f["name"])))
                except Exception:
                    pass
        dates = set()
        for p in pages:
            for form, fd, items in zip(p.get("form", []), p.get("filingDate", []), p.get("items", [])):
                if form in ("8-K", "8-K/A") and "2.02" in (items or ""):
                    dates.add(fd)
        ann[c] = sorted(dates)
        if i % 100 == 0:
            print("submissions", i, flush=True)
    print("submissions done; failures", sec_fail, flush=True)

    # 4. events with standardized unexpected earnings
    events = []
    for c, qs in eps.items():
        m = meta.get(c)
        if not m or m["sic"] in EXCLUDE_SIC:
            continue
        us_ok = (m["inc"] in US) if m["inc"] else (m["hq"] in US)
        if not us_ok:
            continue
        keys = sorted(qs)
        diffs = {}
        for (y, q) in keys:
            if (y - 1, q) in qs:
                diffs[(y, q)] = qs[(y, q)][1] - qs[(y - 1, q)][1]
        dk = sorted(diffs)
        for j, k in enumerate(dk):
            prev = [diffs[x] for x in dk[max(0, j - 8):j]]
            if len(prev) < 4:
                continue
            sd = st.pstdev(prev)
            if sd <= 0:
                continue
            end = dt.date.fromisoformat(qs[k][0])
            lo, hi = (end + dt.timedelta(days=1)).isoformat(), (end + dt.timedelta(days=75)).isoformat()
            a = [d for d in ann.get(c, []) if lo <= d <= hi]
            if not a:
                continue
            if a[0] < "2012-01-01" or a[0] > "2026-09-15":
                continue
            events.append({"t": cik2t[c], "cik": c, "q": f"{k[0]}Q{k[1]}", "ann": a[0], "sue": diffs[k] / sd})
    print("events", len(events), flush=True)

    # 5. prices (adjusted daily closes)
    def daily(sym):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1293840000&period2={int(time.time())}"
               f"&interval=1d")
        j = json.loads(get(url, UA_PX, 0.25))["chart"]["result"][0]
        ts = j.get("timestamp") or []
        adj = ((j["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or []
        out = [(dt.datetime.fromtimestamp(a, dt.timezone.utc).date().isoformat(), v) for a, v in zip(ts, adj) if v]
        return [d for d, _ in out], [v for _, v in out]

    need = sorted({e["t"] for e in events})
    px, pfail = {}, 0
    for i, t in enumerate(need + ["SPY"]):
        try:
            px[t] = daily(t.replace(".", "-"))
        except Exception:
            pfail += 1
        if i % 200 == 0:
            print("priced", i, "of", len(need), flush=True)
    print("price failures", pfail, flush=True)
    sd_, sv_ = px["SPY"]

    def idx(days, d):  # first trading day on or after d
        return bisect.bisect_left(days, d)

    # 6. reaction, run-up, and decile per calendar quarter
    for e in events:
        if e["t"] not in px:
            e["skip"] = "no prices"
            continue
        days, vals = px[e["t"]]
        i0 = idx(days, e["ann"])
        if i0 < 6 or i0 + 2 + HOLD >= len(days):
            e["skip"] = "window"
            continue
        e["react"] = vals[i0 + 1] / vals[i0 - 1] - 1
        e["runup"] = vals[i0 - 1] / vals[i0 - 6] - 1
        e["i0"] = i0
    byq = {}
    for e in events:
        if "react" in e:
            byq.setdefault(e["ann"][:4] + "Q" + str((int(e["ann"][5:7]) - 1) // 3 + 1), []).append(e)
    for qq, es in byq.items():
        s = sorted(x["sue"] for x in es)
        cut_hi = s[int(len(s) * (1 - TOP))] if len(s) >= 20 else math.inf
        cut_lo = s[int(len(s) * TOP)] if len(s) >= 20 else -math.inf
        for x in es:
            x["top"] = x["sue"] >= cut_hi
            x["bottom"] = x["sue"] <= cut_lo

    def trade(e, hold=HOLD, stop=STOP):
        days, vals = px[e["t"]]
        a = e["i0"] + 2
        b = min(a + hold, len(days) - 1)
        exit_i = b
        for k in range(a + 1, b + 1):
            if stop is not None and vals[k] / vals[a] - 1 <= stop:
                exit_i = k
                break
        r = vals[exit_i] / vals[a] - 1 - COST
        sa, sb = idx(sd_, days[a]), idx(sd_, days[exit_i])
        if sb >= len(sv_) or sa >= len(sv_):
            return None
        spy = sv_[sb] / sv_[sa] - 1
        return {"t": e["t"], "ann": e["ann"], "entry": days[a], "exit": days[exit_i], "ret": r, "spy": spy,
                "ex": r - spy, "stopped": exit_i < b}

    def summarize(trades):
        ex = [x["ex"] for x in trades]
        if len(ex) < 10:
            return {"n": len(ex)}
        months = {}
        for x in trades:
            months.setdefault(x["entry"][:7], []).append(x["ex"])
        mm = [sum(v) / len(v) for v in months.values()]
        t_m = st.mean(mm) / (st.stdev(mm) / math.sqrt(len(mm))) if len(mm) > 2 and st.stdev(mm) > 0 else None
        years = {}
        for x in trades:
            years.setdefault(x["entry"][:4], []).append(x["ex"])
        srt = sorted(ex)
        without5 = st.mean(srt[:-5]) if len(srt) > 15 else None
        return {"n": len(ex), "meanExcess": round(st.mean(ex), 4), "medianExcess": round(st.median(ex), 4),
                "meanReturn": round(st.mean(x["ret"] for x in trades), 4), "beatSPY": round(sum(1 for v in ex if v > 0) / len(ex), 3),
                "stopped": round(sum(1 for x in trades if x["stopped"]) / len(trades), 3),
                "tMonthClustered": round(t_m, 2) if t_m is not None else None, "months": len(mm),
                "meanWithout5Best": round(without5, 4) if without5 is not None else None,
                "byYear": {y: {"n": len(v), "mean": round(st.mean(v), 4)} for y, v in sorted(years.items())},
                "yearsPositive": sum(1 for v in years.values() if st.mean(v) > 0), "years": len(years)}

    ok = [e for e in events if "react" in e]
    rule = [e for e in ok if e.get("top") and e["react"] > 0 and e["runup"] < RUNUP]
    trades = [x for x in (trade(e) for e in rule) if x]
    out = {
        "asOf": dt.date.today().isoformat(),
        "rules": {"hold": HOLD, "stop": STOP, "skipRunup": RUNUP, "costRoundTrip": COST, "topFraction": TOP,
                  "surprise": "SUE (seasonal EPS change / sd of prior 4-8 changes), SEC frames",
                  "announcement": "first 8-K item 2.02 filed 1-75 days after quarter end"},
        "passBar": "t > 2 (month-clustered), positive in most years, still positive without the 5 best trades",
        "coverage": {"universe": len(uni), "companiesWithEPS": len(eps), "events": len(events), "eventsPriced": len(ok),
                     "priceFailures": pfail, "secFailures": sec_fail},
        "rule": summarize(trades),
        "sensitivity_not_binding": {
            "topDecileNoReactionFilter": summarize([x for x in (trade(e) for e in ok if e.get("top") and e["runup"] < RUNUP) if x]),
            "rule_hold20": summarize([x for x in (trade(e, hold=20) for e in rule) if x]),
            "rule_hold60": summarize([x for x in (trade(e, hold=60) for e in rule) if x]),
            "rule_noStop": summarize([x for x in (trade(e, stop=None) for e in rule) if x]),
            "bottomDecile_downReaction": summarize([x for x in (trade(e) for e in ok if e.get("bottom") and e["react"] < 0) if x]),
            "allEvents": summarize([x for x in (trade(e) for e in ok if e["runup"] < RUNUP) if x]),
        },
        "biases": ["survivorship: only companies alive in Nov 2026", "Q4 mostly missing (no standalone Q4 EPS tags)",
                   "restated EPS can leak in through frames", "non-blind: PEAD is a known published effect"],
        "sampleTrades": sorted(trades, key=lambda x: x["entry"])[-15:],
    }
    r = out["rule"]
    if r.get("n", 0) >= 30:
        out["verdict"] = ("PASS" if (r["tMonthClustered"] or 0) > 2 and r["yearsPositive"] > r["years"] / 2
                          and (r["meanWithout5Best"] or 0) > 0 else "FAIL")
    else:
        out["verdict"] = "TOO FEW TRADES"
    json.dump(out, open(os.path.join(HERE, "pead_backtest.json"), "w"), indent=1)
    print(json.dumps({k: out[k] for k in ("verdict", "coverage")}), json.dumps({k: v for k, v in r.items() if k != "byYear"}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
