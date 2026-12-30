#!/usr/bin/env python3
"""Daily picks: a few projects, tools, sites, AI models and videos worth your time, new every day.

Where they come from (free, no account or key):
  * GitHub: new projects gaining stars, in general and in finance, robotics, electronics, quantum...
  * Hacker News: what people built ("Show HN") and the YouTube videos the community rated highly
    (the idea behind HackerTube).
  * Hugging Face: AI models and apps that are trending now.
  * Product Hunt: today's product launches.

How they are chosen: popularity, your interests from Settings, the topics in today's news, the stories
you saved, and your "Useful" / "Not for me" votes. Every pick says why it is there. All of that is worked
out on this PC: the sites above only ever see the same fixed questions, never your interests or votes.

Every day is kept in picks.json (next to state.json), and a pick is never recommended twice.

Run:  python recommend.py            (print today's candidates without saving anything)
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from storage import write_text

UA = {"User-Agent": "daily-brief-app/2.0"}
PER_DAY, MORE = 8, 4
KEEP_DAYS = 1100  # about three years of history
RETRY = timedelta(minutes=30)

# GitHub topic -> how far back to look. Kept to a handful: GitHub allows 10 searches a minute without an account.
GITHUB_TOPICS = ["trading", "fintech", "robotics", "electronics", "quantum-computing", "cryptography", "self-hosted"]

# The interests in Settings are written for news. Tools use other words, so these are added per label
# (only while you still have that label in Settings).
TOOL_WORDS = {
    "Markets": ["trading", "trader", "quant", "backtest", "backtesting", "portfolio", "fintech", "investing", "options trading", "stock"],
    "Economy": ["economics", "economic data", "macroeconomic"],
    "Startups": ["founders", "saas", "side project"],
    "AI": ["agent", "agentic", "MCP", "model", "models", "neural", "machine learning", "deep learning", "codex", "copilot", "transformer", "transformers"],
    "Chips": ["arduino", "ESP32", "raspberry pi", "kicad", "firmware", "embedded", "risc-v", "circuit", "hardware"],
    "Robotics": ["ROS", "ROS2", "servo", "biped", "slam"],
    "Quantum": ["encrypted", "qiskit", "zero-knowledge", "cryptographic"],
    "Security": ["security", "pentest", "privacy"],
    "Physics & Math": ["simulation", "simulator", "math", "maths", "solver", "calculus", "geometry"],
}
NEWS_ONLY = {"Summits", "Earnings"}  # "takeover" or "summit" means something else in a tool's description
OTHER_MEANING = {"repo", "guidance", "liquidity"}  # a code repo is not a repo market
SHADY = re.compile(r"\b(crack(ed)?|keygen|warez|pirated?|uncensored|abliterated|nsfw|casino|betting|gambling|airdrops?|memecoins?|"
                   r"aimbot|cheats?|(face|head|body)[- ]?swap(ping|per)?|deepfakes?|undress|nudify|free (money|robux)|licen[cs]e bypass|undetect(ed|able)|anti-?detect(ion)?|account generator)\b", re.I)
APPLE = re.compile(r"\b(macos|mac os|mac app|apple silicon|for mac|iphone|ios|ipad|ipados)\b", re.I)
WINDOWS_OK = re.compile(r"\b(windows|win11|cross-platform|web|browser|linux|docker|android|python|self-hosted)\b", re.I)
OLD_NEWS = re.compile(r"\b(statement by|press conference|live ?stream|\(?live\)?$|livestream|breaking|testimony|hearing|state of the union|"
                      r"debate|launch(es)?|lands?|landing)\b", re.I)  # videos about a moment that has passed
KIND_CAPS = {"project": 3, "site": 3, "product": 2, "model": 1, "app": 1, "video": 2}


# ----------------------------------------------------------------------------
# Candidates
# ----------------------------------------------------------------------------
def canonical(link: str) -> str:
    """The same page always gives the same text, whichever source linked to it."""
    u = urlparse(link.strip())
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path = u.path.rstrip("/")
    q = {k: v[0] for k, v in parse_qs(u.query).items() if not k.startswith("utm_") and k not in ("ref", "source")}
    if host == "youtu.be":
        host, path, q = "youtube.com", "/watch", {"v": path.strip("/")}
    if host == "youtube.com" and "v" in q:
        q = {"v": q["v"]}
    if host == "github.com":
        path = path.lower()
    return host + path + ("?" + urlencode(sorted(q.items())) if q else "")


def pick_id(link: str) -> str:
    return "p" + hashlib.sha1(canonical(link).encode("utf-8")).hexdigest()[:14]


def candidate(kind: str, title: str, link: str, summary: str, source: str, stats: str, pop: float, published: str,
              extra: str = "", discuss: str = "") -> dict:
    """pop is 0 to 4. extra holds words used only for matching (topics), discuss a page with people's comments."""
    return {"id": pick_id(link), "kind": kind, "title": title.strip()[:140], "link": link, "summary": (summary or "").strip()[:300],
            "source": source, "stats": stats, "pop": round(pop, 2), "published": published, "extra": extra, "discuss": discuss}


def popularity(n: float, typical: float) -> float:
    """1.5 at a typical count for that site, a bit more for each doubling, at most 4."""
    return max(0.0, min(4.0, 1.5 + 0.5 * math.log2(max(n, 1) / typical)))


def unsuitable(text: str) -> bool:
    """Shady, Apple-only (this is a Windows app) or mostly not written in English."""
    if SHADY.search(text) or (APPLE.search(text) and not WINDOWS_OK.search(text)):
        return True
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(ord(c) > 0x24F for c in letters) / len(letters) > 0.1


def parse_github(repos: list[dict]) -> list[dict]:
    out = []
    for r in repos:
        stars, forks = r.get("stargazers_count") or 0, r.get("forks_count") or 0
        if not r.get("description") or r.get("archived") or r.get("fork"):
            continue
        if stars >= 200 and forks < stars * 0.015:
            continue  # thousands of stars that nobody uses are usually bought
        out.append(candidate("project", r["full_name"], r["html_url"], r["description"], "GitHub",
                             f"{stars:,} stars", popularity(stars, 1500), r["created_at"], extra=" ".join(r.get("topics") or []).replace("-", " ")))
    return out


def _hn_page(h: dict) -> str:
    return f"https://news.ycombinator.com/item?id={h['objectID']}"


def parse_show_hn(hits: list[dict]) -> list[dict]:
    out = []
    for h in hits:
        if not h.get("url"):
            continue
        text = re.sub(r"^show hn:\s*", "", h.get("title") or "", flags=re.I)
        parts = re.split(r"\s+[–—-]\s+|:\s+", text, maxsplit=1)
        title, summary = (parts[0], parts[1]) if len(parts) == 2 and len(parts[0]) <= 60 else (text, "")
        kind = "project" if canonical(h["url"]).startswith(("github.com/", "gitlab.com/", "codeberg.org/")) else "site"
        pts = h.get("points") or 0
        out.append(candidate(kind, title, h["url"], summary, "Hacker News", f"{pts:,} points, {h.get('num_comments') or 0} comments",
                             popularity(pts, 200), h["created_at"], discuss=_hn_page(h)))
    return out


def parse_videos(hits: list[dict]) -> list[dict]:
    out = []
    for h in hits:
        if not canonical(h.get("url") or "").startswith("youtube.com/watch") or OLD_NEWS.search(h.get("title") or ""):
            continue
        pts = h.get("points") or 0
        title = re.sub(r"\s*\[(video|audio)[^\]]*\]", "", h.get("title") or "", flags=re.I)
        out.append(candidate("video", title, h["url"], "", "YouTube, via Hacker News", f"{pts:,} points on Hacker News, shared in {h['created_at'][:4]}",
                             popularity(pts, 250), h["created_at"], discuss=_hn_page(h)))
    return out


def parse_hf(rows: list[dict], kind: str) -> list[dict]:
    out = []
    for r in rows:
        rid = r.get("id") or ""
        if "/" not in rid or r.get("private") or r.get("gated"):
            continue
        card = r.get("cardData") or {}
        task = (r.get("pipeline_tag") or "").replace("-", " ")
        likes = r.get("likes") or 0
        name = rid.split("/")[1]
        if kind == "model":
            link, text = f"https://huggingface.co/{rid}", f"Open AI model{' for ' + task if task else ''}, by {rid.split('/')[0]}"
            stats = f"{likes:,} likes, {r.get('downloads') or 0:,} downloads"
        else:
            link, text = f"https://huggingface.co/spaces/{rid}", card.get("short_description")
            if not text:
                continue  # nothing says what it does
            stats = f"{likes:,} likes"
            name = card.get("title") or name
        out.append(candidate(kind, name, link, text, "Hugging Face", stats, popularity(likes, 400),
                             r.get("createdAt") or "", extra="AI model"))
    return out


# ----------------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------------
def _get(url: str, **params):
    r = requests.get(url, params=params, headers=UA, timeout=20)
    r.raise_for_status()
    return r.json()


def from_github(now: datetime) -> list[dict]:
    def search(q: str, n: int) -> list[dict]:
        return _get("https://api.github.com/search/repositories", q=q, sort="stars", order="desc", per_page=n).get("items", [])

    recent, wider = (now - timedelta(days=30)).date(), (now - timedelta(days=180)).date()
    repos = search(f"created:>{recent} stars:>300", 100)  # if this one fails, GitHub counts as down
    for t in GITHUB_TOPICS:
        try:
            repos += search(f"topic:{t} created:>{wider} stars:>100", 40)
        except requests.RequestException:
            continue
    return parse_github(repos)


def _hn(now: datetime, days: int, points: int, **params) -> list[dict]:
    since = int((now - timedelta(days=days)).timestamp())
    return _get("https://hn.algolia.com/api/v1/search", numericFilters=f"created_at_i>{since},points>{points}",
                hitsPerPage=200, **params).get("hits", [])


def from_show_hn(now: datetime) -> list[dict]:
    return parse_show_hn(_hn(now, 45, 60, tags="show_hn"))


def from_videos(now: datetime) -> list[dict]:
    return parse_videos(_hn(now, 365 * 6, 120, tags="story", query="youtube.com", restrictSearchableAttributes="url"))


def from_hf_models(now: datetime) -> list[dict]:
    rows = _get("https://huggingface.co/api/models", sort="trendingScore", limit=60)
    oldest = (now - timedelta(days=270)).isoformat()  # well-known old models trend too, but they are not news to you
    return parse_hf([r for r in rows if (r.get("createdAt") or "") > oldest], "model")


def from_hf_apps(now: datetime) -> list[dict]:
    return parse_hf(_get("https://huggingface.co/api/spaces", sort="trendingScore", limit=40, full="true"), "app")


def from_product_hunt(now: datetime) -> list[dict]:
    from daily_brief import fetch_feed
    items, err = fetch_feed({"name": "Product Hunt", "url": "https://www.producthunt.com/feed"}, now - timedelta(days=4), 50)
    if err:
        raise RuntimeError(err)
    return [candidate("product", i.title, i.link, re.sub(r"\s*Discussion\s*\|\s*Link\s*$", "", i.summary), "Product Hunt",
                      "new launch", 2.2, i.published.isoformat()) for i in items]


def built_in() -> list[dict]:
    """Good places that never show up in a "new this week" list."""
    c = candidate("site", "HackerTube", "https://hackertube.org", "Andrej Karpathy's library of the YouTube videos that Hacker News "
                  "readers keep recommending, sorted by topic.", "Built in", "free", 3.0, "")
    return [{**c, "note": "A library of talks and lectures worth keeping"}]


SOURCES = {"GitHub": from_github, "Hacker News projects": from_show_hn, "Hacker News videos": from_videos,
           "Hugging Face models": from_hf_models, "Hugging Face apps": from_hf_apps, "Product Hunt": from_product_hunt}


def collect() -> tuple[list[dict], list[dict]]:
    """Every candidate from every source, and the sources that did not answer."""
    now, errors, out = datetime.now(timezone.utc), [], []

    def one(item):
        name, fn = item
        try:
            return name, fn(now), None
        except Exception as exc:  # one broken source must not cost you the day's picks
            return name, [], f"{type(exc).__name__}: {str(exc)[:90]}"

    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, got, err in pool.map(one, SOURCES.items()):
            out += got
            if err:
                errors.append({"feed": name, "error": err})
    return out + (built_in() if out else []), errors


# ----------------------------------------------------------------------------
# Choosing
# ----------------------------------------------------------------------------
def _words(text: str) -> set[str]:
    common = {"with", "from", "your", "that", "this", "open", "source", "free", "tool", "tools", "using", "into", "over", "will", "have"}
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower())} - common


def tag(text: str, ranker) -> tuple[dict[str, str], float]:
    """Your interest labels that fit, each with the word that matched, and their total weight."""
    found, weights = {}, {}
    for label, weight, pats in ranker.groups:
        if label in NEWS_ONLY:
            continue
        pats = pats + [re.compile(r"\b" + re.escape(w) + r"\b", 0 if w.isupper() else re.I) for w in TOOL_WORDS.get(label, [])]
        hit = next((m for p in pats for m in p.finditer(text) if m.group(0).lower() not in OTHER_MEANING), None)
        if hit:
            found[label], weights[label] = hit.group(0), weight
    found = dict(sorted(found.items(), key=lambda kv: -weights[kv[0]]))
    return found, min(sum(weights.values()), 5.0)


def choose(cands: list[dict], ranker, seen: set[str], feedback: dict, saved: list[dict], today_tags: list[str], n: int) -> list[dict]:
    """The n best new candidates, as a mix of kinds and topics, each with the reasons it was chosen."""
    likes: dict[str, float] = {}
    liked_words: set[str] = set()
    for f in feedback.values():
        for t in f.get("tags", []):
            likes[t] = likes.get(t, 0) + (1 if f["v"] == "up" else -1)
        if f["v"] == "up":
            liked_words |= _words(f.get("title", "") + " " + f.get("summary", ""))
    saved_tags: dict[str, int] = {}
    for s in saved:
        for t in s.get("tags") or []:
            saved_tags[t] = saved_tags.get(t, 0) + 1

    pool: dict[str, dict] = {}
    for c in cands:
        text = f"{c['title']} {c['summary']} {c['extra']}"
        if c["id"] in seen or unsuitable(f"{c['title']} {c['summary']}") or SHADY.search(c["extra"]) or ranker.noise(c["title"]):
            continue
        if c["id"] in pool:  # the same thing on two sites is a good sign
            first = pool[c["id"]]
            if c["source"] != first["source"] and "both" not in first:
                first.update(both=c["source"], score=first["score"] + 1.0, discuss=first["discuss"] or c["discuss"])
                first["why"].append(f"Popular on {first['source']} and {c['source']}")
            continue
        matched, weight = tag(text, ranker)
        tags = list(matched)
        why, score = [], c["pop"] + 0.6 * weight
        if c.get("note"):
            why.append(c["note"])
        if tags:
            why.append("Fits your interests: " + ", ".join(
                t if matched[t].lower() == t.lower() else f"{t} ({matched[t]})" for t in tags[:3]))
        hot = [t for t in tags if t in today_tags]
        if hot:
            score += 0.5
            why.append(f"{hot[0]} is a big topic in your news today")
        vote = max(-3.0, min(3.0, sum(likes.get(t, 0) for t in tags)))
        score += 0.7 * vote
        if vote > 0:
            why.append("You marked similar picks as useful")
        if any(t in saved_tags for t in tags):
            score += min(1.0, 0.25 * sum(saved_tags.get(t, 0) for t in tags))
            why.append("You saved stories on this topic")
        common = _words(text) & liked_words
        if len(common) >= 2:
            score += min(1.5, 0.3 * len(common))
        if not why:
            why.append("Outside your usual topics, but very popular right now")
        pool[c["id"]] = {**c, "tags": tags, "why": why, "score": score}

    picks, left = [], list(pool.values())
    kinds: dict[str, int] = {}
    topics: dict[str, int] = {}
    while left and len(picks) < n:
        def value(c):
            topic = c["tags"][0] if c["tags"] else ""
            over = kinds.get(c["kind"], 0) >= KIND_CAPS.get(c["kind"], 2)
            return c["score"] - 1.2 * topics.get(topic, 0) - 0.6 * kinds.get(c["kind"], 0) - (100 if over else 0)
        best = max(left, key=value)
        left.remove(best)
        kinds[best["kind"]] = kinds.get(best["kind"], 0) + 1
        topic = best["tags"][0] if best["tags"] else ""
        topics[topic] = topics.get(topic, 0) + 1
        picks.append({k: best[k] for k in ("id", "kind", "title", "link", "summary", "source", "stats", "published", "discuss", "tags", "why")})
    return picks


# ----------------------------------------------------------------------------
# History
# ----------------------------------------------------------------------------
class Recommender:
    """Today's picks, every earlier day, and your votes, kept in picks.json. Never part of the repository."""

    def __init__(self, folder: Path, collect=collect, today=None):
        self.path = folder / "picks.json"
        self.collect = collect
        self.today = today or (lambda: datetime.now().date())  # the PC's own day
        self.lock = threading.Lock()
        self.busy = False
        self.error = ""
        self.tried: datetime | None = None
        self.data = {"days": [], "feedback": {}, "opened": []}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or not all(isinstance(loaded.get(k, v), type(v)) for k, v in self.data.items()):
                    raise ValueError("not a picks file")
                self.data.update(loaded)
            except (OSError, ValueError):  # keep the damaged file: it may still hold the history
                try:
                    self.path.replace(folder / "picks.damaged.json")
                except OSError:
                    pass

    def _save(self) -> None:
        self.data["days"] = self.data["days"][-KEEP_DAYS:]
        write_text(self.path, json.dumps(self.data, ensure_ascii=False))

    def _day(self) -> dict | None:
        days = self.data["days"]
        return days[-1] if days and days[-1]["date"] == self.today().isoformat() else None

    def due(self) -> bool:
        if self.busy or self._day():
            return False
        return self.tried is None or not self.error or datetime.now(timezone.utc) - self.tried > RETRY

    def build(self, ranker, saved: list[dict], today_tags: list[str], more: bool = False) -> None:
        """Choose today's picks (once a day), or add a few more to them."""
        with self.lock:
            if self.busy or (self._day() and not more):
                return
            self.busy, self.tried = True, datetime.now(timezone.utc)
        try:
            cands, errors = self.collect()
            with self.lock:
                seen = {p["id"] for d in self.data["days"] for p in d["picks"]}
                picks = choose(cands, ranker, seen, self.data["feedback"], saved, today_tags, MORE if more else PER_DAY)
                if not picks:
                    down = ", ".join(e["feed"] for e in errors)
                    self.error = f"These sources did not answer: {down}." if down else "Nothing new was found."
                    return
                day = self._day()
                if day:
                    day["picks"] += picks
                else:
                    self.data["days"].append({"date": self.today().isoformat(), "made": self.tried.isoformat(), "picks": picks,
                                              "missing": [e["feed"] for e in errors]})
                self.error = ""
                self._save()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.busy = False

    def run(self, ranker, saved: list[dict], today_tags: list[str], more: bool = False) -> None:
        threading.Thread(target=self.build, args=(ranker, saved, today_tags, more), daemon=True).start()

    def act(self, pid: str, action: str) -> None:
        with self.lock:
            pick = next((p for d in self.data["days"] for p in d["picks"] if p["id"] == pid), None)
            if not pick:
                raise ValueError("That pick is not in your history.")
            if action in ("up", "down"):
                self.data["feedback"][pid] = {"v": action, "tags": pick["tags"], "title": pick["title"], "summary": pick["summary"]}
            elif action == "clear":
                self.data["feedback"].pop(pid, None)
            elif action == "opened":
                if pid not in self.data["opened"]:
                    self.data["opened"].append(pid)
            else:
                raise ValueError(f"unknown action {action}")
            self._save()

    def view(self) -> dict:
        """Newest day first, each pick with your vote and whether you opened it."""
        with self.lock:
            votes, opened = self.data["feedback"], set(self.data["opened"])
            days = [{**d, "picks": [{**p, "vote": votes.get(p["id"], {}).get("v"), "opened": p["id"] in opened} for p in d["picks"]]}
                    for d in reversed(self.data["days"])]
        return {"busy": self.busy, "error": self.error, "today": self.today().isoformat(), "days": days}


def main() -> int:
    from app import HERE, Ranker
    ranker = Ranker(json.loads((HERE / "app_settings.json").read_text(encoding="utf-8")))
    cands, errors = collect()
    for p in choose(cands, ranker, set(), {}, [], [], PER_DAY):
        print(f"[{p['kind']}] {p['title']} ({p['source']}, {p['stats']})\n    {p['summary']}\n    {p['link']}\n    Why: {'; '.join(p['why'])}")
    print(f"\n{len(cands)} candidates." + "".join(f"\nNo answer from {e['feed']}: {e['error']}" for e in errors))
    return 0


if __name__ == "__main__":
    sys.exit(main())
