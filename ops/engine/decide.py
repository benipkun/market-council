# Market Council decision desk: decision cards, the rebalance plan, timed plans, hold projections,
# the doomsday steps, the morning check and the paper book. Everything here is worked out from
# written rules and the engine's numbers. It prepares order tickets for Ben to place himself; it has
# no connection that could place an order. Answers arrive as small files in answers/ written by the
# app; they are read as data only.
import datetime
import json
import math
import os
import re
import time
import traceback
import urllib.request

import numpy as np

import engine as E
import trust as TR

QUICK = os.environ.get("MC_QUICK") == "1"
COST = 0.0025
TRANCHES = 3
TRANCHE_DAYS = 30
SNOOZE_DAYS = 14
BOUGHT_DAYS = 30        # after you buy a share, no idea card suggests it again for this many days
CARD_DAYS = 7
MIN_ORDER = 5.0
BUY_MARGIN = 0.20
Z80 = 1.2816
APP = "https://benipkun.github.io/market-council/"
LEVELS = ["Normal", "Watch", "Defensive", "Doomsday"]
KEEP = {"Normal": 1.0, "Watch": 1.0, "Defensive": 0.6, "Doomsday": 0.3}


def r2(x, n=2):
    return E.rd(x, n)


def day(s):
    return datetime.date.fromisoformat(str(s)[:10])


def txt(s, n=160):
    return re.sub(r"[^\x20-\x7e]", "", str(s or "")).strip()[:n]


def usd(x):
    return "$%s" % ("{:,.2f}".format(abs(float(x))))


def pc(x, n=0):
    return ("%." + str(n) + "f%%") % (100.0 * float(x))


def phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


# ---------------------------------------------------------------- answers written by the app
def stocks_only(wanted):
    """Ben, 1 Dec 2026: no card may suggest a bond, an ETF or another fund. A sale of a fund he holds may still be raised."""
    import proof as PR
    out = []
    for w in wanted:
        names = [w.get("ticker")] + [g.get("ticker") for g in w.get("legs") or []]
        if w.get("kind") == "sell" or (w.get("key") not in ("CORE", "REBAL") and w.get("kind") != "rebalance" and all(PR.is_stock(t) for t in names if t)):
            out.append(w)
    return out


def card_quotes(tickers, old, sources=None, now=None):
    """The newest price, the currency and the kind of every share on an idea card, so a ticket is a confirmed company share
    in US dollars and fits today's price. A known currency and kind are kept when no quote can be read; an old price never is."""
    import prices as PX
    now = now or datetime.datetime.now(datetime.timezone.utc)
    tickers = sorted(set(t for t in tickers if t))
    try:
        c, n = (sources or PX.sources)(tickers, missing_only=True)
    except Exception:
        c, n = {}, {}
    out = {}
    for t in tickers:
        q = c.get(t) or n.get(t)
        was = (old or {}).get(t) if isinstance((old or {}).get(t), dict) else {}
        if isinstance(q, dict) and q.get("ccy"):
            u = PX.usable(q, now)
            out[t] = {"ccy": q["ccy"], "kind": q.get("kind") or was.get("kind"), "px": u["px"] if u else None, "at": PX.iso(u["at"]) if u else None}
        elif was.get("ccy"):
            out[t] = {"ccy": was["ccy"], "kind": was.get("kind"), "px": None, "at": None}
    return out


def read_answers():
    try:
        names = sorted(os.listdir(os.path.join(E.ROOT, "answers")))
    except Exception:
        names = []
    out = []
    for n in names[-600:]:
        if not n.endswith(".json"):
            continue
        a = E.rj("answers/" + n, None)
        if not isinstance(a, dict) or str(a.get("kind")) not in ("decision", "morning", "plan", "plan_stop", "keep", "keep_stop", "trust", "trust_stop", "test_card", "label"):
            continue
        at = str(a.get("at") or "")
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at):
            m = re.match(r"(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)", n)
            at = ("%s-%s-%sT%s:%s:%sZ" % m.groups()) if m else E.now_iso()
        a["at"] = at
        a["id"] = txt(a.get("id"), 60)
        if a["id"] and re.fullmatch(r"[A-Za-z0-9:_.-]+", a["id"]):
            out.append(a)
    return out


# ---------------------------------------------------------------- the portfolio as the engine sees it
def positions(snap, quant):
    nav = float(snap.get("nav") or 0)
    assets, risk = quant.get("assets") or {}, {p.get("t"): p for p in (quant.get("health") or {}).get("positions") or []}
    out = []
    for p in snap.get("positions") or []:
        t, mv = p.get("ticker"), float(p.get("market_value") or 0)
        if not t or mv <= 0:
            continue
        a = assets.get(t) or {}
        px = float(a.get("last") or p.get("last_price") or 0)
        qty = float(p["qty"]) if p.get("qty") else (mv / px if px else None)
        cost = float(p["cost_basis"]) if p.get("cost_basis") else None
        out.append({"t": t, "mv": mv, "w": mv / nav if nav else 0.0, "px": px, "qty": qty, "cost": cost, "cls": a.get("cls") or "Equity",
                    "name": a.get("name") or t, "vol": a.get("vol_1y"), "vol20": a.get("vol_20d"), "mu": a.get("mu_est"),
                    "pl": (mv / cost - 1) if cost else None, "risk_share": (risk.get(t) or {}).get("risk_share")})
    return out


def port_vol(weights, quant):
    c, assets = quant.get("corr") or {}, quant.get("assets") or {}
    tk, m = c.get("tickers") or [], c.get("m") or []
    ts = [t for t in weights if t in tk and weights[t] > 0 and (assets.get(t) or {}).get("vol_1y")]
    if not ts:
        return None
    ws = np.array([weights[t] * assets[t]["vol_1y"] for t in ts])
    R = np.array([[m[tk.index(a)][tk.index(b)] for b in ts] for a in ts], dtype=float)
    return float(math.sqrt(max(0.0, ws @ R @ ws)))


# ---------------------------------------------------------------- positions Ben has decided to keep, with his own target and review date
def keep_plans(answers, pos, now):
    stopped = set(a["id"] for a in answers if a.get("kind") == "keep_stop")
    by, out = {p["t"]: p for p in pos}, {}
    for a in answers:
        if a.get("kind") != "keep" or a["id"] in stopped:
            continue
        t = txt(a.get("ticker"), 12).upper()
        if not re.fullmatch(r"[A-Z0-9.]{1,12}", t) or t not in by:
            continue
        try:
            target = float(a.get("target")) if a.get("target") not in (None, "") else None
        except Exception:
            target = None
        try:
            due = day(a.get("by")).isoformat() if a.get("by") else None
        except Exception:
            due = None
        p = by[t]
        s, mu, sig = p["px"], float(p.get("mu") or 0.0), float(p.get("vol") or 0.3)
        k = {"id": a["id"], "ticker": t, "target": r2(target) if target and target > 0 else None, "by": due, "set_at": a["at"], "note": txt(a.get("note"), 160) or None,
             "price": r2(s), "weight": r2(p["w"], 4), "reached": False, "overdue": False}
        if k["target"] and s > 0:
            k["to_target"] = r2(target / s - 1, 4)
            k["reached"] = bool(s >= target)
            if due and not k["reached"] and day(due) > day(now):
                yrs = (day(due) - day(now)).days / 365.0
                b, nu, sd = math.log(target / s), mu - sig * sig / 2, sig * math.sqrt(yrs)
                k["chance_touch"] = r2(min(1.0, phi((-b + nu * yrs) / sd) + math.exp(2 * nu * b / (sig * sig)) * phi((-b - nu * yrs) / sd)), 4)
                k["chance_touch_no_drift"] = r2(min(1.0, 2 * phi(-b / sd)), 4)
                k["chance_above_on_date"] = r2(phi((nu * yrs - b) / sd), 4)
                k["method"] = ("Chance that a price moving at random with last year's volatility (%s) and the engine's return estimate (%s a year) touches the target "
                               "before the date. With no assumed return at all it is the lower figure. A model estimate, not a forecast." % (pc(sig), pc(mu, 1)))
        k["overdue"] = bool(due and day(due) <= day(now) and not k["reached"])
        out[t] = k
    return out


def keep_cards(keeps, pos, lim, nav, conviction=()):
    # board cycle 10 (I62): a conviction holding (Ben, 15 Nov 2026) never gets a sell card; reaching the target or the
    # review date is an alert that reports the fact and asks nothing (state/plans.json events)
    out, by = [], {p["t"]: p for p in pos}
    for t, k in keeps.items():
        if t in conviction:
            continue
        p = by[t]
        over = max(0.0, p["w"] - lim["stock_cap"]) * nav
        if not (k["reached"] or k["overdue"]) or over < MIN_ORDER or not p["px"]:
            continue
        hit = k["reached"]
        out.append({"key": "KEEP:" + t, "kind": "target" if hit else "review", "ticker": t,
                    "title": ("%s reached your target of %s: sell %s to bring it to the %s limit" % (t, usd(k["target"]), usd(over), pc(lim["stock_cap"]))) if hit else
                             ("%s has not reached %s by %s: sell %s to bring it to the %s limit" % (t, usd(k["target"]), k["by"], usd(over), pc(lim["stock_cap"]))),
                    "title_plain": ("%s reached your target of %s: sell down to the %s limit" % (t, usd(k["target"]), pc(lim["stock_cap"]))) if hit else
                                   ("%s has not reached %s by %s: sell down to the %s limit" % (t, usd(k["target"]), k["by"], pc(lim["stock_cap"]))),
                    "orders": [{"side": "sell", "ticker": t, "name": p["name"], "usd": r2(over), "pct_nav": r2(over / nav, 4), "ref_price": r2(p["px"], 4),
                                "limit": r2(p["px"] * 0.995), "qty": r2(over / p["px"], 4)}],
                    "why": [("You set %s as the target for %s on %s; the last close is %s." if hit else "You set %s as the target for %s on %s, to be reached by the review date; the last close is %s.")
                            % (usd(k["target"]), t, k["set_at"][:10], usd(p["px"])),
                            "%s is %s of the portfolio; the limit for one company in your profile is %s." % (t, pc(p["w"], 1), pc(lim["stock_cap"]))],
                    "against": ["Saying no keeps the position as it is; set a new target and date on the position's hold plan so the plan stays explicit."],
                    "method": "Raised because the position you chose to keep has reached its target, or its review date has passed. Amount = the part above the one-company limit."})
    return out


# ---------------------------------------------------------------- item 14: the rebalance plan
def rebalance(pos, quant, lim, nav, uni, ix, kept=()):
    cap, fund_cap, min_cash = lim["stock_cap"], E.FUND_CAP, lim["min_cash"]
    cur = {p["t"]: p["w"] for p in pos}
    tgt = {p["t"]: (p["w"] if p["t"] in kept else min(p["w"], cap if p["cls"] == "Equity" else fund_cap)) for p in pos}
    free = 1.0 - sum(tgt.values()) - min_cash
    wide = (quant.get("opt") or {}).get("wide") or {}
    tw = dict(zip(wide.get("tickers") or [], ((wide.get("methods") or {}).get("target") or {}).get("w") or []))
    funds = {t: x for t, x in tw.items() if t not in cur and x and x > 0.005}
    if not funds:
        rows = sorted((quant.get("additions") or {}).get("rows") or [], key=lambda r: r.get("d10") or 0)[:3]
        funds = {r["t"]: 1.0 for r in rows if r.get("t") and r["t"] not in cur}
    alloc, left, pool = {}, max(0.0, free), dict(funds)
    while pool and left > 1e-6:
        tot = sum(pool.values())
        capped = [t for t in pool if left * pool[t] / tot > fund_cap + 1e-9]
        if not capped:
            for t in pool:
                alloc[t] = left * pool[t] / tot
            left = 0.0
            break
        for t in capped:
            alloc[t] = fund_cap
            left -= fund_cap
            del pool[t]
    tgt.update(alloc)
    needed = any(cur[t] - tgt[t] > 0.02 for t in cur)
    assets, meta = quant.get("assets") or {}, uni.get("assets") or {}
    rows = []
    for t in sorted(tgt, key=lambda k: (k not in cur, -cur.get(k, 0.0), -tgt[k])):
        a = assets.get(t) or {}
        rows.append({"t": t, "name": a.get("name") or (meta.get(t) or {}).get("name") or t, "cls": a.get("cls"), "now": r2(cur.get(t, 0.0), 4),
                     "target": r2(tgt[t], 4), "change_usd": r2((tgt[t] - cur.get(t, 0.0)) * nav), "eu": (meta.get(t) or {}).get("eu"), "kept": t in kept,
                     "over_limit": bool(t in cur and cur[t] > (cap if a.get("cls", "Equity") == "Equity" else fund_cap) + 0.02)})
    cash_now = max(0.0, 1.0 - sum(cur.values()))
    before, after = port_vol(cur, quant), port_vol(tgt, quant)
    turnover = sum(abs(tgt[t] - cur.get(t, 0.0)) for t in tgt) * nav
    return {"needed": bool(needed), "kept": sorted(t for t in kept if t in cur), "rows": rows, "cur": cur, "tgt": tgt, "cash_now": r2(cash_now, 4), "cash_target": r2(max(0.0, 1.0 - sum(tgt.values())), 4),
            "vol_before": r2(before, 4), "vol_after": r2(after, 4), "target_vol": lim.get("target_vol"), "largest_before": r2(max(cur.values()) if cur else 0, 4),
            "largest_after": r2(max(tgt.values()) if tgt else 0, 4), "turnover_usd": r2(turnover), "cost_usd": r2(turnover * COST), "tranches": TRANCHES,
            "method": "Every position above its limit (%s for one company, %s for one fund) is cut to the limit; positions under their limit are "
                      "left alone; %s is kept as cash; the money released goes into the funds the engine's target-volatility mix uses, in the "
                      "same proportions. Done in %d parts about a month apart. A position you chose to keep is never trimmed by this plan. "
                      "Volatility is worked out from the last 252 trading days of prices and is an estimate." % (pc(cap), pc(fund_cap), pc(min_cash), TRANCHES),
            "note": "Fund tickers are US-listed stand-ins. In the EU buy the equivalent listed here if your broker offers it; check its cost first."}


def tranche_orders(plan, pos, nav, frac, quant, uni):
    by = {p["t"]: p for p in pos}
    assets, meta = quant.get("assets") or {}, uni.get("assets") or {}
    orders = []
    for t, target in plan["tgt"].items():
        gap = (target - plan["cur"].get(t, 0.0)) * nav * frac
        if abs(gap) < MIN_ORDER:
            continue
        px = float((assets.get(t) or {}).get("last") or (by.get(t) or {}).get("px") or 0)
        if px <= 0:
            continue
        side = "sell" if gap < 0 else "buy"
        o = {"side": side, "ticker": t, "name": (assets.get(t) or {}).get("name") or t, "usd": r2(abs(gap)), "pct_nav": r2(abs(gap) / nav, 4),
             "ref_price": r2(px, 4), "limit": r2(px * (0.995 if side == "sell" else 1.005)), "qty": r2(abs(gap) / px, 4), "eu": (meta.get(t) or {}).get("eu")}
        p = by.get(t)
        if side == "sell" and p and p.get("pl") is not None:
            g = abs(gap) * (1 - 1 / (1 + p["pl"]))
            o["tax_note"] = ("Sold above cost: a gain of about %s to report (estimate)." if g > 0 else "Sold below cost: a loss of about %s, so no gain to tax on this sale (estimate).") % usd(g)
            o["tax_plain"] = "Sold above cost: there is a gain to report (estimate)." if g > 0 else "Sold below cost, so no gain to tax on this sale (estimate)."
        orders.append(o)
    orders.sort(key=lambda o: (o["side"] != "sell", -o["usd"]))
    return orders


# ---------------------------------------------------------------- item 13: decision cards
def council_verdict(council, t):
    v = [x for x in (council or {}).get("verdicts") or [] if x.get("ticker") == t]
    return v[-1].get("verdict") if v else None


def screen(ix, pos, quant, lim, nav, cash, council, now):
    held = {p["t"]: p for p in pos}
    assets, rows, cards = quant.get("assets") or {}, [], []
    for c in (ix or {}).get("cards") or []:
        t = c.get("t")
        a, w = assets.get(t) or {}, (held.get(t) or {}).get("w", 0.0)
        fair, mos, px = c.get("fair"), c.get("mos"), a.get("last")
        row = {"t": t, "held": t in held, "price": px, "fair": fair, "mos": mos, "result": "no card"}
        v = council_verdict(council, t)
        if fair is None or mos is None or not px:
            row["why"] = "no own fair value per share to compare the price with"
        elif mos < BUY_MARGIN:
            row["why"] = "price is %s our fair value of %s; a buy card needs it at least %s below" % (
                (pc(-mos) + " above") if mos < 0 else (pc(mos) + " below"), usd(fair), pc(BUY_MARGIN))
        elif v == "fails":
            row["why"] = "cheap enough on our numbers, but the Councillor's challenge says the case fails"
        elif w >= lim["stock_cap"]:
            row["why"] = "cheap enough, but the position is already at the %s limit for one company" % pc(lim["stock_cap"])
        else:
            stop_pct = max(0.05, 2 * float(a.get("vol_20d") or a.get("vol_1y") or 0.3) / math.sqrt(252) * math.sqrt(10))
            size = min(lim["risk_per_trade"] * nav / stop_pct, (lim["stock_cap"] - w) * nav, max(0.0, cash - lim["min_cash"] * nav))
            if size < MIN_ORDER:
                row["why"] = "passes the buy rules (price %s below our fair value), but there is no free cash above the %s reserve" % (pc(mos), pc(lim["min_cash"]))
                row["result"] = "would buy with cash"
            else:
                limit = px * 1.005
                tp = min(float(fair), limit * (1 + 2 * stop_pct))
                row["result"], row["why"] = "buy card", "price %s below our fair value" % pc(mos)
                cards.append({"key": "BUY:" + t, "kind": "buy", "ticker": t, "title": "Buy %s of %s" % (usd(size), t),
                              "title_plain": "Buy %s: %s of the portfolio" % (t, pc(size / nav, 1)),
                              "orders": [{"side": "buy", "ticker": t, "name": a.get("name") or t, "usd": r2(size), "pct_nav": r2(size / nav, 4), "ref_price": r2(px, 4),
                                          "limit": r2(limit), "qty": r2(size / limit, 4), "stop": r2(limit * (1 - stop_pct)), "take_profit": r2(tp), "stop_pct": r2(stop_pct, 4)}],
                              "why": ["Price %s is %s below our own fair value of %s (five-year cash-flow estimate)." % (usd(px), pc(mos), usd(fair)),
                                      "Analysts' average target: %s." % (usd(c["target"]) if c.get("target") else "not available"),
                                      "Councillor: %s." % (v or "no verdict yet")],
                              "against": ["The fair value is an estimate that moves a lot with the discount rate; see the sensitivity table on the card.",
                                          {"t": "If the stop at %s is hit the loss is about %s, which is %s of the portfolio." % (usd(limit * (1 - stop_pct)), usd(size * stop_pct), pc(size * stop_pct / nav, 1)),
                                           "plain": "If the stop at %s is hit the loss is %s of the portfolio." % (usd(limit * (1 - stop_pct)), pc(size * stop_pct / nav, 1))}],
                              "method": "Size = risk per trade (%s of the portfolio) divided by the stop distance (twice the 20-day volatility over ten days, at least 5%%), "
                                        "capped by the one-company limit and by free cash. Take-profit = the lower of our fair value and twice the stop distance." % pc(lim["risk_per_trade"], 2)})
        rows.append(row)
    return rows, cards


def short_ideas(ix, pos, quant, lim, nav):
    # item 6: a short is only ever a card when the profile allows it; the safeguards are part of the card itself
    assets, held, ideas, cards = quant.get("assets") or {}, set(p["t"] for p in pos), [], []
    for c in (ix or {}).get("cards") or []:
        t, fair, mos = c.get("t"), c.get("fair"), c.get("mos")
        a = assets.get(t) or {}
        px = a.get("last")
        rows = E.read_cache(t)
        if t in held or fair is None or mos is None or not px or mos > -0.30 or len(rows) < 200:
            continue
        m200 = float(np.mean([v for d, v in rows[-200:]]))
        if px >= m200:
            continue
        stop_pct = max(0.08, 2 * float(a.get("vol_20d") or a.get("vol_1y") or 0.4) / math.sqrt(252) * math.sqrt(10))
        size = min(lim["risk_per_trade"] * nav / stop_pct, lim["stock_cap"] / 2 * nav)
        entry, stop = px * 0.995, px * 0.995 * (1 + stop_pct)
        target = max(float(fair), entry * (1 - 2 * stop_pct))
        ideas.append({"t": t, "price": r2(px), "fair": r2(fair), "above_fair": r2(-mos, 4), "avg_200d": r2(m200), "stop": r2(stop), "stop_pct": r2(stop_pct, 4),
                      "why": "price %s above our fair value of %s and under its 200-day average of %s" % (pc(-mos), usd(fair), usd(m200))})
        if lim.get("shorts") and size >= MIN_ORDER:
            cards.append({"key": "SHORT:" + t, "kind": "short", "ticker": t, "title": "Short %s of %s" % (usd(size), t), "title_plain": "Short %s: %s of the portfolio" % (t, pc(size / nav, 1)),
                          "orders": [{"side": "short", "ticker": t, "name": a.get("name") or t, "usd": r2(size), "pct_nav": r2(size / nav, 4), "ref_price": r2(px, 4), "limit": r2(entry),
                                      "qty": r2(size / entry, 4), "stop": r2(stop), "take_profit": r2(target), "stop_pct": r2(stop_pct, 4)}],
                          "why": ["Price %s is %s above our own fair value of %s (estimate) and under its 200-day average of %s." % (usd(px), pc(-mos), usd(fair), usd(m200))],
                          "against": ["A short can lose more than the amount sold: the loss has no ceiling if the price keeps rising.",
                                      "Borrow cost: no free source gives it, so read the fee your broker shows before placing. At an assumed 3% a year (estimate) three months cost about 0.75% of the position.",
                                      {"t": "The stop at %s is mandatory: place it as a buy-stop together with the order. If it is hit the loss is about %s (%s of the portfolio)." % (usd(stop), usd(size * stop_pct), pc(size * stop_pct / nav, 1)),
                                       "plain": "The stop at %s is mandatory: place it as a buy-stop together with the order. If it is hit the loss is %s of the portfolio." % (usd(stop), pc(size * stop_pct / nav, 1))},
                                      "Dividends paid while you are short are charged to you, and the broker can close the position if the shares are recalled."],
                          "method": "Raised only when the price is at least 30%% above our own fair value and under its 200-day average. Size = risk per trade (%s of the portfolio) "
                                    "divided by the stop distance (twice the 20-day volatility over ten days, at least 8%%), capped at half the one-company limit." % pc(lim["risk_per_trade"], 2)})
    return {"allowed": bool(lim.get("shorts")), "ideas": ideas,
            "safeguards": ["Shown only when the risk profile switches short selling on and the risk level is 4 or 5.", "Every short card states that the loss has no ceiling.",
                           "Every short card carries a stop that must be placed with the order.", "Every short card states the borrow cost, or says plainly that it must be read from the broker.",
                           "Size is capped at half the one-company limit."],
            "rule": "A share qualifies when its price is at least 30% above our own fair value and it trades under its 200-day average."}, cards


def sell_cards(pos, prof, nav, conviction=()):
    # a conviction holding below the maximum-loss line is an alert that reports the fact (state/plans.json events), not a sell card
    out, ml = [], float(prof.get("max_loss_pct") or 25) / 100.0
    for p in pos:
        if p["t"] in conviction:
            continue
        if p.get("pl") is not None and p["pl"] <= -ml:
            out.append({"key": "SELL:" + p["t"], "kind": "sell", "ticker": p["t"], "title": "Sell %s: it has lost more than your maximum loss" % p["t"],
                        "orders": [{"side": "sell", "ticker": p["t"], "name": p["name"], "usd": r2(p["mv"]), "pct_nav": r2(p["mv"] / nav, 4), "ref_price": r2(p["px"], 4),
                                    "limit": r2(p["px"] * 0.995), "qty": r2(p["qty"], 4) if p.get("qty") else None}],
                        "why": ["%s is %s below what you paid; your profile's maximum loss is %s." % (p["t"], pc(-p["pl"]), pc(ml))],
                        "against": ["Selling after a fall locks the loss in; the rule exists so that one position cannot keep falling without a decision."],
                        "method": "Loss = market value / cost - 1, from the books. Trigger = the maximum loss in the risk profile."})
    return out


def settle(prev_cards, answers, ledger, now):
    today = day(now)
    cards = [dict(c) for c in prev_cards or []]
    ans = {a["id"]: a for a in answers if a.get("kind") == "decision" and a.get("answer") in ("yes", "no")}
    trades = [e for e in (ledger or {}).get("entries") or [] if e.get("status") == "applied" and e.get("ticker") and e.get("action") in ("buy", "sell")]
    for c in cards:
        a = ans.get(c["id"])
        if a and c["status"] == "open":
            c["status"] = "approved" if a["answer"] == "yes" else "declined"
            c["answered_at"], c["note"] = a["at"], txt(a.get("note"), 200) or None
            try:
                c["approved_size"] = float(a["size"]) if a.get("size") and 10 <= float(a["size"]) <= 100000 else None
            except Exception:
                c["approved_size"] = None
        if c["status"] == "approved":
            want = set((o["ticker"], o["side"]) for o in c.get("orders") or []) | set((g["ticker"], "buy") for g in c.get("legs") or [])
            if not want and c.get("kind") == "idea" and c.get("ticker"):
                want = {(c["ticker"], "buy")}             # an idea card has no order list: its buy is the trade (4 Nov 2026)
            got = set((e["ticker"], e["action"]) for e in trades if str(e.get("at") or "") >= str(c.get("answered_at") or ""))
            if want and (want & got):
                c["status"], c["done_at"] = "done", now
                c["logged"] = "%d of %d orders logged in the books" % (len(want & got), len(want))
            elif (today - day(c.get("answered_at") or c["created"])).days > 10:
                c["status"], c["closed_at"], c["closed_why"] = "lapsed", now, "approved, but no matching trade was logged within 10 days"
        # a suggestion you carried out without pressing yes: you bought the share, so the card is done
        if c["status"] == "open" and c.get("kind") == "idea" and c.get("ticker"):
            b = recent_buy(trades, c["ticker"], now)
            if b and str(b.get("at")) >= str(c.get("created")):
                c["status"], c["done_at"] = "done", now
                c["logged"] = "you bought %s on %s ($%.2f)" % (c["ticker"], str(b.get("at"))[:10], float(b.get("usd") or 0))
            elif b and not (c.get("verdict") or {}).get("buy"):
                c["status"], c["closed_at"] = "withdrawn", now
                c["closed_why"] = "you bought %s on %s; only a new buy signal for it is shown" % (c["ticker"], str(b.get("at"))[:10])
    return cards


def recent_buy(trades, ticker, now):
    # the latest applied buy of this share within BOUGHT_DAYS, or None
    hits = [e for e in trades if e.get("action") == "buy" and e.get("ticker") == ticker and (day(now) - day(str(e.get("at"))[:10])).days < BOUGHT_DAYS]
    return sorted(hits, key=lambda e: str(e.get("at")))[-1] if hits else None


def merge_cards(cards, wanted, now, reasons=None, bought=None):
    today = day(now)
    bought = set(bought or [])
    live = {}
    for c in cards:
        if c["status"] in ("open", "approved"):
            live[c["key"]] = c
    keys = set(w["key"] for w in wanted)
    for c in cards:
        if c["status"] == "open" and c["key"] not in keys:
            c["status"], c["closed_at"] = "withdrawn", now
            c["closed_why"] = (reasons or {}).get(c["key"]) or (reasons or {}).get(c["key"].split(":")[0] + ":*") or "the numbers that raised it no longer hold"
        elif c["status"] == "open" and day(c["expires"]) < today:
            c["status"], c["closed_at"], c["closed_why"] = "expired", now, "no answer before it ran out"
    for w in wanted:
        old = live.get(w["key"])
        if old and old["status"] == "approved":
            continue
        if old and old["status"] == "open":
            for k in ("title", "title_plain", "orders", "why", "against", "method", "effect", "part", "source", "source_id", "name", "legs", "entry", "stop", "take_profit", "stop_pct", "target_pct", "exit_rule", "gain_basis", "measured", "sizes", "min_size", "funding", "record", "rank", "greyed", "grey_reason", "profile_size", "price_at", "stale", "checks", "cost", "price_check", "forecast_line", "portfolio", "verdict"):
                if k in w:
                    old[k] = w[k]
            old["refreshed"] = now
            continue
        # a share you bought recently: its old signals are done; only a new signal the action list would buy is raised again
        if w.get("kind") == "idea" and w.get("ticker") in bought and not (w.get("verdict") or {}).get("buy"):
            continue
        last_no = [c for c in cards if c["key"] == w["key"] and c["status"] == "declined"]
        if last_no and (today - day(last_no[-1].get("answered_at") or last_no[-1]["created"])).days < SNOOZE_DAYS:
            continue
        n = len([c for c in cards if c["created"][:10] == now[:10]]) + 1
        c = dict(w)
        c.update({"id": "%s%s-%d" % (w["kind"][0].upper(), now[:10].replace("-", ""), n), "created": now, "status": "open",
                  "expires": (today + datetime.timedelta(days=int(w.get("valid_days") or CARD_DAYS))).isoformat(), "estimate": True})
        cards.append(c)
    return cards[-40:]


# ---------------------------------------------------------------- item 16: what holding should look like
def first_buy(ledger, t):
    b = [e for e in (ledger or {}).get("entries") or [] if e.get("ticker") == t and e.get("action") == "buy" and e.get("status") == "applied" and e.get("price")]
    if not b:
        return None
    b.sort(key=lambda e: str(e.get("at")))
    q = sum(float(e.get("qty") or 0) for e in b)
    px = (sum(float(e.get("qty") or 0) * float(e["price"]) for e in b) / q) if q else float(b[0]["price"])
    return {"date": str(b[0]["at"])[:10], "price": px}


def band(s, mu, sig, years):
    drift = (mu - sig * sig / 2) * years
    return [r2(s * math.exp(drift - Z80 * sig * math.sqrt(years))), r2(s * math.exp(drift)), r2(s * math.exp(drift + Z80 * sig * math.sqrt(years)))]


def holds(pos, quant, ix, digest, ledger, prof):
    ml = float(prof.get("max_loss_pct") or 25) / 100.0
    cards = {c.get("t"): c for c in (ix or {}).get("cards") or []}
    tech = (digest or {}).get("technicals") or {}
    out = {}
    for p in pos:
        t, s, mu, sig = p["t"], p["px"], p.get("mu"), p.get("vol")
        if not s or mu is None or not sig:
            out[t] = {"status": "no projection", "why": "no price history for this position"}
            continue
        rows = E.read_cache(t)
        px = [v for d, v in rows]
        h = {"price": r2(s), "range": [{"months": m, "low": band(s, mu, sig, m / 12.0)[0], "mid": band(s, mu, sig, m / 12.0)[1], "high": band(s, mu, sig, m / 12.0)[2]} for m in (1, 3, 12)],
             "mu": mu, "vol": sig, "levels": [], "triggers": []}
        cost_ps = (s / (1 + p["pl"])) if p.get("pl") is not None else None
        if cost_ps:
            h["levels"].append({"name": "Your average cost", "price": r2(cost_ps)})
            h["levels"].append({"name": "Maximum-loss line (%s below cost)" % pc(ml), "price": r2(cost_ps * (1 - ml))})
            h["triggers"].append("Below %s the position has lost more than your maximum loss and a sell card is raised." % usd(cost_ps * (1 - ml)))
        if len(px) >= 200:
            h["levels"].append({"name": "200-day average", "price": r2(float(np.mean(px[-200:])))})
        c = cards.get(t) or {}
        if c.get("fair"):
            h["levels"].append({"name": "Our fair value (estimate)", "price": r2(c["fair"])})
        if c.get("target"):
            h["levels"].append({"name": "Analysts' average target", "price": r2(c["target"])})
        ne = (tech.get(t) or {}).get("next_earnings_date")
        if ne:
            h["next_earnings"] = ne
            h["triggers"].append("Results on %s: the earnings review is redone and the valuation re-run with the new figures." % ne)
        h["triggers"].append("Above %s of the portfolio a trim goes into the rebalance plan." % pc(E.LEVELS[int(prof.get("risk_level") or 3)]["stock_cap"]))
        fb = first_buy(ledger, t)
        if fb and fb["price"] > 0:
            n = len([1 for d, v in rows if d > fb["date"]])
            if n >= 1:
                yrs = n / 252.0
                z = (math.log(s / fb["price"]) - (mu - sig * sig / 2) * yrs) / (sig * math.sqrt(yrs))
                lo, mid, hi = band(fb["price"], mu, sig, yrs)
                h["since_buy"] = {"date": fb["date"], "price": r2(fb["price"]), "days": n, "expected_low": lo, "expected_mid": mid, "expected_high": hi, "z": r2(z)}
                h["status"] = "inside the expected range" if abs(z) <= Z80 else ("below the expected range" if z < 0 else "above the expected range")
        if "status" not in h:
            h["status"] = "purchase date not in the books, so the path since buying cannot be checked"
        h["method"] = ("Range: four times out of five the price should end inside it if the last year's volatility (%s) continues. Centre: the engine's "
                       "return estimate (%s a year), which is an estimate, not a forecast." % (pc(sig), pc(mu, 1)))
        out[t] = h
    return out


def goal(plan, nav, fx, pvol, pmu, now, contrib=None):
    g = (plan or {}).get("goal") or {}
    rates = (fx or {}).get("rates") or []
    if not g.get("amount_huf") or not g.get("by") or not rates or not pvol:
        return None
    rate = float(rates[-1].get("usd_huf") or 0)
    t = day(now)
    months = (int(g["by"][:4]) - t.year) * 12 + int(g["by"][5:7]) - t.month
    if months <= 0 or rate <= 0:
        return None
    yrs, v0, need = months / 12.0, nav * rate, float(g["amount_huf"])
    drift = (pmu - pvol * pvol / 2) * yrs
    z = (math.log(need / v0) - drift) / (pvol * math.sqrt(yrs))
    rm = (1 + pmu) ** (1 / 12.0) - 1
    fv = ((1 + rm) ** months - 1) / rm if rm > 0 else months
    out = {"amount_huf": need, "by": g["by"], "months": months, "usd_huf": r2(rate), "rate_date": rates[-1].get("date"), "value_now_huf": r2(v0, 0),
           "chance_without_adding": r2(1 - phi(z), 4), "middle_outcome_huf": r2(v0 * math.exp(drift), 0),
           "monthly_needed_huf": r2(max(0.0, (need - v0 * (1 + pmu) ** yrs) / fv), 0), "return_assumed": r2(pmu, 4), "vol_assumed": r2(pvol, 4),
           "method": "Today's value in forint, grown at the engine's return estimate with the portfolio's volatility; the monthly amount is what "
                     "closes the gap at that same return. An estimate, sensitive to the return assumed."}
    # the money you plan to add every month (state/contribution.json), counted in forint and in dollars at the latest rate
    c = contrib or {}
    if c.get("amount") and str(c.get("currency") or "HUF").upper() == "HUF" and str(c.get("frequency") or "monthly") == "monthly":
        m = float(c["amount"])
        left = need - m * fv
        zp = (math.log(left / v0) - drift) / (pvol * math.sqrt(yrs)) if left > 0 else None
        out.update({"monthly_planned_huf": r2(m, 0), "monthly_planned_usd": r2(m / rate), "with_plan_middle_huf": r2(v0 * math.exp(drift) + m * fv, 0),
                    "chance_with_plan": r2(1 - phi(zp), 4) if zp is not None else 0.99, "plan_covers_need": bool(m >= out["monthly_needed_huf"]),
                    "plan_note": "With the monthly amount: each payment is taken to grow at the assumed return without swings, so the chance shown is a little too confident."})
    return out


# ---------------------------------------------------------------- item 17: what the doomsday protocol means for these holdings
def doom_steps(pos, quant, lim, nav, uni, lab, conviction=()):
    st = quant.get("stress") or {}
    eq = [p for p in pos if p["cls"] in ("Equity", "Equity fund")]
    total = sum(p["mv"] for p in eq)
    meta = uni.get("assets") or {}
    safe = "US dollar cash"
    steps = {"Normal": {"keep": 1.0, "sell": [], "text": "Nothing to sell. Normal rules apply."},
             "Watch": {"keep": 1.0, "sell": [], "text": "Nothing to sell. No new purchases of single companies; timed plans into broad funds continue."}}
    for lv in ("Defensive", "Doomsday"):
        need, sells, left = total * (1 - KEEP[lv]), [], {p["t"]: p["mv"] for p in eq}
        order = sorted(eq, key=lambda p: (-(p["w"] - lim["stock_cap"]), -(p.get("risk_share") or 0)))
        for p in order:
            over = max(0.0, (p["w"] - lim["stock_cap"]) * nav)
            x = min(need, over, left[p["t"]])
            if x >= 1:
                sells.append({"t": p["t"], "usd": r2(x), "share_of_position": r2(x / p["mv"], 4), "why": "above the one-company limit"})
                left[p["t"]] -= x
                need -= x
        if need >= 1:
            rs = sum((p.get("risk_share") or 0) for p in order) or 1.0
            for p in order:
                x = min(left[p["t"]], need * ((p.get("risk_share") or 0) / rs) if rs else 0)
                if x >= 1:
                    hit = [s for s in sells if s["t"] == p["t"]]
                    if hit:
                        hit[0]["usd"] = r2(hit[0]["usd"] + x)
                        hit[0]["share_of_position"] = r2(hit[0]["usd"] / p["mv"], 4)
                        hit[0]["why"] += ", then by its share of the portfolio's swings"
                    else:
                        sells.append({"t": p["t"], "usd": r2(x), "share_of_position": r2(x / p["mv"], 4), "why": "by its share of the portfolio's swings"})
        # board cycle 10 (I62): a conviction holding is never in the sell list (Ben, 15 Nov 2026); the other lines keep
        # the amounts the protocol gives them (how to size them without it is card B18)
        kept = sorted(set(s["t"] for s in sells) & set(conviction))
        sells = [s for s in sells if s["t"] not in conviction]
        steps[lv] = {"keep": KEEP[lv], "sell": sells, "total_usd": r2(sum(s["usd"] for s in sells)), "kept": kept,
                     "text": "Bring your shares down to %s of what they are now. Sell in this order; keep the money as %s.%s" % (
                         pc(KEEP[lv]), safe, (" %s is your conviction holding, kept by your choice, and is not in this list." % " and ".join(kept)) if kept else "")}
    d = (lab or {}).get("doomsday") or {}
    return {"level": st.get("level"), "as_of": st.get("as_of"), "steps": steps, "safe": safe,
            "return_rule": "Step back up one level only after ten trading days in a row at a calmer level, buying back the same amounts.",
            "today": steps.get(st.get("level") or "Normal", {}).get("text"),
            "backtest": {k: d.get(k) for k in ("status", "from", "to", "years", "hold", "protocol", "trend200", "verdict", "safe_asset")} if d else None}


# ---------------------------------------------------------------- item 15: timed plans
def add_months(d, k):
    m = d.month - 1 + k
    y, m = d.year + m // 12, m % 12 + 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return datetime.date(y, m, min(d.day, last))


def timed_plans(answers, ledger, now, tranche):
    today, plans, stopped = day(now), [], set(a["id"] for a in answers if a.get("kind") == "plan_stop")
    said = {a["id"]: a for a in answers if a.get("kind") == "morning"}
    buys = [e for e in (ledger or {}).get("entries") or [] if e.get("action") == "buy" and e.get("status") == "applied"]
    for a in answers:
        if a.get("kind") != "plan":
            continue
        t = txt(a.get("ticker"), 12).upper()
        if len(stocks_only([{"ticker": t}])) == 0:
            continue
        try:
            amt, times, start = float(a.get("usd")), int(a.get("times") or 1), day(a.get("start") or a["at"])
        except Exception:
            continue
        every = a.get("every") if a.get("every") in ("week", "2weeks", "month") else "month"
        if not re.fullmatch(r"[A-Z0-9.]{1,12}", t) or not (1 <= amt <= 100000) or not (1 <= times <= 120):
            continue
        parts, done, skipped, due = [], 0, 0, None
        for k in range(times):
            d = add_months(start, k) if every == "month" else start + datetime.timedelta(days=(7 if every == "week" else 14) * k)
            qid = "plan:%s:%d" % (a["id"], k + 1)
            logged = any(e.get("ticker") == t and -2 <= (day(e.get("at")) - d).days <= 5 for e in buys)
            s = said.get(qid, {}).get("answer")
            state = "done" if (logged or s == "yes") else ("skipped" if s == "no" else ("due" if d <= today else "upcoming"))
            done += state == "done"
            skipped += state == "skipped"
            if state == "due" and due is None:
                due = {"id": qid, "n": k + 1, "date": d.isoformat()}
            parts.append({"n": k + 1, "date": d.isoformat(), "state": state})
        nxt = [x for x in parts if x["state"] in ("due", "upcoming")]
        status = "stopped" if a["id"] in stopped else ("finished" if not nxt else "active")
        plans.append({"id": a["id"], "ticker": t, "usd": r2(amt), "every": every, "start": start.isoformat(), "times": times, "done": int(done),
                      "skipped": int(skipped), "next": nxt[0]["date"] if nxt and status == "active" else None, "due": due if status == "active" else None,
                      "status": status, "note": txt(a.get("note"), 120) or None, "total_usd": r2(amt * times), "parts": parts[:24]})
    if tranche:
        plans.insert(0, tranche)
    return plans


# ---------------------------------------------------------------- item 19: the paper book
def close_on(rows, d):
    for x, v in rows:
        if x >= d:
            return x, v
    return None


def paper(book, cards, pos, snap, now):
    spy = E.read_cache("SPY")
    if not spy:
        return book or {}
    last = spy[-1][0]
    if not (book or {}).get("start"):
        book = {"start": {"date": last, "cash": r2(float(snap.get("cash") or 0)), "nav": r2(float(snap.get("nav") or 0)), "spy": spy[-1][1],
                          "qty": {p["t"]: r2(p["qty"], 6) for p in pos if p.get("qty")}}, "trades": [], "cards_done": []}
    start = book["start"]
    cache = {}

    def px(t):
        if t not in cache:
            cache[t] = E.read_cache(t)
        return cache[t]

    def state_at(upto):
        q, cash = dict(start["qty"]), float(start["cash"])
        for tr in book["trades"]:
            if upto is None or tr["date"] <= upto:
                q[tr["t"]] = q.get(tr["t"], 0.0) + (tr["qty"] if tr["side"] == "buy" else -tr["qty"])
                cash += -tr["usd"] if tr["side"] == "buy" else tr["usd"] * (1 - COST)
        return q, cash
    for c in cards:
        if c["id"] in book["cards_done"] or c["status"] == "withdrawn" or not c.get("orders"):
            continue
        d0 = max(c["created"][:10], start["date"])
        first = close_on(spy, d0)
        if not first or (first[0] == start["date"] and c["created"][:10] > start["date"]):
            continue
        q, cash = state_at(None)
        for o in sorted(c["orders"], key=lambda o: o["side"] != "sell"):
            if o["side"] not in ("buy", "sell"):
                continue
            hit = close_on(px(o["ticker"]), first[0])
            if not hit or hit[0] != first[0]:
                continue
            p = hit[1]
            amt = min(float(o["usd"]), q.get(o["ticker"], 0.0) * p) if o["side"] == "sell" else min(float(o["usd"]), cash)
            if amt < 1:
                continue
            n = amt / p if o["side"] == "sell" else amt * (1 - COST) / p
            book["trades"].append({"date": first[0], "card": c["id"], "t": o["ticker"], "side": o["side"], "usd": r2(amt), "price": r2(p, 4), "qty": r2(n, 6)})
            q[o["ticker"]] = q.get(o["ticker"], 0.0) + (n if o["side"] == "buy" else -n)
            cash += -amt if o["side"] == "buy" else amt * (1 - COST)
        book["cards_done"].append(c["id"])
    hist, lastpx, dmap = [], {}, {}

    def val(qty, d):
        tot = 0.0
        for t, n in qty.items():
            if t not in dmap:
                dmap[t] = dict(px(t))
                lastpx[t] = ([v for x, v in px(t) if x <= start["date"]] or [0.0])[-1]
            lastpx[t] = dmap[t].get(d, lastpx[t])
            tot += n * lastpx[t]
        return tot
    for d, s in spy:
        if d < start["date"]:
            continue
        q, cash = state_at(d)
        hist.append({"date": d, "paper": r2(cash + val(q, d)), "frozen": r2(float(start["cash"]) + val(start["qty"], d)), "spy": r2(float(start["nav"]) * s / float(start["spy"]))})
    base = hist[0] if hist else None
    book["history"] = hist[-400:]
    if base and hist:
        e = hist[-1]
        book["summary"] = {"since": start["date"], "to": e["date"], "days": len(hist) - 1, "paper": r2(e["paper"] / base["paper"] - 1, 4), "frozen": r2(e["frozen"] / base["frozen"] - 1, 4),
                           "spy": r2(e["spy"] / base["spy"] - 1, 4), "trades": len(book["trades"]), "cards_followed": len(book["cards_done"])}
    for tr in book["trades"]:
        rows = px(tr["t"])
        if rows:
            tr["now"], tr["move"] = r2(rows[-1][1], 4), r2(rows[-1][1] / tr["price"] - 1, 4)
    book["as_of"] = now
    book["rules"] = ("PAPER, not real money. The book starts as a copy of the real holdings. It follows every decision card at the first close after the card is "
                     "raised, whatever answer you give, paying %.2f%% per trade. 'Frozen' is the same starting holdings never traded; the S&P 500 fund line "
                     "is the starting value put into the fund. Funds are priced by their US-listed stand-ins." % (100 * COST))
    return book


# ---------------------------------------------------------------- item 18: the morning check
def morning(prev, cards, plans, snap, quant, holds_, smart, answers, now):
    today = day(now)
    said = {a["id"]: a for a in answers if a.get("kind") in ("morning", "decision")}
    qs = []
    for c in cards:
        if c["status"] == "open" and not c.get("greyed"):
            mark = "" if str(c["title"]).endswith(".") else "?"
            qs.append({"id": c["id"], "kind": "decision", "text": c["title"] + mark, "text_plain": (c.get("title_plain") or c["title"]) + mark,
                       "detail": (c.get("why") or [""])[0], "yes": "Approve", "no": "Decline"})
    for p in plans:
        if p.get("due") and p.get("kind") != "rebalance":
            qs.append({"id": p["due"]["id"], "kind": "morning", "text": "Timed plan: buy %s of %s (part %d of %d), due %s. Placed?" % (usd(p["usd"]), p["ticker"], p["due"]["n"], p["times"], p["due"]["date"]),
                       "text_plain": "Timed plan: buy %s (part %d of %d), due %s. Placed?" % (p["ticker"], p["due"]["n"], p["times"], p["due"]["date"]),
                       "detail": "Yes marks this part done; log the trade so the books match. No skips this part.", "yes": "Placed", "no": "Skip"})
    asof = str(snap.get("as_of") or "")[:10]
    if asof:
        qid = "books:" + asof
        qs.append({"id": qid, "kind": "morning", "text": "Any trade since the books were last updated (%s) that is not logged yet?" % asof,
                   "detail": "Yes opens the trade log. No confirms the books are complete.", "yes": "Yes, log it", "no": "No, complete"})
    for q in qs:
        a = said.get(q["id"])
        if a and a.get("answer") in ("yes", "no"):
            q["answer"], q["answered_at"] = a["answer"], a["at"]
    waiting = [q for q in qs if not q.get("answer")]
    lines = []
    st = quant.get("stress") or {}
    lines.append("Stress level %s." % str(st.get("level") or "unknown").upper())
    d1 = ((quant.get("portfolio") or {}).get("ret_at_todays_weights") or {}).get("1D")
    if d1 is not None:
        lines.append("Portfolio %s%s on the last trading day." % ("+" if d1 >= 0 else "-", pc(abs(d1), 1)))
    for t, h in (holds_ or {}).items():
        ne = h.get("next_earnings")
        if ne and 0 <= (day(ne) - today).days <= 14:
            lines.append("%s reports on %s." % (t, ne))
    n = len((smart or {}).get("alerts") or [])
    if n:
        lines.append("%d insider alert%s." % (n, "" if n == 1 else "s"))
    out = {"date": today.isoformat(), "questions": qs, "waiting": len(waiting), "summary": lines, "sent_date": (prev or {}).get("sent_date"), "sent_note": (prev or {}).get("sent_note")}
    hour = int(now[11:13])
    if out["sent_date"] != today.isoformat() and today.weekday() < 5 and hour >= 5 and not QUICK:
        head = ("%d question%s need%s your yes or no. " % (len(waiting), "" if len(waiting) == 1 else "s", "s" if len(waiting) == 1 else "")) if waiting else "Nothing needs a decision. "
        body = {"message": head + " ".join(lines)}
        note = queue_phone("Morning check", body["message"], "sunrise", now)
        if note.startswith("sent"):
            out["sent_date"] = today.isoformat()
        out["sent_note"] = note
        out["message"] = body["message"]
    return out


# ---------------------------------------------------------------- what the order itself costs: spread and liquidity
def liquidity(tickers, prev, now):
    # Bid and ask from Cboe's delayed quotes; daily volume from CNBC, or failing that from the same Cboe quote.
    # Each reading is kept, so "typical" is a median over days, and readings from outside trading hours never count as typical.
    liq = dict(prev or {})
    if E.OFFLINE or QUICK:
        return liq
    for t in list(dict.fromkeys(tickers))[:10]:
        x = dict(liq.get(t) or {})
        try:
            d = (E.http_json("https://cdn.cboe.com/api/global/delayed_quotes/quotes/" + t + ".json") or {}).get("data") or {}
            bid, ask = float(d.get("bid") or 0), float(d.get("ask") or 0)
            if bid > 0 and ask >= bid:
                hour = int(now[11:13]) * 60 + int(now[14:16])
                in_hours = bool(13 * 60 + 35 <= hour <= 19 * 60 + 55 and day(now).weekday() < 5)
                obs = x.get("obs") or []
                same = [o for o in obs if o[0][:10] == now[:10]]
                if not (same and same[-1][2] and not in_hours):   # one reading a day; a reading taken in trading hours is never replaced by a later one from outside them
                    obs = [o for o in obs if o[0][:10] != now[:10]] + [[now, r2(2 * (ask - bid) / (ask + bid), 5), in_hours]]
                x.update({"obs": obs[-12:], "bid": bid, "ask": ask})
            traded = str(d.get("last_trade_time") or "")[:10]
            if d.get("volume") and d.get("close") and traded:
                dv = dict(x.get("day_volume") or {})
                dv[traded] = r2(float(d["volume"]) * float(d["close"]), 0)
                x["day_volume"] = dict(sorted(dv.items())[-20:])
        except Exception:
            pass
        for attempt in (0, 1):
            try:
                a = (day(now) - datetime.timedelta(days=45)).strftime("%Y%m%d") + "000000"
                bars = (E.http_json("https://ts-api.cnbc.com/harmony/app/bars/" + t + "/1D/" + a + "/" + day(now).strftime("%Y%m%d") + "235959/adjusted/EST5EDT.json").get("barData") or {}).get("priceBars") or []
                dv = [float(b["close"]) * float(b["volume"]) for b in bars if b.get("close") and b.get("volume")][-20:]
                if len(dv) >= 5:
                    x.update({"adv_usd": r2(sum(dv) / len(dv), 0), "adv_days": len(dv), "adv_at": now[:10]})
                    break
            except Exception:
                pass
            time.sleep(1.2)
        if x.get("adv_at") != now[:10] and x.get("day_volume"):
            vals = list(x["day_volume"].values())
            x.update({"adv_usd": r2(sum(vals) / len(vals), 0), "adv_days": len(vals), "adv_at": now[:10]})
        if x:
            liq[t] = x
        time.sleep(0.4)
    return liq


def cost_lines(t, liq, limit, sizes):
    x = (liq or {}).get(t) or {}
    obs = x.get("obs") or []
    if not obs and not x.get("adv_usd"):
        return None
    live = sorted(o[1] for o in obs if o[2])
    late = sorted(o[1] for o in obs if not o[2])
    sp = live[len(live) // 2] if live else None           # only readings from trading hours are called typical
    adv = x.get("adv_usd")
    rows = [{"usd": s, "market_usd": r2(s * sp / 2) if sp is not None else None, "pct_of_volume": r2(s / adv, 6) if adv else None} for s in sizes]
    thin = bool((sp is not None and sp > 0.005) or (adv is not None and adv < 5e6) or (adv and max(sizes) / adv > 0.01))
    lim = (" ($%.2f)" % limit) if limit else ""
    if thin:
        order = "Thinly traded for this size. Use a limit order only, near the middle of bid and ask, and consider a smaller amount; a market order could fill far from the last price."
    elif sp is None:
        order = "Use a limit order at the card's limit price%s. No spread has been read in trading hours yet%s; a limit order is the safe choice either way, because it cannot fill above the price you set." % (
            lim, ", but a share that trades this much normally has a spread of a few hundredths of a percent" if (adv and adv >= 5e7) else "")
    elif sp > 0.001:
        order = "Use a limit order near the middle of bid and ask rather than a market order: a market order gives up about half the spread, a limit order does not, though it may take longer to fill."
    else:
        order = "Use a limit order at the card's limit price%s. The spread is narrow, so the limit costs you nothing and protects you from a bad fill at the open." % lim
    return {"spread": r2(sp, 5) if sp is not None else None, "spread_readings": len(live), "off_hours_spread": r2(late[len(late) // 2], 5) if late else None,
            "quote_at": obs[-1][0] if obs else None, "bid": x.get("bid"), "ask": x.get("ask"), "adv_usd": adv, "adv_days": x.get("adv_days"),
            "rows": rows, "thin": thin, "order": order, "limit": limit,
            "note": ("Spread: the gap between the price buyers offer and the price sellers ask, as a share of the price; a market order pays about half of it. " +
                     (("Median of %d reading%s taken in trading hours." % (len(live), "" if len(live) == 1 else "s")) if live else
                      "Quotes taken outside trading hours are much wider than usual and are not used; the first reading in trading hours comes with the next market day's midday run.") +
                     (" Daily trading: average of the last %d trading day%s." % (x.get("adv_days") or 0, "" if x.get("adv_days") == 1 else "s") if adv else " Daily trading volume did not load this run."))}

# ---------------------------------------------------------------- the decision desk: every source of ideas, one kind of card
import fees as FEES  # noqa: E402
SIZES = (100.0, 500.0, 1000.0)     # shown on every card until Ben names his own amount
FEE_PCT, FEE_MIN = 0.0, FEES.AFTER_FREE      # Ben's Revolut plan: about 1 to 2 cents a trade (his figure, 23 Oct 2026); past the plan's free trades Revolut charges 0.25%, at least one euro
PAY_SHARE = 0.10                   # where no measured average exists, an idea "pays" when fees take under a tenth of the planned gain
DESK_PASS = 5
DESK_SCORE_MAX = 12                 # the best twelve scorecard ideas become cards (three until 17 Nov 2026, six until 24 Nov: too few picks); the others are listed underneath
RULE_STOP = {"pullback": 0.08, "dip": 0.12}
EASE = ["trend", "drift", "value", "insiders", "holders", "momentum", "quality"]


def fee(x):
    return max(FEE_PCT * x, FEE_MIN) if x > 0 else 0.0


def size_rows(weights, gain, measured, sell_value):
    def one(s):
        legs = sum(fee(s * w) for w in weights)
        cost = 2 * legs + fee(min(s, sell_value or 0.0))
        g = s * gain
        pays = (g - cost > 0) if measured else (g > 0 and cost <= PAY_SHARE * g)
        return {"usd": s, "fees_usd": r2(cost), "fees_pct": r2(cost / s, 4), "gain_usd": r2(g), "net_usd": r2(g - cost), "pays": bool(pays)}
    smallest = None
    for s in range(50, 5001, 10):
        if one(float(s))["pays"]:
            smallest = s
            break
    return [one(s) for s in SIZES], smallest


def age_days(day, now):
    try:
        return (datetime.date.fromisoformat(str(now)[:10]) - datetime.date.fromisoformat(str(day)[:10])).days
    except Exception:
        return None


def stale(day, now):
    # a price counts as stale when it is more than four calendar days old (a long weekend is three)
    n = age_days(day, now)
    return n is not None and n > 4


# ---------------------------------------------------------------- the price cross-check
# Every card's price series (CNBC) is compared with a second, independent source (Cboe's delayed daily closes). A card is
# held back when the series is a finished day behind the second source, or when the two closes for the same day differ by
# more than PRICE_TOL. The tolerance is 2% and not smaller because the first source adjusts yesterday's close on the day a
# dividend is paid out and the second may not; a wrong or unadjusted price is off by far more than that.
PRICE_TOL = 0.02


def _ts(s):
    return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def price_cut(now):
    # the first day whose daily bar is not final yet: today's until half an hour after the US close, tomorrow's after that
    t = _ts(now) - datetime.timedelta(hours=4)
    late = t.hour * 60 + t.minute >= 16 * 60 + 30
    return (t.date() + datetime.timedelta(days=1 if late else 0)).isoformat()


def compare_series(first, second, cut):
    # first, second: [(day, close)], oldest first. Bars dated cut or later are unfinished and are left out.
    a = [(d, v) for d, v in first if d < cut]
    b = [(d, v) for d, v in second if d < cut]
    if not a:
        return {"ok": False, "why": "the first source has no price for it"}
    if not b:
        return {"ok": None, "why": "one source only: the second source has no prices for it", "first_day": a[-1][0]}
    out = {"first_day": a[-1][0], "second_day": b[-1][0]}
    if a[-1][0] < b[-1][0]:
        out.update(ok=False, why="its price series stops at %s while the second source already has %s" % (a[-1][0], b[-1][0]))
        return out
    bd, ad = dict(b), dict(a)
    common = [d for d, v in a if d in bd]
    if not common or not bd[common[-1]]:
        out.update(ok=None, why="one source only: the two sources share no day to compare")
        return out
    d = common[-1]
    diff = abs(ad[d] / bd[d] - 1)
    out.update(day=d, first=round(float(ad[d]), 4), second=round(float(bd[d]), 4), diff=round(float(diff), 4))
    if diff > PRICE_TOL:
        out.update(ok=False, why="the two sources disagree by %.1f%% on the close of %s" % (100 * diff, d))
    else:
        out.update(ok=True, why="both sources agree within %.0f%% on the close of %s" % (100 * PRICE_TOL, d))
    return out


def price_checks(tickers, prev, now):
    # one reading per share every three hours; a quick run (after an answer in the app) reuses what is there
    old, by, cut = (prev or {}).get("by") or {}, {}, price_cut(now)
    for t in sorted(set(tickers)):
        o = old.get(t)
        if o and o.get("at") and (QUICK or E.OFFLINE or (_ts(now) - _ts(o["at"])).total_seconds() < 3 * 3600):
            by[t] = o
            continue
        if E.OFFLINE:
            continue
        try:
            second = E.fetch_cboe(t)
        except Exception:
            second = []
        r = compare_series(E.read_cache(t), second, cut)
        r["at"] = now
        by[t] = r
        time.sleep(0.2)
    return by


# ---------------------------------------------------------------- the whole portfolio first
def bad_year(weights, rets, mus, runs=4000):
    # The one-in-ten bad year of a mix: 4,000 simulated years drawn from the mix's own daily changes in unbroken 21-day
    # stretches, each share shifted to its assumed yearly return; cash earns nothing. The same random draws are used for
    # every mix, so two mixes differ only because their weights differ.
    ts = [t for t, w in weights.items() if w > 0 and t in rets]
    if not ts or len(rets[ts[0]]) < 150:
        return None
    n = len(rets[ts[0]])
    rp = np.zeros(n)
    for t in ts:
        rp += weights[t] * (rets[t] - np.mean(rets[t]) + mus.get(t, 0.08) / 252.0)
    starts = np.random.default_rng(20261012).integers(0, n - 21 + 1, size=(runs, 12))
    idx = (starts[:, :, None] + np.arange(21)[None, None, :]).reshape(runs, 252)
    return float(np.percentile(np.exp(np.sum(np.log1p(np.maximum(rp[idx], -0.95)), axis=1)) - 1, 10))


def portfolio_first(snap, quant, wanted, nav, cash, lim, keeps, fct):
    # For every idea: what the portfolio looks like before and after it (largest holding, bad year), and the same money
    # in the index fund instead. Ideas are then ranked by how much they shrink the bad year. A holding you decided to
    # keep is shown with its effect on the figures; the decision itself is not reopened.
    held = {}
    for p in snap.get("positions") or []:
        w = float(p.get("pct_nav") or 0)
        if p.get("ticker") and w > 0:
            held[p["ticker"]] = w / (100.0 if w > 1.5 else 1.0)
    if not held or nav <= 0:
        return None
    assets, rf = quant.get("assets") or {}, float((quant.get("opt") or {}).get("rf") or 0.04)
    ideas = [x for x in wanted if x.get("kind") == "idea" and x.get("ticker") and x["ticker"] != "portfolio"]
    series = dict((t, dict(E.read_cache(t))) for t in set(list(held) + ["SPY"] + [x["ticker"] for x in ideas]))
    mus = dict((t, float((assets.get(t) or {}).get("mu_est") or 0.08)) for t in series)
    mus["SPY"] = rf + 0.05

    def rets_for(ts):
        days = sorted(set.intersection(*[set(series[t]) for t in ts]))
        if len(days) < 152:
            return None
        return dict((t, np.array([series[t][d] for d in days[1:]]) / np.array([series[t][d] for d in days[:-1]]) - 1) for t in ts)
    base = [t for t in held if series.get(t)] + ["SPY"]
    if not series.get("SPY") or len(base) < 2:
        return None
    r0 = rets_for(base)
    if r0 is None:
        return None
    # board cycle 10 (I64): the largest holding named on TODAY and in the meetings leaves out a conviction holding (its weight
    # is shown once, on PORTFOLIO: Ben, 15 Nov 2026); the bad year still counts every holding
    others = [t for t in held if t not in (keeps or {})] or list(held)
    top = max(others, key=lambda t: held[t])
    out = {"largest": {"t": top, "share": r2(held[top], 4)}, "largest_leaves_out": sorted(t for t in held if t in (keeps or {})), "bad_year": r2(bad_year(held, r0, mus), 4), "days": int(len(r0["SPY"])),
           "covers": r2(sum(w for t, w in held.items() if t in r0), 4), "keeps": {},
           "method": "The bad year is the one-in-ten worst outcome of 4,000 simulated years, drawn from the holdings' own daily price changes over all the days they share in unbroken 21-day stretches, with each share shifted to its assumed yearly return and cash earning nothing. Before and after use the same random draws, so the difference comes only from the weights. An estimate."}
    cap = float(lim.get("stock_cap") or 0)
    for t in keeps or {}:
        if t in held and cap and held[t] > cap and t in r0:
            alt = dict(held)
            alt["SPY"], alt[t] = alt.get("SPY", 0.0) + held[t] - cap, cap
            out["keeps"][t] = {"share": r2(held[t], 4), "cap": r2(cap, 4), "bad_as_held": out["bad_year"], "bad_at_cap": r2(bad_year(alt, r0, mus), 4)}
    out["sells"] = {}
    for t in held:
        if t in r0 and t not in (keeps or {}):
            alt = dict(held)
            alt.pop(t)
            out["sells"][t] = r2(bad_year(alt, r0, mus), 4)       # the bad year if this holding were sold and the money kept as cash
    for x in ideas:
        t = x["ticker"]
        if not series.get(t):
            continue
        rr = rets_for(list(dict.fromkeys(base + [t])))
        if rr is None:
            continue
        s = float(x.get("profile_size") or 0) or float(SIZES[0])
        new_money = max(0.0, s - cash)
        tot = nav + new_money
        w_i = dict((k, v * nav / tot) for k, v in held.items())
        w_s = dict(w_i)
        w_i[t], w_s["SPY"] = w_i.get(t, 0.0) + s / tot, w_s.get("SPY", 0.0) + s / tot
        b0, b1, b2 = bad_year(held, rr, mus), bad_year(w_i, rr, mus), bad_year(w_s, rr, mus)
        if b0 is None or b1 is None or b2 is None:
            continue
        big = max([k for k in w_i if k not in (keeps or {})] or list(w_i), key=lambda k: w_i[k])
        f = (((fct or {}).get(t) or {}).get("h") or {}).get("1y") or {}
        x["portfolio"] = {"size": r2(s), "new_money": r2(new_money), "largest_before": {"t": top, "share": r2(held[top], 4)}, "largest_after": {"t": big, "share": r2(w_i[big], 4)},
                          "bad_before": r2(b0, 4), "bad_after": r2(b1, 4), "bad_if_index": r2(b2, 4), "change": r2(b1 - b0, 4), "index_change": r2(b2 - b0, 4),
                          "beat_index_1y": ((f.get("f") or {}).get("beat") or {}).get("p")}
        x["rank"] = round(1000 * (b1 - b0), 2)      # the idea that shrinks the bad year most comes first
    return out


def vol20(t):
    px = np.array([v for d, v in E.read_cache(t)][-21:], dtype=float)
    return float(np.std(px[1:] / px[:-1] - 1, ddof=1) * math.sqrt(252)) if len(px) == 21 else None


def funding_for(t, pos, keeps, edge_by):
    weak = [p for p in pos if p["t"] != t and p["t"] not in keeps and (edge_by.get(p["t"]) or {}).get("score") is not None and edge_by[p["t"]]["score"] <= 2]
    weak.sort(key=lambda p: (edge_by[p["t"]]["score"], -p["mv"]))
    if not weak:
        return {"kind": "new_money", "why": "No holding is weak enough to sell for it, and a position you chose to keep or back is never used."}
    p, s = weak[0], edge_by[weak[0]["t"]]
    return {"kind": "paired_sale", "sell": p["t"], "sell_value": r2(p["mv"]), "sell_weight": r2(p["w"], 4),
            "why": "%s passes %d of %d checks and is not a position you chose to keep or back." % (p["t"], s["score"], s["of"])}


def track(log, key, source, ticker, now, spy_rows):
    rows = E.read_cache(ticker) if ticker else []
    if key not in log:
        log[key] = {"source": source, "ticker": ticker, "first": now[:10], "entry": rows[-1][1] if rows else None, "spy": spy_rows[-1][1] if spy_rows else None}
    x = log[key]
    x["last_seen"] = now[:10]
    if rows and x.get("entry") and spy_rows and x.get("spy"):
        x["pct"], x["spy_pct"] = r2(rows[-1][1] / x["entry"] - 1, 4), r2(spy_rows[-1][1] / x["spy"] - 1, 4)
    return x


def source_record(log, source):
    xs = [x for x in log.values() if x.get("source") == source and x.get("pct") is not None]
    if not xs:
        return None
    return {"ideas": len(xs), "since": min(x["first"] for x in xs), "avg": r2(sum(x["pct"] for x in xs) / len(xs), 4), "avg_spy": r2(sum(x["spy_pct"] for x in xs) / len(xs), 4)}


def grey(idea, extra=None):
    rows = idea["sizes"]
    if extra:
        idea["greyed"], idea["grey_reason"] = True, extra
    elif not any(r["pays"] for r in rows):
        idea["greyed"] = True
        idea["grey_reason"] = ("Fees eat the gain at 100, 500 and 1,000 dollars." + (" It starts to pay from about {:,} dollars.".format(idea["min_size"]) if idea.get("min_size") else
                                                                                   " It does not pay at any size up to 5,000 dollars."))
    else:
        idea["greyed"], idea["grey_reason"] = False, None
    return idea


def desk_ideas(strat, lab_out, pos, keeps, lim, nav, log, answers, now, old=None):
    ideas, spy_rows = [], E.read_cache("SPY")
    edge = ((strat or {}).get("edge") or {}).get("rows") or []
    edge_by = {r["t"]: r for r in edge}
    held = {p["t"]: p for p in pos}
    # 1. the seven-check scorecard (watchlist and wide screen): only the best few become cards, the rest are listed
    qual = [r for r in edge if r.get("qualifies") and E.read_cache(r["t"]) and not (r["t"] in held and held[r["t"]]["w"] >= lim["stock_cap"])]
    qual.sort(key=lambda r: (-r["score"], -(r["mos"] if r.get("mos") is not None else -9.0), r["t"]))
    # a card that is already on the desk stays while its share still qualifies: a better-ranked newcomer waits for a free place instead of pushing it off
    on_desk = set(str(c.get("key"))[6:] for c in (old or []) if c.get("status") == "open" and str(c.get("key") or "").startswith("SCORE:"))
    stay = [r for r in qual if r["t"] in on_desk][:DESK_SCORE_MAX]
    chosen = stay + [r for r in qual if r["t"] not in on_desk][:max(0, DESK_SCORE_MAX - len(stay))]
    picked = set(r["t"] for r in chosen)
    also = [{"t": r["t"], "name": r.get("name") or r["t"], "score": r["score"], "of": r["of"], "source": r.get("source") or "watchlist"} for r in qual if r["t"] not in picked]
    for r in chosen:
        t, rows = r["t"], E.read_cache(r["t"])
        px = rows[-1][1]
        sp = max(0.05, 2 * (vol20(t) or 0.3) / math.sqrt(252) * math.sqrt(10))
        entry = px * 1.005
        f = funding_for(t, pos, keeps, edge_by)
        srows, smallest = size_rows([1.0], 2 * sp, False, f.get("sell_value"))
        track(log, "SCORE:" + t, "scorecard", t, now, spy_rows)
        ok = [c["name"] for c in r["checks"] if c["pass"]]
        no = ["%s (%s)" % (c["name"], c["detail"]) for c in r["checks"] if c["pass"] is not True]
        ideas.append(grey({"key": "SCORE:" + t, "kind": "idea", "source": "Scorecard" + (", wide screen" if r.get("source") == "wide screen" else ""), "source_id": "scorecard",
                           "ticker": t, "name": r.get("name") or t, "title": "%s passes %d of %d readable checks (paper idea)" % (t, r["score"], r.get("known") or r["of"]),
                           "legs": [{"ticker": t, "name": r.get("name") or t, "weight": 1.0, "ref_price": r2(px), "limit": r2(entry), "eu": None}],
                           "entry": r2(entry), "stop": r2(entry * (1 - sp)), "take_profit": r2(entry * (1 + 2 * sp)), "stop_pct": r2(sp, 4), "target_pct": r2(2 * sp, 4),
                           "exit_rule": "Sell at the take-profit or at the stop, whichever comes first. Place the stop with the order.",
                           "gain_basis": "the gain if the take-profit is reached (%s); if the stop is hit the loss is %s" % (pc(2 * sp), pc(sp)), "measured": False,
                           "sizes": srows, "min_size": smallest, "funding": f, "valid_days": 14, "rank": 50 + 5 * r["score"], "price_at": rows[-1][0], "stale": stale(rows[-1][0], now), "checks": r["checks"],
                           "profile_size": r2(min(lim["risk_per_trade"] * nav / sp, lim["stock_cap"] * nav)),
                           "why": ["Passes: " + "; ".join(ok) + "."], "against": ["Not passed: " + "; ".join(no) + "."] if no else [],
                           "method": "Raised when a share passes the bar on the checks we can read (five of seven, four of five) and trades above its 200-day average. Stop = twice the 20-day volatility over "
                                     "ten days (at least 5%); take-profit = twice the stop distance. This source has no back-test; it is tracked on paper."}))
    # 2. short-term rules: only the entries made at the latest close
    tac = (lab_out or {}).get("tactical") or {}
    # the newest trading day in any price file: one source sometimes serves a series a day old, and an entry on that stale day is not today's signal
    market_day = max([spy_rows[-1][0] if spy_rows else ""] + [x[-1][0] for x in (E.read_cache(r["t"]) for r in edge) if x])
    for rule in tac.get("rules") or []:
        for o in [z for z in rule.get("open") or [] if z.get("days") == 0]:
            if str(o.get("since")) < market_day:
                continue   # this share's price file is a day behind the market, so its "latest close" entry is yesterday's signal, not today's
            t, px, st = o["t"], float(o["entry"]), RULE_STOP.get(rule["id"])
            lvl, trail = None, []
            if rule["id"] == "breakout":
                # the rule's own exit is a close under the lowest close of the previous 20 days: show today's level of that line as the stop
                prev = [v for d, v in E.read_cache(t)][-21:-1]
                if len(prev) == 20 and min(prev) < px:
                    lvl, st = min(prev), r2(1 - min(prev) / px, 4)
                    trail = ["The stop shown is today's level of the rule's exit line (the lowest close of the last 20 days); it moves up as that low rises, so check it again each day."]
            gain = float(rule.get("avg_gross") or 0.0)
            f = funding_for(t, pos, keeps, edge_by)
            srows, smallest = size_rows([1.0], gain, True, f.get("sell_value"))
            key = "RULE:%s:%s:%s" % (rule["id"], t, o["since"])
            track(log, key, "rule:" + rule["id"], t, now, spy_rows)
            ideas.append(grey({"key": key, "kind": "idea", "source": "Short-term rule: " + rule["name"], "source_id": "rule:" + rule["id"], "ticker": t, "name": t,
                               "title": "%s: buy %s at the close price" % (rule["name"], t),
                               "legs": [{"ticker": t, "name": t, "weight": 1.0, "ref_price": r2(px), "limit": r2(px * 1.002), "eu": None}],
                               "entry": r2(px), "stop": r2(lvl) if lvl else (r2(px * (1 - st)) if st else None), "take_profit": r2(px * (1 + float(rule.get("avg_win") or 0))) if rule.get("avg_win") else None,
                               "stop_pct": st, "target_pct": rule.get("avg_win"), "exit_rule": rule.get("rule"),
                               "gain_basis": "the average result of this rule per trade in the back-test (%s before costs)" % pc(gain, 2), "measured": True,
                               "sizes": srows, "min_size": smallest, "funding": f, "valid_days": 1, "rank": 30 + (10 if rule.get("passes") else 0), "price_at": o["since"], "stale": stale(o["since"], now),
                               "checks": [{"id": "entry", "name": "The rule's entry condition was met at the last close", "pass": True, "reading": str(rule.get("rule")), "line": "the entry half of the rule",
                                           "margin": None, "as_of": "prices to %s" % o["since"]},
                                          {"id": "rule:" + rule["id"], "name": "The rule passes its own back-test after costs", "pass": bool(rule.get("passes")),
                                           "reading": "%s trades, %s winners, %s a trade before costs" % (rule.get("trades"), pc(rule.get("win_rate") or 0), pc(gain, 2)),
                                           "line": "a gain after costs in both halves of its history", "margin": None, "as_of": None},
                                          {"id": "fees", "name": "Fees leave a gain at a small amount", "pass": bool(smallest), "reading": ("it pays from about $%d" % smallest) if smallest else "it does not pay at any amount up to $5,000",
                                           "line": "the rule's average result per trade is larger than the fees", "margin": None, "as_of": None}],
                               "why": ["The rule's entry condition was met at the last close: " + str(rule.get("rule"))],
                               "against": ["The take-profit shown is the rule's average winning trade, not a fixed target; the rule itself decides the exit.",
                                           "Daily closing prices only: your fill will differ."] + trail,
                               "method": "Signal from daily closes. Size is your choice; the fee test uses the rule's measured average result per trade."},
                              None if rule.get("passes") else "This rule fails its own test after costs, so the signal is shown for information only."))
    # 3. the house strategy's core, while none of it is held
    core = (strat or {}).get("core") or {}
    assets = [a for a in core.get("assets") or [] if (a.get("weight") or 0) > 0.005]
    tot = sum(a["weight"] for a in assets)
    chosen = [v for v in ((strat or {}).get("backtest") or {}).get("variants") or [] if v.get("chosen")]
    if assets and tot > 0 and chosen and sum(held[a["t"]]["w"] for a in assets if a["t"] in held) < 0.05:
        f = funding_for(None, pos, keeps, edge_by)
        w = [a["weight"] / tot for a in assets]
        srows, smallest = size_rows(w, float(chosen[0]["cagr"]), False, f.get("sell_value"))
        ideas.append(grey({"key": "CORE", "kind": "idea", "source": "House strategy", "source_id": "core", "ticker": None, "name": "House core",
                           "title": "Start the house core: %d funds in equal-risk proportions" % len(assets),
                           "legs": [{"ticker": a["t"], "name": a["name"], "weight": r2(x, 4), "ref_price": a.get("price"), "limit": r2(float(a["price"]) * 1.005) if a.get("price") else None,
                                     "eu": a.get("eu")} for a, x in zip(assets, w)],
                           "entry": None, "stop": None, "take_profit": None, "stop_pct": None, "target_pct": None,
                           "exit_rule": "No stop and no target: hold, and reset the proportions once a month (each reset costs fees again).",
                           "gain_basis": "the back-test's average yearly return of this mix (%s a year, 2005 to 2026)" % pc(chosen[0]["cagr"], 1), "measured": False,
                           "sizes": srows, "min_size": smallest, "funding": f, "valid_days": 30, "rank": 40,
                           "why": ["In the back-test this mix made %s a year with a worst fall of %s, against %s for the S&P 500 fund." % (
                               pc(chosen[0]["cagr"], 1), pc(abs(chosen[0]["mdd"])), pc(abs([v for v in strat["backtest"]["variants"] if v["id"] == "spy"][0]["mdd"]))),
                               "None of it is held today."],
                           "against": ["It made less than the S&P 500 fund over the test; what it buys is a smaller worst fall.",
                                       "Fund tickers are US-listed stand-ins; in the EU buy the listed equivalent your broker offers.",
                                       "Small amounts split over several funds pay the minimum fee several times."],
                           "method": "The house strategy's core mix for your risk profile, in today's proportions."}))
    # 4. a test card, when the app asks for one
    for a in answers:
        asked = age_days(str(a.get("at") or "")[:10], now)
        # a test request counts for three days; without this an old request would raise a new test card every time the last one ran out
        if a.get("kind") == "test_card" and asked is not None and asked <= 3:
            ideas.append({"key": "TEST:" + a["id"], "kind": "test", "source": "Test", "source_id": "test", "ticker": None, "name": "Test",
                          "title": "Test card: answer yes or no. Nothing is bought or sold.", "legs": [], "sizes": [], "greyed": False, "valid_days": 3, "rank": 99,
                          "why": ["This card only checks that a card reaches your phone and that your answer comes back to the desk."], "against": [],
                          "method": "Raised on request as a delivery test."})
    for x in ideas:
        x.setdefault("title_plain", x["title"])
    ideas.sort(key=lambda x: (bool(x.get("greyed")), -x.get("rank", 0)))
    return ideas, edge_by, also


def near_misses(edge, scr, tech):
    seen, pool = set(), []
    for r in list(edge) + list((scr or {}).get("rows") or []):
        if r.get("t") in seen or r.get("qualifies"):
            continue
        seen.add(r["t"])
        miss = sorted([c for c in r.get("checks") or [] if c.get("pass") is not True], key=lambda c: EASE.index(c["id"]) if c["id"] in EASE else 9)
        need = max(1, int(r.get("pass_mark") or DESK_PASS) - r["score"])
        trend = [c for c in miss if c["id"] == "trend"]
        pick = (trend + [c for c in miss if c["id"] != "trend"])[:max(need, 1 if trend else 0)] if trend else miss[:need]
        if len(pick) < need:
            continue
        gap = None
        tk = (tech or {}).get(r["t"]) or {}
        if tk.get("fair_value") and tk.get("price"):
            gap = r2(float(tk["price"]) / float(tk["fair_value"]) - 1, 4)
        pool.append({"t": r["t"], "name": r.get("name") or r["t"], "score": r["score"], "of": r["of"], "known": r.get("known"), "need": need, "source": r.get("source") or ("wide screen" if "region" in r else "watchlist"),
                     "missing": [{"check": c["name"], "now": c["detail"], "needs": c.get("needs")} for c in pick],
                     "pipeline_gap": gap, "price": r.get("price"), "held": bool(r.get("held")), "order": 0 if r.get("held") else (2 if "region" in r else 1)})
    pool.sort(key=lambda x: (x["need"], x["order"], -x["score"], x["t"]))
    return pool[:3]


def gate_of(h):
    h = str(h or "")
    if re.search(r"not re-flagged|established|continuation|already[ -]flagged|unchanged, not", h):
        return "standing"
    if re.search(r"disregard|stale|mismatch|unconfirmed|not adopted", h):
        return "stale"
    if re.search(r"no mispricing|near-parity|below threshold|under threshold|within", h):
        return "nogap"
    if re.search(r"[Nn]o fresh|no material|flat|no new", h):
        return "nofresh"
    return "other"


def funnel(prev_days, latest, history, seed, strat, lab_out, scr, cards, now):
    days = dict(prev_days or {})
    for row in seed or []:
        d = row.get("day")
        if d and d not in days:
            days[d] = {k: int(row.get(k) or 0) for k in ("runs", "reviewed", "standing", "stale", "nogap", "nofresh", "other")}
    fresh = {}
    for s in (latest or {}).get("scrap") or []:
        d = str(s.get("first_seen") or "")[:10]
        if len(d) != 10:
            continue
        x = fresh.setdefault(d, {"runs": set(), "reviewed": 0, "standing": 0, "stale": 0, "nogap": 0, "nofresh": 0, "other": 0})
        x["runs"].add(s.get("first_seen"))
        x["reviewed"] += 1
        x[gate_of(s.get("headline"))] += 1
    for d, x in fresh.items():
        x["runs"] = len(x["runs"])
        old = days.get(d) or {}
        if x["reviewed"] >= int(old.get("reviewed") or 0):
            days[d] = x
    picks = {}
    for e in list((history or {}).get("entries") or []) + [{"as_of": (latest or {}).get("as_of"), "picks": (latest or {}).get("picks") or []}]:
        d = str(e.get("as_of") or "")[:10]
        for p in e.get("picks") or []:
            k = "picks" if p.get("lean") in ("bullish", "bearish") else "neutral"
            key = (d, p.get("ticker"), p.get("lean"), str(e.get("as_of")))
            picks.setdefault(d, {"picks": set(), "neutral": set()})[k].add(key)
    keep = sorted(days)[-15:]
    days = {d: days[d] for d in keep}
    win = sorted(days)[-10:]
    tot = {k: sum(int(days[d].get(k) or 0) for d in win) for k in ("runs", "reviewed", "standing", "stale", "nogap", "nofresh", "other")}
    tot["picks"] = sum(len((picks.get(d) or {}).get("picks") or ()) for d in win)
    tot["neutral_checkins"] = sum(len((picks.get(d) or {}).get("neutral") or ()) for d in win)
    last_pick = max([d for d, v in picks.items() if v["picks"]] or [None], key=lambda z: z or "")
    edge = ((strat or {}).get("edge") or {}).get("rows") or []
    tac = (lab_out or {}).get("tactical") or {}
    openc = [c for c in cards if c["status"] == "open"]
    return days, {"window": {"from": win[0] if win else None, "to": win[-1] if win else None, "trading_days": len(win)},
                  "pipeline": dict(tot, last_pick=last_pick, per_day=[dict(days[d], day=d, picks=len((picks.get(d) or {}).get("picks") or ())) for d in win],
                                   note="The hourly pipeline flags a share only when its gap is newly crossed or fresh news arrives; an established gap is reviewed and dropped every hour."),
                  "scorecard": {"watchlist": len([r for r in edge if r.get("source") != "wide screen"]), "wide_screen": (scr or {}).get("funnel"),
                                "from_wide_screen": len([r for r in edge if r.get("source") == "wide screen"]), "qualify": len([r for r in edge if r.get("qualifies")]),
                                "cards": len([c for c in openc if c.get("source_id") == "scorecard"]), "screen_as_of": (scr or {}).get("as_of")},
                  "short_term": {"rules": [{"id": r["id"], "name": r["name"], "passes": r.get("passes"), "signals_10d": r.get("signals_10d"), "new_today": r.get("new_today")} for r in tac.get("rules") or []],
                                 "cards": len([c for c in openc if str(c.get("source_id") or "").startswith("rule:")])},
                  "house": {"cards": len([c for c in openc if c.get("source_id") == "core"])},
                  "cards_open": len([c for c in openc if not c.get("greyed")]), "cards_greyed": len([c for c in openc if c.get("greyed")])}


def bar_check(paper_picks):
    rows = []
    for p in (paper_picks or {}).get("positions") or []:
        t, d0, n = p.get("ticker"), str(p.get("flagged_at") or "")[:10], float(p.get("notional_usd") or 0)
        before = [v for d, v in E.read_cache(t) if d <= d0]
        if n <= 0 or p.get("pl_usd") is None:
            continue
        up = bool(len(before) >= 200 and before[-1] > float(np.mean(before[-200:])))
        rows.append({"t": t, "date": d0, "lean": p.get("lean"), "trend_up": up, "pct": float(p["pl_usd"]) / n, "spy_pct": float(p.get("spy_pl_usd") or 0) / n})

    def agg(xs):
        if not xs:
            return {"n": 0, "avg": None, "avg_spy": None, "names": []}
        return {"n": len(xs), "avg": r2(sum(x["pct"] for x in xs) / len(xs), 4), "avg_spy": r2(sum(x["spy_pct"] for x in xs) / len(xs), 4),
                "names": ["%s %s" % (x["t"], x["date"][5:]) for x in xs]}
    new = [x for x in rows if x["lean"] == "bullish" and x["trend_up"]]
    return {"since": min([x["date"] for x in rows] or [None], key=lambda z: z or ""), "old_bar": agg(rows), "with_trend_gate": agg(new),
            "dropped_by_gate": agg([x for x in rows if x not in new]),
            "note": "Old bar: every bullish or bearish pick the hourly pipeline made, in its practice book. New bar, as far as it can be rebuilt: only bullish picks whose price "
                    "was above its 200-day average on the day. The other five checks cannot be rebuilt for past dates, because insider, holder and valuation data were not saved "
                    "before 5 October. Equal weight per pick; a few weeks of data, so this is an indication, not proof."}


def queue_phone(title, message, tag, now, click="#today"):
    """Phone messages leave through the private records: a file in outbox/queue/ is sent by the
    "Send phone messages" job there, which holds the channel name. No amounts, no holdings."""
    if E.OFFLINE:
        return "not sent: no phone channel in this run"
    try:
        d = os.path.join(E.ROOT, "outbox", "queue")
        os.makedirs(d, exist_ok=True)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30] or "note"
        with open(os.path.join(d, "%s-%s.json" % (stamp, slug)), "w", encoding="utf-8") as f:
            json.dump({"title": title, "message": message[:900], "click": APP + click, "tags": [tag]}, f, indent=1)
            f.write("\n")
        return "sent " + now
    except Exception as e:
        return "not delivered: " + str(e)[:80]


def push(title, message, tag, now):
    return queue_phone(title, message, tag, now)


def sgn(x, n=1):
    return ("+" if float(x) >= 0 else "-") + pc(abs(float(x)), n)


def idea_records(ideas, log, strat, lab_out):
    out = {}
    sr = source_record(log, "scorecard")
    out["scorecard"] = {"paper": sr, "text": (("On paper since %s: %d idea%s, %s on average against %s for the S&P 500 fund over the same days. " % (
        sr["since"], sr["ideas"], "" if sr["ideas"] == 1 else "s", sgn(sr["avg"]), sgn(sr["avg_spy"]))) if sr else "On paper: the record starts today. ")
        + "No back-test exists for this source."}
    tr = (strat or {}).get("track") or {}
    ch = [v for v in ((strat or {}).get("backtest") or {}).get("variants") or [] if v.get("chosen")]
    if ch:
        out["core"] = {"paper": tr, "text": "Back-test 2005 to 2026: %s a year, worst fall %s. On paper since %s: %s against %s for the S&P 500 fund." % (
            pc(ch[0]["cagr"], 1), pc(abs(ch[0]["mdd"])), tr.get("since"), sgn(tr.get("core") or 0), sgn(tr.get("spy") or 0))}
    tac = (lab_out or {}).get("tactical") or {}
    for rule in tac.get("rules") or []:
        if rule.get("avg_gross") is None:
            continue
        pp = rule.get("paper") or {}
        out["rule:" + rule["id"]] = {"paper": pp, "text": "Back-test over %s years: %d trades, %s winners, %s a trade before costs. On paper since %s: %d closed, %s in total after costs." % (
            tac.get("years"), rule.get("trades") or 0, pc(rule.get("win_rate") or 0), sgn(rule.get("avg_gross") or 0, 2), pp.get("since"), pp.get("closed") or 0, sgn(pp.get("sum_net") or 0))}
    for x in ideas:
        x["record"] = (out.get(x.get("source_id")) or {}).get("text")
    return out


def main():
    now = E.now_iso()
    failed = []
    if not QUICK:
        try:
            import lab
            lab.main()
        except Exception as e:
            print("lab failed")
            traceback.print_exc()
            failed.append({"part": "testing lab", "error": str(e)[:160]})
        try:
            import strategy
            strategy.main()
        except Exception as e:
            print("strategy failed")
            traceback.print_exc()
            failed.append({"part": "house strategy", "error": str(e)[:160]})
    quant, snap = E.rj("state/quant.json", None), E.rj("treasury/snapshot.json", {}) or {}
    if not quant or not snap.get("nav"):
        print("decide: no engine numbers or no snapshot")
        return
    uni, ledger = E.rj("ops/engine/universe.json", {}) or {}, E.rj("treasury/ledger.json", {}) or {}
    global FEE_MIN
    FEE_MIN = FEES.fee_now(FEES.trades_in_month(ledger.get("entries"), datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")))   # 10 free trades a month, then 2 cents
    ix, digest = E.rj("research/cards/index.json", {}) or {}, E.rj("digests/latest.json", {}) or {}
    council, lab_out = E.rj("state/council.json", {}) or {}, E.rj("state/lab.json", {}) or {}
    prev, smart = E.rj("state/decisions.json", {}) or {}, E.rj("state/smart_money.json", {}) or {}
    prof, lim = quant.get("profile") or {}, (quant.get("profile") or {}).get("limits") or E.LEVELS[3]
    nav, cash = float(snap["nav"]), float(snap.get("cash") or 0)
    pos = positions(snap, quant)
    answers = read_answers()

    keeps = keep_plans(answers, pos, now)
    spy_now = E.read_cache("SPY")
    trust_log = TR.records(answers, prev.get("trust_log"), now, dict((p["t"], p["px"]) for p in pos), spy_now[-1][1] if spy_now else None, set(keeps),
                           set(p.get("ticker") for p in snap.get("positions") or [] if p.get("ticker") and p.get("qty") != 0))
    trusted = TR.active({"trust_log": trust_log, "keeps": keeps}, now)      # ideas Ben backs: never sold to pay for another idea
    plan = rebalance(pos, quant, lim, nav, uni, ix, set(keeps))
    old = settle(prev.get("cards") or [], answers, ledger, now)
    done = [c for c in old if c.get("kind") == "rebalance" and c["status"] in ("approved", "done")]
    part = min(TRANCHES, len(done) + 1)
    wanted, tranche = [], None
    due = day(now)
    if done:
        due = day(done[-1].get("answered_at") or done[-1]["created"]) + datetime.timedelta(days=TRANCHE_DAYS)
    if plan["needed"]:
        frac = 1.0 / (TRANCHES - part + 1)
        orders = tranche_orders(plan, pos, nav, frac, quant, uni)
        after = {t: plan["cur"].get(t, 0.0) + (plan["tgt"][t] - plan["cur"].get(t, 0.0)) * frac for t in plan["tgt"]}
        v1 = port_vol(after, quant)
        top = max(pos, key=lambda p: p["w"]) if pos else None
        if orders and due <= day(now):
            sells, buys = [o for o in orders if o["side"] == "sell"], [o for o in orders if o["side"] == "buy"]
            why = []
            if top and top["w"] > lim["stock_cap"]:
                why.append("%s is %s of the portfolio; the %s profile allows %s in one company." % (top["t"], pc(top["w"], 1), prof.get("label") or "risk", pc(lim["stock_cap"])))
                if top.get("risk_share"):
                    why.append("%s causes %s of the portfolio's swings." % (top["t"], pc(top["risk_share"])))
            if plan["vol_before"] and v1 and plan["vol_after"]:
                why.append("Estimated volatility: %s now, %s after this part, %s after all %d parts (target for the profile: %s)." % (
                    pc(plan["vol_before"]), pc(v1), pc(plan["vol_after"]), TRANCHES, pc(lim.get("target_vol") or 0)))
            c = {x.get("t"): x for x in ix.get("cards") or []}.get(top["t"] if top else None) or {}
            if c.get("fair") and c.get("mos") is not None and c["mos"] < 0:
                why.append("Our own valuation puts %s at %s, %s under the price (estimate)." % (top["t"], usd(c["fair"]), pc(-c["mos"])))
            against = [{"t": o["tax_note"], "plain": o["tax_plain"]} for o in sells if o.get("tax_note")]
            if c.get("target") and top and c["target"] > top["px"]:
                against.append("Analysts' average target for %s is %s, %s above the price; trimming gives up part of that if they are right." % (top["t"], usd(c["target"]), pc(c["target"] / top["px"] - 1)))
            against.append({"t": "Costs are assumed at %.2f%% per trade: about %s for this part." % (100 * COST, usd(sum(o["usd"] for o in orders) * COST)),
                            "plain": "Costs are assumed at %.2f%% per trade." % (100 * COST)})
            against.append(plan["note"])
            wanted.append({"key": "REBAL", "kind": "rebalance", "ticker": top["t"] if top else None, "part": part,
                           "title": "Rebalance, part %d of %d: sell %s, buy %d fund%s" % (part, TRANCHES, ", ".join("%s of %s" % (usd(o["usd"]), o["ticker"]) for o in sells) or "nothing",
                                                                                       len(buys), "" if len(buys) == 1 else "s"),
                           "title_plain": "Rebalance, part %d of %d: sell %s, buy %d fund%s" % (part, TRANCHES, ", ".join("%s of the portfolio from %s" % (pc(o["pct_nav"], 1), o["ticker"]) for o in sells) or "nothing",
                                                                                             len(buys), "" if len(buys) == 1 else "s"),
                           "orders": orders, "why": why, "against": against, "method": plan["method"],
                           "effect": {"vol_before": plan["vol_before"], "vol_after_part": r2(v1, 4), "vol_after_all": plan["vol_after"],
                                      "largest_before": plan["largest_before"], "largest_after_part": r2(max(after.values()), 4), "largest_after_all": plan["largest_after"]}})
        tranche = {"id": "rebalance", "kind": "rebalance", "ticker": "portfolio", "every": "month", "times": TRANCHES, "done": len(done), "status": "active",
                   "next": max(due, day(now)).isoformat(), "note": "Rebalance plan: part %d of %d." % (part, TRANCHES)}
    rows, buy = screen(ix, pos, quant, lim, nav, cash, council, now)
    shorts, short_cards = short_ideas(ix, pos, quant, lim, nav)
    wanted += buy + sell_cards(pos, prof, nav, keeps) + short_cards + keep_cards(keeps, pos, lim, nav, keeps)
    # every other source of ideas joins the same desk: scorecard passes, short-term rule entries, the house core
    strat_out, scr = E.rj("state/strategy.json", {}) or {}, E.rj("state/screen.json", {}) or {}
    log = dict(prev.get("ideas_log") or {})
    ideas, edge_by, also = desk_ideas(strat_out, lab_out, pos, set(keeps) | set(trusted), lim, nav, log, answers, now, old)
    records = idea_records(ideas, log, strat_out, lab_out)
    liq = liquidity([x["ticker"] for x in ideas if x.get("ticker") and x.get("kind") == "idea"], prev.get("liquidity"), now)
    for x in ideas:
        if x.get("ticker") and x.get("kind") == "idea":
            x["cost"] = cost_lines(x["ticker"], liq, (x.get("legs") or [{}])[0].get("limit"), list(SIZES))
    wanted += ideas
    # cross-check the price behind every card against a second source; a card whose price fails the check is held back
    # the holdings are checked too, so the value of the books rests on prices two sources agree on
    has_px = [x["ticker"] for x in wanted if x.get("ticker") and x["ticker"] != "portfolio" and E.read_cache(x["ticker"])] + \
        [p["t"] for p in pos if E.read_cache(p["t"])]
    pchk = price_checks(has_px, prev.get("price_check"), now)
    for x in wanted:
        r = pchk.get(x.get("ticker"))
        if not r:
            continue
        x["price_check"] = {k: r.get(k) for k in ("ok", "why", "day", "first", "second", "diff", "first_day", "second_day", "at")}
        if r.get("ok") is False:
            x["greyed"], x["stale"] = True, True
            x["grey_reason"] = "Held back by the price check: %s. The card comes back when the two sources agree again." % r["why"]
    # the Councillor may not raise a card without a forecast: an idea the Forecaster has not covered yet waits, greyed
    fct = (E.rj("state/forecasts.json", {}) or {}).get("targets")
    if fct is not None:
        for x in wanted:
            if x.get("kind") != "idea" or not x.get("ticker") or x["ticker"] == "portfolio" or x.get("greyed"):
                continue
            f = fct.get(x["ticker"])
            if not f or f.get("none"):
                x["greyed"] = True
                x["grey_reason"] = ("No forecast: %s" % f["none"]) if (f and f.get("none")) else \
                    "Waiting for the Forecaster. It runs after each US trading day; this card is offered once it has a forecast."
            else:
                x["forecast_line"] = f.get("line")
    # the whole portfolio first: each idea's effect on the largest holding and on the bad year, and the same money in the index fund
    try:
        pfirst = portfolio_first(snap, quant, wanted, nav, cash, lim, keeps, fct)
    except Exception as e:
        pfirst = {"error": "%s: %s" % (type(e).__name__, str(e)[:120])}
    # a share you bought: the signals that raised it are done, so they are not judged (or suggested) again
    trades = [x for x in (ledger or {}).get("entries") or [] if x.get("status") == "applied" and x.get("ticker")]
    bought = set(x["ticker"] for x in trades if recent_buy([x], x["ticker"], now))
    spent = set(c["key"] for c in old if c.get("ticker") in bought and c["status"] in ("done", "withdrawn")
                and (day(now) - day(str(c.get("done_at") or c.get("closed_at") or c["created"])[:10])).days < BOUGHT_DAYS)
    wanted = stocks_only([w for w in wanted if not (w.get("kind") == "idea" and w.get("key") in spent)])
    # the open cards too: the action list also reads the ones that are not raised again today
    quotes = card_quotes([w.get("ticker") for w in wanted] + [c.get("ticker") for c in old if c.get("status") in ("open", "approved")], prev.get("quotes"))
    # one judge: an idea card asks for your yes only when today's action list would buy it; otherwise it says why not,
    # so the cards, the phone, the morning check and the action list never disagree
    try:
        import actions
        verdict = actions.verdicts(wanted, keeps, lim, FEE_PCT, FEE_MIN, trust_log, quotes)
    except Exception as e:
        verdict = {}
        print("actions: the cards were not judged (%s: %s)" % (type(e).__name__, str(e)[:120]))
    for x in wanted:
        v = verdict.get(x.get("key"))
        if not v:
            continue
        x["verdict"] = v
        # one decision engine (4 Nov 2026): a card that is not in today's answer carries one label and never says buy or sell
        if not v["buy"]:
            x["greyed"], x["grey_reason"], x["label"] = True, v.get("label"), v.get("label")
            if x.get("kind") != "idea" or not x.get("ticker"):
                nm = x.get("ticker") or x.get("name") or "Plan"
                x["title"] = x["title_plain"] = {"buy": "%s: value gap" % nm, "sell": "%s: under the maximum-loss line" % nm,
                                                 "rebalance": "Rebalance (house strategy)"}.get(x.get("kind"), "%s (house strategy)" % nm)
                continue
        if x.get("kind") != "idea":
            continue
        if x.get("forecast_line") and not actions.LIVE_PROVEN and "unproven live" not in x["forecast_line"]:
            x["forecast_line"] += " (unproven live: its live record is not yet better than always saying 50%)"
        x.setdefault("greyed", False)
        x.setdefault("grey_reason", None)
        if not v["buy"]:
            # refresh the label every run, so an old reason never sticks to the card (10 Nov 2026)
            x["greyed"], x["grey_reason"] = True, v.get("label") or (actions.NOT_A_BUY + v["why"] + ".")
            x["label"] = x["grey_reason"]
            ttl = str(x.get("title") or "")
            m = re.match(r"^Buy (\S+): it (.*)$", ttl)
            if "(paper idea" in ttl and not v.get("also"):
                pass                                    # the title already says it is a paper idea (10 Nov 2026)
            elif v.get("also"):
                # the share is in today's answer through another card: say so instead of "not an action today"
                base = m.group(2) if m else (ttl.split(" (paper idea")[0] if "(paper idea" in ttl else ttl.split(":")[0].strip().lower() + " signal")
                x["title"] = "%s: %s (see action %d in today's answer)" % (x.get("ticker"), base, v["also"])
            elif m:
                x["title"] = "%s %s (paper idea, not an action today)" % (m.group(1), m.group(2))
            elif ":" in ttl:
                x["title"] = "%s: %s signal (paper idea, not an action today)" % (x.get("ticker"), ttl.split(":")[0].strip().lower())
            else:
                x["title"] = "%s: not an action today" % x.get("ticker")
            x["title_plain"] = x["title"]
    reasons = {"RULE:*": "the entry signal was for one day only", "SCORE:*": "the share no longer passes five of the seven checks", "TEST:*": "the test is over",
               "CORE": "funds are no longer suggested (your decision of 1 Dec 2026)", "REBAL": "the fund plan ended (your decision of 1 Dec 2026)"}
    if keeps:
        reasons["REBAL"] = "you chose to keep " + ", ".join(sorted(keeps))
    cards = merge_cards(old, wanted, now, reasons, bought)
    # the live track record: every idea is written down once, on the day it is raised, offered or not
    try:
        import track
        track_note = dict(zip(("added", "intact"), track.log_cards(cards, E.read_cache, now, conviction=set(keeps))[1:]))
    except Exception as e:
        track_note = {"added": 0, "intact": None, "error": type(e).__name__}
    notified, push_note = list(prev.get("notified") or []), prev.get("push_note")
    fresh = [c for c in cards if c["status"] == "open" and not c.get("greyed") and c["id"] not in notified]
    # a card that comes back under the same key within a week is not announced a second time
    told = dict(prev.get("notified_keys") or {})
    for c in cards:   # cards announced before this record existed
        if c["id"] in notified and c.get("key") and c["key"] not in told:
            told[c["key"]] = str(c.get("created") or now)[:10]
    again = [c for c in fresh if told.get(c["key"]) and (age_days(told[c["key"]], now) or 0) < 7]
    notified += [c["id"] for c in again]
    fresh = [c for c in fresh if not (told.get(c["key"]) and (age_days(told[c["key"]], now) or 0) < 7)]
    if fresh:
        msg = "%d new card%s on your desk: %s%s. They rest on checks that are still unproven. Open the app to answer yes or no." % (
            len(fresh), "" if len(fresh) == 1 else "s", "; ".join((c.get("title_plain") or c["title"]) for c in fresh[:3]),
            "" if len(fresh) <= 3 else " and %d more" % (len(fresh) - 3))
        push_note = push("Decision desk", msg, "bell", now)
        if push_note.startswith("sent"):
            notified += [c["id"] for c in fresh]
            for c in fresh:
                told[c["key"]] = now[:10]
    for k in ("cur", "tgt"):
        plan.pop(k, None)
    plan["part"], plan["next_part_due"] = part, max(due, day(now)).isoformat() if plan["needed"] else None

    # 17 Nov 2026: a greyed card today's answer did not weigh (PFE, raised under the old 25% cap) kept its "Buy $..." title,
    # so the contradiction check failed every run. A greyed card never says buy or sell: it says it is not an action today.
    for c in cards:
        if c.get("status") == "open" and c.get("greyed") and re.match(r"^\s*(Buy|Sell|BUY|SELL)\b", str(c.get("title") or "")):
            c["title"] = c["title_plain"] = "%s: not an action today" % (c.get("ticker") or c.get("name") or "Card")
            if not c.get("verdict"):
                c["grey_reason"] = c["label"] = "Not an action today: today's answer did not weigh this card."
    hp = holds(pos, quant, ix, digest, ledger, prof)
    for t, k in keeps.items():
        if t in hp:
            hp[t]["keep"] = k
    pvol = (quant.get("portfolio") or {}).get("vol_1y")
    pmu = sum(p["w"] * (p.get("mu") or 0.0) for p in pos)
    plans = timed_plans(answers, ledger, now, None)          # the timed fund plan ended with "stocks only"
    out = {"as_of": now, "profile": {"label": prof.get("label"), "level": prof.get("risk_level"), "max_loss_pct": prof.get("max_loss_pct"), "limits": lim},
           "cards": cards, "screen": rows, "shorts": shorts, "quotes": quotes, "rebalance": None, "plans": plans, "holds": hp, "keeps": keeps, "trust_log": trust_log, "trust_summary": TR.summary(trust_log),
           "portfolio_range": {"months": 12, "low": r2(math.exp((pmu - pvol * pvol / 2) - Z80 * pvol) - 1, 4), "mid": r2(math.exp(pmu - pvol * pvol / 2) - 1, 4),
                               "high": r2(math.exp((pmu - pvol * pvol / 2) + Z80 * pvol) - 1, 4), "mu": r2(pmu, 4), "vol": pvol} if pvol else None,
           "goal": goal(E.rj("state/plan.json", {}), nav, E.rj("state/fx.json", {}), pvol, pmu, now, E.rj("state/contribution.json", {})),
           "doomsday": doom_steps(pos, quant, lim, nav, uni, lab_out, keeps),
           "spreading": lab_out.get("spreading"),
           "answers": {"read": len(answers), "last": answers[-1]["at"] if answers else None},
           "failed": failed if not QUICK else (prev.get("failed") or []),
           "inputs": {"quant": quant.get("as_of"), "books": snap.get("as_of"), "cards": ix.get("as_of"), "lab": lab_out.get("as_of")},
           "disclaimer": "Output of your own system's rules and estimates. You decide and place every order."}
    days, fn = funnel(prev.get("funnel_days"), digest, E.rj("digests/history.json", {}), E.rj("ops/engine/funnel_seed.json", []), strat_out, lab_out, scr, cards, now)
    out["desk"] = {"near": near_misses((strat_out.get("edge") or {}).get("rows") or [], scr, digest.get("technicals") or {}), "funnel": fn,
                   "bar_check": bar_check(E.rj("state/paper.json", {})), "records": records, "sizes": list(SIZES), "also": also, "card_limit": DESK_SCORE_MAX,
                   "fee": {"pct": FEE_PCT, "min_usd": FEE_MIN, "pay_share": PAY_SHARE,
                           "note": "Your Revolut plan (your figures, 24 Nov 2026): the first 10 trades of a month are free, then 2 cents a trade."},
                   "screen": {k: scr.get(k) for k in ("as_of", "status", "funnel", "limits", "added", "fails_by_check", "runtime_s", "method", "sources")} if scr else None}
    # the wide screen runs every trading day; if its last result is more than three days old it has failed, so say so on the desk and once on the phone
    scr_day = str(scr.get("as_of") or "")[:10]
    scr_age = age_days(scr_day, now) if scr_day else None
    scr_old = scr_age is not None and scr_age > 3
    out["desk"]["screen_stale"], out["desk"]["screen_age_days"] = scr_old, scr_age
    alert = prev.get("screen_alert")
    if scr_old and alert != scr_day:
        if push("Market Council: data problem", "The wide screen has not updated since %s. Cards from it carry old prices until it runs again." % scr_day, "warning", now).startswith("sent"):
            alert = scr_day
    out["screen_alert"] = alert if scr_old else None
    cutoff = (day(now) - datetime.timedelta(days=60)).isoformat()
    out["ideas_log"] = {k: v for k, v in log.items() if str(v.get("last_seen") or "") >= cutoff}
    out["funnel_days"], out["notified"], out["push_note"] = days, notified[-80:], push_note
    out["liquidity"] = {k: v for k, v in liq.items() if k in set(c.get("ticker") for c in cards if c.get("status") == "open")}
    out["price_check"] = {"as_of": now, "tolerance": PRICE_TOL, "first_source": "CNBC daily closes", "second_source": "Cboe delayed daily closes",
                          "checked": len(pchk), "agree": sorted(t for t, r in pchk.items() if r.get("ok") is True),
                          "held": sorted(t for t, r in pchk.items() if r.get("ok") is False),
                          "one_source": sorted(t for t, r in pchk.items() if r.get("ok") is None), "by": pchk}
    out["track"] = track_note
    out["portfolio_first"] = pfirst
    out["notified_keys"] = {k: v for k, v in told.items() if (age_days(v, now) or 0) < 30}
    out["morning"] = morning(prev.get("morning"), cards, plans, snap, quant, hp, smart, answers, now)
    E.wj("state/decisions.json", out)
    # the one-page statement the partner meetings read: plain figures from the records, nothing judged here
    try:
        import partners
        partners.run(now)
    except Exception as e:
        print("partners: the statement was not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # the action list: the cards, the Forecaster, the fees and the cash turned into numbered BUY / SELL / SWAP / HOLD lines
    try:
        import actions
        spy = E.read_cache("SPY")
        acts = actions.run(now, out, spy_price=float(spy[-1][1]) if spy else None)
        print("actions:", "; ".join("%s %s" % (a["type"], a.get("ticker") or "") for a in acts["actions"]))
    except Exception as e:
        print("actions: the action list was not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # every logged trade checked against the books and classified, and the portfolio's exposure (the health job sends the phone message)
    try:
        import tradecheck
        tc = tradecheck.run(now, phone=False)
        print("trade check: %d trades, %d unclassified" % (len(tc["trades"]), len(tc["exposure"]["unknown"])))
    except Exception as e:
        print("trade check: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # earnings: the calendar, the pre-call predictions (logged once, never edited), the after-call drift and the scores
    try:
        import earnings
        er = earnings.run(now, closes=E.read_cache)
        print("earnings: %d calls within 30 days, %d predictions, %d scored" % (len(er["calendar"]), len(er["predictions"]), er["score"].get("calls", 0)))
    except Exception as e:
        print("earnings: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # behaviour: crowd signals, the tested patterns, and the adjustment of the event forecasts (only patterns that earned their place)
    try:
        import behaviour
        bh = behaviour.run(now, closes=E.read_cache)
        print("behaviour: %d past events, kept %s, %d event cards" % (bh["events_used"], bh["backtest"].get("kept"), len(bh["cards"])))
    except Exception as e:
        print("behaviour: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # the investment committee's plain-code half (10 Nov 2026): memo packs, the queue of due memos, scores, the MEMOS index
    try:
        import memos
        mr = memos.run(closes=E.read_cache)
        print("memos: %d due, %s of %s memos scored" % (mr["due"], mr["scored"], mr["memos"]))
    except Exception as e:
        print("memos: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # results in parts (Ben's standing decision, 15 Nov 2026): system picks, his own picks, the conviction holding, the total
    try:
        import results
        rs = results.run(closes=E.read_cache)
        print("results: " + rs["system_line"] + " " + rs["total_line"])
        hr = datetime.datetime.now(datetime.timezone.utc)
        ymd = hr.strftime("%Y%m%d")           # not "day": that name is the date function used earlier in main()
        os.makedirs(os.path.join("outbox", "queue"), exist_ok=True)
        sent = [f for f in os.listdir(os.path.join("outbox", "queue")) if f.startswith(ymd) and f.endswith("-results.json")]
        if hr.hour >= 21 and hr.weekday() < 5 and not sent:
            with open(os.path.join("outbox", "queue", "%s-results.json" % hr.strftime("%Y%m%dT%H%M%SZ")), "w", encoding="utf-8") as f:
                json.dump({"title": "Market Council: results today", "message": rs["system_line"] + " " + rs["conviction_line"] + " " + rs["total_line"],
                           "click": "https://benipkun.github.io/market-council/#today", "tags": ["bar_chart"]}, f, indent=1)
    except Exception as e:
        print("results: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # the running cost for SYSTEM (10 Nov 2026): routine runs from today's commits, paid API calls from the spend file
    try:
        import costs
        print("costs: " + costs.run()["text"])
    except Exception as e:
        print("costs: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    # the order plans: every holding and idea with its levels, the Forecaster's chances, Revolut's wording and the morning watch
    try:
        import plans as order_plans
        pl = order_plans.run(now, out, answers, push)
        print("plans:", len(pl["holdings"]), "holdings,", len(pl["ideas"]), "ideas,", len(pl["events"]), "events;", pl.get("push_note"))
    except Exception as e:
        print("plans: not written (%s: %s)" % (type(e).__name__, str(e)[:120]))
    E.wj("state/paper_book.json", paper(E.rj("state/paper_book.json", None), cards, pos, snap, now))
    print("decide ok:", len([c for c in cards if c["status"] == "open"]), "open cards,", len(plans), "plans,", out["morning"]["waiting"], "questions waiting;", out["morning"].get("sent_note"))


if __name__ == "__main__":
    main()
