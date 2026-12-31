"""Tests for the app itself: no connection, damaged files, ports, and staying away from proxy settings.
Run: python -m unittest discover tests"""
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import daily_brief  # noqa: E402
import signals  # noqa: E402
import storage  # noqa: E402
import winutil  # noqa: E402

NOW = datetime.now(timezone.utc)


def folder():
    return Path(tempfile.mkdtemp())


def feed_ok(feed, since, n):
    return [daily_brief.Item(f"Fed cuts rates says {feed['name']}", "https://x.test/" + feed["name"], "", feed["name"], NOW)], None


def feed_down(feed, since, n):
    return [], "ConnectionError: no internet"


def new_brief():
    d = folder()
    return app.Brief(ROOT / "sources.json", app.Store(d), d / "cache.json")


def rss(*dates):
    items = "".join(f"<item><title>Story {i}</title><link>https://x.test/{i}</link><pubDate>{d}</pubDate></item>" for i, d in enumerate(dates))
    return f'<rss version="2.0"><channel><title>t</title>{items}</channel></rss>'.encode()


class Proxy(unittest.TestCase):
    def test_no_code_changes_proxy_or_vpn_settings(self):
        bad = re.compile(r"winreg|\breg(\.exe)? add|ProxyEnable|ProxyServer|AutoConfigURL|netsh|winhttp|rasdial|InternetSetOption|Set-ItemProperty|\[Registry\]", re.I)
        files = [f for pat in ("*.py", "*.html", "packaging/*") for f in ROOT.glob(pat)]
        self.assertGreater(len(files), 8)
        for f in files:
            self.assertIsNone(bad.search(f.read_text(encoding="utf-8")), f.name)

    def test_calls_to_this_pc_skip_the_proxy(self):
        seen = []

        class Recorder(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_error(502)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.dict(os.environ, {"http_proxy": f"http://127.0.0.1:{srv.server_port}", "no_proxy": "", "NO_PROXY": ""}):
            app.already_running(1)
            app.ai.ollama_models()
        self.assertEqual(seen, [])

    def test_the_window_uses_no_proxy_or_extensions(self):
        with mock.patch.object(app, "find_app_browser", return_value="edge"), mock.patch.object(app.subprocess, "Popen") as run:
            for widget in (False, True):
                app.open_window("http://127.0.0.1:1/", folder(), widget=widget)
                self.assertLessEqual({"--no-proxy-server", "--disable-extensions", "--disable-sync"}, set(run.call_args.args[0]))


class NoConnection(unittest.TestCase):
    def test_headlines_stay_and_it_retries_soon(self):
        b = new_brief()
        with mock.patch.object(app, "fetch_feed", feed_ok):
            b.fetch(24)
        self.assertFalse(b.due(60, 24))
        with mock.patch.object(app, "fetch_feed", feed_down):
            b.fetch(24)
        r = b.ranked()
        self.assertTrue(r["top"])
        self.assertEqual(r["feeds_ok"], 0)
        self.assertFalse(b.due(60, 24))
        b.failed_at -= timedelta(minutes=3)
        self.assertTrue(b.due(60, 24))

    def test_first_start_without_internet_does_not_wait_an_hour(self):
        b = new_brief()
        with mock.patch.object(app, "fetch_feed", feed_down):
            b.fetch(24)
        b.failed_at -= timedelta(minutes=3)
        self.assertTrue(b.due(60, 24))
        with mock.patch.object(app, "fetch_feed", feed_ok):
            b.fetch(24)
        self.assertFalse(b.due(60, 24))

    def run_scan(self, st):
        with mock.patch.object(signals.Yahoo, "get", side_effect=requests.ConnectionError()), \
                mock.patch.object(signals.Yahoo, "crumb", return_value=""):
            st.run(with_news=False)
            while st.busy:
                time.sleep(.02)

    def test_scan_keeps_the_last_result(self):
        st = signals.SignalStore(folder())
        st.lists = {"a": ["AAPL"]}
        st.result = {"ran_at": "2020-01-01T00:00:00+00:00", "rows": [1]}
        self.run_scan(st)
        self.assertEqual(st.result["rows"], [1])
        self.assertIn("did not answer", st.error)
        self.assertFalse(st.due())
        st.tried -= timedelta(minutes=16)
        self.assertTrue(st.due())

    def test_big_jumps_says_so(self):
        with mock.patch.object(signals.Yahoo, "get", side_effect=requests.ConnectionError()), \
                mock.patch.object(signals.Yahoo, "crumb", return_value=""), \
                mock.patch("requests.Session.post", side_effect=requests.ConnectionError()):
            self.assertRaises(RuntimeError, signals.big_jumps, with_news=False)

    def test_portfolio_keeps_the_last_check(self):
        st = signals.SignalStore(folder())
        st.lists = {"Portfolio": ["AAPL"]}
        st.folio = {"ran_at": "2020-01-01T00:00:00+00:00", "rows": [{"ticker": "AAPL"}], "list": "Portfolio", "tickers": ["AAPL"]}
        with mock.patch.object(signals, "portfolio", return_value={"ran_at": NOW.isoformat(), "rows": [{"ticker": "AAPL", "error": "x"}]}):
            st.run_portfolio()
            while st.folio_busy:
                time.sleep(.02)
        self.assertEqual(st.folio["rows"], [{"ticker": "AAPL"}])
        self.assertTrue(st.folio["error"])
        self.assertFalse(st.run_portfolio(max_age_min=60))


class Feeds(unittest.TestCase):
    def fetch(self, *dates):
        with mock.patch.object(daily_brief, "load_bytes", return_value=rss(*dates)):
            return daily_brief.fetch_feed({"name": "n", "url": "u"}, NOW - timedelta(days=1), 10)

    def test_impossible_dates(self):
        fmt = "%a, %d %b %Y %H:%M:%S GMT"
        items, err = self.fetch("Mon, 01 Jan 0001 00:00:00 GMT", NOW.strftime(fmt), (NOW + timedelta(days=9)).strftime(fmt),
                                (NOW + timedelta(hours=3)).strftime(fmt))
        self.assertIsNone(err)
        self.assertEqual({i.title for i in items}, {"Story 1", "Story 3"})
        self.assertTrue(all(i.published <= datetime.now(timezone.utc) for i in items))

    def test_one_crashing_feed_does_not_stop_the_rest(self):
        def fetch(feed, since, n):
            if "Verge" in feed["name"]:
                raise OSError(22, "Invalid argument")
            return feed_ok(feed, since, n)
        b = new_brief()
        with mock.patch.object(app, "fetch_feed", fetch):
            b.fetch(24)
        self.assertTrue(b.raw["feeds_ok"])
        self.assertTrue(b.raw["health"])


class SavedFiles(unittest.TestCase):
    def test_damaged_file_is_kept_aside(self):
        for text in ("[1]", "{oops", ""):
            d = folder()
            (d / "state.json").write_text(text)
            self.assertEqual(app.Store(d).state["read"], [])
            self.assertEqual((d / "state.damaged.json").read_text(), text)

    def test_wrong_types_are_ignored(self):
        d = folder()
        (d / "state.json").write_text(json.dumps({"read": None, "saved": {"a": {"id": "a"}}}))
        s = app.Store(d)
        s.apply("read", {"id": "b"})
        self.assertEqual((s.state["read"], list(s.state["saved"])), (["b"], ["a"]))

    def test_restore_defaults_keeps_telegram_and_alerts(self):
        s = app.Store(folder())
        s.apply("settings", {"settings": {"hours": 72, "signals_telegram_token": "t", "jumps_notify": False}})
        s.apply("reset_settings", {})
        self.assertEqual(s.state["settings"], {"signals_telegram_token": "t", "jumps_notify": False})
        self.assertEqual(s.settings()["hours"], 24)

    def test_a_busy_file_is_tried_again(self):
        f, real, calls = folder() / "a.json", Path.replace, []

        def replace(self, target):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError
            return real(self, target)
        with mock.patch.object(Path, "replace", replace), mock.patch.object(storage.time, "sleep"):
            storage.write_text(f, "ok")
        self.assertEqual(f.read_text(), "ok")

    def test_mistyped_settings(self):
        app.Ranker({"interests": [{"label": "a", "weight": None, "words": ["x"]}], "muted": ["re:("]})
        st = signals.SignalStore(folder())
        st.lists = {"a": ["AAPL"]}
        self.assertFalse(st.due("25:00"))


class Running(unittest.TestCase):
    def test_taken_port_moves_to_the_next(self):
        s = socket.socket()
        self.addCleanup(s.close)
        s.bind(("127.0.0.1", 0))
        s.listen()
        with mock.patch.object(app, "already_running", return_value=False):
            port, server = app.open_port(s.getsockname()[1])
        self.assertGreater(port, s.getsockname()[1])
        server.server_close()

    def test_second_start_finds_the_first(self):
        with mock.patch.object(app, "already_running", return_value=True):
            self.assertEqual(app.open_port(8765), (8765, None))

    def test_waking_from_sleep_is_not_a_closed_window(self):
        app.heartbeat[0] = time.time() - 9999  # the clock jumped while the PC slept
        t0 = time.monotonic()
        app.wait_until_idle(threading.Event(), limit=0.3, step=0.1)
        self.assertGreaterEqual(time.monotonic() - t0, 0.28)


class Quitting(unittest.TestCase):
    def test_quit_ends_the_app_while_a_window_is_still_open(self):
        d = folder()
        page = [sys.executable, "-c", "import time; time.sleep(60)"]  # stands in for a window that stays open

        def window(url, folder, widget=False):
            w = app.subprocess.Popen(page)
            app.windows.append(w)
            return w
        with mock.patch.object(app, "open_window", window), mock.patch.object(app, "fetch_feed", feed_ok), \
                mock.patch.object(signals.SignalStore, "run_jumps"), mock.patch.object(app.recommend.Recommender, "due", return_value=False), \
                mock.patch.object(app, "close_windows", lambda real=app.close_windows: real(0.2)):
            t = threading.Thread(target=app.main, args=(["--port", "18765", "--data", str(d)],), daemon=True)
            t.start()
            for _ in range(100):
                if app.windows and app.already_running(18765):
                    break
                time.sleep(.05)
            app.LOCAL.post("http://127.0.0.1:18765/api/quit", json={}, headers={"X-Daily-Brief": "1"}, timeout=5)
            t.join(10)
        self.assertFalse(t.is_alive())
        self.assertIsNotNone(app.windows.pop().wait(5))


class Windows(unittest.TestCase):
    def test_corner_stays_on_the_main_screen(self):
        main = (0, 0, 2880, 1700)  # a 200% laptop screen with a second screen to its right
        x, y, wide, high = winutil.corner(main, 2, (380, 600))
        self.assertEqual((x, y, wide, high), (2880 - 760 - 48, 48, 760, 1200))
        x, y, wide, high = winutil.corner((0, 0, 1024, 500), 1.5, (380, 600))  # a low screen
        self.assertLessEqual(y + high, 500)

    @unittest.skipUnless(winutil.ON_WINDOWS and app.find_app_browser(), "needs Windows with Edge or Chrome")
    def test_real_widget_window(self):
        d = folder()
        profile = app.window_profile(d, True)
        self.addCleanup(winutil.close, profile)
        self.assertIsNotNone(app.open_window("data:text/html,<title>Widget test</title>hello", d, widget=True))
        self.assertTrue(winutil.place_in_corner(profile, app.WIDGET_SIZE))
        found = winutil.windows_of(profile)
        self.assertEqual(len(found), 1)
        left, top, right, bottom = winutil.rect(found[0])
        area = winutil.main_area()
        print("widget", (left, top, right, bottom), "main screen", area)
        self.assertTrue(area[0] <= left < right <= area[2] and area[1] <= top < bottom <= area[3])
        self.assertGreater(left, (area[0] + area[2]) / 2)
        self.assertIsNone(app.open_window("data:text/html,again", d, widget=True))  # shows the open one instead
        self.assertEqual(len(winutil.windows_of(profile)), 1)
        winutil.close(profile, wait=10)
        self.assertEqual(winutil.windows_of(profile), [])


class Numbers(unittest.TestCase):
    def bars(self, closes, quoted, **meta):
        return {"meta": {"regularMarketPrice": 110, "regularMarketTime": quoted, **meta}, "timestamp": [100, 200, 300],
                "indicators": {"quote": [{"close": closes}]}}

    def test_change_when_todays_bar_is_empty(self):
        for closes, quoted, prev in (([90, 100, None], 350, 100),   # trading now
                                     ([90, 110, None], 250, 90),    # not open yet
                                     ([90, 100, 110], 350, 100)):
            price, change = app.price_and_change(self.bars(closes, quoted))
            self.assertEqual(price, 110)
            self.assertAlmostEqual(change, (110 / prev - 1) * 100)

    def test_gold_and_oil_come_without_bars(self):
        res = {"meta": {"regularMarketPrice": 3528.6, "regularMarketChangePercent": -0.999}, "indicators": {"quote": [{}]}}
        self.assertEqual(app.price_and_change(res), (3528.6, -0.999))

    def test_index_fund_news_needs_the_ticker(self):
        def history(self, sym):
            bars = [dict(t=NOW.date(), o=1, h=1, l=1, c=1.0, v=1)] * 3
            return bars, {"longName": "ProShares UltraPro QQQ" if sym == "TQQQ" else "Invesco QQQ Trust", "instrumentType": "ETF"}
        news = [dict(title=t, source="", link="", published=NOW.isoformat(), tone="") for t in
                ("Invesco Global Fund Q3 results", "QQQ earnings outlook brightens")]
        with mock.patch.object(signals.Yahoo, "crumb", return_value=""), mock.patch.object(signals.Yahoo, "history", history), \
                mock.patch.object(signals.Yahoo, "news", return_value=news), mock.patch.object(signals, "google_news", return_value=[]):
            row = signals.portfolio(["TQQQ"])["rows"][0]
        self.assertEqual([n["title"] for n in row.get("news", [])], ["QQQ earnings outlook brightens"])

    def test_leverage(self):
        self.assertEqual(signals.leverage("ProShares UltraPro QQQ"), 3)
        self.assertEqual(signals.leverage("ProShares Ultra QQQ"), 2)
        self.assertEqual(signals.leverage("Direxion Daily Semiconductor Bull 3X Shares"), 3)
        self.assertEqual(signals.leverage("Ultra Clean Holdings, Inc.", "EQUITY"), 1)


if __name__ == "__main__":
    unittest.main()
