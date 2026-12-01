"""Market Council action list: what to do right now, in numbers. Plain code; the agent only explains the result.

It invents no method. It takes what the system already has: the open decision cards (with their order plans: limit,
stop, take-profit, the size the risk profile allows, the paired sale that pays for them), the Forecaster's
probabilities, the back-check record of each check, the whole-portfolio figures (largest holding, bad year), the cash
in the books, the monthly contribution, the broker's fees and your standing decisions (a kept position is never
offered for sale). From these it builds numbered actions, each exactly one of BUY, SELL, SWAP or HOLD, ranked by the
expected result after fees:

    expected result = amount x (P(take-profit first) x gain at take-profit - P(stop first) x loss at stop) - fees both ways

Rule of 23 Oct 2026 (Ben): ideas that beat the same money in the index fund over the same time (the engine's index
assumption, after the same fees, with the Forecaster not below an even chance of beating it) always come first. An
idea that is expected to make money after fees is a BUY too, at the size the risk profile allows, labelled as
trailing the index fund. A holding is only sold to pay for an index-beating idea. When nothing is expected to make
money after fees, the top action is HOLD, with the reason.

The decision desk runs it after every cycle and writes state/actions.json. The inbox routine and the app ask it
questions:
    python3 ops/engine/actions.py ask "What should I do with 100000 HUF now?"
    python3 ops/engine/actions.py ask "Should I sell CHWY?"
Standard library only, so the routine can run it without the engine's other parts."""
import datetime
import glob
try:
    import files as NF
except Exception:
    NF = None
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import proof as PR  # noqa: E402
import trust as TR

# Nasdaq's sector labels follow old industry codes: tobacco makers come out as Health Care ("Medicinal Chemicals and
# Botanical Products") and the big grocers and discounters as Consumer Discretionary. Diversification uses the usual
# sectors, so these are Consumer Staples (4 Nov 2026: "BUY MO ... same sector as your BDX (Health Care)").
STAPLES_INDUSTRIES = ("Medicinal Chemicals and Botanical Products", "Package Goods/Cosmetics", "Food Chains")
STAPLES = ("MO", "PM", "BTI", "WMT", "COST", "BJ", "DG", "DLTR", "TGT", "KR", "ACI", "PG", "CL", "CHD", "EL", "UL", "HLN", "KVUE", "KMB")


def fix_sector(t, sector, industry=""):
    if t in STAPLES or (str(industry or "").strip() in STAPLES_INDUSTRIES and t != "ECL"):
        return "Consumer Staples"
    return sector

ROOT = os.environ.get("MC_ROOT", ".")
FEE_PCT, FEE_MIN = 0.0025, 1.12          # the broker's fee: 0.25% of the order, at least one euro, each way
TAX_RATE = 0.15                          # Hungarian personal income tax on share gains; losses this year offset gains
MIN_ORDER = 100.0                        # the smallest order worth placing (Ben's fee is now 0 to 2 cents, so this is a size floor, not a fee rule)
FOOT = "Output of your own system's rules and estimates. You decide and place every order."
STALE_FEEDS = ("desk", "screen", "quant", "books")
NOT_A_BUY = "Not an action today: "
FRACTION = "A fraction of a share: Revolut takes limit orders for whole shares only, so place it as a market order while the US market is open."


def rj(rel, default=None):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def r2(x, n=2):
    return None if x is None else round(float(x), n)


def fee(usd, pct=None, low=None):
    # read the fee at call time: the desk's setting replaces the defaults after this module loads
    pct = FEE_PCT if pct is None else pct
    low = FEE_MIN if low is None else low
    return round(max(pct * usd, low), 2) if usd > 0 else 0.0


def usd_huf(fx):
    rates = (fx or {}).get("rates") or []
    return float(rates[-1]["usd_huf"]) if rates else None


def shares_for(usd, price):
    # whole shares when the money buys at least one; a fraction otherwise (Revolut may take fractions as market orders only)
    if not price or usd <= 0:
        return 0.0
    n = math.floor(usd / price)
    return float(n) if n >= 1 else math.floor(usd / price * 10000) / 10000.0


HWORDS = {"1m": "a month", "3m": "three months", "1y": "a year", "by": "the card's date"}


# card B2 (Ben's yes, 29 Oct 2026): until the Forecaster's live error beats always saying 50% on at least 100 checked
# forecasts, its odds are shown as unproven live and the action list ranks with the plain base rate for the same setup.
LIVE_PROVEN = True
LIVE_MIN = 100


def fct_for(fct, t):
    f = (fct or {}).get(t) or {}
    if not f or f.get("none"):
        return None
    h, plan = f.get("h") or {}, f.get("plan") or {}
    # the take-profit / stop odds belong to the card's own horizon (the Forecaster's plan); the other odds to fixed horizons
    hk = plan.get("horizon") if plan.get("horizon") in h else next((k for k in ("by", "1y", "3m", "1m") if k in h), None)
    fh = (h.get(hk) or {}).get("f") or {}
    tp, sp = fh.get("tp_first") or {}, fh.get("stop_first") or {}
    beat = fh.get("beat") or ((h.get("1m") or {}).get("f") or {}).get("beat") or {}
    bh = hk if fh.get("beat") else "1m"
    k = "p" if LIVE_PROVEN else "base"
    pick = lambda d: d.get(k) if d.get(k) is not None else d.get("p")
    return {"tp_first": pick(tp), "stop_first": pick(sp), "beat_index": pick(beat), "beat_over": HWORDS.get(bh, bh), "horizon": hk,
            "unproven_live": not LIVE_PROVEN, "forecaster_tp_first": tp.get("p"),
            "due": (h.get(hk) or {}).get("due") or plan.get("due"), "cases": tp.get("cases"), "few": bool(tp.get("few")),
            "range": [tp.get("lo"), tp.get("hi")] if tp else None}


def years_to(due, today):
    try:
        d = datetime.date.fromisoformat(str(due)[:10])
    except ValueError:
        return 1.0
    return max(1.0 / 12, (d - today).days / 365.25)


def evidence(card, track, fc):
    passed = [c.get("id") for c in card.get("checks") or [] if c.get("pass") is True]
    states = dict((k, (v or {}).get("state")) for k, v in ((track or {}).get("checks") or {}).items())
    proven = [i for i in passed if states.get(i) == "proven"]
    label = "proven" if passed and len(proven) == len(passed) else "unproven"
    n = (track or {}).get("count")
    txt = "%s: %d of its %d passed checks %s a proven record (%s ideas on paper so far)" % (
        label, len(proven), len(passed), "has" if len(proven) == 1 else "have", n if n is not None else "no")
    if fc and fc.get("cases"):
        txt += "; forecast from %s similar past cases%s" % ("{:,}".format(int(fc["cases"])), " (too few to rely on)" if fc.get("few") else "")
    return {"label": label, "passed": passed, "proven": proven, "ideas_on_paper": n, "text": txt}


def holding_map(snap):
    out = {}
    for p in (snap or {}).get("positions") or []:
        t = p.get("ticker")
        if not t:
            continue
        px = float(p.get("last_price") or 0)
        mv = float(p.get("market_value") or 0)
        q = p.get("qty")
        out[t] = {"qty": float(q) if q not in (None, "") else (mv / px if px else 0.0), "qty_known": q not in (None, ""), "price": px, "value": mv,
                  "cost": float(p.get("cost_basis") or 0), "price_as_of": p.get("price_as_of")}
    return out


CONVICTION = set()      # Ben's conviction holdings (his keeps), filled in build_ctx; their concentration is shown once on PORTFOLIO


def largest_after(hold, nav, add_t=None, add_usd=0.0, drop_t=None, extra_cash=0.0, cut=None):
    # the largest holding other than a conviction holding (Ben, 15 Nov 2026: UBER's concentration is a fact on PORTFOLIO,
    # not repeated in every answer)
    vals = dict((t, h["value"]) for t, h in hold.items() if t != drop_t and t not in CONVICTION)
    if cut and cut[0] in vals:
        vals[cut[0]] = max(0.0, vals[cut[0]] - cut[1])        # a partial sale keeps the rest of the holding
    if add_t:
        vals[add_t] = vals.get(add_t, 0.0) + add_usd
    tot = nav + extra_cash
    if not vals or tot <= 0:
        return None
    t = max(vals, key=lambda k: vals[k])
    return {"t": t, "share": r2(vals[t] / tot, 4)}


def candidates(ctx):
    # every open idea card as a candidate, with its numbers per dollar and the reasons it may be held back
    out = []
    hold, nav, lim = ctx["hold"], ctx["nav"], ctx["limits"]
    for c in ctx["cards"]:
        # an idea you said yes to stays in the answer until the trade is in the books (4 Nov 2026: the DVN swap left the
        # answer the moment Ben pressed yes, before he had placed it)
        if c.get("kind") not in ("idea", "buy") or c.get("status") not in ("open", "approved") or not c.get("ticker") or c["ticker"] == "portfolio":
            continue
        t = c["ticker"]
        o = ((c.get("orders") or [{}])[0] or {}) if c.get("kind") == "buy" else {}
        limit = float((c.get("cost") or {}).get("limit") or ((c.get("legs") or [{}])[0].get("limit")) or c.get("entry") or o.get("limit") or 0)
        if not limit:
            continue
        stop, tp = c.get("stop") or o.get("stop"), c.get("take_profit") or o.get("take_profit")
        fc = fct_for(ctx["fct"], t)
        up = (float(tp) / limit - 1) if tp else None
        dn = (1 - float(stop) / limit) if stop else None
        edge = None
        if fc and fc.get("tp_first") is not None and up is not None and dn is not None:
            edge = fc["tp_first"] * up - (fc.get("stop_first") or 0.0) * dn
        # the yardstick: the same money in the index fund until the same date, at the engine's index assumption
        years = years_to((fc or {}).get("due"), ctx.get("today") or datetime.date.today())
        index_edge = ctx.get("index_mu", 0.0861) * years
        # at most what the risk profile allows for one idea: the card's size, or the risk per trade over the stop distance
        cap = float(c.get("profile_size") or o.get("usd") or 0) or ((float(lim.get("risk_per_trade") or 0.015) * nav / dn) if dn else 0.0)
        room = float(lim.get("stock_cap") or 0.3) * nav - (hold.get(t) or {}).get("value", 0.0)
        cap = max(0.0, min(cap, room)) if cap else max(0.0, room)
        held_back, flags, disagree = [], [], []
        if fc and fc.get("unproven_live"):
            flags.append("forecaster unproven live")
        if c.get("greyed") and not str(c.get("grey_reason") or "").startswith("PAPER ONLY"):   # the paper gate ended 15 Nov 2026
            held_back.append(c.get("grey_reason") or "held back by the desk")
        pc = c.get("price_check") or {}
        if pc.get("ok") is False:
            held_back.append("price check failed: " + str(pc.get("why")))
        if c.get("stale"):
            held_back.append("its price is stale")
        if ctx["stale"]:
            held_back.append("data is stale: " + ", ".join(ctx["stale"]))
        if pc.get("ok") is None and pc:
            flags.append("price from one source only")
        if not fc:
            held_back.append("no forecast yet")
        # paper first (Ben, 10 Nov 2026): a signal raises real-money cards only after 20 paper ideas reached three months
        # and beat the S&P 500 fund after fees; until then every idea it raises is PAPER ONLY
        pf_ev = PR.evidence(PR.signal_of(c), ctx.get("back"), ctx["track"])
        if pf_ev and not pf_ev["proven"] and not ctx.get("assume_proven"):     # assume_proven: tests of the order numbers only
            # Ben, 15 Nov 2026: unproven signals may raise real actions again, labelled UNPROVEN with their numbers; the paper
            # record keeps running (it was a hard PAPER ONLY gate from 10 to 15 Nov)
            flags.append("unproven signal")
        ev = evidence(c, ctx["track"], fc)
        if ev["label"] == "unproven":
            flags.append("unproven")
        beat = (fc or {}).get("beat_index")
        if beat is not None and beat < 0.5:
            disagree.append("the card says buy, but the Forecaster gives it only %d%% to beat the index fund over %s" % (round(100 * beat), fc.get("beat_over")))
        pf = c.get("portfolio") or {}
        if pf.get("change") is not None and pf.get("index_change") is not None and pf["change"] > pf["index_change"]:
            disagree.append("the same money in the index fund would cut the bad year more (%+.1f against %+.1f points)" % (100 * pf["index_change"], 100 * pf["change"]))
        vs_index = None
        if edge is not None:
            vs_index = "expected %+.1f%% by %s if it follows its order plan (%d%% take-profit first, %d%% stop first), against %+.1f%% for the index fund over the same time" % (
                100 * edge, fc.get("due"), round(100 * fc["tp_first"]), round(100 * (fc.get("stop_first") or 0)), 100 * index_edge)
        fund = c.get("funding") or {}
        out.append({"t": t, "key": c.get("key"), "name": c.get("name"), "card": c.get("id"), "approved": (str(c.get("answered_at") or "today")[:10] if c.get("status") == "approved" else None), "limit": round(limit, 2), "stop": stop, "take_profit": tp, "up": up, "dn": dn, "edge": edge,
                     "index_edge": index_edge, "years": round(years, 3), "vs_index": vs_index,
                     "sector": (ctx.get("sector") or {}).get(t), "new_sector": bool((ctx.get("sector") or {}).get(t)) and (ctx.get("sector") or {}).get(t) not in (ctx.get("held_sectors") or []),
                     "bad_change": pf.get("change"),
                     "cap": round(cap, 2), "fc": fc, "evidence": ev, "flags": flags, "disagree": disagree, "held_back": held_back, "proof": pf_ev,
                     "bad_per_usd": (pf["change"] / pf["size"]) if pf.get("change") is not None and pf.get("size") else None, "bad_before": pf.get("bad_before"),
                     "fund_sell": fund.get("sell") if fund.get("kind") == "paired_sale" else None, "fund_why": fund.get("why"),
                     "why": "; ".join(c.get("why") or [])[:300], "exit_rule": c.get("exit_rule"), "valid_until": c.get("expires")})
    return out


def beats_index(x):
    # expected to do better than the same money in the index fund, and the Forecaster does not rate it below an even chance
    beat = (x["fc"] or {}).get("beat_index")
    return x["edge"] is not None and x["edge"] > x["index_edge"] and not (beat is not None and beat < 0.5)


def qualifies(x):
    # Rule of 23 Oct 2026 (Ben): ideas that beat the index fund always come first; an idea expected to make money after
    # fees is a BUY too, labelled as trailing the index fund. Held-back ideas (stale data, no forecast, failed price
    # check) never qualify.
    return not x["held_back"] and x["edge"] is not None and x["edge"] > 0


def tier(x):
    return 1 if beats_index(x) else 2


def rank(x):
    # Rule of 23 Oct 2026 (Ben): index-beaters first; within each group, ideas from a sector not yet held come first,
    # then those that improve the bad year most, then the best expected result
    return (tier(x), 0 if x.get("new_sector") else 1, -(x.get("bad_change") or 0), -(x["edge"] or 0))


def mix_note(x, ctx):
    held = dict(((ctx.get("sector") or {}).get(t), t) for t in ctx["hold"]) if ctx.get("sector") else {}
    out = []
    if x.get("sector"):
        out.append(("adds a new sector (%s)" % x["sector"]) if x.get("new_sector") else ("same sector as your %s (%s)" % (held.get(x["sector"], "holdings"), x["sector"])))
    if x.get("bad_change") is not None and x.get("bad_before") is not None:
        out.append("bad year %.1f%% to %.1f%%" % (100 * x["bad_before"], 100 * (x["bad_before"] + x["bad_change"])))
    return (" Diversification: " + "; ".join(out) + ".") if out else ""


def mark_tier(a, x):
    # tier 1 beats the index fund; tier 2 makes money but trails it, and says so on the line
    a["tier"] = 1 if (tier(x) == 1 and (a.get("expected_usd") or 0) > (a.get("index_usd") or 0)) else 2
    if a["tier"] == 2:
        a["flags"].append("trails the index fund")
        a["line"] += " Makes money but trails the index fund: expected %s$%s against %s$%s for the same money in the index fund." % (
            "+" if (a.get("expected_usd") or 0) >= 0 else "-", money(abs(a.get("expected_usd") or 0)), "+" if (a.get("index_usd") or 0) >= 0 else "-", money(abs(a.get("index_usd") or 0)))
    return a


def reason(x):
    # the first reason an idea is not a BUY
    if x["held_back"]:
        r = x["held_back"][0]
    elif x["edge"] is not None and x["edge"] <= 0:
        r = x["vs_index"]
    elif x["edge"] is not None:
        r = "the fees take its expected gain at the size allowed (" + str(x["vs_index"]) + ")"
    else:
        r = (x["disagree"] or ["no forecast for it yet"])[0]
    r = str(r)
    if r.startswith(NOT_A_BUY):
        r = r[len(NOT_A_BUY):]
    return r.rstrip(". ")


def buy_line(x, usd, ctx, pays):
    sh = shares_for(usd, x["limit"])
    cost = round(sh * x["limit"], 2)
    if cost <= 0:
        return None
    f_in = fee(cost)
    f_out = fee(cost * (1 + (x["up"] or 0)))
    exp = cost * (x["edge"] or 0) - f_in - f_out
    idx = cost * x["index_edge"] - fee(cost) - fee(cost * (1 + x["index_edge"]))
    fx = ctx["fx"]
    bad = (x["bad_before"] + x["bad_per_usd"] * cost) if x["bad_per_usd"] is not None and x["bad_before"] is not None else None
    new_money = "new money" in pays
    a = {"type": "BUY", "ticker": x["t"], "shares": sh, "limit": x["limit"], "usd": cost, "huf": round(cost * fx) if fx else None, "fees": round(f_in, 2),
         "fees_both_ways": round(f_in + f_out, 2), "pays_with": pays, "stop": x["stop"], "take_profit": x["take_profit"],
         "if_take_profit": r2(cost * (x["up"] or 0) - f_in - f_out), "if_stop": r2(-cost * (x["dn"] or 0) - f_in - fee(cost * (1 - (x["dn"] or 0)))),
         "expected_usd": r2(exp), "index_usd": r2(idx), "forecast": x["fc"], "evidence": x["evidence"], "flags": list(x["flags"]), "disagree": list(x["disagree"]),
         "portfolio": {"largest": largest_after(ctx["hold"], ctx["nav"], x["t"], cost, extra_cash=cost if new_money else 0.0),
                       "bad_year": r2(bad, 4), "bad_year_now": x["bad_before"], "bad_note": "scaled from the card's own figure" if bad is not None else "not worked out for this idea"},
         "card": x["card"], "key": x.get("key"), "approved": x.get("approved"), "valid_until": x["valid_until"], "exit_rule": x["exit_rule"]}
    a["line"] = "BUY %s %s at limit $%.2f = $%s%s, fees $%.2f, paid from %s. Stop $%s, take-profit $%s." % (
        fmt_sh(sh), x["t"], x["limit"], money(cost), (" (%s HUF)" % "{:,}".format(a["huf"])) if a["huf"] else "", f_in, pays, money(x["stop"]), money(x["take_profit"]))
    if str(x.get("key") or "").startswith("SCORE:") and short_alarm_only():
        a["alerts_only"] = True
        a["exit_rule"] = ALARM_RULE
        a["line"] = a["line"].replace(" Stop $%s, take-profit $%s." % (money(x["stop"]), money(x["take_profit"])), alert_levels(a))
    if not float(sh).is_integer():
        a["flags"].append("fraction of a share")
        a["line"] += " " + FRACTION
    a["head"] = "Buy %s %s at up to $%.2f ($%s)" % (fmt_sh(sh), x["t"], x["limit"], money(cost))
    return a


def fmt_sh(s):
    return ("%d" % s) if float(s).is_integer() else ("%.4f" % s)


def money(v):
    return "-" if v is None else "{:,.2f}".format(float(v))


def sell_numbers(t, ctx, qty=None):
    h = ctx["hold"][t]
    q = h["qty"] if qty is None else min(qty, h["qty"])
    px = h["price"]
    gross = q * px
    f = fee(gross)
    cost_part = h["cost"] * (q / h["qty"]) if h["qty"] else 0.0
    gain = gross - f - cost_part
    tax = round(TAX_RATE * gain, 2) if gain > 0 else 0.0
    return {"shares": round(q, 6), "limit": round(px, 2), "gross": round(gross, 2), "fees": f, "proceeds": round(gross - f, 2), "gain": round(gain, 2),
            "tax": tax, "tax_note": ("about $%.2f tax (15%% of the $%.2f gain), unless losses this year offset it" % (tax, gain)) if gain > 0 else
            ("a loss of $%.2f: no tax; it offsets other gains this year" % -gain), "qty_known": h["qty_known"], "price_as_of": h["price_as_of"]}


def swap_line(x, ctx):
    s = x["fund_sell"]
    sfc = fct_for(ctx["fct"], s) or {}
    why = "%s is %s. %s" % (x["t"], x["vs_index"], x["fund_why"] or "")
    if sfc.get("beat_index") is not None:
        why += " The Forecaster gives %s %d%% to beat the index fund over %s." % (s, round(100 * sfc["beat_index"]), sfc.get("beat_over"))
    return swap_for(x, s, ctx, why)


# Ben, 29 Oct 2026: "add a sell this stock, buy this one instead option". A holding is swapped for an idea that is
# clearly better: the Forecaster's middle outcome in a year beats the holding's by SWAP_MARGIN after the switch costs.
# Never for a kept holding (UBER), never for a share bought in the last BOUGHT_DAYS (you just followed the list).
SWAP_MARGIN = 0.05
BOUGHT_DAYS = 30


def mid_1y(t, ctx):
    # the Forecaster's middle outcome in a year (half its simulated paths end above it) and its odds to beat the index fund
    f = (ctx["fct"] or {}).get(t) or {}
    h = (f.get("h") or {}).get("1y") or {}
    if f.get("none") or not f.get("price") or h.get("median") is None:
        return None
    return {"ret": float(h["median"]) / float(f["price"]) - 1, "beat": ((h.get("f") or {}).get("beat") or {}).get("p")}


def swap_choices(x, ctx, used=()):
    mx = mid_1y(x["t"], ctx)
    if not mx or not qualifies(x):
        return []
    out = []
    for s in sorted(ctx["hold"]):
        if s == x["t"] or s in ctx["keeps"] or s in (ctx.get("trusted") or ()) or s in (ctx.get("recent_buys") or ()) or s in used:
            continue
        ms = mid_1y(s, ctx)
        sn = sell_numbers(s, ctx)
        if not ms or sn["proceeds"] < 1:
            continue
        cost = (sn["fees"] + sn["tax"] + fee(min(sn["proceeds"], x["cap"]))) / sn["proceeds"]
        margin = mx["ret"] - ms["ret"] - cost
        if margin >= SWAP_MARGIN:
            out.append({"sell": s, "margin": margin, "cost": cost, "new": mx, "old": ms})
    return sorted(out, key=lambda o: -o["margin"])


def swap_better(x, o, ctx):
    s, mx, ms = o["sell"], o["new"], o["old"]
    why = "in a year the Forecaster's middle outcome is %+.1f%% for %s against %+.1f%% for %s; after the switch costs (%.1f%%) that is %.1f points better (estimates)." % (
        100 * mx["ret"], x["t"], 100 * ms["ret"], s, 100 * o["cost"], 100 * o["margin"])
    if mx.get("beat") is not None and ms.get("beat") is not None:
        why += " Odds to beat the index fund over a year: %d%% for %s, %d%% for %s." % (round(100 * mx["beat"]), x["t"], round(100 * ms["beat"]), s)
    a = swap_for(x, s, ctx, why)
    if a:
        a["margin"] = r2(o["margin"], 4)
        left = round(x["cap"] - a["usd"], 2)
        if x["t"] in ctx["hold"]:
            a["line"] += " You already hold $%s of %s; this adds to it." % (money(ctx["hold"][x["t"]]["value"]), x["t"])
        else:
            a["line"] += " You do not hold %s yet: this opens a new position of $%s." % (x["t"], money(a["usd"]))
        if left >= 10:
            a["line"] += " Your risk profile allows up to $%s in %s, so up to $%s more could come from next month's money if it is still on the list then." % (
                money(x["cap"]), x["t"], money(left))
    return a


def swap_for(x, s, ctx, why):
    if s not in ctx["hold"] or s in ctx["keeps"] or s in (ctx.get("trusted") or ()):      # trusted: an idea Ben backs (1 Dec 2026)
        return None
    sn = sell_numbers(s, ctx)
    budget = min(sn["proceeds"], x["cap"])
    b = buy_line(x, budget, ctx, "the sale of %s" % s)
    if not b:
        return None
    # sell only what the buy needs (29 Nov 2026: $468 was sold to buy $71); the whole holding when the rest would be under the smallest order
    h = ctx["hold"][s]
    if h.get("qty") and h.get("price"):
        need = b["usd"] + b["fees"] + fee(b["usd"])
        q = math.ceil(need / float(h["price"]) * 1e4) / 1e4        # 4 decimals, the precision the line shows, rounded up
        if (float(h["qty"]) - q) * float(h["price"]) >= MIN_ORDER:
            sn = sell_numbers(s, ctx, q)
    net = max(0.0, round(sn["proceeds"] - b["usd"] - b["fees"], 2))
    full = not h.get("qty") or sn["shares"] >= float(h["qty"]) - 1e-9
    a = dict(b)
    a.update({"type": "SWAP", "sell": dict(sn, ticker=s), "buy": {"ticker": x["t"], "shares": b["shares"], "limit": b["limit"], "usd": b["usd"]},
              "net_cash": net, "fees": round(sn["fees"] + b["fees"], 2), "why_better": why,
              "portfolio": dict(b["portfolio"], largest=largest_after(ctx["hold"], ctx["nav"], x["t"], b["usd"], drop_t=s if full else None, cut=None if full else (s, sn["gross"])))})
    a["line"] = "SWAP: sell %s %s at $%.2f (proceeds $%s after fees, %s), buy %s %s at limit $%.2f ($%s). Net cash %s$%s, fees $%.2f in all." % (
        fmt_sh(sn["shares"]), s, sn["limit"], money(sn["proceeds"]), sn["tax_note"], fmt_sh(b["shares"]), x["t"], x["limit"], money(b["usd"]),
        "+" if net >= 0 else "-", money(abs(net)), a["fees"])
    if not float(b["shares"]).is_integer():
        a["line"] += " " + FRACTION       # board cycle 1 (Rita): the swap line had dropped this note
    a["head"] = "Sell %s %s, buy %s %s with the money" % (fmt_sh(sn["shares"]), s, fmt_sh(b["shares"]), x["t"])
    return a


def hold_keep(t, ctx):
    k = ctx["keeps"][t]
    h = ctx["hold"].get(t) or {}
    pfk = (ctx["pf"].get("keeps") or {}).get(t) or {}
    a = {"type": "HOLD", "ticker": t, "shares": r2(h.get("qty"), 6), "usd": r2(h.get("value")), "decision": True, "target": k.get("target"), "review_by": k.get("by"),
         "chance_touch": k.get("chance_touch"), "chance_above_on_date": k.get("chance_above_on_date"),
         "portfolio": {"share": pfk.get("share") or r2(h.get("value", 0) / ctx["nav"], 4) if ctx["nav"] else None, "cap": pfk.get("cap"),
                       "bad_year": pfk.get("bad_as_held"), "bad_year_at_cap": pfk.get("bad_at_cap")}}
    hp = (ctx["holds"].get(t) or {})
    floor = next((l.get("price") for l in hp.get("levels") or [] if "Maximum-loss" in str(l.get("name"))), None)
    # board cycle 6 (Lena, I34): this chance is a random-walk formula (decide.py), not the Forecaster, and it has no live
    # record of its own, so it always carries that label, the figure with no assumed return, and the chance on the date
    extra = []
    if k.get("chance_touch_no_drift") is not None:
        extra.append("%d%% with no assumed return" % round(100 * k["chance_touch_no_drift"]))
    if k.get("chance_above_on_date") is not None:
        extra.append("%d%% to be above it on the date" % round(100 * k["chance_above_on_date"]))
    a["line"] = "HOLD %s: your decision. Target $%s by %s; a random-walk model gives %s to touch it first%s (a model estimate, not a scored forecast)." % (
        t, money(k.get("target")), k.get("by"), ("%d%%" % round(100 * k["chance_touch"])) if k.get("chance_touch") is not None else "no figure",
        (" (" + "; ".join(extra) + ")") if extra else "")
    if not LIVE_PROVEN:
        a["line"] += " (unproven live)"
    # board cycle 9 (I49): Ben's standing decision of 15 Nov 2026 shows the conviction holding's weight once, on PORTFOLIO;
    # the line here (also read by the answers) keeps only the alert that applies to it
    eff = []
    if floor:
        eff.append("the only alert is below $%s (your maximum-loss line); it reports the fact and asks nothing" % money(floor))
    a["effect"] = "Measured effect of keeping it: " + "; ".join(eff) + "." if eff else None
    return a


def hold_top(reason, ctx):
    return {"type": "HOLD", "ticker": None, "line": "HOLD: do nothing today. " + reason, "reason": reason}


def stale_feeds(health, now=None):
    """Which of STALE_FEEDS are stale, judged now from each file's own date with the health check's own rule and limits.
    Board cycle 12: the desk ran 13 minutes after the engine refreshed the books, but read the health verdict written
    before that refresh, so TODAY said 'data is stale' all day. health.json is used only when a file has no date."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import health as HC
        now = now or datetime.datetime.now(datetime.timezone.utc)
        out = []
        old = dict((d.get("id"), d) for d in (health or {}).get("data") or [])
        for item in HC.DATA:
            if item["id"] not in STALE_FEEDS:
                continue
            as_of = (rj(item["path"], {}) or {}).get("as_of")
            if as_of:
                if HC.judge_data(item, as_of, now).get("stale"):
                    out.append(item["name"])
            elif (old.get(item["id"]) or {}).get("stale"):
                out.append(item["name"])
        return out
    except Exception:
        return [d.get("name") or d.get("id") for d in (health or {}).get("data") or [] if d.get("stale") and (d.get("id") in STALE_FEEDS)]


def month_status(contrib, ledger, fx, today):
    """Has this month's planned money already been logged as a deposit? (Ben, 1 Dec 2026: it was planned a second time.)
    Counted from applied deposits less withdrawals this month; 80% of the plan is enough, because the broker's exchange rate
    and costs differ. Nothing is ever added by the date alone. None when there is no monthly plan."""
    c = contrib or {}
    if not c.get("amount") or str(c.get("frequency") or "monthly") != "monthly":
        return None
    huf = str(c.get("currency") or "HUF").upper() == "HUF"
    want = (float(c["amount"]) / fx if fx else None) if huf else float(c["amount"])
    month = [e for e in (ledger or {}).get("entries") or [] if e.get("status") == "applied" and not e.get("undone_by") and e.get("action") in ("deposit", "withdraw")
             and str(e.get("at") or "")[:7] == today.isoformat()[:7]]
    got = sum(float(e.get("usd") or 0) * (1 if e["action"] == "deposit" else -1) for e in month)
    days = [str(e["at"])[:10] for e in month if e["action"] == "deposit" and e.get("usd")]
    return {"added": bool(want and got >= 0.8 * want), "usd": r2(got), "on": max(days) if days else None, "expected_usd": r2(want),
            "note": "Counted from the deposits you logged this month (at least 80% of the plan, because exchange rates and costs differ)."}


def month_plan(ctx):
    # what to do with this month's money: nothing to plan once it is in the cash, because today's list already uses that cash
    if not ctx.get("monthly_usd") or (ctx.get("month") or {}).get("added"):
        return None
    return plan_amount(ctx["monthly_usd"], ctx)


def build_ctx(dec=None):
    dec = dec if dec is not None else rj("state/decisions.json", {}) or {}
    snap = rj("treasury/snapshot.json", {}) or {}
    fx = usd_huf(rj("state/fx.json", {}))
    contrib = rj("state/contribution.json", {}) or {}
    health = rj("state/health.json", {}) or {}
    fee_cfg = (dec.get("desk") or {}).get("fee") or {}
    global FEE_PCT, FEE_MIN, LIVE_PROVEN
    lf = (rj("state/partners/statement.json", {}) or {}).get("forecasts") or {}
    # proven live only after the Forecaster's fair test and 90-day report card (Ben, 11 Nov 2026, replaces the older count-only rule)
    LIVE_PROVEN = bool(((rj("state/forecasts.json", {}) or {}).get("score") or {}).get("proven_live"))
    # a fee of exactly 0 is a real setting, so only a missing value falls back to the default
    FEE_PCT = float(fee_cfg["pct"]) if fee_cfg.get("pct") is not None else FEE_PCT
    FEE_MIN = float(fee_cfg["min_usd"]) if fee_cfg.get("min_usd") is not None else FEE_MIN
    nav, cash = float(snap.get("nav") or 0), float(snap.get("cash") or 0)
    lim = ((dec.get("profile") or {}).get("limits")) or {}
    stale = stale_feeds(health)
    huf = float(contrib.get("amount") or 0) if str(contrib.get("currency") or "HUF").upper() == "HUF" else None
    # sectors, for diversification: the wide screen's rows and the engine's assets
    sector = dict((r.get("t"), r.get("sector")) for r in (rj("state/screen.json", {}) or {}).get("rows") or [] if r.get("t") and r.get("sector"))
    for t, a in ((rj("state/quant.json", {}) or {}).get("assets") or {}).items():
        if a.get("sector") and t not in sector:
            sector[t] = a.get("sector")
    sector = dict((t, fix_sector(t, s)) for t, s in sector.items())
    back = rj("state/backcheck.json", {}) or {}
    CONVICTION.clear()
    CONVICTION.update((dec.get("keeps") or {}).keys())
    split = PR.split(snap, dec.get("keeps") or {}, (lim or {}).get("side_cap"))
    # Ben's target split (16 Nov 2026) replaces the 45% cap (25% until 17 Nov 2026) once he has saved one: STOCKS may grow up to target + band,
    # and new money goes to the part furthest below target
    alloc = rj("state/allocation.json", {}) or {}
    if alloc.get("target") and alloc.get("actual"):
        tg, ac = alloc["target"], alloc["actual"]
        tot = float(ac.get("invested") or 0) + float(ac.get("cash") or 0)
        cap = (tg["stocks"] + float(tg.get("band") or 5)) / 100.0
        split = dict(split, side_cap=tg["stocks"] / 100.0, over=ac["pct"]["stocks"] > tg["stocks"] + float(tg.get("band") or 5),
                     side_share=ac["pct"]["stocks"] / 100.0, side_room_usd=round(max(0.0, cap * tot - float(ac["usd"]["stocks"])), 2), target=tg,
                     text="STOCKS are %.0f%% of the invested money against your %d%% target (band +-%d)." % (ac["pct"]["stocks"], tg["stocks"], int(tg.get("band") or 5)))
    return {"dec": dec, "cards": dec.get("cards") or [], "fct": (rj("state/forecasts.json", {}) or {}).get("targets") or {}, "track": rj("state/track.json", {}) or {},
            "hold": holding_map(snap), "nav": nav, "cash": cash, "limits": lim, "keeps": dec.get("keeps") or {}, "holds": dec.get("holds") or {},
            "trusted": TR.active(dec, datetime.datetime.now(datetime.timezone.utc).date()),
            "pf": dec.get("portfolio_first") or {}, "fx": fx, "stale": stale, "free_cash": max(0.0, cash - float(lim.get("min_cash") or 0.03) * nav),
            "month": month_status(contrib, rj("treasury/ledger.json", {}) or {}, fx, datetime.datetime.now(datetime.timezone.utc).date()),
            "monthly_huf": huf, "monthly_usd": (huf / fx) if huf and fx else None, "spy": dec.get("spy_price"),
            "today": datetime.datetime.now(datetime.timezone.utc).date(),
            "index_mu": float(((rj("state/quant.json", {}) or {}).get("opt") or {}).get("rf") or 0.04) + 0.05,
            "books_as_of": snap.get("as_of"), "desk_as_of": dec.get("as_of"), "sector": sector, "back": back, "split": split, "alloc": alloc,
            "fund_px": dict((t, (((rj("state/quant.json", {}) or {}).get("assets") or {}).get(t) or {}).get("last")) for t in ("IEF", "SPY")), "recent_buys": recent_buys(rj("treasury/ledger.json", {}) or {}), "feedback": pick_feedback(), "plans": dict((h.get("ticker"), h) for h in (rj("state/plans.json", {}) or {}).get("holdings") or [] if h.get("ticker") and not h.get("kept")),
            "held_sectors": sorted(set(sector.get(p.get("ticker")) for p in snap.get("positions") or [] if sector.get(p.get("ticker"))))}


def recent_buys(ledger):
    cut = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=BOUGHT_DAYS)).isoformat()
    return set(e["ticker"] for e in ledger.get("entries") or [] if e.get("action") == "buy" and e.get("status") == "applied"
               and e.get("ticker") and not e.get("undone_by") and str(e.get("at"))[:10] >= cut)


HELD_REF = re.compile(r"(?:\b[Ss][Ee][Ll][Ll] [\d.]+ |\b[Yy]our |\bhold \$[\d,.]+ of |^HOLD )([A-Z][A-Z.]{0,5})\b")
NOT_TICKERS = {"HUF", "USD", "EUR"}


def check_lines(acts, ctx):
    # every line is read back against the books before it is shown: naming a position you do not have removes the line
    kept, bad = [], []
    for a in acts:
        names = set(m.group(1) for m in HELD_REF.finditer(a.get("line") or "")) - NOT_TICKERS
        wrong = sorted(t for t in names if t not in ctx["hold"])
        if wrong:
            bad.append({"line": a.get("line"), "not_held": wrong})
        else:
            kept.append(a)
    return kept, bad


def number(acts):
    for i, a in enumerate(acts, 1):
        a["n"] = i
    return acts


def core_buy(usd, ctx):
    # core first (Ben, 10 Nov 2026): money no stock idea uses goes to the S&P 500 index fund; with a target split
    # (16 Nov 2026) it goes to the part furthest below target: IEF for BONDS, the S&P 500 fund for ETFs
    step = next((s for s in ((ctx.get("alloc") or {}).get("plan") or {}).get("steps") or [] if s.get("type") == "BUY" and s.get("ticker")), None)
    if step and step["ticker"] != "SPY" and (ctx.get("fund_px") or {}).get(step["ticker"]):
        return fund_buy(min(usd, step["usd"]), ctx, step["ticker"], float(ctx["fund_px"][step["ticker"]]), step["part"])
    px = float(ctx["spy"])
    sh = shares_for(usd - fee(usd), px)
    cost = round(sh * px, 2)
    if cost < MIN_ORDER:
        return None
    return {"type": "BUY", "ticker": "SPY", "core": True, "key": "CORE:SPY", "shares": sh, "limit": round(px, 2), "usd": cost,
            "huf": round(cost * ctx["fx"]) if ctx["fx"] else None, "fees": fee(cost), "pays_with": "free cash", "flags": ["index fund: no edge claimed"],
            "evidence": {"label": "benchmark", "text": "the S&P 500 index fund every idea is measured against"},
            "expected_usd": r2(cost * ctx.get("index_mu", 0.0861) - 2 * fee(cost)), "expected_note": "over a year at the engine's index assumption (%.1f%% a year), an estimate" % (100 * ctx.get("index_mu", 0.0861)),
            "line": "BUY %s SPY (S&P 500 index fund, the core) at limit $%.2f = $%s%s, fees $%.2f: core first, because no stock idea has proven itself on paper yet.%s" % (
                fmt_sh(sh), px, money(cost), (" (%s HUF)" % "{:,}".format(round(cost * ctx["fx"]))) if ctx["fx"] else "", fee(cost), "" if float(sh).is_integer() else " " + FRACTION)}


def fund_buy(usd, ctx, t, px, part):
    sh = shares_for(usd - fee(usd), px)
    cost = round(sh * px, 2)
    if cost < MIN_ORDER:
        return None
    return {"type": "BUY", "ticker": t, "core": True, "key": "ALLOC:" + t, "shares": sh, "limit": round(px, 2), "usd": cost,
            "huf": round(cost * ctx["fx"]) if ctx["fx"] else None, "fees": fee(cost), "pays_with": "free cash", "flags": ["fund: no edge claimed"],
            "line": "BUY %s %s (%s, the part furthest below your target split) at limit $%.2f = $%s, fees $%.2f.%s" % (
                fmt_sh(sh), t, "a US Treasury bond fund" if part == "bonds" else "a fund", px, money(cost), fee(cost), "" if float(sh).is_integer() else " " + FRACTION),
            "part": part}


def alloc_tickets(ctx, cash):
    """Order tickets for the target split (Ben, 16 Nov 2026): every plan step as a full action card with shares, limit, fees
    and tax, on the same action list (and so in the same phone message). Sales only if he allowed them; never a conviction
    holding. Returns (tickets, cash left)."""
    out, proceeds = [], 0.0
    steps = ((ctx.get("alloc") or {}).get("plan") or {}).get("steps") or []
    for s in steps:
        t = s.get("ticker")
        if s.get("type") != "SELL" or not t or t in ctx["keeps"] or t in (ctx.get("trusted") or ()) or t not in ctx["hold"]:
            continue
        h = ctx["hold"][t]
        if not h.get("price"):
            continue
        sn = sell_numbers(t, ctx, qty=min(h["qty"], s["usd"] / float(h["price"])))
        a = {"type": "SELL", "ticker": t, "key": "ALLOC:SELL:" + t, "alloc": True, "part": s.get("part"),
             "line": "SELL %s %s at limit $%.2f: proceeds $%s after $%.2f fees; %s. Toward your target split (%s is above target, sales allowed by you)." % (
                 fmt_sh(sn["shares"]), t, sn["limit"], money(sn["proceeds"]), sn["fees"], sn["tax_note"], str(s.get("part", "")).upper()),
             "head": "Sell %s %s toward your target split" % (fmt_sh(sn["shares"]), t)}
        a.update(dict((k, v) for k, v in sn.items() if k not in a))
        proceeds += sn["proceeds"]
        out.append(a)
    px_of = dict(ctx.get("fund_px") or {})
    if ctx.get("spy"):
        px_of["SPY"] = ctx["spy"]
    for s in steps:
        t = s.get("ticker")
        if s.get("type") != "BUY" or not t or not px_of.get(t):
            continue
        from_sale = "proceeds" in s.get("line", "")
        budget = proceeds if from_sale else cash
        if budget < MIN_ORDER:
            continue
        a = fund_buy(min(budget, s["usd"]), ctx, t, float(px_of[t]), s["part"])
        if not a:
            continue
        a["alloc"] = True
        if from_sale:
            a["key"] += ":PROCEEDS"
            a["pays_with"] = "the sale proceeds above"
            a["line"] = a["line"].replace("the part furthest below your target split", "toward your target split, paid with the sale above")
            proceeds -= a["usd"] + a["fees"]
        else:
            cash -= a["usd"] + a["fees"]
        out.append(a)
    return out, cash


REJECT_DAYS, LATER_DAYS = 14, 7


def pick_feedback(today_day=None):
    """Ben's Reject / Move-to-bottom buttons on the action list (17 Nov 2026), from answers/pick-*.json. The latest
    choice per ticker counts: "reject" hides it for 14 days, "later" moves it to the bottom for 7, "undo" clears both."""
    day = today_day or datetime.datetime.now(datetime.timezone.utc).date()
    out = {}
    for p in sorted(glob.glob(os.path.join(ROOT, "answers", "pick-*.json"))):
        try:
            f = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        t, ch = str(f.get("ticker") or "").upper(), f.get("choice")
        if f.get("kind") != "pick_feedback" or not t or ch not in ("reject", "later", "undo"):
            continue
        try:
            at = datetime.date.fromisoformat(str(f.get("at"))[:10])
        except Exception:
            continue
        if ch == "undo":
            out.pop(t, None)
        elif (day - at).days < (REJECT_DAYS if ch == "reject" else LATER_DAYS):
            out[t] = {"choice": ch, "on": at.isoformat()}
        else:
            out.pop(t, None)
    return out


def act_ticker(a):
    return (a.get("buy") or {}).get("ticker") or a.get("ticker")


def news_books(acts, ctx):
    """The ideas bought with the news side and without it, for the paper comparison (files.books); also each BUY's three drivers."""
    buys = [a["ticker"] for a in acts if a.get("type") == "BUY" and a.get("ticker")]
    for a in acts:
        if a.get("type") == "BUY" and NF and not a.get("drivers"):
            try:
                a["drivers"] = NF.drivers(a["ticker"])
            except Exception:
                a["drivers"] = []
    blocked = ctx.get("news_blocked") or []
    return {"with": buys, "without": (blocked + buys)[:max(1, len(buys))] if (blocked or buys) else [],
            "note": "Without = what the list would have bought had the news side not held any share back (the held-back shares take the first places)."}


def today(ctx):
    cands = candidates(ctx)
    fb = ctx.get("feedback") or {}
    for x in cands:
        if (fb.get(x["t"]) or {}).get("choice") == "reject":
            x["skip_reason"] = "you rejected it on %s (it can come back after %d days, or press Undo)" % (fb[x["t"]]["on"], REJECT_DAYS)
    good = sorted([x for x in cands if qualifies(x) and (fb.get(x["t"]) or {}).get("choice") != "reject"], key=rank)
    good = [x for x in good if (fb.get(x["t"]) or {}).get("choice") != "later"] + [x for x in good if (fb.get(x["t"]) or {}).get("choice") == "later"]
    acts, cash, used, sold = [], ctx["free_cash"], {}, set()
    # the news desk (21 Nov 2026): a share whose thesis news weakened in the last 7 days is held back; the "without" paper book ignores this
    ctx["news_blocked"] = []
    for x in good:
        nb = NF.news_block_for(x["t"]) if NF else None
        if nb:
            x["skip_reason"] = "the news side holds it back: " + nb
            ctx["news_blocked"].append(x["t"])
    good = [x for x in good if x["t"] not in ctx["news_blocked"]]
    for x in good:
        sp = ctx.get("split") or {}
        if sp.get("over"):
            x["skip_reason"] = "the side portion for stock ideas is full: " + sp.get("text", "")
            continue
        if sp.get("side_room_usd") is not None:
            x["cap"] = min(x["cap"], sp["side_room_usd"])
        if x["t"] in [act_ticker(a) for a in acts]:        # two cards for one share give one action (30 Nov 2026)
            x["skip_reason"] = "%s is already in this list through another card" % x["t"]
            continue
        if x.get("sector") and x["sector"] in used:
            x["skip_reason"] = "for diversification: %s is already in this list for %s" % (used[x["sector"]], x["sector"])
            continue
        # a holding is only sold to pay for an idea that beats the index fund
        # a holding already sold for an idea above is never sold again (29 Nov 2026: two swaps both sold all of ANT)
        a = swap_line(x, ctx) if (x["fund_sell"] and x["fund_sell"] not in sold and tier(x) == 1) else None
        if not a:
            ch = swap_choices(x, ctx, sold)
            a = swap_better(x, ch[0], ctx) if ch else None
        if a:
            sold.add(a["sell"]["ticker"])
        if not a and cash < MIN_ORDER:
            # Ben, 4 Nov 2026: an action needs its funding; without free cash or a sale it is not today's action
            x["skip_reason"] = ("no cash left: today's free cash goes to the actions above%s" if cash < ctx["free_cash"] else "no cash: free cash is $%.2f, under the $%d minimum order%s" % (max(0.0, cash), MIN_ORDER, "%s")) % ((
                "; it could be paid from your next monthly %s HUF" % "{:,.0f}".format(ctx["monthly_huf"])) if ctx.get("monthly_huf") else "")
            continue
        if not a:
            usd, pays = min(x["cap"], cash), "free cash"
            a = buy_line(x, usd, ctx, pays)
            if a and pays == "free cash":
                cash -= a["usd"] + a["fees"]
            if a and x["t"] in ctx["hold"]:
                a["line"] += " You already hold $%s of %s; this adds to it." % (money(ctx["hold"][x["t"]]["value"]), x["t"])
        if a and a["expected_usd"] is not None and a["expected_usd"] > 0:
            a["line"] += mix_note(x, ctx)
            acts.append(mark_tier(a, x))
            if x.get("sector"):
                used[x["sector"]] = x["t"]
    for c in ctx["cards"]:
        t = c.get("ticker")
        if c.get("kind") == "sell" and c.get("status") == "open" and t in ctx["hold"] and t not in ctx["keeps"]:
            sn = sell_numbers(t, ctx)
            a = {"type": "SELL", "ticker": t, "key": c.get("key"), "card": c.get("id"),
                 "line": "SELL %s %s at limit $%.2f: proceeds $%s after $%.2f fees; %s. It has lost more than your maximum loss." % (
                     fmt_sh(sn["shares"]), t, sn["limit"], money(sn["proceeds"]), sn["fees"], sn["tax_note"]),
                 "head": "Sell %s %s (below your maximum-loss line)" % (fmt_sh(sn["shares"]), t)}
            a.update(dict((k, v) for k, v in sn.items() if k not in a))
            acts.append(a)
    # Ben, 17 Nov 2026: consider selling on a reasonable upside. A holding (never a conviction holding) that has reached the
    # take-profit in its order plan gets a SELL line with its numbers; the proceeds become free cash for the next action
    for t in sorted(ctx.get("plans") or {}):
        a = take_profit_sale(t, ctx) if t not in [x.get("ticker") for x in acts if x["type"] == "SELL"] else None
        if a:
            acts.append(a)
            cash += a["proceeds"]
    if ((ctx.get("alloc") or {}).get("plan") or {}).get("steps") and not ctx["stale"]:
        tk, cash = alloc_tickets(ctx, cash)
        acts += tk
    elif not [a for a in acts if a["type"] in ("BUY", "SWAP")] and ctx.get("spy") and cash >= MIN_ORDER and not ctx["stale"]:
        a = core_buy(cash, ctx)
        if a:
            acts.append(a)
    acts, bad = check_lines(acts, ctx)
    ctx["self_check"] = bad
    if not acts:
        acts.append(hold_top(why_nothing(cands, ctx), ctx))
    # Ben, 17 Nov 2026: his conviction holding is no longer repeated under the action list (it stays on PORTFOLIO)
    rej = [a for a in acts if a["type"] in ("BUY", "SWAP", "SELL") and (fb.get(act_ticker(a)) or {}).get("choice") == "reject"]
    acts = [a for a in acts if a not in rej]
    later = [a for a in acts if a["type"] in ("BUY", "SWAP", "SELL") and (fb.get(act_ticker(a)) or {}).get("choice") == "later"]
    for a in later:
        a["later"] = fb[act_ticker(a)]["on"]
        a.setdefault("flags", []).append("moved to the bottom by you")
    acts = [a for a in acts if a not in later] + later
    if not acts:
        acts.append(hold_top(why_nothing(cands, ctx) + (" You rejected: %s." % ", ".join(sorted(set(act_ticker(a) for a in rej))) if rej else ""), ctx))
    # QUANT LAB runs Ben sent to the engine (16 Nov 2026): a note on the line for the same ticker, never a change to an order
    for x in (rj("state/qlab/inputs.json", {}) or {}).get("inputs") or []:
        for a in acts:
            if a.get("ticker") == x.get("ticker") and x.get("headline"):
                a["line"] = a.get("line", "") + " Quant lab (%s, %s, sent by you): %s" % (x.get("tool"), x.get("label"), x["headline"])
    return number(one_sale_each(acts)), cands


def take_profit_sale(t, ctx):
    """The SELL line of a holding (never a conviction holding) that reached its plan's take-profit, or None. Today's answer
    and "should I sell?" both use it, so they never disagree (1 Dec 2026)."""
    pl, h = (ctx.get("plans") or {}).get(t) or {}, ctx["hold"].get(t)
    tp = pl.get("take_profit")
    if not h or t in ctx["keeps"] or not tp or not h.get("price") or float(h["price"]) < float(tp):
        return None
    # board cycle 9 (I56): plans.py sets a holding's take-profit at price + 2 x (price - stop), so the price "reaches" it only
    # when it is at or below the stop. That is a loss, not a take-profit: no "take-profit reached" line then.
    if pl.get("stop") is not None and float(tp) <= float(pl["stop"]):
        return None
    sn = sell_numbers(t, ctx)
    a = {"type": "SELL", "ticker": t, "key": "TP:" + t, "take_profit": True, "flags": ["take-profit reached"],
         "line": "SELL %s %s at limit $%.2f: it reached the take-profit of $%.2f in its plan (%s). Proceeds $%s after $%.2f fees; %s." % (
             fmt_sh(sn["shares"]), t, sn["limit"], float(tp), pl.get("take_profit_why") or "the plan's target", money(sn["proceeds"]), sn["fees"], sn["tax_note"]),
         "head": "Sell %s %s: take-profit reached" % (fmt_sh(sn["shares"]), t)}
    a.update(dict((k, v) for k, v in sn.items() if k not in a))
    return a


def one_sale_each(acts):
    """A holding is sold once (29 Nov 2026). A plain sale (maximum loss, take-profit, the target split) wins over a swap of the
    same holding; of two plain sales the first stays."""
    plain = [a.get("ticker") for a in acts if a.get("type") == "SELL"]
    out, seen = [], set()
    for a in acts:
        t = a.get("ticker") if a.get("type") == "SELL" else (a.get("sell") or {}).get("ticker") if a.get("type") == "SWAP" else None
        if a.get("type") == "SWAP" and t in plain:
            continue
        if t and t in seen:
            continue
        if t:
            seen.add(t)
        out.append(a)
    return out


def swap_options(cands, acts, ctx, n=3):
    # every other clearly-better swap, best first, for "sell this, buy this instead". Each one is a different idea (30 Nov 2026:
    # one buy of TXN was shown three times, paid by ANT, TRGP and PFE): no share is bought twice and no holding is sold twice,
    # counting today's actions too
    bought = set(act_ticker(a) for a in acts if a["type"] in ("BUY", "SWAP"))
    sold = set(a["ticker"] if a["type"] == "SELL" else a["sell"]["ticker"] for a in acts if a["type"] in ("SELL", "SWAP"))
    out = []
    for x in cands:
        if x.get("skip_reason") or x["t"] in bought:
            continue
        for o in swap_choices(x, ctx, sold):
            a = swap_better(x, o, ctx)
            if a:
                out.append(a)
    out, bad = check_lines(sorted(out, key=lambda a: -a["margin"]), ctx)
    ctx["self_check"] = (ctx.get("self_check") or []) + bad
    best = []
    for a in out:
        if a["ticker"] not in bought and a["sell"]["ticker"] not in sold:
            bought.add(a["ticker"])
            sold.add(a["sell"]["ticker"])
            best.append(a)
    out = best[:n]
    for i, a in enumerate(out):
        a["n"], a["option"] = "ABC"[i], True
    return out


def verdicts_from(ctx):
    # the decision desk's one judge: a card is a BUY only if it is in today's action list; otherwise it carries the reason
    acts, cands = today(ctx)
    by_key = dict((a.get("key"), a) for a in acts if a["type"] in ("BUY", "SWAP", "SELL") and a.get("key"))
    cand = dict((x.get("key"), x) for x in cands if x.get("key"))
    # a share that is in today's answer through another card: its other cards point to that action (4 Nov 2026:
    # "DVN: ... not a buy now" next to "SWAP ... buy DVN" read as the app contradicting itself)
    named = {}
    for a in acts:
        if a["type"] in ("BUY", "SWAP", "SELL"):
            for t, how in ((a.get("ticker"), "sold" if a["type"] == "SELL" else "bought"), ((a.get("buy") or {}).get("ticker"), "bought"), ((a.get("sell") or {}).get("ticker"), "sold")):
                if t:
                    named.setdefault(t, (a["n"], how))
    out = {}
    for c in ctx["cards"]:
        k = c.get("key")
        if not k or c.get("status") not in ("open", None):
            continue
        a = by_key.get(k)
        if a:
            out[k] = {"buy": True, "n": a["n"], "type": a["type"], "line": a["line"], "expected_usd": a.get("expected_usd"), "index_usd": a.get("index_usd"),
                      "label": "ACTION %d IN TODAY'S ANSWER" % a["n"], "proof": ((cand.get(k) or {}).get("proof") or {}).get("text")}
            continue
        x = cand.get(k)
        why = (x.get("skip_reason") or reason(x)) if x else other_reason(c, ctx)
        out[k] = {"buy": False, "why": why, "label": label_for(c, why, ctx), "disagree": disagreement(c, why), "proof": ((x or {}).get("proof") or {}).get("text")}
        if c.get("ticker") in named:
            n, how = named[c["ticker"]]
            out[k].update(also=n, label=out[k]["label"] + " %s is %s in action %d of today's answer, for another reason." % (c["ticker"], how, n), disagree=None)
    return out


SOURCE = {"buy": "Value check (price under our fair value) says buy", "idea": None, "sell": "The maximum-loss rule says sell",
          "rebalance": "The house strategy says rebalance"}


def other_reason(c, ctx):
    t, k = c.get("ticker"), c.get("kind")
    if k == "sell" and t in ctx["keeps"]:
        return "your standing decision to keep %s (target and review date) overrides the maximum-loss rule" % t
    if k == "sell":
        return "the share is no longer in your books"
    if c.get("key") in ("CORE", "REBAL") or k == "rebalance":
        return "a house-strategy plan, tracked on paper; it is not weighed as today's trade"
    return "not a trade the action list weighs today"


def label_for(c, why, ctx):
    w = str(why or "")
    if w.startswith("PAPER ONLY"):
        return "PAPER ONLY: being tested, not advice to trade. " + w[len("PAPER ONLY: "):][:1].upper() + w[len("PAPER ONLY: ") + 1:] + "."
    if "fails its own test" in w or c.get("key") in ("CORE", "REBAL") or c.get("kind") == "rebalance":
        return "PAPER ONLY: being tested, not advice to trade."
    if "Waiting for the Forecaster" in w or "no forecast" in w:
        return "WATCHING: not an action. Becomes one if the Forecaster's numbers show it makes money after fees."
    if w.startswith("no cash"):
        return "REJECTED TODAY: " + w
    return "REJECTED TODAY: " + (w[0].lower() + w[1:] if w else "held back")


def disagreement(c, why):
    src = SOURCE.get(c.get("kind"))
    if not src and str(c.get("key") or "").startswith("SCORE:"):
        src = "The scorecard says buy"
    if not src and str(c.get("key") or "").startswith("RULE:"):
        src = "A rule signal says buy"
    return ("%s; held back because %s." % (src, str(why).rstrip("."))) if src else None


def _sh(x):
    return ("%.4f" % float(x)).rstrip("0").rstrip(".")


ALARM_RULE = "Price alerts, not orders: do not place a stop or take-profit order. If the maximum-loss alert rings, your rules raise a sell card; at the take-profit alert, review the position."


def short_alarm_only(bt=None):
    # cards B1 and B4 (Ben's yes): short plans keep only price alerts when holding beat the plan in both halves of history,
    # with at least 1,000 cases in each. Same test as plans.alarm_mode for the short rule; scorecard ideas use the short plan.
    bt = bt if bt is not None else (rj("state/plans_backtest.json", {}) or {})
    r = next((x for x in bt.get("rules") or [] if x.get("id") == "short"), None)
    hv = (r or {}).get("halves") or {}
    halves = (hv.get("before_2013") or {}, hv.get("from_2013") or {})
    return all((h.get("cases") or 0) >= 1000 and h.get("without_plan") is not None and h.get("with_plan") is not None and h["without_plan"] > h["with_plan"] for h in halves)


def alert_levels(a):
    return " Price alerts, not orders: maximum-loss $%.2f, take-profit $%.2f." % (a["stop"], a["take_profit"])


def short_line(a):
    # the order itself, short enough that the whole answer fits one phone screen (Ben's rule, 4 Nov 2026);
    # the full reasoning stays in THE DETAILS under it
    try:
        if a["type"] == "SELL":
            return a["line"]
        if a.get("core") and a.get("ticker") != "SPY":
            return "BUY %s %s (%s, the part furthest below your target split). Exit: none planned, held for the long term. Size $%.2f (%s HUF). Entry: limit $%.2f, from free cash." % (
                _sh(a["shares"]), a["ticker"], "BONDS" if a.get("part") == "bonds" else "ETFs", a["usd"], "{:,}".format(int(a.get("huf") or 0)), a["limit"])
        if a.get("core"):
            return "BUY %s SPY, the S&P 500 fund (core first). Exit: none planned, the core is held for the long term. Size $%.2f (%s HUF). Entry: limit $%.2f, from free cash." % (
                _sh(a["shares"]), a["usd"], "{:,}".format(int(a.get("huf") or 0)), a["limit"])
        ex = ""
        if a.get("stop") and a.get("take_profit"):
            ex = (alert_levels(a).strip() + " " if a.get("alerts_only") else "Exit first: stop $%.2f, take-profit $%.2f; " % (a["stop"], a["take_profit"])) + "size $%.2f%s; valid until %s." % (
                a["usd"], (" (%s HUF)" % "{:,}".format(int(a["huf"]))) if a.get("huf") else "", a.get("valid_until") or "the card's end")
        tail = ""
        if "fraction of a share" in (a.get("flags") or []):
            tail += " Fraction of a share: place it as a market order while the US market is open."
        if a.get("expected_usd") is not None and a.get("index_usd") is not None:
            tail += " Expected after fees (estimate) %s$%.2f, against %s$%.2f in the index fund." % ("-" if a["expected_usd"] < 0 else "+", abs(a["expected_usd"]), "-" if a["index_usd"] < 0 else "+", abs(a["index_usd"]))
        if a.get("approved"):
            tail += " You said yes to it on %s; it waits for you to place it." % a["approved"]
        if a["type"] == "SWAP":
            sl = a["sell"]
            return "SWAP %s for %s. %s Entry: sell %s %s at $%.2f, buy %s %s at limit $%.2f.%s" % (sl["ticker"], a["ticker"], ex, _sh(sl["shares"]), sl["ticker"], sl["limit"], _sh(a["shares"]), a["ticker"], a["limit"], tail)
        return "BUY %s %s. %s Entry: limit $%.2f, paid from %s.%s" % (_sh(a["shares"]), a["ticker"], ex, a["limit"], a.get("pays_with") or "free cash", tail)
    except Exception:
        return a["line"]


def final_answer(acts, cands=None):
    # the one answer at the top of TODAY, in the brief, the phone message and the answer to "what should I do today?"
    real = [a for a in acts if a["type"] in ("BUY", "SELL", "SWAP")]
    stand = [a["line"] for a in acts if a.get("decision") or (a["type"] == "HOLD" and a.get("ticker"))]
    if real:
        head = "DO THIS 1 THING" if len(real) == 1 else "DO THESE %d THINGS" % len(real)
        lines = []
        for i, a in enumerate(real, 1):
            fl = [f for f in a.get("flags") or [] if f in ("unproven signal", "unproven", "forecaster unproven live", "trails the index fund", "fraction of a share")]
            lines.append("%d. %s%s" % (i, short_line(a), (" [%s]" % ", ".join(fl)) if fl else ""))
        reason = None
    else:
        top = next((a for a in acts if a["type"] == "HOLD" and not a.get("ticker")), None)
        line = (top or {}).get("line") or "HOLD: do nothing today. No action qualifies."
        line = line.replace("HOLD: do nothing today. ", "").replace("HOLD: ", "")
        reason = line.split(". ")[0].rstrip(".") + "."
        head, lines = "DO NOTHING TODAY", []
    # an idea you said yes to that no longer qualifies: say so plainly, so it is not placed by mistake
    inside = set(a.get("key") for a in real)
    dropped = ["You said yes to %s on %s, but today it is not an action (%s): do not place it." % (x["t"], x["approved"], (x.get("skip_reason") or reason(x)).rstrip("."))
               for x in cands or [] if x.get("approved") and x.get("key") not in inside]
    text = head + "\n" + "\n".join(([reason] if not real else lines) + dropped)
    return {"headline": head, "reason": reason, "lines": lines, "dropped": dropped, "standing": stand, "text": text,
            "action_keys": [a.get("key") for a in real if a.get("key")], "action_tickers": sorted(set(t for a in real for t in (a.get("ticker"), (a.get("buy") or {}).get("ticker"), (a.get("sell") or {}).get("ticker")) if t))}


def as_open(cards):
    # the desk calls this with fresh ideas, which have no status yet: judge them as open cards
    return [dict(c, status=c.get("status") or "open") for c in cards]


def verdicts(cards, keeps=None, limits=None, fee_pct=None, fee_min=None, trust_log=None):
    return verdicts_from(build_ctx({"cards": as_open(cards), "keeps": keeps or {}, "trust_log": trust_log or [], "profile": {"limits": limits or {}},
                                    "desk": {"fee": {"pct": fee_pct, "min_usd": fee_min}}}))


def why_nothing(cands, ctx):
    if ctx["stale"]:
        return "Data is stale (%s), so every buy waits until it updates." % ", ".join(ctx["stale"])
    if not cands:
        return "There is no open idea card, so nothing beats what you hold or the index fund after fees."
    sp = ctx.get("split") or {}
    if sp.get("over"):
        # core first (Ben, 10 Nov 2026, kept on 15 Nov): one sentence, the real reason
        cash = float(ctx.get("free_cash") or 0)
        return "Stock ideas already use %.0f%% of the portfolio against your %.0f%% cap, so new money goes to the S&P 500 fund (core first)%s." % (
            100 * sp.get("side_share", 0), 100 * sp.get("side_cap", PR.SIDE_CAP), (", and $%.0f of free cash is under the $%d minimum order, so it waits" % (cash, MIN_ORDER)) if cash < MIN_ORDER else "")
    if any(str((x.get("held_back") or [""])[0]).startswith("PAPER ONLY") for x in cands):
        # paper first and core first (10 Nov 2026): one sentence, the real reason
        cash = float(ctx.get("free_cash") or 0)
        money_part = ("and $%.0f of free cash is under the $%d minimum order, so it waits; new money goes to the S&P 500 fund (core first)" % (cash, MIN_ORDER)
                      if cash < MIN_ORDER else "so new money goes to the S&P 500 fund (core first)")
        return "No stock idea has proven itself on paper yet (each signal needs %d paper ideas at the three-month mark that beat the S&P 500 fund after fees), %s." % (PR.PAPER_MIN, money_part)
    # the real reason when money is what is missing (23 Nov 2026): never "no idea makes money" next to ideas that are expected to
    waiting = sorted([x for x in cands if (x.get("edge") or 0) > 0 and "no cash" in str((x.get("held_back") or [""])[0])], key=lambda x: -x["edge"])
    if waiting:
        return "No free cash ($%.2f), so nothing can be paid for today. Waiting for your next money (expected result after fees, an estimate): %s." % (
            float(ctx.get("free_cash") or 0), ", ".join("%s %+.1f%%" % (x["t"], 100 * x["edge"]) for x in waiting[:3]))
    parts = ["%s: %s" % (x["t"], reason(x)) for x in cands[:6]]
    return "No idea is expected to make money after fees. " + "; ".join(parts) + "."


def plan_amount(usd, ctx, label=None):
    # spread an amount of new money over the ideas that qualify, best expected result first, each at most what the risk
    # profile allows for one idea; whatever is left goes to the index fund, the yardstick everything is measured against
    cands = candidates(ctx)
    good = sorted([x for x in cands if qualifies(x)], key=rank)
    acts, left, used = [], usd, set()
    for x in good:
        if x.get("sector") and x["sector"] in used:
            continue
        put = min(x["cap"], left)
        if put < max(MIN_ORDER, x["limit"] if x["limit"] < 1000 else MIN_ORDER):
            continue
        a = buy_line(x, put, ctx, "the new money")
        if a and a["expected_usd"] is not None and a["expected_usd"] > 0:
            a["line"] += mix_note(x, ctx)
            acts.append(mark_tier(a, x))
            used.add(x.get("sector"))
            left -= a["usd"] + a["fees"]
    whole = not acts
    if left >= MIN_ORDER and ctx.get("spy"):
        sh = shares_for(left - fee(left), float(ctx["spy"]))
        cost = round(sh * float(ctx["spy"]), 2)
        if cost > 0:
            acts.append({"type": "BUY", "ticker": "SPY", "shares": sh, "limit": round(float(ctx["spy"]), 2), "usd": cost, "huf": round(cost * ctx["fx"]) if ctx["fx"] else None,
                         "fees": fee(cost), "pays_with": "the rest of the new money", "flags": ["index fund: no edge claimed"], "evidence": {"label": "benchmark", "text": "the S&P 500 index fund every idea is measured against"},
                         "expected_usd": r2(cost * ctx.get("index_mu", 0.0861) - 2 * fee(cost)), "expected_note": "over a year at the engine's index assumption (%.1f%% a year)" % (100 * ctx.get("index_mu", 0.0861)),
                         "portfolio": {"largest": largest_after(ctx["hold"], ctx["nav"], "SPY", cost, extra_cash=usd)},
                         "line": "BUY %s SPY (S&P 500 index fund) at limit $%.2f = $%s%s, fees $%.2f: %s.%s" % (fmt_sh(sh), float(ctx["spy"]), money(cost), (" (%s HUF)" % "{:,}".format(round(cost * ctx["fx"]))) if ctx["fx"] else "", fee(cost),
                                                                                                                  "the whole amount, because no idea beats the index fund" if whole else "the rest of the money, where no further idea beats the index fund",
                                                                                                                  "" if float(sh).is_integer() else " " + FRACTION)})
            if whole:
                best = sorted([x for x in cands if x["edge"] is not None and not x["held_back"]], key=lambda x: -(x["edge"] - x["index_edge"]))[:2]
                if best:
                    acts[-1]["disagree"] = []
                    acts[-1]["closest"] = ["%s: %s" % (x["t"], x["vs_index"]) for x in best]
            left -= cost + fee(cost)
    if not acts:
        acts.append(hold_top(why_nothing(cands, ctx) + " Keep the money as cash.", ctx))
    elif left > 0.5:
        acts.append({"type": "HOLD", "ticker": None, "usd": round(left, 2), "line": "HOLD the remaining $%s as cash (under the $100 smallest order)." % money(left)})
    return number(acts)


def should_sell(t, ctx):
    t = t.upper()
    if t not in ctx["hold"]:
        return number([{"type": "HOLD", "ticker": t, "line": "You do not hold %s, so there is nothing to sell." % t}])
    if t in ctx["keeps"]:
        return number([hold_keep(t, ctx)])
    a = take_profit_sale(t, ctx)
    if a:
        return number([a])
    sn = sell_numbers(t, ctx)
    swaps = [swap_line(x, ctx) for x in candidates(ctx) if qualifies(x) and x["fund_sell"] == t]
    swaps = [s for s in swaps if s]
    if not swaps:
        for x in candidates(ctx):
            ch = [o for o in swap_choices(x, ctx) if o["sell"] == t]
            swaps += [s for s in [swap_better(x, ch[0], ctx) if ch else None] if s]
    if swaps:
        return number(sorted(swaps, key=lambda a: -(a["expected_usd"] or 0))[:1])
    hp = ctx["holds"].get(t) or {}
    floor = next((l.get("price") for l in hp.get("levels") or [] if "Maximum-loss" in str(l.get("name"))), None)
    sfc = fct_for(ctx["fct"], t) or {}
    if floor and sn["limit"] <= float(floor):
        a = {"type": "SELL", "ticker": t, "line": "SELL %s %s at limit $%.2f: proceeds $%s after $%.2f fees; %s. It is below your maximum-loss line ($%s)." % (
            fmt_sh(sn["shares"]), t, sn["limit"], money(sn["proceeds"]), sn["fees"], sn["tax_note"], money(floor))}
        a.update(sn)
        a["portfolio"] = {"largest": largest_after(ctx["hold"], ctx["nav"], drop_t=t)}
        return number([a])
    beat = sfc.get("beat_index")
    tr = (ctx.get("trusted") or {}).get(t)
    # an idea Ben backs (1 Dec 2026) is not sold for another idea; the forecast below is still shown as it is
    why = ("you back this idea until %s, so it is not sold to pay for another idea. Your maximum-loss line%s and its take-profit still apply." % (
        tr["until"], (" ($%s)" % money(floor)) if floor else "")) if tr else "no idea is expected to do clearly better than it after the costs of switching%s, and it is above your maximum-loss line%s. Selling would cost $%.2f in fees%s." % (
        (" (and you bought it in the last %d days)" % BOUGHT_DAYS) if t in (ctx.get("recent_buys") or ()) else "", (" ($%s)" % money(floor)) if floor else "", sn["fees"], (" and about $%.2f tax" % sn["tax"]) if sn["tax"] else "")
    if beat is not None:
        why += " The Forecaster gives it %d%% to beat the index fund over %s." % (round(100 * beat), sfc.get("beat_over"))
    return number([{"type": "HOLD", "ticker": t, "line": "HOLD %s: %s" % (t, why[0].upper() + why[1:]), "if_sold": sn,
                    "portfolio": {"largest": largest_after(ctx["hold"], ctx["nav"], drop_t=t), "bad_year_if_sold": ((ctx["pf"].get("sells") or {}).get(t))}}])


STOP = {"NOW", "IT", "ON", "ALL", "A", "I", "SO", "ARE", "BE", "DO", "OR", "AND", "FOR", "THE", "BUY", "SELL", "HOW", "MUCH", "WITH", "WHAT", "USD", "HUF", "FT", "RN"}


def ticker_in(s, ctx):
    # a share named in the question: one the desk or the books know, or any word written in capitals
    known = set(ctx["hold"]) | set(c.get("ticker") for c in ctx["cards"] if c.get("ticker")) | set(ctx["fct"] or {})
    for w in re.findall(r"[A-Za-z.]{1,6}", s):
        if w.upper() in STOP:
            continue
        if w.upper() in known or (w.isupper() and len(w) >= 2):
            return w.upper()
    return None


def parse(q, ctx):
    s = (q or "").strip()
    m = re.search(r"sell\s+([A-Za-z.]{1,6})\b", s, re.I)
    if m:
        return ("sell", m.group(1).upper())
    # "buy MRK at 152" names a price, not an amount
    price = None
    pm = re.search(r"(?:\bat\b|@)\s*\$?\s*(\d+(?:[.,]\d+)?)", s, re.I)
    if pm:
        price = float(pm.group(1).replace(",", "."))
        s = s[:pm.start()] + s[pm.end():]
    t = ticker_in(s, ctx)
    if t and re.search(r"\b(buy|how much|add|put)\b", s, re.I):
        amt = parse_amount(s, ctx)
        return ("buy", (t, amt[1] if amt[0] == "amount" else None, price))
    return parse_amount(s, ctx)


def parse_amount(s, ctx):
    m = re.search(r"([$])?\s*([0-9][0-9 ,.]*)\s*(k\b)?\s*(huf|ft|forint|usd|dollars?|\$)?", s, re.I)
    if m and re.search(r"\d", m.group(2)):
        raw = m.group(2).strip().replace(" ", "")
        raw = raw.replace(",", "") if re.match(r"^\d{1,3}(,\d{3})+(\.\d+)?$", raw) else raw.replace(".", "").replace(",", ".") if re.match(r"^\d{1,3}(\.\d{3})+(,\d+)?$", raw) else raw.replace(",", ".")
        try:
            v = float(raw)
        except ValueError:
            return ("today", None)
        if m.group(3):
            v *= 1000
        cur = (m.group(4) or "").lower()
        if m.group(1) or cur in ("usd", "dollar", "dollars", "$"):
            return ("amount", v)
        if cur in ("huf", "ft", "forint") or v >= 20000:
            return ("amount", v / ctx["fx"] if ctx["fx"] else None)
        return ("amount", v)
    return ("today", None)


def buy_one(t, usd, ctx, price=None):
    # "How much T should I buy?" / "Should I buy T for $X?": that idea's numbers, at what the risk profile allows unless
    # an amount is given; an amount above the limit is shown as asked, with the warning in one line
    x = next((c for c in candidates(ctx) if c["t"] == t), None)
    if not x:
        why = "%s has no open idea card, so your system has no order plan (limit, stop, take-profit) for it." % t
        if t in ctx["hold"]:
            why += " You hold it; ask \"Should I sell %s?\" for its numbers." % t
        return number([hold_top(why, ctx)])
    named = (" You named $%.2f, %.1f%% %s the plan's limit of $%.2f." % (price, abs(100 * (price / x["limit"] - 1)), "above" if price > x["limit"] else "below", x["limit"])) if price else ""
    if not qualifies(x):
        a = dict(hold_top("Do not buy %s now: %s." % (t, reason(x)), ctx), ticker=t, evidence=x["evidence"], forecast=x["fc"], disagree=x["disagree"])
        a["line"] = "HOLD: do not buy %s now. %s.%s" % (t, reason(x)[0].upper() + reason(x)[1:], named)
        return number([a])
    if usd is None:
        usd = min(x["cap"], ctx["free_cash"]) if ctx["free_cash"] >= MIN_ORDER else x["cap"]
        pays = "free cash" if ctx["free_cash"] >= MIN_ORDER and usd <= ctx["free_cash"] else "new money"
    else:
        pays = "free cash" if usd <= ctx["free_cash"] else "new money"
    a = buy_line(x, usd, ctx, pays)
    if not a:
        return number([hold_top("The amount is too small for one share of %s at $%.2f." % (t, x["limit"]), ctx)])
    if (a.get("expected_usd") or 0) <= 0:
        h = hold_top("Do not buy %s now: the fees take its expected gain at this size (expected %s$%s after fees)." % (t, "+" if (a.get("expected_usd") or 0) >= 0 else "-", money(abs(a.get("expected_usd") or 0))), ctx)
        h["line"] = "HOLD: do not buy %s now. The fees take its expected gain at this size.%s" % (t, named)
        return number([dict(h, ticker=t, evidence=x["evidence"], forecast=x["fc"])])
    mark_tier(a, x)
    a["line"] += named
    if usd > x["cap"] + 0.01:
        a["flags"].append("above your limit")
        a["line"] += " Warning: your risk profile allows at most $%s in this idea; this is $%s." % (money(x["cap"]), money(a["usd"]))
    return number([a])


def answer(q, ctx):
    kind, val = parse(q, ctx)
    if kind == "buy":
        acts, head = buy_one(val[0], val[1], ctx, val[2] if len(val) > 2 else None), "Should I buy %s?" % val[0]
    elif kind == "sell":
        acts, head = should_sell(val, ctx), "Should I sell %s?" % val
    elif kind == "amount" and val:
        acts = plan_amount(val, ctx)
        head = "What to do with $%s%s now" % (money(val), (" (%s HUF)" % "{:,.0f}".format(val * ctx["fx"])) if ctx["fx"] else "")
    else:
        acts, head = today(ctx)[0], "What to do right now"
    return {"q": q, "kind": kind, "head": head, "actions": acts}


def text(ans):
    lines = [ans["head"] + ("" if ans["head"].endswith("?") else ":")]
    for a in ans["actions"]:
        lines.append("%d. %s" % (a["n"], a["line"]))
        extra = []
        fc = a.get("forecast") or {}
        if fc.get("tp_first") is not None:
            extra.append(("Base rate (the Forecaster is unproven live): " if fc.get("unproven_live") else "Forecaster: ") + "%d%% take-profit first, %d%% stop first by %s" % (round(100 * fc["tp_first"]), round(100 * (fc.get("stop_first") or 0)), fc.get("due")))
        if a.get("expected_usd") is not None and a.get("if_take_profit") is not None:
            extra.append("expected after fees %s$%s, the same money in the index fund %s$%s (at take-profit %s, at stop %s)" % (
                "+" if a["expected_usd"] >= 0 else "-", money(abs(a["expected_usd"])), "+" if (a.get("index_usd") or 0) >= 0 else "-", money(abs(a.get("index_usd") or 0)),
                money(a.get("if_take_profit")), money(a.get("if_stop"))))
        elif a.get("expected_usd") is not None:
            extra.append("expected after fees %s$%s %s" % ("+" if a["expected_usd"] >= 0 else "-", money(abs(a["expected_usd"])), a.get("expected_note") or ""))
        p = a.get("portfolio") or {}
        if p.get("largest"):
            extra.append("largest holding after: %s %d%%" % (p["largest"]["t"], round(100 * p["largest"]["share"])))
        if p.get("bad_year") is not None and p.get("bad_year_now") is not None:
            extra.append("bad year %.1f%% (now %.1f%%)" % (100 * p["bad_year"], 100 * (p.get("bad_year_now") or 0)))
        if a.get("why_better"):
            extra.append("why: " + a["why_better"])
        if a.get("evidence"):
            extra.append(a["evidence"]["text"])
        if a.get("disagree"):
            extra.append("disagreement: " + "; ".join(a["disagree"]))
        if a.get("effect"):
            extra.append(a["effect"])
        if a.get("closest"):
            extra.append("Closest ideas: " + "; ".join(a["closest"]))
        if extra:
            extra = [x.strip().rstrip(".") for x in extra if x and x.strip()]
            lines.append("   " + ". ".join(x[0].upper() + x[1:] for x in extra) + ".")
    lines.append(FOOT)
    return "\n".join(lines)


def method_text(index_mu):
    return (__doc__.split("\n\n")[1].replace("\n", " ") + " The index fund is assumed to earn the safe rate plus 5%% a year (%.1f%% now), the engine's own"
            " assumption. Shares are whole where the money buys at least one. Tax is an estimate at 15%% of the gain." % (100 * index_mu))


def run(now=None, dec=None, spy_price=None):
    ctx = build_ctx(dec)
    if spy_price:
        ctx["spy"] = spy_price
    acts, cands = today(ctx)
    sells = dict((t, should_sell(t, ctx)) for t in sorted(ctx["hold"]))
    prev = (rj("state/actions.json", {}) or {}).get("final") or {}
    prev_final = prev.get("text")
    fin = final_answer(acts, cands)
    # a buy or swap that was on the list and is gone now is said plainly (board issue I23, 11 Nov 2026: a withdrawn swap
    # went unannounced and only one leg of it was placed)
    gone = [k for k in prev.get("action_keys") or [] if k not in fin["action_keys"]]
    cards = dict((c.get("key"), c) for c in ctx["cards"])
    wd = []
    for k in gone:
        c = cards.get(k) or {}
        if c.get("status") in ("done", "approved"):
            continue
        t = c.get("ticker") or str(k).split(":")[-1]
        wd.append("Withdrawn: the earlier idea for %s is no longer an action (%s). If you already placed part of it, log what you did." % (t, str(c.get("closed_why") or "the numbers behind it changed").rstrip(".")))
    fin["withdrawn"] = wd or [x for x in prev.get("withdrawn") or [] if prev_final == fin["text"]]
    if wd:
        fin["text"] += "\n" + "\n".join(wd)
        try:
            d = os.path.join(ROOT, "outbox", "queue")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "%s-withdrawn.json" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")), "w", encoding="utf-8") as f:
                json.dump({"title": "Market Council: an idea was withdrawn", "message": "An idea from the earlier list is no longer an action. If you placed part of it, open TODAY and log what you did.",
                           "click": "https://benipkun.github.io/market-council/#today", "tags": ["warning"]}, f, indent=1)
        except Exception:
            pass
    if fin["text"] != prev_final:
        try:
            d = os.path.join(ROOT, "outbox", "queue")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "%s-today.json" % datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")), "w", encoding="utf-8") as f:
                json.dump({"title": "Market Council: " + fin["headline"], "message": fin["text"][:900], "click": "https://benipkun.github.io/market-council/#today", "tags": ["memo"]}, f, indent=1)
                f.write("\n")
            fin["sent"] = True
        except Exception:
            pass
    out = {"final": fin, "as_of": now or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "books_as_of": ctx["books_as_of"], "desk_as_of": ctx["desk_as_of"],
           "actions": acts, "swap_options": swap_options(cands, acts, ctx), "sell_answers": sells, "stale": ctx["stale"],
           "proof": {"signals": PR.table(ctx.get("back"), ctx["track"]), "split": ctx.get("split"), "paper_min": PR.PAPER_MIN, "mark": "three months",
                     "rule": "Every signal is tested on paper: it counts as proven once %d of its paper ideas have reached the three-month mark and, on average, beat the S&P 500 fund after fees. Until then its ideas can still be actions, labelled UNPROVEN SIGNAL with these numbers (Ben, 15 Nov 2026). Core first: money no proven idea uses goes to the S&P 500 fund; stock ideas are capped at %.0f%% of the portfolio; UBER is a declared conviction bet with its own target and review date." % (PR.PAPER_MIN, 100 * (ctx.get("split") or {}).get("side_cap", PR.SIDE_CAP))},
           "self_check": {"rule": "every line that calls a share yours, sells it or holds it is read back against your books; a line that fails is not shown",
                          "removed": ctx.get("self_check") or []},
           "monthly_answer": month_plan(ctx), "month": ctx.get("month"),
           "inputs": {"cash": r2(ctx["cash"]), "free_cash": r2(ctx["free_cash"]), "nav": r2(ctx["nav"]), "usd_huf": r2(ctx["fx"], 4), "monthly_huf": ctx["monthly_huf"],
                      "monthly_usd": r2(ctx["monthly_usd"]), "fee_pct": FEE_PCT, "fee_min_usd": FEE_MIN, "min_order": MIN_ORDER, "tax_rate": TAX_RATE,
                      "stock_cap": ctx["limits"].get("stock_cap"), "min_cash": ctx["limits"].get("min_cash"), "spy": ctx["spy"], "keeps": sorted(ctx["keeps"]),
                      "index_mu": r2(ctx["index_mu"], 4)},
           "candidates": [dict((k, v) for k, v in x.items()) for x in cands],
           "news_books": news_books(acts, ctx),
           "method": method_text(ctx["index_mu"]),
           "foot": FOOT}
    with open(os.path.join(ROOT, "state", "actions.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    return out


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "ask":
        c = build_ctx()
        c["spy"] = c["spy"] or (rj("state/actions.json", {}) or {}).get("inputs", {}).get("spy")
        print(text(answer(" ".join(sys.argv[2:]), c)))
    else:
        o = run()
        print(text({"head": "What to do right now", "actions": o["actions"]}))
