"""Bluesky cashtag sampler (paper-only prediction lab, started 2026-12-19).

Each run listens to the public Bluesky Jetstream firehose for SAMPLE_SECONDS,
counts every post and every cashtag ($TICKER) that names a ticker on our lists,
and appends one line to research/social/counts.jsonl.

No trading. The data feeds one pre-registered test (research/social/SPEC.md),
scored only after enough events have built up.
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(HERE, "social")
OUT = os.path.join(OUT_DIR, "counts.jsonl")
JETSTREAM = ("wss://jetstream2.us-east.bsky.network/subscribe"
             "?wantedCollections=app.bsky.feed.post")
SAMPLE_SECONDS = int(os.environ.get("SAMPLE_SECONDS", "540"))
CASHTAG = re.compile(r"(?<![A-Za-z0-9])\$([A-Za-z]{1,5})(?![A-Za-z0-9])")
EXTRA = ["SPY", "VTI", "QQQ", "GLD", "SLV", "SPCX", "XE", "FRVO", "CLBT", "MRNA",
         "PLTR", "MU", "TSLA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "AVGO"]


FROZEN = os.path.join(OUT_DIR, "universe.json")


def universe(cfg_path=os.path.join(ROOT, "config.json"), frozen=FROZEN):
    """Tickers we count. Frozen in research/social/universe.json when the spec was
    written (2026-12-19), so tier changes don't move the test. Any change is logged
    in SPEC.md. Falls back to config only if the frozen file is missing."""
    try:
        return set(json.load(open(frozen))["tickers"])
    except (OSError, ValueError, KeyError):
        pass
    try:
        cfg = json.load(open(cfg_path))
    except (OSError, ValueError):
        cfg = {}
    names = set(EXTRA)
    for key in ("shortlist", "watch_notes"):
        names.update((cfg.get(key) or {}).keys())
    names.update(cfg.get("watch_extra") or [])
    names.update(cfg.get("stocks") or [])
    return {n.upper() for n in names if isinstance(n, str) and n.isalpha() and len(n) <= 5}


def tags_in(text, allowed):
    """Cashtags in one post that are on our list; each ticker counted once per post."""
    found = {m.group(1).upper() for m in CASHTAG.finditer(text or "")}
    return found & allowed


def tally(messages, allowed):
    """messages: iterable of raw Jetstream JSON strings. Returns the run's counts."""
    posts = en = 0
    tags = {}
    for raw in messages:
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        c = ev.get("commit") or {}
        if ev.get("kind") != "commit" or c.get("operation") != "create":
            continue
        rec = c.get("record") or {}
        posts += 1
        if "en" in (rec.get("langs") or []):
            en += 1
        for t in tags_in(rec.get("text"), allowed):
            tags[t] = tags.get(t, 0) + 1
    return {"posts": posts, "en": en, "tags": dict(sorted(tags.items()))}


def stream(seconds):
    from websockets.sync.client import connect
    end = time.time() + seconds
    with connect(JETSTREAM, open_timeout=20, max_size=2 ** 20) as ws:
        while time.time() < end:
            try:
                yield ws.recv(timeout=max(0.1, min(10, end - time.time())))
            except TimeoutError:
                continue


def main():
    allowed = universe()
    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t0 = time.time()
    try:
        row = tally(stream(SAMPLE_SECONDS), allowed)
        row["ok"] = True
    except Exception as e:  # keep a record of failed samples so gaps are visible
        row = {"posts": 0, "en": 0, "tags": {}, "ok": False, "error": type(e).__name__}
    row.update(start=start, seconds=round(time.time() - t0), universe=len(allowed))
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, "a") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps(row)[:500])
    return 0 if row["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
