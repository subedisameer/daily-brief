"""NEPSE shares: reading broker messages, average cost, fees, tax, bonus shares and the judging rules. No network."""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import nepse  # noqa: E402
import nepse_look  # noqa: E402

TODAY = date(2026, 12, 31)
NOW = datetime(2026, 12, 31, 7, 0, tzinfo=timezone.utc)   # 12:45 in Nepal
KNOWN = {"NABIL", "NTC", "HIDCL", "SHIVM", "NICAD8283", "AKJCL"}
BUY = ("BNo.10 Purchased on 2026-12-01 20201234567 (NABIL 100@512.30,NTC 20@905.00) - BAmt.69625.56(Please transfer Amount "
       "to our ABC Ac/No 0123456789 Main Branch by tomorrow)")
SELL = ("BNo.10 Sold on 2026-12-08 20201234567 (NTC 20@931.00)Please transfer shares BY updating WACC & do EDIS from MEROSHARE "
        "by tomorrow to avoid 20% penalty from CDS")


def bars(closes, start=date(2025, 1, 1), kind=None):
    out = []
    for i, c in enumerate(closes):
        out.append(nepse.bar(start + timedelta(days=i), c, prev=out[-1] if out else None))
    return nepse.adjust(out)


class Reading(unittest.TestCase):
    def read(self, text, known=KNOWN):
        return nepse.parse(text, TODAY, known)

    def test_both_messages(self):
        got = self.read(BUY + "\n\n" + SELL)
        buy, sell = got["messages"]
        self.assertEqual((buy["side"], buy["date"], buy["broker"], buy["bill"]), ("buy", "2026-12-01", "10", 69625.56))
        self.assertEqual(buy["legs"], [dict(symbol="NABIL", qty=100, price=512.3), dict(symbol="NTC", qty=20, price=905)])
        self.assertEqual((sell["side"], sell["bill"], len(sell["legs"])), ("sell", None, 1))
        self.assertEqual((got["unread"], got["warnings"], got["holdings"]), ([], [], []))

    def test_client_code_and_bank_account_are_not_kept(self):
        kept = json.dumps(self.read(BUY + SELL))
        self.assertNotIn("20201234567", kept)
        self.assertNotIn("0123456789", kept)

    def test_many_messages_on_one_line_or_wrapped(self):
        self.assertEqual(len(self.read(" ".join([BUY, SELL, BUY.replace("12-01", "11-02")]))["messages"]), 3)
        wrapped = BUY.replace(",NTC", ",\nNTC").replace("Amount to", "Amount\nto")
        self.assertEqual(len(self.read(wrapped)["messages"][0]["legs"]), 2)

    def test_copied_ampersand_and_lower_case(self):
        got = self.read("bno.10 sold on 2026/12/08 (ntc 20@931)please update wacc &amp; do edis")
        self.assertEqual(got["messages"][0]["legs"][0]["symbol"], "NTC")

    def test_same_message_has_the_same_id_in_any_order(self):
        other = BUY.replace("NABIL 100@512.30,NTC 20@905.00", "NTC 20@905.00,NABIL 100@512.30")
        self.assertEqual(self.read(BUY)["messages"][0]["id"], self.read(other)["messages"][0]["id"])

    def test_a_missing_share_is_noticed(self):
        self.assertIn("Check that no share is missing", self.read(BUY.replace(",NTC 20@905.00", ""))["warnings"][0])
        self.assertIn("cut off", self.read("BNo.10 Purchased on 2026-12-01 1 (NABIL 100@512.30,NT")["warnings"][0])
        self.assertIn("could not be read", self.read(BUY.replace("NTC 20@", "NTC @"))["warnings"][0])

    def test_dates(self):
        self.assertIn("Nepali date", self.read(BUY.replace("2026-12-01", "2083-08-15"))["warnings"][0])
        self.assertIn("future", self.read(BUY.replace("2026-12-01", "2027-02-01"))["warnings"][0])
        self.assertEqual(self.read(BUY.replace("2026-12-01", "2026-13-41"))["messages"], [])

    def test_unknown_symbol_is_kept_with_a_warning(self):
        got = self.read("BNo.10 Sold on 2026-12-08 1 (NTTC 20@931.00)")
        self.assertEqual(len(got["messages"]), 1)
        self.assertIn("NTTC is not a NEPSE symbol", got["warnings"][0])

    def test_holdings_lines(self):
        got = self.read("NABIL 100 @ 512.30\nNTC, 20, 905\n1\tHIDCL\t1,500\t245.20\t367800\nSHIVM 10\nNICAD8283 5 @ 1000 on 2026-11-02\nhello there")
        self.assertEqual([(h["symbol"], h["qty"], h["cost"], h["date"]) for h in got["holdings"]],
                         [("NABIL", 100, 512.3, "2026-12-31"), ("NTC", 20, 905, "2026-12-31"), ("HIDCL", 1500, 245.2, "2026-12-31"),
                          ("SHIVM", 10, None, "2026-12-31"), ("NICAD8283", 5, 1000, "2026-11-02")])
        self.assertEqual(got["unread"], ["hello there"])

    def test_typed_trades_and_holdings_after_a_message(self):
        got = self.read(SELL + "\nBought NABIL 10 @ 500 on 2026-12-02\nsold ntc 5 at 950\nHIDCL 40 @ 250")
        self.assertEqual([(m["side"], m["date"]) for m in got["messages"]], [("sell", "2026-12-08"), ("buy", "2026-12-02"), ("sell", "2026-12-31")])
        self.assertEqual(got["holdings"][0]["symbol"], "HIDCL")

    def test_nothing_useful(self):
        got = self.read("Dear customer, your OTP is 1234\n\n")
        self.assertEqual((got["messages"], got["holdings"]), ([], []))
        self.assertEqual(self.read("")["unread"], [])


class Money(unittest.TestCase):
    def test_fees(self):
        self.assertEqual(nepse.commission(1000), 10)
        self.assertAlmostEqual(nepse.commission(50_000), 180)
        self.assertAlmostEqual(nepse.commission(100_000), 330)
        self.assertAlmostEqual(nepse.commission(1_000_000), 3100)
        self.assertAlmostEqual(nepse.commission(20_000_000), 48_000)
        # two shares of Rs 51,230 and Rs 18,100: commission, SEBON fee and Rs 25 each
        self.assertAlmostEqual(nepse.bill_for([dict(qty=100, price=512.3), dict(qty=20, price=905)]), 69330 + 169.059 + 65.16 + 69330 * .00015 + 50, 2)

    def test_tax(self):
        self.assertEqual(nepse.tax_rate(30, date(2026, 12, 1)), .05)
        self.assertEqual(nepse.tax_rate(400, date(2026, 12, 1)), .0375)
        self.assertEqual(nepse.tax_rate(None, date(2026, 12, 1)), .05)
        self.assertEqual(nepse.tax_rate(30, date(2026, 9, 21)), .075)

    def test_rupees_the_nepali_way(self):
        self.assertEqual([nepse.rs(v) for v in (0, 999, 1000, 1545773.1, -14368, 123456789)],
                         ["Rs 0", "Rs 999", "Rs 1,000", "Rs 15,45,773", "−Rs 14,368", "Rs 12,34,56,789"])

    def test_the_bill_sets_the_cost(self):
        m = nepse.parse(BUY, TODAY, KNOWN)["messages"][0]
        self.assertAlmostEqual(sum(nepse.leg_costs(m)), 69625.56, 2)
        m["bill"] = 51_000  # a bill that belongs to other shares is ignored
        self.assertAlmostEqual(sum(nepse.leg_costs(m)), nepse.bill_for(m["legs"]), 2)

    def test_break_even_gets_everything_back(self):
        price = nepse.break_even(51_500, 100)
        self.assertAlmostEqual(price * 100 - nepse.trade_fee(price * 100), 51_500, 1)

    def test_amounts_people_type(self):
        self.assertEqual([nepse.typed_amount(v) for v in ("50,000", "Rs. 1,00,000", "", None, 250, "-5")], [50_000, 100_000, 0, 0, 250, 0])
        with self.assertRaises(ValueError):
            nepse.typed_amount("lots")


def msg(side, day, *legs, bill=None):
    legs = [dict(symbol=s, qty=q, price=p) for s, q, p in legs]
    return dict(id=nepse.message_id(side, day, "1", legs), side=side, date=day, broker="1", bill=bill, legs=legs)


class Replay(unittest.TestCase):
    def test_average_cost_and_profit(self):
        pos, sales, buys = nepse.replay([msg("sell", "2026-12-20", ("NABIL", 150, 600)), msg("buy", "2026-12-01", ("NABIL", 100, 500)),
                                         msg("buy", "2026-12-10", ("NABIL", 100, 540))], {}, {})
        cost = 104_000 + nepse.trade_fee(50_000) + nepse.trade_fee(54_000)
        self.assertEqual(pos["NABIL"]["qty"], 50)
        self.assertAlmostEqual(pos["NABIL"]["avg"], cost / 200)
        s = sales[0]
        self.assertAlmostEqual(s["gain"], 90_000 - nepse.trade_fee(90_000) - cost * 150 / 200)
        self.assertAlmostEqual(s["tax"], s["gain"] * .05)
        self.assertEqual(s["held"], round((100 * 19 + 50 * 10) / 150))
        self.assertAlmostEqual(buys[0]["before"], (50_000 + nepse.trade_fee(50_000)) / 100)

    def test_selling_what_the_app_does_not_know(self):
        pos, sales, _ = nepse.replay([msg("sell", "2026-12-20", ("NTC", 30, 900))], {}, {})
        self.assertEqual((pos["NTC"]["qty"], pos["NTC"]["missing"], sales[0]["unknown"]), (0, 30, 30))
        self.assertNotIn("gain", sales[0])
        # the older purchase, pasted later, repairs it
        pos, sales, _ = nepse.replay([msg("sell", "2026-12-20", ("NTC", 30, 900)), msg("buy", "2026-10-02", ("NTC", 50, 800))], {}, {})
        self.assertEqual((pos["NTC"]["qty"], pos["NTC"]["missing"], sales[0]["unknown"]), (20, 0, 0))
        self.assertGreater(sales[0]["gain"], 0)

    def test_typed_holdings_are_the_truth_on_their_day(self):
        held = {"NTC": dict(qty=80, cost=850.0, date="2026-12-15")}
        pos, sales, buys = nepse.replay([msg("buy", "2026-10-02", ("NTC", 50, 800)), msg("sell", "2026-12-20", ("NTC", 30, 900))], held, {})
        self.assertEqual((pos["NTC"]["qty"], pos["NTC"]["avg"]), (50, 850))
        self.assertEqual(len(buys), 1)           # the older purchase still gets its remarks
        self.assertIsNone(sales[0]["held"])      # bought at an unknown time, so taxed at the higher rate
        pos, _, _ = nepse.replay([msg("sell", "2026-12-20", ("NTC", 30, 900))], {"NTC": dict(qty=0, cost=None, date="2026-12-31")}, {})
        self.assertEqual((pos["NTC"]["qty"], pos["NTC"]["missing"]), (0, 0))

    def test_bonus_shares(self):
        pos, _, _ = nepse.replay([msg("buy", "2026-08-01", ("NTC", 105, 800))], {}, {"NTC": [(date(2026, 9, 9), 15.0), (date(2025, 1, 1), 50.0)]})
        p = pos["NTC"]
        self.assertEqual((p["qty"], p["bonus"]), (120, [dict(date="2026-09-09", pct=15.0, qty=15)]))
        self.assertAlmostEqual(p["cost"], 84_000 + nepse.trade_fee(84_000))

    def test_same_day_purchase_comes_before_the_sale(self):
        pos, sales, _ = nepse.replay([msg("sell", "2026-12-01", ("NTC", 10, 900)), msg("buy", "2026-12-01", ("NTC", 10, 880))], {}, {})
        self.assertEqual((pos["NTC"]["qty"], sales[0]["unknown"], sales[0]["held"]), (0, 0, 0))


class Prices(unittest.TestCase):
    CSV = ("published_date,open,high,low,close,per_change,traded_quantity,traded_amount,status\n"
           "2025-11-19,704,704,678,680,-1.59,1,1,A\n2025-11-20,685,687,670,672,-1.18,1,1,A\n"
           "2025-11-23,566.4,567,555,562.1,1.21,1,1,A\nbad,,,,,,,,\n2025-11-24,563,577,563,576.9,2.63,1,1,A\n")

    def test_bonus_adjustment_comes_from_the_official_change(self):
        got = nepse.adjust(nepse.read_history(self.CSV))
        self.assertAlmostEqual(got[2]["k"], 1 / 1.21, 3)
        self.assertAlmostEqual(got[1]["a"], 672 / 1.21, 0)
        self.assertEqual([b["k"] for b in (got[0], got[1], got[3])], [1, 1, 1])
        offers = [dict(bonus=21.0, cash=1.1, announced="2025-11-11", close="", year="")]
        self.assertEqual(nepse.bonus_dates(got, offers, []), ([(date(2025, 11, 23), 21.0)], []))
        found, odd = nepse.bonus_dates(got, [], [])
        self.assertEqual((found, odd[0]["date"], round(odd[0]["pct"])), ([], "2025-11-23", 17))

    def test_price_since_a_trade_ignores_the_bonus_cut(self):
        chart = nepse.Chart(nepse.adjust(nepse.read_history(self.CSV)))
        r = nepse.since(chart, None, date(2025, 11, 20), 672)
        self.assertAlmostEqual(r["change"], (576.9 / (672 / 1.21) - 1) * 100, 0)
        self.assertEqual(r["days"], 2)
        self.assertIsNone(nepse.since(chart, None, date(2024, 1, 1), 600))

    def test_states(self):
        up = nepse.Chart(bars([100 + i * .5 for i in range(260)]))
        self.assertEqual(up.facts(259)["state"], nepse.STRONG)
        self.assertEqual(nepse.entry(up.facts(259))["verdict"], nepse.GOOD)
        self.assertEqual(nepse.leaving(up.facts(259))["verdict"], nepse.EARLY)
        down = nepse.Chart(bars([300 - i * .5 for i in range(260)]))
        self.assertEqual(down.facts(259)["state"], nepse.WEAK)
        self.assertEqual(nepse.entry(down.facts(259))["verdict"], nepse.POOR)
        self.assertEqual(nepse.leaving(down.facts(259))["verdict"], nepse.GOOD)
        crash = nepse.Chart(bars([200] * 240 + [200 * .96 ** i for i in range(1, 8)]))
        flat, sinking = nepse.Chart(bars([1000] * 260)), nepse.Chart(bars([1000] * 230 + [1000 * .99 ** i for i in range(1, 31)]))
        alone, together = crash.facts(246, flat), crash.facts(246, sinking)
        self.assertEqual((alone["state"], nepse.entry(alone)["verdict"]), (nepse.FALLING, nepse.POOR))
        self.assertTrue(together["fell_with_market"] and not together["falling"])
        self.assertFalse(crash.facts(246)["falling"])      # without the index it can't tell which
        self.assertEqual(nepse.Chart(bars([100 + i % 3 for i in range(60)])).facts(59)["state"], nepse.NEW)
        jump = nepse.Chart(bars([100] * 230 + [108]))
        self.assertTrue(jump.facts(230)["jumped"])
        self.assertEqual(nepse.entry(None), dict(verdict="", checks=[]))

    def test_a_trade_is_judged_without_looking_ahead(self):
        closes = [100 + i * .5 for i in range(260)]
        early, late = nepse.Chart(bars(closes)), nepse.Chart(bars(closes + [229 * .9 ** i for i in range(1, 9)]))
        self.assertEqual(early.facts(259), late.facts(259))


class Companies(unittest.TestCase):
    def test_results_newest_first_against_a_year_before(self):
        def rep(fy, q, profit, sent):
            return dict(fy=fy, fy_nepali=fy, quarter=q, profit=profit, eps=1, paid_up_capital=profit * 100, documents=[dict(submitted_date=sent)])
        data = [dict(symbol="NTC", reports=[rep("2025-2026", "Third Quarter", 5e7, "2026-05-01"), rep("2026-2027", "First Quarter", 3e7, "2026-11-01"),
                                            rep("2025-2026", "First Quarter", 2e7, "2025-11-01"), dict(fy="2025-2026", quarter=None, profit=1, documents=[])])]
        r = nepse.read_results(data)["NTC"]
        self.assertEqual([(x["year"], x["q"]) for x in r], [(2026, 1), (2025, 3), (2025, 1)])
        self.assertIn("50% more than a year before", nepse.results_view(r)["text"])
        self.assertEqual(nepse.results_view(r, "2026-06-01")["q"], 3)
        self.assertIsNone(nepse.results_view(r, "2025-01-01"))

    def test_notices(self):
        rows = nepse.read_notices([dict(symbol="NTC", title="AGM", publishedAt="2026-12-22T10:00:00", documents=[],
                                        body="Book Close Date: 1/4/2027<br>Cash Dividend: 8.5% Bonus Shares: 3%"),
                                   dict(symbol="NTC", title="Book close", publishedAt="2026-12-16T10:00:00", body="Book Close Date : 9/16/2083 Cash Dividend: 7%"),
                                   dict(title="no symbol", publishedAt="2026-12-22T10:00:00")])["NTC"]
        self.assertEqual((rows[0]["close"], rows[0]["bonus"], rows[0]["cash"]), ("2027-01-04", 3, 8.5))
        self.assertNotIn("close", rows[1])   # a Nepali date

    def test_names_for_the_news(self):
        self.assertEqual(nepse.news_name("Kumari Bank Limited"), "Kumari Bank")
        self.assertEqual(nepse.news_name("Mount Everest Power Development Limited"), "Mount Everest Power")
        items = [dict(title="Kumari Bank Limited (KBL) rises 1.25% to 235.30", published="2", tone=""), dict(title="Kumari Bank names a new CEO", published="1", tone=""),
                 dict(title="NEPSE gains", published="3", tone="")]
        with mock.patch.object(nepse.signals, "google_news", return_value=items):
            self.assertEqual([n["title"] for n in nepse.company_news("KBL", "Kumari Bank Limited")], ["Kumari Bank names a new CEO"])


class FakeWeb:
    """The two GitHub data sets, made up."""

    def __init__(self):
        self.calls, self.down = [], False
        day, rows = date(2025, 12, 1), ["published_date,open,high,low,close,per_change,traded_quantity,traded_amount,status"]
        price = 400.0
        while day < TODAY:
            if day.weekday() < 5:
                rows.append(f"{day},{price},{price},{price},{price},0.25,100,40000,A")
                price = round(price * 1.0025, 2)
            day += timedelta(days=1)
        self.csv, self.last = "\n".join(rows), price

    def __call__(self, url, timeout=0):
        self.calls.append(url)
        if self.down:
            raise nepse.requests.ConnectionError("offline")
        name = url.rsplit("/", 1)[-1]
        live = [dict(symbol=s, ltp=self.last, percent_change=0.25, high=self.last, low=self.last, volume=5, last_updated="2026-12-31T12:30:00") for s in ("NABIL", "NTC")]
        body = {"nepse_data.json": json.dumps(live), "securities.json": json.dumps([dict(symbol=s, securityName=f"{s} Limited", sectorName="Banks") for s in ("NABIL", "NTC")]),
                "history.json": json.dumps(dict(symbols=[], columns=[], records=[])), "indices.json": "[]"}.get(name)
        if body is None:
            body = self.csv if name.endswith(".csv") else "{}" if "/ltp/" in url else "[]"
        return mock.Mock(content=body.encode(), raise_for_status=lambda: None)


class Desk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder, self.web = Path(tmp.name), FakeWeb()
        for p in (mock.patch.object(nepse.requests.Session, "get", side_effect=self.web), mock.patch.object(nepse.signals, "google_news", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.desk = nepse.NepseDesk(self.folder)

    def test_paste_twice_then_restart(self):
        self.assertFalse(self.desk.due(NOW))
        first, again = self.desk.add(BUY + "\n" + SELL, NOW), self.desk.add(SELL + "\n" + BUY, NOW)
        self.assertEqual((first["messages"], first["trades"], first["again"]), (2, 3, 0))
        self.assertEqual((again["messages"], again["again"]), (0, 2))
        self.assertTrue(self.desk.due(NOW))
        other = nepse.NepseDesk(self.folder)
        self.assertEqual(len(other.messages), 2)
        saved = (self.folder / "nepse.json").read_text(encoding="utf-8")
        self.assertNotIn("20201234567", saved)

    def test_a_whole_run(self):
        self.desk.add(BUY + "\n" + SELL, NOW)
        self.assertTrue(self.desk.run(wait=True, now=NOW))
        self.assertEqual(self.desk.error, "")
        res = self.desk.view()["result"]
        self.assertEqual([r["symbol"] for r in res["rows"]], ["NABIL"])
        row = res["rows"][0]
        self.assertEqual((row["qty"], row["asof"], row["state"]), (100, "2026-12-31", nepse.STRONG))
        self.assertEqual([b["symbol"] for b in res["buys"]], ["NABIL", "NTC"])
        self.assertTrue(res["buys"][0]["score"].startswith(("Right", "Wrong", "About")))
        self.assertIn("gain", res["sales"][0])
        self.assertEqual(res["habits"]["flips"], 1)
        json.dumps(self.desk.view())       # the page gets it as JSON
        self.assertFalse(self.desk.due(NOW + timedelta(minutes=5)))
        self.assertTrue(self.desk.due(NOW + timedelta(minutes=16)))
        self.desk.remove(self.desk.messages[0]["id"])
        self.assertTrue(self.desk.due(NOW + timedelta(minutes=5)))

    def test_one_notification_a_day_after_the_close(self):
        self.desk.add(BUY, NOW)
        told = []
        self.desk.run(told.append, wait=True, now=NOW)
        self.assertEqual(told, [])
        evening = datetime(2026, 12, 31, 9, 40, tzinfo=timezone.utc)   # 15:25 in Nepal
        self.desk.run(told.append, wait=True, now=evening)
        self.desk.run(told.append, wait=True, now=evening + timedelta(minutes=20))
        self.assertEqual(len(told), 1)
        self.assertTrue(nepse.notification(told[0])[0].startswith("NEPSE today: +0."))

    def test_offline_keeps_the_last_prices(self):
        self.desk.add(BUY, NOW)
        self.desk.run(wait=True, now=NOW)
        self.web.down = True
        later = nepse.NepseDesk(self.folder)
        later.run(wait=True, now=NOW + timedelta(days=1))
        self.assertEqual(later.result["rows"][0]["symbol"], "NABIL")
        fresh = nepse.NepseDesk(self.folder / "new")
        fresh.add("NABIL 100 @ 500", NOW)
        fresh.run(wait=True, now=NOW)
        self.assertIn("no answer", fresh.error)
        self.assertEqual(len(fresh.openings), 1)

    def test_check_before_buying(self):
        got = self.desk.check("nabil", 5_000, NOW)
        self.assertEqual((got["symbol"], got["verdict"]), ("NABIL", nepse.GOOD))
        self.assertTrue(any("in fees" in c["text"] and c["ok"] is False for c in got["checks"]))
        for bad in ("", "WHAT", "../x"):
            with self.assertRaises(ValueError):
                self.desk.check(bad, 0, NOW)

    def test_reminders_after_a_trade(self):
        self.desk.add(SELL.replace("12-08", "12-30") + "\n" + BUY.replace("12-01", "12-30"), NOW)
        self.desk.run(wait=True, now=NOW)
        texts = " ".join(a["text"] for a in self.desk.result["attention"])
        self.assertIn("EDIS", texts)
        self.assertIn("Rs 69,626 is due", texts)


    def test_the_verdict_and_the_limits(self):
        self.desk.add("NABIL 100 @ 1000", NOW)
        self.desk.run(wait=True, now=NOW)
        row = self.desk.result["rows"][0]
        self.assertIn(row["look"]["verdict"], (nepse_look.GOOD, nepse_look.MIXED))
        self.assertTrue(any("past your 10% stop at 900.00" in c["text"] for c in row["look"]["money"]))
        first = next(a for a in self.desk.result["attention"] if "stop" in a["text"])
        self.assertEqual((first["symbol"], first["rank"]), ("NABIL", 2))
        self.assertTrue(first["text"].startswith("is "))
        self.desk.set_limits(dict(stop=0, share="x", days=5000, other=1))
        self.assertEqual(nepse.NepseDesk(self.folder).limits, dict(nepse_look.LIMITS, stop=0))
        self.desk.run(wait=True, now=NOW)
        self.assertFalse(any("stop" in c["text"] for c in self.desk.result["rows"][0]["look"]["money"]))

    def test_the_ai_sees_no_private_numbers_and_adds_none(self):
        self.desk.add("NABIL 137 @ 1234.5", NOW)
        with self.assertRaises(ValueError):
            self.desk.explain("NABIL", {})
        self.desk.run(wait=True, now=NOW)
        with mock.patch.object(nepse.ai, "generate", return_value=("It trades above its 200-day average. The price will reach 9999 soon.", "Test AI")) as ask:
            said = self.desk.explain("NABIL", {})
        for private in ("137", "1234", "1,234", "stop", "% of your"):
            self.assertNotIn(private, ask.call_args.args[0])
        self.assertEqual(said["text"], "It trades above its 200-day average.")
        self.desk.build(NOW)
        self.assertEqual(self.desk.result["rows"][0]["said"], said)
        with mock.patch.object(nepse.ai, "generate", return_value=("It goes to 9999.", "Test AI")), self.assertRaises(nepse.ai.AIError):
            self.desk.explain("NABIL", {})

    def test_a_screenshot_is_read_but_not_saved(self):
        with mock.patch.object(nepse.holdings_photo, "windows_words", return_value=[dict(t="NABIL", x=0, y=0, w=40, h=12), dict(t="100", x=90, y=0, w=20, h=12)]):
            got = self.desk.photo(b"\x89PNG\r\n\x1a\nrest", "pc", {}, NOW)
        self.assertEqual([(r["symbol"], r["qty"]) for r in got["rows"]], [("NABIL", 100)])
        self.assertFalse(self.desk.used)


class Look(unittest.TestCase):
    def report(self, year, q, profit, eps, capital=1e9, sent="2026-11-01", book=150):
        return dict(year=year, q=q, fy=str(year), profit=profit, eps=eps, sent=sent, book=book, shares=nepse_look.share_count(profit, capital, eps, q))

    def test_shares_behind_a_report(self):
        count = nepse_look.share_count
        self.assertEqual(count(1e8, 1e9, 10, 4), 1e7)       # the year
        self.assertEqual(count(5e7, 1e9, 10, 2), 1e7)       # half a year, as a yearly rate
        self.assertEqual(count(5e7, 1e9, 5, 2), 1e7)        # half a year as it is
        self.assertEqual(count(1e8, 1e9, 1, 4), 1e8)        # shares of Rs 10
        for wrong in ((1e8, 1e9, 55, 4), (1e8, 0, 10, 4), (1e8, 1e9, None, 4), (1e8, None, 10, 4)):
            self.assertIsNone(count(*wrong))

    def test_yearly_profit_is_the_last_four_quarters(self):
        r = [self.report(2026, 1, 4e7, 4), self.report(2025, 4, 1e8, 10), self.report(2025, 1, 2e7, 2)]
        e = nepse_look.earnings(r, 240.0, 2400.0, "Hydro Power", TODAY)      # 1 crore shares
        self.assertAlmostEqual(e["eps"], 12)
        self.assertAlmostEqual(e["pe"], 20)
        self.assertAlmostEqual(e["pb"], 1.6)
        more = nepse_look.earnings(r, 240.0, 4800.0, "Hydro Power", TODAY)   # twice as many shares since
        self.assertAlmostEqual(more["eps"], 6)

    def test_no_pe_from_numbers_that_do_not_fit(self):
        good, year = self.report(2026, 1, 4e7, 4), self.report(2025, 4, 1e8, 10)
        for reports, cap in (([self.report(2026, 1, 4e7, 90)], 2400.0), ([good, year], 2400.0), ([year], 24000.0), ([dict(year, sent="2025-11-01")], 2400.0)):
            e = nepse_look.earnings(reports, 240.0, cap, "Hydro Power", TODAY)
            self.assertIsNone(e["pe"])
            self.assertTrue(e["note"])
        self.assertIsNone(nepse_look.earnings([], 240.0, 2400.0, "", TODAY))

    def test_sector_against_everyone(self):
        days = [(date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(30)]
        names, series = {}, {}
        for i in range(12):
            s, up = f"S{i:02d}", i < 6
            names[s] = dict(sector="Up" if up else "Down", kind="Equity")
            series[s] = [[d, 100 + (d if up else -d), 1] for d in range(30)]
        got = nepse_look.sector_moves({"2026-11": dict(dates=days, series=series)}, names)
        self.assertEqual((got["Up"]["rising"], got["Down"]["rising"], got[""]["count"]), (100, 0, 12))
        self.assertGreater(got["Up"]["month"], got[""]["month"])
        self.assertEqual(nepse_look.sector_moves({}, names), {})

    def test_verdict(self):
        c = lambda ok, topic: dict(ok=ok, text="", topic=topic)  # noqa: E731
        self.assertEqual(nepse_look.verdict([c(True, "trend"), c(True, "sector"), c(True, "profit")])[0], nepse_look.GOOD)
        self.assertEqual(nepse_look.verdict([c(True, "trend"), c(True, "sector"), c(True, "profit"), c(False, "price for its profit")])[0], nepse_look.MIXED)
        self.assertEqual(nepse_look.verdict([c(False, "falling on its own"), c(True, "profit")])[0], nepse_look.WEAK)
        self.assertEqual(nepse_look.verdict([c(False, "trend"), c(False, "sector"), c(False, "profit")])[0], nepse_look.WEAK)
        self.assertEqual(nepse_look.verdict([c(None, "trend")]), (nepse_look.MIXED, "Nothing stands out either way."))


class MarketStrip(unittest.TestCase):
    def test_a_nonsense_change_from_yahoo_is_replaced(self):
        res = dict(meta=dict(regularMarketPrice=5.056, regularMarketChangePercent=-50.04, regularMarketTime=5), timestamp=[1, 2, 3],
                   indicators=dict(quote=[dict(close=[5.036, 5.064, 5.056])]))
        self.assertAlmostEqual(app.price_and_change(res)[1], -0.158, 2)
        res["meta"]["regularMarketChangePercent"] = -0.16
        self.assertEqual(app.price_and_change(res)[1], -0.16)


if __name__ == "__main__":
    unittest.main()
