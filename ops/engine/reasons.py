"""Reasons for and against every idea (Ben, 1 Dec 2026: "it list reasons for and againts it to help make my decision that
can go for all the ideas"). Plain code, standard library only, no Claude call: it only sorts what the records already hold.

For each share held, backed, on an open idea card, in Ben's own theses, on the scorecard or with a company file:
  for / against  a check that passed or failed, a forecast that leans one way, insider trades, news marked by the news desk,
                 the committee's notes and decision, a red flag, a card's own reasons. Each with its source and date.
  missing        what could not be checked. Unknown counts on neither side.
Ben's own claim is shown as his idea, never counted as evidence. There is no score and no verdict, and no order, size or
action reads this file. A conviction holding (keeps) is left out completely, and so is any text that names one.
Writes state/reasons.json.
"""
import datetime
import glob
import json
import math
import os
import re

ROOT = os.environ.get("MC_ROOT", ".")
LEAN, MIN_CASES = 0.05, 20
MEMO = "committee notes, written by Claude; a price in them can be older than their date"
METHOD = ("Plain code (ops/engine/reasons.py) sorts what the records already hold; it does not judge whether a note or a headline is right. A check that passed is a reason for, a failed one is a reason against, and an "
          "unknown one counts on neither side. The forecast counts only at 55% or more, or 45% or less, with at least 20 past cases. The lists are not a score: one "
          "strong reason can outweigh several weak ones, and reasons can overlap. Your own idea is shown, but it is not counted as evidence. Conviction holdings are left out.")


def rj(rel, default=None):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def day(s):
    return str(s or "")[:10] or None


def rows(x):
    return [r for r in x if isinstance(r, dict)] if isinstance(x, list) else []


def obj(x):
    return x if isinstance(x, dict) else {}


def num(x):
    try:
        x = float(x)
        return x if math.isfinite(x) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def named(xs, key="ticker"):
    """Only the records whose ticker is text: anything else cannot be a share."""
    return [r for r in rows(xs) if isinstance(r.get(key), str) and r[key]]


def memo_day(source):
    m = re.search(r"\d{4}-\d\d-\d\d", str(source or ""))
    return m.group(0) if m else None


def build(src, today):
    # every record is checked for its type: one bad record is left out, and the rest of the list is still built
    dec, files = obj(src.get("decisions")), dict((t, obj(x)) for t, x in obj(src.get("files")).items())
    memos = dict((t, obj(x)) for t, x in obj(src.get("memos")).items())
    keeps = set(k for k in obj(dec.get("keeps")) if k.strip())
    # a conviction holding is recognised by its ticker and by the first word of its company name (one- and two-letter
    # tickers only in capitals, so "A" never matches the word "a")
    words = [k for k in keeps if len(k) > 2] + [w for k in keeps for w in re.findall(r"\w+", str(files.get(k, {}).get("name") or ""))[:1] if len(w) > 3]
    parts = (["(?i:%s)" % "|".join(re.escape(w) for w in sorted(words))] if words else []) + [re.escape(k) for k in sorted(keeps) if len(k) <= 2]
    names = re.compile(r"\b(?:%s)\b" % "|".join(parts)) if parts else None
    items = {}
    pos = dict((p.get("ticker"), p) for p in named(obj(src.get("snapshot")).get("positions")))

    def clean(text):
        text = text.strip() if isinstance(text, str) else ""
        return "" if names and names.search(text) else text

    def item(t):
        if not isinstance(t, str) or not t or t in keeps:
            return None
        if t not in items:
            p = pos.get(t) or {}
            items[t] = {"ticker": t, "mine": False, "idea": "", "price": p.get("last_price"), "price_as_of": p.get("price_as_of"), "for": [], "against": [],
                        "missing": [], "note": "ANT is Anthropic, the company that makes Claude, so treat Claude's notes on it with extra care." if t == "ANT" else ""}
        return items[t]

    def put(t, side, kind, text, source, as_of, url=None):
        x, text, source = item(t), clean(text), clean(source)
        if x is None or not text or not source or text in [r["text"] for r in x["for"] + x["against"]]:
            return
        r = {"text": text[:600] + ("..." if len(text) > 600 else ""), "source": source, "as_of": as_of or "date not given", "kind": kind}
        if clean(url).startswith("https://"):
            r["url"] = url
        x[side].append(r)

    def lack(t, text):
        x = item(t)
        if x is not None and clean(text) and text not in x["missing"]:
            x["missing"].append(text)

    # which ideas: his own first (backed ideas, theses, own picks), then everything else
    for r in named(dec.get("trust_log")):
        x = item(r.get("ticker")) if r.get("status") == "active" and str(today) < str(r.get("until")) else None
        if x:
            x.update(mine=True, idea=clean(r.get("note")))
    for th in named(obj(src.get("theses")).get("theses")):
        x = item(th.get("ticker"))
        if x:
            x.update(mine=True, idea=x["idea"] or clean(th.get("idea")))
            for f in rows(th.get("red_flags")):
                put(th["ticker"], "against", "news", f.get("headline"), f.get("source") or "thesis log", day(f.get("date")))
    for p in named(obj(obj(src.get("results")).get("own")).get("positions")):
        x = item(p.get("ticker")) if not p.get("closed") else None
        if x:
            x["mine"] = True
    for t in pos:
        item(t)

    # the scorecard's checks; a card's own checks when the share is not on the scorecard
    checks = dict((r.get("t"), rows(r.get("checks"))) for r in named(obj(obj(src.get("strategy")).get("edge")).get("rows"), "t"))
    cards = [c for c in named(dec.get("cards")) if c.get("ticker") and c.get("status") in ("open", "approved") and c.get("kind") in ("idea", "buy")]
    for c in cards:
        if not checks.get(c["ticker"]) and str(c.get("key") or "").startswith("SCORE:"):
            checks[c["ticker"]] = rows(c.get("checks"))
    for t, cs in checks.items():
        for c in cs:
            # a failed check's name says the opposite of what was found ("Insiders bought more than they sold"), so the result comes first
            text = "%s: %s. Reading: %s" % ("Passed" if c.get("pass") else "Did not pass", c.get("name"), c.get("reading") or c.get("detail") or "not given")
            if c.get("pass") is True or c.get("pass") is False:
                put(t, "for" if c["pass"] else "against", "check", text, "scorecard check", c.get("as_of") or "date not given")
            else:
                lack(t, "Check not known: %s" % c.get("name"))
    for c in cards:
        item(c["ticker"])
        for side, key in (("for", "why"), ("against", "against")):
            for s in [c[key]] if isinstance(c.get(key), str) else c[key] if isinstance(c.get(key), list) else []:
                if not re.match(r"(Passes|Not passed|Not known|Unknown):", str(s)):          # those repeat the checks above
                    put(c["ticker"], side, "card", s, "idea card: %s" % (c.get("source") or "desk"), day(c.get("refreshed") or c.get("created")))

    for t, a in sorted(files.items()):
        if item(t) is None:
            continue
        b, w = obj(a.get("bull")), obj(a.get("bear"))
        memo = obj(memos.get(t, {}).get("memo"))
        if b.get("text") and b.get("text") == memo.get("moat") and not memo.get("bull"):      # files.py repeats the moat note when there is no case for it
            lack(t, "The committee notes give no case for it")
        else:
            put(t, "for", "notes", b.get("text"), MEMO, memo_day(b.get("source")) or "date not given")
        for r in rows(w.get("items")):
            if "pack: position" in "%s %s" % (r.get("risk"), r.get("would_show_as")):
                lack(t, "A committee note on your own position was left out: its figures can be out of date")
                continue
            put(t, "against", "notes", ("%s: %s" % (r.get("risk"), r.get("would_show_as"))) if r.get("would_show_as") else r.get("risk"), MEMO,
                memo_day(w.get("source")) or "date not given")
        for side, word in (("for", "strengthens"), ("against", "weakens")):
            for n in sorted([n for n in rows(a.get("news")) if n.get("thesis") == word], key=lambda n: str(n.get("first_seen")), reverse=True)[:3]:
                put(t, side, "news", n.get("title"), "news headline, sorted by rule", day(n.get("first_seen")), n.get("url"))

    fc = obj(src.get("forecasts"))
    for t in sorted(items):
        # a price in the committee notes that is 5% or more away from the latest saved price is named, so nobody reads it as today's
        for k in rows(obj(memos.get(t, {}).get("memo")).get("key_numbers")):
            g = re.search(r"[$]([0-9][0-9,]*[.]?[0-9]*)", str(k.get("value"))) if str(k.get("name") or "").strip().lower() in ("share price", "price") else None
            old, px = num(g.group(1).replace(",", "")) if g else 0, num(items[t]["price"])
            if old and px and abs(old / px - 1) >= 0.05:
                items[t]["note"] = (items[t]["note"] + " The committee notes used $%s, but the latest saved price is $%s. Do not rely on their price or loss figures." % (
                    "{:,.2f}".format(old), "{:,.2f}".format(px))).strip()
                break
        # insider trades only where the scorecard could not check them, so one fact is not listed twice
        if not any(c.get("id") == "insiders" and c.get("pass") in (True, False) for c in checks.get(t) or []):
            for side, code, word in (("for", "P", "Insider purchases"), ("against", "S", "Insider sales (these can have other reasons)")):
                al = [a for a in rows(obj(src.get("smart")).get("alerts")) if a.get("ticker") == t and str(a.get("what") or "").startswith(code) and num(a.get("value"))]
                if al:
                    put(t, side, "insiders", "%s: $%s in %d filing%s" % (word, "{:,.0f}".format(sum(abs(num(a["value"])) for a in al)), len(al), "" if len(al) == 1 else "s"),
                        "recent insider alerts; not a full history", max(day(a.get("filed")) or "" for a in al) or "date not given")
        m = memos.get(t)
        v = obj((m or {}).get("vote")).get("decision")
        if v in ("APPROVE", "DECLINE"):
            put(t, "for" if v == "APPROVE" else "against", "notes", "The committee's decision was %s" % v, MEMO, day(m.get("date")))
        elif v:
            lack(t, "The committee's decision on %s was %s" % (day(m.get("date")), v))
        elif not m:
            lack(t, "No committee notes")
        g = obj(obj(fc.get("targets")).get(t))
        b = obj(obj(obj(obj(g.get("h")).get("1y")).get("f")).get("beat"))
        b = {"p": num(b.get("p")), "cases": int(num(b.get("cases")))}
        if not 0 < b["p"] < 1:
            lack(t, "No forecast%s" % ((": %s" % g["none"]) if g.get("none") else ""))
        elif b["cases"] < MIN_CASES:
            lack(t, "The forecast has %d past cases: too few cases to rely on" % b["cases"])
        elif abs(b["p"] - 0.5) < LEAN - 1e-9:
            lack(t, "The forecast is close to even: %d%% to beat the S&P 500 fund over a year" % round(100 * b["p"]))
        else:
            put(t, "for" if b["p"] > 0.5 else "against", "forecast", "The model gives it %d%% to beat the S&P 500 fund over a year (estimate from %s similar past cases; unproven live)" % (
                round(100 * b["p"]), "{:,}".format(b["cases"])), "Forecaster", day(fc.get("as_of")))
    return {"as_of": None, "items": dict((t, x) for t, x in items.items() if x["mine"] or x["for"] or x["against"]), "method": METHOD}


def load():
    files, memos = {}, {}
    for p in glob.glob(os.path.join(ROOT, "state", "files", "*.json")):
        x = rj(os.path.relpath(p, ROOT))
        if isinstance(x, dict) and x.get("ticker") == os.path.basename(p)[:-5]:
            files[x["ticker"]] = x
    for p in glob.glob(os.path.join(ROOT, "state", "memos", "memos", "*.json")):
        x = rj(os.path.relpath(p, ROOT))
        if isinstance(x, dict) and x.get("ticker") and str(x.get("date")) > str((memos.get(x["ticker"]) or {}).get("date") or ""):
            memos[x["ticker"]] = x
    return {"decisions": rj("state/decisions.json", {}), "strategy": rj("state/strategy.json", {}), "snapshot": rj("treasury/snapshot.json", {}),
            "forecasts": rj("state/forecasts.json", {}), "smart": rj("state/smart_money.json", {}), "theses": rj("state/theses.json", {}),
            "results": rj("state/results.json", {}), "files": files, "memos": memos}


def run(now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {"as_of": now, "items": {}, "failed": True, "method": METHOD}      # an old list is never left on the screen
    try:
        out = dict(build(load(), str(now)[:10]), as_of=now)
    finally:
        with open(os.path.join(ROOT, "state", "reasons.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
            f.write("\n")
    return out


if __name__ == "__main__":
    print("reasons: %d ideas" % len(run()["items"]))
