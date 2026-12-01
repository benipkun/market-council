"""One price for every holding, read from two free real-time sources (CNBC and Nasdaq) and written into the books.

1 Dec 2026: the first source (Cboe) was blocked, and the spare one worked once a day and stamped a 13:59 price 21:00, so it
looked newer than every later price that day. Now:
  - each price carries the time of its own trade, and a stamp in the future never blocks a newer price;
  - only regular-hours prices in US dollars are used;
  - the two sources are compared: more than 2% apart changes nothing and is shown, and so does a one-source move of 25% or more;
  - when no fresh price can be read, the old one keeps its own time and says so.
The prices job runs this every 15 minutes while the US market is open, and the health job at once when the app's "Refresh
prices" button leaves a request in requests/. Only prices and values change: share counts, cost and cash are never touched.
Standard library only.
"""
import datetime
import glob
import json
import math
import os
import re
import sys
import urllib.request

ROOT = os.environ.get("MC_ROOT", ".")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
UTC = datetime.timezone.utc
APART, JUMP, MAX_AGE_DAYS = 0.02, 0.25, 5
NONE = "No fresh price from CNBC or Nasdaq."


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(s):
    try:
        t = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t.astimezone(UTC) if t.tzinfo else None
    except ValueError:
        return None


def number(x):
    try:
        v = float(re.sub(r"[$,\s]", "", str(x)))
        return v if math.isfinite(v) and v > 0 else None
    except ValueError:
        return None


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def read_cnbc(d):
    out = {}
    q = ((d.get("FormattedQuoteResult") or {}).get("FormattedQuote") or []) if isinstance(d, dict) else []
    for x in q if isinstance(q, list) else [q]:
        if not isinstance(x, dict):
            continue
        # "-0500" needs its colon for older Python versions
        t = when(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(x.get("last_time") or "")))
        px = number(x.get("last"))
        if x.get("symbol") and px and t:
            out[x["symbol"]] = {"px": px, "at": iso(t), "ccy": x.get("currencyCode")}
    return out


def new_york(t):
    """New York wall time to UTC. Summer time runs from the second Sunday of March to the first Sunday of November, 2 am."""
    def sunday(month, n):
        first = datetime.datetime(t.year, month, 1, 2)
        return first + datetime.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    return (t + datetime.timedelta(hours=4 if sunday(3, 2) <= t < sunday(11, 1) else 5)).replace(tzinfo=UTC)


def read_nasdaq(d):
    """The regular-hours price: the main figure while the market is open, otherwise the official close (second figure)."""
    x = d.get("data") if isinstance(d, dict) else None
    if not isinstance(x, dict):
        return None
    p = x.get("primaryData" if str(x.get("marketStatus")) == "Open" else "secondaryData")
    if not isinstance(p, dict):
        return None
    m = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4}) (\d{1,2}:\d\d [AP]M) ET", str(p.get("lastTradeTimestamp") or ""))
    px = number(p.get("lastSalePrice"))
    if not m or not px:
        return None
    # asked for as a US-listed stock: these are always priced in dollars
    return {"px": px, "at": iso(new_york(datetime.datetime.strptime(" ".join(m.groups()), "%b %d, %Y %I:%M %p"))), "ccy": "USD"}


def sources(tickers):
    cnbc, nasdaq = {}, {}
    try:
        cnbc = read_cnbc(fetch("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols=%s&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
                               % "%7C".join(tickers)))
    except Exception:
        pass
    for t in tickers:
        try:
            x = read_nasdaq(fetch("https://api.nasdaq.com/api/quote/%s/info?assetclass=stocks" % t))
            if x:
                nasdaq[t] = x
        except Exception:
            pass
    return cnbc, nasdaq


def usable(q, now, after=None):
    if not isinstance(q, dict) or q.get("ccy") != "USD" or not number(q.get("px")):
        return None
    t = when(q.get("at"))
    if not t or t > now + datetime.timedelta(minutes=2) or t < now - datetime.timedelta(days=MAX_AGE_DAYS) or (after and t < after):
        return None
    return {"px": float(q["px"]), "at": t}


def choose(a, b, old=None):
    """The price to use from CNBC (a) and Nasdaq (b): (price, trade time, source, note). No price comes with the reason."""
    if a and b:
        if abs(a["px"] / b["px"] - 1) > APART:
            return None, None, None, "Sources disagree (CNBC $%.2f, Nasdaq $%.2f), so the older price is kept." % (a["px"], b["px"])
        return a["px"], a["at"], "CNBC, checked with Nasdaq", None
    one = a or b
    if not one:
        return None, None, None, NONE
    name = "CNBC" if a else "Nasdaq"
    if old and abs(one["px"] / old - 1) >= JUMP:
        return None, None, None, "Only %s could be read, and its price ($%.2f) is 25%% or more away, so the older price is kept." % (name, one["px"])
    return one["px"], one["at"], name + " only", None


def quote(t, now=None):
    """(price, trade time) of one share for the other jobs, or (None, None)."""
    now = now or datetime.datetime.now(UTC)
    try:
        c, n = sources([t])
        px, at, _, _ = choose(usable(c.get(t), now), usable(n.get(t), now))
        return (px, iso(at)) if px else (None, None)
    except Exception:
        return None, None


def market_open(now):
    # US regular hours, Monday to Friday, 13:30 to 21:00 UTC (winter); a request from the app refreshes at any time
    if now.weekday() >= 5:
        return False
    m = now.hour * 60 + now.minute
    return 13 * 60 + 30 <= m <= 21 * 60 + 20


def refresh(snap, now=None, get=None):
    now = now or datetime.datetime.now(UTC)
    held = [p for p in snap.get("positions") or [] if p.get("ticker") and p.get("qty") not in (None, "")]
    cnbc, nasdaq = (get or sources)([p["ticker"] for p in held]) if held else ({}, {})
    changed = []
    for p in held:
        t, before = p["ticker"], dict(p)
        saved = when(p.get("price_as_of"))
        saved = saved if saved and saved <= now else None          # a stamp in the future is wrong, so it blocks nothing
        px, at, source, note = choose(usable(cnbc.get(t), now, saved), usable(nasdaq.get(t), now, saved), number(p.get("last_price")))
        if px:
            p.update(last_price=round(px, 4), price_as_of=iso(at), price_source=source)
            p.pop("price_note", None)
        else:
            p["price_note"] = note
        if number(p.get("last_price")):
            p["market_value"] = round(float(p["qty"]) * float(p["last_price"]), 2)
        # a new trade time alone is saved too, so the app always shows how fresh the price is; the source's name alone is not
        if any(p.get(k) != before.get(k) for k in ("last_price", "price_as_of", "price_note")) or abs(float(p.get("market_value") or 0) - float(before.get("market_value") or 0)) >= 0.01:
            changed.append(t)
        elif source:
            p["price_source"] = before.get("price_source", source)
    cash = float(snap.get("cash") or 0)
    nav = cash + sum(float(p.get("market_value") or 0) for p in snap.get("positions") or [])
    for p in snap.get("positions") or []:
        p["pct_nav"] = round(100.0 * float(p.get("market_value") or 0) / nav, 2) if nav else 0
    if changed:
        snap["nav"], snap["cash_pct_of_nav"] = round(nav, 2), (round(100.0 * cash / nav, 2) if nav else 0)
        snap["as_of"] = iso(now)
        # the oldest trade time among the holdings: "prices as of" never sounds fresher than its oldest price
        times = [when(p.get("price_as_of")) for p in held]
        if times and all(x and x <= now for x in times):
            snap["prices_as_of"] = iso(min(times))
    return changed


def run(force=False):
    now = datetime.datetime.now(UTC)
    reqs = glob.glob(os.path.join(ROOT, "requests", "prices-*.json"))
    if not (force or reqs or market_open(now)):
        print("prices: market closed, no request")
        return []
    p = os.path.join(ROOT, "treasury", "snapshot.json")
    with open(p, encoding="utf-8") as f:
        snap = json.load(f)
    changed = refresh(snap, now=now)
    if changed:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(snap, f, indent=1)
            f.write("\n")
    for r in reqs:
        os.remove(r)
    # counts only: this is printed in a public log
    notes = sum(1 for x in snap.get("positions") or [] if x.get("price_note"))
    print("prices: %d updated, %d without a usable fresh price%s" % (len(changed), notes, " (on request)" if reqs else ""))
    return changed


if __name__ == "__main__":
    run(force="--force" in sys.argv)
