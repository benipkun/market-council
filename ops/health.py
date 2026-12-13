# Market Council health check. Plain code, no AI.
# Run by .github/workflows/watch.yml every half hour, next to the private records. It asks GitHub when each job last
# ran and how it ended, reads the dates inside the records, and works out three things:
#   late   a job did not run when it was due (a skipped run), or has not succeeded since
#   stale  a file of results or a routine's output is older than its limit, counting weekday hours only
#   held   the price cross-check is holding cards back
# It writes state/health.json (shown on the SYSTEM screen) and sends one phone message when a problem starts, a reminder
# once a day while it lasts, and one message when it is over. Messages never contain amounts or holdings.
import datetime
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get("GITHUB_REPOSITORY") or "benipkun/market-council"
APP = "https://benipkun.github.io/market-council/#system"
UTC = datetime.timezone.utc
NL = chr(10)

# times are UTC on weekdays; grace_h is how long after its time a run may still start before it counts as skipped
# (GitHub starts scheduled jobs late, sometimes by hours)
JOBS = [
    {"id": "engine", "file": "engine.yml", "name": "Calculation engine", "times": ("06:40", "13:40", "21:40"), "grace_h": 5},
    {"id": "screen", "file": "screen.yml", "name": "Wide screen", "times": ("05:20",), "grace_h": 9},
    # covers_from: a good run that started at or after this time on the slot's day already did the slot's work (board
    # cycle 13: a push run at 22:10, after the US close, was followed by a 'did not run when due 23:10' alarm)
    {"id": "history", "file": "history.yml", "name": "Back-checks", "times": ("23:10",), "grace_h": 6, "covers_from": "21:00"},
    {"id": "listen", "file": "listen.yml", "name": "Phone message pickup", "every_h": 8},
]
# limit_h counts weekday hours only, so a weekend never makes anything stale; "hours" limits when the check applies;
# every_h is how often the result normally comes: one more of those after limit_h and the phone says DOWN, not LATE
DATA = [
    {"id": "pipeline", "name": "Market pipeline (hourly routine)", "path": "digests/latest.json", "every_h": 3, "limit_h": 5, "hours": (8, 23)},
    # the pipeline's own last research, whatever the change check says: it runs at least once each weekday (1 Dec 2026)
    {"id": "research", "name": "Pipeline research", "path": "digests/latest.json", "every_h": 24, "limit_h": 26, "hours": (8, 23)},
    {"id": "market", "name": "Market change check", "path": "state/changes.json", "every_h": 3, "limit_h": 30, "hours": (0, 24),
     "blind": "it could not read enough prices, so it cannot tell whether the market moved"},
    {"id": "books", "name": "Daily books (routine)", "path": "treasury/snapshot.json", "every_h": 24, "limit_h": 30},
    {"id": "prices", "name": "Share prices", "path": "treasury/snapshot.json", "key": "prices_as_of", "every_h": 1, "limit_h": 1.75, "hours": (15, 21),
     "why": "prices should be at most about an hour old while the US market is open"},
    {"id": "quant", "name": "Engine results", "path": "state/quant.json", "every_h": 8, "limit_h": 16},
    {"id": "desk", "name": "Decision desk", "path": "state/decisions.json", "every_h": 8, "limit_h": 16},
    {"id": "screen", "name": "Wide screen results", "path": "state/screen.json", "every_h": 24, "limit_h": 34},
    {"id": "backcheck", "name": "Back-check results", "path": "state/backcheck.json", "every_h": 24, "limit_h": 34},
]
LOGS = ("engine", "research", "decide", "brief", "screen", "history")
REMIND_H = 24


def ts(s):
    try:
        t = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except Exception:
        return None


def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def nice(t):
    return t.astimezone(UTC).strftime("%a %d %b %H:%M UTC") if t else "never"


def weekday_hours(a, b):
    # hours between two moments, leaving out Saturdays and Sundays (UTC)
    if not a or not b or b <= a:
        return 0.0
    total, cur = 0.0, a
    while cur < b:
        nxt = min(b, datetime.datetime.combine(cur.date() + datetime.timedelta(days=1), datetime.time(0), tzinfo=UTC))
        if cur.weekday() < 5:
            total += (nxt - cur).total_seconds() / 3600.0
        cur = nxt
    return total


def last_due(times, grace_h, now):
    # the most recent weekday slot whose grace period is already over
    for back in range(0, 9):
        d = (now - datetime.timedelta(days=back)).date()
        if d.weekday() >= 5:
            continue
        for hm in sorted(times, reverse=True):
            slot = datetime.datetime.combine(d, datetime.time(int(hm[:2]), int(hm[3:])), tzinfo=UTC)
            if slot + datetime.timedelta(hours=grace_h) <= now:
                return slot
    return None


def judge_job(job, runs, now):
    # runs: GitHub's list for this job, newest first, each with created_at, status and conclusion
    done = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") in ("success", "failure", "timed_out", "startup_failure")]
    ok = [r for r in done if r["conclusion"] == "success"]
    last, last_ok = (done[0] if done else None), (ok[0] if ok else None)
    ok_at = ts(last_ok["created_at"]) if last_ok else None
    out = {"id": job["id"], "name": job["name"], "last_ok": iso(ok_at), "last_run": last and last.get("created_at"),
           "last_result": last and ("ok" if last["conclusion"] == "success" else "failed"), "late": False, "due": None, "note": None}
    if job.get("times"):
        due = last_due(job["times"], job["grace_h"], now)
        out["due"] = iso(due)
        out["schedule"] = "weekdays at %s UTC" % ", ".join(job["times"])
        start = due - datetime.timedelta(minutes=5) if due else None
        if due and job.get("covers_from"):
            cf = datetime.datetime.combine(due.date(), datetime.time(int(job["covers_from"][:2]), int(job["covers_from"][3:])), tzinfo=UTC)
            start = min(start, cf)
        if due and (not ok_at or ok_at < start):
            out["late"] = True
            # board cycle 16: a job that ran at its slots and failed each time was reported as 'did not run'
            tried = [r for r in done if ts(r.get("created_at")) and ts(r["created_at"]) >= start]
            if tried:
                out["note"] = "ran when due (%s) but failed %d time%s since; last good run %s" % (nice(due), len(tried), "" if len(tried) == 1 else "s", nice(ok_at))
            else:
                out["note"] = "did not run when due (%s); last good run %s" % (nice(due), nice(ok_at))
    else:
        out["schedule"] = "every few minutes; counted as late after %d hours without a good run" % job["every_h"]
        if not ok_at or (now - ok_at).total_seconds() > job["every_h"] * 3600:
            out["late"] = True
            out["note"] = "no good run for more than %d hours; last good run %s" % (job["every_h"], nice(ok_at))
    if not out["late"] and out["last_result"] == "failed":
        out["note"] = "the last run failed (%s); the results of the last good run stay in place" % nice(ts(last["created_at"]))
    return out


# US market holidays, and half days that end at 18:00 UTC (the last year listed is 2027; after it a holiday gives one harmless alert)
CLOSED = ("2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24")
HALF = ("2026-12-24", "2027-11-26")


# when the pipeline routine starts, UTC on weekdays; it is set on claude.ai, so change both together (read there 1 Dec 2026)
PIPELINE_TIMES = ("06:09", "07:09", "09:09", "11:09", "13:09", "14:09", "16:09", "18:09", "20:09", "21:09", "23:09")


def phone_rules():
    """What the app needs to work out the status and the age of the data on the phone itself (mc/p28.js), so a screen left
    open, or a stopped health check, can never keep saying RUNNING. "tickets" is the data a buy, sell or swap depends on:
    the engine's own list (actions.STALE_FEEDS) and the share prices."""
    runs = dict((j["name"], list(j["times"])) for j in JOBS if j.get("times"))
    runs["Market pipeline"] = list(PIPELINE_TIMES)
    return {"closed": list(CLOSED), "half": list(HALF), "check_min": 30, "runs": runs,
            "tickets": ["desk", "screen", "quant", "books", "prices"]}


def read_date(record, item):
    return (record or {}).get(item.get("key") or "as_of")


def can_see(ch):
    """Did the change check read at least half of the prices it wanted? An unreadable or damaged result never counts."""
    read = ch.get("checked") if isinstance(ch, dict) else None
    if not isinstance(read, list) or not read:
        return False
    wanted = ch.get("wanted")
    return not isinstance(wanted, int) or len(read) * 2 >= wanted


def read_dates(records, old=None):
    """The time each result is judged by. "Nothing changed" lets the pipeline skip a cycle (cost rule, 10 Nov 2026), but only
    when the check could see the market: from 20 Nov to 1 Dec 2026 a blind one hid an outage. A change found since then
    gets its normal time: the pipeline is judged from the last good moment in the old report, not from its older research
    (19 Nov 2026: a change at 14:26 was called late at once, before its next run at 16:09)."""
    def get(path):
        x = records.get(path)
        return x if isinstance(x, dict) else {}
    dates = dict((d["id"], read_date(get(d["path"]), d)) for d in DATA)
    ch = get("state/changes.json")
    if not can_see(ch):
        dates["market"] = None
    elif ch.get("as_of") and ch.get("changed") is False and str(ch["as_of"]) > str(dates.get("pipeline") or ""):
        dates["pipeline"] = ch["as_of"]
    elif ch.get("changed") is True:
        rows = (old if isinstance(old, dict) else {}).get("data") or []
        good = ts(next((d.get("as_of") for d in rows if isinstance(d, dict) and d.get("id") == "pipeline"), None))
        own, seen = ts(dates.get("pipeline")), ts(ch.get("as_of"))
        if good and own and seen and own < good <= seen:
            dates["pipeline"] = iso(good)
    return dates


def judge_data(item, as_of, now):
    t = ts(as_of)
    out = {"id": item["id"], "name": item["name"], "as_of": iso(t), "limit_h": item["limit_h"], "stale": False, "age_h": None, "note": None,
           "every_h": item["every_h"], "hours": list(item["hours"]) if item.get("hours") else None, "market": bool(item.get("why"))}
    hrs = item.get("hours")
    off = hrs and not (now.weekday() < 5 and hrs[0] <= now.hour < hrs[1])
    today = now.strftime("%Y-%m-%d")
    if item.get("why") and not off and (today in CLOSED or (today in HALF and now.hour >= 18)):
        out["note"] = "the US market is closed"
        return out
    if item.get("why") and not off and (not t or t > now + datetime.timedelta(minutes=5)):
        out["stale"], out["note"] = True, "the time saved with them is missing or in the future; " + item["why"]
        return out
    if not t and item.get("blind") and not off:
        out["stale"], out["note"] = True, item["blind"]
        return out
    if not t:
        # a blind check outside its hours is not stale, but its reason still shows (6 Dec 2026: TODAY said "no saved time")
        out["note"] = item.get("blind") or "no date found in the file"
        return out
    age = weekday_hours(t, now)
    out["age_h"] = round(age, 1)
    if off:
        out["note"] = "only checked on weekdays between %02d:00 and %02d:00 UTC" % hrs
        return out
    if item.get("why") and age > item["limit_h"]:
        out["stale"], out["note"] = True, "%.1f hours old; %s" % (age, item["why"])
        return out
    if age > item["limit_h"]:
        out["stale"] = True
        out["note"] = "%d weekday hours old; the limit is %d" % (round(age), item["limit_h"])
    return out


def research_empty(index):
    """Board cycle 6 (I33): the research run said 'ok' for 30 hours while the outside source gave no statements, ratings
    or targets for any company. Several cards and not one valued, rated or with a target means the source is down."""
    cards = [c for c in (index or {}).get("cards") or [] if isinstance(c, dict)]
    if len(cards) < 5:
        return None
    if any(c.get("valued") or c.get("rating") or c.get("target") for c in cards):
        return None
    return ("Research: the outside source gave no financial statements, ratings or analyst targets for any of %d companies "
            "in the run of %s, so fair values are missing everywhere." % (len(cards), str((index or {}).get("as_of") or "?")[:16]))


def assess(runs_by, dates, logs, price, old, now, research=None):
    # everything below is arithmetic on the inputs; reading files and calling GitHub happens in main()
    jobs = [judge_job(j, runs_by.get(j["id"]) or [], now) for j in JOBS]
    data = [judge_data(d, dates.get(d["id"]), now) for d in DATA]
    problems = []
    for j in jobs:
        if j["late"]:
            problems.append({"key": "job:%s:late" % j["id"], "alert": True, "text": "%s %s." % (j["name"], j["note"])})
        elif j["last_result"] == "failed":
            problems.append({"key": "job:%s:failed" % j["id"], "alert": False, "text": "%s: %s." % (j["name"], j["note"])})
    for d in data:
        if d["stale"]:
            problems.append({"key": "data:%s:stale" % d["id"], "alert": True, "text": "%s: %s." % (d["name"], d["note"])})
    held = len((price or {}).get("held") or [])
    if held:
        problems.append({"key": "price:held", "alert": True,
                         "text": "Price check: %d share%s failed the comparison with the second source; %s held back." % (
                             held, "" if held == 1 else "s", "its cards are" if held == 1 else "their cards are")})
    empty = research_empty(research)
    if empty:
        problems.append({"key": "data:research:empty", "alert": True, "text": empty})
    for name, bad in sorted((logs or {}).items()):
        if bad:
            problems.append({"key": "script:%s" % name, "alert": False, "text": "The %s script reported an error in its last run." % name})
    alerts, send = dict((old or {}).get("alerts") or {}), []
    live = set(p["key"] for p in problems if p["alert"])
    fresh = [p for p in problems if p["alert"] and p["key"] not in alerts]
    again = [p for p in problems if p["alert"] and p["key"] in alerts
             and (now - (ts(alerts[p["key"]].get("last_sent")) or now)).total_seconds() >= REMIND_H * 3600]
    if fresh or again:
        both = fresh + again
        send.append({"title": "Market Council: needs attention" if fresh else "Market Council: still not fixed",
                     "message": " ".join(p["text"] for p in both[:3]) + ("" if len(both) <= 3 else " And %d more." % (len(both) - 3)) + " Open SYSTEM in the app.",
                     "tag": "warning", "keys": [p["key"] for p in both]})
    over = sorted(k for k in alerts if k not in live)
    if over:
        send.append({"title": "Market Council: back to normal", "message": "%d earlier problem%s cleared: %s." % (
            len(over), "" if len(over) == 1 else "s", ", ".join(k.replace(":", " ") for k in over[:4])), "tag": "white_check_mark", "keys": []})
    first = dict((p["key"], p.get("since")) for p in ((old or {}).get("problems") or []))
    for p in problems:
        p["since"] = first.get(p["key"]) or iso(now)
    out = {"as_of": iso(now), "ok": not problems, "problems": problems, "jobs": jobs, "data": data,
           "price_check": {k: (price or {}).get(k) for k in ("as_of", "checked", "agree", "held", "one_source", "tolerance", "second_source")} if price else None,
           "alerts": {k: v for k, v in alerts.items() if k in live},
           "method": "A job is late when no good run started at or after its last due time (for the back-checks, at or after 21:00 UTC that day, after the US close), once the grace period is over. Results are stale when they are "
                     "older than their limit in weekday hours. Each problem is sent to the phone once, then once a day until it clears."}
    return out, send, over


def same(a, b):
    # has anything a reader would care about changed?
    def core(h):
        return json.dumps({"p": [x["key"] for x in (h or {}).get("problems") or []],
                           "j": [[x.get("last_ok"), x.get("last_result"), x.get("late")] for x in (h or {}).get("jobs") or []],
                           "d": [[x.get("as_of"), x.get("stale")] for x in (h or {}).get("data") or []],
                           "a": sorted(((h or {}).get("alerts") or {}).keys())}, sort_keys=True)
    return core(a) == core(b)


def rj(path, default=None):
    try:
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def gh_runs(file):
    req = urllib.request.Request("https://api.github.com/repos/%s/actions/workflows/%s/runs?per_page=40" % (REPO, file),
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "market-council-health",
                                          "Authorization": "Bearer " + os.environ.get("GH_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("workflow_runs") or []


def push(m):
    """Phone messages leave through the private records: a file in outbox/queue/ is sent by the
    "Send phone messages" job there, which holds the channel name."""
    try:
        d = os.path.join(ROOT, "outbox", "queue")
        os.makedirs(d, exist_ok=True)
        stamp = datetime.datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        n = len([x for x in os.listdir(d) if x.startswith(stamp)])
        with open(os.path.join(d, "%s-health%s.json" % (stamp, "-%d" % n if n else "")), "w", encoding="utf-8") as f:
            json.dump({"title": m["title"], "message": m["message"][:900], "click": APP, "tags": [m["tag"]]}, f, indent=1)
            f.write(NL)
        return "sent"
    except Exception as e:
        return "not sent: %s" % type(e).__name__


def main():
    now = ts(os.environ.get("MC_NOW")) or datetime.datetime.now(UTC)
    old = rj("state/health.json", {}) or {}
    runs_by, api_note = {}, None
    for j in JOBS:
        try:
            runs_by[j["id"]] = gh_runs(j["file"])
        except Exception as e:
            api_note = "GitHub did not answer for %s (%s)" % (j["file"], type(e).__name__)
    if api_note and len(runs_by) < len(JOBS):
        # without the run list a job would wrongly look late, so nothing is judged or sent this time
        print("health: skipped,", api_note)
        return 0
    dates = read_dates(dict((d["path"], rj(d["path"], {})) for d in DATA), old)
    logs = {}
    for name in LOGS:
        try:
            with open(os.path.join(ROOT, "state", "logs", name + ".txt"), encoding="utf-8") as f:
                logs[name] = "Traceback" in f.read()
        except Exception:
            logs[name] = False
    price = (rj("state/decisions.json", {}) or {}).get("price_check")
    out, send, over = assess(runs_by, dates, logs, price, old, now, research=rj("research/cards/index.json", None))
    out["rules"] = phone_rules()
    # the records token has an expiry date; when it lapses every job stops, so warn ten days ahead
    exp = (os.environ.get("TOKEN_EXPIRES") or "").strip()
    if exp:
        out["token_expires"] = exp
        try:
            left = (datetime.date.fromisoformat(exp[:10]) - now.date()).days
        except ValueError:
            left = None
        if left is not None and left <= 10:
            text = ("The records token (MC_TOKEN) expires on %s, in %d days. Make a new one on GitHub and save it as MC_TOKEN in "
                    "both repositories, or every job stops." % (exp[:10], max(left, 0)))
            out["ok"] = False
            out["problems"].append({"key": "token", "text": text, "since": iso(now)})
            last = ((old.get("alerts") or {}).get("token") or {}).get("last_sent")
            if not last or (now - ts(last)).total_seconds() > 86400:
                send.append({"title": "Market Council: token expires soon", "message": text, "tag": "key", "keys": ["token"]})
    for m in send:
        note = push(m)
        print("phone:", m["title"], "-", note)
        if note == "sent":
            for k in m["keys"]:
                first = (old.get("alerts") or {}).get(k, {}).get("first") or iso(now)
                out["alerts"][k] = {"first": first, "last_sent": iso(now)}
    for k, v in (old.get("alerts") or {}).items():       # alerts that are still live keep their record
        if k in set(p["key"] for p in out["problems"]) and k not in out["alerts"]:
            out["alerts"][k] = v
    last = ts(old.get("as_of"))
    if same(old, out) and last and (now - last).total_seconds() < 15 * 60:
        print("health: no change since", old.get("as_of"), "-", len(out["problems"]), "problems")
        return 0
    os.makedirs(os.path.join(ROOT, "state"), exist_ok=True)
    with open(os.path.join(ROOT, "state", "health.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write(NL)
    print("health:", "ok" if out["ok"] else "%d problems" % len(out["problems"]), "- written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
