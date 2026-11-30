#!/usr/bin/env python3
"""gss-wire: a personal, always-on news wire.

Every run (GitHub Actions, every 5 minutes) it checks:
  1. SEC EDGAR filings for each company in config.json (official, free)
  2. Federal Reserve monetary-policy press releases (official RSS)
  3. Headlines from Google News RSS, kept only when they come from a trusted
     outlet and mention something that can move a stock
New items go to your phone through ntfy. Everything seen is appended to
wire_log.jsonl so Claude's daily analyzer run can read it.

Standard library only. Secrets come from environment variables:
  NTFY_TOPIC   your private ntfy channel name (optional if Telegram is set)
  TELEGRAM_TOKEN / TELEGRAM_CHAT_ID   optional second channel (bot token from @BotFather + your chat id)
  SEC_CONTACT  "Your Name your@email.com" (the SEC asks automated tools to identify themselves)
"""
import datetime as dt
import email.utils
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import market_watch

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
STATE_PATH = os.path.join(HERE, "state.json")
LOG_PATH = os.path.join(HERE, "wire_log.jsonl")
QUEUE_PATH = os.path.join(HERE, "digest_queue.jsonl")  # pushed + held-for-digest items, kept 21 days
QUEUE_DAYS = 21


def push_allowed(cfg, prio, asset=None):
    """push_policy (decided 2026-11-30): mode 'urgent' pushes only priority >= min_priority (5: urgent 8-K items,
    Fed rate decisions) or items about something held (holdings list); everything else waits for the Sunday digest.
    Mode 'all' (or no policy) keeps the old behaviour."""
    pol = (cfg or {}).get("push_policy") or {}
    if pol.get("mode") != "urgent":
        return True
    return int(prio) >= int(pol.get("min_priority", 5)) or (asset is not None and asset in set(pol.get("holdings", [])))
LOG_KEEP = 1500
SEEN_DAYS = 45
GENERIC_UA = "gss-wire/1.0 (personal news monitor; +https://github.com)"

FORM_RULES = {
    # form: (priority, plain-English label)
    "8-K": (3, "8-K current report"),
    "8-K/A": (3, "8-K amendment"),
    "6-K": (3, "6-K report (foreign company: often earnings or news)"),
    "10-Q": (3, "10-Q quarterly report"),
    "10-K": (3, "10-K annual report"),
    "20-F": (3, "20-F annual report"),
    "40-F": (3, "40-F annual report"),
    "SC 13D": (4, "13D: a big holder plans to push for change"),
    "SC 13D/A": (3, "13D amendment from a big holder"),
    "425": (4, "425: merger or deal communication"),
    "SC TO-T": (5, "Tender offer for the company's shares"),
    "SC 14D9": (4, "Company response to a tender offer"),
    "NT 10-Q": (4, "Late quarterly report notice"),
    "NT 10-K": (4, "Late annual report notice"),
}
ITEMS = {
    "1.01": "new material agreement", "1.02": "agreement terminated", "1.03": "bankruptcy",
    "1.05": "cybersecurity incident", "2.01": "acquisition or sale completed", "2.02": "earnings results",
    "2.03": "new debt", "2.04": "debt acceleration", "2.05": "restructuring or exit costs", "2.06": "asset impairment",
    "3.01": "delisting notice", "3.02": "unregistered share sale", "3.03": "shareholder rights changed",
    "4.01": "auditor change", "4.02": "past financials no longer reliable", "5.01": "change in control",
    "5.02": "executive or director change", "5.03": "bylaws change", "5.07": "shareholder vote results",
    "7.01": "Reg FD disclosure", "8.01": "other events", "9.01": "exhibits",
}
URGENT_ITEMS = {"1.03", "1.05", "2.04", "2.06", "3.01", "4.01", "4.02", "5.01"}
HIGH_ITEMS = {"2.02", "5.02", "2.01", "2.05"}

STRONG = re.compile(
    r"\b(probe|investigat\w*|subpoena\w*|sec\b|doj\b|lawsuit|sues|sued|fraud|indict\w*|charged|"
    r"resign\w*|steps? down|ousted|fired|appoint\w*|names? (new )?(ceo|cfo|chief)|ceo|cfo|"
    r"guidance|outlook|forecast\w*|earnings|results|profit|revenue|beats?|miss(es|ed)?|"
    r"downgrad\w*|upgrad\w*|price target|acquir\w*|acquisition|merger|takeover|buyout|bid\b|stake|"
    r"spin-?off|separation|dividend|buyback|repurchase|offering|bankrupt\w*|default\w*|recall\w*|"
    r"halt\w*|suspend\w*|delist\w*|export|ban\w*|sanction\w*|tariff\w*|strike|outage|explosion|"
    r"cyber\w*|breach|hack\w*|record|plunge\w*|soar\w*|surge\w*|tumble\w*|crash\w*|slump\w*|jump\w*|"
    r"sink\w*|sank|rall(y|ies|ied)|selloff|sell-off|lowest|highest)\b",
    re.I,
)
METALS_STRICT = re.compile(
    r"\b(record|plunge\w*|soar\w*|surge\w*|tumble\w*|crash\w*|slump\w*|biggest|lowest|highest|"
    r"central bank\w*|fed\b|federal reserve|rate (hike|cut)|ratio)\b",
    re.I,
)


# ---------------------------------------------------------------- utilities
def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def http_get(url, ua=GENERIC_UA, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def ntfy_push(topic, title, message, priority=3, tags=None, click=None):
    body = {"topic": topic, "title": title[:120], "message": message[:900], "priority": int(priority)}
    if tags:
        body["tags"] = tags
    if click:
        body["click"] = click
    req = urllib.request.Request(
        "https://ntfy.sh/",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": GENERIC_UA},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def telegram_push(token, chat_id, title, message, priority=3, click=None):
    icon = "\U0001F6A8 " if int(priority) >= 5 else ("\u26A0\uFE0F " if int(priority) >= 4 else "")
    text = f"{icon}{title[:120]}\n{message[:900]}"
    if click:
        text += f"\n{click}"
    body = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True,
            "disable_notification": int(priority) <= 2}
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": GENERIC_UA},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def norm_words(title):
    t = re.sub(r"\s+-\s+[^-]+$", "", title.lower())  # drop " - Source"
    return {w for w in re.findall(r"[a-z0-9$%.]+", t) if len(w) > 2}


def similar(a, b, cut=0.6):
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= cut


def local_hour(ts, tzname):
    if ZoneInfo is None:
        return ts.hour
    return ts.astimezone(ZoneInfo(tzname)).hour


def in_quiet_hours(ts, cfg):
    q = cfg.get("quiet_hours") or {}
    if not q:
        return False
    h = local_hour(ts, cfg.get("timezone", "UTC"))
    s, e = q.get("start", 21), q.get("end", 5)
    return (h >= s or h < e) if s > e else (s <= h < e)


# ---------------------------------------------------------------- sources
def sec_items(company, raw_json):
    """Turn EDGAR's submissions JSON into wire items."""
    data = json.loads(raw_json)
    rec = data.get("filings", {}).get("recent", {})
    out = []
    n = len(rec.get("accessionNumber", []))
    cik_int = int(company["cik"])
    for i in range(min(n, 40)):
        acc = rec["accessionNumber"][i]
        form = rec["form"][i]
        items = [x.strip() for x in (rec.get("items", [""] * n)[i] or "").split(",") if x.strip()]
        doc = (rec.get("primaryDocument", [""] * n)[i] or "")
        url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc.replace('-', '')}/{doc}" if doc else \
              f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={company['cik']}"
        rule = FORM_RULES.get(form)
        prio, label = (rule if rule else (0, form))
        if form in ("8-K", "8-K/A") and items:
            if any(x in URGENT_ITEMS for x in items):
                prio = 5
            elif any(x in HIGH_ITEMS for x in items):
                prio = 4
            words = [ITEMS.get(x, x) for x in items if x != "9.01"]
            if words:
                label = f"{form}: " + "; ".join(words)
        out.append({
            "id": f"sec:{acc}", "source": "SEC EDGAR", "kind": "filing", "asset": company["ticker"],
            "date": rec["filingDate"][i], "title": f"{company['name']} filed {label}",
            "form": form, "items": items, "url": url, "priority": prio,
            "when": dt.datetime.fromisoformat(rec["filingDate"][i]).replace(tzinfo=dt.timezone.utc),
        })
    return out


# ---------------------------------------------------------------- insider trades (Form 4)
def _tx(el, path):
    v = el.find(path)
    return (v.text or "").strip() if v is not None and v.text else ""


def form4_xml_url(url):
    """EDGAR's primaryDocument for a Form 4 is the styled view (xslF345X05/x.xml); the raw XML drops that folder."""
    return re.sub(r"/xslF345X\d+/", "/", url)


def parse_form4(raw_xml):
    """Return {owner, role, ceoish, buys:[...], sells_value, planned} from a Form 4 XML."""
    root = ET.fromstring(raw_xml)
    owners, roles, ceoish = [], [], False
    for ro in root.iter("reportingOwner"):
        owners.append(_tx(ro, "reportingOwnerId/rptOwnerName"))
        rel = ro.find("reportingOwnerRelationship")
        if rel is None:
            continue
        flag = lambda tag: _tx(rel, tag).lower() in ("1", "true")
        title = _tx(rel, "officerTitle")
        if flag("isOfficer") and title:
            roles.append(title)
            if re.search(r"\b(ceo|chief executive|cfo|chief financial|president|chair)", title, re.I):
                ceoish = True
        elif flag("isDirector"):
            roles.append("Director")
        elif flag("isTenPercentOwner"):
            roles.append("10% owner")
    buys, sells_value = [], 0.0
    for t in root.iter("nonDerivativeTransaction"):
        code = _tx(t, "transactionCoding/transactionCode")
        try:
            sh = float(_tx(t, "transactionAmounts/transactionShares/value") or 0)
            px = float(_tx(t, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
        if code == "P":
            buys.append({"shares": sh, "price": px, "value": sh * px, "date": _tx(t, "transactionDate/value")})
        elif code == "S":
            sells_value += sh * px
    planned = _tx(root, "aff10b5One").lower() in ("1", "true")
    return {"owner": "; ".join(o for o in owners if o) or "An insider", "role": ", ".join(dict.fromkeys(roles)) or "insider",
            "ceoish": ceoish, "buys": buys, "sells_value": sells_value, "planned": planned}


def money(v):
    return f"${v/1e6:.1f}M" if v >= 1e6 else f"${v/1e3:.0f}k" if v >= 1e3 else f"${v:.0f}"


def describe_form4(ticker, f, cluster_n):
    """Decide priority and wording for a parsed Form 4. Only open-market purchases (code P) push."""
    if f["buys"]:
        val = sum(b["value"] for b in f["buys"])
        sh = sum(b["shares"] for b in f["buys"])
        avg = val / sh if sh else 0
        title = f"{ticker} insider buy: {f['owner'].title()} ({f['role']}) bought {sh:,.0f} shares at about ${avg:,.2f} ({money(val)})"
        notes = []
        # Every open-market buy of $10k+ gets the same normal priority. Backtest of all Form 4s 2006-2025
        # (research/insider_backtest.py): clusters (2-3+ insiders in a week or month) and $100k+ CEO/CFO buys
        # did no better than single buys, so they are noted but not escalated.
        prio = 3 if val >= 10_000 else 0
        if cluster_n >= 1:
            notes.append(f"{cluster_n + 1} insiders buying within 30 days")
        if f["planned"]:
            prio = min(prio, 3)
            notes.append("pre-planned 10b5-1 trade, less informative")
        if val < 10_000:
            notes.append("small buy: logged only")
        return prio, title + (" · " + "; ".join(notes) if notes else ""), val
    if f["sells_value"]:
        return 0, f"{ticker} insider sale: {f['owner'].title()} ({f['role']}) sold {money(f['sells_value'])}", 0
    return 0, None, 0


def rss_items(raw_xml):
    """Parse RSS 2.0 items: title, link, pubDate, source."""
    root = ET.fromstring(raw_xml)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link).strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None and src_el.text else ""
        pub = it.findtext("pubDate") or ""
        try:
            when = email.utils.parsedate_to_datetime(pub)
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
        except (TypeError, ValueError):
            when = None
        if title:
            out.append({"title": title, "link": link, "guid": guid, "source": source, "when": when})
    return out


def news_url(query):
    q = urllib.parse.quote(f"{query} when:2d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def news_items(subject, raw_xml, cfg, strict=False):
    trusted = {s.lower() for s in cfg.get("trusted_sources", [])}
    out = []
    for r in rss_items(raw_xml):
        headline = re.sub(r"\s+-\s+[^-]+$", "", r["title"]).strip()
        src = r["source"] or (r["title"].rsplit(" - ", 1)[-1] if " - " in r["title"] else "")
        ok_src = src.lower() in trusted
        pattern = METALS_STRICT if strict else STRONG
        strong = bool(pattern.search(headline))
        out.append({
            "id": "news:" + r["guid"][-160:], "source": src or "news", "kind": "news", "asset": subject,
            "date": (r["when"] or now_utc()).date().isoformat(), "title": headline, "url": r["link"],
            "priority": 3 if (ok_src and strong) else 0, "trusted": ok_src, "strong": strong, "when": r["when"],
        })
    return out


def fed_items(raw_xml):
    out = []
    for r in rss_items(raw_xml):
        t = r["title"]
        prio = 5 if re.search(r"FOMC statement|federal funds|rate decision|monetary policy statement", t, re.I) else 4
        out.append({
            "id": "fed:" + r["guid"], "source": "Federal Reserve", "kind": "fed", "asset": "MACRO",
            "date": (r["when"] or now_utc()).date().isoformat(), "title": t, "url": r["link"], "priority": prio,
            "when": r["when"],
        })
    return out


# ---------------------------------------------------------------- core run
def run(cfg, state, fetch, push, ts=None, sec_contact=None, sleep=time.sleep):
    """One pass. Returns (state, log_lines, pushes). fetch(url, ua) -> bytes; push(title, msg, prio, tags, click)."""
    ts = ts or now_utc()
    first = not state.get("seen") and not state.get("lastRun")
    state.setdefault("seen", {})
    state.setdefault("seeded", [])
    state.setdefault("errors", {})
    state.setdefault("recent_titles", [])
    state.setdefault("news_count", {})
    today = ts.astimezone(ZoneInfo(cfg.get("timezone", "UTC"))).date().isoformat() if ZoneInfo else ts.date().isoformat()
    if state.get("news_count_day") != today:
        state["news_count"], state["news_count_day"] = {}, today

    collected, problems, fetched_ok = [], [], set()

    def guard(name, fn):
        try:
            res = fn()
            if state["errors"].get(name):
                state["errors"][name] = 0
            for r in res:
                r["_src"] = name
            fetched_ok.add(name)
            return res
        except Exception as e:  # keep going if one source fails
            state["errors"][name] = state["errors"].get(name, 0) + 1
            if state["errors"][name] == 12:  # about an hour of failures at 5-minute runs
                problems.append(f"{name}: {type(e).__name__}")
            return []

    if sec_contact:
        for c in cfg["companies"]:
            url = f"https://data.sec.gov/submissions/CIK{c['cik']}.json"
            collected += guard(f"SEC {c['ticker']}", lambda c=c, url=url: sec_items(c, fetch(url, sec_contact)))
            sleep(0.25)  # far under the SEC's 10 requests per second
    elif not state.get("warned_no_sec"):
        problems.append("SEC filings are off: add the SEC_CONTACT secret")
        state["warned_no_sec"] = True

    if cfg.get("fed_feed"):
        collected += guard("Fed", lambda: fed_items(fetch(cfg["fed_feed"], GENERIC_UA)))

    for c in cfg["companies"]:
        collected += guard(f"News {c['ticker']}", lambda c=c: news_items(c["ticker"], fetch(news_url(c["news_query"]), GENERIC_UA), cfg))
    for t in cfg.get("topics", []):
        collected += guard(f"News {t['key']}", lambda t=t: news_items(t["key"], fetch(news_url(t["news_query"]), GENERIC_UA), cfg, strict=t.get("strict")))

    # Insider trades: open each NEW Form 4 (from an already-seeded SEC source, under 36 hours old).
    state.setdefault("insider_buys", [])
    if sec_contact and not first:
        opened = 0
        for it in collected:
            if it.get("form") != "4" or it["id"] in state["seen"] or it["_src"] not in state["seeded"]:
                continue
            if it.get("when") and (ts - it["when"]).total_seconds() > 36 * 3600:
                continue
            if opened >= 20:
                break
            opened += 1
            try:
                f = parse_form4(fetch(form4_xml_url(it["url"]), sec_contact))
            except Exception:
                it["title"] += " (couldn't read the Form 4)"
                continue
            finally:
                sleep(0.25)
            mcut = (ts - dt.timedelta(days=30)).date().isoformat()
            cluster = {b["owner"] for b in state["insider_buys"] if b["t"] == it["asset"] and b["d"] >= mcut and b["owner"] != f["owner"]}
            prio, title, val = describe_form4(it["asset"], f, len(cluster))
            if title:
                it["title"], it["priority"], it["kind"] = title, prio, "insider"
            if f["buys"] and val >= 10_000:
                state["insider_buys"].append({"t": it["asset"], "owner": f["owner"], "d": it["date"], "v": round(val)})
        cut90 = (ts - dt.timedelta(days=90)).date().isoformat()
        state["insider_buys"] = [b for b in state["insider_buys"] if b["d"] >= cut90][-200:]

    quiet = in_quiet_hours(ts, cfg)
    lim = cfg.get("limits", {})
    per_day = lim.get("news_pushes_per_company_per_day", 4)
    per_run = lim.get("news_pushes_per_company_per_run", 1)
    run_count, log_lines, pushes = {}, [], []
    stamp = ts.isoformat(timespec="seconds")
    recent = [(set(r["w"]), r["t"]) for r in state["recent_titles"]]

    for it in collected:
        if it["id"] in state["seen"]:
            continue
        state["seen"][it["id"]] = stamp
        pushed = False
        reason = ""
        age_h = (ts - it["when"]).total_seconds() / 3600 if it.get("when") else 0
        if first or it["_src"] not in state["seeded"]:
            reason = "first check of this source: marked as already seen"
        elif age_h > 36:
            reason = "older than 36 hours: logged only"
        elif it["priority"] <= 0:
            reason = "logged only"
        elif quiet and it["priority"] < cfg.get("quiet_hours", {}).get("min_priority", 4):
            reason = "quiet hours: logged only"
        else:
            words = norm_words(it["title"])
            if it["kind"] == "news":
                a = it["asset"]
                if any(similar(words, w) for w, _ in recent):
                    reason = "same story already sent"
                elif state["news_count"].get(a, 0) >= per_day or run_count.get(a, 0) >= per_run:
                    reason = "news limit reached: logged only"
            if not reason and not push_allowed(cfg, it["priority"], it.get("asset")):
                reason = "urgent-only mode: held for the Sunday digest"
                it["_held"] = True
            if not reason:
                tag = {"filing": ["page_facing_up"], "fed": ["bank"], "news": ["newspaper"], "insider": ["moneybag"]}[it["kind"]]
                if it["priority"] >= 5:
                    tag = ["rotating_light"] + tag
                push(f"{it['asset']} · {it['source']}", it["title"], it["priority"], tag, it["url"])
                pushed = True
                pushes.append(it)
                if it["kind"] == "news":
                    a = it["asset"]
                    state["news_count"][a] = state["news_count"].get(a, 0) + 1
                    run_count[a] = run_count.get(a, 0) + 1
                recent.append((words, stamp))
        entry = {k: it.get(k) for k in ("id", "date", "kind", "asset", "source", "title", "url", "priority", "form", "items")}
        entry.update(seenAt=stamp, pushed=pushed, note=reason)
        if it.get("_held"):
            entry["held"] = True
        log_lines.append({k: v for k, v in entry.items() if v not in (None, [], "")})

    # Price snapshot for the analyzer (every pass, day and night)
    if (cfg.get("watch") or {}).get("enabled"):
        try:
            got, of = market_watch.snapshot(cfg, state, fetch, ts)
            state["errors"]["quotes"] = 0 if got >= of // 2 else state["errors"].get("quotes", 0) + 1
        except Exception:
            state["errors"]["quotes"] = state["errors"].get("quotes", 0) + 1
        if state["errors"].get("quotes") == 6:
            problems.append("price snapshot: Yahoo quotes failing for 6 runs in a row")

    # Market-hours watch (price moves, volume, trend, Grade A changes) - see market_watch.py
    if (cfg.get("watch") or {}).get("enabled") and not first:
        day_old = [it for it in collected if it.get("when") and (ts - it["when"]).total_seconds() < 86400]

        def extra_why(sym, name):
            q = f'"{name}"' if name else f'"{sym}" stock'
            got = news_items(sym, fetch(news_url(q), GENERIC_UA), cfg)
            return [g for g in got if g.get("when") and (ts - g["when"]).total_seconds() < 86400]
        try:
            w_pushes, w_logs = market_watch.run_watch(cfg, state, fetch, ts, day_old, extra_why)
            state["errors"]["watch"] = 0
        except Exception as e:
            w_pushes, w_logs = [], []
            state["errors"]["watch"] = state["errors"].get("watch", 0) + 1
            if state["errors"]["watch"] == 6:
                problems.append(f"market watch: {type(e).__name__}: {e}")
        for title, msg, prio, tags, click in w_pushes:
            if push_allowed(cfg, prio):
                push(title, msg, prio, tags, click)
                pushes.append({"title": title, "kind": "watch"})
                log_lines.append({"id": f"watch:{stamp}:{title[:40]}", "date": stamp[:10], "kind": "watch", "asset": "WATCH",
                                  "title": title, "priority": prio, "seenAt": stamp, "pushed": True, "note": "watch alert"})
            else:
                log_lines.append({"id": f"watch:{stamp}:{title[:40]}", "date": stamp[:10], "kind": "watch", "asset": "WATCH",
                                  "title": title, "priority": prio, "seenAt": stamp, "pushed": False, "held": True,
                                  "note": "urgent-only mode: held for the Sunday digest", "url": click})
        log_lines += w_logs

    for src in sorted(fetched_ok):
        if src not in state["seeded"]:
            state["seeded"].append(src)
    if first:
        n = len(cfg["companies"])
        push("gss-wire is live", f"Watching {n} companies, the Fed and gold/silver headlines. "
             f"Filed {len(collected)} existing items as already seen. New ones will ping you here.", 3, ["white_check_mark"], None)
    for p in problems:
        push("gss-wire needs attention", p, 3, ["warning"], None)

    # prune memory
    cutoff = (ts - dt.timedelta(days=SEEN_DAYS)).isoformat(timespec="seconds")
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    tcut = (ts - dt.timedelta(days=3)).isoformat(timespec="seconds")
    state["recent_titles"] = [{"w": sorted(w), "t": t} for w, t in recent if t >= tcut][-300:]
    state["lastRun"] = stamp
    state["lastCounts"] = {"checked": len(collected), "new": len(log_lines), "pushed": len(pushes)}
    return state, log_lines, pushes


def append_queue(lines, now=None):
    """Digest queue: every pushed or held item, trimmed to QUEUE_DAYS (the main log keeps only LOG_KEEP lines)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    cut = (now - dt.timedelta(days=QUEUE_DAYS)).isoformat()
    keep = []
    if os.path.exists(QUEUE_PATH):
        with open(QUEUE_PATH, encoding="utf-8") as f:
            for line in f:
                try:
                    l = json.loads(line)
                except ValueError:
                    continue
                if l.get("seenAt", "") >= cut:
                    keep.append(l)
    keep += [l for l in lines if l.get("pushed") or l.get("held")]
    with open(QUEUE_PATH, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(l, ensure_ascii=False, sort_keys=True) + "\n" for l in keep))


def append_log(lines):
    old = []
    if os.path.exists(LOG_PATH):
        with open(LOG_PATH, encoding="utf-8") as f:
            old = f.read().splitlines()
    new = old + [json.dumps(l, ensure_ascii=False, sort_keys=True) for l in lines]
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(new[-LOG_KEEP:]) + ("\n" if new else ""))


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    tg_token = os.environ.get("TELEGRAM_TOKEN", "").strip().strip("<>").strip()
    if tg_token.lower().startswith("bot") and tg_token[3:4].isdigit():
        tg_token = tg_token[3:]  # pasted with the 'bot' prefix
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not topic and not (tg_token and tg_chat):
        print("No NTFY_TOPIC or TELEGRAM_TOKEN/TELEGRAM_CHAT_ID secret; nothing to send to.", file=sys.stderr)
        return 1
    sec_contact = os.environ.get("SEC_CONTACT", "").strip() or None
    cfg = load_json(CONFIG_PATH, None)
    state = load_json(STATE_PATH, {})

    def fetch(url, ua):
        return http_get(url, ua)

    def push(title, msg, prio, tags, click):
        sent, last_err = 0, None
        if topic:
            try:
                ntfy_push(topic, title, msg, prio, tags, click); sent += 1
            except Exception as e:  # keep going so the other channel still fires
                last_err = e
        if tg_token and tg_chat:
            try:
                telegram_push(tg_token, tg_chat, title, msg, prio, click); sent += 1
            except Exception as e:
                last_err = e
        if not sent and last_err:
            raise last_err

    state, lines, pushes = run(cfg, state, fetch, push, sec_contact=sec_contact)
    append_log(lines)
    append_queue(lines)
    save_json(STATE_PATH, state)
    print(json.dumps(state.get("lastCounts", {})), "errors:", {k: v for k, v in state["errors"].items() if v})
    return 0


if __name__ == "__main__":
    sys.exit(main())
