"""Tests for the daily portfolio analysis, all offline with made-up prices.
Run: python -m unittest discover tests"""
import math
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import portfolio_daily as pd  # noqa: E402
import signals  # noqa: E402

TODAY = date(2026, 12, 29)                                       # a Tuesday
AFTER_CLOSE = datetime(2026, 12, 29, 22, 0, tzinfo=timezone.utc)  # 5 PM in New York


def weekdays(n, end=TODAY):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def bars(price, n=500, end=TODAY):
    """price(i, n) gives the close of bar i."""
    return [dict(t=d, c=(p := price(i, n)), a=p, o=p, h=p, l=p, v=1000) for i, d in enumerate(weekdays(n, end))]


def rising(rate):
    return lambda i, n: 100 * (1 + rate) ** i


MARKET = bars(rising(0.0004))
GOOD = dict(growth=0.2, margin=0.3, fcf=5e9, revision=6.0, buy_share=80.0, ratings=40, target=500.0, sector="Technology")
BAD = dict(growth=-0.1, margin=-0.2, fcf=-1e9, revision=-9.0)


class Sizes(unittest.TestCase):
    def test_ways_to_write_a_position(self):
        got, bad = pd.parse_positions("NVDA 10 @ 120.50\nMSFT, 5, 400\nplug 1,000 @ $2\nBRK.B 3 shares at 450\nVOO 4.25\nBTCUSDT 0.05  # coin\n\nCASH 1500")
        self.assertEqual(bad, [])
        self.assertEqual(got["NVDA"], dict(shares=10, cost=120.5))
        self.assertEqual(got["MSFT"], dict(shares=5, cost=400))
        self.assertEqual(got["PLUG"], dict(shares=1000, cost=2))
        self.assertEqual(got["BRK-B"], dict(shares=3, cost=450))
        self.assertEqual(got["VOO"], dict(shares=4.25, cost=None))
        self.assertEqual(got["BTC-USD"]["shares"], 0.05)
        self.assertEqual(got["CASH"]["shares"], 1500)

    def test_lines_that_make_no_sense_are_reported_not_guessed(self):
        got, bad = pd.parse_positions("NVDA ten\nMSFT\nAAPL -3\nVOO 0\nMU 1 2 3\nT nan")
        self.assertEqual(got, {})
        self.assertEqual(len(bad), 6)

    def test_two_purchases_are_added_up(self):
        got, _ = pd.parse_positions("MU 10 @ 100\nMU 30 @ 200")
        self.assertEqual(got["MU"], dict(shares=40, cost=175))

    def test_text_round_trip(self):
        got, _ = pd.parse_positions("NVDA 10 @ 120.5\nVOO 0.123456")
        self.assertEqual(pd.parse_positions(pd.positions_to_text(got))[0], got)


class Views(unittest.TestCase):
    def test_light(self):
        self.assertEqual(pd.short_view(bars(rising(0.002)))["view"], pd.UP)
        down = pd.short_view(bars(rising(-0.002)))
        self.assertEqual((down["view"], down["level_name"], down["note"]), (pd.DOWN, "200-day", "oversold"))
        dip = pd.short_view(bars(lambda i, n: 100 * 1.002 ** i * (0.9 if i > n - 8 else 1)))
        self.assertEqual((dip["view"], dip["level_name"]), (pd.MIXED, "50-day" if dip["checks"][2]["ok"] else "200-day"))
        self.assertEqual(pd.short_view(bars(rising(0.002), n=30))["view"], pd.NEW)

    def test_fund_actions(self):
        self.assertEqual([pd.fund_action(v) for v in (pd.UP, pd.MIXED, pd.DOWN, pd.NEW)], ["Keep", "Tighten stop", "Exit signal", ""])

    def verdict(self, rate, biz, company=True, trend=pd.UP):
        return pd.long_view(bars(rising(rate)), MARKET, biz, company, trend)["view"]

    def test_verdicts(self):
        self.assertEqual(self.verdict(0.002, GOOD), pd.HOLD)
        self.assertEqual(self.verdict(0.002, GOOD, trend=pd.MIXED), pd.ADD)
        self.assertEqual(self.verdict(-0.002, GOOD), pd.HOLD)      # healthy business, weak price
        self.assertEqual(self.verdict(-0.002, BAD), pd.EXIT)
        self.assertEqual(self.verdict(-0.002, dict(GOOD, revision=-9.0)), pd.REVIEW)
        self.assertEqual(self.verdict(-0.002, {}, company=False), pd.REVIEW)
        self.assertEqual(self.verdict(-0.002, {}), "")             # no verdict on a company without its figures

    def test_a_bond_fund_does_not_race_the_market(self):
        self.assertEqual(self.verdict(0.0001, {}, company=False), pd.HOLD)

    def test_figures_missing_are_said(self):
        got = pd.long_view(bars(rising(0.002)), MARKET, {}, True, pd.UP)
        self.assertIn("didn't load", got["why"])
        self.assertEqual(len(got["checks"]), 2)


class Funds(unittest.TestCase):
    def test_factor(self):
        for name, want in {"GraniteShares 2x Long NVDA Daily ETF": 2, "ProShares UltraPro QQQ": 3, "ProShares UltraPro Short QQQ": -3,
                           "ProShares Ultra S&P500": 2, "ProShares UltraShort QQQ": -2, "ProShares Short S&P500": -1,
                           "Direxion Daily Semiconductor Bear 3X Shares": -3, "Direxion Daily MU Bull 2X Shares": 2,
                           "JPMorgan Ultra-Short Income ETF": 1, "Vanguard Short-Term Bond ETF": 1, "PIMCO Enhanced Short Maturity Active": 1,
                           "Invesco QQQ Trust": 1, "Vanguard S&P 500 ETF": 1}.items():
            self.assertEqual(pd.fund_factor(name, "ETF"), want, name)
        self.assertEqual(pd.fund_factor("Ultra Clean Holdings", "EQUITY"), 1)

    def test_drift(self):
        zigzag = bars(lambda i, n: 100 * (1.05 if i % 2 else 1))
        fund = bars(lambda i, n: 100 * (1.1 * (1 - 0.1 / 1.05)) ** (i // 2) * (1.1 if i % 2 else 1))
        d = pd.fund_drift(fund, zigzag, 2)
        self.assertLess(d["fund"], d["plain"] - 10)


class Mix(unittest.TestCase):
    def rows(self):
        return [dict(ticker="A", close=110.0, day=10.0, month=10.0, currency="USD", sector="Technology", factor=1),
                dict(ticker="B", close=50.0, day=0.0, month=0.0, currency="USD", factor=2)]

    def test_value_gain_and_cash(self):
        rows = self.rows()
        series = {"A": MARKET, "B": MARKET}
        t = pd.summarise(rows, series, MARKET, dict(A=dict(shares=10, cost=100), B=dict(shares=10, cost=None), CASH=dict(shares=400, cost=None)))
        self.assertAlmostEqual(t["value"], 2000)
        self.assertAlmostEqual(t["day_money"], 100)          # only A moved: 1000 -> 1100
        self.assertAlmostEqual(t["day"], 100 / 1900 * 100)
        self.assertAlmostEqual(t["gain"], 100)
        self.assertAlmostEqual(t["cash_pct"], 20)
        self.assertAlmostEqual(t["geared"], 25)
        self.assertEqual(t["largest"]["ticker"], "A")
        self.assertAlmostEqual(t["risk"]["beta"], 0.8, places=3)  # 80% in something that is the market, 20% cash

    def test_without_sizes_each_counts_the_same(self):
        t = pd.summarise(self.rows(), {"A": MARKET, "B": MARKET}, MARKET, {})
        self.assertEqual(t["basis"], "equal")
        self.assertNotIn("value", t)
        self.assertAlmostEqual(t["risk"]["beta"], 1, places=6)
        self.assertFalse([n for n in pd.risk_notes(self.rows(), t) if "20% fall" in n])

    def test_new_holding_is_left_out_of_the_past_year(self):
        t = pd.summarise(self.rows(), {"A": MARKET, "B": MARKET[-40:]}, MARKET, {})
        self.assertEqual(t["risk"]["left_out"], ["B"])


class Calendar(unittest.TestCase):
    def test_holidays(self):
        h = pd.market_holidays(2026)
        want = {date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25), date(2026, 6, 19),
                date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)}
        self.assertEqual(set(h), want)
        self.assertIn(date(2027, 7, 5), pd.market_holidays(2027))      # Sunday moves to Monday
        self.assertNotIn(date(2027, 12, 31), pd.market_holidays(2027))  # New Year's Day 2028 is a Saturday: no day off

    def test_two_weeks_ahead(self):
        rows = [dict(ticker="MU", earnings="2027-01-06", earnings_in=8), dict(ticker="X", earnings="2027-03-01", earnings_in=62),
                dict(ticker="NVDL", tracks="NVDA", earnings="2027-01-12", earnings_in=14, earnings_estimated=True)]
        got = [c["text"] for c in pd.coming_up(rows, TODAY)]
        self.assertEqual(got, ["US market closed: New Year's Day", "MU reports earnings", "NVDA (behind NVDL) reports earnings (estimated date)"])


def raw_quote(biz_growth=0.2):
    return dict(financialData=dict(revenueGrowth=dict(raw=biz_growth), profitMargins=dict(raw=0.3), freeCashflow=dict(raw=1e9), targetMeanPrice=dict(raw=300.0)),
                assetProfile=dict(sector="Technology"), earningsTrend=dict(trend=[dict(period="+1y", epsTrend=dict(current=dict(raw=11.0)) | {"90daysAgo": dict(raw=10.0)})]),
                recommendationTrend=dict(trend=[dict(period="0m", strongBuy=6, buy=2, hold=2, sell=0, strongSell=0)]),
                calendarEvents=dict(earnings=dict(earningsDate=[dict(fmt="2026-12-31")], isEarningsDateEstimate=False)),
                secFilings=dict(filings=[dict(date="2026-12-28", type="8-K", title="Officers", edgarUrl="https://x.test/8k"), dict(date="2026-12-27", type="S-8")]),
                insiderTransactions=dict(transactions=[dict(startDate=dict(fmt="2026-12-20"), value=dict(raw=2e6), transactionText="Sale at price 10", filerRelation="CEO"),
                                                       dict(startDate=dict(fmt="2026-12-20"), value=dict(raw=9e6), transactionText="Stock Award")]))


class Business(unittest.TestCase):
    def test_reads_yahoo(self):
        b = pd.read_business(raw_quote())
        self.assertAlmostEqual(b["revision"], 10)
        self.assertEqual((b["buy_share"], b["ratings"], b["earnings"]), (80, 10, "2026-12-31"))
        self.assertEqual([f["type"] for f in b["filings"]], ["8-K"])
        self.assertEqual([s["value"] for s in b["insider_sales"]], [2e6])
        self.assertEqual(pd.read_business({}), {})

    def test_an_old_crumb_is_replaced(self):
        yh = signals.Yahoo()
        crumbs = iter(["old", "new"])

        def crumb():
            yh._crumb = yh._crumb or next(crumbs)
            return yh._crumb
        answer = lambda code, body: mock.Mock(status_code=code, json=lambda: body, raise_for_status=lambda: None)  # noqa: E731
        with mock.patch.object(yh, "crumb", crumb), mock.patch.object(yh.s, "get", side_effect=[
                answer(401, {}), answer(200, dict(quoteSummary=dict(result=[raw_quote()])))]) as get:
            self.assertEqual(pd.fetch_business(yh, "A")["sector"], "Technology")
        self.assertEqual(get.call_args.kwargs["params"]["crumb"], "new")

    def test_last_known_figures_bridge_a_bad_day(self):
        with mock.patch.object(pd, "fetch_business", return_value={}):
            old = dict(A=dict(growth=0.1, seen="2026-12-24"), B=dict(growth=0.1, seen="2026-11-01"))
            f = pd.Figures(None, TODAY, old)
            self.assertEqual(f.get("A")["growth"], 0.1)
            with mock.patch.object(pd, "fetch_basics", return_value=dict(growth=0.3)):
                self.assertEqual(f.get("B"), dict(growth=0.3, basic=True))

    def test_basic_figures_without_a_session_code(self):
        def item(kind, *vals):
            return dict(meta=dict(type=[kind]), **{kind: [dict(asOfDate=d, reportedValue=dict(raw=v)) for d, v in vals]})
        reply = dict(timeseries=dict(result=[item("quarterlyOperatingRevenue", ("2025-09-30", 100.0), ("2026-06-30", 90.0), ("2026-09-30", 120.0)),
                                             item("trailingOperatingRevenue", ("2026-09-30", 400.0)), item("trailingNetIncome", ("2026-09-30", -40.0)),
                                             dict(meta=dict(type=["trailingFreeCashFlow"]))]))
        got = pd.fetch_basics(mock.Mock(get=lambda *a, **k: reply), "A")
        self.assertAlmostEqual(got["growth"], 0.2)
        self.assertAlmostEqual(got["margin"], -0.1)
        self.assertNotIn("fcf", got)
        self.assertEqual(pd.fetch_basics(mock.Mock(get=mock.Mock(side_effect=ValueError)), "A"), {})


class Daily(unittest.TestCase):
    """The whole run against a stand-in for Yahoo."""

    def setUp(self):
        self.prices = {"SPY": rising(0.0004), "^VIX": lambda i, n: 18.0, "AAA": rising(0.002), "BBB": rising(-0.002)}
        self.end = TODAY
        self.figures = raw_quote()
        self.basics = dict(growth=0.2, margin=0.3)
        self.down = set()

        def fake_bars(yh, sym, until):
            if sym in self.down or "SPY" in self.down:
                raise ConnectionError("no internet")
            meta = dict(instrumentType="EQUITY", longName=sym + " Inc", currency="USD")
            return bars(self.prices[sym], end=min(self.end, until)), meta
        for p in (mock.patch.object(pd, "fetch_bars", fake_bars), mock.patch.object(signals.Yahoo, "crumb", lambda s: "c"),
                  mock.patch.object(pd, "fetch_business", lambda yh, sym: pd.read_business(self.figures) if self.figures else {}),
                  mock.patch.object(pd, "fetch_basics", lambda yh, sym: dict(self.basics))):
            p.start()
            self.addCleanup(p.stop)
        self.folder = Path(tempfile.mkdtemp())
        self.told = []

    def run_it(self, d, now, tickers=("AAA", "BBB"), news=None):
        d.run(list(tickers), after=self.told.append, news=news, wait=True, now=now)
        return d.result

    def test_one_notification_per_trading_day_and_changes(self):
        d = pd.DailyPortfolio(self.folder)
        self.assertTrue(d.due(["AAA", "BBB"], AFTER_CLOSE))
        first = self.run_it(d, AFTER_CLOSE)
        self.assertEqual((d.error, first["session"], len(first["rows"])), ("", "2026-12-29", 2))
        self.assertEqual(first["changes"], [])
        self.assertFalse(d.due(["AAA", "BBB"], AFTER_CLOSE))
        self.assertTrue(d.due(["AAA"], AFTER_CLOSE))                  # holdings changed
        self.run_it(d, AFTER_CLOSE + timedelta(minutes=5))
        self.assertEqual(len(self.told), 1)

        d = pd.DailyPortfolio(self.folder)                            # the app was restarted
        self.assertFalse(d.due(["AAA", "BBB"], AFTER_CLOSE + timedelta(hours=3)))
        self.end = TODAY + timedelta(days=1)
        self.prices["AAA"] = lambda i, n: 100 * 1.002 ** i * (0.5 if i == n - 1 else 1)
        nxt = AFTER_CLOSE + timedelta(days=1)
        self.assertTrue(d.due(["AAA", "BBB"], nxt))
        res = self.run_it(d, nxt)
        self.assertEqual([(c["ticker"], c["term"], c["was"], c["now"]) for c in res["changes"]],
                         [("AAA", "short", "Up", "Down"), ("AAA", "long", "Hold", "Add on weakness")][:len(res["changes"])])
        self.assertTrue(res["changes"])
        self.assertEqual(len(self.told), 2)
        title, body = pd.notification(res)
        self.assertIn("Portfolio, Wed 30 Dec", title)
        self.assertIn("AAA: ", body)

    def test_holiday_brings_no_second_notification(self):
        d = pd.DailyPortfolio(self.folder)
        self.run_it(d, AFTER_CLOSE)
        self.run_it(d, AFTER_CLOSE + timedelta(days=1))               # the market did not trade: same last day
        self.assertEqual(len(self.told), 1)

    def test_no_connection_keeps_the_last_analysis(self):
        d = pd.DailyPortfolio(self.folder)
        self.run_it(d, AFTER_CLOSE)
        self.down = {"SPY"}
        nxt = AFTER_CLOSE + timedelta(days=1)
        self.run_it(d, nxt)
        self.assertTrue(d.error)
        self.assertEqual(d.result["session"], "2026-12-29")
        self.assertFalse(d.due(["AAA", "BBB"], nxt + timedelta(minutes=5)))
        self.assertTrue(d.due(["AAA", "BBB"], nxt + timedelta(minutes=16)))

    def test_one_bad_ticker_does_not_stop_the_rest(self):
        self.down = {"BBB"}
        res = self.run_it(pd.DailyPortfolio(self.folder), AFTER_CLOSE, ("AAA", "BBB", "SPY"))
        self.assertEqual([bool(r.get("error")) for r in res["rows"]], [False, True, False])

    def test_missing_figures_do_not_look_like_a_changed_verdict(self):
        self.figures = dict(self.figures, financialData=dict(revenueGrowth=dict(raw=-0.2), profitMargins=dict(raw=-0.3), freeCashflow=dict(raw=-1)))
        d = pd.DailyPortfolio(self.folder)
        self.run_it(d, AFTER_CLOSE)
        d.result["rows"] = [dict(r, biz={}) for r in d.result["rows"]]
        self.figures, self.end = None, TODAY + timedelta(days=1)
        res = self.run_it(d, AFTER_CLOSE + timedelta(days=1))
        self.assertEqual([c for c in res["changes"] if c["term"] == "long"], [])

    def test_asks_again_for_missing_figures_but_not_forever(self):
        self.figures = None
        d, now, runs = pd.DailyPortfolio(self.folder), AFTER_CLOSE, 0
        self.assertEqual(self.run_it(d, now)["missing"], ["AAA", "BBB"])
        self.assertFalse(d.due(["AAA", "BBB"], now + timedelta(minutes=5)))
        while d.due(["AAA", "BBB"], now := now + timedelta(minutes=16)) and runs < 50:
            self.run_it(d, now)
            runs += 1
        self.assertEqual(runs, pd.FIGURE_TRIES)
        self.figures = raw_quote()
        self.assertEqual(self.run_it(d, now)["missing"], [])
        self.assertEqual(len(self.told), 1)

    def test_attention_leads_with_earnings_and_links_the_news(self):
        self.prices["BBB"] = lambda i, n: 100 * (1.12 if i == n - 1 else 1)
        news = {"BBB": [dict(title="BBB raises guidance after record quarter", source="Wire", link="https://x.test/n", why="Earnings", tone="good",
                             published=AFTER_CLOSE.isoformat())],
                "AAA": [dict(title="Should you worry about AAA?", source="Blog", link="https://x.test/o", why="Earnings", tone="", published=AFTER_CLOSE.isoformat())]}
        res = self.run_it(pd.DailyPortfolio(self.folder), AFTER_CLOSE, news=news)
        a = res["attention"]
        self.assertIn("reports earnings on Thu 31 Dec", a[0]["text"])
        jump = next(x for x in a if "moved" in x["text"])
        self.assertEqual((jump["ticker"], jump["link"]), ("BBB", "https://x.test/n"))
        self.assertNotIn("https://x.test/o", [x["link"] for x in a])   # an opinion piece is not an event
        self.assertTrue(any("8-K" in x["text"] and x["link"] == "https://x.test/8k" for x in a))
        self.assertTrue(any("insiders sold $2.0M" in x["text"] for x in a))

    def test_yahoo_session_is_reused(self):
        pd.DailyPortfolio(self.folder).crumb_path.write_text('{"crumb": "abc", "cookies": {"A3": "x"}}')
        yh = pd.DailyPortfolio(self.folder).connect()
        self.assertEqual((yh._crumb, yh.s.cookies.get("A3", domain=".yahoo.com")), ("abc", "x"))

    def test_damaged_files_start_fresh(self):
        (self.folder / "positions.json").write_text("[1, 2")
        (self.folder / "portfolio_daily.json").write_text('["x"]')
        d = pd.DailyPortfolio(self.folder)
        self.assertEqual((d.positions, d.result, d.history), ({}, None, []))

    def test_removed_holding_leaves_the_page(self):
        d = pd.DailyPortfolio(self.folder)
        self.run_it(d, AFTER_CLOSE)
        self.assertEqual([r["ticker"] for r in d.view(["AAA"])["result"]["rows"]], ["AAA"])
        self.assertIsNone(d.view(["ZZZ"])["result"])


class Alert(unittest.TestCase):
    def test_can_be_turned_off(self):
        store = app.Store(Path(tempfile.mkdtemp()))
        res = dict(session="2026-12-29", total=dict(day=-1.24, market_day=0.3), attention=[])
        with mock.patch.object(signals, "notify_windows") as toast:
            app.portfolio_alert(store)(res)
            self.assertEqual(toast.call_args.args, ("Portfolio, Tue 29 Dec: -1.2% (S&P 500 +0.3%)", "Nothing on your holdings needs a decision today."))
            store.apply("settings", dict(settings=dict(portfolio_notify=False)))
            app.portfolio_alert(store)(res)
            self.assertEqual(toast.call_count, 1)

    def test_waits_for_the_headlines(self):
        folder = Path(tempfile.mkdtemp())
        store, sig, daily = app.Store(folder), signals.SignalStore(folder), pd.DailyPortfolio(folder)
        sig.save_lists({"Portfolio": ["AAA"]})
        with mock.patch.object(daily, "run") as run:
            app.daily_portfolio(daily, sig, store)
            run.assert_not_called()
            sig.folio = dict(tickers=["AAA"], rows=[dict(ticker="AAA", news=[dict(title="t")])])
            app.daily_portfolio(daily, sig, store)
            self.assertEqual(run.call_args.kwargs["news"], dict(AAA=[dict(title="t")]))


class Bars(unittest.TestCase):
    def test_open_day_and_gaps_are_dropped(self):
        stamps = [int(datetime(2026, 12, d, 14, 30, tzinfo=timezone.utc).timestamp()) for d in (24, 28, 29, 30)]
        reply = dict(chart=dict(result=[dict(timestamp=stamps, meta=dict(gmtoffset=-18000, regularMarketTime=stamps[-1], regularMarketPrice=9.0),
                                             indicators=dict(quote=[dict(close=[1.0, None, 3.0, None], low=[1.0, None, None, None], high=[1.0, None, 3.0, None],
                                                                         open=[1.0, None, 3.0, None], volume=[1, None, 1, None])], adjclose=[dict(adjclose=[0.9, None, 3.0, None])]))]))
        yh = mock.Mock(get=lambda *a, **k: reply)
        got, _ = pd.fetch_bars(yh, "A", TODAY)
        self.assertEqual([(b["t"].day, b["c"], b["a"]) for b in got], [(24, 1.0, 0.9), (29, 3.0, 3.0)])
        got, _ = pd.fetch_bars(yh, "A", TODAY + timedelta(days=1))
        self.assertEqual((got[-1]["c"], got[-1]["t"].day), (9.0, 30))
        self.assertTrue(all(math.isfinite(b["l"]) for b in got))


if __name__ == "__main__":
    unittest.main()
