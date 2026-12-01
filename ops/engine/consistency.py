"""The contradiction check (Ben, 4 Nov 2026: "a contradiction can never reach me again").

Runs after every engine run, once the brief is rebuilt. It reads what every screen shows (the decision cards, the
morning check, the order plans and their events), the brief and today's phone messages, and finds any buy or sell
wording that is not one of the actions in the one final answer (state/actions.json "final"), and any "do nothing"
next to an action. If it finds one, the run fails: the last good answer stays up marked STALE, the brief is rebuilt
with it, and the phone gets an alert. Standard library only.
"""
import datetime
import glob
import html
import json
import os
import re
import sys

import proof as PR
import trust as TR

ROOT = os.environ.get("MC_ROOT", ".")
LABELS = ("WATCHING", "PAPER ONLY", "PAPER IDEA", "REJECTED TODAY", "not a buy now", "not an action", "Not a buy now", "Not an action today", "No orders", "Past cases")
ACTION = re.compile(r"\b(BUY|SELL|SWAP|Buy|Sell)\b(?:\s+[\d.,$]+(?:\s+of)?)?\s+([A-Z]{1,5})\b")
# Ben's standing decision (15 Nov 2026): UBER is his conviction holding. A suggestion to sell or trim it fails the run.
CONVICTION_WORDS = re.compile(r"\b(sell|selling|trim|trimming|reduce|reducing|cut|cutting|take profits? on|exit|swap)\b[^.;]{0,40}\b(%s)\b|\b(%s)\b[^.;]{0,25}\b(should be sold|to sell|trim it|sell it|reduce it)\b")
CONVICTION_OK = re.compile(r"\b(not|never|no|kept by|keep|kept|standing decision|conviction)\b", re.I)
EXIT_WORDS = re.compile(r"\b(sell with a limit order|place a stop|buy at)\b", re.I)


def rj(rel, d=None):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def scan(text, allowed, where, out):
    for line in re.split(r"[\n\r]+|(?<=\.)\s{2,}", str(text or "")):
        if any(w in line for w in LABELS):
            continue
        for m in ACTION.finditer(line):
            if m.group(2) not in allowed:
                out.append("%s says '%s' for %s, which is not in today's answer" % (where, m.group(0), m.group(2)))


def conviction_scan(text, tickers, where, out):
    """Board of 15 Nov 2026: any line that suggests selling or trimming a conviction holding is a contradiction."""
    if not tickers:
        return
    t = "|".join(sorted(tickers))
    rx = re.compile(CONVICTION_WORDS.pattern % (t, t), re.I)
    for line in re.split(r"[\n\r]+|(?<=[.!?])\s+", str(text or "")):
        if rx.search(line) and not CONVICTION_OK.search(line):
            out.append("%s suggests selling or trimming a conviction holding: '%s'" % (where, line.strip()[:120]))


def check_conviction(root=None):
    global ROOT
    if root:
        ROOT = root
    v = []
    keeps = set(((rj("state/decisions.json", {}) or {}).get("keeps") or {}).keys())
    acts = rj("state/actions.json", {}) or {}
    for a in acts.get("actions") or []:
        if a.get("type") in ("SELL", "SWAP") and (a.get("ticker") in keeps or (a.get("sell") or {}).get("ticker") in keeps):
            v.append("the action list sells %s, a conviction holding" % (a.get("ticker") or (a.get("sell") or {}).get("ticker")))
        conviction_scan(a.get("line"), keeps, "the action list", v)
    # stocks only, in confirmed US dollars (Ben, 1 Dec 2026)
    quotes = (rj("state/decisions.json", {}) or {}).get("quotes")
    quotes = quotes if isinstance(quotes, dict) else {}
    for a in (acts.get("actions") or []) + (acts.get("swap_options") or []) + (acts.get("monthly_answer") or []) + [
            x for xs in (acts.get("sell_answers") or {}).values() for x in xs or []]:
        t = (a.get("buy") or {}).get("ticker") or a.get("ticker")
        if a.get("type") not in ("BUY", "SWAP") or not t:
            continue
        q = quotes.get(t)
        e, i = a.get("expected_usd"), a.get("index_usd")
        if e is None or i is None or not (e > 0 and e > i):
            v.append("the action list buys %s, but its estimated gain is not above the S&P 500's" % t)
        if not PR.is_stock(t):
            v.append("the action list buys %s, which is a fund" % t)
        elif not isinstance(q, dict) or q.get("ccy") != "USD":
            v.append("the action list buys %s, but its price in US dollars is not confirmed" % t)
        elif q.get("kind") not in ("stock", "adr"):
            v.append("the action list buys %s, but it is not confirmed as a company share" % t)
    # an idea Ben backs (1 Dec 2026) is never sold for another idea or for the target split; the safety rules may still sell it
    trusted = TR.active(rj("state/decisions.json", {}) or {}, datetime.datetime.now(datetime.timezone.utc).date())
    for a in (acts.get("actions") or []) + (acts.get("swap_options") or []):
        s = (a.get("sell") or {}).get("ticker") if a.get("type") == "SWAP" else a.get("ticker") if a.get("type") == "SELL" and a.get("alloc") else None
        if s in trusted:
            v.append("%s is sold for another idea or the target split, but it is an idea you back until %s" % (s, trusted[s]["until"]))
    conviction_scan((acts.get("final") or {}).get("text"), keeps, "the answer", v)
    for c in (rj("state/decisions.json", {}) or {}).get("cards") or []:
        if c.get("status") == "open" and not c.get("greyed"):
            conviction_scan(" ".join(str(c.get(k) or "") for k in ("title", "why", "line")), keeps, "card %s" % c.get("id"), v)
    # board cycle 10 (I62): the stress protocol on SYSTEM and the order plans on PLANS are screens too
    dec = rj("state/decisions.json", {}) or {}
    for lv, st in (((dec.get("doomsday") or {}).get("steps")) or {}).items():
        for x in (st or {}).get("sell") or []:
            if x.get("t") in keeps:
                v.append("the stress protocol (%s) sells %s, a conviction holding" % (lv, x.get("t")))
    for c in dec.get("cards") or []:
        if c.get("status") == "open" and any(o.get("side") == "sell" and o.get("ticker") in keeps for o in c.get("orders") or []):
            v.append("card %s sells %s, a conviction holding" % (c.get("id"), c.get("ticker")))
    for h in (rj("state/plans.json", {}) or {}).get("holdings") or []:
        if h.get("ticker") in keeps:
            for step in h.get("revolut") or []:
                if re.search(r"\bSell\b|\bsell \d|stop order\.", str(step)) and "No order to place" not in str(step):
                    v.append("the order plan for %s, a conviction holding, gives a sell order: '%s'" % (h.get("ticker"), str(step)[:100]))
    try:
        conviction_scan(re.sub(r"<[^>]+>", "\n", open(os.path.join(ROOT, "brief", "index.html"), encoding="utf-8").read()), keeps, "the brief", v)
    except Exception:
        pass
    for p in glob.glob(os.path.join(ROOT, "outbox", "queue", datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d") + "*.json")):
        m = rj(os.path.relpath(p, ROOT), {}) or {}
        conviction_scan(m.get("message"), keeps, "the phone message '%s'" % m.get("title"), v)
    res = rj("state/results.json", None)
    if res:
        mixed = [x.get("ticker") for part in ("system", "own") for x in (res.get(part) or {}).get("positions") or [] if x.get("ticker") in keeps]
        if mixed:
            v.append("the results mix a conviction holding into the system or own picks: %s" % ", ".join(mixed))
    for i in (rj("state/track.json", {}) or {}).get("ideas") or []:
        if i.get("t") in keeps and str(i.get("day")) >= "2026-11-15":
            v.append("the track record logged an idea on %s, a conviction holding, on %s" % (i.get("t"), i.get("day")))
    return sorted(set(v))


def check(root=None):
    global ROOT
    if root:
        ROOT = root
    v = []
    acts = rj("state/actions.json", {}) or {}
    fin = acts.get("final") or {}
    if not fin.get("headline"):
        return ["the action list has no final answer"]
    allowed = set(fin.get("action_tickers") or [])
    # one holding can be sold only once a day (29 Nov 2026)
    sells = [a.get("ticker") for a in acts.get("actions") or [] if a.get("type") == "SELL"] + \
            [(a.get("sell") or {}).get("ticker") for a in acts.get("actions") or [] if a.get("type") == "SWAP"]
    for t in sorted(set(x for x in sells if x and sells.count(x) > 1)):
        v.append("%s is sold twice in today's answer" % t)
    # one share is one idea, however it is paid for: the other swaps never repeat it (30 Nov 2026)
    buys = [(a.get("buy") or {}).get("ticker") or a.get("ticker") for a in (acts.get("actions") or []) + (acts.get("swap_options") or []) if a.get("type") == "SWAP"]
    for t in sorted(set(x for x in buys if x and buys.count(x) > 1)):
        v.append("a swap into %s is offered more than once" % t)
    keys = set(fin.get("action_keys") or [])
    nothing = fin["headline"].startswith("DO NOTHING")
    if nothing and fin.get("lines"):
        v.append("the answer says DO NOTHING TODAY but lists actions")
    if not nothing and not fin.get("lines"):
        v.append("the answer lists no action but does not say DO NOTHING TODAY")
    if nothing and allowed:
        v.append("the answer says DO NOTHING TODAY next to actions for %s" % ", ".join(sorted(allowed)))
    # the decision desk and the morning check
    dec = rj("state/decisions.json", {}) or {}
    for c in dec.get("cards") or []:
        if c.get("status") != "open":
            continue
        offered = not c.get("greyed")
        if offered and c.get("key") not in keys and c.get("kind") in ("idea", "buy", "sell", "rebalance"):
            v.append("card %s ('%s') offers a yes outside today's answer" % (c.get("id"), c.get("title")))
        if not offered and re.match(r"^\s*(Buy|Sell|BUY|SELL)\b", str(c.get("title") or "")):
            v.append("card %s is not in today's answer but its title says '%s'" % (c.get("id"), c.get("title")))
    action_ids = set(c.get("id") for c in dec.get("cards") or [] if c.get("key") in keys)
    for q in (dec.get("morning") or {}).get("questions") or []:
        if q.get("kind") == "decision" and q.get("id") not in action_ids:
            v.append("the morning check asks '%s', which is not in today's answer" % q.get("text"))
    # the order plans: no orders for ideas outside the answer; plan events that tell you to trade must match it
    plans = rj("state/plans.json", {}) or {}
    for p in plans.get("ideas") or []:
        if (p.get("revolut") or []) and not (p.get("verdict") or {}).get("buy"):
            v.append("the order plan for %s gives orders, but it is not in today's answer" % p.get("ticker"))
    kept = set((dec.get("keeps") or {}).keys())
    for e in plans.get("events") or []:
        t = str(e.get("id") or "").split(":")[-1]
        if EXIT_WORDS.search(str(e.get("text") or "")) and t not in allowed and t not in kept:
            v.append("a plan event says '%s', which is not in today's answer" % e.get("text"))
    # the brief: the answer word for word, and no other buy or sell
    try:
        raw = open(os.path.join(ROOT, "brief", "index.html"), encoding="utf-8").read()
        txt = html.unescape(re.sub(r"<[^>]+>", "\n", raw))
        for line in fin["text"].split("\n"):
            if line.strip() and line.strip() not in txt:
                v.append("the brief does not show the answer line '%s'" % line[:80])
        scan(txt, allowed, "the brief", v)
    except FileNotFoundError:
        pass
    # this run's phone messages: older ones are history (an earlier answer, correct when it was sent); the newest
    # answer message must be the answer word for word, and no other message of this run may say buy or sell
    try:
        t0 = datetime.datetime.strptime(str(acts.get("as_of"))[:19], "%Y-%m-%dT%H:%M:%S") - datetime.timedelta(minutes=20)
        cutoff = t0.strftime("%Y%m%dT%H%M%S")
    except Exception:
        cutoff = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    files = sorted(glob.glob(os.path.join(ROOT, "outbox", "queue", "*.json")))
    answers = [p for p in files if p.endswith("-today.json")]
    for p in files:
        name = os.path.basename(p)
        if name[:15] < cutoff:
            continue
        m = rj(os.path.relpath(p, ROOT), {}) or {}
        if "contradiction" in str(m.get("title", "")).lower() or "job failed" in str(m.get("title", "")).lower():
            continue
        if p.endswith("-today.json"):
            if p == answers[-1] and str(m.get("message")) != fin["text"][:900]:
                v.append("the newest answer message on the phone differs from the answer at the top of TODAY")
            continue
        scan(m.get("message"), allowed, "the phone message '%s'" % m.get("title"), v)
    return sorted(set(v))


# The ticket rules the saved "last good" answer was made under. Change this whenever a rule that decides what may be a ticket
# changes, so that a failed run can never bring back tickets the newest rules forbid (1 Dec 2026).
RULES = "2026-12-01: stocks only, confirmed US dollars, above the S&P 500"


def fail(v):
    # keep the last good answer, marked STALE; rebuild the brief with it; alert the phone
    acts = rj("state/actions.json", {}) or {}
    good = rj("state/actions_last_good.json", None)
    good = good if isinstance(good, dict) and good.get("rules") == RULES and isinstance(good.get("final"), dict) else None
    if good:
        fin = dict(good["final"])
    else:
        # no answer made under today's rules: no ticket at all, and never the one that just failed its checks
        why = "The newest run failed its checks, and there is no earlier answer made under today's rules, so no ticket is shown."
        fin = {"headline": "DO NOTHING TODAY", "reason": why, "lines": [], "dropped": [], "standing": [], "text": "DO NOTHING TODAY" + chr(10) + why, "action_keys": [],
               "action_tickers": []}
    fin.update(stale=True, stale_note=why if not good else "The newest run contradicted itself (%d problem%s), so this is the last good answer." % (len(v), "" if len(v) == 1 else "s"))
    acts["final"] = fin
    acts["contradictions"] = v
    with open(os.path.join(ROOT, "state", "actions.json"), "w", encoding="utf-8") as f:
        json.dump(acts, f, indent=1)
        f.write("\n")
    d = os.path.join(ROOT, "outbox", "queue")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "%s-contradiction.json" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")), "w", encoding="utf-8") as f:
        json.dump({"title": "Market Council: contradiction found", "message": "The newest run contradicted itself, so the app shows the last good answer or no ticket, marked STALE. Open TODAY.",
                   "click": "https://benipkun.github.io/market-council/#today", "tags": ["warning"]}, f, indent=1)
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        import render_brief
        render_brief.main()
    except Exception:
        pass


def main():
    v = check() + check_conviction()
    state = {"as_of": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "ok": not v, "problems": v}
    with open(os.path.join(ROOT, "state", "consistency.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
        f.write("\n")
    if v:
        fail(v)
        print("consistency: %d contradiction%s; the last good answer stays up, marked STALE" % (len(v), "" if len(v) == 1 else "s"))
        for x in v[:10]:
            print(" -", x)
        return 1
    acts = rj("state/actions.json", {}) or {}
    with open(os.path.join(ROOT, "state", "actions_last_good.json"), "w", encoding="utf-8") as f:
        json.dump({"as_of": acts.get("as_of"), "rules": RULES, "final": acts.get("final")}, f, indent=1)
        f.write("\n")
    print("consistency: ok, one answer everywhere: " + str((acts.get("final") or {}).get("headline")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
