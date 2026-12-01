"""One price for every holding, read from two free real-time sources (CNBC and Nasdaq) and written into the books.

1 Dec 2026: the first source (Cboe) was blocked, and the spare one worked once a day and stamped a 13:59 price 21:00, so it
looked newer than every later price that day. Now:
  - each price carries the time of its own trade, and a stamp in the future never blocks a newer price;
  - only regular-hours prices (9:30 to 16:00 in New York, plus two minutes for the closing trade) in US dollars are used;
  - the two sources are compared: more than 2% apart changes nothing and is shown (and the health check alerts on old prices);
  - a hold can never hide a real fall, because it ends by itself: a one-source move of 25% or more is held for an hour, and a
    price that looks like a share split for a day; then the new price is used, with a warning that stays for three days;
  - when no fresh price can be read, the old one keeps its own time and says so.
When it saves (Ben, 1 Dec 2026): always when he presses "Update prices now" (a file in requests/), and the books then name the
press they answer. Otherwise the job looks every 15 minutes while the US market is open and saves only when needed() says so,
because every save starts other work. Only prices and values change: share counts, cost and cash are never touched.
Standard library only.
"""
import copy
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
TOGETHER = datetime.timedelta(minutes=20)          # quotes further apart in time are not the same moment, so they are not compared
NONE = "No fresh price from CNBC or Nasdaq."
HOLD = {"one": datetime.timedelta(hours=1), "split": datetime.timedelta(days=1)}
WARN_FOR = datetime.timedelta(days=3)
SPLITS = (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50, 1.5)          # new shares for one old share; also the other way round
HALF_DAYS = ("2026-12-24", "2027-11-26")                      # the US market closes at 13:00 in New York


MOVE_ONE, MOVE_TOTAL, OLD = 0.01, 0.005, datetime.timedelta(hours=1)


def clock():
    return datetime.datetime.now(UTC)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(s):
    try:
        t = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t.astimezone(UTC) if t.tzinfo else None
    except ValueError:
        return None


def number(x):
    if isinstance(x, bool):
        return None
    try:
        v = float(re.sub(r"[$,\s]", "", str(x)))
        return v if math.isfinite(v) and v > 0 else None
    except ValueError:
        return None


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def share_kind(text):
    """"stock" (a company's own share), "adr" (a foreign company's US listing), "fund", or None when it is none of these for
    sure. Only the first two can become a ticket: a list of known funds would always miss some."""
    t = str(text or "").strip().lower()
    if re.search(r"fund|\betf\b|\betn\b|note|trust units?", t):
        return "fund"
    if "depositary" in t or re.search(r"\badr\b|\bads\b", t):
        return "adr"
    return "stock" if t.startswith(("common stock", "common share", "ordinary share", "class")) else None


def official_close(t, status):
    """After the close CNBC still gives the official closing price, but with a whole-minute time of 16:10 or 16:15 (1 Dec 2026:
    the prices agreed with Nasdaq's closes). That price gets the real closing time. A trade with seconds, a later time, or
    an open market is left as it is, so real after-hours prices are still refused."""
    ny = t.replace(tzinfo=None) - datetime.timedelta(hours=offset(t.replace(tzinfo=None)))
    close = ny.replace(hour=13 if ny.strftime("%Y-%m-%d") in HALF_DAYS else 16, minute=0, second=0, microsecond=0)
    if status in ("POST_MKT", "PRE_MKT", "CLOSED") and not ny.second and not ny.microsecond and close < ny <= close + datetime.timedelta(minutes=15):
        return new_york(close)
    return t


def read_cnbc(d):
    out = {}
    q = ((d.get("FormattedQuoteResult") or {}).get("FormattedQuote") or []) if isinstance(d, dict) else []
    for x in q if isinstance(q, list) else [q]:
        if not isinstance(x, dict):
            continue
        # "-0500" needs its colon for older Python versions
        t = when(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(x.get("last_time") or "")))
        px = number(x.get("last"))
        t = official_close(t, x.get("curmktstatus")) if t else t
        if x.get("symbol") and px and t:
            out[x["symbol"]] = {"px": px, "at": iso(t), "ccy": x.get("currencyCode"), "prev": number(x.get("previous_day_closing")),
                                "kind": share_kind(x.get("subType"))}
    return out


def offset(t):
    """Hours New York is behind UTC. Summer time runs from the second Sunday of March to the first Sunday of November, 2 am."""
    def sunday(month, n):
        first = datetime.datetime(t.year, month, 1, 2)
        return first + datetime.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    return 4 if sunday(3, 2) <= t < sunday(11, 1) else 5


def new_york(t):
    return (t + datetime.timedelta(hours=offset(t))).replace(tzinfo=UTC)


def regular(t):
    """Was this trade made in regular hours? (Weekday, 9:30 to 16:02 in New York; the clocks never change in those hours.)"""
    ny = t.replace(tzinfo=None) - datetime.timedelta(hours=offset(t.replace(tzinfo=None)))
    end = datetime.time(13, 2) if ny.strftime("%Y-%m-%d") in HALF_DAYS else datetime.time(16, 2)
    return ny.weekday() < 5 and datetime.time(9, 30) <= ny.time() <= end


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
    return {"px": px, "at": iso(new_york(datetime.datetime.strptime(" ".join(m.groups()), "%b %d, %Y %I:%M %p"))), "ccy": "USD",
            "kind": share_kind(x.get("stockType"))}


def sources(tickers, missing_only=False, now=None):
    """(CNBC, Nasdaq) quotes by ticker. CNBC answers for all shares in one request; Nasdaq needs one for each, so it stops
    after three failures in a row, and missing_only asks it just for the shares CNBC did not have (or,
    with now, had no usable price for)."""
    cnbc, nasdaq, failed = {}, {}, 0
    try:
        cnbc = read_cnbc(fetch("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols=%s&requestMethod=itv&noform=1&partnerId=2&fund=1&output=json"
                               % "%7C".join(tickers)))
    except Exception:
        pass
    for t in tickers:
        if failed >= 3:
            break
        if missing_only and (usable(cnbc.get(t), now) if now else t in cnbc):
            continue
        try:
            x = read_nasdaq(fetch("https://api.nasdaq.com/api/quote/%s/info?assetclass=stocks" % t))
            failed = 0
            if x:
                nasdaq[t] = x
        except Exception:
            failed += 1
    return cnbc, nasdaq


def usable(q, now):
    if not isinstance(q, dict) or q.get("ccy") != "USD" or not number(q.get("px")):
        return None
    t = when(q.get("at"))
    if not t or t > now + datetime.timedelta(minutes=2) or t < now - datetime.timedelta(days=MAX_AGE_DAYS) or not regular(t):
        return None
    return {"px": float(q["px"]), "at": t, "prev": number(q.get("prev"))}


def like_a_split(a, old):
    """Does the share's own last close (adjusted after a split) differ from our saved price by a split's ratio, while the day
    itself is calm? A real fall seldom lands on such a ratio, and the hold ends by itself when one does."""
    if not a.get("prev") or abs(a["px"] / a["prev"] - 1) >= JUMP / 2:
        return False
    r = max(old / a["prev"], a["prev"] / old)
    return any(abs(r / n - 1) <= 0.04 for n in SPLITS)


def choose(a, b, old=None):
    """What to do with CNBC (a) and Nasdaq (b): {"px", "at", "source", "note", "hold", "warn"}. No px: nothing can be used, and
    note says why. hold ("one" or "split"): use px only when that hold has run out. warn: a warning to keep for three days."""
    if a and b and abs(a["at"] - b["at"]) > TOGETHER:
        a, b = (a, None) if a["at"] > b["at"] else (None, b)
    one = a or b
    if not one:
        return {"note": NONE}
    if a and b and abs(a["px"] / b["px"] - 1) > APART:
        return {"note": "Sources disagree (CNBC $%.2f, Nasdaq $%.2f), so the older price is kept." % (a["px"], b["px"])}
    out = {"px": one["px"], "at": one["at"], "prev": a.get("prev") if a else None, "source": "CNBC, checked with Nasdaq" if a and b else "%s only" % ("CNBC" if a else "Nasdaq")}
    if not old or abs(one["px"] / old - 1) < JUMP:
        return out
    moved = "$%.2f against $%.2f saved before" % (one["px"], old)
    if like_a_split(one, old):
        return dict(out, hold="split", note="The price is %s. It may be a share split: check the share count in your broker. The older price is kept for a day at most." % moved,
                    warn="The price moved from $%.2f to $%.2f. It may be a share split: check the share count in your broker before you act on this share." % (old, one["px"]))
    if not (a and b):
        return dict(out, hold="one", note="Only one source (%s) could be read, and its price is %s. The older price is kept for an hour at most." % ("CNBC" if a else "Nasdaq", moved),
                    warn="A large move (%s) came from one source only: check the price in your broker before you act on this share." % moved)
    if a.get("prev") and abs(a["px"] / a["prev"] - 1) >= abs(a["px"] / old - 1) / 2:
        return out                                            # the day's own move explains it, and both sources agree
    return dict(out, warn="The price is %s, and today's move does not explain all of it: check the price and the share count in your broker." % moved)


def quote(t, now=None):
    """(price, trade time) of one share for the other jobs, or (None, None)."""
    now = now or datetime.datetime.now(UTC)
    try:
        c, n = sources([t])
        x = choose(usable(c.get(t), now), usable(n.get(t), now))
        return (x["px"], iso(x["at"])) if x.get("px") else (None, None)
    except Exception:
        return None, None


def quotes(tickers, now=None):
    """{ticker: (price, trade time)} for many shares, for checks that only need to notice a move."""
    now = now or datetime.datetime.now(UTC)
    c, n = sources(sorted(tickers), missing_only=True, now=now)
    out = {}
    for t in tickers:
        q = usable(c.get(t), now) or usable(n.get(t), now)
        if q:
            out[t] = (q["px"], iso(q["at"]))
    return out


def market_open(now):
    # US regular hours, Monday to Friday, 13:30 to 21:00 UTC (winter); a request from the app refreshes at any time
    if now.weekday() >= 5:
        return False
    m = now.hour * 60 + now.minute
    return 13 * 60 + 30 <= m <= 21 * 60 + 20


def refresh(snap, now=None, get=None):
    now = now or datetime.datetime.now(UTC)
    held = [p for p in snap.get("positions") or [] if p.get("ticker") and number(p.get("qty"))]
    cnbc, nasdaq = (get or sources)([p["ticker"] for p in held]) if held else ({}, {})
    changed = []
    for p in held:
        t, before = p["ticker"], dict(p)
        saved = when(p.get("price_as_of"))
        saved = saved if saved and saved <= now else None          # a stamp in the future is wrong, so it blocks nothing
        # the two are compared first and only then set against the saved time, so a few seconds never switch the comparison off
        x = choose(usable(cnbc.get(t), now), usable(nasdaq.get(t), now), number(p.get("last_price")))
        px, at, source, note = x.get("px"), x.get("at"), x.get("source"), x.get("note")
        if px and saved and at < saved:
            px, source, note = None, None, (None if saved - at <= datetime.timedelta(seconds=90) else NONE)
        elif px:
            held_since = p.get("price_held") if isinstance(p.get("price_held"), dict) else {}
            began = when(held_since.get("since"))          # the first hold counts, whatever its reason: a new reason never restarts the clock
            began = began if began and began <= now else now
            if x.get("hold") and now - began < HOLD[x["hold"]]:
                p["price_held"] = {"why": x["hold"], "since": iso(began)}
                px, source = None, None
            else:
                p.pop("price_held", None)
                note = None
                if x.get("warn"):
                    p["price_warning"] = {"text": x["warn"], "until": iso(now + WARN_FOR)}
        if px:
            # the last close belongs to one trading day only (Nasdaq does not give it, so the same day's one is kept)
            if x.get("prev"):
                p["prev_close"] = round(x["prev"], 4)
            elif not saved or iso(saved)[:10] != iso(at)[:10]:
                p.pop("prev_close", None)
            p.update(last_price=round(px, 4), price_as_of=iso(at), price_source=source)
        kept = p.get("price_warning") if isinstance(p.get("price_warning"), dict) else {}
        if kept and (when(kept.get("until")) or now) > now:
            note = " ".join(str(n) for n in (kept.get("text"), note) if n) or None      # a newer note never replaces the warning
        else:
            p.pop("price_warning", None)
        if note:
            p["price_note"] = note
        else:
            p.pop("price_note", None)
        if number(p.get("last_price")):
            p["market_value"] = round(number(p["qty"]) * number(p["last_price"]), 2)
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


def after_close(t):
    ny = t.replace(tzinfo=None) - datetime.timedelta(hours=offset(t.replace(tzinfo=None)))
    return ny.time() >= (datetime.time(13, 0) if ny.strftime("%Y-%m-%d") in HALF_DAYS else datetime.time(16, 0))


def kind(p):
    def text(x):
        return re.sub(r"[$]?\d[\d.,]*", "#", str(x or ""))
    w = p.get("price_warning")
    return text(p.get("price_note")), bool(p.get("price_held")), text(w.get("text") if isinstance(w, dict) else w)


def needed(old, new, now):
    """Why the new prices must be saved without a press, or None: a warning or hold began or ended, a saved time or value is
    wrong, a share moved 1% or all of them together 0.5%, the saved prices are an hour old, or the market has closed."""
    was = dict((p.get("ticker"), p) for p in old.get("positions") or [])
    total = [0.0, 0.0]
    why = None
    for p in new.get("positions") or []:
        o = was.get(p.get("ticker")) or {}
        if not number(p.get("qty")):
            continue
        # only a different kind of warning counts: new figures inside the same one do not
        if kind(p) != kind(o):
            return "a price warning began or ended"
        t0, t1 = when(o.get("price_as_of")), when(p.get("price_as_of"))
        if p.get("price_as_of") != o.get("price_as_of") and (not t0 or t0 > now):
            return "the saved time was wrong"
        x0, x1, v0, v1 = number(o.get("last_price")), number(p.get("last_price")), number(o.get("market_value")) or 0.0, number(p.get("market_value")) or 0.0
        if x0 and abs(number(p["qty"]) * x0 - v0) >= 0.02:
            return "a saved value was wrong"
        if x1 and (not x0 or abs(x1 / x0 - 1) >= MOVE_ONE - 1e-9):
            return "a share moved 1% or more"
        total = [total[0] + v0, total[1] + v1]
        if t0 and t1 and t1 > t0:
            if now - t0 >= OLD:
                why = "the saved prices are an hour old"
            elif after_close(t1) and not after_close(t0):
                why = "the closing price"
    if total[0] and abs(total[1] / total[0] - 1) >= MOVE_TOTAL - 1e-9:
        return "the total moved 0.5% or more"
    return why


def run(force=False):
    now = clock()
    reqs = sorted(glob.glob(os.path.join(ROOT, "requests", "prices-*.json")))
    if not (force or reqs or market_open(now)):
        print("prices: market closed, no request")
        return []
    p = os.path.join(ROOT, "treasury", "snapshot.json")
    with open(p, encoding="utf-8") as f:
        snap = json.load(f)
    old = copy.deepcopy(snap)
    changed = refresh(snap, now=now)
    if not (force or reqs or needed(old, snap, now)):
        print("prices: looked, no update needed")
        return []
    snap["prices_checked"] = iso(now)
    if reqs:
        # the presses already answered (the last 20), so the app can wait for its own one, whatever its clock says
        done = [x for x in snap.get("prices_requests") or [] if isinstance(x, str)] if isinstance(snap.get("prices_requests"), list) else []
        names = [os.path.basename(r)[:-len(".json")] for r in reqs]
        snap["prices_requests"] = (done + [n for n in names if re.fullmatch(r"prices-[0-9TZ]{1,20}(-[a-z0-9]{1,8})?", n)])[-20:]
    with open(p, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1)
        f.write("\n")
    for r in reqs:
        os.remove(r)
    # counts only: this is printed in a public log
    notes = sum(1 for x in snap.get("positions") or [] if x.get("price_note"))
    print("prices: %d updated, %d with a price warning%s" % (len(changed), notes, " (on request)" if reqs else ""))
    return changed


if __name__ == "__main__":
    run(force="--force" in sys.argv)
