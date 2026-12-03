"""Strategy tracker: user-defined stock-picking rules, run weekly, logged, and scored vs SPY.

Pure functions; screens.py supplies company rows and price histories.
"""
import datetime as dt
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC_PATH = os.path.join(HERE, "strategies", "strategies.json")
LEDGER_PATH = os.path.join(HERE, "strategies", "ledger.jsonl")


def ok(v, op, lim):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return False
    return {"<": v < lim, "<=": v <= lim, ">": v > lim, ">=": v >= lim, "==": v == lim}[op]


def passes(m, conds):
    return all(ok(m.get(k), op, lim) for k, op, lim in conds)


def prefilter_universe(spec, rows):
    """Tickers that clear each strategy's no-price checks (so screens.py knows which prices to fetch)."""
    need = set()
    for s in spec["strategies"]:
        for t, m in rows.items():
            if passes(m, s.get("prefilters", [])):
                need.add(t)
    return need


def sector_of(m):
    """2-digit SIC major group (e.g. 63 = insurance carriers, 35 = industrial machinery & computers)."""
    sic = str(m.get("sic") or "")
    return sic[:2] if len(sic) >= 2 else None


US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
                "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def broad_of(m):
    """Broad sector from the SIC code, for caps that the 2-digit groups miss (added 2026-12-02 for composite-v2).
    Energy spans several SIC groups: oil & gas extraction (13xx), petroleum refining (29xx), oilfield machinery
    (3533), pipelines (46xx), natural gas transmission/distribution (4922-4925) and petroleum wholesale (5171-5172)."""
    try:
        sic = int(m.get("sic") or 0)
    except (TypeError, ValueError):
        return None
    if not sic:
        return None
    if 1300 <= sic <= 1399 or 2900 <= sic <= 2999 or sic == 3533 or 4600 <= sic <= 4699 \
            or 4922 <= sic <= 4925 or sic in (5171, 5172):
        return "energy"
    return None


def us_incorporated(m):
    """True/False from the SEC 'stateOfIncorporation' code (US states are two-letter postal codes; foreign
    jurisdictions use codes like X0 = United Kingdom, D0 = Bermuda). None when unknown."""
    inc = (m.get("inc") or "").strip().upper()
    if inc:
        return inc in US_STATES
    # SEC leaves stateOfIncorporation blank for some filers (e.g. Ziff Davis, Teradata): fall back to the
    # business address, which is right for nearly all of them; a foreign HQ still excludes the company.
    hq = (m.get("hq") or "").strip().upper()
    return (hq in US_STATES) if hq else None


def ranked(strategy, rows):
    elig = {t: m for t, m in rows.items() if passes(m, strategy.get("prefilters", [])) and passes(m, strategy.get("filters", []))}
    for k, _, _ in strategy["rank"]:
        elig = {t: m for t, m in elig.items() if m.get(k) is not None}
    if not elig:
        return [], {}
    score = {t: 0.0 for t in elig}
    n = len(elig)
    for k, direction, w in strategy["rank"]:
        order = sorted(elig, key=lambda t: elig[t][k], reverse=(direction == "desc"))
        for i, t in enumerate(order):
            score[t] += w * (i / max(1, n - 1))  # 0 = best
    return sorted(score, key=lambda t: (score[t], t)), score


def pick(strategy, rows):
    order, score = ranked(strategy, rows)
    cap = strategy.get("maxPerSector")
    broad_caps = strategy.get("maxPerBroad") or {}
    us_only = strategy.get("usIncOnly")
    chosen, per, per_broad = [], {}, {}
    for t in order:
        if us_only and us_incorporated(rows[t]) is not True:
            continue  # foreign-incorporated, or incorporation unknown: fail closed
        sec = sector_of(rows[t]) if cap else None
        if cap and sec is not None and per.get(sec, 0) >= cap:
            continue
        br = broad_of(rows[t]) if broad_caps else None
        if br is not None and br in broad_caps and per_broad.get(br, 0) >= broad_caps[br]:
            continue
        chosen.append(t)
        if sec is not None:
            per[sec] = per.get(sec, 0) + 1
        if br is not None:
            per_broad[br] = per_broad.get(br, 0) + 1
        if len(chosen) >= strategy["top"]:
            break
    return [{"t": t, "score": round(score[t], 3), "sector": rows[t].get("industry"), **{k: rows[t].get(k) for k, _, _ in strategy["rank"]}} for t in chosen]


def beta(closes, spy_closes):
    """Beta vs SPY from aligned daily closes ({date: close}), up to the last 2 years, shrunk toward 1
    as in Frazzini & Pedersen's 'Betting Against Beta' (0.6 x raw + 0.4 x 1): raw daily betas are noisy."""
    raw = raw_beta(closes, spy_closes)
    return None if raw is None else 0.6 * raw + 0.4


def raw_beta(closes, spy_closes):
    days = sorted(set(closes) & set(spy_closes))[-505:]
    if len(days) < 120:
        return None
    r = [closes[days[i]] / closes[days[i - 1]] - 1 for i in range(1, len(days))]
    m = [spy_closes[days[i]] / spy_closes[days[i - 1]] - 1 for i in range(1, len(days))]
    mm, rm = sum(m) / len(m), sum(r) / len(r)
    cov = sum((a - rm) * (b - mm) for a, b in zip(r, m))
    var = sum((b - mm) ** 2 for b in m)
    return cov / var if var else None


def read_ledger():
    if not os.path.exists(LEDGER_PATH):
        return []
    with open(LEDGER_PATH) as f:
        return [json.loads(l) for l in f if l.strip()]


def write_ledger(rows):
    with open(LEDGER_PATH, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")


def price_on(series, day, tol=5):
    """Close on `day` or the nearest earlier trading day within tol days."""
    for k in range(tol + 1):
        d = (day - dt.timedelta(days=k)).isoformat()
        if d in series:
            return series[d]
    return None


def log_and_score(spec, rows, today, histories, spy_hist, ledger):
    """Each strategy may name a benchmark (default SPY); its history must be in histories[symbol]."""
    """Append this week's picks (from each strategy's startDate) and fill outcomes whose horizon has passed.
    histories: {ticker: {date_iso: close}}; spy_hist the same for SPY."""
    new = []
    for s in spec["strategies"]:
        if today < dt.date.fromisoformat(s["startDate"]):
            continue
        # weekly cadence: the screens job may run daily in earnings season, but strategies log once a week
        if any(r["strategy"] == s["id"] and 0 <= (today - dt.date.fromisoformat(r["date"])).days < 7 for r in ledger):
            continue
        picks = pick(s, rows)
        bench = s.get("benchmark", "SPY")
        bh = spy_hist if bench == "SPY" else histories.get(bench, {})
        spy_px = price_on(bh, today)
        entry = {"strategy": s["id"], "date": today.isoformat(), "bench": bench, "spyAt": spy_px, "out": {},
                 "picks": [{"t": p["t"], "px": price_on(histories.get(p["t"], {}), today)} for p in picks]}
        new.append(entry)
    ledger = ledger + new
    scored = 0
    for e in ledger:
        spec_s = next((s for s in spec["strategies"] if s["id"] == e["strategy"]), None)
        hs = spec_s["horizonsWeeks"] if spec_s else [13, 26, 52]
        d0 = dt.date.fromisoformat(e["date"])
        for h in hs:
            k = str(h)
            if k in e["out"]:
                continue
            d1 = d0 + dt.timedelta(weeks=h)
            if d1 > today:
                continue
            bench = e.get("bench", "SPY")
            spy1 = price_on(spy_hist if bench == "SPY" else histories.get(bench, {}), d1)
            if not spy1 or not e.get("spyAt"):
                continue
            # Total return (decided 2026-11-30): histories are adjusted closes, which Yahoo rescales after each
            # dividend, so entry prices are re-read from the same history as the exit price. The logged px is kept
            # for audit and used only if the history no longer reaches back to the entry date.
            spy0 = price_on(spy_hist if bench == "SPY" else histories.get(bench, {}), d0) or e["spyAt"]
            ex, missing = [], 0
            for p in e["picks"]:
                h = histories.get(p["t"], {})
                p1 = price_on(h, d1)
                p0 = price_on(h, d0) or p.get("px")
                if p1 and p0:
                    ex.append((p1 / p0) / (spy1 / spy0) - 1)
                else:
                    missing += 1
            if not ex:
                continue
            e["out"][k] = {"meanExcess": round(sum(ex) / len(ex), 4), "beat": sum(1 for x in ex if x > 0), "n": len(ex),
                           "missing": missing, "basis": "total return"}
            scored += 1
    return ledger, new, scored


def tickers_to_price(ledger, today):
    """Past picks still awaiting an outcome need prices too."""
    out = set()
    for e in ledger:
        if len(e["out"]) < 3 and (today - dt.date.fromisoformat(e["date"])).days < 400:
            out.update(p["t"] for p in e["picks"])
    return out
