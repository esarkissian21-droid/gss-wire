#!/usr/bin/env python3
"""Fed Dec 9 2026: before/after snapshot of every company in our screens (rules written Dec 9, 1:40 AM PT,
before the decision).

Run 1 (before): saves research/fed_dec2026/pre.json once: the Dec 8 close (last close before the 2 PM ET
decision) plus each company's screen fundamentals and SEC industry code.
Later runs (after): re-fetch daily adjusted closes and write research/fed_dec2026/report.json comparing
Dec 8 with every later close (Dec 9 = reaction day, then +1, +2 ... trading days).

Groups: SEC 2-digit SIC mapped to plain sectors, plus rate-sensitivity buckets by debt/equity.
Benchmarks: SPY, QQQ, IWM, TLT (long Treasuries = rates), GLD, SLV, sector ETFs.

"Quality on sale" list (rule fixed in advance): US company, 0 < P/E <= 25, return on equity >= 15%,
debt/equity <= 0.5 when known, no one-off-profit flag, and down at least 3 points more than SPY from the
Dec 8 close to the latest close. This is a list to research, not a buy list: the playbook's trend rule,
wait list and written-thesis rules still apply.
"""
import datetime as dt
import json
import os
import statistics as st
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fed_dec2026")
PRE_DATE = "2026-12-08"
UA = "Mozilla/5.0 (gss-wire research; personal use)"
SEC_UA = f"gss-wire research {os.environ.get('SEC_CONTACT', 'contact@example.com')}"
BENCH = ["SPY", "QQQ", "IWM", "TLT", "GLD", "SLV", "XLF", "KRE", "XLRE", "XLU", "XLK", "XLE", "XHB", "XLV",
         "XLP", "XLY", "XLI", "XLB", "XLC"]

SECTORS = [  # (first SIC2, last SIC2, name)
    (1, 9, "Agriculture"), (10, 14, "Mining & energy producers"), (15, 17, "Construction & homebuilders"),
    (20, 21, "Food & tobacco"), (22, 27, "Consumer goods & paper"), (28, 28, "Chemicals & pharma"),
    (29, 29, "Oil refining"), (30, 34, "Materials & metals"), (35, 36, "Machinery & electronics/chips"),
    (37, 37, "Autos & aerospace"), (38, 39, "Instruments & medical devices"), (40, 47, "Transport"),
    (48, 48, "Telecom & media"), (49, 49, "Utilities"), (50, 51, "Wholesale"), (52, 59, "Retail & restaurants"),
    (60, 61, "Banks & lenders"), (62, 62, "Brokers & exchanges"), (63, 64, "Insurance"),
    (65, 67, "Real estate & REITs"), (70, 79, "Services & leisure"), (80, 80, "Health services"),
    (73, 73, "Software & internet"), (81, 89, "Other services")]


def get(url, ua=UA, pause=0.0):
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
            time.sleep(pause)
            return body
        except Exception:
            time.sleep(2 * (i + 1))
    raise RuntimeError(url)


def sector_of(sic):
    if not sic:
        return "Unknown"
    s2 = int(str(sic)[:2])
    if s2 == 73:
        return "Software & internet"
    for a, b, name in SECTORS:
        if a <= s2 <= b and name != "Software & internet":
            return name
    return "Other"


def closes(sym):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=3mo&interval=1d")
    j = json.loads(get(url, pause=0.2))["chart"]["result"][0]
    ts = j.get("timestamp") or []
    adj = ((j["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or []
    # Yahoo daily timestamps are the session open (14:30 UTC); the date is the trading day.
    return {dt.datetime.fromtimestamp(a, dt.timezone.utc).date().isoformat(): v for a, v in zip(ts, adj) if v}


def build_pre():
    L = json.load(open(os.path.join(HERE, "..", "history", "screens", "latest.json")))
    rows = {t: m for t, m in L["rows"].items() if m.get("us") is not False}
    pre = {"savedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "preDate": PRE_DATE,
           "screensAsOf": L.get("asOf"), "rules": __doc__, "companies": {}, "bench": {}, "failures": []}
    for i, (t, m) in enumerate(sorted(rows.items())):
        sic = None
        if m.get("cik"):
            try:
                sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{int(m['cik']):010d}.json", SEC_UA, 0.12))
                sic = sub.get("sic")
            except Exception:
                pass
        try:
            c = closes(t.replace(".", "-"))
        except Exception:
            pre["failures"].append(t)
            continue
        if PRE_DATE not in c:
            pre["failures"].append(t)
            continue
        pre["companies"][t] = {
            "name": m.get("name"), "sic": sic, "sector": sector_of(sic), "close": round(c[PRE_DATE], 4),
            **{k: m.get(k) for k in ("pe", "pb", "ps", "roe", "margin", "de", "mktCap", "gradeA", "momentum",
                                     "oneOff", "salesQ", "epsQ", "chg52", "warnings")},
        }
        if i % 100 == 0:
            print("pre", i, len(rows), flush=True)
    for b in BENCH:
        try:
            pre["bench"][b] = round(closes(b)[PRE_DATE], 4)
        except Exception:
            pre["failures"].append(b)
    os.makedirs(OUT, exist_ok=True)
    json.dump(pre, open(os.path.join(OUT, "pre.json"), "w"), indent=0)
    print("pre saved:", len(pre["companies"]), "companies,", len(pre["failures"]), "failures", flush=True)
    return pre


def pct(a, b):
    return round((b / a - 1) * 100, 2)


def build_report(pre):
    # Dec 9 fix: the one-off rule must also read the screen's warning text (pre.json from Dec 9 lacks it).
    L = json.load(open(os.path.join(HERE, "..", "history", "screens", "latest.json")))["rows"]
    for t, c in pre["companies"].items():
        c.setdefault("warnings", (L.get(t) or {}).get("warnings") or [])
    after = {}
    for t in list(pre["companies"]) + list(pre["bench"]):
        try:
            c = closes(t.replace(".", "-"))
            after[t] = {d: v for d, v in c.items() if d > PRE_DATE}
        except Exception:
            pass
    dates = sorted({d for v in after.values() for d in v})
    if not dates:
        print("no post-Fed closes yet", flush=True)
        return
    bench = {b: {d: pct(pre["bench"][b], after[b][d]) for d in dates if d in after.get(b, {})} for b in pre["bench"]}
    spy = bench.get("SPY", {})
    rows = []
    for t, p in pre["companies"].items():
        a = after.get(t, {})
        if not a:
            continue
        mv = {d: pct(p["close"], a[d]) for d in dates if d in a}
        rows.append({"t": t, **{k: p[k] for k in ("name", "sector", "pe", "roe", "de", "mktCap", "gradeA")},
                     "moves": mv, "vsSpy": {d: round(mv[d] - spy[d], 2) for d in mv if d in spy}})
    last = dates[-1]
    first = dates[0]

    def group(key):
        g = {}
        for r in rows:
            k = key(r)
            if k is None or last not in r["moves"]:
                continue
            g.setdefault(k, []).append(r)
        return {k: {"n": len(v), "medianDay1": round(st.median(x["moves"].get(first, 0) for x in v), 2),
                    "medianLatest": round(st.median(x["moves"][last] for x in v), 2)} for k, v in sorted(g.items())}

    def debt_bucket(r):
        de = r.get("de")
        if de is None:
            return None
        return "low debt (D/E < 0.3)" if de < 0.3 else "medium (0.3-1)" if de < 1 else "high debt (D/E >= 1)"

    p = pre["companies"]
    on_sale = [r for r in rows if last in r.get("vsSpy", {}) and r["vsSpy"][last] <= -3
               and p[r["t"]].get("pe") and 0 < p[r["t"]]["pe"] <= 25 and (p[r["t"]].get("roe") or 0) >= 15
               and (p[r["t"]].get("de") is None or p[r["t"]]["de"] <= 0.5) and not p[r["t"]].get("oneOff")
               and not any("one-off" in w for w in (p[r["t"]].get("warnings") or []))]
    on_sale.sort(key=lambda r: r["vsSpy"][last])
    ranked = sorted([r for r in rows if last in r["moves"]], key=lambda r: r["moves"][last])
    rep = {"asOf": dt.date.today().isoformat(), "preDate": PRE_DATE, "postDates": dates, "companies": len(rows),
           "bench": bench, "bySector": group(lambda r: r["sector"]), "byDebt": group(debt_bucket),
           "gradeA": group(lambda r: "Grade A" if r.get("gradeA") else "not Grade A"),
           "worst25": ranked[:25], "best25": ranked[-25:][::-1], "qualityOnSale": on_sale[:40],
           "notes": ["Adjusted closes from Yahoo; Dec 8 close is the last before the 2 PM ET Dec 9 decision.",
                     "Quality-on-sale is a research list, not a buy list."]}
    json.dump(rep, open(os.path.join(OUT, "report.json"), "w"), indent=1)
    print("report:", len(rows), "companies, dates", dates, "SPY", spy, "on sale", len(on_sale), flush=True)


def main():
    path = os.path.join(OUT, "pre.json")
    pre = json.load(open(path)) if os.path.exists(path) else build_pre()
    build_report(pre)


if __name__ == "__main__":
    main()
