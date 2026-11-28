#!/usr/bin/env python3
"""Run any list of tickers through the playbook checks, straight from each company's own SEC filings
(companyfacts), for names the weekly frames screen misses (non-calendar fiscal years, new listings).

Usage (research workflow): TICKERS="NKE PYPL ..." python research/ticker_check.py
Writes research/ticker_check.json.

Per company: business address country (foreign = outside the US, or files 20-F/40-F), TTM revenue,
net income, operating income, diluted EPS, ROE, net margin, debt/equity, P/E from Yahoo price,
price vs 200-day average, 52-week change, and which Grade A rules pass. 5-year EPS growth uses
annual 10-K diluted EPS when 6 years exist. All numbers are as filed; no adjustments.
"""
import datetime as dt
import json
import os
import statistics as st
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA_PX = "Mozilla/5.0 (gss-wire research; personal use)"

REV = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
       "RevenueFromContractWithCustomerIncludingAssessedTax"]
NI = ["NetIncomeLoss", "ProfitLoss"]
OPI = ["OperatingIncomeLoss"]
EPS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]
EQ = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]
DEBT = ["LongTermDebtNoncurrent", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"]
DEBT_CUR = ["LongTermDebtCurrent", "DebtCurrent"]


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def entries(facts, tags, unit):
    for t in tags:
        u = facts.get("us-gaap", {}).get(t, {}).get("units", {}).get(unit)
        if u:
            return [e for e in u if e.get("form") in ("10-K", "10-Q", "10-K/A", "10-Q/A")]
    return []


def ttm(facts, tags, unit="USD"):
    es = [e for e in entries(facts, tags, unit) if "start" in e]
    if not es:
        return None, None
    latest = max(es, key=lambda e: (e["end"], days(e["start"], e["end"])))  # latest period, longest span (year-to-date)
    dur = days(latest["start"], latest["end"])
    if dur > 330:
        return latest["val"], latest["end"]
    end = dt.date.fromisoformat(latest["end"])
    prior = [e for e in es if abs(days(e["end"], (end - dt.timedelta(days=365)).isoformat())) < 15
             and abs(days(e["start"], e["end"]) - dur) < 15]
    fy = [e for e in es if days(e["start"], e["end"]) > 330 and abs(days(e["end"], latest["start"])) < 10]
    if not prior or not fy:
        return None, None
    p = max(prior, key=lambda e: e.get("filed", ""))
    f = max(fy, key=lambda e: e.get("filed", ""))
    return f["val"] + latest["val"] - p["val"], latest["end"]


def instant(facts, tags, unit="USD"):
    es = [e for e in entries(facts, tags, unit) if "start" not in e]
    if not es:
        return None
    return max(es, key=lambda e: (e["end"], e.get("filed", "")))["val"]


def annual_eps(facts):
    es = [e for e in entries(facts, EPS, "USD/shares") if "start" in e and days(e["start"], e["end"]) > 330
          and e.get("form", "").startswith("10-K")]
    by = {}
    for e in es:
        by[e["end"][:4]] = e["val"]
    return [by[k] for k in sorted(by)]


def main():
    contact = os.environ.get("SEC_CONTACT", "").strip()
    syms = os.environ.get("TICKERS", "").split()
    lst = os.path.join(HERE, "ticker_check_list.txt")
    if not syms and os.path.exists(lst):
        syms = open(lst).read().split()
    if not contact or not syms:
        print("need SEC_CONTACT and TICKERS", file=sys.stderr)
        return 1

    def get(url, ua):
        for k in range(4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise
                time.sleep(3 * (k + 1))
            except Exception:
                time.sleep(3 * (k + 1))
        raise RuntimeError("fetch failed " + url)

    tick = json.loads(get("https://www.sec.gov/files/company_tickers.json", contact))
    t2c = {v["ticker"].upper(): int(v["cik_str"]) for v in tick.values()}
    out = {}
    for s in syms:
        row = {"t": s}
        out[s] = row
        cik = t2c.get(s.upper())
        if not cik:
            row["note"] = "not an SEC filer under this ticker"
            continue
        try:
            sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", contact))
            time.sleep(0.15)
            addr = (sub.get("addresses") or {}).get("business") or {}
            forms = set(sub.get("filings", {}).get("recent", {}).get("form", [])[:60])
            row["name"] = sub.get("name")
            row["cik"] = f"{cik:010d}"
            row["loc"] = addr.get("stateOrCountry")
            foreign_forms = bool(forms & {"20-F", "40-F", "6-K"})
            us_states = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR".split())
            row["us"] = (row["loc"] in us_states) and not foreign_forms
            if foreign_forms:
                row["note"] = "files foreign-issuer reports (20-F/40-F/6-K)"
                continue
            facts = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", contact))["facts"]
            time.sleep(0.15)
        except Exception as e:  # noqa: BLE001
            row["note"] = f"SEC data unavailable ({type(e).__name__})"
            continue
        rev, rend = ttm(facts, REV)
        ni, nend = ttm(facts, NI)
        opi, _ = ttm(facts, OPI)
        eps, _ = ttm(facts, EPS, "USD/shares")
        eq = instant(facts, EQ)
        debt = (instant(facts, DEBT) or 0) + (instant(facts, DEBT_CUR) or 0)
        row.update({"periodEnd": nend or rend, "revenue": rev, "netIncome": ni, "opIncome": opi, "epsTTM": eps,
                    "equity": eq})
        if ni is not None and eq and eq > 0:
            row["roe"] = round(100 * ni / eq, 1)
            row["de"] = round(debt / eq, 2)
        if ni is not None and rev:
            row["margin"] = round(100 * ni / rev, 1)
        if ni and opi and ni > 0:
            row["niOverOpi"] = round(ni / opi, 2) if opi > 0 else None
        ae = annual_eps(facts)
        if len(ae) >= 6 and ae[-6] > 0 and ae[-1] > 0:
            row["eps5y"] = round(100 * ((ae[-1] / ae[-6]) ** 0.2 - 1), 1)
        try:
            j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s.replace('.', '-')}?range=1y&interval=1d",
                               UA_PX))["chart"]["result"][0]
            closes = [c for c in j["indicators"]["quote"][0]["close"] if c is not None]
            px = closes[-1]
            row["price"] = round(px, 2)
            row["ma200"] = round(st.mean(closes[-200:]), 2) if len(closes) >= 200 else None
            row["chg52"] = round(100 * (px / closes[0] - 1), 1)
            if eps and eps > 0:
                row["pe"] = round(px / eps, 1)
        except Exception:  # noqa: BLE001
            row["priceNote"] = "price unavailable"
        time.sleep(0.3)
        g = {
            "quality": all([row.get("roe", -1) > 15, row.get("margin", -1) > 10, (row.get("eps5y") or -1) > 10,
                            row.get("de", 9) < 0.5]),
            "pe0to25": row.get("pe") is not None and 0 < row["pe"] <= 25,
            "trend": bool(row.get("ma200") and row.get("price", 0) > row["ma200"] and 0 < row.get("chg52", -1) <= 60),
            "rev500m": (rev or 0) >= 5e8,
            "noOneOff": not (row.get("niOverOpi") and row["niOverOpi"] > 1.25),
        }
        row["checks"] = g
        row["gradeA"] = all(g.values()) and row["us"]
    json.dump({"generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "rows": out},
              open(os.path.join(HERE, "ticker_check.json"), "w"), indent=1)
    for s, r in out.items():
        print(s, json.dumps({k: r.get(k) for k in ("name", "loc", "us", "pe", "roe", "margin", "de", "eps5y", "chg52", "gradeA", "note")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
