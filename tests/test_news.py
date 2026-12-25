"""Story matching, ranking, noise filtering, feed reading and Telegram replies. No network needed."""
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

import telegram_commands as tc
from app import Brief, Ranker, Store
from daily_brief import Item, cluster_items, fetch_feed, same_story, tokens

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc)
SETTINGS = json.loads((ROOT / "app_settings.json").read_text(encoding="utf-8"))


def item(title, source="CNBC", hours_ago=1.0, summary=""):
    link = f"https://example.com/{source}/{title}".replace(" ", "-")
    return Item(title, link, summary, source, NOW - timedelta(hours=hours_ago))


@pytest.fixture
def ranker():
    return Ranker(SETTINGS)


@pytest.fixture
def ranked(tmp_path):
    """Rank sections of made-up stories exactly as the app does."""
    def run(sections):
        store = Store(tmp_path)
        brief = Brief(ROOT / "sources.json", store, tmp_path / "cache.json")
        brief.raw = {
            "fetched": NOW, "hours": 24, "feeds_ok": 1, "feeds_total": 1, "health": [], "timezone": "UTC",
            "editions": [{"id": "tech", "title": "Technology Brief"}], "weights": {},
            "sections": [{"edition": "tech", "title": t, "top": 10, "more": 8, "items": i} for t, i in sections],
        }
        return brief.ranked()
    return run


# --- matching the same story ---------------------------------------------------
def test_same_event_from_two_outlets_is_one_story():
    clusters = cluster_items([
        item("Federal Reserve cuts interest rates by quarter point", "CNBC"),
        item("Federal Reserve cuts interest rates again, signals pause", "BBC"),
    ])
    assert len(clusters) == 1
    assert set(clusters[0].sources) == {"CNBC", "BBC"}


@pytest.mark.parametrize("a, b", [
    ("Nvidia unveils new AI chip for data centers", "Nvidia shares fall after export ruling"),
    ("", "Federal Reserve cuts interest rates"),
])
def test_different_events_stay_separate(a, b):
    assert not same_story(tokens(a), tokens(b))


@pytest.mark.xfail(strict=True, reason="Known bug: similar headlines about different organisations are merged")
def test_two_central_banks_stay_separate():
    assert not same_story(tokens("Nepal Rastra Bank holds policy rate"), tokens("Bank of England holds policy rate"))


def test_one_outlet_repeating_itself_does_not_count_twice():
    title = "Federal Reserve cuts interest rates by quarter point"
    clusters = cluster_items([item(title), item(title + " today")])
    assert len(clusters) == 1
    assert clusters[0].sources == ["CNBC"]


# --- ranking and noise -----------------------------------------------------------
@pytest.mark.parametrize("title", [
    "The 12 best laptops for students",
    "Best phones of 2026",
    "Today's deals: headphones for less",
    "Holiday gift guide for engineers",
])
def test_noise_is_caught(ranker, title):
    assert ranker.noise(title)


@pytest.mark.parametrize("title", [
    "EU and India sign trade deal",
    "Central bank raises rates to best defend currency",
    "Nvidia reports record quarterly revenue",
])
def test_real_news_is_not_noise(ranker, title):
    assert ranker.noise(title) is None


def test_short_capital_words_need_exact_case(ranker):
    assert "AI" in ranker.tags("AI startup opens lab")[0]
    assert "AI" not in ranker.tags("Volunteers said the ai river flooded")[0]


def test_broken_mute_pattern_is_skipped():
    assert Ranker({"muted": ["re:(", "quiz"]}).noise("Weekend quiz") == "quiz"


def test_more_outlets_rank_higher_and_noise_moves_aside(ranked):
    data = ranked([("General Tech", [
        item("Local museum opens larger building downtown", "NPR"),
        item("Undersea cable repair ship reaches Atlantic site", "BBC", 5),
        item("Undersea cable repair ship reaches damaged Atlantic site", "CNBC", 5),
        item("The 12 best laptops for students", "Verge"),
    ])])
    assert data["top"][0]["outlets"] == 2
    assert [s["title"] for s in data["noise"]] == ["The 12 best laptops for students"]


def test_top_today_limits_each_section(ranked):
    words = ["apple harvest record", "glacier survey finished", "violin auction result",
             "tunnel drilling begins", "penguin colony counted"]
    data = ranked([("General Tech", [item(w) for w in words]), ("Geopolitics", [item(w + " abroad", "BBC") for w in
                   ["embassy reopening ceremony", "border bridge inspection", "treaty archive published"]])])
    count = [s["section"] for s in data["top"]].count
    assert count("General Tech") == 3
    assert count("Geopolitics") == 2


# --- reading feeds ------------------------------------------------------------------
def test_feed_keeps_only_recent_dated_items(tmp_path):
    def entry(title, when=None):
        date = f"<pubDate>{format_datetime(when)}</pubDate>" if when else ""
        return f"<item><title>{title}</title><link>https://example.com/{len(title)}</link>{date}</item>"

    feed = tmp_path / "feed.xml"
    feed.write_text('<rss version="2.0"><channel><title>t</title>' + entry("Fresh story - Reuters", NOW)
                    + entry("Old story here - Reuters", NOW - timedelta(days=3)) + entry("Undated") + "</channel></rss>",
                    encoding="utf-8")
    items, err = fetch_feed({"name": "News", "url": str(feed), "split_source": True}, NOW - timedelta(hours=24), 25)
    assert err is None
    assert [(i.title, i.source) for i in items] == [("Fresh story", "Reuters")]


def test_missing_feed_reports_an_error_instead_of_crashing(tmp_path):
    items, err = fetch_feed({"name": "Gone", "url": str(tmp_path / "none.xml")}, NOW, 25)
    assert items == []
    assert "FileNotFoundError" in err


def test_sources_are_complete_and_unique():
    config = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    feeds = [f for e in config["editions"] for s in e["sections"] for f in s["feeds"]]
    urls = [f["url"] for f in feeds]
    assert all(f["name"] and f["url"].startswith("https://") for f in feeds)
    assert len(urls) == len(set(urls))


# --- Telegram replies ------------------------------------------------------------------
def test_long_replies_split_without_losing_or_cutting_lines():
    lines = [f"• story number {n} " + "x" * 80 for n in range(200)]
    parts = tc.chunk(["\n".join(lines)])
    assert len(parts) > 1
    assert all(len(p) <= tc.LIMIT for p in parts)
    assert "\n".join(parts).split("\n") == lines


def test_headlines_cannot_break_telegram_formatting(ranked):
    data = ranked([("General Tech", [item("Startup <b>X</b> & Co raises $8.2M")])])
    reply = "\n".join(tc.replies_for("/top", data))
    assert "Startup &lt;b&gt;X&lt;/b&gt; &amp; Co" in reply
    assert "raised $8.2M" in reply


def test_strangers_get_no_answer(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "111, -222")
    sent = []
    monkeypatch.setattr(tc, "send", lambda token, chat, text: sent.append(chat) or True)
    assert tc.main(["--chat", "999", "--command", "/help"]) == 1
    assert sent == []
    assert tc.main(["--chat=-222", "--command", "/help@my_bot"]) == 0
    assert sent == ["-222"]
