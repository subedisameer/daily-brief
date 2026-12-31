"""Which news matters: groups reports of the same event, tags them with your interests, filters noise and scores.

No AI: plain word matching and counting, so every position in the list can be explained:

    score = other outlets reporting it   (each one counts less than the one before; unknown publishers less still)
          + your interests               (the best match counts fully, further ones less; excerpt-only matches half)
          + a market-moving event        (impact_playbooks.json)
          + how fresh it is              (up to 2 points)
          - a question as a headline, or a single publisher we don't know
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from datetime import datetime

from daily_brief import Item, same_story, tokens

FUNDING_RE = re.compile(
    r"\b(?:raises?|raised|secures?|secured|bags|lands|closes|nabs|gets)\s+(?:an?\s+|its\s+)?(?:new\s+)?"
    r"((?:US)?[$€£₹]\s?[\d.,]+\s*(?:million|billion|mn|bn|[mbk])?|(?:rs\.?|inr|npr)\s?[\d.,]+\s*(?:crore|lakh|million|billion|cr)?)",
    re.I,
)
IMPACT_BOOST = 2.5  # market-moving events rank higher
# News searches return any site. These are known for their own reporting; so is every feed listed by name in sources.json.
KNOWN_PUBLISHERS = {p.lower() for p in (
    "Reuters", "Bloomberg", "Bloomberg.com", "AP News", "Associated Press", "The Associated Press", "AFP", "Financial Times",
    "WSJ", "The Wall Street Journal", "Barron's", "MarketWatch", "CNBC", "CNN", "BBC", "BBC News", "The Guardian",
    "The New York Times", "The Washington Post", "The Economist", "Politico", "politico.eu", "Axios", "NPR", "PBS", "CBS News",
    "NBC News", "ABC News", "Yahoo Finance", "Forbes", "Fortune", "Business Insider", "Time Magazine", "The Hill", "Foreign Policy",
    "Al Jazeera", "Nikkei Asia", "The Japan Times", "South China Morning Post", "The Straits Times", "CNA", "Euronews",
    "France 24", "DW", "DW.com", "Deutsche Welle", "Le Monde.fr", "Xinhua", "The Kathmandu Post", "Kathmandu Post", "myRepublica", "Khabarhub",
    "OnlineKhabar English News", "The Himalayan Times", "The Hindu",
    "Hindustan Times", "The Indian Express", "The Times of India", "The Economic Times", "Business Standard", "Mint", "livemint.com",
    "Moneycontrol", "Moneycontrol.com", "NDTV", "Dawn", "The Daily Star", "The Business Standard", "International Monetary Fund", "IMF",
    "World Bank", "World Bank Group", "OPEC", "VentureBeat", "TechCrunch", "Electronic Design", "The National", "Arab News",
    "Sky News", "The Times", "The Telegraph", "The Independent", "The Globe and Mail", "CBC", "ABC News (Australia)", "AFR",
    "Australian Financial Review", "The Sydney Morning Herald", "Anadolu Ajansı", "The Korea Herald", "Yonhap News Agency",
)}
# Words that many unrelated headlines share, so they can't show that two of them are about one event.
COMMON = {"year", "live", "update", "today", "report", "reportedly", "expect", "g20", "g7", "g-20", "g-7", "summit", "news", "world",
          "bank", "week", "day", "since", "best", "worst"}
YEAR_RE = re.compile(r"(?:19|20)\d\d")


def word_pattern(word: str) -> re.Pattern:
    flags = 0 if (word.isupper() and len(word) <= 5) else re.I  # "AI", "GDP": exact case only
    left = r"\b" if word[:1].isalnum() else ""
    right = r"\b" if word[-1:].isalnum() else ""
    return re.compile(left + re.escape(word) + right, flags)


def story_id(link: str) -> str:
    return hashlib.sha1(link.encode("utf-8")).hexdigest()[:14]


# ----------------------------------------------------------------------------
# The same event, reported by different outlets
# ----------------------------------------------------------------------------
IRREGULAR = {"stolen": "steal", "stole": "steal", "fell": "fall", "rose": "rise", "won": "win", "bought": "buy", "sold": "sell", "met": "meet"}


def stem(word: str) -> str:
    if word in IRREGULAR:
        return IRREGULAR[word]
    for ending in ("'s", "ing", "ies", "ers", "er", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[:-len(ending)] + ("y" if ending == "ies" else "")
    return word


def stems(text: str) -> set[str]:
    return {stem(w) for w in tokens(text) if not YEAR_RE.fullmatch(w)} - COMMON


def names(title: str) -> set[str]:
    return {stem(w.lower()) for w in re.findall(r"\b[A-Z][\w']*", title.replace("’", "'"))}


def share_a_name(a: set[str], b: set[str]) -> bool:
    """Also true when a headline names nobody. "Snap" and "Snapchat" are the same."""
    return not a or not b or bool(a & b) or any(
        min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)) for x in a for y in b)


def group_events(items: list[Item]) -> list[int]:
    """One number per item; items about the same event share it.

    Two items match when their headlines are nearly the same, or when they share at least three words and those are
    mostly the rare ones: "Fed", "hikes" and "minutes" in both say more than "company" and "market". The excerpts
    help to decide. "Apple earnings beat estimates" and "Nvidia earnings beat estimates" share no name, so they stay
    apart. Tuned on one real day of 420 stories. The old rule looked at the headlines of one section at a time, and
    left that day's Fed news in four places."""
    titles = [stems(i.title) for i in items]
    named = [names(i.title) for i in items]
    texts = [t | stems(i.summary[:300]) for t, i in zip(titles, items)]
    seen_in = Counter(w for t in texts for w in t)
    rare = {w: math.log((len(items) + 1) / (n + 0.5)) for w, n in seen_in.items()}

    def weight(words) -> float:
        return sum(rare[w] for w in words)

    title_w, text_w = [weight(t) for t in titles], [weight(t) for t in texts]
    parent = list(range(len(items)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_word: dict[str, list[int]] = defaultdict(list)
    for b, words in enumerate(titles):
        for a in {a for w in words for a in by_word[w]}:
            if root(a) == root(b):
                continue
            shared = titles[a] & titles[b]
            same = same_story(titles[a], titles[b])
            if not same and len(shared) >= 3 and min(title_w[a], title_w[b]) > 0:
                t = weight(shared) / min(title_w[a], title_w[b])
                s = weight(texts[a] & texts[b]) / math.sqrt(text_w[a] * text_w[b])
                same = t + s >= (0.64 if len(shared) >= 4 else 0.68) and t >= 0.38
            if same and share_a_name(named[a], named[b]):
                parent[root(b)] = root(a)
        for w in words:
            by_word[w].append(b)
    return [root(i) for i in range(len(items))]


# ----------------------------------------------------------------------------
# Tags, noise and score
# ----------------------------------------------------------------------------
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

    def news_tags(self, headline: str, excerpt: str) -> tuple[list[str], float]:
        """Tags and interest points for a story. A word counts for one interest only ("IMF" is in two), a match that is
        only in the excerpt counts half, and each further interest counts less than the one before."""
        used: set[str] = set()
        in_title, in_excerpt = [], []
        for label, weight, pats in sorted(self.groups, key=lambda g: -g[1]):
            for text, found, share in ((headline, in_title, 1.0), (excerpt, in_excerpt, 0.5)):
                words = {m.group(0).lower() for p in pats if (m := p.search(text))}
                if words:
                    found.append((label, weight * share if words - used else 0.0))
                    used |= words
                    break
        points = sorted((w for _, w in in_title + in_excerpt), reverse=True)
        boost = sum(w * k for w, k in zip(points, (1.0, 0.6, 0.35, 0.2)))
        return [label for label, _ in in_title or in_excerpt[:2]], boost

    def noise(self, title: str) -> str | None:
        for label, pat in self.muted:
            if pat.search(title):
                return label
        return None


def is_question(title: str) -> bool:
    return title.rstrip("'\"’” ").endswith("?")


def known(item: Item) -> bool:
    return not item.feed or item.source == item.feed or item.source.lower() in KNOWN_PUBLISHERS


def build_story(items: list[Item], section: str, edition: str, ranker: Ranker, now: datetime, hours: int, weights: dict,
                impact=None, everywhere: list[Item] | None = None) -> dict:
    """One card. `items` are this section's reports of the event, `everywhere` all sections' reports of it."""
    everywhere = everywhere or items
    muted = {i.link: ranker.noise(i.title) for i in items}
    # The headline shown: not a muted one, from a publisher we know, with the longest excerpt, newest first.
    lead = max(items, key=lambda i: (not muted[i.link], known(i), len(i.summary), i.published))
    by_source: dict[str, Item] = {lead.source: lead}
    for i in sorted(everywhere, key=lambda i: i.published, reverse=True):
        by_source.setdefault(i.source, i)
    also = [i for i in by_source.values() if i is not lead]
    others = sum(1.0 if known(i) else 0.4 for i in also)
    tags, boost = ranker.news_tags(" ".join([lead.title] + [i.title for i in also]), lead.summary)
    newest = max(i.published for i in everywhere)
    age_h = max(0.0, (now - newest).total_seconds() / 3600)
    score = (3.5 * math.log2(1 + others) + boost + max(weights.get(s, 0) for s in by_source)
             + 2.0 * max(0.0, 1 - age_h / max(hours, 1)))
    m = FUNDING_RE.search(lead.title)
    funding = m.group(1).strip() if m else None
    if funding and "Startups" not in tags:
        tags.append("Startups")
    # a question ("Will the Fed cut rates?") is not an event
    pid = impact.match(*[i.title for i in [lead, *also] if not is_question(i.title)]) if impact else None
    if pid:
        score += float(impact.by_id[pid].get("weight", IMPACT_BOOST))
    if is_question(lead.title):
        score -= 1.0  # the answer is usually "no", or not known yet
    if not any(known(i) for i in by_source.values()):
        score -= 2.0
    return {
        "id": story_id(lead.link),
        "title": lead.title,
        "link": lead.link,
        "source": lead.source,
        "summary": lead.summary,
        "published": newest.isoformat(),
        "outlets": len(by_source),
        "also": [{"source": i.source, "link": i.link} for i in also[:8]],
        "tags": tags,
        "funding": funding,
        "score": round(score, 2),
        "section": section,
        "edition": edition,
        "noise": muted[lead.link],
        "impact": pid,
    }


def rank_sections(raw_sections: list[dict], ranker: Ranker, now: datetime, hours: int, weights: dict, impact=None) -> list[dict]:
    """Every section's stories, best first. Each story also has `event` (the same number in every section that
    reports it) and `ids`, the ids of all its reports, so a story you hid or read stays so when its headline changes."""
    items = [(n, i) for n, sec in enumerate(raw_sections) for i in sec["items"]]
    events = group_events([i for _, i in items])
    everywhere: dict[int, list[Item]] = defaultdict(list)
    here: dict[tuple[int, int], list[Item]] = defaultdict(list)
    for (n, item), ev in zip(items, events):
        everywhere[ev].append(item)
        here[(n, ev)].append(item)
    out: list[list[dict]] = [[] for _ in raw_sections]
    for (n, ev), own in here.items():
        sec = raw_sections[n]
        story = build_story(own, sec["title"], sec["edition"], ranker, now, hours, weights, impact, everywhere[ev])
        out[n].append({**story, "event": ev, "ids": [story_id(i.link) for i in everywhere[ev]]})
    return [sorted(stories, key=lambda s: -s["score"]) for stories in out]
