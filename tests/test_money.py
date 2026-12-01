"""Money tests with answers worked out by hand. Made-up inputs only: this file is in the public repository.
The one check against Ben's real standing decision runs only where the private records are present (the engine job)
and compares two private files, so no private figure is written here.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "ops", "engine"))
sys.path.insert(0, os.path.join(HERE, "..", "ops"))

import actions as A  # noqa: E402
import allocation as AL  # noqa: E402
import consistency as C  # noqa: E402
import events as EV  # noqa: E402
import qlab as Q  # noqa: E402
import test_numbers as TN  # noqa: E402


def ctx(**kw):
    return TN.Actions.ctx(TN.Actions(), **kw)


class Fees(unittest.TestCase):
    def test_percent_applies_above_the_minimum(self):
        self.assertEqual(A.fee(1000.0, 0.0025, 1.12), 2.50)

    def test_minimum_applies_on_a_small_order(self):
        self.assertEqual(A.fee(100.0, 0.0025, 1.12), 1.12)

    def test_the_crossover_is_exact(self):
        self.assertEqual(A.fee(448.0, 0.0025, 1.12), 1.12)

    def test_no_order_no_fee(self):
        self.assertEqual(A.fee(0.0, 0.0025, 1.12), 0.0)

    def test_a_zero_percent_plan_charges_its_flat_fee(self):
        self.assertEqual(A.fee(5000.0, 0.0, 0.02), 0.02)

    def test_quant_lab_fee_rate_on_a_small_order(self):
        self.assertAlmostEqual(Q.fee_rate(100.0), 0.0002)

    def test_every_live_module_uses_one_fee_schedule(self):
        # Ben, 24 Nov 2026: 10 free trades, then 2 cents. The lab's back-tests keep 0.25% as a deliberate stress test.
        import decide, fees, files
        self.assertEqual({decide.FEE_MIN, files.FEE_MIN, Q.FEE_MIN, AL.FEE_MIN}, {fees.AFTER_FREE})
        self.assertEqual({decide.FEE_PCT, files.FEE_RATE, Q.FEE, AL.FEE_PCT}, {0.0})

    def test_the_first_ten_trades_of_a_month_are_free(self):
        import fees
        self.assertEqual(fees.fee_now(9), 0.0)
        self.assertEqual(fees.fee_now(10), 0.02)

    def test_trades_are_counted_by_month(self):
        import fees
        e = [{"action": "buy", "status": "applied", "at": "2026-11-30T10:00:00Z"}, {"action": "sell", "status": "applied", "at": "2026-12-01T10:00:00Z"},
             {"action": "deposit", "status": "applied", "at": "2026-12-01T11:00:00Z"}, {"action": "cash", "status": "applied", "at": "2026-12-01T11:00:00Z"},
             {"action": "buy", "status": "rejected", "at": "2026-12-02T10:00:00Z"}, {"action": "buy", "status": "applied", "undone_by": "x", "at": "2026-12-02T10:00:00Z"}]
        self.assertEqual(fees.trades_in_month(e, "2026-12-15"), 1)
        self.assertEqual(fees.trades_in_month(e, "2026-11-15"), 1)


class OrderSizes(unittest.TestCase):
    def test_whole_shares_when_the_money_buys_one(self):
        self.assertEqual(A.shares_for(1000.0, 300.0), 3.0)

    def test_a_fraction_rounds_down(self):
        self.assertEqual(A.shares_for(50.0, 300.0), 0.1666)

    def test_never_spends_more_than_given(self):
        for usd, px in ((257.99, 302.7), (999.99, 3.33), (100.0, 99.99), (1.0, 4321.0)):
            self.assertLessEqual(A.shares_for(usd, px) * px, usd + 1e-9)

    def test_no_price_buys_nothing(self):
        self.assertEqual(A.shares_for(100.0, 0), 0.0)

    def test_buy_card_prices_are_ordered(self):
        acts, _ = A.today(ctx())
        a = acts[0]
        limit = a["buy"]["limit"] if a["type"] == "SWAP" else a["limit"]
        self.assertLess(a["stop"], limit)
        self.assertLess(limit, a["take_profit"])

    def test_sale_proceeds_and_tax(self):
        n = A.sell_numbers("OLD", ctx())
        self.assertEqual(n["gross"], 200.0)
        self.assertEqual(n["proceeds"], round(200.0 - n["fees"], 2))
        self.assertAlmostEqual(n["gain"], 200.0 - n["fees"] - 120.0, places=2)
        self.assertAlmostEqual(n["tax"], 0.15 * n["gain"], places=2)


class TargetSplit(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "answers"))
        os.makedirs(os.path.join(self.root, "state", "allocation"))
        self.old = AL.ROOT
        AL.ROOT = self.root

    def tearDown(self):
        AL.ROOT = self.old
        shutil.rmtree(self.root)

    def answer(self, name, **kw):
        with open(os.path.join(self.root, "answers", "alloc-%s.json" % name), "w", encoding="utf-8") as f:
            json.dump(dict({"kind": "allocation", "id": name, "at": "2026-11-24T10:00:00Z"}, **kw), f)

    def test_a_split_of_100_is_saved(self):
        self.answer("a", stocks=40, bonds=10, etfs=50, band=5)
        tg, _ = AL.read_target()
        self.assertEqual((tg["stocks"], tg["bonds"], tg["etfs"]), (40, 10, 50))

    def test_a_split_that_does_not_add_up_is_refused(self):
        self.answer("a", stocks=60, bonds=30, etfs=20)
        self.assertIsNone(AL.read_target()[0])

    def test_a_negative_part_is_refused(self):
        self.answer("a", stocks=-10, bonds=60, etfs=50)
        self.assertIsNone(AL.read_target()[0])

    def test_the_band_is_kept_between_1_and_20(self):
        self.answer("a", stocks=40, bonds=10, etfs=50, band=99)
        self.assertEqual(AL.read_target()[0]["band"], 20)

    def act(self, stocks, etfs, cash=0.0):
        inv = stocks + etfs
        return {"invested": inv, "cash": cash, "usd": {"stocks": stocks, "bonds": 0.0, "etfs": etfs},
                "pct": {"stocks": round(100.0 * stocks / inv, 1), "bonds": 0.0, "etfs": round(100.0 * etfs / inv, 1)},
                "positions": [{"ticker": "KEEP", "part": "stocks", "value": stocks, "cost": stocks}, {"ticker": "SPY", "part": "etfs", "value": etfs, "cost": etfs}]}

    def test_drift_inside_the_band_is_not_flagged(self):
        p = AL.plan({"stocks": 50, "bonds": 0, "etfs": 50, "band": 5}, self.act(540.0, 460.0), {})
        self.assertEqual(p["outside_band"], [])

    def test_drift_outside_the_band_is_flagged(self):
        p = AL.plan({"stocks": 50, "bonds": 0, "etfs": 50, "band": 5}, self.act(560.0, 440.0), {})
        self.assertEqual(sorted(p["outside_band"]), ["etfs", "stocks"])

    def test_new_money_never_exceeds_the_cash(self):
        p = AL.plan({"stocks": 20, "bonds": 40, "etfs": 40, "band": 5}, self.act(800.0, 200.0, cash=300.0), {"KEEP": {}})
        self.assertLessEqual(sum(s["usd"] for s in p["steps"] if s["type"] == "BUY"), 300.0)

    def test_a_kept_holding_is_never_in_a_sale_step(self):
        p = AL.plan({"stocks": 10, "bonds": 40, "etfs": 50, "band": 5, "allow_sales": True}, self.act(800.0, 200.0), {"KEEP": {}})
        self.assertNotIn("KEEP", [s.get("ticker") for s in p["steps"] if s["type"] == "SELL"])

    def test_outcomes_known_answer(self):
        a = {"mu": {"stocks": 0.10, "bonds": 0.0, "etfs": 0.0}, "cov": [[0.04, 0, 0], [0, 0, 0], [0, 0, 0]]}
        o = AL.outcomes({"stocks": 100, "bonds": 0, "etfs": 0}, a, 1)
        self.assertAlmostEqual(o["typical"], 0.0833, places=4)          # exp(0.10 - 0.04/2) - 1
        self.assertAlmostEqual(o["bad_1_in_10"], -0.1615, places=3)     # exp(0.08 - 1.2816 x 0.2) - 1
        self.assertAlmostEqual(o["chance_of_loss"], 0.345, places=2)    # N(-0.08 / 0.2)


class CaseCounts(unittest.TestCase):
    def run_tool(self, n):
        old = Q.TOOLS.get("backtest")
        Q.TOOLS["backtest"] = lambda inp: {"cases": n, "case_word": "cases"}
        try:
            return Q.run_one({"id": "qlab-1", "tool": "backtest", "inputs": {}})["cases_note"]
        finally:
            Q.TOOLS["backtest"] = old

    def test_19_cases_are_too_few(self):
        self.assertEqual(self.run_tool(19), "too few cases to rely on")

    def test_20_cases_are_enough(self):
        self.assertEqual(self.run_tool(20), "20 cases")

    def test_event_study_marks_19_as_few(self):
        self.assertTrue(EV.summary([0.01] * 19)["few"])
        self.assertFalse(EV.summary([0.01] * 20)["few"])

    def test_monte_carlo_percentiles_known_answer(self):
        o = Q.pcts([x / 100.0 for x in range(-50, 51)])
        self.assertEqual((o["typical"], o["bad_1_in_10"], o["good_1_in_10"]), (0.0, -0.4, 0.4))
        self.assertAlmostEqual(o["chance_of_loss"], 50 / 101.0, places=3)


class OneDecisionEngine(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "state"))
        self.old = C.ROOT

    def tearDown(self):
        C.ROOT = self.old
        shutil.rmtree(self.root)

    def write(self, name, obj):
        with open(os.path.join(self.root, "state", name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def book(self, cards=None, actions=None, **dec):
        acts = actions if actions is not None else [{"type": "BUY", "ticker": "ABC", "key": "SCORE:ABC", "line": "BUY 1 ABC at limit $10.00."}]
        text = "\n".join(a["line"] for a in acts) or "DO NOTHING TODAY"
        self.write("actions.json", {"as_of": "2026-11-24T10:00:00Z", "actions": acts, "final": {"headline": "DO THIS 1 THING" if acts else "DO NOTHING TODAY", "text": text, "lines": [x["line"] for x in acts],
                                                                                         "action_tickers": [x["ticker"] for x in acts], "action_keys": [x["key"] for x in acts]}})
        self.write("decisions.json", dict({"cards": cards or [], "keeps": {"KEEP": {}}}, **dec))

    def test_a_matching_card_passes(self):
        self.book([{"id": "1", "status": "open", "kind": "idea", "key": "SCORE:ABC", "ticker": "ABC", "title": "ABC: idea"}])
        self.assertEqual(C.check(self.root), [])

    def test_an_offered_card_outside_the_answer_fails(self):
        self.book([{"id": "2", "status": "open", "kind": "idea", "key": "SCORE:XYZ", "ticker": "XYZ", "title": "XYZ: idea"}])
        self.assertTrue(any("outside today's answer" in x for x in C.check(self.root)))

    def test_a_greyed_card_titled_buy_fails(self):
        self.book([{"id": "3", "status": "open", "kind": "buy", "key": "BUY:PFE", "greyed": True, "title": "Buy $255.76 of PFE"}])
        self.assertTrue(any("not in today's answer" in x for x in C.check(self.root)))

    def test_a_morning_question_outside_the_answer_fails(self):
        self.book(morning={"questions": [{"id": "9", "kind": "decision", "text": "Buy XYZ?"}]})
        self.assertTrue(any("morning check" in x for x in C.check(self.root)))


class ConvictionGuard(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "state"))
        self.old = C.ROOT

    def tearDown(self):
        C.ROOT = self.old
        shutil.rmtree(self.root)

    def write(self, name, obj):
        with open(os.path.join(self.root, "state", name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def violations(self, acts=None, results=None):
        self.write("decisions.json", {"cards": [], "keeps": {"UBER": {}}})
        self.write("actions.json", {"actions": acts or [], "final": {"text": "DO NOTHING TODAY"}})
        if results:
            self.write("results.json", results)
        return C.check_conviction(self.root)

    def test_a_sell_action_on_the_kept_holding_fails(self):
        self.assertTrue(self.violations([{"type": "SELL", "ticker": "UBER", "line": "SELL UBER"}]))

    def test_a_swap_out_of_the_kept_holding_fails(self):
        self.assertTrue(self.violations([{"type": "SWAP", "sell": {"ticker": "UBER"}, "line": "SWAP"}]))

    def test_trim_wording_fails(self):
        self.assertTrue(self.violations([{"type": "HOLD", "ticker": "X", "line": "Consider trimming UBER."}]))

    def test_its_result_in_the_system_record_fails(self):
        self.assertTrue(self.violations(results={"system": {"positions": [{"ticker": "UBER"}]}}))

    def test_take_profit_never_sells_a_kept_holding(self):
        c = ctx(plans={"KEEP": {"take_profit": 60.0}})
        acts, _ = A.today(c)
        self.assertNotIn("KEEP", [a.get("ticker") for a in acts if a["type"] == "SELL"])
        self.assertNotIn("KEEP", [(a.get("sell") or {}).get("ticker") for a in acts])

    def test_asking_to_sell_it_answers_hold(self):
        self.assertEqual(A.should_sell("keep", ctx())[0]["type"], "HOLD")

    def test_real_target_and_review_date_match_the_standing_decision(self):
        root = os.environ.get("MC_ROOT", ".")
        doc, dec = os.path.join(root, "CLAUDE.md"), os.path.join(root, "state", "decisions.json")
        if not (os.path.exists(doc) and os.path.exists(dec)):
            self.skipTest("private records not present")
        text = open(doc, encoding="utf-8").read()
        m = re.search(r"Target \$([\d.]+), review date (\d+ \w+ \d{4})", text)
        k = (json.load(open(dec, encoding="utf-8")).get("keeps") or {}).get("UBER") or {}
        same_target = float(k.get("target")) == float(m.group(1))
        self.assertTrue(same_target, "the target differs from the standing decision")
        day = datetime.datetime.strptime(m.group(2), "%d %b %Y").strftime("%Y-%m-%d")
        self.assertTrue(str(k.get("by") or k.get("review")) == day, "the review date differs from the standing decision")


class ValueIsSharesTimesPrice(unittest.TestCase):
    # 23 Nov 2026: a share kept its cost as its value after its price had moved, so the total was too high
    def snap(self):
        return {"cash": 0.0, "nav": 1000.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 1000.0}]}

    def test_refresh_saves_a_wrong_value_when_the_price_is_unchanged(self):
        import prices
        s = self.snap()
        changed = prices.refresh(s, fetch=lambda t: {"current_price": 80.0, "last_trade_time": "2026-11-23T21:00:00"})
        self.assertEqual(changed, ["NEW"])
        self.assertEqual(s["positions"][0]["market_value"], 800.0)
        self.assertEqual(s["nav"], 800.0)

    def test_refresh_reports_nothing_when_all_is_right(self):
        import prices
        s = self.snap()
        s["positions"][0]["market_value"] = 800.0
        self.assertEqual(prices.refresh(s, fetch=lambda t: {"current_price": 80.0}), [])


class NightlyRemark(unittest.TestCase):
    def test_remark_uses_shares_times_close_not_the_old_value(self):
        import keeper
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 1000.0, "price_as_of": "2026-11-20T21:00:00Z"}]}
        keeper.remark(s, {"NEW": ("2026-11-23", 90.0)}, "2026-11-23T22:00:00Z")
        self.assertEqual(s["positions"][0]["market_value"], 900.0)

    def test_remark_saves_a_wrong_value_when_the_close_is_unchanged(self):
        import keeper
        s = {"cash": 0.0, "nav": 1000.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 1000.0, "price_as_of": "2026-11-23T21:00:00Z"}]}
        self.assertEqual(keeper.remark(s, {"NEW": ("2026-11-23", 80.0)}, "2026-11-23T22:00:00Z"), ["NEW"])
        self.assertEqual(s["nav"], 800.0)

    def test_remark_values_a_share_without_a_close_at_shares_times_last_price(self):
        import keeper
        # a buy entry wrote the cost as the value and the share has no close: the value must follow shares x last price
        s = {"cash": 0.0, "positions": [{"ticker": "NOCLOSE", "qty": 4, "last_price": 80.0, "market_value": 400.0, "cost_basis": 400.0}]}
        self.assertEqual(keeper.remark(s, {}, "2026-01-02T01:00:00Z"), ["NOCLOSE"])
        self.assertEqual(s["positions"][0]["market_value"], 320.0)
        self.assertEqual(s["positions"][0]["cost_basis"], 400.0)            # cost is never touched
        self.assertEqual(s["nav"], 320.0)
        self.assertEqual(keeper.remark(s, {}, "2026-01-02T02:00:00Z"), [])  # already right: nothing to save

    def test_remark_without_a_share_count_still_scales(self):
        import keeper
        s = {"cash": 0.0, "positions": [{"ticker": "OLD", "qty": None, "last_price": 50.0, "market_value": 500.0, "price_as_of": "2026-11-20T21:00:00Z"}]}
        keeper.remark(s, {"OLD": ("2026-11-23", 55.0)}, "2026-11-23T22:00:00Z")
        self.assertEqual(s["positions"][0]["market_value"], 550.0)


class PhoneMessages(unittest.TestCase):
    def test_the_clock_starts_message_pickup(self):
        # GitHub skipped the five-minute schedule for hours on 23 Nov 2026, so phone messages waited
        text = open(os.path.join(HERE, "..", ".github", "workflows", "clock.yml"), encoding="utf-8").read()
        self.assertIn("gh workflow run listen.yml", text)


class DoNothingReason(unittest.TestCase):
    # 23 Nov 2026: with $0 cash the answer said no idea makes money, next to ideas with a positive expected result
    def cands(self):
        why = "REJECTED TODAY: no cash: free cash is $0.00, under the $100 minimum order"
        return [{"t": "AAA", "edge": 0.02, "held_back": [why], "fc": {}}, {"t": "BBB", "edge": 0.05, "held_back": [why], "fc": {}},
                {"t": "CCC", "edge": None, "held_back": ["no forecast yet"], "fc": {}}]

    def test_no_cash_is_named_as_the_reason(self):
        r = A.why_nothing(self.cands(), {"stale": [], "free_cash": 0.0, "monthly_huf": 120000.0})
        self.assertTrue(r.startswith("No free cash"), r)
        self.assertNotIn("No idea is expected to make money", r)

    def test_the_waiting_ideas_are_ranked_best_first(self):
        r = A.why_nothing(self.cands(), {"stale": [], "free_cash": 0.0})
        self.assertLess(r.index("BBB +5.0%"), r.index("AAA +2.0%"))
        self.assertNotIn("CCC", r)

    def test_ideas_that_truly_lose_keep_the_old_reason(self):
        r = A.why_nothing([{"t": "DDD", "edge": -0.01, "held_back": ["price check failed"], "fc": {}, "index_edge": 0.08}], {"stale": [], "free_cash": 500.0})
        self.assertTrue(r.startswith("No idea is expected to make money"), r)


class PhoneDelivery(unittest.TestCase):
    # GitHub keeps one waiting job per group and cancels the older one, so a message added by a cancelled job was never sent
    def test_a_message_from_a_cancelled_job_is_still_sent(self):
        import outbox_send as O
        self.assertEqual(O.pending(["a.json", "b.json", "c.json"], {"a.json"}), ["b.json", "c.json"])

    def test_a_sent_message_is_never_sent_twice(self):
        import outbox_send as O
        self.assertEqual(O.pending(["a.json"], {"a.json"}), [])

    def test_first_run_does_not_resend_the_whole_history(self):
        import outbox_send as O
        self.assertEqual(O.pending(["a.json", "b.json"], None), [])

    def test_only_delivered_messages_are_marked_sent(self):
        import outbox_send as O
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "outbox", "queue"))
            for n in ("a", "b"):
                open(os.path.join(d, "outbox", "queue", n + ".json"), "w").write("{}")
            open(os.path.join(d, "outbox", "sent.txt"), "w").write("# sent\n")
            failed = O.run(d, lambda name, msg: 200 if name == "a.json" else 500)
            self.assertEqual(failed, ["b.json"])
            self.assertEqual(open(os.path.join(d, "outbox", "sent.txt")).read().split(), ["#", "sent", "a.json"])
        finally:
            shutil.rmtree(d)


class DeliveryBadInput(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "outbox", "queue"))

    def tearDown(self):
        shutil.rmtree(self.d)

    def put(self, name, text):
        with open(os.path.join(self.d, "outbox", "queue", name), "w", encoding="utf-8") as f:
            f.write(text)

    def sent(self):
        return open(os.path.join(self.d, "outbox", "sent.txt"), encoding="utf-8").read().split()

    def test_a_bad_file_does_not_block_the_next_message(self):
        import outbox_send as O
        self.put("a.json", "[1, 2]")
        self.put("b.json", "not json")
        self.put("c.json", "{}")
        open(os.path.join(self.d, "outbox", "sent.txt"), "w").write("# sent\n")
        got = []
        self.assertEqual(O.run(self.d, lambda n, m: got.append(n) or 200), [])
        self.assertEqual(got, ["c.json"])

    def test_a_bad_file_is_not_retried_for_ever(self):
        import outbox_send as O
        self.put("a.json", "[1, 2]")
        open(os.path.join(self.d, "outbox", "sent.txt"), "w").write("# sent\n")
        O.run(self.d, lambda n, m: 200)
        self.assertIn("bad:a.json", self.sent())
        self.assertEqual(O.pending(["a.json"], O.read_sent(os.path.join(self.d, "outbox", "sent.txt"))), [])

    def test_an_error_while_sending_keeps_the_message_for_next_time(self):
        import outbox_send as O
        self.put("a.json", "{}")
        self.put("b.json", "{}")
        open(os.path.join(self.d, "outbox", "sent.txt"), "w").write("# sent\n")

        def send(n, m):
            if n == "a.json":
                raise ValueError("boom")
            return 200
        self.assertEqual(O.run(self.d, send), ["a.json"])
        self.assertIn("b.json", self.sent())

    def test_an_emptied_list_does_not_flood_the_phone(self):
        import outbox_send as O
        self.put("a.json", "{}")
        open(os.path.join(self.d, "outbox", "sent.txt"), "w").write("")
        got = []
        O.run(self.d, lambda n, m: got.append(n) or 200)
        self.assertEqual(got, [])
        self.assertIn("a.json", self.sent())


class RollbackChoice(unittest.TestCase):
    # newest first; the signature stands for the content of the app and engine at that release
    SIG = {"r4": "D", "r3": "C", "r2": "B", "r1": "A"}

    def pick(self, head, bad=()):
        import release_pick as R
        return R.pick(["r4", "r3", "r2", "r1"], head, self.SIG.get, set(bad))

    def test_goes_to_the_release_before_the_live_one(self):
        self.assertEqual(self.pick("D"), ("r3", "r4"))

    def test_an_untested_live_version_goes_to_the_newest_release(self):
        self.assertEqual(self.pick("X"), ("r4", None))

    def test_a_second_press_goes_one_further_back(self):
        self.assertEqual(self.pick("C", bad=["r4"]), ("r2", "r3"))

    def test_a_release_rolled_back_from_is_never_chosen_again(self):
        self.assertEqual(self.pick("X", bad=["r4"]), ("r3", None))

    def test_nothing_to_go_back_to(self):
        import release_pick as R
        self.assertEqual(R.pick(["r1"], "A", {"r1": "A"}.get, set()), (None, "r1"))

    def test_workflows_survive_a_release_without_the_money_tests(self):
        for f, path in (("tests.yml", "tests/test_money.py"), ("engine.yml", "_code/tests/test_money.py")):
            text = open(os.path.join(HERE, "..", ".github", "workflows", f), encoding="utf-8").read()
            self.assertIn("[ ! -f %s ] ||" % path, text)


class UnknownChecks(unittest.TestCase):
    # Ben, 24 Nov 2026: missing data must not count against a share. The pass mark follows the checks we can actually read.
    def test_pass_marks_by_known_checks(self):
        import strategy as S
        self.assertEqual([S.pass_mark_for(k) for k in (7, 6, 5)], [5, 5, 4])

    def test_too_few_known_checks_never_qualify(self):
        import strategy as S
        self.assertIsNone(S.pass_mark_for(4))

    def rising(self):
        return [100.0 * (1.001 ** i) for i in range(300)]

    def test_no_insider_trades_is_unknown_not_a_fail(self):
        import strategy as S
        r = S.score_checks(20.0, 150.0, 0.2, self.rising(), 0.05, {"open_market_buys_90d": 0, "open_market_sales_90d": 0}, None, None)
        c = [x for x in r["checks"] if x["id"] == "insiders"][0]
        self.assertIsNone(c["pass"])

    def test_insider_selling_is_still_a_fail(self):
        import strategy as S
        r = S.score_checks(20.0, 150.0, 0.2, self.rising(), 0.05, {"open_market_buys_90d": 0, "open_market_sales_90d": 2, "sale_value_90d": 5000.0}, None, None)
        self.assertIs([x for x in r["checks"] if x["id"] == "insiders"][0]["pass"], False)

    def test_a_share_with_four_of_five_known_qualifies(self):
        import strategy as S
        kh = [{"recent_activity": "Add 5%"}, {"recent_activity": ""}]
        r = S.score_checks(None, None, 0.2, self.rising(), 0.05, {"open_market_buys_90d": 0, "open_market_sales_90d": 0}, kh, {"surprise_pct": -1.0, "move_5d": 0.01})
        self.assertEqual((r["known"], r["score"], r["pass_mark"], r["qualifies"]), (5, 4, 4, True))

    def test_a_share_without_its_trend_never_qualifies(self):
        import strategy as S
        px = [200.0 - 0.3 * i for i in range(300)]
        kh = [{"recent_activity": "Add"}, {"recent_activity": "Add"}]
        r = S.score_checks(20.0, 150.0, 0.2, px, -0.9, {"open_market_buys_90d": 1, "buy_value_90d": 10.0}, kh, {"surprise_pct": 1.0, "move_5d": 0.01})
        self.assertFalse(r["qualifies"])


class OutageKeepsTheBar(unittest.TestCase):
    # review, 24 Nov 2026: a source that did not answer must not make the screen easier to pass
    def rising(self):
        return [100.0 * (1.001 ** i) for i in range(300)]

    def test_a_failed_insider_lookup_keeps_the_mark_at_five(self):
        import strategy as S
        kh = [{"recent_activity": "Add 5%"}, {"recent_activity": ""}]
        r = S.score_checks(None, None, 0.2, self.rising(), 0.05, None, kh, {"surprise_pct": -1.0, "move_5d": 0.01})
        self.assertEqual((r["known"], r["score"], r["pass_mark"], r["qualifies"]), (5, 4, 5, False))

    def test_a_failed_holders_lookup_keeps_the_mark_at_five(self):
        import strategy as S
        r = S.score_checks(None, None, 0.2, self.rising(), 0.05, {"open_market_buys_90d": 1, "buy_value_90d": 10.0}, None, {"surprise_pct": -1.0, "move_5d": 0.01})
        self.assertEqual((r["pass_mark"], r["qualifies"]), (5, False))

    def test_a_near_miss_uses_the_shares_own_mark(self):
        import decide as D
        r = {"t": "AAA", "qualifies": False, "score": 3, "of": 7, "known": 5, "pass_mark": 4, "name": "A", "trend_ok": True,
             "checks": [{"id": "value", "pass": False, "needs": "x", "name": "v", "detail": "v"}, {"id": "drift", "pass": False, "needs": "y", "name": "d", "detail": "d"}]}
        out = D.near_misses([r], {"rows": []}, {})
        self.assertEqual(len(out[0]["missing"]), 1)


class ForecastCoverage(unittest.TestCase):
    # 24 Nov 2026: 25 of the 30 shares that passed the checks had no forecast, so they could never become an action
    def test_every_share_that_qualifies_gets_a_forecast(self):
        import forecast as F
        rows = [{"t": "AAA", "qualifies": True}, {"t": "BBB", "qualifies": False}, {"t": "HELD", "qualifies": True}]
        self.assertEqual(F.target_list(["HELD"], ["CARD"], rows), ["HELD", "CARD", "AAA"])

    def test_the_list_has_a_ceiling(self):
        import forecast as F
        rows = [{"t": "T%d" % i, "qualifies": True} for i in range(200)]
        self.assertEqual(len(F.target_list(["HELD"], [], rows)), F.MAX_TARGETS)

    def test_held_shares_survive_the_ceiling(self):
        import forecast as F
        held = ["H%d" % i for i in range(F.MAX_TARGETS + 5)]
        self.assertEqual(F.target_list(held, [], [{"t": "AAA", "qualifies": True}]), held)

    def test_the_clock_starts_the_nightly_job(self):
        text = open(os.path.join(HERE, "..", ".github", "workflows", "clock.yml"), encoding="utf-8").read()
        self.assertIn("gh workflow run history.yml", text)


class SwapSafety(unittest.TestCase):
    # 29 Nov 2026: two actions each sold the whole of one holding, and each sold far more than its buy needed
    def two_ideas(self):
        c = ctx()
        card2 = dict(c["cards"][0], ticker="NEW2", id="I2", key="SCORE:NEW2")
        c["cards"] = c["cards"] + [card2]
        c["fct"]["NEW2"] = c["fct"]["NEW"]
        return c

    def test_one_holding_is_never_sold_twice(self):
        acts, _ = A.today(self.two_ideas())
        sold = [a["sell"]["ticker"] for a in acts if a["type"] == "SWAP"] + [a["ticker"] for a in acts if a["type"] == "SELL"]
        self.assertEqual(len(sold), len(set(sold)), sold)

    def test_a_swap_sells_only_what_the_buy_needs(self):
        c = ctx()
        c["hold"]["OLD"].update(qty=30, value=600.0, cost=360.0)       # a $600 holding; the buy is one $100 share
        acts, _ = A.today(c)
        a = acts[0]
        self.assertEqual(a["type"], "SWAP")
        self.assertLess(a["sell"]["gross"], 110.0)
        self.assertGreater(a["sell"]["shares"], 5.0)

    def test_a_swap_sells_the_whole_holding_when_the_rest_would_be_tiny(self):
        acts, _ = A.today(ctx())                                        # $200 holding: $100 left would be under the smallest order
        a = acts[0]
        self.assertEqual(acts[0]["sell"]["shares"], 10)
        self.assertGreaterEqual(a["sell"]["proceeds"], a["buy"]["usd"] + 0.0)

    def test_the_check_catches_a_double_sale(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "state"))
            acts = [{"type": "SWAP", "ticker": "X", "key": "SCORE:X", "sell": {"ticker": "OLD"}, "line": "1"},
                    {"type": "SWAP", "ticker": "Y", "key": "SCORE:Y", "sell": {"ticker": "OLD"}, "line": "2"}]
            json.dump({"actions": acts, "final": {"headline": "DO THESE 2 THINGS", "text": "1\n2", "lines": ["1", "2"], "action_tickers": ["X", "Y", "OLD"],
                                                  "action_keys": ["SCORE:X", "SCORE:Y"]}}, open(os.path.join(d, "state", "actions.json"), "w"))
            json.dump({"cards": [], "keeps": {}}, open(os.path.join(d, "state", "decisions.json"), "w"))
            self.assertTrue(any("sold twice" in v for v in C.check(d)))
        finally:
            C.ROOT = "."
            shutil.rmtree(d)


class TrustedIdeas(unittest.TestCase):
    # Ben, 1 Dec 2026: "sometimes the app should put trust into my ideas". Trust stops swaps and target-split sales of one
    # holding until a date. It never touches the maximum-loss rule, the take-profit, a number or a size.
    def ask(self, **kw):
        return dict({"kind": "trust", "id": "trust-old-1", "ticker": "OLD", "by": "2027-03-01", "note": "comeback", "at": "2026-12-01T08:00:00Z"}, **kw)

    def rec(self, answers, prev=(), day="2026-12-02", px=None, spy=100.0, kept=(), **kw):
        import trust as T
        return T.records(answers, list(prev), day, {"OLD": 20.0} if px is None else px, spy, kept, **kw)

    def trusted(self, **kw):
        import trust as T
        return T.active({"trust_log": self.rec([self.ask(**kw)])}, "2026-12-02")

    def test_trust_starts_and_ends_on_its_date(self):
        import trust as T
        log = self.rec([self.ask()])
        self.assertEqual(list(T.active({"trust_log": log}, "2026-12-02")), ["OLD"])
        self.assertEqual(T.active({"trust_log": log}, "2027-03-01"), {})        # even when the desk has not run again
        end = self.rec([], log, "2027-03-01", {"OLD": 30.0}, 110.0)[0]          # kept even after its answer file is too old to be read
        self.assertEqual((end["status"], end["move"], end["fund_move"]), ("ended", 0.5, 0.1))
        self.assertEqual(self.rec([self.ask()], [end], "2027-06-01", {"OLD": 5.0}, 200.0)[0]["move"], 0.5)     # an ended result is final

    def test_a_missing_price_never_ends_trust(self):
        log = self.rec([self.ask()], [], px={}, held={"OLD"})                     # no price on the first day either
        self.assertEqual(log[0]["status"], "active")
        log = self.rec([], log, "2026-12-03", {"OLD": 0.0}, None, held={"OLD"})
        self.assertEqual((log[0]["status"], log[0]["move"]), ("active", None))
        log = self.rec([], log, "2026-12-04", {"OLD": 20.0}, 100.0, held={"OLD"})  # scoring starts with the first pair of prices
        self.assertEqual(log[0]["scored_from"], "2026-12-04")
        log = self.rec([], log, "2026-12-07", {"OLD": 22.0}, 101.0, held={"OLD"})
        self.assertEqual((log[0]["move"], log[0]["fund_move"]), (0.1, 0.01))
        self.assertEqual(self.rec([], log, "2026-12-08", {"OLD": 22.0}, 101.0, held=set())[0]["why"], "sold")

    def test_a_late_run_does_not_score_days_after_the_end(self):
        log = self.rec([], self.rec([self.ask()]), "2027-02-26", {"OLD": 22.0}, 105.0)
        end = self.rec([], log, "2027-03-20", {"OLD": 90.0}, 300.0)[0]
        self.assertEqual((end["status"], end["ended"], end["move"], end["scored_to"]), ("ended", "2027-03-01", 0.1, "2027-02-26"))

    def test_should_i_sell_says_sell_at_the_take_profit(self):
        c = ctx()
        c["trusted"] = self.trusted()
        c["plans"] = {"OLD": {"ticker": "OLD", "take_profit": float(c["hold"]["OLD"]["price"]) - 1, "stop": 1.0}}
        a = A.should_sell("OLD", c)[0]
        self.assertEqual((a["type"], a.get("take_profit")), ("SELL", True))
        c["keeps"] = {"OLD": {"target": 99.0, "by": "2027-10-05"}}
        self.assertEqual(A.should_sell("OLD", c)[0]["type"], "HOLD")

    def test_trust_always_has_an_end(self):
        self.assertEqual(self.rec([self.ask(by=None)])[0]["until"], "2027-03-01")
        self.assertEqual(self.rec([self.ask(by="2035-01-01")])[0]["until"], "2027-12-01")
        self.assertEqual(self.rec([self.ask(by="2026-11-01")]), [])
        self.assertEqual(self.rec([self.ask(ticker="<b>")]), [])

    def test_stop_sale_and_renewal_end_it(self):
        log = self.rec([self.ask()])
        self.assertEqual(self.rec([self.ask(), {"kind": "trust_stop", "id": "trust-old-1", "at": "2026-12-03T08:00:00Z"}], log, "2026-12-03")[0]["status"], "ended")
        self.assertEqual(self.rec([self.ask()], log, "2026-12-03", {"NEW": 1.0})[0]["status"], "ended")
        two = self.rec([self.ask(), self.ask(id="trust-old-2", at="2026-12-05T08:00:00Z")], log, "2026-12-05")
        self.assertEqual([(x["id"], x["status"]) for x in two], [("trust-old-1", "ended"), ("trust-old-2", "active")])

    def test_a_share_not_held_or_a_conviction_holding_is_not_trusted(self):
        self.assertEqual(self.rec([self.ask(ticker="ZZZ")]), [])
        self.assertEqual(self.rec([self.ask()], kept=("OLD",)), [])

    def test_a_trusted_holding_never_pays_for_a_swap(self):
        c = ctx()
        self.assertEqual(A.today(ctx())[0][0]["sell"]["ticker"], "OLD")          # without trust it does
        c["trusted"] = self.trusted()
        acts, cands = A.today(c)
        self.assertEqual([a for a in acts if a["type"] == "SWAP"], [])
        self.assertEqual(A.swap_options(cands, acts, c), [])
        a = A.should_sell("OLD", c)[0]
        self.assertEqual(a["type"], "HOLD")
        self.assertIn("2027-03-01", a["line"])

    def test_the_desk_judges_its_cards_with_the_same_trust(self):
        # the desk builds its own inputs, so without the log its cards would still say "in today's answer"
        seen, old = [], (A.build_ctx, A.verdicts_from)
        A.build_ctx, A.verdicts_from = lambda dec=None: seen.append(dec), lambda c: {}
        try:
            log = self.rec([self.ask()])
            A.verdicts([], trust_log=log)
        finally:
            A.build_ctx, A.verdicts_from = old
        self.assertEqual(seen[0]["trust_log"], log)
        src = open(os.path.join(HERE, "..", "ops", "engine", "decide.py"), encoding="utf-8").read()
        self.assertRegex(src, r"actions[.]verdicts[(]wanted.*trust_log")

    def test_the_maximum_loss_and_take_profit_still_sell_it(self):
        c = ctx()
        c["trusted"] = self.trusted()
        c["cards"] = c["cards"] + [{"id": "S1", "key": "SELL:OLD", "kind": "sell", "status": "open", "ticker": "OLD"}]
        self.assertIn(("SELL", "OLD"), [(a["type"], a.get("ticker")) for a in A.today(c)[0]])
        c = ctx()
        c["trusted"] = self.trusted()
        c["plans"] = {"OLD": {"ticker": "OLD", "take_profit": float(c["hold"]["OLD"]["price"]) - 1, "stop": 1.0}}
        self.assertTrue(any(a.get("take_profit") is True and a["ticker"] == "OLD" for a in A.today(c)[0]))

    def test_trust_changes_no_size_or_forecast(self):
        a, b = ctx(), ctx()
        b["trusted"] = self.trusted()
        pick = lambda c: [(x["t"], x["cap"], x["forecast"] if "forecast" in x else None) for x in A.candidates(c)]
        self.assertEqual(pick(a), pick(b))

    def test_a_target_split_sale_leaves_it_out(self):
        c = ctx()
        c["alloc"] = {"plan": {"steps": [{"type": "SELL", "ticker": "OLD", "usd": 100.0, "part": "stocks"}]}}
        self.assertTrue(any(a["type"] == "SELL" for a in A.alloc_tickets(c, 0.0)[0]))
        c["trusted"] = self.trusted()
        self.assertFalse(any(a["type"] == "SELL" for a in A.alloc_tickets(c, 0.0)[0]))

    def test_the_check_catches_a_swap_out_of_a_trusted_holding(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "state"))
            log = self.rec([self.ask(by="2099-01-01", at="2098-12-01T08:00:00Z")])
            json.dump({"cards": [], "keeps": {}, "trust_log": log}, open(os.path.join(d, "state", "decisions.json"), "w"))
            for act, bad in (({"type": "SWAP", "ticker": "X", "sell": {"ticker": "OLD"}}, True), ({"type": "SELL", "ticker": "OLD", "alloc": True}, True),
                             ({"type": "SELL", "ticker": "OLD", "key": "SELL:OLD"}, False)):
                json.dump({"actions": [act]}, open(os.path.join(d, "state", "actions.json"), "w"))
                self.assertEqual(any("idea you back" in v for v in C.check_conviction(d)), bad, act)
            json.dump({"actions": [], "swap_options": [{"type": "SWAP", "ticker": "X", "sell": {"ticker": "OLD"}}]}, open(os.path.join(d, "state", "actions.json"), "w"))
            self.assertTrue(any("idea you back" in v for v in C.check_conviction(d)))
        finally:
            C.ROOT = "."
            shutil.rmtree(d)

    def test_the_record_needs_twenty_ended_ideas(self):
        import trust as T
        one = dict(self.rec([self.ask()])[0], status="ended", move=0.5, fund_move=0.1)
        self.assertIn("too few", T.summary([one] * 19)["text"])
        self.assertNotIn("too few", T.summary([one] * 20)["text"])
        self.assertEqual(T.summary([one] * 20)["beat"], 20)


class ForAndAgainst(unittest.TestCase):
    # Ben, 1 Dec 2026: "if there is a my idea it list reasons for and againts it to help make my decision that can go for all the ideas"
    def src(self, **kw):
        ck = [{"id": "quality", "name": "Good margin", "pass": True, "reading": "margin 34%", "as_of": "2026-09-30"},
              {"id": "value", "name": "Below fair value", "pass": False, "reading": "price $50, value $30", "as_of": "2026-11-27"},
              {"id": "insiders", "name": "Insiders bought more", "pass": None, "reading": "no data", "as_of": None}]
        d = {"decisions": {"keeps": {"KEPT": {}}, "cards": [{"ticker": "CARD", "status": "open", "kind": "idea", "key": "RULE:CARD", "source": "Short-term rule", "refreshed": "2026-11-30T10:00:00Z",
                                                             "why": ["The entry condition was met"], "against": ["Your fill will differ."]},
                                                            {"ticker": "GONE", "status": "expired", "kind": "idea", "why": ["old"]}],
                           "trust_log": [{"ticker": "MINE", "status": "active", "until": "2027-03-01", "note": "comeback"}]},
             "strategy": {"edge": {"rows": [{"t": "MINE", "checks": ck}, {"t": "KEPT", "checks": ck}]}},
             "snapshot": {"positions": [{"ticker": t, "last_price": 50.0, "price_as_of": "2026-11-30T21:00Z"} for t in ("MINE", "KEPT")]},
             "forecasts": {"as_of": "2026-11-30T22:00:00Z", "targets": {}}, "smart": {"alerts": []}, "theses": {"theses": []}, "results": {}, "files": {}, "memos": {}}
        d.update(kw)
        return d

    def build(self, **kw):
        import reasons as R
        return R.build(self.src(**kw), "2026-12-01")["items"]

    def test_checks_become_reasons_and_unknown_is_neither(self):
        x = self.build()["MINE"]
        self.assertEqual([r["text"] for r in x["for"]], ["Passed: Good margin. Reading: margin 34%"])
        self.assertEqual([r["text"] for r in x["against"]], ["Did not pass: Below fair value. Reading: price $50, value $30"])
        self.assertTrue(any("Insiders bought more" in m for m in x["missing"]))
        self.assertTrue(all(r["source"] and r["as_of"] for r in x["for"] + x["against"]))

    def test_a_conviction_holding_is_never_argued_about(self):
        files = {"MINE": {"ticker": "MINE", "bull": {"text": "Better than KEPT on growth.", "source": "committee memo 2026-11-30"},
                          "bear": {"items": [{"risk": "Same risks as Kept", "would_show_as": "x"}, {"risk": "Debt is high", "would_show_as": "a new loan"}], "source": "committee memo 2026-11-30"}}}
        items = self.build(files=files, theses={"theses": [{"ticker": "KEPT", "idea": "x"}]})
        self.assertNotIn("KEPT", items)
        self.assertNotIn("kept", json.dumps(items).lower())
        self.assertTrue(any("Debt is high" in r["text"] for r in items["MINE"]["against"]))

    def test_bens_own_claim_is_shown_but_is_not_evidence(self):
        x = self.build()["MINE"]
        self.assertEqual((x["mine"], x["idea"]), (True, "comeback"))
        self.assertNotIn("comeback", json.dumps(x["for"]))
        y = self.build(theses={"theses": [{"ticker": "FILM", "idea": "box office", "red_flags": [{"date": "2026-09-21", "headline": "New debt", "source": "Bloomberg"}]}]})["FILM"]
        self.assertEqual((y["mine"], y["idea"], y["for"]), (True, "box office", []))
        self.assertEqual((y["against"][0]["text"], y["against"][0]["source"], y["against"][0]["as_of"]), ("New debt", "Bloomberg", "2026-09-21"))
        self.assertFalse(self.build(decisions={"keeps": {}, "cards": [], "trust_log": [{"ticker": "MINE", "status": "active", "until": "2026-12-01", "note": "x"}]})["MINE"]["mine"])
        self.assertTrue(self.build(results={"own": {"positions": [{"ticker": "MINE"}]}}, decisions={"keeps": {}, "cards": []})["MINE"]["mine"])

    def test_committee_notes_carry_their_author_date_and_the_price_now(self):
        # a memo can quote an old, frozen price
        f = {"MINE": {"ticker": "MINE", "bull": {"text": "It held $40.00.", "source": "committee memo 2026-11-30"}, "bear": {"items": None}}}
        x = self.build(files=f, memos={"MINE": {"date": "2026-11-30", "vote": {"decision": "DECLINE"}}})["MINE"]
        n = [r for r in x["for"] if "40.00" in r["text"]][0]
        self.assertEqual((n["kind"], n["as_of"]), ("notes", "2026-11-30"))
        self.assertIn("written by Claude", n["source"])
        self.assertEqual((x["price"], x["price_as_of"]), (50.0, "2026-11-30T21:00Z"))
        self.assertTrue(any("committee" in r["text"].lower() and "DECLINE" in r["text"] for r in x["against"]))
        self.assertFalse(any("MORE WORK" in r["text"] for r in self.build(memos={"MINE": {"date": "2026-11-30", "vote": {"decision": "MORE WORK"}}})["MINE"]["for"]))

    def test_a_moat_note_is_not_a_case_for_buying(self):
        # with no case for it, the company file repeats the moat note, which said "No clear moat"
        f = {"MINE": {"ticker": "MINE", "bull": {"text": "No clear moat: costs are high.", "source": "committee memo 2026-11-16"}}}
        x = self.build(files=f, memos={"MINE": {"date": "2026-11-16", "memo": {"moat": "No clear moat: costs are high."}, "vote": {"decision": "DECLINE"}}})["MINE"]
        self.assertNotIn("No clear moat", json.dumps(x["for"]))
        self.assertTrue(any("no case for it" in m for m in x["missing"]))

    def test_old_position_figures_are_left_out_and_an_old_price_is_named(self):
        # position figures in a note are worked out from the price of that day
        f = {"MINE": {"ticker": "MINE", "bear": {"items": [{"risk": "Already underwater", "would_show_as": "40% below its cost (pack: position)"},
                                                           {"risk": "No accounts yet", "would_show_as": "no filing"}], "source": "committee memo 2026-11-30"}}}

        def memo(price):
            return {"MINE": {"date": "2026-11-30", "vote": {"decision": "MORE WORK"}, "memo": {"key_numbers": [{"name": "Share price", "value": "$%s (pack)" % price}]}}}
        x = self.build(files=f, memos=memo("40.00"))["MINE"]
        self.assertNotIn("underwater", json.dumps(x["against"]))
        self.assertTrue("No accounts yet" in json.dumps(x["against"]) and any("left out" in m for m in x["missing"]))
        self.assertTrue("$40.00" in x["note"] and "$50.00" in x["note"])
        self.assertEqual(self.build(files=f, memos=memo("49.00"))["MINE"]["note"], "")
        self.assertEqual(self.build(memos=memo("1,050.00"))["MINE"]["note"].count("$1,050.00"), 1)

    def test_no_screen_or_answer_counts_the_reasons(self):
        import answer as AN
        a = AN.reasons_answer("Reasons for and against MINE?", {"for_and_against": {"MINE": self.build()["MINE"]}})
        self.assertIsNone(re.search(r"[0-9]+ (reasons )?(for|against)", a["answer"]))
        with open(os.path.join(HERE, "..", "mc", "p27.js"), encoding="utf-8") as h:
            js = h.read()
        self.assertNotRegex(js, r'length[)]?[+]" (for|against)|name[+]" [(]"[+]xs[.]length')

    def test_one_bad_record_never_stops_the_list(self):
        bad = ["text", None, 5, []]
        for kw in ({"snapshot": {"positions": bad}}, {"theses": bad}, {"theses": {"theses": bad + [{"ticker": "MINE", "idea": 5, "red_flags": bad}]}}, {"results": bad}, {"strategy": {"edge": {"rows": bad + [{"t": "MINE", "checks": bad}]}}},
                   {"files": {"MINE": {"ticker": "MINE", "bull": "text", "bear": bad, "news": bad}}}, {"files": {"MINE": "text"}}, {"memos": {"MINE": "text"}}, {"memos": {"MINE": {"vote": "x", "memo": {"key_numbers": bad + [{"name": "Price", "value": "$,"}]}}}},
                   {"smart": {"alerts": bad + [{"ticker": "MINE", "what": "P - Purchase", "value": "n/a"}]}}, {"forecasts": bad},
                   {"forecasts": {"targets": {"MINE": {"h": {"1y": {"f": {"beat": {"p": "high", "cases": "many"}}}}}}}},
                   {"decisions": {"keeps": {}, "trust_log": bad, "cards": bad + [{"ticker": "MINE", "status": "open", "kind": "idea", "why": "One whole sentence", "against": 5}]}}):
            self.assertIsInstance(self.build(**kw), dict, kw)
        x = self.build(decisions={"keeps": {}, "cards": [{"ticker": "CARD", "status": "open", "kind": "idea", "why": "One whole sentence"}]})["CARD"]
        self.assertEqual([r["text"] for r in x["for"]], ["One whole sentence"])
        self.assertEqual(x["for"][0]["as_of"], "date not given")

    def test_a_failed_build_clears_the_old_list(self):
        import reasons as R
        d, old = tempfile.mkdtemp(), (R.ROOT, R.build)
        os.makedirs(os.path.join(d, "state"))
        p = os.path.join(d, "state", "reasons.json")
        with open(p, "w") as f:
            json.dump({"items": {"OLD": {}}}, f)
        try:
            R.ROOT, R.build = d, lambda s, t: 1 / 0
            with self.assertRaises(ZeroDivisionError):
                R.run("2026-12-01T00:00:00Z")
            with open(p) as f:
                got = json.load(f)
            self.assertEqual((got["items"], got["failed"]), ({}, True))
        finally:
            R.ROOT, R.build = old
            shutil.rmtree(d)

    def test_the_conviction_name_is_kept_out_of_ideas_sources_and_company_names(self):
        dec = {"keeps": {"KEPT": {}, "A": {}}, "cards": [], "trust_log": [{"ticker": "MINE", "status": "active", "until": "2027-03-01", "note": "like kept, it grows"}]}
        files = {"KEPT": {"ticker": "KEPT", "name": "Wheelhouse Technologies, Inc."},
                 "MINE": {"ticker": "MINE", "bull": {"text": "It beats Wheelhouse on a growth measure.", "source": "x"}, "bear": {"items": [{"risk": "Debt is a risk"}]}}}
        items = self.build(decisions=dec, files=files, theses={"theses": [{"ticker": "FILM", "idea": "As big as Wheelhouse", "red_flags": [{"headline": "New debt", "source": "Kept News"}]}]})
        self.assertIsNone(re.search("kept|wheelhouse", json.dumps(items), re.I))
        self.assertTrue(items["MINE"]["mine"] and items["FILM"]["mine"])
        self.assertIn("Debt is a risk", json.dumps(items["MINE"]["against"]))       # a one-letter ticker never matches the word "a"
        with open(os.path.join(HERE, "..", "mc", "p27.js"), encoding="utf-8") as h:
            self.assertIn("keeps", h.read())

    def test_asked_about_a_conviction_holding_the_answer_is_bens_decision(self):
        import answer as AN
        f = {"for_and_against": {}, "standing_decisions": {"KEPT": {"target": 99.0, "by": "2027-10-05"}}, "system_answer": {"lines": ["SWAP X for Y."]}}
        for q in ("Reasons for and against KEPT?", "Should I sell KEPT? Pros and cons", "For and against KEPT or MINE?"):
            t = AN.render(AN.reasons_answer(q, dict(f, for_and_against={"MINE": self.build()["MINE"]})))
            self.assertTrue(t.startswith("KEPT is your conviction holding") and "$99.00" in t and "2027-10-05" in t, t)
            self.assertIsNone(re.search(r"AGAINST:|SWAP|\bsell|trim", t), t)
        self.assertIsNone(AN.reasons_answer("What is KEPT worth?", f))

    def test_the_forecast_is_not_cut_from_the_answer(self):
        import answer as AN
        xs = [{"text": "Passed: check %d" % n, "source": "s", "as_of": "d", "kind": "check"} for n in range(12)] + [{"text": "The model gives it 60%", "source": "s", "as_of": "d", "kind": "forecast"}]
        t = AN.render(AN.reasons_answer("pros and cons of MINE", {"for_and_against": {"MINE": {"note": "", "missing": [], "for": xs, "against": []}}}))
        self.assertTrue("The model gives it 60%" in t and "more on the FOR & AGAINST screen" in t)

    def test_odd_tickers_and_numbers_never_stop_the_list(self):
        ok = {"t": "MINE", "checks": [{"id": ["x"], "name": "Good margin", "pass": True, "reading": "34%"}]}
        for bad in (["X"], {"a": 1}, 5, None, ""):
            items = self.build(snapshot={"positions": [{"ticker": bad}]}, strategy={"edge": {"rows": [{"t": bad, "checks": []}, ok]}}, theses={"theses": [{"ticker": bad}]},
                               decisions={"keeps": {"": {}}, "cards": [{"ticker": bad, "status": "open", "kind": "idea", "key": "SCORE:X", "why": ["x"]},
                                                                      {"ticker": "CARD", "status": ["open"], "kind": {"a": 1}}], "trust_log": [{"ticker": bad, "status": "active", "until": "2027-03-01"}]},
                               memos={"MINE": {"vote": {"decision": ["x"]}}})
            self.assertEqual([r["text"] for r in items["MINE"]["for"]], ["Passed: Good margin. Reading: 34%"], bad)
        for v in (float("nan"), float("inf"), "nan"):
            f = {"targets": {"MINE": {"h": {"1y": {"f": {"beat": {"p": 0.7, "cases": v}}}}}}}
            t = json.dumps(self.build(forecasts=f, smart={"alerts": [{"ticker": "MINE", "what": "P - Purchase", "value": v}]}))
            self.assertIsNone(re.search(r"nan|inf\b|70%", t, re.I))

    def test_the_action_line_is_only_ever_about_the_same_share(self):
        import answer as AN
        it = {"MINE": self.build()["MINE"]}

        def first(line):
            return AN.render(AN.reasons_answer("Should I sell OTHER? Pros and cons of MINE", {"for_and_against": it, "system_answer": {"lines": [line]}}))
        for line in ("SELL OTHER 5 now.", "HOLD: do nothing today."):
            t = first(line)
            self.assertTrue(t.startswith("Here are both sides of MINE") and line not in t and "Ask what to do in its own question" in t, t)
        for line in ("HOLD MINE: x.", "SWAP: sell 0.5 OTHER at $9.00 (proceeds $4.50 after fees, no tax), buy 0.2 MINE at limit $20.00 ($4.00).",
                     "SWAP: sell 0.5 MINE at $9.00 (proceeds $4.50), buy 0.2 OTHER at limit $20.00.", "BUY 1,200.5 MINE at limit $2.00.", "SELL 0.5 MINE at limit $9.00: it fell."):
            self.assertTrue(first(line).startswith(line), line)
        self.assertNotIn("no action", first("SELL OTHER 5 now.").lower())       # it was not looked up, so it is never denied

    def test_words_are_not_taken_for_tickers_when_one_is_typed_in_capitals(self):
        import answer as AN
        it = dict((t, {"ticker": t}) for t in ("MINE", "NOW", "ALL"))
        self.assertEqual(list(AN.reasons_for("all pros and cons of MINE now", it)), ["MINE"])
        self.assertEqual(list(AN.reasons_for("for/against mine?", it)), ["MINE"])
        self.assertEqual(list(AN.reasons_for("For and against NOW?", it)), ["NOW"])

    def test_a_bad_target_never_stops_the_conviction_answer(self):
        import answer as AN
        for k in ({"target": "high"}, {"target": None}, None, "text"):
            t = AN.render(AN.reasons_answer("pros and cons of KEPT or MINE", {"standing_decisions": {"KEPT": k}, "for_and_against": {"MINE": self.build()["MINE"]}}))
            self.assertTrue("Your target: not set" in t and "Ask about MINE in its own question" in t, t)

    def test_the_answer_keeps_the_warnings_and_dates(self):
        import answer as AN
        x = {"MINE": {"ticker": "MINE", "note": "", "missing": [], "against": [], "for": [{"text": "The model gives it 70% (estimate from 50 similar past cases; unproven live)", "source": "Forecaster", "as_of": "date not given"},
                                                                                          {"text": "word " * 80, "source": "s", "as_of": "2026-11-30"}]}}
        t = AN.render(AN.reasons_answer("pros and cons of MINE.", {"for_and_against": x}))
        self.assertIn("unproven live", t)
        self.assertIn("...", t)
        self.assertNotIn("None", t)

    def test_the_question_decides_whether_the_lists_are_the_answer(self):
        import answer as AN
        it = {"MINE": self.build()["MINE"], "ON": dict(self.build()["MINE"], ticker="ON")}
        for q in ("What are the reasons for the MINE drop?", "Who are the pros buying MINE?", "Reasons for and against KEPT?", "For and against buying shares on the dip?", "For and against MINE or ON?"):
            self.assertIsNone(AN.reasons_answer(q, {"for_and_against": AN.reasons_for(q, it)}), q)
            self.assertFalse(len(AN.reasons_for(q, it)) == 1 and AN.REASONS.search(q), q)
        for q in ("Reasons for and against MINE.", "what are the pros and cons of mine?", "reasons against MINE", "For and against ON?"):
            self.assertEqual(len(AN.reasons_for(q, it)), 1, q)
        self.assertEqual(AN.reasons_for("How much MINE should I buy?", it), {})      # no new figures in the facts of other questions
        q = "Should I sell MINE? Reasons for and against"
        a = AN.reasons_answer(q, {"for_and_against": AN.reasons_for(q, it), "system_answer": {"head": "h", "lines": ["HOLD MINE: above your line.", None]}})
        self.assertTrue(a["answer"].startswith("HOLD MINE: above your line."))
        self.assertIn("both sides", a["answer"])

    def test_the_forecast_is_a_reason_only_when_it_says_something(self):
        def fc(p, cases=500):
            return {"as_of": "2026-11-30T22:00:00Z", "targets": {"MINE": {"h": {"1y": {"f": {"beat": {"p": p, "cases": cases}}}}}}}

        def where(f):
            x = self.build(forecasts=f)["MINE"]
            return tuple(sum("to beat the S&P 500 fund" in r["text"] for r in x[k]) for k in ("for", "against"))
        self.assertEqual([where(fc(.6)), where(fc(.4)), where(fc(.5)), where(fc(.9, 19)), where({"targets": {"MINE": {"none": "no history"}}})],
                         [(1, 0), (0, 1), (0, 0), (0, 0), (0, 0)])
        self.assertTrue(any("too few cases" in m for m in self.build(forecasts=fc(.9, 19))["MINE"]["missing"]))

    def test_insiders_and_news_only_count_for_their_own_share(self):
        al = [{"ticker": "MINE", "what": "P - Purchase", "value": 5000000.0, "filed": "2026-11-23"}, {"ticker": "MINE", "what": "S - Sale", "value": -2000000.0, "filed": "2026-11-20"},
              {"ticker": "KEPT", "what": "S - Sale", "value": -9.0, "filed": "2026-11-20"}]
        news = [{"title": "Good", "thesis": "strengthens", "first_seen": "2026-11-29T01:00:00Z", "url": "javascript:alert(1)"}, {"title": "Bad", "thesis": "weakens", "first_seen": "2026-11-28T01:00:00Z", "url": "https://x.y/z"},
                {"title": "Nothing", "thesis": "no change", "first_seen": "2026-11-28T01:00:00Z"}]
        x = self.build(smart={"alerts": al}, files={"MINE": {"ticker": "MINE", "news": news}})["MINE"]
        f, a = json.dumps(x["for"]), json.dumps(x["against"])
        self.assertIn("$5,000,000", f)
        self.assertIn("$2,000,000", a)
        self.assertTrue("Good" in f and "Bad" in a and "Nothing" not in f + a and "javascript" not in f and "https://x.y/z" in a)

    def test_open_cards_are_covered_and_closed_ones_are_not(self):
        items = self.build()
        self.assertEqual(([r["text"] for r in items["CARD"]["for"]], [r["text"] for r in items["CARD"]["against"]]), (["The entry condition was met"], ["Your fill will differ."]))
        self.assertNotIn("GONE", items)

    def test_it_gives_no_score_and_no_action_uses_it(self):
        x = self.build()["MINE"]
        self.assertEqual(set(x), {"ticker", "mine", "idea", "price", "price_as_of", "for", "against", "missing", "note"})
        for f in ("actions", "allocation", "plans", "forecast"):
            with open(os.path.join(HERE, "..", "ops", "engine", f + ".py"), encoding="utf-8") as h:
                self.assertNotIn("reasons.json", h.read())

    def test_ant_names_the_conflict(self):
        x = self.build(decisions={"keeps": {}, "cards": [], "trust_log": [{"ticker": "ANT", "status": "active", "until": "2027-03-01", "note": ""}]})["ANT"]
        self.assertIn("Anthropic", x["note"])
        self.assertEqual(self.build()["MINE"]["note"], "")

    def test_the_advisor_lists_them_without_a_claude_call(self):
        import answer as AN
        item = dict(self.build()["MINE"])
        facts = {"for_and_against": {"MINE": item}}
        a = AN.reasons_answer("What are the reasons for and against MINE?", facts)
        self.assertTrue("Good margin" in json.dumps(a) and "Below fair value" in json.dumps(a))
        self.assertIsNone(AN.reasons_answer("Reasons for and against KEPT?", facts))
        self.assertIsNone(AN.reasons_answer("What is MINE worth?", facts))


class CopiedEngineFiles(unittest.TestCase):
    # 1 Dec 2026: the questions job copies a named list of engine files; a new import missing from that list stops every answer
    def test_every_engine_file_a_job_needs_is_copied(self):
        root = os.path.join(HERE, "..")
        eng = set(f[:-3] for f in os.listdir(os.path.join(root, "ops", "engine")) if f.endswith(".py"))
        for w in sorted(os.listdir(os.path.join(root, ".github", "workflows"))):
            with open(os.path.join(root, ".github", "workflows", w), encoding="utf-8") as f:
                got = set(re.findall(r"_code/ops/engine/(\w+)[.]py", f.read()))
            for g in sorted(got & eng):
                with open(os.path.join(root, "ops", "engine", g + ".py"), encoding="utf-8") as f:
                    need = set(re.findall(r"^(?:import|from) (\w+)", f.read(), re.M)) & eng
                self.assertEqual(need - got, set(), "%s copies %s.py but not what it imports" % (w, g))


class OneSwapPerIdea(unittest.TestCase):
    # 30 Nov 2026: the answer made a swap, and "other swaps" offered the same buy again, paid by other holdings
    def options(self, pairs, acts=()):
        # pairs: (sold, bought, margin); the pricing of each swap is tested elsewhere
        cands = [{"t": t} for t in sorted(set(p[1] for p in pairs))]
        old = A.swap_choices, A.swap_better, A.check_lines
        A.swap_choices = lambda x, c, used=(): [{"sell": s, "margin": m} for s, t, m in pairs if t == x["t"] and s not in used]
        A.swap_better = lambda x, o, c: {"type": "SWAP", "ticker": x["t"], "sell": {"ticker": o["sell"]}, "buy": {"ticker": x["t"]}, "margin": o["margin"]}
        A.check_lines = lambda acts, c: (acts, [])
        try:
            return [(a["sell"]["ticker"], a["buy"]["ticker"]) for a in A.swap_options(cands, list(acts), {})]
        finally:
            A.swap_choices, A.swap_better, A.check_lines = old

    def test_a_share_bought_in_the_answer_is_not_offered_again(self):
        acts = [{"type": "SWAP", "ticker": "IDEAX", "sell": {"ticker": "HOLDA"}, "buy": {"ticker": "IDEAX"}}]
        self.assertEqual(self.options([("HOLDB", "IDEAX", .3), ("HOLDC", "IDEAX", .2)], acts), [])
        self.assertEqual(self.options([("HOLDC", "IDEAX", .2)], [{"type": "BUY", "ticker": "IDEAX"}]), [])

    def test_a_holding_sold_in_the_answer_is_not_sold_again(self):
        acts = [{"type": "SWAP", "ticker": "IDEAX", "sell": {"ticker": "HOLDA"}, "buy": {"ticker": "IDEAX"}}, {"type": "SELL", "ticker": "HOLDC"}]
        self.assertEqual(self.options([("HOLDA", "IDEAY", .3), ("HOLDC", "IDEAY", .2), ("HOLDB", "IDEAY", .1)], acts), [("HOLDB", "IDEAY")])

    def test_each_option_is_a_different_swap_best_first(self):
        self.assertEqual(self.options([("HOLDB", "IDEAX", .3), ("HOLDC", "IDEAX", .2), ("HOLDB", "IDEAY", .25), ("HOLDC", "IDEAY", .1)]),
                         [("HOLDB", "IDEAX"), ("HOLDC", "IDEAY")])

    def test_two_cards_for_one_share_give_one_action(self):
        c = ctx()
        c["cards"] = c["cards"] + [dict(c["cards"][0], id="I2", key="PEAD:NEW")]
        c["free_cash"] = 500.0
        for k in c["cards"]:
            k.pop("sector", None)
        acts, _ = A.today(c)
        self.assertEqual([A.act_ticker(a) for a in acts if a["type"] in ("BUY", "SWAP")].count("NEW"), 1)

    def test_the_check_catches_a_repeated_swap(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "state"))
            act = {"type": "SWAP", "ticker": "X", "key": "SCORE:X", "sell": {"ticker": "OLD"}, "buy": {"ticker": "X"}, "line": "1"}
            json.dump({"actions": [act], "swap_options": [dict(act, sell={"ticker": "OTHER"})],
                       "final": {"headline": "DO THIS 1 THING", "text": "1", "lines": ["1"], "action_tickers": ["X", "OLD"], "action_keys": ["SCORE:X"]}},
                      open(os.path.join(d, "state", "actions.json"), "w"))
            json.dump({"cards": [], "keeps": {}}, open(os.path.join(d, "state", "decisions.json"), "w"))
            self.assertTrue(any("offered more than once" in v for v in C.check(d)))
        finally:
            C.ROOT = "."
            shutil.rmtree(d)


class BigHitTracker(unittest.TestCase):
    # Ben, 30 Nov 2026: the Big hit tracker. Paper only; every case is saved before its result and never removed.
    ROW = {"symbol": "SLGL", "name": "Sol-Gel Technologies Ltd. Ordinary Shares", "lastsale": "$60.00", "volume": "80000", "marketCap": "180000000", "sector": "Health Care", "country": "Israel"}
    TRIAL = {"nct": "NCT1", "title": "Gel for Gorlin", "sponsor": "Sol-Gel Technologies, Ltd.", "done": "2026-08-20", "status": "COMPLETED", "has_results": False}

    def src(self, news=(), bars=None, trials=None, rows=None, status=None):
        import bighit as B
        bars = bars if bars is not None else [{"d": "2026-10-30", "o": 60.0, "c": 60.0}, {"d": "2026-11-02", "o": 60.0, "c": 60.0}]
        return B.Sources(rows=lambda: rows if rows is not None else [self.ROW], trials=lambda a, z: trials if trials is not None else [self.TRIAL],
                         by_id=lambda ids: status if status is not None else [self.TRIAL], news=lambda t, since=None: None if news is None else list(news),
                         bars=lambda t, start: bars, cash=lambda t, day: {"months": None, "text": "not known"})

    def step(self, prev, day=None, **kw):
        import bighit as B
        return B.step(prev, self.src(**kw), day or datetime.date(2026, 11, 2))

    def test_a_trial_is_matched_and_its_window_is_an_estimate_from_the_register_date(self):
        c = self.step({})["cases"][0]
        self.assertEqual((c["ticker"], c["status"], c["listed"]), ("SLGL", "waiting", "2026-11-02"))
        self.assertEqual((c["window"]["from"], c["window"]["to"]), ("2026-09-19", "2027-01-17"))

    def test_a_month_only_date_covers_the_whole_month(self):
        import bighit as B
        self.assertEqual(B.window("2026-11"), {"from": "2026-12-01", "to": "2027-04-29"})

    def test_a_result_already_out_is_never_listed(self):
        n = [{"date": "2026-10-19", "title": "Sol-Gel Gel Meets Phase 3 Goal", "url": ""}]
        self.assertEqual(self.step({}, news=n)["cases"], [])

    def test_a_past_jump_is_never_listed(self):
        bars = [{"d": "2026-10-01", "o": 20.0, "c": 20.0}, {"d": "2026-10-02", "o": 50.0, "c": 60.0}]
        self.assertEqual(self.step({}, bars=bars)["cases"], [])

    def test_without_news_or_prices_nothing_is_listed(self):
        self.assertEqual(self.step({}, news=None)["cases"], [])
        self.assertEqual(self.step({}, bars=[])["cases"], [])

    def test_stopped_and_follow_up_trials_are_not_listed(self):
        for ch in ({"status": "TERMINATED"}, {"title": "Long-term Extension of Gel"}, {"has_results": True}, {"done": "2026-01-01"}):
            self.assertEqual(self.step({}, trials=[dict(self.TRIAL, **ch)])["cases"], [], ch)

    def test_the_result_and_its_price_move_are_recorded(self):
        bars = [{"d": "2026-11-27", "o": 59.52, "c": 54.78}, {"d": "2026-11-30", "o": 169.925, "c": 192.63}, {"d": "2026-12-01", "o": 190.0, "c": 189.0}]
        n = [{"date": "2026-11-30", "title": "Sol-Gel Surges As Phase 3 Trial Meets Primary Endpoint", "url": "u"}]
        c = self.step(self.step({}), datetime.date(2026, 12, 1), news=n, bars=bars)["cases"][0]
        self.assertEqual((c["status"], c["result"]["wording"], c["counted"]), ("reported", "positive", True))
        self.assertAlmostEqual(c["reaction"]["move"], 2.5164, 3)
        self.assertAlmostEqual(c["reaction"]["at_open"], 2.1020, 3)
        self.assertAlmostEqual(c["reaction"]["after_open"], 0.1336, 3)

    def test_the_move_waits_for_the_day_after_the_headline(self):
        n = [{"date": "2026-11-30", "title": "Sol-Gel Phase 3 Trial Fails", "url": ""}]
        bars = [{"d": "2026-11-27", "o": 60.0, "c": 60.0}, {"d": "2026-11-30", "o": 60.0, "c": 61.0}]
        two = self.step(self.step({}), datetime.date(2026, 11, 30), news=n, bars=bars)
        self.assertEqual((two["cases"][0]["status"], two["cases"][0]["reaction"]), ("reported", None))
        three = self.step(two, datetime.date(2026, 12, 1), news=n, bars=bars + [{"d": "2026-12-01", "o": 20.0, "c": 18.3}])
        self.assertAlmostEqual(three["cases"][0]["reaction"]["move"], -0.7, 3)

    def test_a_result_on_the_listing_day_does_not_count(self):
        n = [{"date": "2026-11-02", "title": "Sol-Gel Phase 3 Trial Meets Goal", "url": ""}]
        c = self.step(self.step({}), datetime.date(2026, 11, 4), news=n)["cases"][0]
        self.assertEqual((c["status"], c["counted"]), ("reported", False))

    def test_headlines_are_read_by_fixed_rules(self):
        import bighit as B

        def w(t, name="Sol-Gel Technologies Ltd."):
            return B.headline(t, name, "SLGL")
        self.assertEqual(w("Sol-Gel (SLGL) Surges 217% In Premarket As Phase 3 Gorlin Trial Meets Primary Endpoint"), "positive")
        self.assertEqual(w("Sol-Gel Phase 3 trial did not meet its primary endpoint"), "negative")
        self.assertEqual(w("Sol-Gel Announces Topline Results From Phase 3 Trial"), "unclear")
        self.assertEqual(w("Disc Medicine's Bitopertin Meets All Phase 3 Goals; FDA Resubmission Planned", "Disc Medicine Inc."), "positive")
        for t in ("Sol-Gel Technologies to Host Conference Call to Discuss Top-Line Results from Pivotal Phase 3 Clinical Trial",
                  "Sol-Gel (SLGL) Surges 53% Overnight Ahead Of Phase 3 Gorlin Syndrome Results", "Monday's Biotech Stock Movers: SLGL +250%",
                  "Sol-Gel Reports Third Quarter 2026 Financial Results and SGT-610 Clinical Progress", "Sol-Gel Misses Phase 2 Goals", "Other Pharma Meets Phase 3 Goal"):
            self.assertIsNone(w(t), t)

    def test_real_results_with_extra_words_are_read_and_other_news_is_not(self):
        import bighit as B
        n = "Sol-Gel Technologies Ltd."
        for t, want in (("Sol-Gel Announces Positive Topline Results from Phase 3 Trial and to Host Conference Call", "positive"),
                        ("Sol-Gel Reports Positive Phase 3 Results; Expects to Submit NDA", "positive"),
                        ("Sol-Gel late-stage study misses main goal", "negative"),
                        ("Sol-Gel ends Phase 2/3 trial for futility", "negative"),
                        ("Sol-Gel Reports Third Quarter Financial Results and Positive Phase 3 Data", "unclear"),
                        ("Sol-Gel stock hits 52-week high; Phase 3 trial underway", None),
                        ("Why Sol-Gel wins with investors before Phase 3", None),
                        ("Sol-Gel Announces Presentation of Phase 3 Data at ASH", None),
                        ("Sol-Gel Announces Positive Topline Results from Phase 2 Trial", None),
                        ("Sol-Gel could meet its Phase 3 goal, analyst says", None),
                        ("Sol-Gel misses revenue estimates as Phase 3 costs rise", None)):
            self.assertEqual(B.headline(t, n, "SLGL"), want, t)

    def test_an_unclear_headline_never_closes_a_case_early(self):
        n = [{"date": "2026-11-20", "title": "Sol-Gel Announces Topline Results From Phase 3 Trial", "url": ""}]
        two = self.step(self.step({}), datetime.date(2026, 11, 21), news=n)
        self.assertEqual((two["cases"][0]["status"], two["cases"][0]["possible"]["date"]), ("waiting", "2026-11-20"))
        c = self.step(two, datetime.date(2027, 3, 1), trials=[])["cases"][0]
        self.assertEqual((c["status"], c["result"]["wording"]), ("reported", "unclear"))

    def test_an_unfinished_trading_day_is_never_used(self):
        import bighit as B
        bars = [{"d": "2026-11-27", "o": 1, "c": 1}, {"d": "2026-11-30", "o": 1, "c": 9}]
        u = datetime.timezone.utc
        self.assertEqual(len(B.finished(bars, datetime.datetime(2026, 11, 30, 18, 0, tzinfo=u))), 1)
        self.assertEqual(len(B.finished(bars, datetime.datetime(2026, 11, 30, 23, 10, tzinfo=u))), 2)
        self.assertEqual(len(B.finished(bars, datetime.datetime(2026, 12, 1, 1, 0, tzinfo=u))), 2)

    def test_headline_dates_given_as_time_ago(self):
        import bighit as B
        now = datetime.datetime(2026, 11, 30, 2, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual([B.news_date(x, now) for x in ("Nov 27, 2026", "3 days ago", "5 hours ago", "someday")], ["2026-11-27", "2026-11-27", "2026-11-29", None])

    def test_a_trial_stopped_before_its_register_date_is_never_listed(self):
        # RCUS, 30 Nov 2026: stopped for futility in December 2025, but the register says completed in August 2026
        for t in ("Sol-Gel Discontinues Phase 3 Gorlin Trial", "Sol-Gel Halts Phase 3 Study", "Sol-Gel Phase 3 Trial Fails"):
            self.assertEqual(self.step({}, news=[{"date": "2025-12-12", "title": t, "url": ""}])["cases"], [], t)
        self.assertEqual(len(self.step({}, news=[{"date": "2025-01-10", "title": "Sol-Gel Phase 3 Trial Fails", "url": ""}])["cases"]), 1)

    def test_a_stop_headline_is_kept_so_a_failure_is_not_lost(self):
        n = [{"date": "2026-11-20", "title": "Sol-Gel Discontinues Phase 3 Trial", "url": ""}]
        two = self.step(self.step({}), datetime.date(2026, 11, 21), news=n)
        self.assertEqual((two["cases"][0]["status"], two["cases"][0]["possible"]["date"]), ("waiting", "2026-11-20"))
        self.assertEqual(self.step(two, datetime.date(2027, 3, 1), trials=[])["cases"][0]["status"], "reported")

    def test_news_must_reach_back_far_enough(self):
        import bighit as B

        def rows(a, n):
            return [{"created": "Nov %02d, 2026" % a, "title": "x", "url": ""}] * n
        now = datetime.datetime(2026, 11, 30, tzinfo=datetime.timezone.utc)
        self.assertIsNone(B.read_news(lambda off: rows(20, 50), "2025-11-30", now))          # always full, never old enough
        self.assertEqual(len(B.read_news(lambda off: rows(20, 50) if off == 0 else rows(1, 3), "2025-11-30", now)), 53)
        self.assertEqual(len(B.read_news(lambda off: rows(20, 50), None, now)), 50)

    def test_an_undated_result_headline_blocks_a_listing(self):
        n = [{"date": None, "title": "Sol-Gel Phase 3 Trial Meets Goal", "url": ""}]
        self.assertEqual(self.step({}, news=n)["cases"], [])

    def test_a_paused_trial_keeps_waiting(self):
        c = self.step(self.step({}), datetime.date(2026, 12, 1), status=[dict(self.TRIAL, status="SUSPENDED")], trials=[])["cases"][0]
        self.assertEqual(c["status"], "waiting")

    def test_a_share_split_does_not_look_like_a_gain(self):
        bars = [{"d": "2026-11-02", "o": 600.0, "c": 600.0}, {"d": "2026-11-20", "o": 610.0, "c": 610.0}]
        c = self.step(self.step({}), datetime.date(2026, 11, 20), bars=bars)["cases"][0]
        self.assertEqual((c["price_listed"], c["price_listed_adj"], c["last"]["price"]), (60.0, 600.0, 610.0))

    def test_failures_stops_and_missing_results_stay_on_the_record(self):
        one = self.step({})
        c = self.step(one, datetime.date(2026, 12, 1), status=[dict(self.TRIAL, status="TERMINATED")], trials=[])["cases"][0]
        self.assertEqual(c["status"], "stopped")
        c = self.step(one, datetime.date(2027, 3, 1), trials=[])["cases"][0]
        self.assertEqual(c["status"], "no result found")

    def test_a_later_register_date_is_kept_as_a_delay(self):
        c = self.step(self.step({}), datetime.date(2026, 12, 1), status=[dict(self.TRIAL, done="2027-03-01")], trials=[])["cases"][0]
        self.assertEqual((c["status"], c["delayed"], c["first_window"]["to"]), ("waiting", True, "2027-01-17"))

    def test_a_delisted_company_stays_and_one_missing_day_changes_nothing(self):
        other = [dict(self.ROW, symbol="ZZZ", name="Other Inc.")]
        out = self.step(self.step({}), datetime.date(2026, 11, 3), rows=other, bars=[], trials=[])
        self.assertEqual(out["cases"][0]["status"], "waiting")
        for i in range(4, 20):
            out = self.step(out, datetime.date(2026, 11, i), rows=other, bars=[], trials=[])
        self.assertEqual((len(out["cases"]), out["cases"][0]["status"]), (1, "no longer listed"))

    def test_one_open_case_per_company(self):
        two = [self.TRIAL, dict(self.TRIAL, nct="NCT2", done="2026-10-01")]
        out = self.step({}, trials=two)
        self.assertEqual((len(out["cases"]), len(out["cases"][0]["trials"])), (1, 2))
        self.assertEqual(len(self.step(out, trials=two)["cases"]), 1)

    def test_an_unreadable_record_is_never_replaced(self):
        import bighit as B
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "bighit.json")
            with open(f, "w") as h:
                h.write("{broken")
            with self.assertRaises(Exception):
                B.load(f)
            self.assertEqual(B.load(os.path.join(d, "none.json")), {})
        finally:
            shutil.rmtree(d)

    def test_a_source_that_is_down_stops_the_run(self):
        one = self.step({})
        with self.assertRaises(RuntimeError):
            self.step(one, rows=[])

    def test_no_average_under_twenty_cases_and_no_tickets(self):
        import bighit as B
        case = {"status": "reported", "counted": True, "result": {"wording": "positive"}, "reaction": {"move": 0.1, "at_open": 0.1, "after_open": 0.0}}
        s19, s20 = B.summary([case] * 19), B.summary([case] * 20)
        self.assertIsNone(s19["median_move"])
        self.assertIn("too few cases to rely on", s19["note"])
        self.assertAlmostEqual(s20["median_move"], 0.1)
        self.assertTrue(self.step({})["paper_only"])
        for f in ("actions.py", "decide.py", "plans.py"):
            with open(os.path.join(os.path.dirname(B.__file__), f), encoding="utf-8") as h:
                self.assertNotIn("bighit", h.read())

    def test_old_cash_figures_are_not_used(self):
        import bighit as B

        def fin(q):
            h = dict(("value%d" % (i + 2), x) for i, x in enumerate(q))

            def row(n, v):
                return dict([("value1", n)] + [("value%d" % (i + 2), v) for i in range(len(q))])
            return {"balanceSheetTable": {"headers": h, "rows": [row("Cash and Cash Equivalents", "$60,000"), row("Short-Term Investments", "--")]},
                    "cashFlowTable": {"headers": h, "rows": [row("Net Cash Flow-Operating", "-$30,000")]}}
        day = datetime.date(2026, 11, 2)
        self.assertEqual(B.runway(fin(["9/30/2026", "6/30/2026"]), day)["months"], 6)
        self.assertIsNone(B.runway(fin(["12/31/2017", "9/30/2017"]), day)["months"])
        rich = fin(["9/30/2026", "6/30/2026"])
        rich["balanceSheetTable"]["rows"][0]["value2"] = "$6,000,000"
        self.assertIn("More than 5 years", B.runway(rich, day)["text"])
        self.assertIsNone(B.runway(None, day)["months"])


class SwapSafety2(unittest.TestCase):
    def test_a_loss_sale_wins_over_a_swap_of_the_same_holding(self):
        c = ctx()
        c["cards"] = c["cards"] + [{"kind": "sell", "status": "open", "ticker": "OLD", "id": "S1", "key": "SELL:OLD"}]
        acts, _ = A.today(c)
        sold = [a["sell"]["ticker"] for a in acts if a["type"] == "SWAP"] + [a["ticker"] for a in acts if a["type"] == "SELL"]
        self.assertEqual(sold.count("OLD"), 1)
        self.assertIn("SELL", [a["type"] for a in acts if a.get("ticker") == "OLD"])

    def test_largest_after_counts_the_part_kept(self):
        hold = {"BIG": {"value": 600.0}, "SMALL": {"value": 100.0}}
        self.assertEqual(A.largest_after(hold, 1000.0, add_t="NEW", add_usd=100.0, cut=("BIG", 100.0))["t"], "BIG")
        self.assertAlmostEqual(A.largest_after(hold, 1000.0, add_t="NEW", add_usd=100.0, cut=("BIG", 100.0))["share"], 0.5)

    def test_a_partial_sale_shows_enough_shares_and_no_negative_cash(self):
        c = ctx()
        c["hold"]["OLD"].update(qty=30, value=600.0, cost=360.0)
        a = A.today(c)[0][0]
        self.assertEqual(a["sell"]["shares"], round(a["sell"]["shares"], 4))
        self.assertGreaterEqual(a["net_cash"], 0.0)


class PriceFallback(unittest.TestCase):
    def test_the_card_date_is_read_with_a_time_after_it(self):
        import prices
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "research", "cards"))
            json.dump({"quote": {"price": 91.88, "as_of": "Nov 7, 2026, 4:00 PM"}}, open(os.path.join(d, "research", "cards", "NEW.json"), "w"))
            old, prices.ROOT = prices.ROOT, d
            self.assertEqual(prices.card_price("NEW"), (91.88, "2026-11-07"))
        finally:
            prices.ROOT = old
            shutil.rmtree(d)

    def test_a_second_source_price_keeps_its_own_day(self):
        import prices
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-23T23:00:00Z"}]}
        prices.refresh(s, fetch=lambda t: {}, fallback=lambda t: (90.0, "2026-11-27"))
        self.assertTrue(s["positions"][0]["price_as_of"].startswith("2026-11-27"))

    # 29 Nov 2026: the delayed-quote source did not have one share, so its value stayed at an old price while shown as live
    def test_a_newer_second_source_price_is_used(self):
        import prices
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-23T23:00:00Z"}]}
        ch = prices.refresh(s, fetch=lambda t: {}, fallback=lambda t: (90.0, "2026-11-27"))
        self.assertEqual(ch, ["NEW"])
        self.assertEqual(s["positions"][0]["market_value"], 900.0)
        self.assertIn("Nasdaq", s["positions"][0]["price_source"])

    def test_an_older_second_source_price_is_ignored(self):
        import prices
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-28T21:00:00Z"}]}
        self.assertEqual(prices.refresh(s, fetch=lambda t: {}, fallback=lambda t: (90.0, "2026-11-27")), [])


class PublicRepo(unittest.TestCase):
    def test_no_record_folder_is_tracked(self):
        try:
            out = subprocess.check_output(["git", "ls-files"], cwd=os.path.join(HERE, ".."), text=True)
        except Exception:
            self.skipTest("git not available")
        bad = [f for f in out.splitlines() if re.match(r"(state|treasury|answers|research|inbox|outbox|digests|brief)/", f)]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
