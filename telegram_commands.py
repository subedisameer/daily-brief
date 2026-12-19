#!/usr/bin/env python3
"""Answer a Telegram command such as /brief with the latest news headlines and links.

How it fits together:
  Telegram -> Cloudflare Worker (worker/worker.js, answers within a second, checks the chat)
           -> starts the GitHub workflow .github/workflows/commands.yml with the chat and command
           -> this script fetches the past 24 hours of news (same sources, ranking and noise
              filter as the desktop app) and replies in the chat. About a minute in all.

Commands:  /brief (top stories, what they mean, then every brief)  /top  /impact  /tech  /business
           /economy  /events  /economist  /help
Market-moving events (a rate hike, an oil shock, new tariffs...) come with what usually happens
next, from impact_playbooks.json: general patterns from past events, clearly labelled.
If the GROQ_API_KEY secret is set, /impact also adds a short, labelled AI note to the top events.
Only chats listed in TELEGRAM_CHAT_ID (comma-separated) get an answer.

Usage:  python telegram_commands.py --chat 123456789 --command /brief
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = "https://api.telegram.org/bot{token}/{method}"
LIMIT = 3900  # Telegram allows 4096 characters per message

HELP = (
    "<b>Daily Brief commands</b>\n"
    "/brief: top stories, what they mean, then every brief\n"
    "/top: the most important stories only\n"
    "/impact: today's market-moving events and what usually happens next\n"
    "/tech: technology (AI, chips, robotics, IT)\n"
    "/business: business, finance and startups\n"
    "/economy: economy, world events and a short geopolitics section\n"
    "/events: G20, G7, IMF, World Bank and other big summits\n"
    "/economist: The Economist and Economic Times\n\n"
    "Answers arrive in about a minute and cover the past 24 hours."
)
EDITION_FOR = {"/tech": "tech", "/business": "business-startups", "/economy": "economy-world"}
SECTION_FOR = {"/events": "Global events", "/economist": "The Economist"}  # section title starts with
KNOWN = {"/brief", "/top", "/impact", "/help", "/start", *EDITION_FOR, *SECTION_FOR}


def call(token: str, method: str, params: dict) -> dict:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:  # keep Telegram's reason, never the URL (it holds the token)
        try:
            return json.loads(exc.read())
        except ValueError:
            return {"ok": False, "description": f"HTTP {exc.code}"}
    except urllib.error.URLError as exc:
        return {"ok": False, "description": type(exc).__name__}


def allowed_chats() -> set[str]:
    return {c.strip() for c in (os.environ.get("TELEGRAM_CHAT_ID") or "").split(",") if c.strip()}


# ----------------------------------------------------------------------------
# Building the replies
# ----------------------------------------------------------------------------
def h(text: str) -> str:
    return html.escape(text or "", quote=False)


def line(s: dict) -> str:
    who = f"{s['outlets']} outlets" if s["outlets"] > 1 else s["source"]
    extra = f", raised {s['funding']}" if s.get("funding") else ""
    mark = "⚡ " if s.get("impact") else ""
    return f'• {mark}<a href="{html.escape(s["link"], quote=True)}">{h(s["title"])}</a> ({h(who)}{h(extra)})'


def chunk(blocks: list[str]) -> list[str]:
    """Join blocks into messages under Telegram's size limit, never splitting a line."""
    out, cur = [], ""
    for block in blocks:
        for ln in block.split("\n"):
            if len(cur) + len(ln) + 1 > LIMIT and cur:
                out.append(cur)
                cur = ""
            cur = f"{cur}\n{ln}" if cur else ln
    if cur:
        out.append(cur)
    return out


def top_block(data: dict) -> str:
    rows = [line(s) for s in data["top"]]
    return "<b>★ Top today</b>\n" + ("\n".join(rows) if rows else "Nothing yet.")


def live_moves(data: dict) -> dict:
    """Today's move of the markets each event's playbook watches; empty if prices can't be fetched."""
    try:
        from app import impact_markets
        from impact import Impact

        ids = [s["impact"] for s in data.get("events") or []]
        return impact_markets(Impact(HERE / "impact_playbooks.json"), ids)
    except Exception as exc:  # prices are a bonus: never let them stop the reply
        print(f"Market prices unavailable: {exc}", file=sys.stderr)
        return {}


def ai_takes(data: dict, limit: int = 3) -> dict:
    """With a GROQ_API_KEY secret: a short, labelled AI note per top event, keyed by story id."""
    try:
        import ai
    except Exception:
        return {}
    key = ai.groq_key()
    if not key:
        return {}
    out = {}
    for s in (data.get("events") or [])[:limit]:
        pb = (data.get("playbooks") or {}).get(s["impact"]) or {}
        prompt = (
            "In 2 or 3 short sentences of plain English, say what this specific news most likely means next for "
            "the US stock market (name the US sectors or big US companies most affected), then for markets "
            "elsewhere. Use only the headline, excerpt and pattern below; do not invent numbers, dates or quotes.\n\n"
            f"Headline: {s['title']}\nExcerpt: {s.get('summary') or '(none)'}\n"
            f"Usual pattern ({pb.get('title', '')}): {(pb.get('us') or {}).get('note', '')} "
            + " ".join(pb.get("likely", []))
        )
        try:
            out[s["id"]] = ai.THINK_RE.sub("", ai.groq_chat(key, os.environ.get("GROQ_MODEL") or ai.GROQ_MODEL,
                                                           prompt, timeout=40)).strip()
        except Exception as exc:  # AI is a bonus: never let it stop the reply
            print(f"AI note skipped: {exc}", file=sys.stderr)
            break
    return out


MARK = {"as-expected": " ✓ as usual", "opposite": " ✗ other way so far", "flat": " (flat)"}


def move_line(w: dict) -> str:
    usual = {"up": "usually ↑", "down": "usually ↓"}.get(w.get("expect"), "either way")
    today = ""
    if w.get("change") is not None:
        today = f", today {'▲' if w['change'] >= 0 else '▼'}{abs(w['change']):.2f}%{MARK.get(w.get('verdict'), '')}"
    return f"  {h(w['name'])} ({usual}{today})"


def impact_block(data: dict, full: bool = False, moves: dict | None = None, notes: dict | None = None) -> str:
    """What it means: each market-moving event with what usually follows. full=True for /impact."""
    events = data.get("events") or []
    if not events:
        return ("<b>⚡ What it means</b>\nNo big market-moving events (rate decisions, oil shocks, tariffs, "
                "wars, crashes...) in the past day." if full else "")
    parts = ["<b>⚡ What it means</b>"]
    for s in events[: 8 if full else 3]:
        pb = (data.get("playbooks") or {}).get(s["impact"])
        if not pb:
            continue
        parts.append("")
        parts.append(f'<a href="{html.escape(s["link"], quote=True)}">{h(s["title"])}</a>')
        parts.append(f"<i>Pattern: {h(pb['title'])}</i>")
        us = pb.get("us") or {}
        live = (moves or {}).get(pb["id"]) or {}
        # The US market first
        if us.get("note"):
            parts.append(f"🇺🇸 <b>US market:</b> {h(us['note'])}")
        if (notes or {}).get(s["id"]):
            parts.append(f"🤖 <i>AI take (Groq, can be wrong):</i> {h(notes[s['id']])}")
        if full:
            rows = live.get("us") or [{**m, "expect": (us.get("expect") or {}).get(m["key"], "either")}
                                      for m in data.get("us_markets") or []]
            parts += [move_line(w) for w in rows]
        n = None if full else 2
        if us.get("gain"):
            parts.append("📈 Likely to gain: " + h("; ".join(us["gain"][:n])))
        if us.get("lose"):
            parts.append("📉 Likely to lose: " + h("; ".join(us["lose"][:n])))
        # Then the wider picture
        parts += [f"▲ Likely: {h(x)}" for x in pb.get("likely", [])[: 4 if full else 1]]
        parts += [f"▽ Less likely: {h(x)}" for x in pb.get("unlikely", [])[: 2 if full else 1]]
        if full:
            core = {m["symbol"] for m in data.get("us_markets") or []}
            other = live.get("watch") or [w for w in pb.get("watch", []) if w["symbol"] not in core]
            if other:
                parts.append("Other markets:")
                parts += [move_line(w) for w in other]
            if pb.get("south_asia"):
                parts.append(f"Nepal &amp; South Asia: {h(pb['south_asia'])}")
            if pb.get("precedent"):
                parts.append(f"Last time: {h(pb['precedent'])}")
    parts.append("")
    parts.append(f"<i>{h(data.get('disclaimer') or '')}</i>")
    return "\n".join(parts)


def edition_block(data: dict, edition_id: str, short: bool = False) -> str:
    """short=True (used by /brief) lists each section's main stories only, not its extra headlines."""
    title = next((e["title"] for e in data["editions"] if e["id"] == edition_id), edition_id)
    parts = [f"<b>{h(title.replace(' Brief', ''))}</b>"]
    for sec in data["sections"]:
        if sec["edition"] != edition_id:
            continue
        parts.append(f"\n<i>{h(sec['title'])}</i>")
        stories = sec["stories"][: sec["top"]] if short else sec["stories"]
        parts += [line(s) for s in stories] or ["Nothing in the past 24 hours."]
    return "\n".join(parts)


def section_block(data: dict, prefix: str) -> str:
    parts = []
    for sec in data["sections"]:
        if sec["title"].startswith(prefix):
            parts.append(f"<b>{h(sec['title'])}</b>")
            parts += [line(s) for s in sec["stories"]] or ["Nothing in the past 24 hours."]
    return "\n".join(parts) or "That section isn't in sources.json."


def replies_for(word: str, data: dict) -> list[str]:
    head = (f"<b>Daily Brief</b> · past {data['hours']} hours · "
            f"{data['feeds_ok']}/{data['feeds_total']} sources responded")
    if word == "/top":
        return chunk([head, top_block(data)] + ([impact_block(data)] if data.get("events") else []))
    if word == "/impact":
        return chunk([head, impact_block(data, full=True, moves=live_moves(data), notes=ai_takes(data))])
    if word in SECTION_FOR:
        return chunk([head, section_block(data, SECTION_FOR[word])])
    if word in EDITION_FOR:
        return chunk([head, edition_block(data, EDITION_FOR[word])])
    blocks = [head, top_block(data)]
    if data.get("events"):
        blocks += ["", impact_block(data)]
    for e in data["editions"]:
        blocks.append("")
        blocks.append(edition_block(data, e["id"], short=True))
    return chunk(blocks)


def load_news(hours: int) -> dict:
    from app import Brief, Store  # needs the packages in requirements.txt

    folder = Path(tempfile.mkdtemp(prefix="brief-"))
    store = Store(folder)
    brief = Brief(HERE / "sources.json", store, folder / "cache.json")
    brief.fetch(hours)
    return brief.ranked()


def send(token: str, chat: str, text: str) -> bool:
    res = call(token, "sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                                      "disable_web_page_preview": "true"})
    if not res.get("ok"):
        print(f"Reply to {chat} failed: {res.get('description')}", file=sys.stderr)
    return bool(res.get("ok"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Answer one Telegram command with the latest news.")
    ap.add_argument("--chat", required=True, help="chat id to answer")
    ap.add_argument("--command", default="/brief")
    ap.add_argument("--hours", type=int, default=24)
    args = ap.parse_args(argv)

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token or not allowed_chats():
        print("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.", file=sys.stderr)
        return 1
    chat = args.chat.strip()
    word = args.command.strip().split()[0].split("@")[0].lower() if args.command.strip() else "/brief"
    if chat not in allowed_chats():
        print(f"Chat {chat} is not in TELEGRAM_CHAT_ID; not answering.", file=sys.stderr)
        return 1
    if word not in KNOWN:
        word = "/help"
    if word in ("/help", "/start"):
        return 0 if send(token, chat, HELP) else 1
    data = load_news(args.hours)
    ok = True
    for msg in replies_for(word, data):
        ok = send(token, chat, msg) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
