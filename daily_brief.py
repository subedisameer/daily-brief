#!/usr/bin/env python3
"""Daily brief: builds up to three PDF newsletters from RSS feeds.

Design choices (for accuracy and reliability):
  * Only items published in the last N hours (default 24) are included.
  * No AI rewriting. Every item is the publisher's own headline and feed excerpt,
    with a link back to the original article.
  * Stories reported by several independent outlets are ranked first, and the
    other outlets are linked underneath so you can cross-check in one tap.
  * Each PDF is split into sections with their own size limits, so a topic you
    care less about (e.g. geopolitics) stays short.
  * A "source health" note at the end lists feeds that failed, so a silent gap
    never looks like "nothing happened".
"""
from __future__ import annotations

import argparse
import calendar
import html
import json
import os
import re
import smtplib
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import feedparser
import requests
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
USER_AGENT = "Mozilla/5.0 (compatible; daily-brief/1.1)"
NAVY = colors.HexColor("#1f3a5f")
MUTED = colors.HexColor("#5b6470")
RULE = colors.HexColor("#d5d9df")

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
WORD_RE = re.compile(r"[a-z0-9']+")
STOP = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "has", "have",
    "had", "will", "its", "his", "her", "their", "after", "over", "into", "amid", "about",
    "says", "say", "said", "new", "how", "why", "what", "who", "you", "your", "can", "could",
    "would", "not", "but", "than", "more", "most", "out", "off", "all", "may", "mid",
}


@dataclass
class Item:
    title: str
    link: str
    summary: str
    source: str
    published: datetime  # timezone-aware, UTC
    feed: str = ""  # name of the feed it came from (source can differ for news-search feeds)


@dataclass
class Cluster:
    items: list[Item]
    toks: set[str]

    @property
    def sources(self) -> list[str]:
        seen: list[str] = []
        for it in self.items:
            if it.source not in seen:
                seen.append(it.source)
        return seen

    @property
    def lead(self) -> Item:
        # Prefer the item that carries the longest excerpt; break ties by recency.
        return max(self.items, key=lambda i: (len(i.summary), i.published))

    @property
    def newest(self) -> datetime:
        return max(i.published for i in self.items)


@dataclass
class SectionData:
    title: str
    clusters: list[Cluster]
    top_n: int
    more_n: int


# ----------------------------------------------------------------------------
# Text helpers
# ----------------------------------------------------------------------------
def clean_text(raw: str) -> str:
    text = TAG_RE.sub(" ", raw or "")
    text = html.unescape(text)
    return WS_RE.sub(" ", text).strip()


def shorten(text: str, limit: int = 380) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut + "…"


def tokens(title: str) -> set[str]:
    return {w for w in WORD_RE.findall(title.lower()) if len(w) > 2 and w not in STOP}


def same_story(a: set[str], b: set[str]) -> bool:
    """Conservative headline match: a wrong merge is worse than a missed one."""
    if not a or not b:
        return False
    inter = len(a & b)
    union = len(a | b)
    smaller = min(len(a), len(b))
    return (inter >= 3 and inter / smaller >= 0.6) or (inter >= 2 and inter / union >= 0.7)


# ----------------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------------
GOOGLE_NEWS = threading.Semaphore(3)  # Google refuses (429) when many searches arrive at once


def load_bytes(url: str, timeout: int = 20) -> bytes:
    if url.startswith(("http://", "https://")):
        def get() -> requests.Response:
            return requests.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8",
                },
                timeout=timeout,
            )

        if url.startswith("https://news.google.com/"):
            with GOOGLE_NEWS:
                resp = get()
                if resp.status_code in (429, 503):
                    time.sleep(3)
                    resp = get()
        else:
            resp = get()
        resp.raise_for_status()
        return resp.content
    return Path(url).read_bytes()  # local file (used for offline tests)


def fetch_feed(feed: dict, since: datetime, max_items: int) -> tuple[list[Item], str | None]:
    name, url = feed["name"], feed["url"]
    try:
        parsed = feedparser.parse(load_bytes(url))
    except requests.exceptions.ProxyError:
        return [], "the proxy set in this PC's settings did not answer"
    except Exception as exc:  # network errors, 404s, missing files...
        return [], f"{type(exc).__name__}: {str(exc)[:90]}"
    if not parsed.entries and not parsed.bozo and feed.get("split_source"):
        return [], None  # a news search without results today is not a fault
    if not parsed.entries:
        return [], "unparseable or empty feed" if parsed.bozo else "feed had no entries"

    now = datetime.now(timezone.utc)
    dated: list[tuple[datetime, object]] = []
    for entry in parsed.entries:
        stamp = entry.get("published_parsed") or entry.get("updated_parsed")
        if not stamp:
            continue  # undated items cannot be proven to be from the last 24 hours
        try:  # not datetime.fromtimestamp: on Windows it fails for the year-1 dates some feeds send
            when = EPOCH + timedelta(seconds=calendar.timegm(stamp))
        except (OverflowError, ValueError):
            continue
        if when > now + timedelta(days=1):
            continue  # a wrong date in the future would keep the story on top for days
        dated.append((min(when, now), entry))
    dated.sort(key=lambda pair: pair[0], reverse=True)

    only = re.compile(feed["only"], re.I) if feed.get("only") else None
    items: list[Item] = []
    for published, entry in dated:
        if published < since:
            break  # sorted newest-first, everything after this is older
        if len(items) >= max_items:
            break
        title = clean_text(entry.get("title", ""))
        link = entry.get("link", "")
        if not title or not link:
            continue
        source = name
        if feed.get("split_source") and " - " in title:
            # News search feeds put the publisher at the end: "Headline - Reuters".
            title, publisher = title.rsplit(" - ", 1)
            source = publisher.strip() or name
            if len(title.split()) < 4 or " + " in title:
                continue  # a topic page ("Computing", "Israel + Middle East"), not a story
        if only and not only.search(title):
            continue  # this feed is wanted for some subjects only
        summary = ""
        if feed.get("summary", True):
            summary = clean_text(entry.get("summary") or entry.get("description") or "")
            if summary.lower() == title.lower() or summary.lower().startswith(title.lower()[:40]):
                summary = ""
        items.append(Item(title, link, shorten(summary), source, published, name))
    return items, None


def cluster_items(items: list[Item]) -> list[Cluster]:
    clusters: list[Cluster] = []
    for item in sorted(items, key=lambda i: i.published, reverse=True):
        toks = tokens(item.title)
        placed = False
        for cl in clusters:
            if same_story(toks, cl.toks):
                if item.source not in cl.sources:
                    cl.items.append(item)
                placed = True  # same outlet repeating itself is dropped as a duplicate
                break
        if not placed:
            clusters.append(Cluster([item], toks))
    clusters.sort(key=lambda c: (-len(c.sources), -c.newest.timestamp()))
    return clusters


# ----------------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------------
def register_fonts() -> tuple[str, str, str]:
    for folder in (
        "/usr/share/fonts/truetype/dejavu",
        "/Library/Fonts",
        "/System/Library/Fonts/Supplemental",
        "C:/Windows/Fonts",
    ):
        reg, bold = Path(folder) / "DejaVuSans.ttf", Path(folder) / "DejaVuSans-Bold.ttf"
        if reg.exists() and bold.exists():
            ital = Path(folder) / "DejaVuSans-Oblique.ttf"
            pdfmetrics.registerFont(TTFont("Body", str(reg)))
            pdfmetrics.registerFont(TTFont("Body-Bold", str(bold)))
            pdfmetrics.registerFont(TTFont("Body-Italic", str(ital if ital.exists() else reg)))
            pdfmetrics.registerFontFamily(
                "Body", normal="Body", bold="Body-Bold", italic="Body-Italic", boldItalic="Body-Bold"
            )
            return "Body", "Body-Bold", "Body-Italic"
    return "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"


def link(url: str, label: str, color: str = "#1f3a5f") -> str:
    safe_url = escape(url, {'"': "&quot;"})
    return f'<link href="{safe_url}" color="{color}">{escape(label)}</link>'


def local_time(dt: datetime, tz: ZoneInfo, fmt: str = "%a %d %b, %H:%M") -> str:
    return dt.astimezone(tz).strftime(fmt)


def build_pdf(
    path: Path,
    edition: dict,
    sections: list[SectionData],
    health: list[str],
    feeds_ok: int,
    feeds_total: int,
    now: datetime,
    since: datetime,
    tz: ZoneInfo,
    hours: int,
) -> None:
    body, bold, italic = register_fonts()
    st = {
        "title": ParagraphStyle("title", fontName=bold, fontSize=21, leading=25, textColor=NAVY),
        "sub": ParagraphStyle("sub", fontName=body, fontSize=9, leading=12, textColor=MUTED),
        "h2": ParagraphStyle("h2", fontName=bold, fontSize=13, leading=16, textColor=NAVY, spaceBefore=12, spaceAfter=2),
        "h3": ParagraphStyle("h3", fontName=bold, fontSize=9.5, leading=12, textColor=MUTED, spaceBefore=8),
        "story": ParagraphStyle("story", fontName=bold, fontSize=11, leading=14, spaceBefore=7),
        "meta": ParagraphStyle("meta", fontName=body, fontSize=8, leading=11, textColor=MUTED, spaceBefore=1),
        "text": ParagraphStyle("text", fontName=body, fontSize=9.5, leading=13, spaceBefore=2),
        "also": ParagraphStyle("also", fontName=body, fontSize=8, leading=11, textColor=MUTED, spaceBefore=1),
        "more": ParagraphStyle("more", fontName=body, fontSize=9, leading=12.5, leftIndent=8, spaceBefore=2.5),
        "note": ParagraphStyle("note", fontName=italic, fontSize=8, leading=11, textColor=MUTED, spaceBefore=4),
    }

    generated = local_time(now, tz, "%a %d %b %Y, %H:%M %Z")
    total_items = sum(len(c.items) for s in sections for c in s.clusters)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(body, 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 10 * mm, f"{edition['title']}  ·  generated {generated}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    window = f"{local_time(since, tz, '%a %d %b, %H:%M')} to {local_time(now, tz, '%a %d %b, %H:%M')}"
    story: list = [
        Paragraph(escape(edition["title"]), st["title"]),
        Paragraph(escape(f"Past {hours} hours: {window}  ·  {total_items} items from "
                         f"{feeds_ok}/{feeds_total} sources"), st["sub"]),
        Spacer(1, 3),
        HRFlowable(width="100%", thickness=1.2, color=NAVY, spaceAfter=2),
        Paragraph("Within each section, stories are ranked by how many independent outlets "
                  "covered them, then by recency.", st["note"]),
    ]

    for sec in sections:
        story.append(Paragraph(escape(sec.title), st["h2"]))
        if not sec.clusters:
            story.append(Paragraph(
                escape(f"Nothing from this section's sources in the last {hours} hours."), st["note"]))
            continue
        top, rest = sec.clusters[: sec.top_n], sec.clusters[sec.top_n:]
        for cl in top:
            lead = cl.lead
            n = len(cl.sources)
            who = ", ".join(cl.sources)
            meta = (f"Reported by {n} outlets: {who}" if n > 1 else who) + f"  ·  {local_time(cl.newest, tz)}"
            block = [
                Paragraph(link(lead.link, lead.title), st["story"]),
                Paragraph(escape(meta), st["meta"]),
            ]
            if lead.summary:
                block.append(Paragraph(escape(lead.summary), st["text"]))
            others = [i for i in cl.items if i is not lead]
            if others:
                parts = " · ".join(link(i.link, i.source, "#5b6470") for i in others)
                block.append(Paragraph(f"Also read: {parts}", st["also"]))
            story.append(KeepTogether(block))

        more = sorted(rest[: sec.more_n], key=lambda c: -c.newest.timestamp())
        if more:
            story.append(Paragraph("More headlines", st["h3"]))
            for cl in more:
                lead = cl.lead
                tag = escape(f"{lead.source} · {local_time(lead.published, tz, '%H:%M')}")
                story.append(Paragraph(f"• {link(lead.link, lead.title)} — {tag}", st["more"]))

    story.append(Spacer(1, 10))
    story.append(HRFlowable(width="100%", thickness=0.6, color=RULE, spaceAfter=3))
    story.append(Paragraph("About this brief", st["h2"]))
    story.append(Paragraph(
        escape("Headlines and excerpts are the publishers' own words, not AI-written. Open the link for "
               "full reporting, and treat single-outlet items on fast-moving events with caution."),
        st["note"]))
    health_txt = f"Source health: {feeds_ok} of {feeds_total} feeds responded."
    if health:
        health_txt += " Problems: " + "; ".join(health)
    story.append(Paragraph(escape(health_txt), st["note"]))

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
        bottomMargin=18 * mm, title=edition["title"], author="daily-brief",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


# ----------------------------------------------------------------------------
# Email
# ----------------------------------------------------------------------------
def build_email(pdfs: list[Path], subject: str, sender: str, to: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, sender, to
    msg.set_content("Your daily briefs are attached:\n\n" + "\n".join(f"- {p.name}" for p in pdfs))
    for pdf in pdfs:
        msg.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=pdf.name)
    return msg


def send_email(pdfs: list[Path], date_str: str) -> None:
    host, to = os.environ.get("SMTP_HOST"), os.environ.get("MAIL_TO")
    if not host or not to:
        print("Email skipped: SMTP_HOST and MAIL_TO are not set.")
        return
    port = int(os.environ.get("SMTP_PORT") or "587")
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    sender = os.environ.get("MAIL_FROM") or user or to
    msg = build_email(pdfs, f"Daily briefs – {date_str}", sender, to)
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as smtp:
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
    print(f"Email sent to {to} with {len(pdfs)} attachment(s).")


# ----------------------------------------------------------------------------
# Telegram
# ----------------------------------------------------------------------------
def telegram_digest(editions: list[tuple[str, list[SectionData]]], date_label: str, hours: int) -> str:
    """A short, readable 'top stories' message (Telegram HTML), sent before the PDFs.

    Per brief: the 3 stories reported by the most outlets (then newest), at most 1 from a
    geopolitics section. Telegram messages are capped at 4096 characters, so it stays short.
    """
    def h(text: str) -> str:
        return html.escape(text, quote=False)

    # Same ranking and noise filter as the desktop app (interests and muted words in app_settings.json).
    ranker = None
    try:
        from app import Ranker  # noqa: PLC0415 (lazy: app.py imports this module)
        cfg = json.loads((Path(__file__).resolve().parent / "app_settings.json").read_text(encoding="utf-8"))
        ranker = Ranker(cfg)
    except Exception:
        pass

    def score(c: Cluster) -> float:
        boost = ranker.tags(" ".join([c.lead.title, c.lead.summary]))[1] if ranker else 0.0
        return 3.0 * (len(c.sources) - 1) + boost + c.newest.timestamp() / 1e12

    shown: list[set[str]] = []
    lines = [f"<b>Daily Brief · {h(date_label)}</b>", f"<i>Top stories of the past {hours} hours. Full briefs in the PDFs below.</i>"]
    for title, sections in editions:
        pool: list[Cluster] = []
        for sec in sections:
            ok = [c for c in sec.clusters if not (ranker and ranker.noise(c.lead.title))]
            ok.sort(key=score, reverse=True)
            pool += ok[: 1 if "geopolit" in sec.title.lower() else 3]
        pool.sort(key=score, reverse=True)
        picks: list[Cluster] = []
        for c in pool:
            if any(same_story(c.toks, t) for t in shown):
                continue  # already listed under another brief
            shown.append(c.toks)
            picks.append(c)
            if len(picks) == 3:
                break
        if not picks:
            continue
        lines.append("")
        lines.append(f"<b>{h(title.replace(' Brief', ''))}</b>")
        for cl in picks:
            lead = cl.lead
            n = len(cl.sources)
            who = f"{n} outlets" if n > 1 else lead.source
            href = html.escape(lead.link, quote=True)
            lines.append(f'• <a href="{href}">{h(lead.title)}</a> ({h(who)})')
    text = "\n".join(lines)
    return text if len(text) <= 4000 else text[:3990].rsplit("\n", 1)[0]


def telegram_chats() -> list[str]:
    # TELEGRAM_CHAT_ID may hold several ids separated by commas, e.g. your own chat and a group.
    return [c.strip() for c in (os.environ.get("TELEGRAM_CHAT_ID") or "").split(",") if c.strip()]


def send_telegram(pdfs: list[tuple[Path, str]], date_str: str, digest: str | None = None) -> bool:
    """Send the digest message and each PDF to every Telegram chat. Returns False if any send failed.

    Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (one id, or several separated by commas;
    group ids start with a minus sign). The token is never printed: error messages from
    `requests` can contain the request URL, which includes the token.
    """
    token, chats = os.environ.get("TELEGRAM_BOT_TOKEN"), telegram_chats()
    if not token or not chats:
        print("Telegram skipped: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are not set.")
        return True
    all_ok = True
    for chat_id in chats:
        all_ok = _send_to_chat(token, chat_id, pdfs, date_str, digest) and all_ok
    return all_ok


def _report(resp, what: str, chat_id: str) -> bool:
    if resp.ok:
        print(f"Telegram: sent {what} to chat {chat_id}")
        return True
    try:
        reason = resp.json().get("description", "")
    except ValueError:
        reason = ""
    print(f"Telegram: {what} to chat {chat_id} failed, HTTP {resp.status_code} {reason}".strip(), file=sys.stderr)
    return False


def _send_to_chat(token: str, chat_id: str, pdfs: list[tuple[Path, str]], date_str: str, digest: str | None) -> bool:
    all_ok = True
    if digest:
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data={"chat_id": chat_id, "text": digest, "parse_mode": "HTML",
                      "disable_web_page_preview": "true"},
                timeout=30,
            )
            all_ok = _report(resp, "top stories", chat_id) and all_ok
        except requests.RequestException as exc:
            print(f"Telegram: could not send top stories to {chat_id} ({type(exc).__name__}).", file=sys.stderr)
            all_ok = False
    for pdf, title in pdfs:
        try:
            with pdf.open("rb") as fh:
                resp = requests.post(
                    f"https://api.telegram.org/bot{token}/sendDocument",
                    data={"chat_id": chat_id, "caption": f"{title} · {date_str}"},
                    files={"document": (pdf.name, fh, "application/pdf")},
                    timeout=60,
                )
        except requests.RequestException as exc:
            print(f"Telegram: could not send {pdf.name} to {chat_id} ({type(exc).__name__}).", file=sys.stderr)
            all_ok = False
            continue
        all_ok = _report(resp, pdf.name, chat_id) and all_ok
    return all_ok


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build daily PDF briefs from RSS feeds.")
    ap.add_argument("--config", default="sources.json")
    ap.add_argument("--out", default="briefs", help="output folder")
    ap.add_argument("--hours", type=int, default=24, help="look-back window in hours")
    ap.add_argument("--editions", help="comma-separated edition ids (default: all)")
    ap.add_argument("--email", action="store_true", help="email the PDFs (needs SMTP_* env vars)")
    ap.add_argument("--telegram", action="store_true",
                    help="send the PDFs to Telegram (needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)")
    ap.add_argument("--now", help="override the current time, ISO format (testing)")
    args = ap.parse_args(argv)

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    tz = ZoneInfo(config.get("timezone", "UTC"))
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    since = now - timedelta(hours=args.hours)
    default_top, default_more = config.get("top_stories", 10), config.get("more_headlines", 8)
    per_feed = config.get("max_per_feed", 25)
    wanted = set(args.editions.split(",")) if args.editions else None

    date_str = now.astimezone(tz).strftime("%Y-%m-%d")
    built: list[Path] = []
    titles: dict[Path, str] = {}
    digest_parts: list[tuple[str, list[SectionData]]] = []
    any_items = False
    for edition in config["editions"]:
        if wanted and edition["id"] not in wanted:
            continue
        health: list[str] = []
        seen_links: set[str] = set()  # a story shown in one section is not repeated in another
        sections: list[SectionData] = []
        ok = total = n_items = 0
        for sec in edition["sections"]:
            items: list[Item] = []
            for feed in sec["feeds"]:
                total += 1
                got, err = fetch_feed(feed, since, feed.get("max_items", per_feed))
                if err:
                    health.append(f"{feed['name']} ({err})")
                    continue
                ok += 1
                for it in got:
                    if it.link not in seen_links:
                        seen_links.add(it.link)
                        items.append(it)
            n_items += len(items)
            sections.append(SectionData(
                sec["title"], cluster_items(items),
                sec.get("top_stories", default_top), sec.get("more_headlines", default_more)))
        any_items = any_items or n_items > 0
        out = Path(args.out) / f"{date_str}_{edition['id']}.pdf"
        build_pdf(out, edition, sections, health, ok, total, now, since, tz, args.hours)
        built.append(out)
        titles[out] = edition["title"]
        digest_parts.append((edition["title"], sections))
        print(f"{edition['id']}: {n_items} items, {ok}/{total} feeds ok -> {out}")
        for sec in sections:
            print(f"  {sec.title}: {len(sec.clusters)} stories")
        for line in health:
            print(f"  ! {line}")

    if not built:
        print("No editions built (check --editions).", file=sys.stderr)
        return 1
    delivery_ok = True
    if args.email:
        send_email(built, date_str)
    if args.telegram:
        label = now.astimezone(tz).strftime("%a %d %b %Y")
        digest = telegram_digest(digest_parts, label, args.hours) if any_items else None
        delivery_ok = send_telegram([(p, titles[p]) for p in built], date_str, digest)
    if not any_items:
        print("Warning: no stories in any edition. Are the feeds reachable?", file=sys.stderr)
        return 1
    return 0 if delivery_ok else 1


if __name__ == "__main__":
    sys.exit(main())
