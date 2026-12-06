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

    def test_ideas_that_truly_lose_are_not_shown_as_waiting_for_cash(self):
        r = A.why_nothing([{"t": "DDD", "edge": -0.01, "held_back": ["price check failed"], "fc": {}, "index_edge": 0.08}], {"stale": [], "free_cash": 500.0})
        self.assertTrue(r.startswith("No idea's estimated gain after fees is above the S&P 500's"), r)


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
    # 29 Nov 2026: two actions each sold the whole of one holding, and each sold $468 to buy about $71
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
    # 30 Nov 2026: the answer bought TXN by selling ANT, and "other swaps" offered TXN again by selling TRGP and PFE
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
        acts = [{"type": "SWAP", "ticker": "TXN", "sell": {"ticker": "ANT"}, "buy": {"ticker": "TXN"}}]
        self.assertEqual(self.options([("TRGP", "TXN", .3), ("PFE", "TXN", .2)], acts), [])
        self.assertEqual(self.options([("PFE", "TXN", .2)], [{"type": "BUY", "ticker": "TXN"}]), [])

    def test_a_holding_sold_in_the_answer_is_not_sold_again(self):
        acts = [{"type": "SWAP", "ticker": "TXN", "sell": {"ticker": "ANT"}, "buy": {"ticker": "TXN"}}, {"type": "SELL", "ticker": "PFE"}]
        self.assertEqual(self.options([("ANT", "URI", .3), ("PFE", "URI", .2), ("TRGP", "URI", .1)], acts), [("TRGP", "URI")])

    def test_each_option_is_a_different_swap_best_first(self):
        self.assertEqual(self.options([("TRGP", "TXN", .3), ("PFE", "TXN", .2), ("TRGP", "URI", .25), ("PFE", "URI", .1)]),
                         [("TRGP", "TXN"), ("PFE", "URI")])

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


class LivePrices(unittest.TestCase):
    # 1 Dec 2026: the first price source was blocked, the spare one worked once a day, and a 13:59 price was stamped 21:00, so it
    # looked newer than every later price that day. The stamp is now always the time of the trade itself.
    NOW = datetime.datetime(2026, 12, 1, 19, 10, tzinfo=datetime.timezone.utc)

    def q(self, px, at="2026-12-01T19:09:00Z", ccy="USD", **kw):
        return dict({"px": px, "at": at, "ccy": ccy}, **kw)

    def go(self, cnbc=None, nasdaq=None, now=None, **pos):
        import prices
        s = {"cash": 100.0, "nav": 900.0, "positions": [dict({"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-12-01T15:00:00Z"}, **pos)]}
        ch = prices.refresh(s, now=now or self.NOW, get=lambda ts: ({"NEW": cnbc} if cnbc else {}, {"NEW": nasdaq} if nasdaq else {}))
        return ch, s["positions"][0], s

    def test_two_sources_that_agree_update_price_value_and_total(self):
        ch, p, s = self.go(self.q(90.0), self.q(90.1))
        self.assertEqual((ch, p["last_price"], p["market_value"], s["nav"], p["price_as_of"]), (["NEW"], 90.0, 900.0, 1000.0, "2026-12-01T19:09:00Z"))
        self.assertTrue("CNBC" in p["price_source"] and "Nasdaq" in p["price_source"])

    def test_a_stamp_in_the_future_never_blocks_a_newer_price(self):
        ch, p, s = self.go(self.q(90.0), price_as_of="2026-12-01T21:00:00Z")
        self.assertEqual((ch, p["last_price"], p["price_as_of"]), (["NEW"], 90.0, "2026-12-01T19:09:00Z"))

    def test_prices_move_many_times_a_day(self):
        import prices
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 1.0, "last_price": 80.0, "market_value": 80.0}]}
        for n, px in enumerate((81.0, 82.0, 83.0)):
            at = "2026-12-01T%d:00:00Z" % (15 + n)
            prices.refresh(s, now=self.NOW, get=lambda ts: ({"NEW": self.q(px, at)}, {}))
            self.assertEqual((s["positions"][0]["last_price"], s["positions"][0]["price_as_of"]), (px, at))

    def test_bad_quotes_are_refused(self):
        for bad in (self.q(90.0, "2026-12-01T21:00:00Z"), self.q(90.0, "2026-12-01T14:45:00Z"), self.q(90.0, ccy="EUR"), self.q(0.0), self.q(float("nan")), self.q(90.0, "soon"),
                    self.q(90.0, None), {"px": "x"}, "text"):
            ch, p, s = self.go(bad)
            self.assertEqual((p["last_price"], p["price_as_of"]), (80.0, "2026-12-01T15:00:00Z"), bad)
            self.assertIn("No fresh price", p["price_note"])

    def test_sources_that_disagree_change_nothing_and_say_so(self):
        ch, p, s = self.go(self.q(90.0), self.q(95.0))
        self.assertEqual((ch, p["last_price"], s["nav"]), (["NEW"], 80.0, 900.0))
        self.assertTrue("$90.00" in p["price_note"] and "$95.00" in p["price_note"])
        ch, p, s = self.go(self.q(90.0), self.q(90.0), price_note="Sources disagree")
        self.assertNotIn("price_note", p)

    def test_a_huge_move_needs_both_sources(self):
        self.assertEqual(self.go(self.q(110.0))[1]["last_price"], 80.0)
        self.assertEqual(self.go(self.q(110.0), self.q(110.2))[1]["last_price"], 110.0)
        self.assertEqual(self.go(None, self.q(90.0))[1]["last_price"], 90.0)

    def test_nothing_new_saves_nothing_and_a_wrong_value_is_corrected(self):
        same = self.q(80.0, "2026-12-01T15:00:00Z")
        self.assertEqual(self.go(same, same)[0], [])
        ch, p, s = self.go(same, same, market_value=1000.0)
        self.assertEqual((ch, p["market_value"], s["nav"]), (["NEW"], 800.0, 900.0))
        self.assertEqual(self.go(None, None, price_note="No fresh price from CNBC or Nasdaq.")[0], [])

    def test_the_sources_are_read_with_their_own_trade_time(self):
        import prices
        c = prices.read_cnbc({"FormattedQuoteResult": {"FormattedQuote": [
            {"symbol": "NEW", "last": "1,102.63", "last_time": "2026-12-01T14:09:04.772-0500", "currencyCode": "USD"},
            {"symbol": "SUM", "last": "10.00", "last_time": "2026-07-01T14:09:04.000-0400", "currencyCode": "USD"}, {"symbol": "BAD"}, None]}})
        self.assertEqual((c["NEW"]["px"], c["NEW"]["at"], c["NEW"]["ccy"]), (1102.63, "2026-12-01T19:09:04Z", "USD"))
        self.assertEqual((c["SUM"]["at"], sorted(c)), ("2026-07-01T18:09:04Z", ["NEW", "SUM"]))

        def n(when, status="Open", **kw):
            return prices.read_nasdaq({"data": dict({"marketStatus": status, "primaryData": {"lastSalePrice": "$66.05", "lastTradeTimestamp": when}}, **kw)})
        self.assertEqual(n("Dec 1, 2026 2:09 PM ET"), {"px": 66.05, "at": "2026-12-01T19:09:00Z", "ccy": "USD", "kind": None})
        self.assertEqual(n("Jul 1, 2026 2:09 PM ET")["at"], "2026-07-01T18:09:00Z")         # summer time
        self.assertEqual([n("Mar 8, 2026 2:09 PM ET")["at"], n("Nov 1, 2026 2:09 PM ET")["at"]], ["2026-03-08T18:09:00Z", "2026-11-01T19:09:00Z"])
        self.assertIsNone(n("Dec 1, 2026"))                                                  # no time given, so none is made up
        after = n("Dec 1, 2026 6:00 PM ET", "After-Hours", secondaryData={"lastSalePrice": "$65.00", "lastTradeTimestamp": "Closed at Dec 1, 2026 4:00 PM ET"})
        self.assertEqual((after["px"], after["at"]), (65.0, "2026-12-01T21:00:00Z"))         # the regular close, not after-hours trading
        self.assertIsNone(n("Dec 1, 2026 6:00 PM ET", "After-Hours"))
        self.assertIsNone(prices.read_nasdaq({"data": None}))
        self.assertEqual(prices.read_cnbc("text"), {})

    def test_only_regular_hours_prices_are_used(self):
        late = datetime.datetime(2026, 12, 1, 23, 30, tzinfo=datetime.timezone.utc)
        for at in ("2026-12-01T14:29:00Z", "2026-12-01T21:10:00Z", "2026-12-01T23:00:00Z", "2026-11-28T17:00:00Z"):       # early, late, evening, a Saturday
            self.assertEqual(self.go(self.q(90.0, at), self.q(90.0, at), now=late, price_as_of="2026-11-25T15:00:00Z")[1]["last_price"], 80.0, at)
        for at in ("2026-12-01T14:30:00Z", "2026-12-01T21:00:00Z", "2026-12-01T21:01:30Z"):
            self.assertEqual(self.go(self.q(90.0, at), None, now=late, price_as_of="2026-11-25T15:00:00Z")[1]["last_price"], 90.0, at)
        summer = datetime.datetime(2026, 7, 1, 19, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(self.go(self.q(90.0, "2026-07-01T13:30:00Z"), None, now=summer, price_as_of=None)[1]["last_price"], 90.0)

    def test_the_comparison_survives_a_newer_saved_time(self):
        # Nasdaq gives whole minutes, so it can look older than a saved CNBC second: it must still be compared
        cn, nq = self.q(101.0, "2026-12-01T18:01:10Z"), self.q(130.0, "2026-12-01T18:00:00Z")
        ch, p, s = self.go(cn, nq, last_price=100.0, market_value=1000.0, price_as_of="2026-12-01T18:00:30Z")
        self.assertEqual(p["last_price"], 100.0)
        self.assertIn("Sources disagree", p["price_note"])
        ch, p, s = self.go(None, self.q(80.5, "2026-12-01T18:00:00Z"), price_as_of="2026-12-01T18:00:30Z")
        self.assertEqual((ch, p["last_price"], p.get("price_note")), ([], 80.0, None))            # seconds older: nothing new, and no warning
        ch, p, s = self.go(self.q(90.0), self.q(70.0, "2026-12-01T15:30:00Z"))                    # hours apart cannot be compared
        self.assertEqual((p["last_price"], p["price_source"]), (90.0, "CNBC only"))

    def test_a_possible_split_is_held_but_a_real_crash_is_not(self):
        ch, p, s = self.go(self.q(40.0, prev=40.4), self.q(40.0))            # half the saved price, but flat against its own last close
        self.assertEqual((p["last_price"], p["market_value"]), (80.0, 800.0))
        self.assertIn("split", p["price_note"])
        ch, p, s = self.go(self.q(40.0, prev=79.0), self.q(40.0))            # the day's own move is just as large: it is real
        self.assertEqual((p["last_price"], p.get("price_note")), (40.0, None))
        ch, p, s = self.go(self.q(200.0, prev=80.0), self.q(200.0))
        self.assertEqual(p["last_price"], 200.0)
        ch, p, s = self.go(self.q(40.0), self.q(40.0))                       # no last close to compare with: used, and flagged
        self.assertEqual(p["last_price"], 40.0)
        self.assertIn("check", p["price_note"])

    def test_a_real_fall_is_never_hidden(self):
        # a week without prices: the share is 40% lower, and only a little of that came today
        ch, p, s = self.go(self.q(48.0, prev=50.5), self.q(48.0), price_as_of="2026-11-24T18:00:00Z")
        self.assertEqual((p["last_price"], p["market_value"]), (48.0, 480.0))
        self.assertIn("check", p["price_note"])

    def step(self, s, hours, cnbc, nasdaq):
        import prices
        now = self.NOW + datetime.timedelta(hours=hours)
        at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        return prices.refresh(s, now=now, get=lambda ts: ({"NEW": dict(cnbc, at=at)} if cnbc else {}, {"NEW": dict(nasdaq, at=at)} if nasdaq else {}))

    def book(self):
        return {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-12-01T18:00:00Z"}]}

    def test_every_hold_ends_by_itself_and_the_warning_stays(self):
        s = self.book()
        half = self.q(40.0, prev=40.2)
        self.step(s, 0, half, half)
        self.assertEqual(s["positions"][0]["last_price"], 80.0)                  # looks like a 2-for-1 split
        self.step(s, 23, half, half)
        self.assertEqual(s["positions"][0]["last_price"], 80.0)
        self.step(s, 24.5, half, half)
        self.assertEqual(s["positions"][0]["last_price"], 40.0)                  # held for a day at most
        self.step(s, 25, half, half)
        self.assertIn("share count", s["positions"][0]["price_note"])            # the warning does not vanish at the next update
        self.step(s, 24.5 + 24 * 6, self.q(41.0, prev=40.0), self.q(41.0))
        self.assertIsNone(s["positions"][0].get("price_note"))

    def test_one_source_is_believed_after_an_hour(self):
        s = self.book()
        for h, want in ((0, 80.0), (0.75, 80.0), (1.1, 50.0)):
            self.step(s, h, self.q(50.0, prev=51.0), None)
            self.assertEqual(s["positions"][0]["last_price"], want, h)
        self.assertIn("one source", s["positions"][0]["price_note"])

    def test_a_changing_reason_never_restarts_the_clock(self):
        for first in (0, 1):
            s, n, used = self.book(), self.q(40.0), None
            for k in range(20):                      # every 15 minutes: both sources ("split"), then Nasdaq alone ("one"), in turn
                self.step(s, k * 0.25, self.q(40.0, prev=40.2) if k % 2 == first else None, n)
                if used is None and s["positions"][0]["last_price"] == 40.0:
                    used = k * 0.25
            self.assertIsNotNone(used)
            self.assertLessEqual(used, 1.5)
            self.assertIn("check", s["positions"][0]["price_note"])

    def test_a_hold_starts_again_after_a_normal_price(self):
        s = self.book()
        self.step(s, 0, self.q(50.0), None)
        self.step(s, 0.5, self.q(80.0), self.q(80.0))
        self.assertNotIn("price_held", s["positions"][0])
        self.step(s, 1.2, self.q(50.0), None)
        self.assertEqual(s["positions"][0]["last_price"], 80.0)

    def test_a_held_price_raises_the_stale_alert(self):
        import health as H
        s = self.book()
        self.step(s, 0, self.q(90.0), self.q(95.0))
        self.assertEqual(s["prices_as_of"], "2026-12-01T18:00:00Z")              # the held share's own time, not the time of the run
        item = [d for d in H.DATA if d["id"] == "prices"][0]
        self.assertTrue(H.judge_data(item, s["prices_as_of"], datetime.datetime(2026, 12, 1, 20, 0, tzinfo=datetime.timezone.utc))["stale"])

    def test_after_hours_on_a_half_day_is_refused(self):
        now = datetime.datetime(2026, 12, 24, 20, 0, tzinfo=datetime.timezone.utc)
        for at, want in (("2026-12-24T18:00:00Z", 90.0), ("2026-12-24T19:00:00Z", 80.0)):
            self.assertEqual(self.go(self.q(90.0, at), self.q(90.0, at), now=now, price_as_of="2026-12-23T21:00:00Z")[1]["last_price"], want)

    def test_one_bad_share_count_does_not_stop_the_others(self):
        import prices
        for bad in ("abc", float("nan"), -1, 0, [], True):
            s = {"cash": 0.0, "positions": [{"ticker": "BAD", "qty": bad, "last_price": 5.0, "market_value": 5.0}, {"ticker": "NEW", "qty": "10", "last_price": 80.0, "market_value": 800.0}]}
            self.assertEqual(prices.refresh(s, now=self.NOW, get=lambda ts: ({"NEW": self.q(90.0), "BAD": self.q(9.0)}, {})), ["NEW"])
            self.assertEqual((s["positions"][0]["market_value"], s["positions"][1]["market_value"], s["nav"]), (5.0, 900.0, 905.0))

    def test_a_slow_source_never_holds_up_the_job(self):
        import prices
        old, calls = prices.fetch, []

        def down(url):
            calls.append(url)
            raise OSError("timed out")
        try:
            prices.fetch = down
            self.assertEqual(prices.sources(["T%d" % n for n in range(30)]), ({}, {}))
            self.assertLessEqual(len(calls), 4)                              # CNBC once, then Nasdaq stops after three failures
            calls.clear()
            prices.fetch = lambda url: calls.append(url) or {"FormattedQuoteResult": {"FormattedQuote": [
                {"symbol": t, "last": "5", "last_time": "2026-12-01T14:09:04.772-0500", "currencyCode": "USD"} for t in ("AAA", "BBB")]}}
            got = prices.quotes(["AAA", "BBB"], now=self.NOW)
            self.assertEqual((sorted(got), len(calls)), (["AAA", "BBB"], 1))  # the change check reads all shares in one request
        finally:
            prices.fetch = old
        with open(os.path.join(HERE, "..", "ops", "engine", "changes.py"), encoding="utf-8") as f:
            self.assertIn("P.quotes(", f.read())
        with open(os.path.join(HERE, "..", "ops", "engine", "prices.py"), encoding="utf-8") as f:
            self.assertNotIn("exthrs", f.read())

    def test_the_nightly_close_clears_an_old_warning(self):
        import keeper
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-20T21:00:00Z", "price_note": "old", "price_source": "CNBC only"}]}
        keeper.remark(s, {"NEW": ("2026-11-23", 90.0)}, "2026-11-23T22:00:00Z")
        self.assertEqual((s["positions"][0].get("price_note"), s["positions"][0]["price_source"]), (None, "Daily close"))

    def test_one_quote_for_the_other_jobs_uses_the_same_checks(self):
        import prices
        old = prices.sources
        try:
            prices.sources = lambda ts: ({}, {"NEW": self.q(66.0)})
            self.assertEqual(prices.quote("NEW", now=self.NOW), (66.0, "2026-12-01T19:09:00Z"))
            prices.sources = lambda ts: ({"NEW": self.q(66.0)}, {"NEW": self.q(70.0)})
            self.assertEqual(prices.quote("NEW", now=self.NOW), (None, None))
            prices.sources = lambda ts: ({}, {})
            self.assertEqual(prices.quote("NEW", now=self.NOW), (None, None))
        finally:
            prices.sources = old


class BeatTheSP500(unittest.TestCase):
    # Ben, 1 Dec 2026: yes to "a ticket needs a higher estimated gain than the S&P 500 over the same time"; others stay on paper
    def buys(self, acts):
        return [a for a in acts if a["type"] in ("BUY", "SWAP")]

    def test_only_an_idea_above_the_sp500_qualifies(self):
        for edge, index, ok in ((0.05, 0.04, True), (0.04, 0.04, False), (0.03, 0.04, False), (-0.01, -0.02, False), (None, 0.0, False), (0.05, None, False)):
            self.assertEqual(A.qualifies({"held_back": [], "edge": edge, "index_edge": index}), ok, (edge, index))

    def test_the_rule_holds_after_fees_too(self):
        for e, i, ok in ((5.01, 5.0, True), (5.0, 5.0, False), (4.0, 5.0, False), (-1.0, -2.0, False), (None, 1.0, False), (1.0, None, False)):
            self.assertEqual(A.wins({"expected_usd": e, "index_usd": i}), ok, (e, i))

    def every_way(self, c):
        acts, cands = A.today(c)
        return {"today": acts, "options": A.swap_options(cands, acts, c), "money": A.plan_amount(400.0, c), "buy": A.buy_one("NEW", None, c),
                "buy amount": A.buy_one("NEW", 150.0, c), "sell": A.should_sell("OLD", c)}

    def test_no_way_of_asking_gives_a_ticket_below_the_sp500(self):
        good = self.every_way(ctx())
        for way in ("today", "money", "buy", "buy amount"):
            self.assertTrue(self.buys(good[way]), way)                        # the same idea is a ticket while it is above the S&P 500
        for way, acts in self.every_way(ctx(index_mu=9.0)).items():
            self.assertEqual(self.buys(acts), [], way)
        old = A.wins
        try:
            A.wins = lambda a: False                                          # above it before fees, but not after them at the real size
            for way, acts in self.every_way(ctx()).items():
                self.assertEqual(self.buys(acts), [], way)
        finally:
            A.wins = old

    def test_the_idea_stays_visible_on_paper_with_its_reason(self):
        c = ctx(index_mu=9.0)
        v = A.verdicts_from(c)["SCORE:NEW"]
        self.assertFalse(v["buy"])
        self.assertTrue(v["label"].startswith("PAPER ONLY") and "S&P 500" in v["label"], v["label"])
        self.assertIn("S&P 500", A.final_answer(A.today(c)[0])["reason"])

    def test_a_rejected_ticket_uses_no_cash(self):
        c = ctx(hold={}, keeps={})
        c["cards"] = [dict(c["cards"][0], funding={}), dict(c["cards"][0], ticker="NEW2", id="I2", key="SCORE:NEW2", funding={})]
        c["fct"]["NEW2"] = c["fct"]["NEW"]
        c["free_cash"] = c["cash"] = 160.0                                     # enough for one of the two
        old, seen = A.wins, []
        try:
            A.wins = lambda a: seen.append(a["ticker"]) or len(seen) > 1
            self.assertEqual(len(self.buys(A.today(c)[0])), 1)
        finally:
            A.wins = old

    def test_a_failed_run_never_brings_back_tickets_made_under_old_rules(self):
        old_ticket = {"headline": "DO THIS 1 THING", "lines": ["1. BUY 2 OLDIDEA."], "text": "x", "action_keys": ["K"], "action_tickers": ["OLDIDEA"]}
        wrong_run = {"headline": "DO THIS 1 THING", "lines": ["1. BUY 2 WRONG."], "text": "y", "action_keys": ["W"], "action_tickers": ["WRONG"]}
        for good, shown in (({"final": old_ticket}, False), ({"final": old_ticket, "rules": "an older set"}, False), (None, False), ("damaged", False),
                            ({"final": old_ticket, "rules": C.RULES}, True)):
            d = tempfile.mkdtemp()
            try:
                os.makedirs(os.path.join(d, "state"))
                C.ROOT = d
                with open(os.path.join(d, "state", "actions.json"), "w") as f:
                    json.dump({"actions": [], "final": wrong_run}, f)
                if good is not None:
                    with open(os.path.join(d, "state", "actions_last_good.json"), "w") as f:
                        json.dump(good, f)
                brief = sys.modules.get("render_brief")
                sys.modules["render_brief"] = type(sys)("render_brief")        # the real one writes a brief next to the public code
                sys.modules["render_brief"].main = lambda: None
                try:
                    C.fail(["a problem"])
                finally:
                    sys.modules.pop("render_brief")
                    if brief:
                        sys.modules["render_brief"] = brief
                with open(os.path.join(d, "state", "actions.json")) as f:
                    fin = json.load(f)["final"]
                self.assertNotIn("WRONG", json.dumps(fin))                    # the answer that failed its checks is never shown either
                self.assertEqual("OLDIDEA" in json.dumps(fin), shown, good)
                self.assertTrue(fin["stale"])
                if not shown:
                    self.assertEqual((fin["headline"], fin["lines"], fin["action_keys"], fin["action_tickers"]), ("DO NOTHING TODAY", [], [], []))
                    self.assertIn("failed its checks", fin["reason"])
            finally:
                C.ROOT = "."
                shutil.rmtree(d)
        with open(os.path.join(HERE, "..", "ops", "engine", "consistency.py"), encoding="utf-8") as f:
            self.assertIn('"rules": RULES', f.read())

    def test_a_real_ticket_never_says_it_trails_the_sp500(self):
        c = ctx()
        c["fct"]["NEW"]["h"]["1m"]["f"]["beat"]["p"] = 0.4                     # the Forecaster doubts it, but its estimate is above the S&P 500
        a = self.buys(A.today(c)[0])[0]
        self.assertTrue(A.wins(a))
        self.assertNotIn("trails", a["line"] + " ".join(a["flags"]))

    def test_the_check_catches_a_ticket_below_the_sp500(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "state"))
            with open(os.path.join(d, "state", "decisions.json"), "w") as f:
                json.dump({"cards": [], "keeps": {}, "quotes": {"NEW": {"ccy": "USD", "kind": "stock"}}}, f)
            for e, i, bad in ((5.0, 4.0, False), (4.0, 4.0, True), (None, 4.0, True)):
                for where in ("actions", "swap_options", "monthly_answer"):
                    with open(os.path.join(d, "state", "actions.json"), "w") as f:
                        json.dump({where: [{"type": "BUY", "ticker": "NEW", "expected_usd": e, "index_usd": i}]}, f)
                    self.assertEqual("above the S&P 500" in " ".join(C.check_conviction(d)), bad, (where, e, i))
                with open(os.path.join(d, "state", "actions.json"), "w") as f:
                    json.dump({"sell_answers": {"OLD": [{"type": "SWAP", "ticker": "NEW", "sell": {"ticker": "OLD"}, "buy": {"ticker": "NEW"}, "expected_usd": e, "index_usd": i}]}}, f)
                self.assertEqual("above the S&P 500" in " ".join(C.check_conviction(d)), bad, ("sell answers", e, i))
        finally:
            C.ROOT = "."
            shutil.rmtree(d)


class StocksOnlyInDollars(unittest.TestCase):
    # Ben, 1 Dec 2026: "no bonds, no ETFs. It's out of the thinking" and "I do not hold euros ... only USD"
    def q(self, px=100.0, ccy="USD", **kw):
        return {"NEW": dict({"px": px, "at": "2026-12-01T19:00:00Z", "ccy": ccy, "kind": "stock"}, **kw)}

    def buys(self, acts):
        return [A.act_ticker(a) for a in acts if a["type"] in ("BUY", "SWAP")]

    def test_spare_cash_stays_cash(self):
        c = ctx(free_cash=5000.0, cash=5000.0, cards=[], alloc={"plan": {"steps": [{"type": "BUY", "ticker": "IEF", "usd": 400.0, "part": "bonds", "line": "x"},
                                                                                    {"type": "SELL", "ticker": "OLD", "usd": 100.0, "part": "stocks"}]}}, fund_px={"IEF": 90.0, "SPY": 50.0})
        acts, _ = A.today(c)
        self.assertEqual([a for a in acts if a["type"] in ("BUY", "SELL", "SWAP")], [])
        self.assertNotRegex(json.dumps(acts), r"core first|goes to the S&P|IEF")

    def test_money_no_idea_uses_is_held_as_cash(self):
        for cards in ([], ctx()["cards"]):
            acts = A.plan_amount(5000.0, ctx(cards=cards))
            self.assertNotIn("SPY", self.buys(acts))
            self.assertTrue(any(a["type"] == "HOLD" and "cash" in a["line"] for a in acts))

    def test_a_fund_is_never_an_idea(self):
        for t in ("SPY", "IEF", "VEA", "QQQ", "GLD", "SXR8"):
            c = ctx()
            c["cards"][0]["ticker"] = t
            c["fct"][t] = c["fct"]["NEW"]
            c["quotes"] = {t: self.q()["NEW"]}
            self.assertEqual(self.buys(A.today(c)[0]), [], t)
        c = ctx(quotes=self.q(), asset_class={"NEW": "Bond fund"})
        self.assertEqual(self.buys(A.today(c)[0]), [])

    def test_only_a_confirmed_dollar_price_becomes_a_ticket(self):
        self.assertEqual(self.buys(A.today(ctx(quotes=self.q()))[0]), ["NEW"])
        for quotes in ({}, self.q(ccy="EUR"), self.q(ccy=None), {"NEW": "damaged"}, self.q(ccy="usd ")):
            acts, cands = A.today(ctx(quotes=quotes))
            self.assertEqual(self.buys(acts), [], quotes)
            self.assertIn("US dollars", " ".join(cands[0]["held_back"]))

    def test_only_a_confirmed_company_share_becomes_a_ticket(self):
        # a list of funds can never be complete, so the share itself must be confirmed by a price source
        for kind in ("fund", None, "", "other", ["stock"]):
            acts, cands = A.today(ctx(quotes=self.q(kind=kind)))
            self.assertEqual(self.buys(acts), [], kind)
            self.assertIn("company share", " ".join(cands[0]["held_back"]))
        acts, _ = A.today(ctx(quotes=self.q(kind="adr")))
        self.assertEqual(self.buys(acts), ["NEW"])
        for text in (acts[0]["line"], A.final_answer(acts)["lines"][0]):
            self.assertTrue("foreign company" in text and "EUR" in text, text)
        self.assertNotIn("foreign company", A.today(ctx(quotes=self.q()))[0][0]["line"])

    def test_the_kind_is_read_from_the_source(self):
        import prices
        for sub, kind in (("Common Stock", "stock"), ("Common Stock: Real Estate Investment Trust (R", "stock"), ("Class", "stock"), ("Depositary Receipt", "adr"),
                          ("Exchange Traded Fund", "fund"), ("Closed-End Fund", "fund"), ("Exchange Traded Note", "fund"), ("Warrant", None), ("Preferred Stock", None), ("", None), (None, None)):
            got = prices.read_cnbc({"FormattedQuoteResult": {"FormattedQuote": [{"symbol": "X", "type": "STOCK", "subType": sub, "last": "5", "currencyCode": "USD",
                                                                                  "last_time": "2026-12-01T14:09:04.772-0500"}]}})["X"]
            self.assertEqual(got["kind"], kind, sub)

        def nq(t):
            return prices.read_nasdaq({"data": {"marketStatus": "Open", "stockType": t, "primaryData": {"lastSalePrice": "$5.00", "lastTradeTimestamp": "Dec 1, 2026 2:09 PM ET"}}})["kind"]
        self.assertEqual([nq("Common Stock"), nq("American Depositary Shares"), nq("ETF"), nq(None)], ["stock", "adr", "fund", None])

    def test_each_ticket_shows_the_price_that_was_checked_and_when(self):
        acts, _ = A.today(ctx(quotes=self.q(99.5)))
        for text in (acts[0]["line"], A.final_answer(acts)["lines"][0]):
            self.assertIn("$99.50 (1 Dec, 19:00 UTC)", text)
        self.assertIn("could not be checked", A.today(ctx(quotes=self.q(None)))[0][0]["line"])

    def test_no_text_still_sends_money_to_a_fund(self):
        for f in ("actions.py", "answer.py"):
            with open(os.path.join(HERE, "..", "ops", "engine", f), encoding="utf-8") as h:
                self.assertNotRegex(h.read(), r"(?i)core first|core fund|goes to the S&P 500 fund")

    def test_a_timed_plan_for_a_fund_is_not_due(self):
        import decide as D
        plans = D.timed_plans([{"kind": "plan", "id": "p%s" % t, "ticker": t, "usd": 50, "every": "month", "times": 3, "start": "2026-11-01", "at": "2026-11-01T00:00:00Z"} for t in ("SPY", "NEW")],
                              {"entries": []}, "2026-12-01T20:00:00Z", None)
        self.assertEqual([p.get("ticker") for p in plans], ["NEW"])

    def test_a_price_that_left_the_ticket_behind_is_no_ticket(self):
        for px, ok in ((100.9, True), (101.1, False), (93.0, True), (92.0, False), (91.0, False)):      # limit $100, maximum-loss level $92
            self.assertEqual(self.buys(A.today(ctx(quotes=self.q(px)))[0]), ["NEW"] if ok else [], px)
        acts, cands = A.today(ctx(quotes=self.q(None)))                      # the currency is known, but there is no new price
        self.assertEqual((self.buys(acts), "not checked" in " ".join(cands[0]["flags"])), (["NEW"], True))

    def test_every_ticket_says_to_check_for_dollars(self):
        acts, _ = A.today(ctx(quotes=self.q()))
        for text in (acts[0]["line"], A.final_answer(acts)["lines"][0]):
            self.assertIn("only if Revolut shows USD", text)

    def test_the_old_split_cannot_limit_or_change_a_ticket(self):
        base = A.today(ctx(quotes=self.q()))[0][0]
        for sp in ({"over": True, "side_share": 1.0, "side_cap": 0.45, "side_room_usd": 0.0}, {"over": False, "side_room_usd": 30.0}):
            self.assertEqual(A.today(ctx(quotes=self.q(), split=sp))[0][0]["line"], base["line"])
        with open(os.path.join(HERE, "..", "ops", "engine", "actions.py"), encoding="utf-8") as f:
            self.assertNotIn("state/allocation.json", f.read())

    def test_the_desk_raises_no_fund_card_and_judges_with_the_same_quotes(self):
        import decide as D
        self.assertEqual(D.stocks_only([{"key": "CORE"}, {"key": "REBAL", "kind": "rebalance"}, {"key": "SCORE:NEW", "ticker": "NEW"}, {"key": "BUY:SPY", "ticker": "SPY"},
                                        {"key": "X", "ticker": "NEW", "legs": [{"ticker": "IEF"}]}, {"key": "SELL:SPY", "kind": "sell", "ticker": "SPY"}]),
                         [{"key": "SCORE:NEW", "ticker": "NEW"}, {"key": "SELL:SPY", "kind": "sell", "ticker": "SPY"}])
        with open(os.path.join(HERE, "..", "ops", "engine", "decide.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertRegex(src, r"actions[.]verdicts[(]wanted.*quotes")
        self.assertNotIn("allocation.run", src)

    def test_the_currency_is_remembered_but_an_old_price_is_not(self):
        import decide as D
        old = {"NEW": {"px": 90.0, "at": "2026-11-30T19:00:00Z", "ccy": "USD", "kind": "adr"}, "EUR1": {"px": 1.0, "ccy": "EUR"}}
        got = D.card_quotes(["NEW", "TWO", "EUR1"], old, lambda ts, missing_only=False: ({"TWO": {"px": 5.0, "at": "2026-12-01T19:00:00Z", "ccy": "EUR"}}, {}),
                            datetime.datetime(2026, 12, 1, 19, 5, tzinfo=datetime.timezone.utc))
        self.assertEqual((got["NEW"]["ccy"], got["NEW"]["kind"], got["NEW"]["px"], got["TWO"]["ccy"], got["EUR1"]["ccy"]), ("USD", "adr", None, "EUR", "EUR"))

    def test_the_check_catches_a_fund_or_an_unconfirmed_currency(self):
        d = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(d, "state"))

            def bad(act, quotes):
                with open(os.path.join(d, "state", "decisions.json"), "w") as f:
                    json.dump({"cards": [], "keeps": {}, "quotes": quotes}, f)
                with open(os.path.join(d, "state", "actions.json"), "w") as f:
                    json.dump({"actions": [act]}, f)
                return " ".join(C.check_conviction(d))
            self.assertIn("a fund", bad({"type": "BUY", "ticker": "SPY"}, {"SPY": {"ccy": "USD"}}))
            self.assertIn("US dollars", bad({"type": "SWAP", "ticker": "NEW", "sell": {"ticker": "OLD"}, "buy": {"ticker": "NEW"}}, {"NEW": {"ccy": "EUR"}}))
            self.assertEqual(bad({"type": "BUY", "ticker": "NEW", "expected_usd": 2.0, "index_usd": 1.0}, {"NEW": {"ccy": "USD", "kind": "stock"}}), "")
            self.assertIn("company share", bad({"type": "BUY", "ticker": "SMH"}, {"SMH": {"ccy": "USD", "kind": "fund"}}))
            self.assertEqual(bad({"type": "SELL", "ticker": "SPY"}, {}), "")
        finally:
            C.ROOT = "."
            shutil.rmtree(d)

    def test_the_target_split_screen_is_gone(self):
        with open(os.path.join(HERE, "..", "mc", "modules.json"), encoding="utf-8") as f:
            self.assertNotIn("p23.js", f.read())


def job_file_faults(text):
    """Step lines that fall outside their job (a few spaces lost make the whole job file invalid). Standard library only."""
    bad, inside, block = [], False, None
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        pad = len(line) - len(line.lstrip())
        if line.rstrip() == "    steps:":
            inside, block = True, None
            continue
        if inside and re.fullmatch(r"  [A-Za-z][A-Za-z0-9_-]*:", line.rstrip()):          # the next job
            inside = False
        if not inside or (block is not None and pad > block):
            continue
        block = None
        step = line.lstrip()
        if pad < 6 or chr(9) in line[:pad] or (not step.startswith("#") and (pad not in (6, 8, 10, 12) or (pad == 6 and not step.startswith("- ")))):
            bad.append("line %d: %s" % (n, step[:50]))
        if re.search(r": *[|>][-+]?$", line.rstrip()):
            block = pad
    return bad


class JobFilesKeepTheirShape(unittest.TestCase):
    # 1 Dec 2026: a step lost four spaces in every line, so the whole engine file was invalid, and every other test still passed
    def test_every_step_line_stays_inside_its_job(self):
        folder = os.path.join(HERE, "..", ".github", "workflows")
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                self.assertEqual(job_file_faults(f.read()), [], name)

    def test_lost_spaces_are_found(self):
        with open(os.path.join(HERE, "..", ".github", "workflows", "engine.yml"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        i = next(k for k, x in enumerate(lines) if "- name: Apply the closing prices" in x)
        j = next(k for k, x in enumerate(lines) if k > i and "- name:" in x)
        broken = lines[:i + 1] + [x[4:] for x in lines[i + 1:j]] + lines[j:]
        self.assertTrue(job_file_faults(chr(10).join(broken)))


class TheEngineNeverOverwritesTheBooks(unittest.TestCase):
    # 1 Dec 2026: the engine saved its own minutes-old copy of the books, and its lines won over a deposit logged meanwhile
    def read(self, name):
        with open(os.path.join(HERE, "..", ".github", "workflows", name), encoding="utf-8") as f:
            return f.read()

    def test_no_job_replays_an_old_copy_of_the_books(self):
        folder = os.path.join(HERE, "..", ".github", "workflows")
        for name in sorted(os.listdir(folder)):
            for line in self.read(name).split("\n"):
                if "git add" in line and "treasury" in line:
                    self.assertEqual(line.split("git add", 1)[1].strip(), "-A treasury/snapshot.json", name)
                self.assertFalse("git add" in line and re.search(r"git add (-A )?([.]|-A)\s*$", line.strip()), name)

    def test_the_engine_marks_the_newest_books_in_its_own_step(self):
        y = self.read("engine.yml")
        step = y[y.index("- name: Apply the closing prices to the newest books"):]
        step = step[:step.index("- name:", 10)]
        a, b, c = step.index("git reset -q --hard origin/main"), step.index("keeper.py mark"), step.index("git push -q origin HEAD:main")
        self.assertTrue(a < b < c)
        self.assertNotIn("rebase", step)

    def mark(self, saved, close, now, **kw):
        import keeper
        s = {"cash": 5.0, "positions": [dict({"ticker": "NEW", "qty": 10.0, "cost_basis": 1.0, "last_price": 89.0, "market_value": 890.0, "price_as_of": saved}, **kw)]}
        return keeper.remark(s, {"NEW": close}, now), s["positions"][0], s

    def test_an_unfinished_day_is_never_used_as_a_close(self):
        for now in ("2026-12-01T19:30:00Z", "2026-12-01T21:10:00Z"):
            ch, p, s = self.mark("2026-12-01T19:00:00Z", ("2026-12-01", 95.0), now)
            self.assertEqual((ch, p["last_price"], p["price_as_of"]), ([], 89.0, "2026-12-01T19:00:00Z"), now)

    def test_a_finished_close_repairs_an_earlier_price_but_not_the_real_close(self):
        ch, p, s = self.mark("2026-12-01T20:30:00Z", ("2026-12-01", 95.0), "2026-12-01T21:40:00Z")
        self.assertEqual((ch, p["last_price"], s["nav"], s["cash"], p["qty"], p["cost_basis"]), (["NEW"], 95.0, 955.0, 5.0, 10.0, 1.0))
        self.assertEqual(self.mark("2026-12-01T21:00:03Z", ("2026-12-01", 95.0), "2026-12-01T21:40:00Z")[1]["last_price"], 89.0)
        self.assertEqual(self.mark("2026-07-01T20:00:02Z", ("2026-07-01", 95.0), "2026-07-01T21:40:00Z")[1]["last_price"], 89.0)   # summer close

    def test_a_false_future_stamp_does_not_block_the_close_and_the_close_gets_its_real_time(self):
        ch, p, s = self.mark("2026-12-02T21:00:00Z", ("2026-12-01", 95.0), "2026-12-02T06:40:00Z")
        self.assertEqual((p["last_price"], p["price_as_of"]), (95.0, "2026-12-01T21:00:00Z"))
        self.assertEqual(self.mark("2026-06-30T20:00:00Z", ("2026-07-01", 95.0), "2026-07-01T21:40:00Z")[1]["price_as_of"], "2026-07-01T20:00:00Z")

    def test_mark_changes_only_the_prices_of_the_books_it_is_given(self):
        import keeper
        d, old = tempfile.mkdtemp(), (keeper.ROOT, keeper.last_close, keeper.now_iso)
        try:
            os.makedirs(os.path.join(d, "treasury"))
            p = os.path.join(d, "treasury", "snapshot.json")
            with open(p, "w") as f:
                json.dump({"cash": 777.0, "prices_requests": ["prices-1"], "positions": [{"ticker": "NEW", "qty": 2.0, "last_price": 80.0, "market_value": 160.0, "price_as_of": "2026-11-30T15:00:00Z"}]}, f)
            keeper.ROOT, keeper.last_close, keeper.now_iso = d, (lambda t: ("2026-12-01", 90.0)), (lambda: "2026-12-01T21:40:00Z")
            keeper.mark()
            with open(p) as f:
                s = json.load(f)
            self.assertEqual((s["cash"], s["prices_requests"], s["positions"][0]["market_value"], s["nav"]), (777.0, ["prices-1"], 180.0, 957.0))
            self.assertEqual(os.listdir(d), ["treasury"])
        finally:
            keeper.ROOT, keeper.last_close, keeper.now_iso = old
            shutil.rmtree(d)


class DayChangeFromTheRealClose(unittest.TestCase):
    # 1 Dec 2026: the day change started from yesterday's last saved value, and that had used frozen prices
    NOW = datetime.datetime(2026, 12, 1, 19, 10, tzinfo=datetime.timezone.utc)

    def go(self, c, n=None, **pos):
        import prices
        s = {"cash": 0.0, "positions": [dict({"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-30T15:00:00Z"}, **pos)]}
        prices.refresh(s, now=self.NOW, get=lambda ts: ({"NEW": c} if c else {}, {"NEW": n} if n else {}))
        return s["positions"][0]

    def q(self, **kw):
        return dict({"px": 82.0, "at": "2026-12-01T19:09:00Z", "ccy": "USD"}, **kw)

    def test_the_last_close_is_saved_with_the_price_it_belongs_to(self):
        self.assertEqual(self.go(self.q(prev=81.0), self.q())["prev_close"], 81.0)

    def test_a_last_close_is_never_carried_into_another_day(self):
        self.assertNotIn("prev_close", self.go(None, self.q(), prev_close=79.0))                                          # yesterday's
        self.assertEqual(self.go(None, self.q(), prev_close=81.0, price_as_of="2026-12-01T15:00:00Z")["prev_close"], 81.0)  # the same day's
        self.assertNotIn("prev_close", self.go(self.q(prev=None), self.q(), prev_close=79.0))

    def test_a_held_price_keeps_its_own_last_close(self):
        p = self.go(self.q(px=90.0, prev=81.0), self.q(px=95.0), prev_close=79.0)
        self.assertEqual((p["last_price"], p["prev_close"]), (80.0, 79.0))

    def test_the_nightly_close_does_not_keep_an_older_last_close(self):
        import keeper
        s = {"cash": 0.0, "positions": [{"ticker": "NEW", "qty": 10.0, "last_price": 80.0, "market_value": 800.0, "price_as_of": "2026-11-20T21:00:00Z", "prev_close": 79.0}]}
        keeper.remark(s, {"NEW": ("2026-11-23", 90.0)}, "2026-11-23T22:00:00Z")
        self.assertNotIn("prev_close", s["positions"][0])
        s["positions"][0].update(price_as_of="2026-11-23T20:59:00Z", prev_close=88.0, last_price=89.9)      # the same day: the evening still shows its change
        keeper.remark(s, {"NEW": ("2026-11-23", 90.0)}, "2026-11-23T22:00:00Z")
        self.assertEqual((s["positions"][0]["last_price"], s["positions"][0].get("prev_close")), (90.0, 88.0))

    def test_the_portfolio_screen_uses_both(self):
        with open(os.path.join(HERE, "..", "mc", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertTrue("function dayChange(" in js and "prev_close" in js and "function liveRanges(" in js and "function newestPrice(" in js)


class UpdateOnPressAndWhenNeeded(unittest.TestCase):
    # Ben, 1 Dec 2026: the portfolio updates when he presses the button, and otherwise only when it is needed
    NOW = datetime.datetime(2026, 12, 1, 19, 10, tzinfo=datetime.timezone.utc)

    def snap(self, px=100.0, at="2026-12-01T18:55:00Z", **kw):
        return {"cash": 0.0, "nav": 2 * px, "prices_as_of": at, "positions": [
            dict({"ticker": t, "qty": 1.0, "last_price": px, "market_value": px, "price_as_of": at}, **kw) for t in ("AAA", "BBB")]}

    def need(self, new, old=None, now=None):
        import prices
        return prices.needed(old or self.snap(), new, now or self.NOW)

    def test_a_small_recent_move_is_not_saved(self):
        self.assertIsNone(self.need(self.snap(100.4, "2026-12-01T19:09:00Z")))

    def test_what_needs_an_update(self):
        one = self.snap(at="2026-12-01T19:09:00Z")
        one["positions"][0].update(last_price=101.0, market_value=101.0)
        self.assertIn("1%", self.need(one))
        self.assertIn("total", self.need(self.snap(100.6, "2026-12-01T19:09:00Z")))
        self.assertIn("warning", self.need(self.snap(price_note="x")))
        self.assertIn("warning", self.need(self.snap(), self.snap(price_note="x")))
        self.assertIn("warning", self.need(self.snap(price_held={"why": "one"})))
        self.assertIn("hour", self.need(self.snap(at="2026-12-01T19:09:00Z"), self.snap(at="2026-12-01T18:05:00Z")))
        for bad in ("2026-12-01T21:00:00Z", None, "soon"):
            self.assertIn("time", self.need(self.snap(at="2026-12-01T19:09:00Z"), self.snap(at=bad)))
        self.assertIn("value", self.need(self.snap(at="2026-12-01T19:09:00Z"), self.snap(market_value=90.0)))

    def test_new_figures_inside_the_same_warning_are_not_a_new_warning(self):
        def with_note(n, **kw):
            return self.snap(price_note="Sources disagree (CNBC $%s, Nasdaq $95.00), so the older price is kept." % n, **kw)
        self.assertIsNone(self.need(with_note("90.10"), with_note("1,090.00")))
        self.assertIsNone(self.need(self.snap(price_held={"why": "split", "since": "a"}), self.snap(price_held={"why": "one", "since": "a"})))
        self.assertIn("warning", self.need(self.snap(price_note="No fresh price from CNBC or Nasdaq."), with_note("90.10")))

    def test_an_old_price_with_nothing_newer_is_not_saved_again_and_again(self):
        old = self.snap(at="2026-12-01T16:00:00Z")
        self.assertIsNone(self.need(self.snap(at="2026-12-01T16:00:00Z"), old))

    def test_the_closing_price_is_saved_once(self):
        late = datetime.datetime(2026, 12, 1, 21, 12, tzinfo=datetime.timezone.utc)
        self.assertIn("closing", self.need(self.snap(100.1, "2026-12-01T21:00:02Z"), self.snap(at="2026-12-01T20:45:00Z"), late))
        self.assertIsNone(self.need(self.snap(100.1, "2026-12-01T21:00:05Z"), self.snap(at="2026-12-01T21:00:02Z"), late))

    def run_job(self, quotes, request=None, now=None, old=None):
        import prices
        d, keep = tempfile.mkdtemp(), (prices.ROOT, prices.sources, prices.clock)
        try:
            for x in ("treasury", "requests"):
                os.makedirs(os.path.join(d, x))
            p = os.path.join(d, "treasury", "snapshot.json")
            with open(p, "w") as f:
                json.dump(old or self.snap(), f)
            for r in request or []:
                with open(os.path.join(d, "requests", r), "w") as f:
                    f.write("{}")
            prices.ROOT, prices.sources, prices.clock = d, (lambda ts, missing_only=False: quotes), (lambda: now or self.NOW)
            changed = prices.run()
            with open(p) as f:
                return changed, json.load(f), os.listdir(os.path.join(d, "requests"))
        finally:
            prices.ROOT, prices.sources, prices.clock = keep
            shutil.rmtree(d)

    def q(self, px):
        x = dict((t, {"px": px, "at": "2026-12-01T19:09:00Z", "ccy": "USD"}) for t in ("AAA", "BBB"))
        return x, x

    def test_a_press_always_updates_and_says_which_press_it_answered(self):
        two = ["prices-20261201T190800Z-ab12c", "prices-20261201T190930Z"]
        ch, s, left = self.run_job(self.q(100.1), [x + ".json" for x in two], old=dict(self.snap(), prices_requests=["prices-%d" % n for n in range(30)]))
        self.assertEqual((s["positions"][0]["last_price"], s["prices_requests"][-2:], s["prices_checked"], left), (100.1, two, "2026-12-01T19:10:00Z", []))
        self.assertEqual(len(s["prices_requests"]), 20)
        self.assertEqual(self.run_job(self.q(100.1), ["prices-1.json"], old=dict(self.snap(), prices_requests="damaged"))[1]["prices_requests"], ["prices-1"])
        ch, s, left = self.run_job(self.q(100.1))                       # the same small move without a press
        self.assertEqual((ch, s["positions"][0]["last_price"], "prices_request" in s), ([], 100.0, False))
        self.assertNotIn("prices_requests", s)

    def test_a_press_is_answered_even_with_no_prices_or_a_closed_market(self):
        night = datetime.datetime(2026, 12, 1, 23, 50, tzinfo=datetime.timezone.utc)
        ch, s, left = self.run_job(({}, {}), ["prices-20261201T235000Z.json"], night)
        self.assertEqual((s["prices_requests"], left, s["positions"][0]["last_price"]), (["prices-20261201T235000Z"], [], 100.0))

    def test_an_odd_request_name_is_never_copied_into_the_books(self):
        ch, s, left = self.run_job(self.q(100.1), ["prices-<b>.json"] if os.name != "nt" else ["prices-bad name.json"])
        self.assertEqual((s["prices_requests"], left), ([], []))

    def test_the_button_waits_for_its_own_result_on_both_portfolio_screens(self):
        def read(*p):
            with open(os.path.join(HERE, "..", *p), encoding="utf-8") as f:
                return f.read()
        js = read("mc", "p18.js")
        for x in ("prices_requests", "indexOf(id)", "Math.random", "v-map", "p18-pf", "Update prices now"):
            self.assertIn(x, js)
        self.assertNotIn("Cboe", js)
        self.assertIn('id="p18-pf"', read("index.html"))
        y = read(".github", "workflows", "prices.yml")
        self.assertTrue("git add -A requests" in y and "engine.yml -f quick=1" in y)


class StalePricesAreReported(unittest.TestCase):
    # 1 Dec 2026: the books were written often, so they looked fresh while every price in them was hours old
    def test_the_age_of_the_prices_is_judged_not_the_age_of_the_file(self):
        import health as H
        item = [d for d in H.DATA if d["id"] == "prices"][0]
        self.assertEqual((item["path"], item["key"]), ("treasury/snapshot.json", "prices_as_of"))

        def at(h, m=0, day=1):
            return datetime.datetime(2026, 12, day, h, m, tzinfo=datetime.timezone.utc)
        self.assertTrue(H.judge_data(item, "2026-12-01T13:59:00Z", at(16))["stale"])
        self.assertFalse(H.judge_data(item, "2026-12-01T18:50:00Z", at(19))["stale"])
        self.assertFalse(H.judge_data(item, "2026-11-30T21:00:00Z", at(9))["stale"])          # before the US market opens
        self.assertTrue(H.judge_data(item, "2026-12-01T21:00:00Z", at(19))["stale"])          # a time in the future is wrong, not fresh
        self.assertTrue(H.judge_data(item, None, at(19))["stale"])
        # US market holidays and the afternoon of a half day are quiet
        self.assertFalse(H.judge_data(item, "2026-12-24T18:00:00Z", at(19, day=25))["stale"])
        self.assertFalse(H.judge_data(item, "2026-12-24T18:00:00Z", at(20, day=24))["stale"])
        self.assertTrue(H.judge_data(item, "2026-12-24T14:35:00Z", at(17, day=24))["stale"])
        self.assertEqual([sum(d.startswith(y) for d in H.CLOSED) for y in ("2027", "2028")], [10, 0])
        self.assertEqual(H.read_date({"as_of": "a", "prices_as_of": "b"}, item), "b")
        self.assertEqual(H.read_date({"as_of": "a"}, {"id": "x"}), "a")


class ClosingPricesCanBeRead(unittest.TestCase):
    # 1 Dec 2026, 21:17 UTC: CNBC gives the official close a time of 16:10 or 16:15, so 6 of 10 prices were refused after the
    # close, and each "cannot be ruled out" would have started a full Claude run overnight for nothing
    def cnbc(self, when, status):
        import prices
        return prices.read_cnbc({"FormattedQuoteResult": {"FormattedQuote": [
            {"symbol": "NEW", "last": "65.96", "last_time": when, "curmktstatus": status, "currencyCode": "USD", "subType": "Common Stock"}]}})["NEW"]

    def test_the_close_gets_its_real_time_and_is_usable(self):
        import prices
        night = datetime.datetime(2026, 12, 2, 4, 0, tzinfo=datetime.timezone.utc)
        for when in ("2026-12-01T16:10:00.000-0500", "2026-12-01T16:15:00.000-0500"):
            for status in ("POST_MKT", "PRE_MKT", "CLOSED"):
                q = self.cnbc(when, status)
                self.assertEqual((q["px"], q["at"]), (65.96, "2026-12-01T21:00:00Z"))
                self.assertTrue(prices.usable(q, night))
        self.assertEqual(self.cnbc("2026-07-01T16:10:00.000-0400", "POST_MKT")["at"], "2026-07-01T20:00:00Z")
        self.assertEqual(self.cnbc("2026-12-24T13:10:00.000-0500", "POST_MKT")["at"], "2026-12-24T18:00:00Z")

    def test_real_after_hours_and_open_market_times_are_left_alone(self):
        import prices
        for when, status in (("2026-12-01T16:10:00.000-0500", "REG_MKT"), ("2026-12-01T16:10:00.000-0500", None), ("2026-12-01T16:37:00.000-0500", "POST_MKT"),
                             ("2026-12-01T16:10:07.262-0500", "POST_MKT"), ("2026-12-02T08:10:00.000-0500", "PRE_MKT"), ("2026-12-24T16:10:00.000-0500", "POST_MKT")):
            self.assertFalse(prices.usable(self.cnbc(when, status), datetime.datetime(2026, 12, 26, 4, 0, tzinfo=datetime.timezone.utc)) if "12-24" in when
                             else prices.usable(self.cnbc(when, status), datetime.datetime(2026, 12, 2, 14, 0, tzinfo=datetime.timezone.utc)), (when, status))
        self.assertEqual(self.cnbc("2026-12-01T14:09:04.772-0500", "REG_MKT")["at"], "2026-12-01T19:09:04Z")

    def test_nasdaq_is_asked_when_cnbc_cannot_be_used(self):
        import prices
        now, old, asked = datetime.datetime(2026, 12, 1, 22, 0, tzinfo=datetime.timezone.utc), prices.fetch, []

        def fake(url):
            if "cnbc" in url:
                return {"FormattedQuoteResult": {"FormattedQuote": [
                    {"symbol": "GOOD", "last": "5", "last_time": "2026-12-01T16:00:00.000-0500", "curmktstatus": "POST_MKT", "currencyCode": "USD"},
                    {"symbol": "LATE", "last": "9", "last_time": "2026-12-01T16:37:05.000-0500", "curmktstatus": "POST_MKT", "currencyCode": "USD"}]}}
            asked.append(url)
            return {"data": {"marketStatus": "After-Hours", "stockType": "Common Stock", "primaryData": {}, "secondaryData": {
                "lastSalePrice": "$7.00", "lastTradeTimestamp": "Closed at Dec 1, 2026 4:00 PM ET"}}}
        try:
            prices.fetch = fake
            got = prices.quotes(["GOOD", "LATE", "NONE"], now)
            self.assertEqual((got["GOOD"][0], got["LATE"][0], got["NONE"][0], len(asked)), (5.0, 7.0, 7.0, 2))
            self.assertEqual(prices.quote("LATE", now), (7.0, "2026-12-01T21:00:00Z"))
        finally:
            prices.fetch = old


class AnOutageIsNeverHidden(unittest.TestCase):
    # 20 Nov to 1 Dec 2026: 88 checks read no price and said "nothing changed", and the health check took that for a working pipeline
    def dates(self, own, ch):
        import health as H
        return H.read_dates({"digests/latest.json": {"as_of": own}, "state/changes.json": ch})

    def stale(self, own, ch, now):
        import health as H
        d, n = self.dates(own, ch), datetime.datetime.fromisoformat(now + "+00:00")
        return sorted(x["id"] for x in H.DATA if x["id"] in ("pipeline", "research", "market") and H.judge_data(x, d[x["id"]], n)["stale"])

    def ch(self, at, read=10, wanted=10, changed=False):
        return {"as_of": at, "changed": changed, "checked": ["T%d" % n for n in range(read)], "wanted": wanted}

    def test_a_blind_check_never_counts_as_a_working_pipeline(self):
        own, at = "2026-11-23T06:20:00Z", "2026-11-23T15:00:00Z"
        for blind in (self.ch(at, 0), self.ch(at, 4), dict(self.ch(at), checked=None), dict(self.ch(at), checked="damaged"), {"as_of": at, "changed": False, "checked": []}, {}, None, "x"):
            self.assertEqual(self.dates(own, blind)["pipeline"], own, blind)
            self.assertEqual(self.stale(own, blind, "2026-11-23T15:30:00"), ["market", "pipeline"], blind)

    def test_a_blind_check_says_why_even_outside_its_hours(self):
        # 5 and 6 Dec 2026 (a weekend): every check read 0 of 10 prices and TODAY said only "Market change check: no saved time"
        import health as H
        own = "2026-12-04T16:17:00Z"
        d = self.dates(own, self.ch("2026-12-06T03:59:02Z", 0))
        item = next(x for x in H.DATA if x["id"] == "market")
        got = H.judge_data(item, d["market"], datetime.datetime(2026, 12, 6, 4, 0, tzinfo=datetime.timezone.utc))
        self.assertFalse(got["stale"])
        self.assertIn("could not read enough prices", got["note"])
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mc", "p28.js"), encoding="utf-8") as f:
            self.assertNotIn(':{s:"UNKNOWN",why:d.name+": no saved time"}', f.read())

    def test_a_real_nothing_changed_still_saves_credits_without_an_alert(self):
        own, at = "2026-12-02T06:20:00Z", "2026-12-02T15:00:00Z"
        for ok in (self.ch(at), self.ch(at, 5), {"as_of": at, "changed": False, "checked": ["A"]}):       # the last one is an older file without "wanted"
            self.assertEqual(self.dates(own, ok)["pipeline"], at)
            self.assertEqual(self.stale(own, ok, "2026-12-02T15:30:00"), [])

    def test_a_day_without_research_is_reported_even_when_nothing_changed(self):
        at = "2026-12-03T15:00:00Z"
        self.assertEqual(self.stale("2026-12-02T06:20:00Z", self.ch(at), "2026-12-03T15:30:00"), ["research"])
        self.assertEqual(self.stale("2026-12-03T06:20:00Z", self.ch(at), "2026-12-03T15:30:00"), [])
        # Monday morning: the weekend does not count
        self.assertEqual(self.stale("2026-12-04T20:20:00Z", self.ch("2026-12-07T08:20:00Z"), "2026-12-07T08:30:00"), [])

    def test_a_change_that_was_not_followed_by_research_is_still_late(self):
        self.assertEqual(self.stale("2026-12-02T06:20:00Z", self.ch("2026-12-02T15:00:00Z", changed=True), "2026-12-02T15:30:00"), ["pipeline"])

    def test_a_new_change_gets_its_normal_time_before_the_pipeline_is_late(self):
        # 19 Nov 2026: research at 06:17, nothing to do at 14:09, a change seen at 14:26, research at 16:21: that was on time
        import health as H
        own, ch = "2026-11-19T06:17:00Z", self.ch("2026-11-19T14:26:00Z", changed=True)
        recs = {"digests/latest.json": {"as_of": own}, "state/changes.json": ch}

        def late(good, now, r=recs):
            d = H.read_dates(r, {"data": [{"id": "pipeline", "as_of": good}]} if good else None)
            item = next(x for x in H.DATA if x["id"] == "pipeline")
            return H.judge_data(item, d["pipeline"], datetime.datetime.fromisoformat(now + "+00:00"))["stale"]
        self.assertFalse(late("2026-11-19T13:57:00Z", "2026-11-19T16:18:00"))
        self.assertTrue(late("2026-11-19T13:57:00Z", "2026-11-19T19:10:00"))        # more than 5 hours after the last good check
        self.assertTrue(late(None, "2026-11-19T16:18:00"))
        for bad in ("2026-11-19T15:00:00Z", "2099-01-01T00:00:00Z", "x", "2026-11-18T10:00:00Z"):        # after the check, damaged or older
            self.assertTrue(late(bad, "2026-11-19T16:18:00"), bad)
        blind = dict(recs, **{"state/changes.json": self.ch("2026-11-19T14:26:00Z", 0)})
        self.assertTrue(late("2026-11-19T13:57:00Z", "2026-11-19T16:18:00", blind))
        with open(H.__file__, encoding="utf-8") as f:
            self.assertIn("for d in DATA), old)", f.read())

    def test_the_alert_says_what_is_wrong_and_the_job_uses_these_rules(self):
        import changes
        import health as H
        item = next(x for x in H.DATA if x["id"] == "market")
        note = H.judge_data(item, None, datetime.datetime(2026, 12, 2, 15, 0, tzinfo=datetime.timezone.utc))["note"]
        self.assertIn("could not read enough prices", note)
        self.assertFalse(H.judge_data(item, None, datetime.datetime(2026, 12, 5, 15, 0, tzinfo=datetime.timezone.utc))["stale"])      # a Saturday
        with open(os.path.join(HERE, "..", "ops", "health.py"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"dates = read_dates[(]")
        with open(changes.__file__, encoding="utf-8") as f:
            self.assertIn('"wanted": wanted', f.read())


class SeparateMonitor(unittest.TestCase):
    # a check-in with a service outside GitHub and Claude; when it stops, that service emails Ben (Live Watch Part 0, step 5)
    NOW = datetime.datetime(2026, 12, 2, 15, 0, tzinfo=datetime.timezone.utc)

    def h(self, **k):
        return json.dumps(dict({"as_of": "2026-12-02T14:55:00Z", "problems": [], "data": [{"id": "desk"}]}, **k))

    def test_only_a_fresh_saved_report_without_a_problem_is_ok(self):
        import checkin as C
        self.assertEqual(C.verdict(self.h(), self.NOW), "ok")
        self.assertEqual(C.verdict(self.h(problems=[{"alert": False}]), self.NOW), "ok")
        for bad in ("", "{", "[]", "null", self.h(as_of="2026-12-02T14:30:00Z"), self.h(as_of="2026-12-02T15:30:00Z"), self.h(as_of=None),
                    self.h(data=[]), self.h(problems=None), self.h(problems=[{"alert": True}]), self.h(problems=[{"key": "token"}])):
            self.assertEqual(C.verdict(bad, self.NOW), "fail", bad)

    def test_only_the_monitor_can_be_called_and_nothing_private_is_sent(self):
        import checkin as C
        link = "https://hc-ping.com/" + "0" * 36
        self.assertEqual(C.target(link + "/", "ok"), link)
        self.assertEqual(C.target(link, "fail"), link + "/fail")
        for bad in ("", None, "http://hc-ping.com/" + "0" * 36, "https://example.com/" + "0" * 36, "https://hc-ping.com/", link + "?a=b",
                    "https://hc-ping.com@example.com/" + "0" * 36):
            self.assertIsNone(C.target(bad, "ok"), bad)

    def test_temporary_errors_are_retried_three_times_and_a_refusal_is_not(self):
        import urllib.error
        import checkin as C
        for code, calls in ((503, 4), (404, 1), (None, 4)):
            seen, waits = [], []

            def opener(url, timeout):
                seen.append(url)
                raise urllib.error.HTTPError(url, code, "x", None, None) if code else OSError("down")
            self.assertFalse(C.send("u", opener, waits.append))
            self.assertEqual(len(seen), calls)
            self.assertEqual(waits, sorted(waits))

    def test_the_job_reads_the_saved_report_back_last_and_even_after_a_failure(self):
        with open(os.path.join(HERE, "..", ".github", "workflows", "watch.yml"), encoding="utf-8") as f:
            text = f.read()
        step = text[text.index("- name: Check in with the separate monitor"):]
        self.assertEqual(step.count("- name:"), 1)
        for part in ("if: always()", "continue-on-error: true", "git fetch -q origin main", "git show origin/main:state/health.json", "_code/ops/checkin.py",
                     "HC_PING: ${{ secrets.HC_PING }}"):
            self.assertIn(part, step)


class PhoneStatusRules(unittest.TestCase):
    # the status bar works on the phone, so health.json must carry the limits the phone needs (Live Watch Part 0, step 6)
    def read(self, *p):
        with open(os.path.join(HERE, "..", *p), encoding="utf-8") as f:
            return f.read()

    def test_every_result_carries_its_own_rule(self):
        import health as H
        now = datetime.datetime(2026, 12, 2, 15, 0, tzinfo=datetime.timezone.utc)
        for item in H.DATA:
            for as_of in ("2026-12-02T14:50:00Z", None):
                d = H.judge_data(item, as_of, now)
                self.assertGreater(d["every_h"], 0, item["id"])
                self.assertEqual(d["hours"], list(item["hours"]) if item.get("hours") else None)
                self.assertEqual(d["market"], bool(item.get("why")))
        self.assertTrue(any(i["id"] == "prices" and i.get("why") for i in H.DATA))

    def test_the_report_carries_the_holidays_the_next_runs_and_the_tickets_data(self):
        import actions as A
        import health as H
        r = H.phone_rules()
        self.assertEqual(r["closed"], list(H.CLOSED))
        self.assertEqual(r["half"], list(H.HALF))
        self.assertEqual(r["check_min"], 30)
        self.assertEqual(sorted(r["tickets"]), sorted(set(A.STALE_FEEDS) | {"prices"}))
        self.assertIn("06:40", r["runs"]["Calculation engine"])
        self.assertIn("23:09", r["runs"]["Market pipeline"])
        self.assertRegex(self.read("ops", "health.py"), r'out\["rules"\] = phone_rules[(][)]')

    def test_each_half_hour_check_saves_its_time_even_when_nothing_changed(self):
        # the phone calls the status unknown or late when the time is old, so an unchanged result must not skip the save
        self.assertNotIn("3 * 3600", self.read("ops", "health.py"))

    def test_a_saved_copy_never_counts_as_a_fresh_read(self):
        self.assertIn('"x-mc-cached"', self.read("sw.js"))
        self.assertIn('r.headers.get("x-mc-cached")', self.read("index.html"))
        self.assertIn("p28.js", self.read("mc", "modules.json"))
        self.assertIn("M.paused", self.read("mc", "p11.js"))
        self.assertIn("M.paused", self.read("mc", "p3.js"))


class ChangeCheckIsNeverBlind(unittest.TestCase):
    # from 23 Nov to 1 Dec 2026 no price could be read, and "could not check" was saved as "nothing changed", so the pipeline skipped
    def test_no_readable_price_counts_as_a_change(self):
        import changes
        d, old = tempfile.mkdtemp(), changes.ROOT
        try:
            changes.ROOT = d
            for rel, x in (("digests/latest.json", {"as_of": "2026-12-01T06:20:00Z", "technicals": {"NEW": {"price": 100.0}, "TWO": {"price": 50.0}, "SIX": {"price": 50.0}}}),
                           ("treasury/snapshot.json", {"positions": [{"ticker": "NEW"}]}), ("state/known_companies.json", {"tickers": ["TWO", "SIX"]})):
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                with open(os.path.join(d, rel), "w") as f:
                    json.dump(x, f)
            blind = changes.check(self_now(), lambda t: (None, None))
            self.assertTrue(blind["changed"] and "could not be read" in blind["reasons"][0])
            half = changes.check(self_now(), lambda t: (100.0, "x") if t == "NEW" else (None, None))
            self.assertTrue(half["changed"])                         # more than half missing is blind too
            full = changes.check(self_now(), lambda t: (100.0 if t == "NEW" else 50.0, "x"))
            self.assertFalse(full["changed"])
            self.assertTrue(changes.check(self_now(), lambda t: (103.0 if t == "NEW" else 50.0, "x"))["changed"])
        finally:
            changes.ROOT = old
            shutil.rmtree(d)


def self_now():
    return datetime.datetime(2026, 12, 1, 19, 0, tzinfo=datetime.timezone.utc)


class MonthlyMoney(unittest.TestCase):
    # Ben, 1 Dec 2026: after he had logged the month's deposit, the app still planned the same 120,000 HUF as new money
    PLAN = {"amount": 120000, "currency": "HUF", "frequency": "monthly"}

    def state(self, *entries, **kw):
        led = {"entries": [dict({"status": "applied", "action": "deposit", "at": "2026-12-01T16:18:55Z", "usd": 350.0}, **e) for e in entries]}
        return A.month_status(kw.get("plan", self.PLAN), led, kw.get("fx", 340.0), datetime.date(2026, 12, 1))

    def test_a_logged_deposit_counts_as_this_months_money(self):
        x = self.state({})
        self.assertEqual((x["added"], x["usd"], x["on"], x["expected_usd"]), (True, 350.0, "2026-12-01", 352.94))

    def test_only_this_months_real_deposits_count(self):
        for e in ({"usd": 24.0}, {"at": "2026-11-30T10:00:00Z"}, {"status": "rejected"}, {"undone_by": "x"}, {"action": "cash"}, {"usd": None}):
            self.assertFalse(self.state(e)["added"], e)
        self.assertTrue(self.state({"usd": 200.0}, {"usd": 150.0})["added"])
        self.assertFalse(self.state({}, {"action": "withdraw", "usd": 300.0})["added"])

    def test_nothing_is_ever_added_by_the_date_alone(self):
        self.assertFalse(self.state()["added"])
        self.assertIsNone(self.state(plan={}))
        self.assertFalse(self.state({}, fx=None)["added"])          # no exchange rate: it cannot be checked

    def test_money_already_added_is_not_planned_or_promised_again(self):
        c = ctx(monthly_huf=120000, monthly_usd=350.0)
        c["month"] = {"added": True, "usd": 350.0, "on": "2026-12-01", "expected_usd": 352.94}
        self.assertIsNone(A.month_plan(c))
        c["month"] = {"added": False}
        self.assertTrue(A.month_plan(c))
        with open(os.path.join(HERE, "..", "mc", "p11.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertTrue('data-act="deposit"' in js and "already in your cash" in js and "If you just recorded it" in js and "no exchange rate" in js)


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
