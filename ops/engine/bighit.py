"""Big hit tracker (Ben, 30 Nov 2026): small listed drug companies with a final-stage (phase 3) trial result due soon.

PAPER ONLY. It makes no buy or sell tickets and no forecast, and nothing that builds the action list reads it. Each
company is saved before its result and is never removed: good results, failures, stopped trials, delays, missing
results and delisted companies all stay on the record, so the winners are never shown without the losers.

Sources, all free: ClinicalTrials.gov (the US trial register), Nasdaq's public company list, news page and statements,
and CNBC's daily prices. If the list or the register does not answer, the run stops and the old record stays as it was.
Writes state/bighit.json. Standard library only.
"""
import calendar
import datetime
import json
import os
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.environ.get("MC_ROOT", ".")
PATH = os.path.join(ROOT, "state", "bighit.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
CAP_MIN, CAP_MAX, PRICE_MIN = 3e7, 5e9, 1.0
FIRST, LAST = 30, 150        # a result usually follows the end of the main data collection by 1 to 5 months (our assumption)
AHEAD = 60                   # list a trial when its result window touches the next 60 days
GRACE = 30                   # days after the window before a case closes as "no result found"
LOOK_BACK = 365              # days of headlines checked before a listing: a trial can fail long before the register's date
JUMP = 0.25                  # a one-day move this big after the data collection ended may be the result itself
GONE_DAYS = 10               # days in a row missing from the company list, and without new prices, before "no longer listed"
MIN_CASES = 20
CASH_MAX_AGE = 220           # days; older statements are not used for the cash figure
LIVE = ("ACTIVE_NOT_RECRUITING", "COMPLETED", "RECRUITING")
STOPPED = ("TERMINATED", "WITHDRAWN")          # a suspended trial can start again, so it keeps waiting
FOLLOW_UP = re.compile(r"extension|long[- ]term|open[- ]label|pharmacokinetic|expanded access", re.I)
LEGAL = set("inc ltd limited corp corporation plc nv sa ag ab as se co company llc holding holdings group the incorporated bv spa gmbh and us usa".split())


class Sources(object):
    def __init__(self, rows, trials, by_id, news, bars, cash):
        self.rows, self.trials, self.by_id, self.news, self.bars, self.cash = rows, trials, by_id, news, bars, cash


# ---------------------------------------------------------------- plain rules
def num(x):
    try:
        return float(re.sub(r"[^0-9.\-]", "", str(x)))
    except ValueError:
        return None


def norm(name):
    n = re.sub(r"\([^)]*\)", "", str(name).lower().replace("&", " "))
    n = re.split(r"\b(?:common|ordinary|american deposit[ao]ry|ads|class [a-z]|deposit[ao]ry|shares)\b", n)[0]
    n = re.sub(r"[.'" + chr(8217) + "]", "", n)
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]", " ", n).split() if w not in LEGAL)


def span(date):
    """The first and last day a register date can mean ('2026-11' is the whole month)."""
    p = [int(x) for x in str(date).split("-")]
    if len(p) == 3:
        d = datetime.date(*p)
        return d, d
    return datetime.date(p[0], p[1], 1), datetime.date(p[0], p[1], calendar.monthrange(p[0], p[1])[1])


def window(date):
    a, z = span(date)
    return {"from": (a + datetime.timedelta(days=FIRST)).isoformat(), "to": (z + datetime.timedelta(days=LAST)).isoformat()}


def joined(trials):
    w = [window(t["done"]) for t in trials]
    return {"from": min(x["from"] for x in w), "to": max(x["to"] for x in w)}


GOAL = r"(?:endpoints?|end points?|goals?|objectives?)"
TRIAL = r"(?:" + GOAL + r"|phase (?:2b? )?3|phase (?:iib? )?iii|trials?|study|studies|late stage|pivotal)"
BAD = re.compile(r"\b(?:(?:did|does|do) not|fail(?:s|ed)? to) (?:meet|achieve|hit)\b|\bnot met\b|\bfutility\b|"
                 r"\b(?:fails?|failed|failure|falls? short|fell short|flunks?|setback|disappoint\w*)\b.{0,60}\b" + TRIAL + r"\b|"
                 r"\b" + TRIAL + r"\b.{0,60}\b(?:fails?|failed|failure|falls? short|fell short|flunks?|setback|disappoint\w*)\b|"
                 r"\bmiss(?:es|ed)?\b.{0,60}\b" + GOAL + r"\b")
GOOD = re.compile(r"\b(?:meets?|met|achieves?|achieved|hits?|nails?)\b.{0,60}\b" + GOAL + r"\b|\bpositive\b.{0,60}\b(?:results?|data|readout|top ?line)\b|"
                  r"\b" + TRIAL + r"\b.{0,30}\b(?:succeeds?|success)\b|\bsuccessful\b.{0,30}\b" + TRIAL + r"\b")
TOLD = re.compile(r"\b(?:announces?|announced|reports?|reported|unveils?)\b.*\b(?:results?|data)\b")
# words that make any headline about something other than a new result
NEVER = re.compile(r"\bahead of\b|\bupcoming\b|\bawait\w*|\bpreview\b|\bpresent(?:s|ed|ation|ations)?\b|\b(?:could|may|might|whether|if|will|hopes?|aims?)\b|\bexpected\b")
# words that make a headline unclear at most, when it also has a clear result phrase; without one it is not a result
SOFT = re.compile(r"\bfinancial results\b|\bquarter\b|\bearnings\b|\boffering\b")
NOT_YET = re.compile(r"\bto (?:host|report|announce|discuss|unveil|release)\b|\bexpects?\b|\binitiat\w*|\benrol\w*|\bfirst patient\b|\bdos(?:es|ed)\b|\bnears?\b")
STOP = re.compile(r"\b(?:halts?|halted|discontinu\w*|scraps?|scrapped|terminat\w*|stops?|stopped|ends|abandons?)\b.{0,60}\b" + TRIAL + r"\b|"
                  r"\b" + TRIAL + r"\b.{0,60}\b(?:halted|discontinu\w*|scrapped|terminated|stopped|abandoned)\b")
STAGE = re.compile(r"\bphase (?:2b? )?3\b|\bphase (?:iib? )?iii\b|\blate stage\b|\bpivotal\b|\btop ?line\b")
PHASE3 = re.compile(r"\bphase (?:2b? )?3\b|\bphase (?:iib? )?iii\b|\blate stage\b|\bpivotal\b")
EARLY = re.compile(r"\bphase (?:1|2|i|ii)(?:a|b)?\b")


def headline(title, name, ticker):
    """What a headline says about a final-stage result: positive, negative, mixed or unclear; None when it reports no result."""
    t = " " + re.sub(r"[^a-z0-9 ]", " ", re.sub(r"['" + chr(8217) + "]s?", " ", str(title).lower())) + " "
    t = re.sub(r" +", " ", t)
    words = norm(name).split()
    key = words[0] if words else ""
    if len(words) > 1 and len(key) <= 4:       # a short first word (disc, sol, vir) needs the second one too
        key += " " + words[1]
    if not ((key and (" " + key + " ") in t) or ("(%s)" % ticker.upper()) in str(title)):
        return None
    if not STAGE.search(t) or NEVER.search(t) or (EARLY.search(t) and not PHASE3.search(t)):
        return None
    bad, rest = bool(BAD.search(t)), BAD.sub(" ", t)
    good = bool(GOOD.search(rest))
    if bad or good:
        return "unclear" if SOFT.search(t) else "mixed" if bad and good else "negative" if bad else "positive"
    if STOP.search(t):          # often a failure, but it may be another trial: never sure enough to close a case at once
        return "unclear"
    return "unclear" if TOLD.search(t) and not SOFT.search(t) and not NOT_YET.search(t) else None


def first_result(news, name, ticker, since, words=("positive", "negative", "mixed", "unclear")):
    """The earliest headline from `since` on that reports a result, in one of these wordings."""
    got = []
    for n in news:
        w = headline(n.get("title"), name, ticker)
        if w in words and n.get("date") and n["date"] >= since:
            got.append({"date": n["date"], "title": str(n["title"])[:200], "url": n.get("url") or "", "wording": w})
    return min(got, key=lambda x: x["date"]) if got else None


def finished(bars, now):
    """Only full trading days: today's bar counts once the US market has surely closed (21:15 UTC covers summer and winter)."""
    if now.hour * 60 + now.minute >= 21 * 60 + 15:
        return [b for b in bars if b["d"] <= now.date().isoformat()]
    return [b for b in bars if b["d"] < now.date().isoformat()]


def news_date(text, now):
    """The day of a headline ('Nov 27, 2026' or '3 hours ago'); None when it cannot be read."""
    try:
        return datetime.datetime.strptime(str(text).strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        m = re.match(r"(\d+) (minute|hour|day)s? ago", str(text).strip())
        return (now - datetime.timedelta(**{m.group(2) + "s": int(m.group(1))})).date().isoformat() if m else None


def jumped(bars, since):
    return any(abs(b["c"] / a["c"] - 1) >= JUMP for a, b in zip(bars, bars[1:]) if b["d"] >= since and a["c"])


def reaction(bars, day):
    """The share price on the result day or the next trading day, whichever moved more. A result is often published
    after the close, so both days must be in before anything is recorded."""
    i = next((k for k, b in enumerate(bars) if b["d"] >= day), None)
    if i is None or i == 0 or i + 1 >= len(bars):
        return None
    out = []
    for k in (i, i + 1):
        a, b = bars[k - 1], bars[k]
        if not (a["c"] and b["o"] and b["c"]):
            return None
        out.append({"day": b["d"], "before": a["c"], "open": b["o"], "close": b["c"], "move": round(b["c"] / a["c"] - 1, 4),
                    "at_open": round(b["o"] / a["c"] - 1, 4), "after_open": round(b["c"] / b["o"] - 1, 4)})
    return max(out, key=lambda r: abs(r["move"]))


def runway(fin, day):
    """Months the cash should last: cash and short-term investments over the average quarterly cash use. An estimate."""
    none = {"months": None, "text": "Not known: no recent free figures"}
    try:
        def row(table, label):
            return next((r for r in table["rows"] if r["value1"].startswith(label)), {})
        bal, cf = fin["balanceSheetTable"], fin["cashFlowTable"]
        end = datetime.datetime.strptime(bal["headers"]["value2"], "%m/%d/%Y").date()
        if bal["headers"]["value2"] != cf["headers"]["value2"]:
            return none
        if (day - end).days > CASH_MAX_AGE:
            return dict(none, text="Not known: the newest free figures are from %s" % end.isoformat())
        cash = num(row(bal, "Cash and Cash Equivalents").get("value2"))
        if cash is None:
            return none
        cash += num(row(bal, "Short-Term Investments").get("value2")) or 0.0
        flows = []
        for k in ("value2", "value3", "value4", "value5"):
            try:
                q = datetime.datetime.strptime(cf["headers"].get(k) or "", "%m/%d/%Y").date()
            except ValueError:
                continue
            v = num(row(cf, "Net Cash Flow-Operating").get(k))
            if v is not None and (end - q).days <= 300:
                flows.append(v)
        if len(flows) < 2:
            return none
        use = -sum(flows) / len(flows)
        if use <= 0:
            return {"months": None, "as_of": end.isoformat(), "text": "Not using up cash (average of the last %d quarters)" % len(flows)}
        m = int(3 * cash / use)
        how = "More than 5 years" if m > 60 else "About %d months" % m
        return {"months": min(m, 60), "as_of": end.isoformat(), "text": "%s of cash from %s (estimate: the average use of the last %d quarters)" % (how, end.isoformat(), len(flows))}
    except Exception:
        return none


# ---------------------------------------------------------------- the record
def load(path=None):
    """The saved record. A missing file is an empty start; an unreadable one raises, so it is never replaced."""
    path = path or PATH
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def companies(rows):
    out = {}
    for r in rows:
        t, cap, px, vol = str(r.get("symbol") or "").strip(), num(r.get("marketCap")), num(r.get("lastsale")), num(r.get("volume")) or 0.0
        if r.get("sector") != "Health Care" or not re.fullmatch("[A-Z]{1,5}", t) or re.search(r"\b(?:warrants?|rights?|units?)\b", str(r.get("name")), re.I):
            continue
        if not cap or not px or not CAP_MIN <= cap <= CAP_MAX or px < PRICE_MIN:
            continue
        k = norm(r.get("name"))
        x = {"t": t, "name": str(r.get("name")), "cap": cap, "px": px, "traded": round(px * vol)}
        if k and (k not in out or x["traded"] > out[k]["traded"]):
            out[k] = x
    return out


def update(c, src, reg, listed_now, day):
    """One saved case, brought up to date. A source that does not answer changes nothing."""
    today = day.isoformat()
    if c["status"] == "waiting":
        for t in c["trials"]:
            n = reg.get(t["nct"])
            if n:
                t["status"] = n["status"]
                if n.get("done") and n["done"] != t["done"]:
                    t["done"] = n["done"]
        c["window"] = joined(c["trials"])
        c["delayed"] = c["window"]["to"] > c["first_window"]["to"]
        news = src.news(c["ticker"])
        res = first_result(news, c["name"], c["ticker"], c["listed"], ("positive", "negative", "mixed")) if news is not None else None
        # an unclear headline is kept as a possible result; it never closes a case before its window is over
        if news is not None and not c.get("possible"):
            c["possible"] = first_result(news, c["name"], c["ticker"], c["listed"], ("unclear",))
        over = news is not None and today > (datetime.date.fromisoformat(c["window"]["to"]) + datetime.timedelta(days=GRACE)).isoformat()
        if not res and over and c.get("possible"):
            res = c["possible"]
        if res:
            first = min([res["date"]] + ([c["possible"]["date"]] if c.get("possible") else []))
            c.update(status="reported", result=res, closed=today, counted=first > c["listed"])
            if not c["counted"]:
                c["note"] = "The result came out on the day it was listed, so it does not count as a case."
        elif c["trials"] and all(t["status"] in STOPPED for t in c["trials"]):
            c.update(status="stopped", closed=today)
        elif over:
            c.update(status="no result found", closed=today)
    if c["status"] == "waiting" or (c["status"] == "reported" and not c.get("reaction")):
        start = min(c["listed"], (c.get("result") or {}).get("date") or c["listed"])
        bars = src.bars(c["ticker"], (datetime.date.fromisoformat(start) - datetime.timedelta(days=10)).isoformat())
        if c["status"] == "reported":
            c["reaction"] = reaction(bars, c["result"]["date"])
        elif bars:
            c["last"] = {"day": bars[-1]["d"], "price": bars[-1]["c"]}
            # the source restates old prices after a share split: keep the saved price, and the restated one beside it
            c["price_listed_adj"] = next((b["c"] for b in bars if b["d"] == c["price_day"]), c.get("price_listed_adj") or c["price_listed"])
        if c["status"] == "waiting":
            fresh = bool(bars) and (day - datetime.date.fromisoformat(bars[-1]["d"])).days <= 5
            if c["ticker"] in listed_now or fresh:
                c["missing"] = 0
            elif c.get("missing_on") != today:          # two runs on one day count once
                c["missing"], c["missing_on"] = c.get("missing", 0) + 1, today
            if c.get("missing", 0) >= GONE_DAYS:
                c.update(status="no longer listed", closed=today)
    return c


def step(prev, src, day):
    today = day.isoformat()
    rows = src.rows()
    if not rows:
        raise RuntimeError("the company list did not answer")
    by_name = companies(rows)
    listed_now = set(str(r.get("symbol") or "").strip() for r in rows)
    found = src.trials((day - datetime.timedelta(days=LAST + 31)).isoformat(), (day + datetime.timedelta(days=AHEAD - FIRST)).isoformat())
    cases = json.loads(json.dumps((prev or {}).get("cases") or []))
    ids = sorted(set(t["nct"] for c in cases if c["status"] == "waiting" for t in c["trials"]))
    reg = dict((t["nct"], t) for t in (src.by_id(ids) if ids else []))
    for c in cases:
        update(c, src, reg, listed_now, day)
    seen = set(t["nct"] for c in cases for t in c["trials"])
    busy = set(c["ticker"] for c in cases if c["status"] == "waiting" or c.get("closed") == today)
    groups, horizon = {}, (day + datetime.timedelta(days=AHEAD)).isoformat()
    for t in found:
        co = by_name.get(norm(t["sponsor"]))
        if not co or co["t"] in busy or t["nct"] in seen or t["has_results"] or not t.get("done") or t["status"] not in LIVE or FOLLOW_UP.search(t["title"]):
            continue
        w = window(t["done"])
        if w["to"] >= today and w["from"] <= horizon:
            groups.setdefault(co["t"], (co, []))[1].append(t)
    skipped = {"already out": 0, "not checked": 0}
    for tk in sorted(groups):
        co, trials = groups[tk]
        oldest = min(span(t["done"])[0] for t in trials)
        back = min(oldest, day - datetime.timedelta(days=LOOK_BACK)).isoformat()
        news, bars = src.news(tk, back), src.bars(tk, (min(oldest, day) - datetime.timedelta(days=10)).isoformat())
        if news is None or not bars or (day - datetime.date.fromisoformat(bars[-1]["d"])).days > 7:
            skipped["not checked"] += 1
            continue
        undated = any(not n.get("date") and headline(n.get("title"), co["name"], tk) for n in news)
        keep = []
        for t in [] if undated else trials:
            since = span(t["done"])[0].isoformat()
            if not first_result(news, co["name"], tk, back) and not jumped(bars, since):
                keep.append({"nct": t["nct"], "title": t["title"][:160], "done": t["done"], "status": t["status"]})
        if not keep:
            skipped["already out"] += 1
            continue
        w = joined(keep)
        dates = [n["date"] for n in news if n.get("date")]
        cases.append({"id": "%s-%s" % (tk, today), "ticker": tk, "name": co["name"], "listed": today, "status": "waiting", "trials": keep, "window": w, "first_window": dict(w),
                      "delayed": False, "price_listed": bars[-1]["c"], "price_listed_adj": bars[-1]["c"], "price_day": bars[-1]["d"], "last": {"day": bars[-1]["d"], "price": bars[-1]["c"]},
                      "cap": co["cap"], "traded": co["traded"], "cash": src.cash(tk, day), "news_back_to": min(dates) if dates else None,
                      "result": None, "possible": None, "reaction": None, "counted": False, "missing": 0})
    before = [c["id"] for c in (prev or {}).get("cases") or []]
    if [c["id"] for c in cases][:len(before)] != before:
        raise RuntimeError("a saved case would be lost")
    return {"as_of": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "paper_only": True, "cases": cases, "summary": summary(cases),
            "checked": {"trials": len(found), "companies": len(by_name), "skipped": skipped}, "method": METHOD}


METHOD = ("Small drug companies worth $30 million to $5 billion whose exact name runs a phase 3 trial in the US trial register (ClinicalTrials.gov). The result window is our "
          "estimate: 1 to 5 months after the register's date for the end of the main data collection; companies can report earlier or later. Matching names exactly misses trials run "
          "under another company's name. A company is left out if a headline from the last year reports a final-stage result or a stopped trial, even for another of its trials; "
          "a trial is left out if the share moved 25% or more in a day since the register's date. A result with neither can slip through. Results are read from Nasdaq headlines by fixed word rules, are not checked against the study, and may be about another of the company's trials: "
          "open the headline. An unclear headline is only noted until the window is over. The price move is the larger of the result day and the next trading day. No chance of success is given, and the order says nothing about it.")


def summary(cases):
    n = dict((k, sum(1 for c in cases if c["status"] == k)) for k in ("waiting", "reported", "stopped", "no result found", "no longer listed"))
    rep = [c for c in cases if c["status"] == "reported" and c.get("counted")]
    words = dict((k, sum(1 for c in rep if (c.get("result") or {}).get("wording") == k)) for k in ("positive", "negative", "mixed", "unclear"))
    done = [c["reaction"] for c in rep if c.get("reaction")]
    enough = len(done) >= MIN_CASES

    def med(k):
        return round(statistics.median(r[k] for r in done), 4) if enough else None
    return {"listed": len(cases), "by_status": n, "wording": words, "cases": len(done), "median_move": med("move"), "median_at_open": med("at_open"),
            "median_after_open": med("after_open"),
            "note": ("%d of %d results: too few cases to rely on, so no average is shown." % (len(done), MIN_CASES)) if not enough else
            "%d results. The middle result of all of them, before trading costs; a few very big moves do not change it." % len(done)}


# ---------------------------------------------------------------- the live sources
def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def live_rows():
    return ((get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&offset=0&download=true") or {}).get("data") or {}).get("rows") or []


def register(params):
    out, token = [], None
    while True:
        q = dict(params, pageSize="1000", fields="NCTId,BriefTitle,LeadSponsorName,PrimaryCompletionDate,OverallStatus,HasResults")
        if token:
            q["pageToken"] = token
        d = get("https://clinicaltrials.gov/api/v2/studies?" + urllib.parse.urlencode(q))
        for s in d["studies"]:
            p = s["protocolSection"]
            out.append({"nct": p["identificationModule"]["nctId"], "title": p["identificationModule"].get("briefTitle") or "",
                        "sponsor": ((p.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name") or "",
                        "done": (p["statusModule"].get("primaryCompletionDateStruct") or {}).get("date"), "status": p["statusModule"].get("overallStatus") or "",
                        "has_results": bool(s.get("hasResults"))})
        token = d.get("nextPageToken")
        if not token:
            return out


def live_trials(a, z):
    return register({"filter.advanced": "AREA[Phase]PHASE3 AND AREA[LeadSponsorClass]INDUSTRY AND AREA[PrimaryCompletionDate]RANGE[%s,%s]" % (a, z)})


def live_by_id(ids):
    out = []
    for i in range(0, len(ids), 50):
        out += register({"filter.ids": ",".join(ids[i:i + 50])})
    return out


PAGE, PAGES = 50, 8


def read_news(page, since, now):
    """Headlines from the newest back to `since` (one page when no date is given). None when they do not reach back that far."""
    out = []
    for k in range(PAGES if since else 1):
        rows = page(k * PAGE) or []
        for n in rows:
            out.append({"date": news_date(n.get("created"), now), "title": str(n.get("title") or ""), "url": "https://www.nasdaq.com" + str(n.get("url") or "")})
        dates = [x["date"] for x in out if x["date"]]
        if not since or len(rows) < PAGE or (dates and min(dates) <= since):
            return out
    return None


def live_news(t, since=None):
    def page(offset):
        d = get("https://www.nasdaq.com/api/news/topic/articlebysymbol?q=%s%%7Cstocks&offset=%d&limit=%d&fallback=false" % (t.lower(), offset, PAGE))
        time.sleep(0.35)
        return d["data"]["rows"]
    try:
        return read_news(page, since, datetime.datetime.now(datetime.timezone.utc))
    except Exception:
        return None


def live_bars(t, start):
    try:
        z = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d") + "235959"
        d = get("https://ts-api.cnbc.com/harmony/app/bars/%s/1D/%s000000/%s/adjusted/EST5EDT.json" % (t, start.replace("-", ""), z))
        out = {}
        for b in (d.get("barData") or {}).get("priceBars") or []:
            k, o, c = str(b.get("tradeTime") or ""), num(b.get("open")), num(b.get("close"))
            if len(k) >= 8 and c:
                out["%s-%s-%s" % (k[:4], k[4:6], k[6:8])] = (o, c)
        return finished([{"d": k, "o": v[0], "c": v[1]} for k, v in sorted(out.items())], datetime.datetime.now(datetime.timezone.utc))
    except Exception:
        return []


def live_cash(t, day):
    try:
        fin = get("https://api.nasdaq.com/api/company/%s/financials?frequency=2" % t, tries=2).get("data")
    except Exception:
        fin = None
    return runway(fin, day)


def main():
    prev = load()
    out = step(prev, Sources(live_rows, live_trials, live_by_id, live_news, live_bars, live_cash), datetime.datetime.now(datetime.timezone.utc).date())
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = os.path.join(ROOT, ".bighit.new")          # outside state/, so a half-written file is never saved to the records
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        json.dump(out, f, indent=1, ensure_ascii=True)
        f.write("\n")
    os.replace(tmp, PATH)
    print("big hit tracker:", out["summary"]["by_status"], "checked", out["checked"])


if __name__ == "__main__":
    sys.exit(main())
