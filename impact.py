"""What happens next: matches market-moving headlines to playbooks of what usually follows.

The playbooks live in impact_playbooks.json: for an event such as "Bank of Japan raises
interest rates" they list what is likely to happen next, what is less likely, which
markets to watch (with the direction they usually move) and how it touches Nepal and
South Asia. They are general patterns from past events, not forecasts, and the app
always says so.

No AI is needed. If Ollama runs on the PC, the app can also write an explanation of a
single story (labelled as AI, and given the playbook so it stays grounded).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

PUBLIC = ("id", "title", "us", "likely", "unlikely", "watch", "south_asia", "precedent")


class Impact:
    def __init__(self, path: Path):
        self.path = path
        self.mtime = 0.0
        self.playbooks: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.disclaimer = ""
        self.us_markets: list[dict] = []
        self.compiled: list[tuple[dict, list[re.Pattern], list[re.Pattern]]] = []
        self.reload()

    def reload(self) -> None:
        """Load (or re-load after an edit) the playbooks file; a broken file keeps the old ones."""
        try:
            mtime = self.path.stat().st_mtime
            if mtime == self.mtime:
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        compiled = []
        for pb in data.get("playbooks", []):
            try:
                when = [re.compile(p, re.I) for p in pb.get("when", [])]
                unless = [re.compile(p, re.I) for p in pb.get("unless", [])]
            except re.error:
                continue  # one bad pattern skips that playbook only
            if when:
                compiled.append((pb, when, unless))
        self.mtime = mtime
        self.disclaimer = data.get("disclaimer", "")
        self.us_markets = data.get("us_markets", [])
        self.compiled = compiled
        self.playbooks = [pb for pb, _, _ in compiled]
        self.by_id = {pb["id"]: pb for pb in self.playbooks}

    def match(self, *titles: str) -> str | None:
        """Id of the first playbook whose patterns fit one of the headlines, else None."""
        for title in titles:
            if not title:
                continue
            for pb, when, unless in self.compiled:
                if all(p.search(title) for p in when) and not any(p.search(title) for p in unless):
                    return pb["id"]
        return None

    def public(self, pid: str) -> dict | None:
        pb = self.by_id.get(pid)
        return {k: pb.get(k) for k in PUBLIC} if pb else None

    def symbols(self, ids) -> list[dict]:
        """The markets worth checking for these playbooks, each listed once."""
        out, seen = [], set()
        for m in self.us_markets if ids else []:
            seen.add(m["symbol"])
            out.append({"symbol": m["symbol"], "name": m["name"], "suffix": m.get("suffix", "")})
        for pid in ids:
            for w in (self.by_id.get(pid) or {}).get("watch", []):
                if w["symbol"] not in seen:
                    seen.add(w["symbol"])
                    out.append({"symbol": w["symbol"], "name": w["name"], "suffix": w.get("suffix", "")})
        return out


def verdict(expect: str, change: float | None) -> str:
    """Compare today's move with the usual direction: as-expected, opposite, flat or unknown."""
    if change is None:
        return "unknown"
    if abs(change) < 0.15:
        return "flat"
    if expect not in ("up", "down"):
        return "moved"
    return "as-expected" if (change > 0) == (expect == "up") else "opposite"


def ai_prompt(story: dict, playbook: dict | None) -> str:
    """Prompt for the optional local-AI explanation of one story."""
    lines = [
        "You explain financial and world news to a busy reader in Nepal who follows money markets, "
        "finance, business and technology. Write in plain, simple English.",
        "",
        f"Headline: {story.get('title', '')}",
        f"Source: {story.get('source', '')}",
        f"Excerpt: {story.get('summary') or '(none)'}",
    ]
    if playbook:
        lines += ["", f"What usually follows this kind of event ({playbook['title']}), from past episodes:"]
        us = playbook.get("us") or {}
        if us.get("note"):
            lines.append(f"- US market: {us['note']}")
        lines += [f"- US stocks likely to gain: {x}" for x in us.get("gain", [])]
        lines += [f"- US stocks likely to lose: {x}" for x in us.get("lose", [])]
        lines += [f"- likely: {x}" for x in playbook.get("likely", [])]
        lines += [f"- less likely: {x}" for x in playbook.get("unlikely", [])]
        if playbook.get("south_asia"):
            lines.append(f"- Nepal and South Asia: {playbook['south_asia']}")
    lines += [
        "",
        "Write exactly these five parts, each starting with its label on its own line:",
        "WHAT HAPPENED: one or two sentences, only from the headline and excerpt.",
        "US MARKET: 2 or 3 short bullets starting with '- ' on the likely effect on US stocks (S&P 500, Nasdaq, "
        "Dow), Treasury yields and the dollar, naming the US sectors and big US companies most affected.",
        "LIKELY NEXT: 3 short bullets starting with '- ' on what is likely to follow and for whom.",
        "LESS LIKELY: 2 short bullets starting with '- '.",
        "NEPAL AND SOUTH ASIA: one sentence on any effect on Nepal or South Asia, or say it is small.",
        "Do not invent numbers, dates, names or quotes that are not given above. "
        "If the news is not about markets or the economy, say its likely effects are small.",
    ]
    return "\n".join(lines)
