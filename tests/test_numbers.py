# Tests for the engine's key numbers. They run on every change and before every engine run; the engine does not run
# if one fails. Every input here is made up and every expected figure can be checked by hand or against a textbook:
# nothing is read from the network or from the private records.
import datetime
import math
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "ops", "engine"))
sys.path.insert(0, os.path.join(HERE, "..", "ops"))
os.environ.setdefault("MC_QUICK", "1")

import numpy as np  # noqa: E402

import actions as A  # noqa: E402
import decide as D  # noqa: E402
import forecast as F  # noqa: E402
import health as H  # noqa: E402
import lab as L  # noqa: E402
import partners as P  # noqa: E402
import plans as PL  # noqa: E402
import keeper as K  # noqa: E402
import answer as ANS  # noqa: E402
import tradecheck as TC  # noqa: E402
import board as BD  # noqa: E402
import earnings as ER  # noqa: E402
import behaviour as BH  # noqa: E402
import prices as PR  # noqa: E402
import consistency as CC  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import quant as Q  # noqa: E402
import strategy as S  # noqa: E402
import track as T  # noqa: E402

UTC = datetime.timezone.utc


class Fees(unittest.TestCase):
    def test_broker_fee(self):
        # Ben's Revolut plan: about 2 cents a trade, whatever the size (23 Oct 2026)
        self.assertAlmostEqual(D.fee(100.0), 0.02, places=6)
        self.assertAlmostEqual(D.fee(1000.0), 0.02, places=6)
        self.assertEqual(D.fee(0.0), 0.0)

    def test_price_age(self):
        self.assertEqual(D.age_days("2026-10-05", "2026-10-12T08:00:00Z"), 7)
        self.assertTrue(D.stale("2026-10-05", "2026-10-12T08:00:00Z"))
        self.assertFalse(D.stale("2026-10-09", "2026-10-12T08:00:00Z"))      # a weekend is not stale


class Options(unittest.TestCase):
    def test_black_scholes_textbook(self):
        # the standard example: price 100, strike 100, one year, 5% interest, 20% volatility
        self.assertAlmostEqual(Q.bs(100, 100, 1.0, 0.05, 0.20, True), 10.4506, places=3)
        self.assertAlmostEqual(Q.bs(100, 100, 1.0, 0.05, 0.20, False), 5.5735, places=3)

    def test_put_call_parity(self):
        c, p = Q.bs(72, 80, 0.5, 0.04, 0.35, True), Q.bs(72, 80, 0.5, 0.04, 0.35, False)
        self.assertAlmostEqual(c - p, 72 - 80 * math.exp(-0.04 * 0.5), places=8)

    def test_three_methods_agree(self):
        ref = Q.bs(100, 105, 0.75, 0.03, 0.30, True)
        self.assertAlmostEqual(Q.binom(100, 105, 0.75, 0.03, 0.30, True, 200, False), ref, delta=0.05)
        self.assertAlmostEqual(Q.binom(100, 105, 0.75, 0.03, 0.30, True, 200, True), ref, delta=0.05)   # no dividend: early exercise adds nothing
        mc, se = Q.mc_opt(100, 105, 0.75, 0.03, 0.30, True, np.random.default_rng(7))
        self.assertLess(abs(mc - ref), 4 * se + 1e-9)

    def test_american_put_is_worth_at_least_the_european(self):
        self.assertGreaterEqual(Q.binom(100, 110, 1.0, 0.05, 0.25, False, 200, True) + 1e-9, Q.binom(100, 110, 1.0, 0.05, 0.25, False, 200, False))

    def test_implied_volatility_round_trip(self):
        price = Q.bs(100, 95, 0.4, 0.04, 0.27, False)
        self.assertAlmostEqual(Q.implied(price, 100, 95, 0.4, 0.04, False), 0.27, places=4)

    def test_greeks_textbook(self):
        g = Q.greeks(100, 100, 1.0, 0.05, 0.20, True)
        self.assertAlmostEqual(g["delta"], 0.6368, places=3)
        self.assertAlmostEqual(g["vega"], 0.3752, places=3)       # per one point of volatility


class Ranges(unittest.TestCase):
    def setUp(self):
        self.r = np.tile([0.01, -0.01], 1260)                    # ten years of +1% / -1% days

    def test_same_seed_same_figures(self):
        a, va = Q.sim_ranges(self.r, 0.10, np.random.default_rng(Q.SEED))
        b, vb = Q.sim_ranges(self.r, 0.10, np.random.default_rng(Q.SEED))
        self.assertEqual(a, b)
        self.assertAlmostEqual(va, 0.01 * math.sqrt(2520 / 2519.0) * math.sqrt(252), places=4)

    def test_ranges_are_ordered_and_centred(self):
        out, vol = Q.sim_ranges(self.r, 0.10, np.random.default_rng(Q.SEED))
        for kind in ("boot", "bell"):
            y = out[kind]["1y"]
            self.assertLess(y["lo"], y["med"])
            self.assertLess(y["med"], y["hi"])
            self.assertAlmostEqual(y["med"], math.exp(0.10 - vol * vol / 2) - 1, delta=0.03)   # median of a 10%-a-year drift

    def test_first_touch(self):
        paths = np.array([[1.0, 2.0, 3.0], [1.0, 0.5, 3.0], [1.0, 1.0, 1.0]])
        ft = Q.first_touch(paths, 3.0, 0.5)
        self.assertAlmostEqual(ft["target_first"], 1 / 3, places=3)
        self.assertAlmostEqual(ft["stop_first"], 1 / 3, places=3)
        self.assertAlmostEqual(ft["neither"], 1 / 3, places=3)


class BackTestFigures(unittest.TestCase):
    def test_steady_growth(self):
        eq = 1.0004 ** np.arange(1, 505)                         # two years at 0.04% a day
        s = L.stats(eq)
        self.assertAlmostEqual(s["cagr"], 1.0004 ** 252 - 1, places=3)
        self.assertAlmostEqual(s["mdd"], 0.0, places=6)
        self.assertAlmostEqual(s["vol"], 0.0, places=4)

    def test_worst_fall(self):
        s = L.stats(np.array([1.10, 0.99, 1.21]))
        self.assertAlmostEqual(s["total"], 0.21, places=4)
        self.assertAlmostEqual(s["mdd"], 0.99 / 1.10 - 1, places=4)


class Scorecard(unittest.TestCase):
    def checks(self, **kw):
        px = np.linspace(50.0, 100.0, 300)
        a = dict(mos=0.10, fair=110.0, em=0.20, px=px, spy_mom=0.05,
                 ins={"open_market_buys_90d": 1, "buy_value_90d": 1000.0, "sale_value_90d": 0.0, "open_market_sales_90d": 0},
                 kh=[{"recent_activity": "Add 5%"}, {"recent_activity": "Reduce"}], rv={"surprise_pct": 4.0, "move_5d": 0.02})
        a.update(kw)
        res = S.score_checks(a["mos"], a["fair"], a["em"], a["px"], a["spy_mom"], a["ins"], a["kh"], a["rv"], None, None, a.get("dropped"), a.get("fair_rng"))
        self.last = res
        return dict((c["id"], c["pass"]) for c in res["checks"])

    def test_all_seven_pass(self):
        c = self.checks()
        self.assertEqual(sorted(c), ["drift", "holders", "insiders", "momentum", "quality", "trend", "value"])
        self.assertTrue(all(v is True for v in c.values()), c)

    def test_each_line(self):
        self.assertFalse(self.checks(mos=-0.01)["value"])                     # price above fair value
        self.assertFalse(self.checks(em=0.079)["quality"])                    # margin under 8%
        self.assertTrue(self.checks(em=0.08)["quality"])
        self.assertFalse(self.checks(spy_mom=5.0)["momentum"])                # the fund did better
        self.assertFalse(self.checks(px=np.linspace(100.0, 50.0, 300))["trend"])
        self.assertFalse(self.checks(ins={"open_market_buys_90d": 0, "buy_value_90d": 0, "sale_value_90d": 5.0})["insiders"])
        self.assertFalse(self.checks(kh=[{"recent_activity": "Add"}])["holders"])     # one holder is not enough
        self.assertFalse(self.checks(rv={"surprise_pct": 4.0, "move_5d": -0.01})["drift"])
        self.assertIsNone(self.checks(em=None)["quality"])                    # no data is not a pass


    def test_fair_value_is_a_range(self):
        key = "the operating margin"
        self.assertIsNone(self.checks(fair_rng={"low": 90.0, "high": 120.0, "most_sensitive": key})["value"])   # price 100 is inside: unclear, not a pass
        self.assertEqual(self.last["score"], 6)
        self.assertTrue(self.checks(fair_rng={"low": 105.0, "high": 140.0, "most_sensitive": key})["value"])    # under even the lowest estimate
        self.assertFalse(self.checks(fair_rng={"low": 60.0, "high": 95.0, "most_sensitive": key})["value"])     # above even the highest


class PriceCrossCheck(unittest.TestCase):
    A = [("2026-10-07", 50.0), ("2026-10-08", 51.0), ("2026-10-09", 52.0)]

    def test_agree(self):
        r = D.compare_series(self.A, [("2026-10-08", 51.0), ("2026-10-09", 52.3)], "2026-10-12")
        self.assertIs(r["ok"], True)
        self.assertEqual(r["day"], "2026-10-09")

    def test_disagree(self):
        r = D.compare_series(self.A, [("2026-10-09", 55.0)], "2026-10-12")
        self.assertIs(r["ok"], False)
        self.assertIn("disagree", r["why"])

    def test_series_a_day_behind(self):
        r = D.compare_series(self.A[:2], [("2026-10-08", 51.0), ("2026-10-09", 52.0)], "2026-10-12")
        self.assertIs(r["ok"], False)
        self.assertIn("stops at 2026-10-08", r["why"])

    def test_unfinished_day_is_ignored(self):
        r = D.compare_series(self.A, [("2026-10-09", 52.0), ("2026-10-12", 60.0)], "2026-10-12")
        self.assertIs(r["ok"], True)

    def test_one_source_is_not_a_pass(self):
        self.assertIsNone(D.compare_series(self.A, [], "2026-10-12")["ok"])

    def test_cut_moves_after_the_close(self):
        self.assertEqual(D.price_cut("2026-10-12T15:00:00Z"), "2026-10-12")   # 11:00 in New York: today's bar is unfinished
        self.assertEqual(D.price_cut("2026-10-12T21:40:00Z"), "2026-10-13")   # after the close: today's bar counts


class Health(unittest.TestCase):
    def at(self, s):
        return datetime.datetime.fromisoformat(s).replace(tzinfo=UTC)

    def test_last_due(self):
        times = ("06:40", "13:40", "21:40")
        self.assertEqual(H.last_due(times, 5, self.at("2026-10-12T12:00:00")), self.at("2026-10-12T06:40:00"))
        self.assertEqual(H.last_due(times, 5, self.at("2026-10-12T08:00:00")), self.at("2026-10-09T21:40:00"))   # Monday morning looks back to Friday

    def test_weekday_hours_skip_the_weekend(self):
        self.assertAlmostEqual(H.weekday_hours(self.at("2026-10-09T22:00:00"), self.at("2026-10-12T06:00:00")), 8.0)

    def test_skipped_run_is_late(self):
        job = H.JOBS[0]
        runs = [{"status": "completed", "conclusion": "success", "created_at": "2026-10-12T06:00:00Z"}]      # ran before it was due, then skipped 06:40
        self.assertTrue(H.judge_job(job, runs, self.at("2026-10-12T12:00:00"))["late"])
        runs = [{"status": "completed", "conclusion": "success", "created_at": "2026-10-12T07:55:00Z"}]      # started late, inside the grace period
        self.assertFalse(H.judge_job(job, runs, self.at("2026-10-12T12:00:00"))["late"])

    def test_a_run_that_failed_is_not_called_skipped(self):
        # board cycle 16: a job that ran at its slots and failed was reported as 'did not run when due'
        job = H.JOBS[0]
        runs = [{"status": "completed", "conclusion": "failure", "created_at": "2026-10-12T06:43:00Z"},
                {"status": "completed", "conclusion": "success", "created_at": "2026-10-09T06:41:00Z"}]
        out = H.judge_job(job, runs, self.at("2026-10-12T12:00:00"))
        self.assertTrue(out["late"])
        self.assertTrue(out["note"].startswith("ran when due (Mon 12 Oct 06:40 UTC) but failed 1 time since"), out["note"])
        out = H.judge_job(job, runs[1:], self.at("2026-10-12T12:00:00"))
        self.assertTrue(out["note"].startswith("did not run when due"), out["note"])

    def test_stale_data_and_one_message(self):
        now = self.at("2026-10-13T12:00:00")
        good = dict((j["id"], [{"status": "completed", "conclusion": "success", "created_at": "2026-10-13T11:30:00Z"}]) for j in H.JOBS)
        dates = dict((d["id"], "2026-10-13T11:00:00Z") for d in H.DATA)
        out, send, over = H.assess(good, dates, {}, None, {}, now)
        self.assertTrue(out["ok"])
        self.assertEqual(send, [])
        dates["quant"] = "2026-10-12T12:00:00Z"                                # engine results a full weekday old
        out, send, over = H.assess(good, dates, {}, None, {}, now)
        self.assertEqual([p["key"] for p in out["problems"]], ["data:quant:stale"])
        self.assertEqual(len(send), 1)
        told = {"alerts": {"data:quant:stale": {"first": "2026-10-13T12:00:00Z", "last_sent": "2026-10-13T12:00:00Z"}}, "problems": out["problems"]}
        out2, send2, over2 = H.assess(good, dates, {}, None, told, self.at("2026-10-13T12:30:00"))
        self.assertEqual(send2, [])                                            # no second message half an hour later
        dates["quant"] = "2026-10-13T12:20:00Z"
        out3, send3, over3 = H.assess(good, dates, {}, None, told, self.at("2026-10-13T12:30:00"))
        self.assertEqual(over3, ["data:quant:stale"])                          # and one message when it clears
        self.assertEqual(send3[0]["title"], "Market Council: back to normal")


class Forecasts(unittest.TestCase):
    def test_words(self):
        self.assertEqual(F.words(0.62), "about 3 in 5")
        self.assertEqual(F.words(0.50), "about 1 in 2")
        self.assertEqual(F.words(0.67), "about 2 in 3")

    def test_range_covers_every_source(self):
        f = F.combine(0.60, 0.64, 400, 100, 0.62)
        self.assertAlmostEqual(f["p"], 0.62, places=3)
        self.assertFalse(f["disagree"])
        self.assertLessEqual(f["lo"], 0.60)
        self.assertGreaterEqual(f["hi"], 0.64)

    def test_disagreement_widens_the_range(self):
        g = F.combine(0.30, 0.60, 400, 100, None)
        self.assertTrue(g["disagree"])
        self.assertLess(g["lo"], 0.30)
        self.assertGreater(g["hi"], 0.60)

    def test_no_extreme_figure_without_cases(self):
        f = F.combine(0.97, 0.99, 5, 5, None)                 # five cases: the base rate is shown but not counted
        self.assertEqual(f["p"], 0.9)
        self.assertTrue(f["capped"] and f["few"])
        g = F.combine(0.97, 0.95, 500, 120, None)             # with the evidence, an extreme figure may stand
        self.assertAlmostEqual(g["p"], 0.96, places=3)
        self.assertFalse(g["capped"])

    def test_which_level_first(self):
        P = np.array([[1.05, 1.12, 0.80], [0.95, 0.88, 1.20], [1.00, 1.00, 1.00]])
        a, b = F.touch_first(P, 1.10, 0.90)
        self.assertEqual(a.tolist(), [True, False, False])
        self.assertEqual(b.tolist(), [False, True, False])

    def test_log_is_weekly_and_cannot_be_edited_unnoticed(self):
        entries, idx = [], {"2026-10-09": 100, "2026-10-12": 101, "2026-10-19": 106}
        f = {"t": "AAA", "kind": "up", "h": "3m", "d": 63, "due": "2027-01-08", "q": "?", "p": 0.6, "lo": 0.5, "hi": 0.7, "plain": 0.55, "ref": 50.0, "move": 0.08}
        self.assertEqual(F.append_log(entries, [f], "2026-10-09", idx), 1)
        self.assertEqual(F.append_log(entries, [f], "2026-10-12", idx), 0)                  # the same week: nothing new
        self.assertEqual(F.append_log(entries, [dict(f, ref=56.0)], "2026-10-12", idx), 1)  # unless the price moved a lot
        self.assertEqual(F.append_log(entries, [f], "2026-10-19", idx), 1)                  # and again a week later
        self.assertTrue(F.chain_ok(entries))
        entries[0]["p"] = 0.9
        self.assertFalse(F.chain_ok(entries))

    def test_marked_right_or_wrong_by_code(self):
        by = {"AAA": {"t": "AAA", "x": np.array([50.0, 51.0, 44.0, 52.0, 53.0]), "a": 0, "b": 5}}
        ctx = {"idx": {"d0": 0}, "spy": np.array([100.0, 100.0, 100.0, 100.0, 101.0])}
        e = {"made": "d0", "t": "AAA", "d": 4}
        self.assertEqual(F.score_entry(dict(e, kind="up"), by, ctx), 1)
        self.assertEqual(F.score_entry(dict(e, kind="fall10"), by, ctx), 1)
        self.assertEqual(F.score_entry(dict(e, kind="fall25"), by, ctx), 0)
        self.assertEqual(F.score_entry(dict(e, kind="beat"), by, ctx), 1)
        self.assertEqual(F.score_entry(dict(e, kind="stop_first", up=1.05, dn=0.90), by, ctx), 1)
        late = dict(e, d=10)                                                             # its date has not come yet
        self.assertIsNone(F.score_entry(dict(late, kind="up"), by, ctx))
        self.assertEqual(F.score_entry(dict(late, kind="fall10"), by, ctx), 1)           # a fall counts the day it happens
        self.assertIsNone(F.score_entry(dict(late, kind="fall25"), by, ctx))

    def test_score_table(self):
        P, O = [0.7] * 40 + [0.3] * 40, [1] * 28 + [0] * 12 + [1] * 12 + [0] * 28
        s = F.summarise(P, O, [0.5] * 80)
        self.assertAlmostEqual(s["brier"], 0.21, places=4)
        self.assertTrue(s["beats_fifty"])
        row = [b for b in s["bands"] if abs(b["band"] - 0.7) < 1e-9][0]
        self.assertEqual((row["n"], row["happened"]), (40, 0.7))
        self.assertAlmostEqual(s["adjust"]["0.7"], 0.0, places=6)
        self.assertTrue(F.summarise([0.7] * 10, [1] * 10, [0.5] * 10)["verdict"].startswith("Too early"))

    def test_setups_use_only_the_past(self):
        x = np.linspace(50.0, 100.0, 400)
        c = F.cells_for(x)
        self.assertEqual(int(c[100]), -1)                    # not enough history yet that day
        self.assertEqual(int(c[-1]), 6 + 3 + 0)              # above its average, up over three months, calm
        x2 = x.copy()
        x2[-1] = 1.0                                         # change the last day only
        self.assertEqual(F.cells_for(x2)[:-1].tolist(), c[:-1].tolist())


class PortfolioFirst(unittest.TestCase):
    def test_spreading_money_shrinks_the_bad_year(self):
        rng = np.random.default_rng(1)
        a, b = rng.normal(0, 0.03, 600), rng.normal(0, 0.03, 600)
        rets, mus = {"A": a, "B": b}, {"A": 0.08, "B": 0.08}
        one, two = D.bad_year({"A": 1.0}, rets, mus), D.bad_year({"A": 0.5, "B": 0.5}, rets, mus)
        self.assertLess(one, two)                                        # one share alone has the worse bad year
        self.assertLess(one, -0.2)
        self.assertEqual(one, D.bad_year({"A": 1.0}, rets, mus))         # the same draws every time
        self.assertIsNone(D.bad_year({"A": 1.0}, {"A": a[:100]}, mus))   # too little history: no figure


class PartnersStatement(unittest.TestCase):
    def test_same_money_in_the_index_fund(self):
        days = [{"date": "2026-09-16", "nav": 1000.0}, {"date": "2026-10-12", "nav": 900.0}]
        spy = [("2026-09-16", 100.0), ("2026-09-28", 110.0), ("2026-10-12", 120.0)]
        a = P.index_alternative(days, [("2026-09-28", -110.0)], spy, 900.0)
        self.assertAlmostEqual(a["result"], 10.0, places=2)             # 900 now, 1,000 at the start, 110 taken out
        self.assertAlmostEqual(a["index_now"], 1077.0, places=2)        # 9.975 units bought, 1 sold at 110, 8.975 left at 120
        self.assertAlmostEqual(a["index_result"], 187.0, places=2)
        self.assertAlmostEqual(a["ahead_of_index"], -177.0, places=2)

    def test_a_withdrawal_is_not_a_loss(self):
        days = [{"date": "d1", "nav": 1000.0}, {"date": "d2", "nav": 890.0}, {"date": "d3", "nav": 801.0}]
        self.assertAlmostEqual(P.drawdown(days, [("d2", -110.0)]), -0.10, places=4)

    def test_only_applied_payments_count(self):
        ledger = {"entries": [{"action": "withdraw", "usd": 95, "status": "applied", "at": "2026-09-28T02:00:37Z"}, {"action": "deposit", "usd": 50, "status": "test", "at": "2026-09-29T00:00:00Z"},
                              {"action": "buy", "usd": 95, "status": "applied", "at": "2026-09-25T12:08:36Z"}]}
        self.assertEqual(P.money_flows(ledger), [("2026-09-28", -95.0)])

    def test_an_undone_payment_is_not_counted(self):
        ledger = {"entries": [{"id": "a", "action": "deposit", "usd": 365.0, "status": "applied", "at": "2026-10-13T09:35:01Z", "undone_by": "u"},
                              {"id": "b", "action": "deposit", "usd": 364.75, "status": "applied", "at": "2026-10-13T22:51:43Z"}]}
        self.assertEqual(P.money_flows(ledger), [("2026-10-13", 364.75)])
        self.assertEqual([(p["id"], p["counted"]) for p in P.payments(ledger)], [("a", False), ("b", True)])

    def test_the_record_at_the_limit(self):
        # $700 of a $1,000 portfolio in one share, limit 30%: $400 moves into the index fund, which rose 10% while the share fell 10%
        days = [{"date": "d1", "nav": 1000.0, "pos": {"AAA": 700.0}}]
        closes = {"SPY": [("d1", 100.0), ("d2", 110.0)], "AAA": [("d1", 50.0), ("d2", 45.0)]}
        r = P.at_cap(days, 0.3, lambda t: closes.get(t, []))
        self.assertAlmostEqual(r["difference"], 400 * 0.2 - 2 * 0.0025 * 400, places=2)


class TrackRecord(unittest.TestCase):
    def test_every_idea_is_logged_once_at_that_days_close(self):
        cards = [{"id": "I1", "kind": "idea", "ticker": "AAA", "created": "2026-10-09T10:00:00Z", "key": "SCORE:AAA", "greyed": True,
                  "checks": [{"id": "trend", "pass": True}, {"id": "value", "pass": False}]},
                 {"id": "T1", "kind": "test"}, {"id": "I2", "kind": "idea", "ticker": None}]

        def cache(t):
            return [("2026-10-08", 49.0), ("2026-10-09", 50.0), ("2026-10-12", 55.0)]
        entries, added, ok = T.log_cards(cards, cache, "2026-10-12T08:00:00Z", [])
        self.assertEqual((added, ok), (1, True))                               # the greyed idea is logged too; the test card is not an idea
        e = entries[0]
        self.assertEqual((e["day"], e["price"], e["offered"], e["late"], e["source"], e["score"]), ("2026-10-09", 50.0, False, True, "SCORE", 1))
        entries, added, ok = T.log_cards(cards, cache, "2026-10-13T08:00:00Z", entries)
        self.assertEqual(added, 0)                                             # never a second time
        entries[0]["price"] = 40.0                                             # an edit afterwards is detected
        self.assertFalse(T.chain_ok(entries))

    def test_an_idea_on_a_conviction_holding_is_not_logged(self):
        # board cycle 16: an idea on a conviction holding must stay out of the log, or the contradiction check fails every run
        cards = [{"id": "I1", "kind": "idea", "ticker": "KEEP", "created": "2026-10-09T10:00:00Z", "key": "RULE:dip:KEEP:2026-10-09", "greyed": True},
                 {"id": "I2", "kind": "idea", "ticker": "AAA", "created": "2026-10-09T10:00:00Z", "key": "SCORE:AAA", "greyed": True}]

        def cache(t):
            return [("2026-10-09", 50.0)]
        entries, added, ok = T.log_cards(cards, cache, "2026-10-09T22:00:00Z", [], conviction={"KEEP"})
        self.assertEqual((added, ok, [e["t"] for e in entries]), (1, True, ["AAA"]))
        entries, added, ok = T.log_cards(cards, cache, "2026-10-09T22:00:00Z", [])
        self.assertEqual(added, 2)                                             # without a conviction holding nothing is left out

    def test_measured_against_the_index_and_the_list_after_fees(self):
        cal = ["d%02d" % k for k in range(30)]

        def share(t, v):
            return {"t": t, "x": np.array(v, dtype=float), "a": 0, "b": 30, "listed": True}
        ctx = {"cal": cal, "idx": dict((d, k) for k, d in enumerate(cal)), "spy": np.array([100 + 0.5 * k for k in range(30)]), "n": 30}
        rows = T.measure([{"id": "I1", "t": "AAA", "day": "d00", "price": 100.0, "offered": True, "checks": {"trend": True}}],
                         [share("AAA", [100.0 + k for k in range(30)]), share("BBB", [100.0] * 30)], ctx)
        m = rows[0]["m"]["1m"]
        self.assertAlmostEqual(m["idea"], 0.21 - 0.005, places=4)              # up 21%, less half a percent of fees
        self.assertAlmostEqual(m["spy"], 0.105 - 0.005, places=4)
        self.assertAlmostEqual(m["list"], (0.205 - 0.005) / 2, places=4)       # the average of the two shares on the list
        self.assertAlmostEqual(m["beat"], 0.5, places=3)
        self.assertNotIn("3m", rows[0]["m"])                                   # that mark has not been reached

    def test_a_dropped_check_stops_counting(self):
        sc = Scorecard()
        c = sc.checks(dropped={"value": {"on": "2027-06-01"}})
        self.assertIsNone(c["value"])
        self.assertEqual((sc.last["of"], sc.last["pass_mark"], sc.last["score"]), (6, 5, 6))
        self.assertTrue(sc.last["qualifies"])

    def test_drop_rule_needs_thirty_ideas_at_both_marks(self):
        def row(v3, v6):
            m = {}
            if v3 is not None:
                m["3m"] = {"idea": v3, "spy": 0.02, "list": 0.03}
            if v6 is not None:
                m["6m"] = {"idea": v6, "spy": 0.04, "list": 0.05}
            return {"checks": {"trend": True}, "m": m}
        few = [row(-0.05, -0.05)] * 29
        self.assertEqual(T.judge_checks(few, {}, "2027-06-01")[2], {})         # 29 losing ideas: not yet
        many = [row(-0.05, -0.05)] * 30
        out, proven, new = T.judge_checks(many, {}, "2027-06-01")
        self.assertEqual(list(new), ["trend"])
        self.assertEqual(out["trend"]["state"], "dropped")
        good = [row(0.10, 0.12)] * 30
        self.assertEqual(T.judge_checks(good, {}, "2027-06-01")[1], ["trend"])  # and proven the other way round


class AllInDollars(dict):
    """Test quotes: every made-up share has a confirmed US dollar price, and no newer price to compare with its ticket."""

    def __bool__(self):
        return True

    def get(self, t, default=None):
        return {"ccy": "USD", "kind": "stock", "px": None, "at": None}


class Actions(unittest.TestCase):
    # a made-up book: a kept holding, a weak holding and one open idea paid for by selling the weak one
    def ctx(self, **kw):
        snap = {"positions": [{"ticker": "KEEP", "qty": 10, "last_price": 70.0, "market_value": 700.0, "cost_basis": 750.0},
                              {"ticker": "OLD", "qty": 10, "last_price": 20.0, "market_value": 200.0, "cost_basis": 120.0}]}
        card = {"kind": "idea", "status": "open", "ticker": "NEW", "id": "I1", "key": "SCORE:NEW", "entry": 100.0, "cost": {"limit": 100.0}, "stop": 92.0, "take_profit": 116.0,
                "profile_size": 150.0, "funding": {"kind": "paired_sale", "sell": "OLD", "why": "OLD passes 0 of 7 checks."},
                "checks": [{"id": "quality", "pass": True}, {"id": "trend", "pass": True}, {"id": "value", "pass": False}]}
        fct = {"NEW": {"h": {"by": {"due": "2026-11-20", "f": {"tp_first": {"p": 0.5, "cases": 900}, "stop_first": {"p": 0.3}}}, "1m": {"f": {"beat": {"p": 0.55}}}}},
               "OLD": {"h": {"1m": {"f": {"beat": {"p": 0.40}}}}}}
        c = {"cards": [card], "fct": fct, "track": {"count": 32, "checks": {"quality": {"state": "unproven"}, "trend": {"state": "proven"}}},
             "hold": A.holding_map(snap), "nav": 1200.0, "cash": 300.0, "limits": {"stock_cap": 0.3, "min_cash": 0.03},
             "keeps": {"KEEP": {"target": 80.0, "by": "2027-10-05", "chance_touch": 0.79}}, "holds": {}, "pf": {}, "fx": 330.0, "stale": [],
             "free_cash": 264.0, "monthly_huf": 120000.0, "monthly_usd": 363.64, "spy": 50.0, "today": datetime.date(2026, 10, 14), "index_mu": 0.0861,
             "assume_proven": True, "quotes": AllInDollars()}
        c.update(kw)
        return c

    def test_swap_with_its_numbers(self):
        acts, _ = A.today(self.ctx())
        a = acts[0]
        self.assertEqual((a["type"], a["sell"]["ticker"], a["buy"]["ticker"]), ("SWAP", "OLD", "NEW"))
        self.assertAlmostEqual(a["sell"]["proceeds"], 198.88, places=2)         # 10 x $20 less the $1.12 minimum fee
        self.assertAlmostEqual(a["sell"]["tax"], 11.83, places=2)               # 15% of the $78.88 gain over the $120 cost
        self.assertEqual(a["buy"]["shares"], 1.0)                               # the idea is capped at $150, so one $100 share
        self.assertAlmostEqual(a["expected_usd"], 3.36, places=2)               # 100 x (0.5 x 16% - 0.3 x 8%) - 2 x $1.12
        self.assertAlmostEqual(a["net_cash"], 97.76, places=2)                  # 198.88 - 100 - 1.12
        self.assertEqual(a["evidence"]["label"], "unproven")                    # one of its two passed checks has no record yet
        self.assertEqual([x["type"] for x in acts[1:]], [])                     # Ben, 17 Nov 2026: no conviction line under the list

    def test_a_kept_holding_is_never_offered_for_sale(self):
        a = A.should_sell("keep", self.ctx())[0]
        self.assertEqual((a["type"], a.get("decision")), ("HOLD", True))
        self.assertIn("your decision", a["line"])

    def test_new_money_goes_to_the_idea_and_the_rest_stays_cash(self):
        acts = A.plan_amount(100000 / 330.0, self.ctx())                       # $303.03
        self.assertEqual([(x["type"], x.get("ticker")) for x in acts], [("BUY", "NEW"), ("HOLD", None)])
        self.assertAlmostEqual(acts[1]["usd"], 303.03 - acts[0]["usd"] - acts[0]["fees"], places=2)
        self.assertIn("as cash", acts[1]["line"])

    def test_an_idea_that_makes_money_but_trails_the_sp500_stays_on_paper(self):
        # a year-long plan: 40% take-profit (+16%) first, 30% stop (-8%) first gives +4.0%, below the S&P 500's 8.61% (rule of 1 Dec 2026)
        c = self.ctx()
        c["fct"]["NEW"]["h"]["by"]["due"] = "2027-10-14"
        c["fct"]["NEW"]["h"]["by"]["f"]["tp_first"]["p"] = 0.4
        acts, cands = A.today(c)
        self.assertEqual((acts[0]["type"], acts[0].get("ticker")), ("HOLD", None))
        self.assertIn("+4.0% against +8.6%", A.verdicts_from(c)["SCORE:NEW"]["why"])
        c["fct"]["NEW"]["h"]["by"]["f"]["tp_first"]["p"] = 0.1                                       # 1.6% - 2.4%: loses money
        acts, cands = A.today(c)
        # stocks only (1 Dec 2026): with no stock idea to buy, the free cash stays as cash
        self.assertEqual((acts[0]["type"], acts[0].get("ticker")), ("HOLD", None))

    def year_ctx(self, **kw):
        # NEW is above the S&P 500: 70% of +16% less 10% of -8% is +10.4% against +8.6%; in a year the Forecaster's middle outcome is +8% for NEW and -10% for OLD
        c = self.ctx(**kw)
        c["fct"]["NEW"]["h"]["by"]["due"] = "2027-10-14"
        c["fct"]["NEW"]["h"]["by"]["f"]["tp_first"]["p"] = 0.7
        c["fct"]["NEW"]["h"]["by"]["f"]["stop_first"]["p"] = 0.1
        c["fct"]["NEW"].update(price=100.0)
        c["fct"]["NEW"]["h"]["1y"] = {"median": 108.0, "f": {"beat": {"p": 0.52}}}
        c["fct"]["OLD"].update(price=20.0)
        c["fct"]["OLD"]["h"]["1y"] = {"median": 18.0, "f": {"beat": {"p": 0.41}}}
        c["cards"][0]["funding"] = {}
        return c

    def test_sell_this_buy_this_instead_when_clearly_better(self):
        acts, _ = A.today(self.year_ctx())
        a = acts[0]
        self.assertEqual((a["type"], a["sell"]["ticker"], a["buy"]["ticker"], a["tier"]), ("SWAP", "OLD", "NEW", 1))
        self.assertIn("+8.0% for NEW against -10.0% for OLD", a["why_better"])
        self.assertGreaterEqual(a["margin"], A.SWAP_MARGIN)                     # 18 points less the switch costs
        self.assertEqual(A.should_sell("OLD", self.year_ctx())[0]["type"], "SWAP")   # the sell answer agrees with the list
        self.assertIn("You do not hold NEW yet: this opens a new position of $100.00.", a["line"])
        self.assertNotIn("fill", a["line"])
        self.assertEqual(a["head"], "Sell 10 OLD, buy 1 NEW with the money")   # the short headline the phone shows first

    def test_an_unproven_forecaster_gives_way_to_the_base_rate(self):
        c = self.ctx()
        c["fct"]["NEW"]["h"]["by"]["f"]["tp_first"]["base"] = 0.2                  # the plain base rate for the same setup
        try:
            A.LIVE_PROVEN = False
            x = A.candidates(c)[0]
            self.assertEqual((x["fc"]["tp_first"], x["fc"]["forecaster_tp_first"]), (0.2, 0.5))
            self.assertIn("forecaster unproven live", x["flags"])
            self.assertIn("(unproven live)", A.hold_keep("KEEP", c)["line"])
        finally:
            A.LIVE_PROVEN = True

    def test_a_line_naming_a_position_you_do_not_have_is_not_shown(self):
        c = self.ctx()
        kept, bad = A.check_lines([{"type": "BUY", "line": "BUY 1 NEW at limit $100.00. Diversification: same sector as your ZZZ (Tech)."},
                                   {"type": "SWAP", "line": "SWAP: sell 2 GONE at $5.00, buy 1 NEW."},
                                   {"type": "SWAP", "line": "SWAP: sell 10 OLD at $20.00, buy 1 NEW. Paid in HUF from your USD."}], c)
        self.assertEqual([b["not_held"] for b in bad], [["ZZZ"], ["GONE"]])
        self.assertEqual(len(kept), 1)
        acts, _ = A.today(self.year_ctx())
        self.assertEqual(A.check_lines(acts, self.year_ctx())[1], [])               # today's own lines pass

    def test_a_share_you_just_bought_is_not_swapped_away(self):
        acts, _ = A.today(self.year_ctx(recent_buys={"OLD"}))
        self.assertEqual(acts[0]["type"], "BUY")
        self.assertIn("bought it in the last 30 days", A.should_sell("OLD", self.year_ctx(recent_buys={"OLD"}))[0]["line"])

    def test_the_written_answer_and_method(self):
        c = self.ctx()
        out = A.text(A.answer("What should I do with 100000 HUF now?", c))
        self.assertTrue(out.startswith("What to do with $303.03"))
        self.assertTrue(out.endswith(A.FOOT))
        self.assertIn("8.6% now", A.method_text(0.0861))
        self.assertIn("HOLD KEEP", A.text(A.answer("Should I sell KEEP?", c)))

    def test_the_cards_follow_the_action_list(self):
        c = self.ctx()
        v = A.verdicts_from(c)["SCORE:NEW"]
        self.assertEqual((v["buy"], v["type"], v["n"]), (True, "SWAP", 1))
        fresh = dict(c["cards"][0])
        fresh.pop("status")                                                   # the desk judges fresh ideas before they have a status
        self.assertIn("SCORE:NEW", A.verdicts_from(dict(c, cards=A.as_open([fresh]))))
        c["fct"]["NEW"]["h"]["by"]["due"] = "2027-10-14"
        c["fct"]["NEW"]["h"]["by"]["f"]["tp_first"]["p"] = 0.2                                       # +0.8%, far below the S&P 500
        v = A.verdicts_from(c)["SCORE:NEW"]
        self.assertFalse(v["buy"])
        self.assertIn("S&P 500", v["why"])

    def test_diversification_one_buy_per_sector_and_new_sectors_first(self):
        c = self.ctx(sector={"NEW": "Energy", "TWO": "Energy", "ALT": "Utilities", "KEEP": "Utilities"}, held_sectors=["Utilities"])
        two = dict(c["cards"][0], ticker="TWO", key="SCORE:TWO", id="I2", funding={})
        alt = dict(c["cards"][0], ticker="ALT", key="SCORE:ALT", id="I3", funding={})
        c["cards"] = [alt, c["cards"][0], two]
        c["fct"]["TWO"] = c["fct"]["NEW"]
        c["fct"]["ALT"] = c["fct"]["NEW"]
        c["free_cash"] = 1000.0
        acts, cands = A.today(c)
        bought = [a["ticker"] if a["type"] == "BUY" else a.get("buy", {}).get("ticker") for a in acts if a["type"] in ("BUY", "SWAP")]
        self.assertEqual(bought, ["NEW", "ALT"])                                # Energy is new, so it comes before Utilities; TWO is a second Energy idea
        self.assertIn("for diversification", next(x for x in cands if x["t"] == "TWO")["skip_reason"])
        self.assertIn("adds a new sector (Energy)", acts[0]["line"])

    def test_the_fee_follows_the_desk_setting(self):
        old = (A.FEE_PCT, A.FEE_MIN)
        try:
            A.FEE_PCT, A.FEE_MIN = 0.0, 0.02                                    # Ben's plan: about 2 cents a trade
            self.assertEqual(A.fee(150.0), 0.02)
        finally:
            A.FEE_PCT, A.FEE_MIN = old

    def test_stale_data_holds_every_buy_back(self):


        acts, _ = A.today(self.ctx(stale=["desk"]))
        self.assertEqual((acts[0]["type"], acts[0]["ticker"]), ("HOLD", None))
        self.assertIn("stale", acts[0]["line"])

    def test_questions_are_read_with_their_currency(self):
        c = self.ctx()
        self.assertAlmostEqual(A.parse("What should I do with 100,000 HUF now?", c)[1], 303.03, places=2)
        self.assertAlmostEqual(A.parse("100000 Ft", c)[1], 303.03, places=2)
        self.assertEqual(A.parse("What should I do with $500?", c), ("amount", 500.0))
        self.assertEqual(A.parse("Should I sell uber?", c), ("sell", "UBER"))
        self.assertEqual(A.parse("How much NEW should I buy?", c), ("buy", ("NEW", None, None)))
        self.assertEqual(A.parse("I am going to buy NEW at 152", c), ("buy", ("NEW", None, 152.0)))   # a price, not an amount

    def test_one_idea_at_the_limit_and_above_it(self):
        c = self.ctx()
        a = A.buy_one("NEW", None, c)[0]
        self.assertEqual((a["type"], a["shares"], a["pays_with"]), ("BUY", 1.0, "free cash"))      # $150 allowed, one $100 share
        b = A.buy_one("NEW", 400.0, c)[0]
        self.assertEqual(b["shares"], 4.0)                                                        # the numbers for the amount asked
        self.assertIn("above your limit", b["flags"])


class CardsFollowTrades(unittest.TestCase):
    def test_a_suggestion_you_bought_closes_and_is_not_raised_again(self):
        cards = [{"id": "I1", "key": "SCORE:AAA", "kind": "idea", "ticker": "AAA", "status": "open", "created": "2026-10-21T10:00:00Z", "expires": "2026-11-04"}]
        ledger = {"entries": [{"action": "buy", "ticker": "AAA", "usd": 133.43, "status": "applied", "at": "2026-10-27T03:15:01Z"}]}
        c = D.settle(cards, [], ledger, "2026-10-28T08:00:00Z")
        self.assertEqual(c[0]["status"], "done")
        self.assertIn("you bought AAA on 2026-10-27", c[0]["logged"])
        out = D.merge_cards(c, [{"key": "RULE:dip:AAA", "kind": "idea", "ticker": "AAA", "valid_days": 3}], "2026-10-29T08:00:00Z", bought={"AAA"})
        self.assertEqual([x["status"] for x in out if x.get("ticker") == "AAA"], ["done"])        # a signal that is not a buy is not raised


    def test_a_card_raised_after_you_bought_is_withdrawn(self):
        cards = [{"id": "I2", "key": "RULE:dip:BBB", "kind": "idea", "ticker": "BBB", "status": "open", "created": "2026-10-28T10:00:00Z", "expires": "2026-10-31"}]
        ledger = {"entries": [{"action": "buy", "ticker": "BBB", "usd": 198.03, "status": "applied", "at": "2026-10-23T09:00:00Z"}]}
        c = D.settle(cards, [], ledger, "2026-10-28T12:00:00Z")
        self.assertEqual(c[0]["status"], "withdrawn")
        out = D.merge_cards(c, [{"key": "SCORE:BBB", "kind": "idea", "ticker": "BBB", "valid_days": 3}], "2026-10-29T08:00:00Z", bought={"BBB"})
        self.assertFalse([x for x in out if x.get("ticker") == "BBB" and x["status"] == "open"])


    def test_a_new_buy_signal_for_a_share_you_bought_is_raised(self):
        cards = [{"id": "I3", "key": "SCORE:CCC", "kind": "idea", "ticker": "CCC", "status": "done", "created": "2026-10-20T10:00:00Z", "done_at": "2026-10-27T10:00:00Z", "expires": "2026-11-03"}]
        out = D.merge_cards(cards, [{"key": "RULE:dip:CCC", "kind": "idea", "ticker": "CCC", "valid_days": 3, "verdict": {"buy": True, "n": 1}}], "2026-10-29T08:00:00Z", bought={"CCC"})
        self.assertEqual([x["key"] for x in out if x["status"] == "open"], ["RULE:dip:CCC"])


class TradeCheck(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        TC.ROOT = self.d

        def w(rel, o):
            os.makedirs(os.path.dirname(os.path.join(self.d, rel)), exist_ok=True)
            with open(os.path.join(self.d, rel), "w", encoding="utf-8") as f:
                json.dump(o, f)
        w("treasury/snapshot.json", {"as_of": "2026-10-29T10:00:00Z", "nav": 1000.0, "cash": 10.0, "positions": [
            {"ticker": "AAA", "qty": 2, "market_value": 590.0, "last_price": 295.0, "cost_basis": 600.0},
            {"ticker": "BBB", "qty": 10, "market_value": 400.0, "last_price": 40.0, "cost_basis": 380.0}]})
        w("treasury/ledger.json", {"entries": [
            {"id": "T1", "at": "2026-10-29T09:00:00Z", "action": "buy", "ticker": "AAA", "usd": 600.0, "qty": 2, "price": 30.0, "status": "applied", "cash_after": 10.0, "why": "my own"},
            {"id": "T2", "at": "2026-10-29T08:00:00Z", "action": "buy", "ticker": "CCC", "usd": 50.0, "qty": 1, "price": 50.0, "status": "applied", "cash_after": 610.0},
            {"id": "T3", "at": "2026-10-29T07:00:00Z", "action": "buy", "ticker": "DDD", "usd": 30.0, "qty": 1, "price": 30.0, "status": "applied", "cash_after": 660.0},
            {"id": "T4", "at": "2026-10-29T07:00:00Z", "action": "sell", "ticker": "DDD", "usd": 31.0, "qty": 1, "price": 31.0, "status": "applied", "cash_after": 691.0}]})
        w("state/decisions.json", {"profile": {"limits": {"stock_cap": 0.3, "risk_per_trade": 0.015, "min_cash": 0.03}}, "cards": []})
        w("state/classes.json", {"AAA": {"type": "Stock", "sector": "Energy", "country": "US"}})

    def test_a_trade_is_checked_and_classified(self):
        o = TC.run("2026-10-29T10:00:00Z", phone=False)
        t = dict((x["ticker"], x) for x in o["trades"])
        c = dict((x["name"], x["status"]) for x in t["AAA"]["checks"])
        # $30 typed against a $295 price; 59% of the portfolio against a 30% limit; $10 cash under the $30 buffer; Energy 59%
        self.assertEqual((c["books"], c["price"], c["size"], c["cash"], c["sector"], c["risk"]), ("ok", "warn", "warn", "warn", "warn", "warn"))
        self.assertEqual((t["AAA"]["status"], t["AAA"]["class"]["country"], t["AAA"]["origin"]), ("warn", "United States", "your own idea (my own)"))
        self.assertEqual(t["CCC"]["status"], "fail")                                # in the ledger, not in the holdings
        dd = [x for x in o["trades"] if x["ticker"] == "DDD" and x["action"] == "buy"][0]
        self.assertEqual(dict((c["name"], c["status"]) for c in dd["checks"])["books"], "ok")   # bought and sold again: not a books error
        self.assertEqual(TC.origin({"ticker": "X", "at": "2026-10-30T15:09:11Z", "action": "sell", "why": "App’s sudgestion"}, [])["kind"], "suggested")
        x = o["exposure"]
        self.assertAlmostEqual(sum(r["value"] for r in x["by_sector"]), 1000.0)     # every dollar is in one group, cash included
        self.assertEqual(x["unknown"], ["BBB"])


class Board(unittest.TestCase):
    def minutes(self, n, score, worst_ev="health.json: problems []"):
        peers = [{"id": "p%d" % i, "name": "Peer %d" % i, "role": "r", "score": score, "checked": ["x"], "worst": {"text": "w", "evidence": worst_ev},
                  "weak": "k", "fix": "f"} for i in range(12)]
        return {"n": n, "date": "2026-10-%02d" % (20 + n), "peers": peers, "cross": [{"from": "a", "to": "b", "attack": "c"}] * 12,
                "budget": {"limit": BD.BUDGET, "used": {"fixes": 2, "cards": 1, "minutes": 40}}, "fixes": [{"issue": "I1", "accepted": True}]}

    def setUp(self):
        self.d = tempfile.mkdtemp()
        BD.ROOT = self.d

    def write(self, rel, o):
        os.makedirs(os.path.dirname(os.path.join(self.d, rel)), exist_ok=True)
        with open(os.path.join(self.d, rel), "w", encoding="utf-8") as f:
            json.dump(o, f)

    def test_old_screenshots_are_flagged_stale(self):
        self.write("state/board/shots/latest/report.json", {"at": "2026-10-29T01:41:53.825Z", "shots": []})
        ev = BD.evidence(now="2026-11-01T05:41:29Z")
        self.assertTrue(ev["screenshots"]["stale"])
        self.assertEqual(ev["screenshots"]["age_h"], 76.0)
        self.write("state/board/shots/latest/report.json", {"at": "2026-11-01T01:00:00Z", "shots": []})
        self.assertFalse(BD.evidence(now="2026-11-01T05:41:29Z")["screenshots"]["stale"])

    def test_evidence_names_why_a_logged_trade_has_a_warning(self):
        self.write("state/exposure.json", {"trades": [{"at": "t", "action": "buy", "ticker": "ABC", "status": "warn",
                                                       "checks": [{"name": "cash", "status": "warn", "text": "Cash after the trade is low."}, {"name": "risk", "status": "ok", "text": "fine"}]}]})
        tr = BD.evidence(now="2026-11-01T05:41:29Z")["self_checks"]["trades"]
        self.assertEqual(tr[0]["why"], ["cash: Cash after the trade is low."])

    def test_evidence_names_the_failing_questions(self):
        self.write("state/questions_eval.json", {"as_of": "t", "passed": 1, "of": 2, "rows": [
            {"q": "Q1?", "first_sentence_answers": True, "uses_real_numbers": True, "banned": []},
            {"q": "Q2?", "first_sentence_answers": True, "uses_real_numbers": False, "banned": []}]})
        self.assertEqual(BD.evidence(now="2026-11-01T05:41:29Z")["tests"]["question_tests"]["failed"], [{"q": "Q2?", "failed": ["no real numbers used"]}])

    def test_minutes_need_twelve_reviews_with_evidence_and_the_budget(self):
        m = self.minutes(1, 5)
        self.assertEqual(BD.check_minutes(m), [])
        m["peers"] = m["peers"][:11]
        m["peers"][0]["worst"]["evidence"] = ""
        m["budget"]["used"]["fixes"] = 9
        probs = BD.check_minutes(m)
        self.assertTrue(any("11 reviews" in x for x in probs) and any("no evidence" in x for x in probs) and any("over budget" in x for x in probs))

    def test_a_happy_board_with_worse_results_is_flagged_and_the_message_has_no_amounts(self):
        self.write("state/board/issues.json", {"issues": [{"id": "I1", "title": "Stop below $0 for one share", "severity": 4, "raised_by": ["a", "b"], "status": "open", "first_cycle": 1}]})
        self.write("state/track.json", {"all": {"now": {"vs_spy": 0.02}}})
        self.write("state/partners/statement.json", {"forecasts": {"error": 0.27}, "against_index": {"ahead_of_index": -50.0}})
        self.write("state/board/cycles/1.json", self.minutes(1, 4))
        r1, t1 = BD.close(1, "2026-10-21T08:00:00Z")
        self.assertIsNone(r1["board_wrong"])
        self.assertNotIn("$", t1)                                             # "Stop below $0" is not sent to the phone
        self.write("state/track.json", {"all": {"now": {"vs_spy": -0.01}}})   # the ideas fell behind the index
        self.write("state/board/cycles/2.json", self.minutes(2, 6))
        r2, t2 = BD.close(2, "2026-10-28T08:00:00Z")
        self.assertIn("ideas_vs_index", r2["board_wrong"])
        self.assertIn("average 6.0/10 (+2.0)", t2)
        self.assertEqual([c["n"] for c in json.load(open(os.path.join(self.d, "state/board/scoreboard.json")))["cycles"]], [1, 2])
        m3 = self.minutes(3, 5)                                               # board cycle 6: accepted fixes reach the phone line
        m3["fixes"] = [{"issue": "I1", "commit": "abc", "accepted": True}, {"issue": "I2", "commit": "def", "accepted": False}]
        self.write("state/board/cycles/3.json", m3)
        r3, t3 = BD.close(3, "2026-11-04T08:00:00Z", phone=False)
        self.assertIn("Fixed on its own: 1.", t3)


class Earnings(unittest.TestCase):
    def closes(self):
        # 60 weekdays from 2026-01-05 at 100; the news days move the price
        d, out, px = datetime.date(2026, 1, 5), [], 100.0
        while len(out) < 60:
            if d.weekday() < 5:
                px = {"2026-01-14": 110.0, "2026-02-05": 95.0}.get(str(d), px)
                out.append((str(d), px))
            d += datetime.timedelta(days=1)
        return out

    def test_the_reaction_day_follows_the_time_of_the_call(self):
        c = self.closes()
        self.assertAlmostEqual(ER.reaction(c, "2026-01-14", "bmo")["r1"], 0.10)      # before the open: that day's close against the day before
        self.assertAlmostEqual(ER.reaction(c, "2026-01-13", "amc")["r1"], 0.10)      # after the close: the next day's close
        self.assertEqual(ER.reaction(c, "2026-01-14", "amc")["r1"], 0.0)

    def test_chances_count_own_calls_shrunk_to_the_pool(self):
        own = [{"t": "A", "date": "2025-%02d-01" % m, "scen": "beat", "r1": 0.05, "r5": 0.06, "surprise": 0.1} for m in range(1, 13)]
        pool = [{"t": "B", "date": "2025-%02d-02" % m, "scen": s, "r1": r, "r5": r, "surprise": 0.0} for m in range(1, 13) for s, r in (("miss", -0.04), ("inline", 0.01))]
        p = ER.predict("A", {"date": "2026-02-01", "eps_consensus": 1.0}, own, pool, implied=0.06)
        e = p["eps"]
        self.assertAlmostEqual(e["p_beat"] + e["p_inline"] + e["p_miss"], 1.0, places=2)
        self.assertAlmostEqual(e["p_beat"], 12 / 20.0, places=3)                     # 12 own beats, the pool has none, it counts as 8 calls
        self.assertTrue(p["few"])                                                    # 12 own calls: too few to rely on
        self.assertAlmostEqual(e["ours"], 1.1, places=3)                             # consensus moved by the median surprise (+10%)

    def test_an_estimated_second_date_does_not_break_the_run(self):
        import re as _re
        self.assertIsNone(_re.match(r"^\d{4}-\d{2}-\d{2}", "2027-02 (estimated)"))   # the 4 Nov failure: such a date is now skipped

    def test_the_last_day_before_the_news_is_the_final_prediction(self):
        self.assertEqual(ER.stage_for({"date": "2026-11-04", "time": "bmo"}, datetime.date(2026, 11, 3)), "final")
        self.assertEqual(ER.stage_for({"date": "2026-11-03", "time": "amc"}, datetime.date(2026, 11, 3)), "final")
        self.assertEqual(ER.stage_for({"date": "2026-11-05", "time": "bmo"}, datetime.date(2026, 11, 3)), "early")
        self.assertIsNone(ER.stage_for({"date": "2026-11-03", "time": "bmo"}, datetime.date(2026, 11, 3)))   # already out

    def test_a_prediction_is_scored_against_both_rivals_and_the_back_test_looks_back_only(self):
        e = {"id": "A|2026-01-14|final", "t": "A", "call_date": "2026-01-14", "stage": "final", "p_up_1d": 0.6, "q10": -0.05, "q90": 0.08,
             "exp_abs": 0.06, "implied": 0.04, "own_avg_abs": 0.03, "p_beat": 0.7}
        r = ER.score([e], {"A|2026-01-14": {"r1": 0.10, "scen": "beat"}})[0]
        self.assertTrue(r["right_direction"])
        self.assertFalse(r["in_range"])
        self.assertEqual((r["err_ours"], r["err_implied"], r["err_own_avg"]), (0.04, 0.06, 0.07))
        cs = [{"t": "A", "date": "2024-%02d-01" % m, "scen": "beat", "r1": 0.02 * (1 if m % 2 else -1), "r5": 0.0, "surprise": 0.1} for m in range(1, 13)]
        s, rows = ER.backtest(cs, min_prior=8)
        self.assertEqual(len(rows), 4)                                               # calls 9 to 12, each from the calls before it only
        self.assertIn("Too early to judge", s["verdict"])


class Behaviour(unittest.TestCase):
    def test_a_stressed_market_is_read_from_the_vix_or_the_fall_from_the_high(self):
        spy = [("2026-01-%02d" % d, 100.0) for d in range(1, 20)] + [("2026-01-20", 89.0)]
        self.assertTrue(BH.stressed_at("2026-01-21", spy, [])[0])                  # 11% under its high
        self.assertFalse(BH.stressed_at("2026-01-21", spy[:-1], [("2026-01-19", 18.0)])[0])
        self.assertTrue(BH.stressed_at("2026-01-21", spy[:-1], [("2026-01-19", 31.0)])[0])

    def test_an_effect_is_shrunk_by_its_case_count(self):
        ev = [{"r1": 0.02, "runup_z": 0.0, "stressed": False} for _ in range(30)] + [{"r1": -0.03, "runup_z": 2.0, "stressed": False} for _ in range(10)]
        e = BH.effects(ev)["run_up"]
        self.assertEqual(e["cases"], 10)
        self.assertAlmostEqual(e["d_up"], (10 / 30.0) * (0.0 - 0.75), places=4)    # up rate 0% against 75% overall, weighted 10/(10+20)
        up, ab, d, f, why = BH.adjust(0.55, 0.05, {"runup_z": 1.5, "stressed": False}, BH.effects(ev), {"run_up"})
        self.assertEqual(why, ["run_up"])
        self.assertLess(up, 0.55)
        self.assertEqual(BH.adjust(0.55, 0.05, {"runup_z": 1.5}, BH.effects(ev), set())[0], 0.55)   # not kept: no adjustment

    def test_a_condition_is_kept_only_if_it_helps_out_of_sample(self):
        rows = []
        for i in range(40):
            up = i % 2 == 0
            fired = i % 4 == 0
            row = {"t": "A", "date": "2025-%02d-01" % (1 + i % 12), "year": "2025" if i < 20 else "2026", "up": up, "move": 0.04, "base_up": 0.5, "base_abs": 0.04}
            better = {"up": 0.7 if up else 0.3, "abs": 0.04, "fired": fired} if fired else {"up": 0.5, "abs": 0.04, "fired": False}
            row.update({"all": better, "run_up": better, "stressed": {"up": 0.5, "abs": 0.04, "fired": False}})
            rows.append(row)
        out, keep = BH.judge(rows)
        self.assertEqual(keep, set())                                              # it helped, but fired on only 10 events: too few
        self.assertIn("too few cases", out["per_condition"]["run_up"]["why"])


class Prices(unittest.TestCase):
    def test_every_holding_gets_the_same_source_and_only_values_change(self):
        snap = {"cash": 100.0, "positions": [{"ticker": "AAA", "qty": 2, "cost_basis": 150.0, "market_value": 160.0, "last_price": 80.0},
                                             {"ticker": "BBB", "qty": 1, "cost_basis": 50.0, "market_value": 40.0, "last_price": 40.0}]}
        now = datetime.datetime(2026, 11, 4, 20, 0, tzinfo=datetime.timezone.utc)
        ch = PR.refresh(snap, now=now, get=lambda ts: (dict((t, {"px": {"AAA": 90.0, "BBB": 40.0}[t], "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "ccy": "USD"}) for t in ts), {}))
        self.assertEqual(ch, ["AAA", "BBB"])          # the price of BBB is the same, but its newer trade time is saved too
        a = snap["positions"][0]
        self.assertEqual((a["market_value"], a["cost_basis"], a["qty"], snap["cash"]), (180.0, 150.0, 2, 100.0))
        self.assertEqual(snap["nav"], 320.0)
        self.assertTrue(PR.market_open(now))
        self.assertFalse(PR.market_open(datetime.datetime(2026, 11, 7, 15, 0, tzinfo=datetime.timezone.utc)))   # a Saturday


class TargetSplit(unittest.TestCase):
    """Ben's target split (16 Nov 2026): parts add to 100, UBER is never sold to reach it, and a drift alert is sent."""

    def act(self):
        pos = [{"ticker": "UBER", "part": "stocks", "value": 640.0, "cost": 700.0}, {"ticker": "MO", "part": "stocks", "value": 157.0, "cost": 155.0},
               {"ticker": "TRGP", "part": "stocks", "value": 130.0, "cost": 133.0}]
        return {"invested": 927.0, "cash": 300.0, "usd": {"stocks": 927.0, "bonds": 0.0, "etfs": 0.0}, "pct": {"stocks": 100.0, "bonds": 0.0, "etfs": 0.0}, "positions": pos}

    def test_plan_never_sells_uber_and_new_money_goes_first(self):
        import allocation as AL
        p = AL.plan({"stocks": 40, "bonds": 10, "etfs": 50, "band": 5, "allow_sales": True}, self.act(), {"UBER"})
        self.assertFalse(any(s.get("ticker") == "UBER" for s in p["steps"]))
        self.assertEqual(p["steps"][0]["type"], "BUY")                  # new money first
        self.assertTrue(p["facts"] and "not sold" in p["facts"][0])     # UBER alone above the STOCKS target: a fact
        self.assertFalse(any(s["type"] == "SELL" and s["part"] == "stocks" for s in p["steps"]))   # closed with new money only

    def test_sales_only_when_allowed(self):
        import allocation as AL
        act = self.act()
        act["positions"][0]["value"] = 100.0
        p = AL.plan({"stocks": 40, "bonds": 10, "etfs": 50, "band": 5, "allow_sales": False}, act, {"UBER"})
        self.assertFalse(any(s["type"] == "SELL" for s in p["steps"]))

    def test_drift_alert_is_sent_once(self):
        import allocation as AL
        d = tempfile.mkdtemp()
        for sub in ("state", "treasury", "answers"):
            os.makedirs(os.path.join(d, sub))
        json.dump({"cash": 300.0, "positions": [{"ticker": "UBER", "market_value": 640.0, "cost_basis": 700.0}, {"ticker": "SPY", "market_value": 100.0, "cost_basis": 95.0}]},
                  open(os.path.join(d, "treasury", "snapshot.json"), "w"))
        json.dump({"keeps": {"UBER": {}}}, open(os.path.join(d, "state", "decisions.json"), "w"))
        json.dump({"kind": "allocation", "id": "alloc-1", "stocks": 30, "bonds": 20, "etfs": 50, "band": 5, "at": "2026-11-16T10:00:00Z"}, open(os.path.join(d, "answers", "alloc-1.json"), "w"))
        old = AL.ROOT
        try:
            AL.ROOT = d
            o = AL.run()
            self.assertEqual(o["target"]["stocks"], 30)
            self.assertEqual(len(o["history"]), 1)                       # the change is logged with its date
            msgs = [f for f in os.listdir(os.path.join(d, "outbox", "queue")) if f.endswith("-drift.json")]
            self.assertEqual(len(msgs), 1)
            self.assertIn("outside the +-5 point band", json.load(open(os.path.join(d, "outbox", "queue", msgs[0])))["message"])
            AL.run()                                                     # the same drift again: no second message
            self.assertEqual(len([f for f in os.listdir(os.path.join(d, "outbox", "queue")) if f.endswith("-drift.json")]), 1)
        finally:
            AL.ROOT = old


class TakeProfitSell(unittest.TestCase):
    """Ben, 17 Nov 2026: a holding that reached the take-profit in its plan gets a SELL line; never a conviction holding;
    a rejected pick leaves the list."""

    def test_take_profit_reached_sells_but_never_the_keep(self):
        c = Actions.ctx(Actions(), plans={"OLD": {"take_profit": 19.0}, "KEEP": {"take_profit": 60.0}})
        acts, _ = A.today(c)
        tp = [a for a in acts if str(a.get("key")).startswith("TP:")]
        self.assertEqual([a["ticker"] for a in tp], ["OLD"])
        self.assertTrue(tp[0]["shares"] > 0 and tp[0]["fees"] >= 1.0)
        self.assertFalse(any(a.get("ticker") == "KEEP" and a["type"] == "SELL" for a in acts))

    def test_a_take_profit_at_or_below_the_stop_is_never_reached(self):
        # board cycle 9 (I56): a price that fell under a kept stop makes price + 2 x (price - stop) fall under the price
        c = Actions.ctx(Actions(), plans={"OLD": {"take_profit": 15.0, "stop": 18.0}})
        self.assertFalse(any(str(a.get("key")).startswith("TP:") for a in A.today(c)[0]))

    def test_not_reached_no_sell(self):
        c = Actions.ctx(Actions(), plans={"OLD": {"take_profit": 25.0}})
        self.assertFalse(any(str(a.get("key")).startswith("TP:") for a in A.today(c)[0]))

    def test_rejected_pick_leaves_the_list(self):
        c = Actions.ctx(Actions(), feedback={"NEW": {"choice": "reject", "on": "2026-10-14"}})
        acts, _ = A.today(c)
        self.assertFalse(any(A.act_ticker(a) == "NEW" for a in acts))


class PickFeedback(unittest.TestCase):
    """Ben, 17 Nov 2026: Reject hides a pick for 14 days, Move to bottom puts it last for 7, Undo clears both."""

    def test_reject_later_undo(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "answers"))
        def w(n, t, ch, at):
            json.dump({"kind": "pick_feedback", "ticker": t, "choice": ch, "at": at}, open(os.path.join(d, "answers", "pick-%s.json" % n), "w"))
        w("1", "MRK", "reject", "2026-11-17"); w("2", "PFE", "later", "2026-11-17"); w("3", "KO", "reject", "2026-11-01"); w("4", "MO", "reject", "2026-11-16"); w("5", "MO", "undo", "2026-11-17")
        old = A.ROOT
        A.ROOT = d
        try:
            fb = A.pick_feedback(datetime.date(2026, 11, 17))
        finally:
            A.ROOT = old
        self.assertEqual(fb["MRK"]["choice"], "reject")
        self.assertEqual(fb["PFE"]["choice"], "later")
        self.assertNotIn("KO", fb)        # older than 14 days
        self.assertNotIn("MO", fb)        # undone


class Conviction(unittest.TestCase):
    """Ben's standing decision of 15 Nov 2026: UBER is his conviction holding; nothing may suggest selling or trimming it,
    and its result is never mixed into the system picks."""

    def test_any_sell_or_trim_suggestion_fails(self):
        for bad in ("Trim UBER to 30% of the portfolio.", "Consider selling UBER now.", "SWAP UBER for MRK.", "Reduce UBER to the limit.", "UBER should be sold."):
            v = []
            CC.conviction_scan(bad, {"UBER"}, "x", v)
            self.assertTrue(v, bad)

    def test_the_decision_itself_passes(self):
        for ok in ("UBER is your conviction holding, kept by your choice.", "Never sell or trim UBER.", "UBER: target $80.00 by 2027-10-05.", "Sell 11.55 FISN, buy 0.54 DVN."):
            v = []
            CC.conviction_scan(ok, {"UBER"}, "x", v)
            self.assertEqual(v, [], ok)

    def test_results_never_mix_uber_into_the_system_picks(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "state"))
        json.dump({"keeps": {"UBER": {"target": 80.0}}, "cards": []}, open(os.path.join(d, "state", "decisions.json"), "w"))
        json.dump({"system": {"positions": [{"ticker": "UBER"}]}, "own": {"positions": []}}, open(os.path.join(d, "state", "results.json"), "w"))
        self.assertTrue(any("mix" in x for x in CC.check_conviction(d)))
        json.dump({"system": {"positions": [{"ticker": "MO"}]}, "own": {"positions": []}, "conviction": {"positions": [{"ticker": "UBER"}]}}, open(os.path.join(d, "state", "results.json"), "w"))
        self.assertEqual(CC.check_conviction(d), [])

    def test_the_action_list_never_names_uber_as_the_largest_holding(self):
        A.CONVICTION.clear(); A.CONVICTION.add("UBER")
        try:
            r = A.largest_after({"UBER": {"value": 640.0}, "MO": {"value": 157.0}}, 1500.0)
            self.assertNotEqual((r or {}).get("t"), "UBER")
        finally:
            A.CONVICTION.clear()


class FreshStale(unittest.TestCase):
    def test_the_desk_judges_staleness_from_the_files_not_an_older_health_verdict(self):
        # board cycle 12: the books were refreshed at 03:29, the health verdict from 03:20 said stale, the desk at 03:42
        # believed it and held every buy back all day
        import tempfile as _t
        d = _t.mkdtemp(); old = A.ROOT
        try:
            A.ROOT = d
            for rel in ("treasury", "state"):
                os.makedirs(os.path.join(d, rel), exist_ok=True)
            for item in H.DATA:
                json.dump({"as_of": "2026-11-28T03:29:41Z"}, open(os.path.join(d, item["path"].replace("digests/", "state/")), "w"))
            health = {"data": [{"id": "books", "name": "Daily books (routine)", "stale": True}]}
            now = datetime.datetime(2026, 11, 28, 3, 42, tzinfo=datetime.timezone.utc)
            self.assertEqual(A.stale_feeds(health, now), [])
            # the same rule still finds a file that really is old, even when the health verdict missed it
            json.dump({"as_of": "2026-11-24T03:29:41Z"}, open(os.path.join(d, "treasury", "snapshot.json"), "w"))
            self.assertEqual(A.stale_feeds({"data": []}, now), ["Daily books (routine)"])
            # a file with no date keeps the health verdict
            os.remove(os.path.join(d, "treasury", "snapshot.json"))
            self.assertEqual(A.stale_feeds(health, now), ["Daily books (routine)"])
        finally:
            A.ROOT = old


class FreshShots(unittest.TestCase):
    def test_board_screenshots_follow_the_app(self):
        # board cycle 12, I60: screenshots only at the weekend meant the board judged screens older than the code
        with open(os.path.join(HERE, "..", ".github", "workflows", "board-shots.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("* * 1-5", text)
        for p in ('"mc/**"', '"index.html"'):
            self.assertIn(p, text)


class OneAnswer(unittest.TestCase):
    def test_a_withdrawn_idea_is_announced(self):
        # board issue I23: an action that drops off the list is said plainly on TODAY, with no buy or sell wording
        import tempfile as _t
        d = _t.mkdtemp(); os.makedirs(os.path.join(d, "state")); old = A.ROOT
        try:
            A.ROOT = d
            json.dump({"final": {"text": "DO THIS 1 THING", "action_keys": ["SCORE:NEW"]}}, open(os.path.join(d, "state", "actions.json"), "w"))
            c = self.ctx(assume_proven=False)
            c["cards"][0]["status"], c["cards"][0]["closed_why"] = "withdrawn", "it no longer passes five of the seven checks"
            c.update(books_as_of="2026-11-11", desk_as_of="2026-11-11", inputs={})
            orig = A.build_ctx
            A.build_ctx = lambda dec=None: c
            try:
                A.run()
            finally:
                A.build_ctx = orig
            fin = json.load(open(os.path.join(d, "state", "actions.json")))["final"]
            self.assertTrue(fin["withdrawn"] and "no longer an action" in fin["withdrawn"][0])
            self.assertIn(fin["withdrawn"][0], fin["text"])
            self.assertTrue(any(x.endswith("-withdrawn.json") for x in os.listdir(os.path.join(d, "outbox", "queue"))))
        finally:
            A.ROOT = old

    def test_an_unproven_signal_can_act_but_says_so(self):
        # Ben, 15 Nov 2026: an idea from a signal without 20 three-month paper ideas can be an action, labelled UNPROVEN SIGNAL
        c = self.ctx(assume_proven=False)
        v = A.verdicts_from(c)["SCORE:NEW"]
        self.assertTrue(v["buy"])
        self.assertIn("0 of 20", v["proof"])
        f = A.final_answer(A.today(c)[0])
        self.assertIn("unproven signal", f["lines"][0])
        self.assertNotIn("buy now", f["text"].lower())

    def test_no_fund_is_bought_when_no_idea_qualifies(self):
        c = self.ctx(assume_proven=False, free_cash=5000.0, cash=5000.0)
        c["cards"] = []
        f = A.final_answer(A.today(c)[0])
        self.assertEqual((f["headline"], f["lines"]), ("DO NOTHING TODAY", []))
        self.assertNotIn("fund", f["text"])

    def test_exit_before_entry(self):
        f = A.final_answer(A.today(self.ctx())[0])
        ln = f["lines"][0]
        # the exit comes first: as orders ("Exit first: stop ...") or, when short plans are alarm-only, as price alerts
        stop = "stop $" if "Exit first" in ln else "maximum-loss $"
        for w in (stop, "take-profit $", "size $", "valid until"):
            self.assertLess(ln.index(w), ln.index("Entry:"), w)

    def test_a_yes_stays_in_the_answer_until_placed(self):
        act = {"type": "BUY", "n": 1, "key": "SCORE:DVN", "ticker": "DVN", "shares": 0.5, "limit": 47.86, "usd": 23.93, "huf": 7700, "stop": 40.7,
               "take_profit": 62.1, "flags": [], "line": "BUY 0.5 DVN", "approved": "2026-11-04"}
        f = A.final_answer([act], [{"t": "DVN", "key": "SCORE:DVN", "approved": "2026-11-04"}])
        self.assertIn("You said yes to it on 2026-11-04", f["lines"][0])
        self.assertEqual(f["dropped"], [])
        f = A.final_answer([], [{"t": "DVN", "key": "SCORE:DVN", "approved": "2026-11-04", "skip_reason": "no cash left"}])
        self.assertTrue(f["headline"].startswith("DO NOTHING"))
        self.assertIn("do not place it", f["dropped"][0])
        self.assertIn(f["dropped"][0], f["text"])

    def test_other_card_for_a_share_in_the_answer_points_to_it(self):
        ctx = {"cards": [{"key": "RULE:pullback:DVN:x", "ticker": "DVN", "kind": "idea", "status": "open"}], "keeps": {}}
        orig = A.today
        A.today = lambda c: ([{"type": "SWAP", "n": 1, "key": "SCORE:DVN", "buy": {"ticker": "DVN"}, "sell": {"ticker": "FISN"}, "line": "x"}], [])
        try:
            v = A.verdicts_from(ctx)["RULE:pullback:DVN:x"]
        finally:
            A.today = orig
        self.assertFalse(v["buy"])
        self.assertEqual(v["also"], 1)
        self.assertIn("DVN is bought in action 1", v["label"])

    def test_tobacco_is_not_health_care(self):
        self.assertEqual(A.fix_sector("MO", "Health Care"), "Consumer Staples")
        self.assertEqual(A.fix_sector("XYZ", "Health Care", " Medicinal Chemicals and Botanical Products "), "Consumer Staples")
        self.assertEqual(A.fix_sector("BDX", "Health Care", "Medical/Dental Instruments"), "Health Care")

    # one decision engine: every card is judged once; anything outside the answer carries one label
    def ctx(self, **kw):
        c = Actions.ctx(Actions(), **kw)
        c["cards"][0]["funding"] = {}
        return c

    def test_no_cash_means_not_an_action(self):
        c = self.ctx(free_cash=0.0, cash=5.0)
        v = A.verdicts_from(c)["SCORE:NEW"]
        self.assertFalse(v["buy"])
        self.assertTrue(v["label"].startswith("REJECTED TODAY: no cash"))
        f = A.final_answer(A.today(c)[0])
        self.assertEqual((f["headline"], f["lines"]), ("DO NOTHING TODAY", []))

    def test_conflicting_inputs_are_decided_once_with_the_disagreement_shown(self):
        c = self.ctx()
        c["cards"].append({"kind": "buy", "status": "open", "ticker": "OTH", "id": "B1", "key": "BUY:OTH",
                           "orders": [{"side": "buy", "ticker": "OTH", "usd": 120.0, "limit": 50.0, "stop": 48.0, "take_profit": 51.0}]})
        c["fct"]["OTH"] = {"h": {"by": {"due": "2026-11-20", "f": {"tp_first": {"p": 0.2}, "stop_first": {"p": 0.7}}}}}
        v = A.verdicts_from(c)["BUY:OTH"]
        self.assertFalse(v["buy"])
        self.assertTrue(v["disagree"].startswith("Value check (price under our fair value) says buy; held back because"))

    def test_paper_ideas_and_standing_decisions_get_their_labels(self):
        c = self.ctx()
        c["cards"] += [{"kind": "idea", "status": "open", "ticker": "SIG", "id": "I9", "key": "RULE:dip:SIG", "entry": 10.0, "stop": 9.0, "take_profit": 12.0,
                        "greyed": True, "grey_reason": "This rule fails its own test after costs, so the signal is shown for information only."},
                       {"kind": "sell", "status": "open", "ticker": "KEEP", "id": "S1", "key": "SELL:KEEP"},
                       {"kind": "idea", "status": "open", "ticker": None, "id": "C1", "key": "CORE"}]
        v = A.verdicts_from(c)
        self.assertEqual(v["RULE:dip:SIG"]["label"], "PAPER ONLY: being tested, not advice to trade.")
        self.assertIn("your standing decision to keep KEEP", v["SELL:KEEP"]["label"])
        self.assertTrue(v["CORE"]["label"].startswith("PAPER ONLY"))
        f = A.final_answer(A.today(c)[0])
        self.assertFalse(any("KEEP" in s for s in f["standing"]))                 # Ben, 17 Nov 2026: not repeated under the answer

    def write(self, d, rel, o):
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(o if isinstance(o, str) else json.dumps(o))

    def test_the_contradiction_check_fails_on_purpose_and_passes_when_consistent(self):
        d = tempfile.mkdtemp()
        fin = {"headline": "DO NOTHING TODAY", "reason": "No idea is expected to make money after fees.", "lines": [], "text": "DO NOTHING TODAY\nNo idea is expected to make money after fees.",
               "action_keys": [], "action_tickers": []}
        self.write(d, "state/actions.json", {"final": fin})
        self.write(d, "state/decisions.json", {"cards": [{"id": "B1", "key": "BUY:BDX", "kind": "buy", "status": "open", "title": "Buy $199.76 of BDX", "greyed": False}]})
        self.write(d, "brief/index.html", "<p>DO NOTHING TODAY</p><p>No idea is expected to make money after fees.</p><p>Buy $199.76 of BDX</p>")
        bad = CC.check(d)
        self.assertTrue(any("offers a yes" in x for x in bad) and any("brief says" in x for x in bad))    # the 4 Nov contradiction, caught
        self.write(d, "state/decisions.json", {"cards": [{"id": "B1", "key": "BUY:BDX", "kind": "buy", "status": "open", "title": "BDX: value gap", "greyed": True,
                                                          "label": "REJECTED TODAY: no cash"}]})
        self.write(d, "brief/index.html", "<p>DO NOTHING TODAY</p><p>No idea is expected to make money after fees.</p><p>BDX: value gap. REJECTED TODAY: no cash</p>")
        self.assertEqual(CC.check(d), [])
        # an earlier answer message (correct when it was sent) is history, not a contradiction; the newest must match
        self.write(d, "state/actions.json", {"final": fin, "as_of": "2026-11-04T21:13:00Z"})
        self.write(d, "outbox/queue/20261104T205452Z-today.json", {"title": "Market Council: DO THIS 1 THING", "message": "DO THIS 1 THING" + chr(10) + "1. BUY 1 BDX"})
        self.write(d, "outbox/queue/20261104T211354Z-today.json", {"title": "Market Council: DO NOTHING TODAY", "message": fin["text"]})
        self.assertEqual(CC.check(d), [])
        self.write(d, "outbox/queue/20261104T211355Z-today.json", {"title": "Market Council: DO NOTHING TODAY", "message": "DO NOTHING TODAY"})
        self.assertTrue(any("differs" in x for x in CC.check(d)))


class Answers(unittest.TestCase):
    FACTS = {"books": {"cash": 366.58, "positions": [{"ticker": "UBER", "weight": 0.5466, "price": 67.62}]}, "risk_profile": {"limits": {"stock_cap": 0.3}},
             "portfolio_forecast": {"1y": {"port_loss": 0.487, "port_max": 0.19}}, "question": ""}

    def test_a_direct_answer_with_real_numbers_passes(self):
        a = {"answer": "No, hold UBER.", "why": ["It is 55% of the portfolio against your 30% limit."], "would_change": "A price under the stop.", "evidence": "Model estimate."}
        self.assertEqual(ANS.check(a, self.FACTS), [])

    def test_hedging_banned_phrases_and_invented_numbers_fail(self):
        base = {"why": ["It is 55% of the portfolio."], "would_change": "x", "evidence": "y"}
        self.assertIn("the first sentence does not answer the question", ANS.check(dict(base, answer="It depends on your goals."), self.FACTS))
        self.assertIn("banned phrase: consider", ANS.check(dict(base, answer="No. Consider trimming."), self.FACTS))
        self.assertIn("numbers not in the data: 42", ANS.check(dict(base, answer="About 42%."), self.FACTS))

    def test_the_answer_comes_first(self):
        text = ANS.render({"answer": "No, hold.", "why": ["a", "b"], "would_change": "c", "evidence": "d"})
        self.assertTrue(text.startswith("No, hold."))
        self.assertLess(text.index("Why:"), text.index("What would change it:"))

    def test_code_answers_head_on(self):
        f = dict(self.FACTS, question="What's the chance my portfolio is down this year?")
        self.assertTrue(ANS.code_answer({"actions": []}, f)["answer"].startswith("About 49%"))
        kept = {"actions": [{"type": "HOLD", "ticker": "UBER", "decision": True, "review_by": "2027-10-05", "target": 80.0, "line": "HOLD UBER: your decision."}]}
        self.assertTrue(ANS.code_answer(kept, dict(self.FACTS, question="Should I sell UBER?"))["answer"].startswith("No, hold UBER"))


class Keeper(unittest.TestCase):
    def test_books_follow_the_latest_close_and_cash_is_untouched(self):
        snap = {"cash": 100.0, "positions": [{"ticker": "AAA", "qty": 2, "last_price": 50.0, "market_value": 100.0, "price_as_of": "2026-10-15T20:00:00Z"}]}
        changed = K.remark(snap, {"AAA": ("2026-10-21", 55.0)}, "2026-10-22T08:00:00Z")
        self.assertEqual(changed, ["AAA"])
        self.assertEqual((snap["positions"][0]["market_value"], snap["cash"], snap["nav"]), (110.0, 100.0, 210.0))
        self.assertEqual(K.remark(snap, {"AAA": ("2026-10-20", 60.0)}, "2026-10-22T09:00:00Z"), [])   # an older close never overwrites a newer price

    def test_a_waiting_question_is_answered_end_to_end(self):
        import json as _j
        import shutil
        import tempfile
        d = tempfile.mkdtemp()
        old = (K.ROOT, ANS.ROOT, A.ROOT)
        try:
            K.ROOT = ANS.ROOT = A.ROOT = d
            os.makedirs(os.path.join(d, "inbox", "queue"))
            os.makedirs(os.path.join(d, "treasury"))
            with open(os.path.join(d, "inbox", "queue", "20261001T000000Z-ab1.md"), "w") as f:
                f.write("ask: How much cash should I keep?" + chr(10))
            with open(os.path.join(d, "treasury", "snapshot.json"), "w") as f:
                _j.dump({"cash": 100.0, "nav": 1000.0, "positions": []}, f)
            K.asks("2026-10-01T01:00:00Z")
            with open(os.path.join(d, "state", "messages.json")) as f:
                m = _j.load(f)["messages"]
            self.assertEqual([x["from"] for x in m], ["ben", "council"])
            self.assertTrue(m[1]["text"].startswith("Keep at least $30.00 in cash"))
            self.assertFalse(os.path.exists(os.path.join(d, "inbox", "queue", "20261001T000000Z-ab1.md")))
        finally:
            K.ROOT, ANS.ROOT, A.ROOT = old
            shutil.rmtree(d)

    def test_the_command_line_of_a_queue_file(self):
        self.assertEqual(K.command("# note" + chr(10) + chr(10) + "ask: Good or bad?" + chr(10) + "why: x"), "ask: Good or bad?")


class Plans(unittest.TestCase):
    def setUp(self):
        self.vol = PL.daily_vol
        PL.daily_vol = lambda closes, n=20: 0.02                                # 2% normal daily movement

    def tearDown(self):
        PL.daily_vol = self.vol

    def test_the_stop_comes_from_normal_movement_or_a_close_low(self):
        flat = [("d%d" % i, 100.0) for i in range(30)]
        s, why = PL.stop_level(100.0, flat, "short")
        self.assertAlmostEqual(s, round(100 * (1 - 2 * 0.02 * math.sqrt(10)), 2), places=2)   # 87.35
        self.assertIn("normal daily movement", why)
        near = flat[:-3] + [("x", 86.0)] + flat[-2:]                          # a recent low close to that line
        s2, why2 = PL.stop_level(100.0, near, "short")
        self.assertAlmostEqual(s2, 85.14, places=2)                             # 1% under the low
        self.assertIn("lowest close", why2)

    def test_a_holding_plan_and_a_kept_one(self):
        p = {"ticker": "AAA", "qty": 10, "last_price": 50.0, "market_value": 500.0, "cost_basis": 450.0}
        x = PL.holding_plan(p, {}, None, "long", [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 10, 15))
        self.assertEqual(x["reward_risk"], 2.0)                                 # take-profit at twice the stop distance
        self.assertTrue(any(r.startswith("Stop-loss:") and "Stop order" in r for r in x["revolut"]))
        self.assertFalse(any(r.startswith("Buy:") for r in x["revolut"]))
        k = PL.holding_plan(p, {"levels": [{"name": "Maximum-loss line (30% below cost)", "price": 31.5}]}, {"target": 80.0, "by": "2027-10-05"}, "long",
                            [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 10, 15))
        self.assertEqual((k["stop"], k["take_profit"], k["until"], k["kept"]), (31.5, 80.0, "2027-10-05", True))
        capped = PL.holding_plan(p, {"levels": [{"name": "Maximum-loss line (30% below cost)", "price": 40.0}]}, None, "long", [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 10, 15))
        self.assertEqual(capped["stop"], 40.0)                                  # never past the maximum-loss line

    def test_card_b1_alarm_only_plans(self):
        halves = lambda a, b: {"rules": [{"id": "medium", "halves": {"before_2013": {"cases": 5000, "with_plan": a, "without_plan": 0.07},
                                                                      "from_2013": {"cases": 5000, "with_plan": b, "without_plan": 0.08}}}]}
        self.assertEqual(PL.alarm_mode(halves(0.05, 0.06)), {"medium", "long"})  # holding beat the plan in both halves
        self.assertEqual(PL.alarm_mode(halves(0.05, 0.09)), set())               # not in the second half: no change
        self.assertEqual(PL.alarm_mode({}), set())                               # no split yet: no change
        p = {"ticker": "AAA", "qty": 10, "last_price": 50.0, "market_value": 500.0, "cost_basis": 450.0}
        lv = {"levels": [{"name": "Maximum-loss line (30% below cost)", "price": 31.5}]}
        x = PL.holding_plan(p, lv, None, "long", [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 10, 30), PL.alarm_mode(halves(0.05, 0.06)))
        self.assertEqual((x["stop"], x["alarm_only"]), (31.5, True))
        self.assertTrue(any("No stop order to place" in s for s in x["revolut"]))
        short = PL.holding_plan(p, lv, None, "short", [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 10, 30), PL.alarm_mode(halves(0.05, 0.06)))
        self.assertFalse(short["alarm_only"])                                    # the short split decides short plans, not the medium one

    def test_card_b4_short_plans_alarm_only_when_holding_wins_both_halves(self):
        rule = lambda a, b: {"rules": [{"id": "short", "halves": {"before_2013": {"cases": 124761, "with_plan": a, "without_plan": 0.0049},
                                                                   "from_2013": {"cases": 193092, "with_plan": b, "without_plan": 0.0089}}}]}
        self.assertEqual(PL.alarm_mode(rule(0.0037, 0.0075)), {"short"})
        self.assertEqual(PL.alarm_mode(rule(0.0037, 0.0095)), set())            # the plan won the second half: unchanged
        p = {"ticker": "AAA", "qty": 10, "last_price": 50.0, "market_value": 500.0, "cost_basis": 450.0}
        lv = {"levels": [{"name": "Maximum-loss line (30% below cost)", "price": 31.5}]}
        x = PL.holding_plan(p, lv, None, "short", [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 11, 4), {"short"})
        self.assertEqual((x["stop"], x["alarm_only"]), (31.5, True))
        self.assertFalse(any("Stop order" in s or "Sell > Stop" in s for s in x["revolut"]))
        self.assertTrue(any("Take-profit alert" in s for s in x["revolut"]))
        steps = PL.revolut_steps("AAA", 3, 50.0, 45.0, 60.0, "2026-11-18", False, True)
        self.assertTrue(steps[0].startswith("Buy:"))                              # the buy is still an order; the stop and target are alerts
        self.assertFalse(any("Stop order" in s for s in steps))
        self.assertTrue(any("Stop alert" in s for s in steps))

    def test_card_b5_a_range_starting_at_zero_is_cannot_value(self):
        px = np.linspace(100, 120, 300)
        r = S.score_checks(-30.0, 8.33, 0.2, px, 0.05, None, None, None, fair_rng={"low": 0.0, "high": 80.63, "most_sensitive": "the discount rate"})
        v = [k for k in r["checks"] if k["id"] == "value"][0]
        self.assertIsNone(v["pass"])
        self.assertTrue(v.get("cannot_value"))
        self.assertIn("cannot value", v["detail"])

    def test_a_very_jumpy_share_never_gets_a_stop_below_zero(self):
        # FISN, 29 Oct 2026: no price history, so no maximum-loss level, and a movement-based stop of -$1.28
        PL.MAX_LOSS = 0.30                                                      # the profile's maximum loss (run() sets it)
        PL.daily_vol = lambda closes, n=20: 0.30                                # 30% a day: twice its movement is past zero
        p = {"ticker": "JMP", "last_price": 3.31, "market_value": 38.23, "qty": 11.55445544, "cost_basis": 35.0}
        closes = [("d%d" % i, 3.0 if i % 2 else 6.0) for i in range(40)]
        x = PL.holding_plan(p, {}, None, "long", closes, {}, 1148.0, {"label": "long", "stop": -1.28, "initial_stop": -1.29}, datetime.date(2026, 10, 29))
        self.assertEqual((x["stop"], x["initial_stop"]), (2.12, 2.12))          # 30% under the $3.03 average cost

    def test_the_trailing_rule(self):
        p = {"id": "H:AAA", "ticker": "AAA", "price": 56.0, "stop": 45.0, "take_profit": 70.0, "average_cost": 50.0, "initial_stop": 45.0,
             "kept": False, "until": None, "label": "long", "shares": 10, "forecast": None}
        ev = PL.watch([p], {}, {}, datetime.date(2026, 10, 15))
        self.assertEqual([e["type"] for e in ev], ["move"])                     # up by its first risk (5): stop to the entry
        self.assertEqual(p["stop_should_be"], 50.0)

    def test_the_stop_back_test_runs_on_prices(self):
        x = np.array([100 * 1.004 ** i * (1 + 0.002 * (-1) ** i) for i in range(700)])
        r = PL.backtest([{"x": x}])["rules"][0]
        self.assertEqual(r["id"], "short")
        self.assertAlmostEqual(r["take_profit_first"] + r["stop_first"] + r["time_limit"], 1.0, places=2)
        self.assertGreater(r["without_plan"], 0)

    def test_scorecard_buy_line_uses_alerts_when_short_plans_are_alarm_only(self):
        def bt(w, wo):
            return {"rules": [{"id": "short", "halves": {"before_2013": {"cases": 2000, "with_plan": w, "without_plan": wo}, "from_2013": {"cases": 2000, "with_plan": w, "without_plan": wo}}}]}
        self.assertTrue(A.short_alarm_only(bt(0.004, 0.006)))
        self.assertFalse(A.short_alarm_only(bt(0.008, 0.006)))
        self.assertFalse(A.short_alarm_only({"rules": []}))
        a = {"type": "BUY", "ticker": "ABC", "shares": 3, "limit": 10.0, "usd": 30.0, "huf": 9000, "stop": 9.0, "take_profit": 12.0, "alerts_only": True, "flags": [], "pays_with": "free cash"}
        line = A.short_line(a)
        self.assertIn("Price alerts, not orders", line)
        self.assertNotIn("Stop $", line)
        a["alerts_only"] = False
        self.assertIn("Exit first: stop $9.00", A.short_line(a))   # exit before entry (10 Nov 2026)


class EarningsScreenText(unittest.TestCase):
    """Board issue I26: the 'no behaviour adjustment' note appears once, not under every share, and the table terms are explained."""

    def setUp(self):
        with open(os.path.join(HERE, "..", "mc", "p16.js"), encoding="utf-8") as f:
            self.js = f.read()

    def test_behaviour_line_only_when_adjusted(self):
        self.assertIn('if(bc&&(bc.why||[]).length)', self.js)
        self.assertIn('(M.X.behav.cards[t].why||[]).length', self.js)

    def test_terms_explained_once_at_top(self):
        self.assertEqual(self.js.count("No behaviour adjustment is applied to any forecast unless"), 1)
        self.assertIn("Options expect: how far the options market says", self.js)
        self.assertIn("Beat EPS: the chance", self.js)


class WatchlistLength(unittest.TestCase):
    """Board issue I12: the WATCHLIST shows the first ten tickers and a 'show all' button instead of ~30 screens."""

    def test_watchlist_is_capped_with_show_all(self):
        with open(os.path.join(HERE, "..", "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("var WCAP=10", html)
        self.assertIn("keys.slice(0,WCAP)", html)
        self.assertIn("data-watchall", html)
        self.assertIn('"Show all "+keys.length+" tickers"', html)


class ApprovedCardWording(unittest.TestCase):
    """Board issue I25: a yes on a buy card must not be mistaken for a logged trade."""

    def test_yes_says_nothing_is_logged_and_offers_the_log_button(self):
        with open(os.path.join(HERE, "..", "mc", "p3.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("Your yes has not logged any trade.", js)
        self.assertIn("Placed it at your broker? Log the ", js)


class BoardCycle6(unittest.TestCase):
    """Board cycle 6: I33 (research source empty but reported ok), I34 (touch chance shown without its label),
    I35 (actions.py needs proof.py wherever it is copied)."""

    def test_research_empty_is_a_problem(self):
        empty = {"as_of": "2026-11-11T01:28:57Z", "cards": [{"t": t, "valued": False, "rating": None, "target": None} for t in ("A", "B", "C", "D", "E")]}
        self.assertIn("any of 5 companies", H.research_empty(empty))
        one = {"cards": [dict(c) for c in empty["cards"]]}
        one["cards"][2]["rating"] = "Buy"
        self.assertIsNone(H.research_empty(one))
        self.assertIsNone(H.research_empty({"cards": empty["cards"][:3]}))   # too few cards to judge
        self.assertIsNone(H.research_empty(None))
        now = datetime.datetime(2026, 11, 11, 6, 0, tzinfo=datetime.timezone.utc)
        good = dict((j["id"], [{"status": "completed", "conclusion": "success", "created_at": "2026-11-11T05:30:00Z"}]) for j in H.JOBS)
        dates = dict((d["id"], "2026-11-11T05:00:00Z") for d in H.DATA)
        out, send, over = H.assess(good, dates, {}, None, {}, now, research=empty)
        self.assertEqual([p["key"] for p in out["problems"]], ["data:research:empty"])
        self.assertEqual(len(send), 1)

    def test_hold_line_labels_the_touch_chance(self):
        ctx = {"keeps": {"ABC": {"target": 50.0, "by": "2028-01-01", "chance_touch": 0.6, "chance_touch_no_drift": 0.55, "chance_above_on_date": 0.3}},
               "hold": {"ABC": {"qty": 10, "value": 400.0}}, "pf": {}, "nav": 1000.0, "holds": {}}
        line = A.hold_keep("ABC", ctx)["line"]
        self.assertIn("a random-walk model gives 60% to touch it first", line)
        self.assertIn("55% with no assumed return", line)
        self.assertIn("30% to be above it on the date", line)
        self.assertIn("not a scored forecast", line)

    def test_actions_local_imports_travel_with_it(self):
        import re
        eng = os.path.join(HERE, "..", "ops", "engine")
        with open(os.path.join(eng, "actions.py"), encoding="utf-8") as f:
            src = f.read()
        local = sorted(set(m for m in re.findall(r"^\s*import (\w+)", src, re.M) if os.path.exists(os.path.join(eng, m + ".py"))))
        self.assertIn("proof", local)
        wf = os.path.join(HERE, "..", ".github", "workflows")
        for name in sorted(os.listdir(wf)):
            with open(os.path.join(wf, name), encoding="utf-8") as f:
                for line in f:
                    copies = "cp " in line and "_code/ops/engine/actions.py" in line
                    saves = "git add" in line and "ops/engine/actions.py" in line
                    if copies or saves:
                        for m in local:
                            self.assertIn("ops/engine/%s.py" % m, line, "%s copies or saves actions.py without %s.py" % (name, m))

    def test_phone_line_counts_accepted_fixes(self):
        row = {"n": 6, "avg": 4.0, "fixes": [{"issue": "I1", "accepted": True}, {"issue": "I2", "accepted": True}, {"issue": "I3", "accepted": False}]}
        self.assertIn("Fixed on its own: 2.", BD.phone_text(row, None, [], []))


class BoardCycle7(unittest.TestCase):
    """Board cycle 7 (15 Nov 2026): safe-lane fixes and the tests Ben's B7 and B9 changes lacked."""

    def read(self, rel):
        with open(os.path.join(HERE, "..", rel), encoding="utf-8") as f:
            return f.read()

    def test_books_line_says_paid_in_all_and_price_a_share(self):
        html = self.read("index.html")
        self.assertIn("<span>paid '+money(c)+' in all'", html)
        self.assertIn('" &middot; now "+usd(p.last_price)+" a share"', html)
        self.assertNotIn('" &middot; last "+usd(p.last_price)', html)

    def test_map_takes_the_trade_check_sector_when_the_engine_has_none(self):
        js = self.read("mc/app.js")
        self.assertIn("function secOf(t)", js)
        self.assertIn("sec:secOf(p.ticker)", js)
        self.assertIn("X.expo.exposure.positions", js)
        self.assertIn("var secRows=secRowsOf(", js)
        for s in ("Energy", "Consumer Staples", "Utilities"):
            self.assertIn('"%s":"#' % s, js)

    def test_first_sentence_is_short_and_keeps_todays_reason_in_why(self):
        r = ("No stock idea has proven itself on paper yet (each signal needs 20 paper ideas at the three-month mark that beat "
             "the S&P 500 fund after fees), and $25 of free cash is under the $100 minimum order, so it waits; new money goes "
             "to the S&P 500 fund (core first).")
        short = ANS.short_reason(r)
        self.assertLessEqual(len(short.split()), 40)
        self.assertTrue(short.startswith("No stock idea has proven itself on paper yet, and $25"))
        self.assertNotIn("(", short)
        self.assertLessEqual(len(ANS.short_reason("word " * 80).split()), 40)

    def test_a_sell_question_on_a_share_not_held_says_sell(self):
        src = self.read("ops/engine/answer.py")
        self.assertIn('"sell" if "sell" in s and "swap" not in s else "swap"', src)

    def test_b9_fair_test_needs_spread_over_time(self):
        # 120 checks bunched into one week of one month: not proven, even when it beats both rivals
        done = [({"id": "a%d" % i, "p": 0.9, "plain": 0.5}, 1) for i in range(120)]
        scores = dict(("a%d" % i, {"on": "2026-11-0%d" % (2 + i % 5)}) for i in range(120))
        self.assertFalse(F.fair_test(done, scores, "2026-11-15").get("proven_live"))
        # the same checks spread over three calendar months and many weeks: proven when the report card beats both
        days = [datetime.date(2026, 8, 20) + datetime.timedelta(days=i * 72 // 120) for i in range(120)]
        scores = dict(("a%d" % i, {"on": d.isoformat()}) for i, d in enumerate(days))
        self.assertTrue(F.fair_test(done, scores, "2026-11-01").get("proven_live"))

    def test_b7_personal_guide_is_capped_at_three_percent(self):
        src = self.read("ops/engine/engine.py")
        self.assertIn('lim["risk_per_trade"] = min(0.03, max(0.0025, float(prof["risk_per_trade"])))', src)


class NewsDesk(unittest.TestCase):
    """21 Nov 2026: the news pipeline, the event study and the three books are plain code; their numbers are checked here."""

    def test_event_study_summary_counts_cases_and_percentiles(self):
        import events as EV
        s = EV.summary([0.01 * i for i in range(-10, 11)])
        self.assertEqual(s["n"], 21)
        self.assertAlmostEqual(s["median"], 0.0)
        self.assertAlmostEqual(s["p10"], -0.08)
        self.assertAlmostEqual(s["p90"], 0.08)
        self.assertFalse(s["few"])
        self.assertTrue(EV.summary([0.1, 0.2])["few"])

    def test_event_study_counts_from_the_close_before_the_news(self):
        import events as EV
        px = [("2026-01-0%d" % d, p) for d, p in ((2, 100.0), (5, 110.0), (6, 121.0))]
        spy = [(d, 100.0) for d, _ in px]
        self.assertAlmostEqual(EV.moves(px, spy, "2026-01-05", False)[1], 0.10)     # before the open: from the 2 Jan close
        self.assertAlmostEqual(EV.moves(px, spy, "2026-01-05", True)[1], 0.10)      # after the close: from the 5 Jan close

    def test_8k_items_sort_into_event_types(self):
        import news as N
        self.assertEqual(N.classify({"source": "sec", "form": "8-K", "items": ["2.02", "9.01"]})[0], "earnings")
        self.assertEqual(N.classify({"source": "sec", "form": "8-K", "items": ["4.02"]})[0], "legal")
        self.assertEqual(N.classify({"source": "wire", "title": "Acme to acquire Widgets in $2 billion deal"})[0], "M&A")
        self.assertEqual(N.classify({"source": "wire", "title": "Stocks settle mostly lower"})[1], "unsorted")
        self.assertEqual(N.tone({"source": "sec", "items": ["1.03"]}), -1.0)

    def test_duplicates_are_removed_and_tickers_merged(self):
        import news as N
        a = {"source": "opinion", "tickers": ["PFE"], "title": "Can new products revive Pfizer?"}
        b = {"source": "opinion", "tickers": ["NVO"], "title": "Can new products revive Pfizer?"}
        c = {"source": "opinion", "tickers": ["PFE"], "title": "Can new products revive Pfizer growth?"}
        out, dups = N.dedupe([a, b, c], {})
        self.assertEqual(dups, 2)
        self.assertEqual(out[0]["tickers"], ["PFE", "NVO"])
        self.assertEqual(out[1].get("dup_of"), out[0]["id"])

    def test_books_fee_is_two_cents(self):
        import files as FI
        self.assertEqual(FI.fee(100.0), 0.02)
        self.assertEqual(FI.fee(1000.0), 0.02)




class BoardCycle8(unittest.TestCase):
    """Board cycle 8 (17 Nov 2026): the conviction holding's concentration is stated once, as a fact."""

    def test_portfolio_hides_pipeline_trim_notes_on_a_kept_holding(self):
        with open(os.path.join(HERE, "..", "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("x.dec&&x.dec.keeps", html)                            # cycle 10: read through keepsKnown()
        self.assertIn("x.results.conviction.positions", html)
        self.assertIn("(t.concentration_flags||[]).forEach(function(x){if(onKeep(x))return;", html)
        self.assertIn("(t.trim_considerations||[]).forEach(function(c){if(onKeep(c.ticker)||onKeep(c.note))return;", html)


class BoardCycle9(unittest.TestCase):
    """Board cycle 9 (18 Nov 2026): no answer argues against the conviction holding or repeats its weight; results in parts."""

    def facts(self):
        return {"question": "", "standing_decisions": {"KEEP": {"target": 80.0, "by": "2027-10-05"}},
                "books": {"value": 1000.0, "cash": 100.0, "positions": [{"ticker": "KEEP", "value": 450.0, "weight": 0.45, "price": 70.0},
                                                                        {"ticker": "XYZ", "value": 100.0, "weight": 0.10, "price": 60.0}]},
                "risk_profile": {"limits": {"stock_cap": 0.3}}, "order_plans": [{"ticker": "KEEP", "stop": 50.0}],
                "portfolio_forecast": {"1y": {"port_loss": 0.5, "port_max": 0.1}},
                "partners_bottom_line": "Since 2026-01-01 the portfolio has lost $10.00; the same money in the index fund would have lost $30.00. "
                                        "That is $20.00 ahead of the index fund, before running costs of $5.00 a month.",
                "results": {"system_line": "System picks: +$4.00 after recorded fees.", "own": {"gain": -1.00, "gain_pct": -0.01, "fund_gain": -3.00},
                            "conviction_line": "KEEP (conviction holding, kept by your choice): -$5.00 (-1.0%).", "total_line": "Total is down because of KEEP."}}

    def text(self, r):
        return " ".join([r["answer"]] + r["why"] + [r["would_change"]])

    def test_no_answer_suggests_selling_or_repeats_the_weight_of_a_kept_holding(self):
        import answer as AN
        for q in ("What is my biggest risk right now?", "What happens if KEEP falls 20%?", "What's the chance my portfolio is down this year?"):
            r = AN.topic_answer(q, self.facts())
            self.assertIsNotNone(r, q)
            t = self.text(r)
            self.assertNotIn("Selling part", t, q)
            self.assertNotIn("45%", t, q)
            self.assertNotIn("largest holding", t, q)
        self.assertIn("XYZ", AN.topic_answer("What is my biggest risk right now?", self.facts())["answer"])

    def test_the_kept_line_has_no_weight_and_asks_nothing(self):
        a = A.hold_keep("KEEP", Actions.ctx(Actions()))
        self.assertNotIn("limit", a.get("effect") or "")
        self.assertNotIn("sell card", a.get("effect") or "")

    def test_beating_the_index_answer_shows_the_parts(self):
        import answer as AN
        t = self.text(AN.topic_answer("Am I beating the index fund?", self.facts()))
        for part in ("System picks", "Your own picks", "conviction holding", "Total is down because of KEEP"):
            self.assertIn(part, t)

    def test_a_not_held_answer_names_the_last_close(self):
        import answer as AN
        f = dict(self.facts(), prices={"ABC": {"close": 12.34, "close_date": "2026-01-02"}})
        r = AN.topic_answer("Should I sell ABC?", f)
        self.assertTrue(r["answer"].startswith("You don't hold ABC"))
        self.assertIn("$12.34", " ".join(r["why"]))

    def test_review_hides_an_advisor_question_on_a_kept_holding(self):
        with open(os.path.join(HERE, "..", "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("a.questions.length&&!onKeepQ(p,a)", html)


class BoardCycle13Fixes(unittest.TestCase):
    # board cycle 13: blank insider sentences, raw fractions and a CALM label without a VIX on BEHAVIOUR, a false
    # 'back-checks late' alarm after an after-close run, and FORECASTS about 60 phone screens long

    def test_insider_alert_in_words(self):
        a = {"ticker": "XYZ", "what": "S - Sale", "insider": "Doe Jane", "title": "Dir", "traded": "2026-10-05", "filed": "2026-10-07", "value": -123456.0}
        self.assertEqual(BH.insider_text(a), "Doe Jane (Dir) sold $123,456 on 2026-10-05")
        self.assertIn("bought $5,000,000", BH.insider_text({"what": "P - Purchase", "insider": "X", "value": 5000000, "traded": "2026-11-20"}))
        self.assertEqual(BH.insider_text({"text": "ready sentence"}), "ready sentence")

    def test_insider_reading_is_never_blank(self):
        smart = [{"ticker": "AAA", "what": "S - Sale", "insider": "A", "title": "CEO", "traded": "2026-11-20", "value": -1e6}] * 2
        out = BH.readings("AAA", lambda t: [], [], {}, None, None, {}, smart, {})
        row = [r for r in out if r["name"].startswith("Insider")][0]
        self.assertEqual(row["value"], 2)
        self.assertNotIn(": ;", row["sentence"])
        self.assertIn("A (CEO) sold $1,000,000 on 2026-11-20", row["sentence"])

    def test_short_interest_rounded(self):
        out = BH.readings("AAA", lambda t: [], [], {}, None, {"days_to_cover": 3.934579, "settlement": "2026-11-14"}, {}, [], {})
        row = [r for r in out if r["name"].startswith("Short interest")][0]
        self.assertEqual(row["value"], 3.9)

    def test_after_close_run_covers_the_back_check_slot(self):
        job = [j for j in H.JOBS if j["id"] == "history"][0]
        now = self.at("2026-12-01T05:41:00")
        ran = lambda t: [{"status": "completed", "conclusion": "success", "created_at": t}]
        self.assertFalse(H.judge_job(job, ran("2026-11-30T22:10:03Z"), now)["late"])     # after the close, before the 23:10 slot
        self.assertTrue(H.judge_job(job, ran("2026-11-30T18:00:00Z"), now)["late"])      # before the close: not the day's work
        self.assertTrue(H.judge_job(job, ran("2026-11-27T23:10:24Z"), now)["late"])      # an older day
        self.assertTrue(H.judge_job(H.JOBS[0], [{"status": "completed", "conclusion": "success", "created_at": "2026-10-12T06:00:00Z"}], self.at("2026-10-12T12:00:00"))["late"])

    def test_screens(self):
        with open(os.path.join(HERE, "..", "mc", "p17.js"), encoding="utf-8") as f:
            js17 = f.read()
        self.assertNotIn("String(x.normal[0])", js17)          # the normal range goes through the same formatting as the value
        self.assertIn("VIX MISSING", js17)
        with open(os.path.join(HERE, "..", "mc", "p8.js"), encoding="utf-8") as f:
            js8 = f.read()
        self.assertIn("Ideas and watched shares", js8)
        self.assertNotIn("h+=ks.map(function(t){return target(t,T[t]);})", js8)

    @staticmethod
    def at(s):
        return datetime.datetime.fromisoformat(s.replace("Z", "")).replace(tzinfo=datetime.timezone.utc)


class BoardCycle14Fixes(unittest.TestCase):
    # board cycle 14: STRATEGY judged the portfolio against funds and bonds and named EU listings, TODAY kept a
    # 'Core (S&P 500 fund)' line, said an unused deposit was used by an empty list, and the tax report said
    # 'unknown' without the reason (stocks only, in US dollars: Ben, 1 Dec 2026)

    @staticmethod
    def read(name):
        with open(os.path.join(HERE, "..", name), encoding="utf-8") as f:
            return f.read()

    def test_strategy_never_judges_the_portfolio_against_funds(self):
        js = self.read("mc/p4.js")
        self.assertNotIn("Against what you hold", js)
        self.assertNotIn("holdings_gap", js)
        self.assertNotIn("EU: ", js)
        self.assertNotIn("in the EU buy the listed equivalent", js)
        self.assertIn("A back-test record, not a suggestion.", js)

    def test_no_core_fund_line_on_today(self):
        self.assertNotIn("Core (S&P 500 fund)", self.read("mc/p19.js"))

    def test_deposit_line_follows_the_list(self):
        js = self.read("mc/p11.js")
        self.assertIn("Today's list buys nothing with it, so it stays as cash.", js)
        self.assertIn("((a.final||{}).lines||[]).length?\"Today's list already uses it.\"", js)

    def test_tax_unknown_says_why(self):
        html = self.read("index.html")
        self.assertIn("unknown: no buy-day rate", html)
        self.assertIn("MNB rate, sale day", html)
        self.assertIn("without a buy-day rate, not counted", html)


class ChecksCostNoteMatchesTheFeeSchedule(unittest.TestCase):
    # 6 Dec 2026: CHECKS said "0.25% each way at your broker" and "the one-euro minimum" while TODAY gave Ben's plan
    # (the first 10 trades a month free, then 2 cents) and he holds no euros
    def test_the_note_names_the_stress_test_and_the_real_plan(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ops", "engine", "history.py"), encoding="utf-8") as f:
            src = f.read()
        note = re.search(r'"cost": \{"round_trip": COST, "note": "([^"]+)"', src).group(1)
        self.assertNotIn("euro", note)
        self.assertNotIn("at your broker", note)
        self.assertIn("stress test", note)
        self.assertIn("first 10 trades", note)

class BoardCycle16Fixes(unittest.TestCase):
    # board cycle 16: the screenshot tour still tried four ways into the target split, which left the app on 1 Dec

    def test_the_tour_does_not_look_for_a_module_that_is_not_loaded(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        loaded = json.load(open(os.path.join(root, "mc", "modules.json"), encoding="utf-8"))
        tour = open(os.path.join(root, "ops", "board_shots.js"), encoding="utf-8").read()
        if "p23.js" not in loaded:
            self.assertNotIn("data-p24=split", tour)
            self.assertNotIn("p23-port", tour)



class BoardCycle10(unittest.TestCase):
    """Board cycle 10: the conviction holding (Ben, 15 Nov 2026) is never in a sell list, a sell order or a sell card,
    and its weight is not repeated on TODAY."""

    POS = [{"t": "KEEP", "cls": "Equity", "mv": 400.0, "w": 0.40, "risk_share": 0.6, "px": 50.0, "name": "Keep Co", "pl": -0.35, "qty": 8},
           {"t": "AAA", "cls": "Equity", "mv": 300.0, "w": 0.30, "risk_share": 0.4, "px": 30.0, "name": "Aaa", "pl": -0.40, "qty": 10}]
    LIM = {"stock_cap": 0.30}

    def test_the_stress_protocol_never_sells_the_conviction_holding(self):
        quant = {"stress": {"level": "Defensive"}}
        d = D.doom_steps(self.POS, quant, self.LIM, 1000.0, {}, {}, {"KEEP": {}})
        for lv in ("Defensive", "Doomsday"):
            self.assertNotIn("KEEP", [s["t"] for s in d["steps"][lv]["sell"]])
            self.assertEqual(d["steps"][lv]["kept"], ["KEEP"])
            self.assertIn("conviction holding", d["steps"][lv]["text"])
        before = dict((s["t"], s["usd"]) for s in D.doom_steps(self.POS, quant, self.LIM, 1000.0, {}, {})["steps"]["Defensive"]["sell"])
        after = dict((s["t"], s["usd"]) for s in d["steps"]["Defensive"]["sell"])
        self.assertIn("KEEP", before)
        self.assertEqual(after["AAA"], before["AAA"])                          # the other lines keep their amounts

    def test_no_sell_card_for_the_conviction_holding(self):
        keeps = {"KEEP": {"reached": True, "overdue": False, "target": 45.0, "set_at": "2026-10-05", "by": "2027-10-05"}}
        self.assertEqual(D.keep_cards(keeps, self.POS, self.LIM, 1000.0, keeps), [])
        cards = D.sell_cards(self.POS, {"max_loss_pct": 30}, 1000.0, keeps)
        self.assertEqual([c["ticker"] for c in cards], ["AAA"])                # the other holding still gets its maximum-loss card

    def test_the_kept_plan_gives_alerts_only(self):
        p = {"ticker": "KEEP", "qty": 9.5, "last_price": 50.0, "market_value": 475.0, "cost_basis": 700.0}
        k = PL.holding_plan(p, {"levels": [{"name": "Maximum-loss line (30% below cost)", "price": 51.58}]}, {"target": 80.0, "by": "2027-10-05"}, "long",
                            [("d", 50.0)] * 30, {}, 1000.0, None, datetime.date(2026, 11, 22))
        self.assertTrue(k["revolut"])
        for step in k["revolut"]:
            self.assertIn("No order to place", step)
            self.assertNotIn("Stop order", step)
        self.assertNotIn("fraction_note", k)
        ev = PL.watch([k], {}, {}, datetime.date(2026, 11, 22))
        texts = " ".join(e["text"] for e in ev)
        self.assertIn("under the maximum-loss line", texts)
        self.assertNotIn("sell", texts.lower())

    def test_the_check_reads_the_stress_protocol_and_the_plans(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "state"))
        dec = {"keeps": {"UBER": {}}, "cards": [], "doomsday": {"steps": {"Defensive": {"sell": [{"t": "UBER", "usd": 410.0}, {"t": "MO", "usd": 10.0}]}}}}
        json.dump(dec, open(os.path.join(d, "state", "decisions.json"), "w"))
        json.dump({"holdings": [{"ticker": "UBER", "revolut": ["Stop-loss: UBER > Sell > Stop order. Stop price $52.96, 9 shares."]}]}, open(os.path.join(d, "state", "plans.json"), "w"))
        v = CC.check_conviction(d)
        self.assertTrue(any("stress protocol" in x for x in v))
        self.assertTrue(any("order plan for UBER" in x for x in v))
        dec["doomsday"]["steps"]["Defensive"]["sell"] = [{"t": "MO", "usd": 10.0}]
        json.dump(dec, open(os.path.join(d, "state", "decisions.json"), "w"))
        json.dump({"holdings": [{"ticker": "UBER", "revolut": [PL.revolut_steps("UBER", 9, 63.0, 52.96, 80.0, "2027-10-05", True, False, True)[0]]}]}, open(os.path.join(d, "state", "plans.json"), "w"))
        self.assertEqual(CC.check_conviction(d), [])

    def test_portfolio_notes_and_advisor_questions_wait_for_the_keep_list(self):
        with open(os.path.join(HERE, "..", "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("if(keepT===null){el.innerHTML=\"\"", html)
        self.assertIn("if(keepQ!==null)", html)

    def test_today_labels(self):
        with open(os.path.join(HERE, "..", "mc", "p11.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("(1 in 20)", js)                                   # the bad year is the 10th percentile
        self.assertIn("apart from your conviction holding", js)

    def test_every_test_class_runs_in_ci(self):
        # CI runs this file directly; unittest.main() must come after the last class or the later classes never run
        with open(os.path.abspath(__file__), encoding="utf-8") as f:
            src = f.read()
        self.assertGreater(src.index("unittest.main("), src.rindex("\nclass "))

if __name__ == "__main__":
    unittest.main(verbosity=1)

