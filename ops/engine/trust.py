"""Ideas Ben backs (1 Dec 2026: "sometimes the app should put trust into my ideas"). Standard library only.

Trust is a time limit on one holding. Until it ends, the holding is not sold to pay for another idea or to reach the
target split. It changes nothing else: the maximum-loss rule, the take-profit, every forecast, every size and every other
limit stay as they are. It is not a conviction holding (that is UBER, state/decisions.json keeps).

Every backed idea is scored from the first desk run with both prices against the S&P 500 fund, winners and losers alike, apart
from the system's record. The log is kept in state/decisions.json ("trust_log"); Ben's answers are kinds trust, trust_stop.
"""
import datetime
import re

DAYS, MAX_DAYS, MIN_CASES = 90, 365, 20


def _day(s):
    try:
        return datetime.date.fromisoformat(str(s or "")[:10])
    except ValueError:
        return None


def records(answers, prev, today, prices, spy, kept=(), held=None):
    """The updated log. prices: share prices, which can be missing; spy: the S&P 500 fund's price; held: every share in the
    books (the shares with a price if not given). A missing price never ends trust: only a holding gone from the books does."""
    held = set(prices) if held is None else set(held)
    today = _day(today).isoformat()
    log = [dict(r) for r in prev or []]
    for a in sorted(answers, key=lambda a: str(a.get("at"))):
        t, start = str(a.get("ticker") or "").upper(), _day(a.get("at"))
        if a.get("kind") != "trust" or a["id"] in [r["id"] for r in log] or not start:
            continue
        if not re.fullmatch(r"[A-Z0-9.]{1,12}", t) or t not in held or t in kept:
            continue
        until = min(_day(a.get("by")) or start + datetime.timedelta(days=DAYS), start + datetime.timedelta(days=MAX_DAYS)).isoformat()
        if until <= max(today, start.isoformat()):
            continue
        for r in log:
            if r["ticker"] == t and r["status"] == "active":
                r.update(status="ended", ended=today, why="replaced by a newer one")
        note = re.sub(r"[<>]", "", str(a.get("note") or ""))[:160]
        log.append({"id": a["id"], "ticker": t, "note": note, "set_at": a["at"], "until": until, "status": "active", "scored_from": None,
                    "scored_to": None, "start_price": None, "start_spy": None, "move": None, "fund_move": None})
    stopped = set(a["id"] for a in answers if a.get("kind") == "trust_stop")
    for r in log:
        if r["status"] != "active":
            continue
        px = prices.get(r["ticker"])
        over = today >= r["until"]
        if px and spy and not r["start_price"] and not over:
            r.update(start_price=px, start_spy=spy, scored_from=today)
        if px and spy and r["start_price"] and today <= r["until"]:      # a late run never scores days after the end
            r.update(move=round(px / r["start_price"] - 1, 4), fund_move=round(spy / r["start_spy"] - 1, 4), scored_to=today)
        why = ("stopped by you" if r["id"] in stopped else "sold" if r["ticker"] not in held else
               "now a conviction holding" if r["ticker"] in kept else "its end date arrived" if over else None)
        if why:
            r.update(status="ended", ended=min(today, r["until"]), why=why)
    return log


def active(dec, today):
    """Backed ideas in force today, by ticker. The date is checked here too, so trust ends on time between desk runs."""
    today = str(today)[:10]
    keeps = (dec or {}).get("keeps") or {}
    return dict((r["ticker"], r) for r in (dec or {}).get("trust_log") or []
                if r.get("status") == "active" and today < r["until"] and r["ticker"] not in keeps)


def summary(log):
    done = [r for r in log or [] if r.get("status") == "ended" and r.get("move") is not None and r.get("fund_move") is not None]
    beat = sum(1 for r in done if r["move"] > r["fund_move"])
    text = "%d of %d ended ideas beat the S&P 500 fund (price changes only: no fees or dividends)." % (beat, len(done)) if done else "No backed idea has ended yet."
    if len(done) < MIN_CASES:
        text += " Under %d cases: too few cases to rely on." % MIN_CASES
    return {"ended": len(done), "beat": beat, "text": text}
