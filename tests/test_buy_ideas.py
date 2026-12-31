"""Tests for the buy ideas, all offline with made-up prices.
Run: python -m unittest discover tests"""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import buy_ideas as bi  # noqa: E402
import signals  # noqa: E402

TODAY = date(2026, 12, 29)  # a Tuesday


def weekdays(n, end=TODAY):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def candles(closes, end=TODAY, volume=1000):
    """Each day opens at the day before's close, with a small wick on both sides."""
    out, before = [], closes[0]
    for d, c in zip(weekdays(len(closes), end), closes):
        out.append(dict(t=d, o=before, c=c, a=c, h=max(before, c) * 1.001, l=min(before, c) * 0.999, v=volume))
        before = c
    return out


def climb(n, rate=0.002, start=100.0):
    return [start * (1 + rate) ** i for i in range(n)]


def found(closes, heavy_last=False, end=TODAY):
    bars = candles(closes, end)
    if heavy_last:
        bars[-1]["v"] = 3000
    return bi.Chart(bars).latest_formation()


class Formations(unittest.TestCase):
    def test_rsi_series_ends_where_the_scan_rsi_does(self):
        c = [100 + (i * 7) % 13 for i in range(300)]
        self.assertAlmostEqual(bi.rsi_series(c, 14)[-1], signals.rsi(c))
        self.assertAlmostEqual(bi.rsi_series(c, 2)[-1], signals.rsi(c, 2))

    def test_a_steady_climb_shows_nothing(self):
        self.assertIsNone(found(climb(400)))

    def test_pullback(self):
        c = climb(400)
        for _ in range(5):
            c.append(c[-1] * 0.995)
        self.assertNotEqual(found(c)["kind"], "pullback")  # still falling
        f = found(c + [c[-1] * 1.012])
        self.assertEqual((f["kind"], f["average"]), ("pullback", 21))
        self.assertAlmostEqual(f["cancel"], signals.ema(c + [c[-1] * 1.012], 21)[-1] * 0.97)
        self.assertEqual(f["start"], 399)  # colored from the peak

    def test_bull_flag(self):
        c = climb(400, 0.0005)
        c += [c[-1] * 1.03 ** k for k in range(1, 8)]        # +23% in seven days
        c += [c[-1] * x for x in (0.98, 0.975, 0.98, 0.975, 0.978)]
        f = found(c + [c[-1] * 1.03])
        self.assertEqual(f["kind"], "flag")
        self.assertLess(f["cancel"], min(c[-5:]))
        self.assertGreater(c[-1] * 1.03, f["hi"])

    def test_tight_base_needs_volume(self):
        c = climb(400)
        c += [c[-1] * (1.0 if k % 2 else 0.97) for k in range(40)]
        out = c[:-1] + [max(c) * 1.02]
        self.assertIsNone(found(out))
        f = found(out, heavy_last=True)
        self.assertEqual(f["kind"], "base")
        self.assertLess(f["hi"] / f["lo"], 1.15)

    def test_year_high_counts_once_in_twenty_days(self):
        c = climb(400) + [climb(400)[-1] * 0.8] * 60  # a wide drop, so no tight base
        c += [c[-1] * 1.045 ** k for k in range(1, 6)]
        bars = candles(c + [max(c) * 1.01])
        bars[-1]["v"] = 3000
        ch = bi.Chart(bars)
        last = len(bars) - 1
        self.assertEqual(ch.formation("high", last)["hi"], max(c))
        bars = candles(c + [max(c) * 1.01, max(c) * 1.03])
        bars[-1]["v"] = bars[-2]["v"] = 4000
        self.assertIsNone(bi.Chart(bars).formation("high", last + 1))

    def test_sharp_dip_and_its_end(self):
        c = climb(400)
        dip = c + [c[-1] * 0.97]
        f = found(dip)
        self.assertEqual(f["kind"], "dip")
        self.assertAlmostEqual(f["cancel"], dip[-1] * 0.92)
        self.assertEqual(found(dip + [dip[-1]])["kind"], "dip")           # still shown the next day
        self.assertIsNone(found(dip + [dip[-1] * 0.9]))                   # cancelled
        self.assertIsNone(found(dip + [dip[-1] * (1.001 ** k) for k in range(1, 4)]))  # too old


class TheList(unittest.TestCase):
    def test_strength_leaves_out_the_last_month_and_counts_dividends(self):
        bars = candles(climb(300))
        d = bi.digest(bars)
        self.assertAlmostEqual(d["gain"], (1.002 ** 231 - 1) * 100, places=6)
        for b in bars[-21:]:
            b["c"] = b["a"] = b["c"] * 1.5
        self.assertAlmostEqual(bi.digest(bars)["gain"], d["gain"], places=6)
        bars[-253]["a"] /= 2  # a big dividend was paid since
        self.assertGreater(bi.digest(bars)["gain"], 200)

    def test_too_new(self):
        self.assertIsNone(bi.digest(candles(climb(bi.MIN_BARS - 1))))

    def test_without_a_formation_the_next_average_is_the_line(self):
        d = bi.digest(candles(climb(400)))
        self.assertTrue(d["above50"] and d["cancel"] < d["close"] and d["cancel_is"] == "50-day average")
        below = climb(400, 0.004)
        for _ in range(12):
            below.append(below[-1] * 0.985)
        d = bi.digest(candles(below))
        self.assertTrue(not d["above50"] and d["above200"])
        self.assertEqual(d["cancel_is"], "200-day average")
        self.assertLess(d["cancel"], d["close"])

    def stock(self, gain, above200=True, asof="2026-12-29"):
        return dict(gain=gain, above200=above200, asof=asof)

    def test_one_leader_per_list(self):
        stocks = dict(A=self.stock(90), B=self.stock(80), C=self.stock(70, above200=False), D=self.stock(60),
                      E=self.stock(-5), OLD=self.stock(500, asof="2026-11-02"))
        lists = {"Chips": ["B", "A", "OLD"], "AI": ["A", "D"], "Banks": ["C", "D", "SPY"], "Oil": ["E"], "Portfolio": ["B", "D"]}
        got = bi.choose(stocks, lists, "Portfolio")
        self.assertEqual([(i["ticker"], i["sectors"], i["owned"]) for i in got["ideas"]],
                         [("A", ["Chips", "AI"], False), ("D", ["Banks"], True)])
        self.assertEqual((got["checked"], got["sectors"], got["session"]), (5, 4, "2026-12-29"))
        self.assertEqual(got["ideas"][0]["top"], 20)

    def test_at_most_ten(self):
        stocks = {f"T{k}": self.stock(k + 1) for k in range(14)}
        got = bi.choose(stocks, {t: [t] for t in stocks})
        self.assertEqual([i["ticker"] for i in got["ideas"]], [f"T{k}" for k in range(13, 3, -1)])

    def test_nothing_to_choose_from(self):
        self.assertEqual(bi.choose({}, {"X": ["A"]})["ideas"], [])


class Daily(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ideas = bi.BuyIdeas(self.folder)
        self.meta = dict(instrumentType="EQUITY", longName="Made Up Inc.", currency="USD")

    def day(self, prices, end, lists=None, failed=()):
        at = datetime(end.year, end.month, end.day, 22, 0, tzinfo=timezone.utc)  # 5 PM in New York
        with mock.patch.object(bi, "datetime", mock.Mock(now=lambda tz=None: at)):
            for t, c in prices.items():
                self.ideas.collect(t, candles(c, end), self.meta)
            self.ideas.update(dict(failed=list(failed), tickers=len(prices) + len(failed)), lists or {"One": list(prices)})
        return self.ideas.result

    def test_new_names_are_marked_from_the_second_day(self):
        a, b = climb(400, 0.003), climb(400, 0.002)
        lists = {"One": ["AAA"], "Two": ["BBB"]}
        first = self.day({"AAA": a}, date(2026, 12, 28), lists)
        self.assertEqual([(i["ticker"], i["new"]) for i in first["ideas"]], [("AAA", False)])
        second = self.day({"AAA": a, "BBB": b}, TODAY, lists)
        self.assertEqual([(i["ticker"], i["new"], i["since"]) for i in second["ideas"]],
                         [("AAA", False, "2026-12-28"), ("BBB", True, "2026-12-29")])
        again = self.day({"AAA": a, "BBB": b}, TODAY, lists)  # a second scan on the same day
        self.assertEqual([i["new"] for i in again["ideas"]], [False, True])
        self.assertEqual(bi.BuyIdeas(self.folder).result, again)  # survives a restart

    def test_only_company_shares(self):
        self.meta["instrumentType"] = "ETF"
        self.assertEqual(self.day({"TQQQ": climb(400)}, TODAY)["ideas"], [])

    def test_a_day_still_trading_is_left_out(self):
        noon = datetime(2026, 12, 29, 17, 0, tzinfo=timezone.utc)
        with mock.patch.object(bi, "datetime", mock.Mock(now=lambda tz=None: noon)):
            self.ideas.collect("AAA", candles(climb(400)), self.meta)
        self.assertEqual(self.ideas.pending["AAA"]["asof"], "2026-12-28")

    def test_a_scan_that_mostly_failed_keeps_the_last_list(self):
        good = self.day({"AAA": climb(400)}, TODAY)
        self.day({"BBB": climb(400)}, TODAY, failed=["AAA: HTTPError", "CCC: HTTPError"])
        self.assertIs(self.ideas.result, good)
        self.assertIn("fewer than half", self.ideas.error)

    def test_a_damaged_file_is_ignored(self):
        self.ideas.path.write_text("[1, 2")
        self.assertIsNone(bi.BuyIdeas(self.folder).result)

    def test_scan_feeds_the_list_and_the_window_gets_it(self):
        sig = signals.SignalStore(self.folder)
        sig.save_lists({"Chips": ["AAA", "BBB"], "Portfolio": ["AAA"]})
        sig.each = self.ideas.collect
        bars = {"AAA": candles(climb(400, 0.003)), "BBB": candles(climb(400))}
        store = app.Store(self.folder)
        with mock.patch.object(signals.Yahoo, "history", lambda y, s: (bars[s], self.meta)), \
                mock.patch.object(signals.Yahoo, "crumb", lambda y: ""), mock.patch.object(signals.Yahoo, "news", lambda y, s, **k: []), \
                mock.patch.object(signals.Yahoo, "events", lambda y, s: dict(earnings="2099-01-05", earnings_estimated=True)):
            res = signals.scan(sig.lists, each=sig.each)
        sig.result = res
        app.signals_after_scan(store, sig, self.ideas)(res)
        shown = self.ideas.view(sig)
        self.assertEqual([(i["ticker"], i["owned"], i["earnings"]) for i in shown["result"]["ideas"]], [("AAA", True, "2099-01-05")])
        json.dumps(shown)
        sig.save_lists({"Chips": ["BBB"]})  # removed tickers disappear at once
        self.assertEqual(self.ideas.view(sig)["result"]["ideas"], [])

    def test_an_error_in_the_ideas_never_stops_the_scan(self):
        with mock.patch.object(signals.Yahoo, "history", lambda y, s: (candles(climb(60)), dict(instrumentType="CURRENCY"))), \
                mock.patch.object(signals.Yahoo, "crumb", lambda y: ""):
            res = signals.scan({"A": ["AAA"]}, with_news=False, each=mock.Mock(side_effect=ValueError("x")))
        self.assertEqual((len(res["rows"]), res["failed"]), (1, []))


if __name__ == "__main__":
    unittest.main()
