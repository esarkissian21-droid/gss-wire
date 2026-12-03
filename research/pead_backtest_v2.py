#!/usr/bin/env python3
"""PEAD backtest v2. Spec frozen Dec 2 2026, before any v1 result was seen, after an outside review of v1.

v1 (pead_backtest.py) is NON-BINDING: its "top 10% of the quarter" cutoff used reports not yet released
(look-ahead), and its "up on day 1" gate tested momentum rather than drift.

Rules:
  Universe   same as v1 (US-incorporated, or US HQ if blank; $1B+ revenue; SIC 2834/2836/8731 out).
  Surprise   SUE as in v1 (seasonal EPS change / sd of the prior 4-8 changes; SEC frames).
  Signal     SUE at or above the 90th percentile of SUEs ANNOUNCED IN THE PRIOR 365 DAYS (strictly earlier
             dates only; at least 100 prior events). Surprise alone: no day-1 direction gate, no run-up filter.
  Timing     Announcement day d = 8-K item 2.02 filing date. Entry at the close of d+1, which is after the
             news is public whether it came out before the open or after the close.
  Exit       Close of the last trading day before the company's next 8-K 2.02 filing, capped at 60 trading
             days after entry. No stop.
  Cost       0.5% per round trip (event-day spreads are wider).
  Benchmarks SPY (adjusted closes) and an equal-weight same-industry control: the other universe companies
             with the same 2-digit SIC over the same days (at least 3 peers, else the trade has no control).
  Pass bar   (written in advance) at least 100 trades, AND month-clustered 95% lower bound of mean excess vs
             SPY > 0, AND median excess vs SPY > 0, AND mean without the 5 best trades > 0, AND mean excess vs
             the industry control > 0, AND the lower bound still > 0 with 2020 removed.
  Rows only  hold 5/20/40 days, a run-up filter, bottom-decile shorts-as-longs check, all events.
Run once. Any change after seeing results becomes v3 with its own label.
Known biases: survivorship (no delisted firms, so no delisting returns), Q4 mostly missing, EPS restatements
can leak in through frames, non-blind (PEAD is a published effect). Writes research/pead_backtest_v2.json.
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
MAXHOLD, COST, TOP, MINPRIOR, MINPEERS = 60, 0.005, 0.10, 100, 3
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

    # 5. prices for every universe company with metadata (needed for the industry control too)
    def daily(sym):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1293840000&period2={int(time.time())}"
               f"&interval=1d")
        j = json.loads(get(url, UA_PX, 0.25))["chart"]["result"][0]
        ts = j.get("timestamp") or []
        adj = ((j["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or []
        out = [(dt.datetime.fromtimestamp(a, dt.timezone.utc).date().isoformat(), v) for a, v in zip(ts, adj) if v]
        return [d for d, _ in out], [v for _, v in out]

    need = sorted({cik2t[c] for c in meta if meta[c]["sic"] not in EXCLUDE_SIC})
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
    t2sic2 = {cik2t[c]: meta[c]["sic"][:2] for c in meta}

    def idx(days, d):
        return bisect.bisect_left(days, d)

    def ret_between(t, d0, d1):
        if t not in px:
            return None
        days, vals = px[t]
        a, b = idx(days, d0), idx(days, d1)
        if a >= len(days) or b >= len(days) or days[a] != d0 or days[b] != d1:
            return None
        return vals[b] / vals[a] - 1

    # 6. point-in-time cutoffs: 90th/10th percentile of SUEs announced in the prior 365 days
    events.sort(key=lambda e: e["ann"])
    anns = [e["ann"] for e in events]
    for i, e in enumerate(events):
        lo = (dt.date.fromisoformat(e["ann"]) - dt.timedelta(days=365)).isoformat()
        j0, j1 = bisect.bisect_left(anns, lo), bisect.bisect_left(anns, e["ann"])  # strictly earlier dates
        prior = sorted(x["sue"] for x in events[j0:j1])
        if len(prior) < MINPRIOR:
            continue
        e["top"] = e["sue"] >= prior[int(len(prior) * (1 - TOP))]
        e["bottom"] = e["sue"] <= prior[int(len(prior) * TOP)]

    # 7. trade windows
    for e in events:
        if "top" not in e or e["t"] not in px:
            continue
        days, vals = px[e["t"]]
        i0 = idx(days, e["ann"])
        if i0 < 6 or i0 + 2 >= len(days):
            continue
        a = i0 + 1
        nxt = [d for d in ann.get(e["cik"], []) if d > e["ann"]]
        cap = min(a + MAXHOLD, len(days) - 1)
        if nxt:
            k = idx(days, nxt[0]) - 1  # last trading day before the next report
            b = min(k, cap)
        else:
            b = cap
        if b <= a:
            continue
        e.update(a=a, b=b, runup=vals[i0 - 1] / vals[i0 - 6] - 1, react=vals[i0 + 1] / vals[i0 - 1] - 1)

    by_sic2, peer_cache = {}, {}
    for t, s2 in t2sic2.items():
        if t in px:
            by_sic2.setdefault(s2, []).append(t)

    def control(t0, d0, d1):
        s2 = t2sic2.get(t0)
        key = (s2, d0, d1)
        if key not in peer_cache:
            peer_cache[key] = [(t, ret_between(t, d0, d1)) for t in by_sic2.get(s2, [])]
        peers = [r for t, r in peer_cache[key] if t != t0 and r is not None]
        return st.mean(peers) if len(peers) >= MINPEERS else None

    def trade(e, hold=None, ctrl_on=True):
        days, vals = px[e["t"]]
        a = e["a"]
        b = e["b"] if hold is None else min(a + hold, len(days) - 1)
        r = vals[b] / vals[a] - 1 - COST
        sa, sb = idx(sd_, days[a]), idx(sd_, days[b])
        if sb >= len(sv_) or sd_[sa] != days[a] or sd_[sb] != days[b]:
            return None
        spy = sv_[sb] / sv_[sa] - 1
        ctrl = control(e["t"], days[a], days[b]) if ctrl_on else None
        return {"t": e["t"], "ann": e["ann"], "entry": days[a], "exit": days[b], "days": b - a, "ret": r, "spy": spy,
                "ex": r - spy, "exInd": (r - ctrl) if ctrl is not None else None}

    def lb(trades):
        months = {}
        for x in trades:
            months.setdefault(x["entry"][:7], []).append(x["ex"])
        mm = [sum(v) / len(v) for v in months.values()]
        if len(mm) < 3 or st.stdev(mm) == 0:
            return None, None, len(mm)
        se = st.stdev(mm) / math.sqrt(len(mm))
        return st.mean(mm) - 1.96 * se, st.mean(mm) / se, len(mm)

    def summarize(trades):
        ex = [x["ex"] for x in trades]
        if len(ex) < 10:
            return {"n": len(ex)}
        low, t_m, nm = lb(trades)
        no20 = [x for x in trades if not x["entry"].startswith("2020")]
        low20 = lb(no20)[0]
        ind = [x["exInd"] for x in trades if x["exInd"] is not None]
        years = {}
        for x in trades:
            years.setdefault(x["entry"][:4], []).append(x["ex"])
        srt = sorted(ex)
        r4 = lambda v: round(v, 4) if v is not None else None
        return {"n": len(ex), "meanExcess": r4(st.mean(ex)), "medianExcess": r4(st.median(ex)),
                "lower95": r4(low), "tMonthClustered": round(t_m, 2) if t_m else None, "months": nm,
                "lower95_ex2020": r4(low20), "meanWithout5Best": r4(st.mean(srt[:-5])) if len(srt) > 15 else None,
                "meanVsIndustry": r4(st.mean(ind)) if ind else None, "nWithIndustry": len(ind),
                "meanReturn": r4(st.mean(x["ret"] for x in trades)), "beatSPY": round(sum(1 for v in ex if v > 0) / len(ex), 3),
                "avgDaysHeld": round(st.mean(x["days"] for x in trades), 1),
                "byYear": {y: {"n": len(v), "mean": round(st.mean(v), 4)} for y, v in sorted(years.items())},
                "yearsPositive": sum(1 for v in years.values() if st.mean(v) > 0), "years": len(years)}

    ok = [e for e in events if "a" in e]
    top = [e for e in ok if e["top"]]
    trades = [x for x in (trade(e) for e in top) if x]
    out = {
        "asOf": dt.date.today().isoformat(), "version": "pead-v2 (spec frozen 2026-12-02)",
        "rules": {"signal": "SUE >= 90th pct of SUEs announced in prior 365 days (>=100 prior)", "entry": "close d+1",
                  "exit": "day before next 8-K 2.02, max 60 trading days", "stop": None, "costRoundTrip": COST},
        "passBar": "n>=100, lower95>0, median>0, without-5-best>0, vs-industry>0, lower95 ex-2020>0",
        "coverage": {"universe": len(uni), "companiesWithEPS": len(eps), "events": len(events), "eventsTradable": len(ok),
                     "priceFailures": pfail, "secFailures": sec_fail},
        "rule": summarize(trades),
        "rows_not_binding": {
            "hold5": summarize([x for x in (trade(e, 5, ctrl_on=False) for e in top) if x]),
            "hold20": summarize([x for x in (trade(e, 20, ctrl_on=False) for e in top) if x]),
            "hold40": summarize([x for x in (trade(e, 40, ctrl_on=False) for e in top) if x]),
            "skipRunup15": summarize([x for x in (trade(e, ctrl_on=False) for e in top if e["runup"] < 0.15) if x]),
            "v1StyleUpDay1": summarize([x for x in (trade(e, ctrl_on=False) for e in top if e["react"] > 0) if x]),
            "bottomDecile": summarize([x for x in (trade(e, ctrl_on=False) for e in ok if e["bottom"]) if x]),
            "allEvents": summarize([x for x in (trade(e, ctrl_on=False) for e in ok) if x]),
        },
        "biases": ["survivorship: only companies alive in Nov 2026; no delisting returns", "Q4 mostly missing",
                   "restated EPS can leak in through frames", "non-blind: PEAD is a known published effect"],
        "sampleTrades": sorted(trades, key=lambda x: x["entry"])[-15:],
    }
    r = out["rule"]
    if r.get("n", 0) < 100:
        out["verdict"] = "TOO FEW TRADES"
    else:
        checks = {"lower95>0": (r["lower95"] or -1) > 0, "median>0": r["medianExcess"] > 0,
                  "without5Best>0": (r["meanWithout5Best"] or -1) > 0, "vsIndustry>0": (r["meanVsIndustry"] or -1) > 0,
                  "lower95ex2020>0": (r["lower95_ex2020"] or -1) > 0}
        out["checks"] = checks
        out["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    json.dump(out, open(os.path.join(HERE, "pead_backtest_v2.json"), "w"), indent=1)
    print(json.dumps({k: out.get(k) for k in ("verdict", "checks", "coverage")}),
          json.dumps({k: v for k, v in r.items() if k != "byYear"}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
