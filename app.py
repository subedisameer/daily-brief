#!/usr/bin/env python3
"""Daily Brief desktop app.

Opens a window with the last 24 hours of news from the feeds in sources.json,
ranked so that the stories that matter to you come first:

  * Top today: the most important stories across all three briefs.
  * Stories covered by several independent outlets rank higher.
  * Your interests (rates, markets, AI, chips...) raise a story's rank and show as tags.
  * Noise (deals, reviews, quizzes, gift guides...) is moved to a "Filtered out" tab,
    never deleted, so you can check that nothing important was hidden.
  * Read stories fade, you can save stories for later, and hide ones you don't want.
  * A strip of market prices (S&P 500, Nifty, gold, oil, 10-year yield, bitcoin...).
  * Signals: EMA trend and timing signals, headlines and earnings dates for your own
    watchlists (signals.py). Scans itself after every US close; can also send to Telegram.
  * Buy ideas: the strongest stock of each watchlist, with chart formations as timing hints (buy_ideas.py).
  * My portfolio: the news that matters for your holdings, and after each US close a short-term and a
    long-term view of each one with the risks of the whole mix (portfolio_daily.py).
  * Daily picks: new projects, tools, sites, AI models and videos chosen for you every day,
    with your full history (recommend.py).
  * What it means: market-moving events (a rate hike, an oil shock, new tariffs...) get a
    "What happens next" panel: what usually follows, what is less likely, which markets to
    watch with today's live moves, and the effect on Nepal and South Asia (impact_playbooks.json).
  * A NEW mark on stories that arrived since you last looked, and a failing source keeps
    showing its last good headlines instead of disappearing.
  * Optional AI (ai.py): a 5-bullet summary and "Explain with AI" for any story, written by
    Groq with your own free key (pasted in Settings, kept only on this PC) or by Ollama on
    your PC. Only when you press the button; clearly labelled; headlines are never rewritten.

Run:  python app.py            (opens the window)
      python app.py --widget    (opens the small desktop widget instead)
      python app.py --no-window (just serves http://127.0.0.1:8765)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

# Installed builds (PyInstaller) unpack the data files into sys._MEIPASS.
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))
from daily_brief import Item, cluster_items, fetch_feed, same_story, tokens  # noqa: E402
import ai  # noqa: E402
import buy_ideas  # noqa: E402
import portfolio_daily  # noqa: E402
import recommend  # noqa: E402
import signals  # noqa: E402
import winutil  # noqa: E402
from impact import Impact, ai_prompt, verdict  # noqa: E402
from storage import write_text  # noqa: E402

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) daily-brief-app/2.0"
LOCAL = ai.LOCAL  # for addresses on this PC only: never goes through a proxy
# Written into the installed app by packaging/build.ps1.
VERSION = (HERE / "version.txt").read_text(encoding="utf-8").strip() if (HERE / "version.txt").exists() else "development copy"
OFFLINE_RETRY = timedelta(minutes=2)
# What "Restore defaults" in the Settings window resets. Watchlist, Telegram and alert settings have their own window, and the Groq key stays.
SETTINGS_WINDOW = ("interests", "muted", "hours", "refresh_minutes", "ai_model", "groq_model", "markets")
FUNDING_RE = re.compile(
    r"\b(?:raises?|raised|secures?|secured|bags|lands|closes|nabs|gets)\s+(?:an?\s+|its\s+)?(?:new\s+)?"
    r"((?:US)?[$€£₹]\s?[\d.,]+\s*(?:million|billion|mn|bn|[mbk])?|(?:rs\.?|inr|npr)\s?[\d.,]+\s*(?:crore|lakh|million|billion|cr)?)",
    re.I,
)


# ----------------------------------------------------------------------------
# Settings and saved state
# ----------------------------------------------------------------------------
def data_dir(override: str | None) -> Path:
    if override:
        d = Path(override)
    elif os.environ.get("APPDATA"):
        d = Path(os.environ["APPDATA"]) / "DailyBrief"
    else:
        d = Path.home() / ".daily-brief"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Store:
    """Read, saved and hidden stories plus your own settings, kept in state.json."""

    def __init__(self, folder: Path):
        self.path = folder / "state.json"
        self.lock = threading.Lock()
        self.defaults = json.loads((HERE / "app_settings.json").read_text(encoding="utf-8"))
        self.state = {"read": [], "hidden": [], "saved": {}, "settings": {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("not a settings file")
                self.state.update({k: v for k, v in loaded.items() if k not in self.state or isinstance(v, type(self.state[k]))})
            except (OSError, ValueError):  # start fresh, but keep the damaged file: it may still hold saved stories
                try:
                    self.path.replace(folder / "state.damaged.json")
                except OSError:
                    pass

    def settings(self) -> dict:
        merged = dict(self.defaults)
        merged.update(self.state.get("settings") or {})
        merged.pop("_help", None)
        return merged

    def save(self) -> None:
        self.state["read"] = self.state["read"][-5000:]
        self.state["hidden"] = self.state["hidden"][-5000:]
        write_text(self.path, json.dumps(self.state, ensure_ascii=False))

    def apply(self, action: str, body: dict) -> None:
        with self.lock:
            s = self.state
            ids = body.get("ids") or ([body["id"]] if body.get("id") else [])
            if action == "read":
                s["read"].extend(i for i in ids if i not in s["read"])
            elif action == "unread":
                s["read"] = [i for i in s["read"] if i not in ids]
            elif action == "hide":
                s["hidden"].extend(i for i in ids if i not in s["hidden"])
            elif action == "unhide":
                s["hidden"] = [i for i in s["hidden"] if i not in ids]
            elif action == "save" and (body.get("story") or {}).get("id"):
                st = body["story"]
                s["saved"][st["id"]] = {k: st.get(k) for k in ("id", "title", "link", "source", "summary", "published", "tags", "edition", "impact")}
            elif action == "unsave":
                for i in ids:
                    s["saved"].pop(i, None)
            elif action == "settings":
                new = body.get("settings") or {}
                allowed = {"interests", "muted", "refresh_minutes", "hours", "ai_model", "groq_model", "markets", "signals_time",
                           "signals_telegram_token", "signals_telegram_chat", "signals_telegram_on", "portfolio_list",
                           "jumps_min_pct", "jumps_min_price", "jumps_min_volume", "jumps_notify", "portfolio_notify"}
                s["settings"].update({k: v for k, v in new.items() if k in allowed})
                if "groq_api_key" in new:  # "" removes it; the key is kept only in this PC's state.json
                    key = str(new["groq_api_key"] or "").strip()
                    if key:
                        s["settings"]["groq_api_key"] = key
                    else:
                        s["settings"].pop("groq_api_key", None)
            elif action == "reset_settings":
                for k in SETTINGS_WINDOW:
                    s["settings"].pop(k, None)
            else:
                raise ValueError(f"unknown action {action}")
            self.save()


# ----------------------------------------------------------------------------
# Scoring, tags and noise filter
# ----------------------------------------------------------------------------
def word_pattern(word: str) -> re.Pattern:
    flags = 0 if (word.isupper() and len(word) <= 5) else re.I  # "AI", "GDP": exact case only
    left = r"\b" if word[:1].isalnum() else ""
    right = r"\b" if word[-1:].isalnum() else ""
    return re.compile(left + re.escape(word) + right, flags)


class Ranker:
    def __init__(self, settings: dict):
        self.groups = []
        for g in settings.get("interests", []):
            pats = [word_pattern(w) for w in g.get("words", []) if w.strip()]
            try:
                weight = float(g.get("weight", 1))
            except (TypeError, ValueError):
                weight = 1.0  # a mistyped weight must not stop the whole brief
            self.groups.append((g.get("label", "?"), weight, pats))
        self.muted = []
        for m in settings.get("muted", []):
            m = m.strip()
            if not m:
                continue
            try:
                if m.startswith("re:"):
                    self.muted.append((m[3:], re.compile(m[3:], re.I)))
                else:
                    self.muted.append((m, re.compile(word_pattern(m).pattern, re.I)))
            except re.error:
                continue  # a broken pattern typed in Settings is skipped, not fatal

    def tags(self, text: str) -> tuple[list[str], float]:
        found, boost = [], 0.0
        for label, weight, pats in self.groups:
            if any(p.search(text) for p in pats):
                found.append(label)
                boost += weight
        return found, min(boost, 6.0)

    def noise(self, title: str) -> str | None:
        for label, pat in self.muted:
            if pat.search(title):
                return label
        return None


def story_id(link: str) -> str:
    return hashlib.sha1(link.encode("utf-8")).hexdigest()[:14]


IMPACT_BOOST = 2.5  # market-moving events rank higher


def build_story(cl, section: str, edition: str, ranker: Ranker, now: datetime, hours: int, weights: dict,
                impact: Impact | None = None) -> dict:
    lead = cl.lead
    text = " ".join([lead.title, lead.summary] + [i.title for i in cl.items])
    tags, boost = ranker.tags(text)
    outlets = len(cl.sources)
    age_h = max(0.0, (now - cl.newest).total_seconds() / 3600)
    source_w = max(weights.get(s, 0) for s in cl.sources)
    score = 3.0 * (outlets - 1) + boost + source_w + 2.0 * max(0.0, 1 - age_h / max(hours, 1))
    m = FUNDING_RE.search(lead.title)
    funding = m.group(1).strip() if m else None
    if funding and "Startups" not in tags:
        tags.append("Startups")
    pid = impact.match(lead.title, *[i.title for i in cl.items if i is not lead]) if impact else None
    if pid:
        score += float(impact.by_id[pid].get("weight", IMPACT_BOOST))
    return {
        "id": story_id(lead.link),
        "title": lead.title,
        "link": lead.link,
        "source": lead.source,
        "summary": lead.summary,
        "published": cl.newest.isoformat(),
        "outlets": outlets,
        "also": [{"source": i.source, "link": i.link} for i in cl.items if i is not lead],
        "tags": tags,
        "funding": funding,
        "score": round(score, 2),
        "section": section,
        "edition": edition,
        "noise": ranker.noise(lead.title),
        "impact": pid,
    }


# ----------------------------------------------------------------------------
# Fetching the brief
# ----------------------------------------------------------------------------
class Brief:
    def __init__(self, config_path: Path, store: Store, cache_path: Path):
        self.config_path = config_path
        self.store = store
        self.cache_path = cache_path
        self.lock = threading.Lock()
        self.busy = False
        self.failed_at: datetime | None = None  # last refresh that got no answer from any source
        self.raw: dict | None = None  # fetched items, so settings changes re-rank without refetching
        self.impact = Impact(HERE / "impact_playbooks.json")
        if cache_path.exists():
            try:
                self.raw = self._raw_from_json(json.loads(cache_path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError):
                self.raw = None

    # --- cache (de)serialisation
    @staticmethod
    def _raw_to_json(raw: dict) -> dict:
        out = dict(raw)
        out["sections"] = [
            {**s, "items": [{**i.__dict__, "published": i.published.isoformat()} for i in s["items"]]}
            for s in raw["sections"]
        ]
        out["fetched"] = raw["fetched"].isoformat()
        return out

    @staticmethod
    def _raw_from_json(d: dict) -> dict:
        d["fetched"] = datetime.fromisoformat(d["fetched"])
        for s in d["sections"]:
            s["items"] = [Item(i["title"], i["link"], i["summary"], i["source"], datetime.fromisoformat(i["published"]),
                               i.get("feed", ""))
                          for i in s["items"]]
        return d

    def fetch(self, hours: int) -> None:
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=hours)
        per_feed = config.get("max_per_feed", 25)
        jobs = []
        for ed in config["editions"]:
            for sec in ed["sections"]:
                for feed in sec["feeds"]:
                    jobs.append((ed, sec, feed))

        def one(job):
            feed = job[2]
            try:
                return fetch_feed(feed, since, feed.get("max_items", per_feed))
            except Exception as exc:  # one odd feed must not cost you all the others
                return [], f"{type(exc).__name__}: {str(exc)[:90]}"

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(one, jobs))

        # A source that fails this time keeps its last good headlines (still inside the time window),
        # so a rate limit or a blip doesn't make its news vanish.
        with self.lock:
            prev = self.raw
        earlier: dict[str, list[Item]] = {}
        for s in (prev or {}).get("sections", []):
            for it in s["items"]:
                if it.feed and it.published >= since:
                    earlier.setdefault(it.feed, []).append(it)

        sections, health, ok = [], [], 0
        seen: set[str] = set()
        by_sec: dict[tuple[str, str], list[Item]] = {}
        for (ed, sec, feed), (items, err) in zip(jobs, results):
            key = (ed["id"], sec["title"])
            by_sec.setdefault(key, [])
            if err:
                kept = earlier.get(feed["name"], [])
                health.append({"feed": feed["name"], "error": err, "kept": len(kept)})
                items = kept
            else:
                ok += 1
            for it in items:
                if it.link not in seen:
                    seen.add(it.link)
                    by_sec[key].append(it)
        for ed in config["editions"]:
            for sec in ed["sections"]:
                sections.append({
                    "edition": ed["id"], "title": sec["title"],
                    "top": sec.get("top_stories", config.get("top_stories", 10)),
                    "more": sec.get("more_headlines", config.get("more_headlines", 8)),
                    "items": by_sec[(ed["id"], sec["title"])],
                })
        weights = {f["name"]: f.get("weight", 0) for ed in config["editions"]
                   for sec in ed["sections"] for f in sec["feeds"]}
        raw = {
            "fetched": now, "hours": hours, "feeds_ok": ok, "feeds_total": len(jobs), "health": health,
            "timezone": config.get("timezone", "UTC"),
            "editions": [{"id": e["id"], "title": e["title"]} for e in config["editions"]],
            "sections": sections, "weights": weights,
        }
        with self.lock:
            self.failed_at = None if ok else now
            if not ok and self.raw and any(s["items"] for s in self.raw["sections"]):
                # No connection: keep the last headlines on screen, and say that no source answered.
                self.raw = {**self.raw, "feeds_ok": 0, "feeds_total": len(jobs), "health": health}
                return
            self.raw = raw
        if not ok:
            return
        try:
            write_text(self.cache_path, json.dumps(self._raw_to_json(raw), ensure_ascii=False))
        except OSError:
            pass

    def due(self, minutes: int, hours: int) -> bool:
        """Time to fetch again? After a refresh that reached nothing (no internet yet), every 2 minutes."""
        now = datetime.now(timezone.utc)
        if self.failed_at:
            return now - self.failed_at >= OFFLINE_RETRY
        return self.raw is None or self.raw.get("hours") != hours or now - self.raw["fetched"] > timedelta(minutes=minutes)

    def refresh(self, hours: int, wait: bool) -> None:
        with self.lock:
            if self.busy:
                start = False
            else:
                self.busy = start = True
        if start:
            def run():
                try:
                    self.fetch(hours)
                except Exception as exc:  # keep the app alive whatever a feed does
                    self.failed_at = datetime.now(timezone.utc)
                    print(f"Refresh failed: {exc}", file=sys.stderr)
                finally:
                    with self.lock:
                        self.busy = False
            t = threading.Thread(target=run, daemon=True)
            t.start()
            if wait:
                t.join()

    def ranked(self) -> dict:
        with self.lock:
            raw = self.raw
        if raw is None:
            return {"empty": True, "busy": self.busy}
        settings = self.store.settings()
        ranker = Ranker(settings)
        self.impact.reload()  # picks up edits to impact_playbooks.json without a restart
        now = datetime.now(timezone.utc)
        hours = raw["hours"]
        state = self.store.state
        hidden = set(state["hidden"])
        sections, noise, everything = [], [], []
        for sec in raw["sections"]:
            stories = [build_story(cl, sec["title"], sec["edition"], ranker, raw["fetched"], hours, raw["weights"],
                                   self.impact)
                       for cl in cluster_items(sec["items"])]
            keep = []
            for s in stories:
                if s["id"] in hidden:
                    continue
                (noise if s["noise"] else keep).append(s)
            keep.sort(key=lambda s: -s["score"])
            sections.append({"edition": sec["edition"], "title": sec["title"], "top": sec["top"],
                             "more": sec["more"], "stories": keep[: sec["top"] + sec["more"]]})
            everything.extend(keep)

        # Top today: the highest-ranked stories overall, at most 3 per section (and 2 for geopolitics),
        # so a busy section cannot crowd out the rest.
        # The same event can sit in two briefs (a Fed decision in Business and in Economy): show it once.
        top, per_sec, picked = [], {}, []
        for s in sorted(everything, key=lambda s: -s["score"]):
            cap = 2 if "geopolit" in s["section"].lower() else 3
            if per_sec.get(s["section"], 0) >= cap:
                continue
            toks = tokens(s["title"])
            if any(same_story(toks, t) for t in picked):
                continue
            picked.append(toks)
            per_sec[s["section"]] = per_sec.get(s["section"], 0) + 1
            top.append(s)
            if len(top) >= 12:
                break

        # What it means: the market-moving events of the day, each once, most important first.
        # Two headlines about the same kind of event (two BOJ-hike stories) show once: the higher-ranked.
        events, ev_seen = [], set()
        for s in sorted(everything, key=lambda s: -s["score"]):
            if not s["impact"] or s["impact"] in ev_seen:
                continue
            ev_seen.add(s["impact"])
            events.append(s)
            if len(events) >= 12:
                break
        used = {s["impact"] for s in everything + noise if s["impact"]}
        playbooks = {pid: self.impact.public(pid) for pid in used}
        return {
            "empty": False, "busy": self.busy,
            "events": events, "playbooks": playbooks, "disclaimer": self.impact.disclaimer,
            "us_markets": self.impact.us_markets,
            "fetched": raw["fetched"].isoformat(), "age_minutes": int((now - raw["fetched"]).total_seconds() // 60),
            "hours": hours, "feeds_ok": raw["feeds_ok"], "feeds_total": raw["feeds_total"], "health": raw["health"],
            "timezone": raw["timezone"], "editions": raw["editions"], "sections": sections, "top": top,
            "noise": noise, "read": state["read"][-3000:], "saved": list(state["saved"].values()),
        }


# ----------------------------------------------------------------------------
# Markets (Yahoo Finance public chart data; no key needed)
# ----------------------------------------------------------------------------
_quote_cache: dict[str, tuple[float, dict]] = {}  # symbol -> (time, quote), kept 10 minutes


def price_and_change(res: dict) -> tuple[float, float | None]:
    """The latest price and the day's change in percent, from Yahoo's chart data. Futures such as gold and oil
    often come without daily bars, and today's bar can still be empty."""
    meta = res["meta"]
    closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    known = [c for c in closes if c is not None]
    price = meta.get("regularMarketPrice") or known[-1]
    if isinstance(meta.get("regularMarketChangePercent"), (int, float)):
        return price, meta["regularMarketChangePercent"]
    stamps = res.get("timestamp") or []
    trading = closes and closes[-1] is None and stamps and (meta.get("regularMarketTime") or 0) >= stamps[-1]
    before = known if trading else known[:-1]
    return price, (price / before[-1] - 1) * 100 if before and before[-1] else None


def fetch_markets(symbols: list[dict]) -> list[dict]:
    def one(m: dict) -> dict:
        hit = _quote_cache.get(m["symbol"])
        if hit and time.time() - hit[0] < 600:
            return {**hit[1], "name": m["name"], "suffix": m.get("suffix", "")}
        out = {"name": m["name"], "symbol": m["symbol"], "suffix": m.get("suffix", "")}
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{m['symbol']}",
                             params={"range": "5d", "interval": "1d"}, headers={"User-Agent": UA}, timeout=10)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            price, change = price_and_change(res)
            out.update(price=price, change=change)
            _quote_cache[m["symbol"]] = (time.time(), out)
        except Exception as exc:
            out["error"] = type(exc).__name__
        return out

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, symbols))


def impact_markets(impact: Impact, ids: list[str]) -> dict:
    """Today's move of every market the given playbooks watch, judged against the usual direction."""
    quotes = {q["symbol"]: q for q in fetch_markets(impact.symbols(ids))}
    core = {m["symbol"] for m in impact.us_markets}
    out = {}
    for pid in ids:
        pb = impact.by_id.get(pid) or {}
        expect = (pb.get("us") or {}).get("expect", {})
        us = []
        for m in impact.us_markets:  # the US market first: S&P 500, Nasdaq, Dow, 10-year yield, dollar
            q = quotes.get(m["symbol"], {})
            e = expect.get(m["key"], "either")
            us.append({**m, "expect": e, "price": q.get("price"), "change": q.get("change"),
                       "verdict": verdict(e, q.get("change"))})
        watch = []
        for w in pb.get("watch", []):
            if w["symbol"] in core:
                continue  # already in the US rows
            q = quotes.get(w["symbol"], {})
            watch.append({**w, "price": q.get("price"), "change": q.get("change"),
                          "verdict": verdict(w.get("expect", "either"), q.get("change"))})
        out[pid] = {"us": us, "watch": watch}
    return out


# ----------------------------------------------------------------------------
# Local web server (127.0.0.1 only)
# ----------------------------------------------------------------------------
heartbeat = [time.time()]  # last time the window checked in


def signals_status(sig: "signals.SignalStore", store: Store) -> dict:
    s = store.settings()
    return {"busy": sig.busy, "progress": list(sig.progress), "error": sig.error, "lists": sig.lists,
            "lists_text": signals.lists_to_text(sig.lists), "result": sig.result,
            "time": s.get("signals_time", ""), "telegram_on": bool(s.get("signals_telegram_on")),
            "telegram_chat": s.get("signals_telegram_chat", ""), "has_token": bool(s.get("signals_telegram_token"))}


def signals_after_scan(store: Store, sig: "signals.SignalStore", ideas: "buy_ideas.BuyIdeas | None" = None, telegram: bool = True):
    """Runs after each scan: updates the buy ideas, and sends the short report to Telegram when that is switched on."""
    def after(res: dict) -> None:
        s = store.settings()
        if ideas is not None:
            try:
                ideas.update(res, sig.lists, sig.portfolio_list(str(s.get("portfolio_list") or "")))
            except Exception as exc:
                print(f"Buy ideas failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        if telegram and s.get("signals_telegram_on") and s.get("signals_telegram_token") and s.get("signals_telegram_chat"):
            try:
                signals.send_telegram(s["signals_telegram_token"], s["signals_telegram_chat"], signals.text_report(res))
            except Exception as exc:
                print(f"Telegram send failed: {type(exc).__name__}")  # the full text can hold the bot token
    return after


def jumps_alert(store: Store):
    """Pops up a Windows notification (and a Telegram message, if set up) for new green 25%+ jumps."""
    def alert(rows: list[dict]) -> None:
        s = store.settings()
        if s.get("jumps_notify", True) is False:
            return
        top = sorted(rows, key=lambda r: -r["change"])
        title = f"{len(rows)} stock{'s' if len(rows) > 1 else ''} up {int(float(s.get('jumps_min_pct') or 25))}%+ on a green candle"
        body = ", ".join(f"{r['ticker']} +{r['change']:.0f}%" + (" (yours)" if r.get("lists") else "") for r in top[:6])
        signals.notify_windows(title, body + ". Open Daily Brief, Big jumps.")
        if s.get("signals_telegram_on") and s.get("signals_telegram_token") and s.get("signals_telegram_chat"):
            lines = [title] + [f"- {r['ticker']} +{r['change']:.1f}% at {r['price']:.2f} (open {r['open']:.2f}), "
                               f"{(r['rel_volume'] or 0):.1f}x volume, {r['name']}" for r in top[:15]]
            try:
                signals.send_telegram(s["signals_telegram_token"], s["signals_telegram_chat"], "\n".join(lines))
            except Exception as exc:
                print(f"Telegram send failed: {type(exc).__name__}")  # the full text can hold the bot token
    return alert


def portfolio_alert(store: Store):
    """One Windows notification per US trading day with the portfolio's day and what needs a look."""
    def alert(res: dict) -> None:
        if store.settings().get("portfolio_notify", True) is not False:
            title, body = portfolio_daily.notification(res)
            signals.notify_windows(title, body)
    return alert


def daily_portfolio(daily: "portfolio_daily.DailyPortfolio", sig: "signals.SignalStore", store: Store, force: bool = False) -> None:
    """Runs the daily analysis when it is due. It waits for the holdings' headlines, which have their own check."""
    name = sig.portfolio_list(str(store.settings().get("portfolio_list") or ""))
    tickers = list(sig.lists.get(name, []))
    if not force:
        if not daily.due(tickers) or sig.folio is None or sig.folio_busy or sig.folio.get("tickers") != tickers:
            return
    news = {r["ticker"]: r.get("news") or [] for r in (sig.folio or {}).get("rows", [])}
    daily.run(tickers, after=portfolio_alert(store), news=news)


def pick_today(rec: "recommend.Recommender", brief: Brief, store: Store, more: bool = False) -> None:
    """Chooses the daily picks from your interests, saved stories, votes and the topics in today's news."""
    counts: dict[str, int] = {}
    for s in brief.ranked().get("top", []):
        for t in s["tags"]:
            counts[t] = counts.get(t, 0) + 1
    hot = [t for t in sorted(counts, key=lambda t: -counts[t]) if counts[t] >= 2][:3]
    rec.run(Ranker(store.settings()), list(store.state["saved"].values()), hot, more=more)


def make_handler(brief: Brief, store: Store, port: int, on_quit, on_show=None, sig: "signals.SignalStore | None" = None,
                 rec: "recommend.Recommender | None" = None, daily: "portfolio_daily.DailyPortfolio | None" = None,
                 ideas: "buy_ideas.BuyIdeas | None" = None):
    ui = HERE / "app_ui.html"
    widget = HERE / "widget.html"
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _guard(self) -> bool:
            # Only this app may talk to the server: stops other websites (DNS rebinding, cross-site posts).
            if self.headers.get("Host") not in allowed_hosts:
                self._send(403, {"error": "forbidden"})
                return False
            if self.command == "POST" and self.headers.get("X-Daily-Brief") != "1":
                self._send(403, {"error": "forbidden"})
                return False
            return True

        def do_GET(self):
            if not self._guard():
                return
            try:
                self._get()
            except ConnectionError:
                pass  # the window closed before the answer was ready
            except Exception as exc:
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

        def _get(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path == "/":
                self._send(200, ui.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/widget":
                self._send(200, widget.read_bytes(), "text/html; charset=utf-8")
            elif url.path in ("/icon.png", "/favicon.ico"):
                f = HERE / ("assets/icon.png" if url.path == "/icon.png" else "icon.ico")
                if f.exists():
                    self._send(200, f.read_bytes(), "image/png" if f.suffix == ".png" else "image/x-icon")
                else:
                    self._send(404, {"error": "not found"})
            elif url.path == "/api/ping":
                heartbeat[0] = time.time()
                self._send(200, {"ok": True, "app": "daily-brief", "version": VERSION})
            elif url.path == "/api/brief":
                self._send(200, brief.ranked())
            elif url.path == "/api/markets":
                self._send(200, fetch_markets(store.settings().get("markets", [])))
            elif url.path == "/api/impact/markets":
                ids = [i for i in (q.get("ids", [""])[0]).split(",") if i in brief.impact.by_id][:12]
                self._send(200, impact_markets(brief.impact, ids))
            elif url.path == "/api/settings":
                out = store.settings()
                key = out.pop("groq_api_key", "")
                out["groq_key_set"] = bool(key)  # the key itself never leaves the server
                out["groq_key_hint"] = f"…{key[-4:]}" if len(key) > 8 else ""
                self._send(200, out)
            elif url.path == "/api/picks" and rec is not None:
                self._send(200, rec.view())
            elif url.path == "/api/ideas" and ideas is not None and sig is not None:
                self._send(200, ideas.view(sig))
            elif url.path == "/api/signals" and sig is not None:
                self._send(200, signals_status(sig, store))
            elif url.path == "/api/jumps" and sig is not None:
                s = store.settings()
                sig.run_jumps(s, force=bool(q.get("refresh")), alert=jumps_alert(store))
                self._send(200, {"busy": sig.jumps_busy, "result": sig.jumps, "market_open": signals.us_market_open(),
                                 "min_pct": float(s.get("jumps_min_pct") or 25), "notify": s.get("jumps_notify", True) is not False})
            elif url.path == "/api/portfolio" and sig is not None:
                chosen = str(store.settings().get("portfolio_list") or "")
                if q.get("refresh"):
                    sig.run_portfolio(chosen)
                else:
                    sig.run_portfolio(chosen, max_age_min=30)  # fresh enough? keep the last check
                self._send(200, {"busy": sig.folio_busy, "list": sig.portfolio_list(chosen), "lists": list(sig.lists),
                                 "result": sig.folio})
            elif url.path == "/api/portfolio/daily" and daily is not None and sig is not None:
                s = store.settings()
                daily_portfolio(daily, sig, store, force=bool(q.get("refresh")))
                name = sig.portfolio_list(str(s.get("portfolio_list") or ""))
                self._send(200, {**daily.view(sig.lists.get(name, [])), "notify": s.get("portfolio_notify", True) is not False})
            elif url.path == "/api/ai/status":
                self._send(200, ai.status(store.settings()))
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._guard():
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            path = urlparse(self.path).path
            try:
                if path == "/api/refresh":
                    hours = int(body.get("hours") or store.settings().get("hours", 24))
                    brief.refresh(max(1, min(hours, 168)), wait=bool(body.get("wait")))
                    self._send(200, {"ok": True, "busy": brief.busy})
                elif path == "/api/state":
                    store.apply(body.get("action", ""), body)
                    self._send(200, {"ok": True})
                elif path == "/api/picks/act" and rec is not None:
                    rec.act(str(body.get("id", "")), str(body.get("action", "")))
                    self._send(200, {"ok": True})
                elif path == "/api/picks/more" and rec is not None:
                    pick_today(rec, brief, store, more=True)
                    self._send(200, {"ok": True})
                elif path == "/api/open":
                    link = str(body.get("url", ""))
                    if link.startswith(("http://", "https://")):
                        webbrowser.open(link)
                    self._send(200, {"ok": True})
                elif path == "/api/ai/summary":
                    stories = (body.get("stories") or [])[:15]
                    text, label = ai.generate(ai.summary_prompt(stories), store.settings())
                    self._send(200, {"model": label, "text": text})
                elif path == "/api/ai/impact":
                    story = body.get("story") or {}
                    playbook = brief.impact.by_id.get(str(story.get("impact") or ""))
                    text, label = ai.generate(ai_prompt(story, playbook), store.settings())
                    self._send(200, {"model": label, "text": text})
                elif path == "/api/signals/lists" and sig is not None:
                    text = str(body.get("text", ""))
                    if len(text) > 200_000:
                        raise ValueError("That list is too long.")
                    sig.save_lists(signals.parse_lists(text))
                    self._send(200, signals_status(sig, store))
                elif path == "/api/portfolio/positions" and daily is not None and sig is not None:
                    text = str(body.get("text", ""))
                    if len(text) > 100_000:
                        raise ValueError("That list is too long.")
                    found = [t for t in daily.save_positions(text) if t != portfolio_daily.CASH]
                    # A holding with a size belongs in the portfolio list, which the news and the analysis follow.
                    name = sig.portfolio_list(str(store.settings().get("portfolio_list") or "")) or "Portfolio"
                    have = sig.lists.get(name, [])
                    if any(t not in have for t in found):
                        sig.save_lists({**sig.lists, name: have + [t for t in found if t not in have]})
                        sig.run_portfolio(name)
                    self._send(200, {"ok": True})
                elif path == "/api/signals/scan" and sig is not None:
                    if not sig.lists:
                        raise ValueError("Add a watchlist first.")
                    sig.run(after=signals_after_scan(store, sig, ideas))
                    self._send(200, signals_status(sig, store))
                elif path == "/api/signals/telegram-test":
                    s = store.settings()
                    if not (s.get("signals_telegram_token") and s.get("signals_telegram_chat")):
                        raise ValueError("Save a bot token and chat id first.")
                    text = signals.text_report(sig.result) if sig and sig.result else "Daily Brief signals: Telegram works."
                    try:
                        signals.send_telegram(s["signals_telegram_token"], s["signals_telegram_chat"], text)
                    except RuntimeError as exc:
                        raise ValueError(str(exc))
                    self._send(200, {"ok": True})
                elif path == "/api/show":
                    if on_show:
                        on_show(str(body.get("view") or "app"))
                    self._send(200, {"ok": True})
                elif path == "/api/quit":
                    self._send(200, {"ok": True})
                    threading.Thread(target=on_quit, daemon=True).start()
                else:
                    self._send(404, {"error": "not found"})
            except ai.AIError as exc:
                self._send(400, {"error": str(exc)})
            except ValueError as exc:
                self._send(400, {"error": str(exc)})
            except requests.RequestException as exc:
                self._send(502, {"error": f"{type(exc).__name__}"})
            except ConnectionError:
                pass  # the window closed before the answer was ready
            except Exception as exc:  # for example a full disk: say so instead of dropping the connection
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


# ----------------------------------------------------------------------------
# Window
# ----------------------------------------------------------------------------
def find_app_browser() -> str | None:
    """Edge (on every Windows 10/11 PC) or Chrome can show a page as a plain app window."""
    candidates = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                           Path(base) / "Google/Chrome/Application/chrome.exe"]
    for c in candidates:
        if c.exists():
            return str(c)
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


WIDGET_SIZE = (380, 600)
windows: list[subprocess.Popen] = []  # the windows this copy opened (they use the app's own browser profiles)


def close_windows(grace: float = 3) -> None:
    """After Quit: a window normally closes itself. Close what is left, such as the widget, which can't work
    without the app."""
    end = time.monotonic() + grace
    while time.monotonic() < end and any(w.poll() is None for w in windows):
        time.sleep(0.1)
    for w in windows:
        if w.poll() is None:
            w.terminate()


def window_profile(folder: Path, widget: bool) -> Path:
    return folder / ("widget-window" if widget else "window")  # one each, so both keep their own size


def open_window(url: str, folder: Path, widget: bool = False) -> subprocess.Popen | None:
    exe = find_app_browser()
    if not exe:
        webbrowser.open(url)
        return None
    profile = window_profile(folder, widget)
    if winutil.bring_to_front(profile):
        return None
    size = WIDGET_SIZE if widget else (1320, 880)
    # This window only ever shows the app's own page on this PC, so it runs without any proxy, extension
    # (VPN extensions included) or account sync. Your normal browser windows and their settings are not touched.
    proc = subprocess.Popen([exe, f"--app={url}", f"--window-size={size[0]},{size[1]}", f"--user-data-dir={profile}",
                             "--no-first-run", "--no-default-browser-check", "--no-proxy-server", "--disable-extensions",
                             "--disable-sync", "--hide-crash-restore-bubble"])
    windows.append(proc)
    if widget:  # a small window in the top-right corner of the main screen
        threading.Thread(target=winutil.place_in_corner, args=(profile, WIDGET_SIZE), daemon=True).start()
    return proc


def already_running(port: int) -> bool:
    try:
        return LOCAL.get(f"http://127.0.0.1:{port}/api/ping", timeout=1).json().get("app") == "daily-brief"
    except Exception:
        return False


class Server(ThreadingHTTPServer):
    # On Windows "reuse" lets two programs share one port, and the window then talks to either of them.
    allow_reuse_address = os.name != "nt"


def open_port(port: int) -> tuple[int, Server | None]:
    """The port of the copy that is already running (and None), or a free port and a new server on it."""
    for p in range(port, port + 10):
        if already_running(p):
            return p, None
        try:
            return p, Server(("127.0.0.1", p), None)
        except OSError:
            continue  # another program has this port
    raise SystemExit(f"Ports {port} to {port + 9} are all in use by other programs.")


def wait_until_idle(stop: threading.Event, limit: int, step: float = 5) -> None:
    """Returns once the window hasn't checked in for `limit` seconds. Only counts time the PC is awake, so
    waking it from sleep doesn't look like a closed window."""
    seen, idle = heartbeat[0], 0.0
    while not stop.is_set() and idle < limit:
        stop.wait(step)
        if heartbeat[0] != seen:
            seen, idle = heartbeat[0], 0.0
        else:
            idle += step


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Daily Brief desktop app")
    ap.add_argument("--config", default=str(HERE / "sources.json"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--data", help="folder for saved state (default %%APPDATA%%\\DailyBrief)")
    ap.add_argument("--no-window", action="store_true", help="only run the server")
    ap.add_argument("--widget", action="store_true", help="open the small desktop widget instead of the full window")
    args = ap.parse_args(argv)

    folder = data_dir(args.data)
    store = Store(folder)
    port = args.port or int(store.settings().get("port", 8765))
    port, server = open_port(port)
    base = f"http://127.0.0.1:{port}/"
    url = base + "widget" if args.widget else base
    if server is None:
        open_window(url, folder, widget=args.widget)
        return 0

    brief = Brief(Path(args.config), store, folder / "cache.json")
    stop = threading.Event()

    def quit_app():
        stop.set()
        server.shutdown()

    def show(view: str) -> None:
        open_window(base + "widget" if view == "widget" else base, folder, widget=view == "widget")

    sig = signals.SignalStore(folder)
    rec = recommend.Recommender(folder)
    daily = portfolio_daily.DailyPortfolio(folder)
    ideas = buy_ideas.BuyIdeas(folder)
    sig.each = ideas.collect
    server.RequestHandlerClass = make_handler(brief, store, port, quit_app, show, sig, rec, daily, ideas)

    # Fetch now if the cache is missing or old, then again every refresh_minutes.
    def scheduler():
        def news():
            s = store.settings()
            hours, minutes = int(s.get("hours", 24)), int(s.get("refresh_minutes", 60))
            if brief.due(minutes, hours):
                brief.refresh(hours, wait=True)

        def scan():
            if sig.due(str(store.settings().get("signals_time") or "")):
                sig.run(after=signals_after_scan(store, sig, ideas))
            elif ideas.result is None and sig.tried is None:  # first start of a version with buy ideas: don't wait for the next close
                sig.run(after=signals_after_scan(store, sig, ideas, telegram=False))

        def holdings():
            s = store.settings()
            sig.run_portfolio(str(s.get("portfolio_list") or ""), max_age_min=int(s.get("refresh_minutes", 60)))

        def portfolio_analysis():
            daily_portfolio(daily, sig, store)

        def big_jumps():
            sig.run_jumps(store.settings(), alert=jumps_alert(store))

        def picks():
            if rec.due():
                pick_today(rec, brief, store)

        while not stop.is_set():
            for job in (news, scan, holdings, portfolio_analysis, big_jumps, picks):
                try:
                    job()
                except Exception as exc:  # one failing job must not stop the others, or tomorrow's updates
                    print(f"{job.__name__} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            stop.wait(60)

    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Daily Brief running at {url}  (close the window or press Ctrl+C to stop)")

    if not args.no_window:
        for widget in (False, True):  # windows left over from a copy that was stopped, for example by an update
            winutil.close(window_profile(folder, widget))
    proc = None if args.no_window else open_window(url, folder, widget=args.widget)
    try:
        if proc is not None:
            while proc.poll() is None and not stop.is_set():
                stop.wait(1)
            # The window closed, or Quit was pressed. Some browsers hand the window to another process and
            # exit at once, so without a Quit only stop once the page has also stopped checking in.
            wait_until_idle(stop, 90)
            quit_pressed = stop.is_set()
            quit_app()
            if quit_pressed:
                close_windows()
        elif args.no_window:
            while not stop.is_set():
                stop.wait(1)
        else:  # opened in a normal browser tab: stop a while after the tab is closed
            wait_until_idle(stop, 300)
            quit_app()
    except KeyboardInterrupt:
        quit_app()
    return 0


if __name__ == "__main__":
    code = main()
    for stream in (sys.stdout, sys.stderr):
        if stream:  # the installed app has none
            stream.flush()
    os._exit(code)  # really stop: a scan still running would keep the app alive in the background for minutes
