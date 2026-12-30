"""Tests for the daily picks. Run: python -m unittest discover tests"""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import recommend as rec  # noqa: E402
from app import Ranker  # noqa: E402

NOW = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
SETTINGS = json.loads((Path(__file__).resolve().parent.parent / "app_settings.json").read_text(encoding="utf-8"))


def cand(n, kind="project", title=None, summary="An AI agent toolkit", pop=2.0, **kw):
    return rec.candidate(kind, title or f"Tool {n}", f"https://example.com/{n}", summary, "GitHub", "500 stars", pop, NOW.isoformat(), **kw)


def repo(**kw):
    base = dict(full_name="a/b", name="b", html_url="https://github.com/a/b", description="Robot arm toolkit", stargazers_count=900,
                forks_count=80, topics=["robotics"], created_at="2026-12-20T00:00:00Z", archived=False, fork=False)
    return {**base, **kw}


class Links(unittest.TestCase):
    def test_same_page_same_id(self):
        a = rec.pick_id("https://www.GitHub.com/a/b/?utm_source=hn")
        self.assertEqual(a, rec.pick_id("http://github.com/a/b"))
        self.assertNotEqual(a, rec.pick_id("https://github.com/a/c"))

    def test_youtube_ids_are_kept(self):
        self.assertNotEqual(rec.pick_id("https://www.youtube.com/watch?v=aaa"), rec.pick_id("https://www.youtube.com/watch?v=bbb"))
        self.assertEqual(rec.pick_id("https://youtu.be/aaa"), rec.pick_id("https://www.youtube.com/watch?v=aaa&t=10"))


class Quality(unittest.TestCase):
    def test_bought_stars_and_empty_repos_are_dropped(self):
        self.assertEqual(len(rec.parse_github([repo()])), 1)
        self.assertEqual(rec.parse_github([repo(stargazers_count=2048, forks_count=2)]), [])
        self.assertEqual(rec.parse_github([repo(description=None)]), [])
        self.assertEqual(rec.parse_github([repo(archived=True)]), [])

    def test_apps_need_a_description(self):
        rows = [{"id": "a/one", "likes": 500, "cardData": {"title": "One", "short_description": "Compare models"}}, {"id": "a/two", "likes": 900, "cardData": {}}]
        self.assertEqual([(c["title"], c["summary"]) for c in rec.parse_hf(rows, "app")], [("One", "Compare models")])
        self.assertEqual(rec.parse_hf([{"id": "a/m", "likes": 5, "gated": "auto"}, {"id": "b/m", "likes": 5}], "model")[0]["link"], "https://huggingface.co/b/m")

    def test_unsuitable(self):
        self.assertTrue(rec.unsuitable("Best Face Swap"))
        self.assertTrue(rec.unsuitable("Voice agent for macOS"))
        self.assertFalse(rec.unsuitable("Voice agent for macOS, Windows and Linux"))
        self.assertTrue(rec.unsuitable("Cracked trading bot license bypass"))
        self.assertTrue(rec.unsuitable("推特顶级实战派交易员推文公开收录大典"))
        self.assertFalse(rec.unsuitable("Open-source robot dog"))


class HackerNews(unittest.TestCase):
    def test_show_hn(self):
        hits = [{"title": "Show HN: Foo – chart any stock", "url": "https://foo.dev", "points": 300, "num_comments": 90,
                 "created_at": "2026-12-20T00:00:00Z", "objectID": "1"},
                {"title": "Show HN: No link", "url": None, "points": 300, "objectID": "2", "created_at": "2026-12-20T00:00:00Z"}]
        got = rec.parse_show_hn(hits)
        self.assertEqual([(c["title"], c["summary"], c["kind"]) for c in got], [("Foo", "chart any stock", "site")])

    def test_videos_only_youtube(self):
        hits = [{"title": "How GPUs work [video]", "url": "https://www.youtube.com/watch?v=x", "points": 400, "objectID": "1", "created_at": "2024-01-01T00:00:00Z"},
                {"title": "About youtube.com", "url": "https://blog.example/youtube.com", "points": 400, "objectID": "2", "created_at": "2024-01-01T00:00:00Z"},
                {"title": "Statement by the Fed Chair [video]", "url": "https://www.youtube.com/watch?v=y", "points": 400, "objectID": "3", "created_at": "2022-01-01T00:00:00Z"}]
        got = rec.parse_videos(hits)
        self.assertEqual([(c["title"], c["kind"]) for c in got], [("How GPUs work", "video")])


class Choosing(unittest.TestCase):
    def choose(self, cands, **kw):
        args = dict(seen=set(), feedback={}, saved=[], today_tags=[], n=8)
        return rec.choose(cands, Ranker(SETTINGS), **{**args, **kw})

    def test_never_repeats_history(self):
        cs = [cand(i) for i in range(5)]
        got = self.choose(cs, seen={cs[0]["id"], cs[1]["id"]})
        self.assertFalse({cs[0]["id"], cs[1]["id"]} & {p["id"] for p in got})

    def test_mix_of_kinds(self):
        cs = [cand(i, pop=3.0) for i in range(20)] + [cand(100 + i, kind="video", summary="robot physics", pop=1.0) for i in range(3)]
        got = self.choose(cs)
        self.assertGreaterEqual(sum(p["kind"] == "video" for p in got), 2)

    def test_reasons_present_and_true(self):
        got = self.choose([cand(1, title="Backtest", summary="Backtesting for trading strategies")])
        self.assertTrue(any("Markets" in w for w in got[0]["why"]))

    def test_news_words_do_not_mislabel_tools(self):
        got = self.choose([cand(1, title="Desk", summary="Remote desktop with instant takeover and encryption")])
        self.assertEqual(got[0]["tags"], ["Quantum"])
        self.assertIn("Quantum (encryption)", got[0]["why"][0])  # says which word matched

    def test_settings_options_are_not_stock_options(self):
        self.assertEqual(self.choose([cand(1, title="Video, fast options", summary="settings profiles")])[0]["tags"], [])

    def test_a_code_repo_is_not_a_repo_market(self):
        self.assertEqual(self.choose([cand(1, title="Scenes", summary="3D scenes in one repo")])[0]["tags"], [])

    def test_mac_only_app_is_dropped_whatever_its_topics_say(self):
        self.assertEqual(self.choose([cand(1, summary="Voice agent for macOS", extra="linux python")]), [])

    def test_same_thing_on_two_sites_is_merged(self):
        a = cand(1)
        b = {**a, "source": "Hacker News", "discuss": "https://news.ycombinator.com/item?id=1"}
        got = self.choose([a, b])
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["discuss"])
        self.assertIn("Popular on GitHub and Hacker News", got[0]["why"])

    def test_feedback_moves_topics(self):
        ai, robot = cand(1, summary="LLM agents"), cand(2, title="Arm", summary="a robot arm")
        liked = {"x": {"v": "up", "tags": ["Robotics"], "title": "Robot dog"}, "y": {"v": "down", "tags": ["AI"], "title": "Chat thing"}}
        self.assertEqual(self.choose([ai, robot], feedback=liked)[0]["title"], "Arm")

    def test_label_removed_by_user_gets_no_tool_words(self):
        s = {"interests": [g for g in SETTINGS["interests"] if g["label"] != "Markets"], "muted": []}
        got = rec.choose([cand(1, title="Backtest", summary="Backtesting strategies")], Ranker(s), set(), {}, [], [], 8)
        self.assertNotIn("Markets", got[0]["tags"])


class History(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.pool = [cand(i) for i in range(30)]
        self.today = date(2026, 12, 30)

    def make(self, collect=None):
        return rec.Recommender(Path(self.dir.name), collect=collect or (lambda: (self.pool, [])), today=lambda: self.today)

    def test_one_set_a_day_kept_forever_and_no_repeats(self):
        r = self.make()
        r.build(Ranker(SETTINGS), [], [])
        first = [p["id"] for p in r.view()["days"][0]["picks"]]
        r.build(Ranker(SETTINGS), [], [])
        self.assertEqual(first, [p["id"] for p in r.view()["days"][0]["picks"]])
        self.assertFalse(r.due())
        self.today += timedelta(days=1)
        self.assertTrue(r.due())
        r.build(Ranker(SETTINGS), [], [])
        days = self.make().view()["days"]  # read back from disk
        self.assertEqual([d["date"] for d in days], ["2026-12-31", "2026-12-30"])
        self.assertFalse(set(first) & {p["id"] for p in days[0]["picks"]})

    def test_more_adds_to_today(self):
        r = self.make()
        r.build(Ranker(SETTINGS), [], [])
        n = len(r.view()["days"][0]["picks"])
        r.build(Ranker(SETTINGS), [], [], more=True)
        self.assertGreater(len(r.view()["days"][0]["picks"]), n)
        self.assertEqual(len(r.view()["days"]), 1)

    def test_all_sources_down_is_an_error_not_an_empty_day(self):
        r = self.make(collect=lambda: ([], [{"feed": "GitHub", "error": "down"}]))
        r.build(Ranker(SETTINGS), [], [])
        self.assertEqual(r.view()["days"], [])
        self.assertIn("GitHub", r.view()["error"])
        self.assertFalse(r.due())  # waits before trying again

    def test_feedback_is_saved_and_can_be_undone(self):
        r = self.make()
        r.build(Ranker(SETTINGS), [], [])
        pid = r.view()["days"][0]["picks"][0]["id"]
        r.act(pid, "up")
        self.assertEqual(self.make().view()["days"][0]["picks"][0]["vote"], "up")
        r.act(pid, "clear")
        self.assertIsNone(r.view()["days"][0]["picks"][0]["vote"])
        r.act(pid, "opened")
        self.assertTrue(self.make().view()["days"][0]["picks"][0]["opened"])
        with self.assertRaises(ValueError):
            r.act("nope", "up")

    def test_damaged_file_is_kept_aside(self):
        p = Path(self.dir.name) / "picks.json"
        p.write_text("{broken")
        self.make()
        self.assertTrue((Path(self.dir.name) / "picks.damaged.json").exists())


if __name__ == "__main__":
    unittest.main()
