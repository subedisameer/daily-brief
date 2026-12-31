"""The news ranking: grouping, tags, noise, score and what the window gets. Run: python -m unittest discover tests"""
import json
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import daily_brief  # noqa: E402
import signals  # noqa: E402
from daily_brief import Item  # noqa: E402
from impact import Impact  # noqa: E402
from ranking import Ranker, build_story, group_events, story_id  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 31, 3, tzinfo=timezone.utc)
SETTINGS = json.loads((HERE / "app_settings.json").read_text(encoding="utf-8"))
count = iter(range(10 ** 6))


def item(title, source="Reuters", summary="", hours=1.0, feed="search"):
    return Item(title, f"https://example.com/{next(count)}", summary, source, NOW - timedelta(hours=hours), feed)


def story(*items, **kw):
    return build_story(list(items), "Markets", "business", Ranker(SETTINGS), NOW, 24, {}, **kw)


# Filler with ordinary words, so that words such as "stocks" and "company" are common, as on a real day.
FILLER = [item(t) for t in (
    "European stocks climb as fourth yearly gain beckons", "Uber and Lyft stocks suffer worst year since 2022",
    "Company in China raises funding for robots", "New rules for company boards in Japan", "Tesla says deliveries missed estimates",
    "Hotel company plans expansion in Vietnam", "Google expands office in Poland", "Apple supplier plans chip plant in India",
    "Court rejects appeal in patent case", "Airline orders forty jets from Airbus", "Bitcoin reclaims a key price level",
    "Startup sells software for hospitals", "Storm closes ports in Florida", "Indian shares to rise on last day",
    "Brazil sheds jobs in December", "Pakistan grows faster than expected", "Meta delays glasses launch in Europe",
)]


class Grouping(unittest.TestCase):
    def groups(self, *titles):
        items = [item(t, source=f"S{n}") for n, t in enumerate(titles)]
        return group_events(items + FILLER)[:len(titles)]

    def test_one_event_in_different_words(self):
        for titles in (
            ("Fed officials see further rate hikes amid US inflation concern, minutes show",
             "Fed officials backed more aggressive rate hikes in 2027 after inflation fight 'stalled'",
             "Fed minutes signal more rate hikes ahead in 2027"),
            ("Second 48-hour ceasefire between Ukraine and Russia takes effect",
             "Russia-Ukraine brief ceasefire takes effect after prisoner swap"),
            ("Google says cutting-edge AI code stolen in Christmas hack", "Google AI hack: Did China steal its latest code?"),
        ):
            self.assertEqual(len(set(self.groups(*titles))), 1, titles)

    def test_different_events_stay_apart(self):
        for a, b in (
            ("Is President Trump sleeping at G20 Summit?", "PM Modi, President Trump to meet on G20 margins on trade deal"),
            ("China's stock market is headed for its worst year since 2022", "Media stocks had their worst year since 2022"),
            ("Bank of Japan raises rates to 1.5%", "Bank of England holds rates at 4%"),
            ("Apple earnings beat estimates", "Nvidia earnings beat estimates"),
            ("World Bank lends Bangladesh $378 million", "World Bank loan to the Philippines hits $1.6 billion"),
        ):
            self.assertEqual(len(set(self.groups(a, b))), 2, (a, b))

    def test_empty_and_odd_titles(self):
        self.assertEqual(group_events([]), [])
        self.assertEqual(len(set(group_events([item("파이낸셜뉴스"), item("2026"), item("!")]))), 3)


class Scoring(unittest.TestCase):
    def test_more_outlets_rank_higher_but_each_adds_less(self):
        same = [item("Snap settles child safety case", source=s) for s in ("Reuters", "BBC", "CNBC", "WSJ")]
        scores = [story(*same[:n])["score"] for n in (1, 2, 3, 4)]
        steps = [b - a for a, b in zip(scores, scores[1:])]
        self.assertTrue(steps[0] > steps[1] > steps[2] > 0, steps)
        self.assertEqual(story(*same)["outlets"], 4)

    def test_unknown_sites_count_less(self):
        a, b = item("Rupee falls again", source="Reuters"), item("Rupee falls again", source="Some Blog")
        self.assertGreater(story(a)["score"], story(b)["score"])
        self.assertGreater(story(a, item("Rupee falls", source="BBC"))["score"], story(a, item("Rupee falls", source="Some Blog"))["score"])

    def test_every_listed_feed_is_known(self):
        self.assertEqual(story(item("Rupee falls again", source="Inc42", feed="Inc42"))["score"], story(item("Rupee falls again"))["score"])

    def test_a_word_counts_for_one_interest_only(self):
        r = Ranker({"interests": [{"label": "A", "weight": 2, "words": ["IMF"]}, {"label": "B", "weight": 2, "words": ["IMF", "debt"]}]})
        self.assertEqual(r.news_tags("IMF warns", ""), (["A", "B"], 2.0))
        self.assertAlmostEqual(r.news_tags("IMF warns on debt", "")[1], 2 + 2 * 0.6)
        self.assertEqual(r.news_tags("A warning", "The IMF said so"), (["A", "B"], 1.0))

    def test_questions_rank_lower_and_are_no_event(self):
        impact = Impact(HERE / "impact_playbooks.json")
        yes, ask = story(item("Fed cuts rates again"), impact=impact), story(item("Will the Fed cut rates again?"), impact=impact)
        self.assertEqual((yes["impact"], ask["impact"]), ("fed_cut", None))
        self.assertGreater(yes["score"], ask["score"])

    def test_a_muted_report_does_not_hide_the_event(self):
        got = story(item("Samsung monitor review: a long look", summary="x" * 300), item("Samsung launches monitor", source="BBC"))
        self.assertEqual((got["title"], got["noise"]), ("Samsung launches monitor", None))

    def test_noise(self):
        r = Ranker(SETTINGS)
        for t in ("Best laptop deals this week", "Get $220 off this 32-inch monitor", "Nvidia vs. SpaceX: The Better AI Stock to Buy With $1,000",
                  "Microsoft Corporation (MSFT) Stock Price, News, Quote & History", "Should you buy Tesla before January?",
                  "World Bank Fully Funded Master's Scholarships 2027"):
            self.assertTrue(r.noise(t), t)
        for t in ("Three trade deals: What they mean on India's factory floors", "Stocks drop as AI uncertainty mounts",
                  "US and China strike deal on tariffs", "Oil drops to $60 as OPEC lifts output", "Top nickel producer weighs output curbs",
                  "Bank of Japan to buy more stocks", "Best Buy shares sink after results"):
            self.assertIsNone(r.noise(t), t)


class Events(unittest.TestCase):
    def test_headlines(self):
        impact = Impact(HERE / "impact_playbooks.json")
        for want, title in (
            ("fed_cut", "Fed cuts rates by a quarter point"),
            (None, "Short-term Treasury yields inch lower as investors assess Fed minutes"),
            ("fed_hike", "Fed raises interest rates to fight inflation"),
            ("cb_cut", "ECB cuts rates for the third time"),
            (None, "ECB's Kocher Says Cutting Deficits Is Key Answer to Bond Jitters"),
            ("boj_hike", "Bank of Japan raises rates to 1.5%"),
            ("oil_spike", "Oil prices rise more than 2% after fresh Houthi strikes on Riyadh"),
            ("oil_spike", "OPEC+ agrees deeper output cuts"),
            ("oil_slump", "Oil plunges on glut fears"),
            (None, "Rupee lingers near one-month low as dollar climbs, oil firms step up bids"),
            (None, "Nigeria Extends OPEC Quota Streak To Seven Months As Crude Output Rises 1.72%"),
            ("crypto_crash", "Bitcoin plunges 15% in a day"),
            (None, "Coinbase says Christmas Day hack didn't affect customer funds"),
            ("bank_stress", "US regional bank collapses after deposit run"),
            (None, "World Bank warns of food crisis in Africa"),
            ("conflict", "Israel launches missile strikes on Iran"),
            (None, "NRB issues today's foreign currency exchange rates"),
            ("nrb_policy", "Nepal Rastra Bank cuts policy rate to spur lending"),
        ):
            self.assertEqual(impact.match(title), want, title)


def folder():
    return Path(tempfile.mkdtemp())


class TheBrief(unittest.TestCase):
    def brief(self):
        d = folder()
        b = app.Brief(HERE / "sources.json", app.Store(d), d / "cache.json")
        ed = {"edition": "tech", "top": 8, "more": 6}
        self.a, self.b, self.c = (item("Snap agrees to pay $500 million in child safety settlement", source="CNBC"),
                                  item("Snap to pay up to $500 million in settlement over child safety", source="BBC"),
                                  item("Oracle borrows $16 billion to buy chips", source="Reuters"))
        b.raw = {"fetched": NOW, "hours": 24, "feeds_ok": 1, "feeds_total": 1, "health": [], "timezone": "UTC", "weights": {},
                 "editions": [{"id": "tech", "title": "Technology Brief"}],
                 "sections": [{**ed, "title": "General Tech", "items": [self.a]}, {**ed, "title": "Markets", "items": [self.b, self.c]}]}
        return b

    def test_one_event_in_two_sections_shows_once_on_top(self):
        got = self.brief().ranked()
        self.assertEqual([s["outlets"] for s in got["top"]], [2, 1])
        self.assertEqual([len(s["stories"]) for s in got["sections"]], [1, 2])  # but in both of its sections
        self.assertNotIn("ids", got["top"][0])

    def test_read_and_hidden_follow_the_event(self):
        b = self.brief()
        b.store.apply("read", {"id": story_id(self.a.link)})
        self.assertIn(story_id(self.b.link), b.ranked()["read"])
        b.store.apply("hide", {"id": story_id(self.a.link)})
        self.assertEqual([s["title"] for s in b.ranked()["top"]], [self.c.title])

    def test_the_ranking_is_kept_until_something_changes(self):
        b = self.brief()
        with mock.patch.object(app, "rank_sections", wraps=app.rank_sections) as rank:
            b.ranked()
            b.ranked()
            threads = [threading.Thread(target=b.ranked) for _ in range(4)]
            [t.start() for t in threads], [t.join() for t in threads]
            self.assertEqual(rank.call_count, 1)
            b.store.apply("settings", {"settings": {"muted": ["Oracle"]}})
            self.assertEqual(len(b.ranked()["noise"]), 1)
            b.raw = {**b.raw}
            b.ranked()
            self.assertEqual(rank.call_count, 3)


class Settings(unittest.TestCase):
    def test_lists_saved_unchanged_follow_the_app(self):
        d = folder()
        with mock.patch.dict(app.EARLIER_DEFAULTS, {"muted": {app.default_mark(["old"])}}):
            (d / "state.json").write_text(json.dumps({"settings": {"muted": ["old"], "hours": 48}}), encoding="utf-8")
            s = app.Store(d).settings()
        self.assertEqual((s["muted"], s["hours"]), (SETTINGS["muted"], 48))

    def test_your_own_lists_stay(self):
        d = folder()
        st = app.Store(d)
        st.apply("settings", {"settings": {"muted": SETTINGS["muted"], "interests": [{"label": "X", "weight": 1, "words": ["y"]}]}})
        self.assertNotIn("muted", st.state["settings"])
        self.assertEqual(app.Store(d).settings()["interests"][0]["label"], "X")

    def test_the_groq_key_stays_on_reset_and_never_goes_to_the_window(self):
        st = app.Store(folder())
        st.apply("settings", {"settings": {"groq_api_key": "gsk_secret", "hours": 48}})
        st.apply("reset_settings", {})
        self.assertEqual((st.settings()["groq_api_key"], st.settings()["hours"]), ("gsk_secret", 24))


class Feeds(unittest.TestCase):
    RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{}</channel></rss>"""

    def fetch(self, feed, *titles):
        when = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        body = self.RSS.format("".join(f"<item><title>{t}</title><link>https://e.com/{n}</link><pubDate>{when}</pubDate></item>"
                                       for n, t in enumerate(titles)))
        with mock.patch.object(daily_brief, "load_bytes", return_value=body.encode()):
            return daily_brief.fetch_feed({"name": "F", "url": "x", **feed}, datetime.now(timezone.utc) - timedelta(days=1), 25)

    def test_only(self):
        items, err = self.fetch({"split_source": True, "only": r"\bbanks?\b"}, "Nepal banks cut lending rates - Khabarhub", "Karate team wins two medals - Khabarhub")
        self.assertEqual(([i.title for i in items], err), (["Nepal banks cut lending rates"], None))

    def test_a_search_without_results_is_no_fault(self):
        self.assertEqual(self.fetch({"split_source": True}), ([], None))
        self.assertEqual(self.fetch({}), ([], "feed had no entries"))

    def test_google_news_is_asked_again_after_a_refusal(self):
        busy, fine = mock.Mock(status_code=429), mock.Mock(status_code=200, content=b"ok")
        with mock.patch.object(daily_brief.requests, "get", side_effect=[busy, fine]), mock.patch.object(daily_brief.time, "sleep"):
            self.assertEqual(daily_brief.load_bytes("https://news.google.com/rss/x"), b"ok")

    def test_the_sources_file(self):
        d = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
        feeds = [f for e in d["editions"] for s in e["sections"] for f in s["feeds"]]
        self.assertEqual(len({f["name"] for f in feeds}), len(feeds))
        for f in feeds:
            if "only" in f:
                daily_brief.re.compile(f["only"])


class Prices(unittest.TestCase):
    def test_gold_without_daily_bars_still_gets_a_change(self):
        def get(url, params=None, **kw):
            before = {"5d": 90.0, "1d": 100.0}[params["range"]]
            return mock.Mock(json=lambda: {"chart": {"result": [{"meta": {"regularMarketPrice": 101.0, "chartPreviousClose": before}, "indicators": {"quote": [{}]}}]}})

        app._quote_cache.pop("TEST=F", None)
        with mock.patch.object(app.requests, "get", side_effect=get) as asked:
            got = app.fetch_markets([{"symbol": "TEST=F", "name": "Gold"}])[0]
            app.fetch_markets([{"symbol": "TEST=F", "name": "Gold"}])
        self.assertAlmostEqual(got["change"], 1.0)
        self.assertEqual(asked.call_count, 2)  # the second time comes from memory


class Scan(unittest.TestCase):
    def bars(self):
        d0 = date(2026, 1, 1)
        return [dict(t=d0 + timedelta(days=n), o=c, h=c * 1.01, l=c * 0.99, c=c, v=1e6, a=c) for n in range(260) for c in [100 + n * 0.1]]

    def scan(self, known, news=()):
        meta = {"longName": "Exxon Mobil Corporation", "instrumentType": "EQUITY"}
        with mock.patch.object(signals.Yahoo, "crumb", lambda y: "x"), \
                mock.patch.object(signals.Yahoo, "history", lambda y, s: (self.bars(), meta)), \
                mock.patch.object(signals.Yahoo, "news", lambda y, s, **k: [dict(title=t, tone="") for t in news]), \
                mock.patch.object(signals.Yahoo, "events", side_effect=lambda s: dict(earnings="2099-01-05", target=250.0, target_upside=1.0)) as ask:
            row = signals.scan({"A": ["XOM"]}, known=known)["rows"][0]
        return row, ask.call_count

    def test_earnings_and_targets_are_kept_for_three_days(self):
        known, today = {}, datetime.now(timezone.utc).date()
        row, asked = self.scan(known)
        self.assertEqual((asked, row["earnings"]), (1, "2099-01-05"))
        self.assertAlmostEqual(row["target_upside"], round((250 / row["price"] - 1) * 100, 1))
        self.assertEqual(self.scan(known)[1], 0)
        known["XOM"]["seen"] = (today - timedelta(days=3)).isoformat()
        self.assertEqual(self.scan(known)[1], 1)
        known["XOM"].update(seen=(today - timedelta(days=1)).isoformat(), earnings=(today + timedelta(days=4)).isoformat())
        self.assertEqual(self.scan(known)[1], 1)  # a date this near may still move
        self.assertFalse(signals.events_fresh("damaged", today))

    def test_only_headlines_about_the_company(self):
        row, _ = self.scan({}, ["Exxon expands in Guyana", "Best airline credit cards (2027)", "XOM stock rises", "3 stocks to buy: Exxon and more"])
        self.assertEqual([n["title"] for n in row["news"]], ["Exxon expands in Guyana", "XOM stock rises"])


if __name__ == "__main__":
    unittest.main()
