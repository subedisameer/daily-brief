#!/usr/bin/env python3
"""Watchlist signals: EMA trend and timing signals, headlines and upcoming earnings for your own tickers.

Free to run: prices, earnings dates, analyst targets and headlines come from Yahoo Finance's public
endpoints, with no account, API key or AI model. Nothing here places trades.

What each ticker gets (daily closes, EMAs 9/21/50/200):
  * Trend: Up (price and 50 EMA above the 200 EMA), Down (both below) or Mixed.
  * Signals from the last few sessions: 9/21 EMA crosses, 50 EMA reclaims and breaks,
    golden and death crosses, pullbacks that held the 21 or 50 EMA, and "extended" warnings.
  * A bucket: Act (entry signal in an uptrend), Caution (exit or trim signal), Wait for earnings,
    Watch (setting up, extended, or earnings within 14 days) or No signal.
  * The EMA line that would cancel the call, the next earnings date, the analyst target, and the
    latest headlines with a simple keyword tone (good / bad), which is a guess, not a judgement.

How much to trust the signals: ten years of prices for 350 large US companies that were well known in
2016, each signal compared with all these stocks on the same day, over the next 20 trading days. None
of the signals did better or worse than the rest: every difference was 0.1 points or less. The trend
showed risk instead: the worst 1 in 20 stocks marked Down lost 15% or more, of those marked Up 11%.
So treat them as a list of what to look at, not as buy and sell orders.

Command line (works without the desktop app, e.g. from Windows Task Scheduler):
  python signals.py --lists mylists.txt              # print the report
  python signals.py --lists mylists.txt --telegram   # also send it to Telegram
  python signals.py                                  # use the watchlists saved in the app
List files: one list per line as "List name: AAPL, MSFT, NVDA", or one ticker per line.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

from storage import write_text

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) daily-brief-signals/1.0"
YF1 = "https://query1.finance.yahoo.com"
YF2 = "https://query2.finance.yahoo.com"
NO_ANSWER = "Yahoo Finance did not answer. Is the PC online?"
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "DOT", "BNB", "SUI", "HYPE"}
BUCKETS = ["Act: entry signal", "Caution: exit/trim signal", "Wait for earnings",
           "Watch: setting up or catalyst soon", "No signal"]
HEADINGS = {BUCKETS[0]: "Turning up", BUCKETS[1]: "Turning down", BUCKETS[2]: "Wait for earnings"}

GOOD_WORDS = ["upgrade", "upgraded", "upgrades", "beats", "beat estimates", "tops estimates", "raises guidance",
              "raised guidance", "raises outlook", "record", "surges", "soars", "jumps", "rallies", "approval",
              "approved", "wins", "awarded", "contract", "buyback", "repurchase", "partnership", "outperform",
              "price target raised", "raises price target", "strong demand", "all-time high"]
BAD_WORDS = ["downgrade", "downgraded", "downgrades", "misses", "missed", "cuts guidance", "lowers guidance",
             "cuts outlook", "plunges", "plunge", "tumbles", "slides", "sinks", "falls", "drops", "lawsuit",
             "probe", "investigation", "subpoena", "charges", "offering", "dilution", "bankruptcy", "delist",
             "recall", "layoffs", "short seller", "warning", "halted", "insider sold", "price target cut",
             "cuts price target", "sell-off", "selloff"]
_GOOD = [re.compile(r"\b" + re.escape(w) + r"\b", re.I) for w in GOOD_WORDS]
_BAD = [re.compile(r"\b" + re.escape(w) + r"\b", re.I) for w in BAD_WORDS]


# ----------------------------------------------------------------------------
# Watchlists
# ----------------------------------------------------------------------------
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-=^]{0,14}$")


def norm_ticker(t: str) -> str:
    t = t.strip().strip("\"'").upper()
    if ":" in t:  # NASDAQ:AAPL, BINANCE:BTCUSDT
        t = t.split(":", 1)[1]
    m = re.fullmatch(r"([A-Z]{2,6})(USDT|USD)", t)
    if m and m.group(1) in CRYPTO:
        return m.group(1) + "-USD"
    if re.fullmatch(r"[A-Z]+\.[A-Z]", t):  # BRK.B -> BRK-B
        return t.replace(".", "-")
    return t


def parse_tickers(text: str) -> list[str]:
    out = []
    for tok in re.split(r"[\s,;|]+", text):
        tok = norm_ticker(tok)
        if tok and TICKER_RE.match(tok) and not tok.isdigit():
            out.append(tok)
    return list(dict.fromkeys(out))


def parse_lists(text: str, default_name: str = "Watchlist") -> dict[str, list[str]]:
    """'Name: A, B, C' per line, or bare tickers (which go into default_name). '#' starts a comment."""
    lists: dict[str, list[str]] = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([^:]{1,60}):(?:\s+(.*))?$", line)  # "Name: A, B" (a space after the colon)
        if m:  # "NASDAQ:AAPL" has no space after the colon, so it stays a ticker
            name, rest = m.group(1).strip(), m.group(2) or ""
        else:
            name, rest = default_name, line
        lists.setdefault(name, [])
        for t in parse_tickers(rest):
            if t not in lists[name]:
                lists[name].append(t)
    return {k: v for k, v in lists.items() if v}


def lists_to_text(lists: dict[str, list[str]]) -> str:
    return "\n".join(f"{name}: {', '.join(ts)}" for name, ts in lists.items())


# ----------------------------------------------------------------------------
# Yahoo Finance (public, no key)
# ----------------------------------------------------------------------------
class Yahoo:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self._crumb: str | None = None
        self._lock = threading.Lock()

    def get(self, url: str, **params) -> dict:
        for attempt in range(3):
            try:
                r = self.s.get(url, params=params, timeout=20)
                if r.status_code == 429 and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r.json()
            except (requests.RequestException, ValueError):
                if attempt == 2:
                    raise
                time.sleep(1 + attempt)
        raise RuntimeError("unreachable")

    def crumb(self) -> str:
        with self._lock:
            if not self._crumb:  # an empty answer is retried on the next call, not kept
                try:
                    self.s.get("https://fc.yahoo.com", timeout=10)  # sets the cookie, even on a 404
                except requests.RequestException:
                    pass
                for host in (YF1, YF1.replace("query1", "query2")):
                    try:
                        r = self.s.get(f"{host}/v1/test/getcrumb", timeout=10)
                    except requests.RequestException:
                        continue
                    if r.ok and 0 < len(r.text.strip()) < 40 and "<" not in r.text:
                        self._crumb = r.text.strip()
                        break
            return self._crumb or ""

    def history(self, sym: str) -> tuple[list[dict], dict]:
        j = self.get(f"{YF1}/v8/finance/chart/{sym}", range="2y", interval="1d")
        res = j["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        adj = ((res["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or []  # dividends added back
        meta = res.get("meta", {})
        bars = []
        for i, ts in enumerate(res.get("timestamp") or []):
            bars.append(dict(t=datetime.fromtimestamp(ts, timezone.utc).date(), o=q["open"][i], h=q["high"][i],
                             l=q["low"][i], c=q["close"][i], v=q["volume"][i], a=adj[i] if i < len(adj) else None))
        # Yahoo sometimes leaves the latest daily bar empty; fill it from the live quote.
        # Before the market opens that quote is still yesterday's: then the empty bar is dropped below.
        quoted = meta.get("regularMarketTime")
        if bars and bars[-1]["c"] is None and meta.get("regularMarketPrice") and (
                not quoted or datetime.fromtimestamp(quoted, timezone.utc).date() >= bars[-1]["t"]):
            b = bars[-1]
            b["c"] = meta["regularMarketPrice"]
            b["h"] = meta.get("regularMarketDayHigh") or b["c"]
            b["l"] = meta.get("regularMarketDayLow") or b["c"]
            b["v"] = meta.get("regularMarketVolume")
        clean, seen = [], set()
        for b in bars:
            if b["c"] is None or b["t"] in seen:
                continue
            seen.add(b["t"])
            b["l"] = b["l"] if b["l"] is not None else b["c"]
            clean.append(b)
        return clean, meta

    def events(self, sym: str) -> dict:
        crumb = self.crumb()
        if not crumb:
            return {}
        try:
            j = self.get(f"{YF2}/v10/finance/quoteSummary/{sym}", modules="calendarEvents,financialData", crumb=crumb)
            r = j["quoteSummary"]["result"][0]
        except Exception:
            return {}
        ce, fd = r.get("calendarEvents") or {}, r.get("financialData") or {}
        earn = ce.get("earnings") or {}
        out = {}
        if earn.get("earningsDate"):
            out["earnings"] = earn["earningsDate"][0].get("fmt")
            out["earnings_estimated"] = bool(earn.get("isEarningsDateEstimate"))
        tgt = (fd.get("targetMeanPrice") or {}).get("raw")
        px = (fd.get("currentPrice") or {}).get("raw")
        if tgt and px:
            out["target"] = tgt
            out["target_upside"] = round((tgt / px - 1) * 100, 1)
            out["analysts"] = (fd.get("numberOfAnalystOpinions") or {}).get("raw")
            out["rating"] = fd.get("recommendationKey")
        return out

    def news(self, sym: str, days: int = 4, n: int = 6) -> list[dict]:
        try:
            j = self.get(f"{YF1}/v1/finance/search", q=sym, newsCount=n, quotesCount=0)
        except Exception:
            return []
        cut = time.time() - days * 86400
        out = []
        for a in j.get("news", []):
            if a.get("providerPublishTime", 0) < cut:
                continue
            out.append(dict(title=a.get("title", ""), source=a.get("publisher", ""), link=a.get("link", ""),
                            published=datetime.fromtimestamp(a["providerPublishTime"], timezone.utc).isoformat(),
                            tone=tone(a.get("title", ""))))
        return out


def reason(exc: Exception) -> str:
    return str(exc) if isinstance(exc, RuntimeError) else f"{type(exc).__name__}: {exc}"


def tone(title: str) -> str:
    g = sum(1 for p in _GOOD if p.search(title))
    b = sum(1 for p in _BAD if p.search(title))
    return "good" if g > b else "bad" if b > g else ""


# ----------------------------------------------------------------------------
# Indicators (plain Python, same maths as pandas ewm(adjust=False))
# ----------------------------------------------------------------------------
def ema(vals: list[float], n: int) -> list[float]:
    k, out, e = 2 / (n + 1), [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def rsi(closes: list[float], n: int = 14) -> float:
    a, up, dn = 1 / n, None, None
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        u, w = max(d, 0.0), max(-d, 0.0)
        up = u if up is None else u * a + up * (1 - a)
        dn = w if dn is None else w * a + dn * (1 - a)
    if not dn:
        return 100.0
    return 100 - 100 / (1 + up / dn)


def crossed(a: list[float], b: list[float], k: int) -> int:
    """+1 if a crossed above b within the last k bars, -1 if below (the latest cross wins), else 0."""
    sign = [1 if x > y else -1 if x < y else 0 for x, y in zip(a[-(k + 1):], b[-(k + 1):])]
    last = 0
    for i in range(1, len(sign)):
        if sign[i] != sign[i - 1]:
            last = 1 if sign[i] > sign[i - 1] else -1
    return last


def analyse(bars: list[dict]) -> dict:
    c = [b["c"] for b in bars]
    lo = [b["l"] for b in bars]
    vol = [b["v"] or 0 for b in bars]
    e9, e21, e50, e200 = ema(c, 9), ema(c, 21), ema(c, 50), ema(c, 200)
    last = c[-1]
    long_ok = len(c) >= 220
    up = long_ok and last > e200[-1] and e50[-1] > e200[-1]
    down = long_ok and last < e200[-1] and e50[-1] < e200[-1]
    trend = "Up" if up else "Down" if down else ("Mixed" if long_ok else "Short history")
    x921, x50 = crossed(e9, e21, 3), crossed(c, e50, 3)
    x50_200 = crossed(e50, e200, 5) if long_ok else 0
    vs50 = (last / e50[-1] - 1) * 100
    r = rsi(c)
    avg_v = sum(vol[-21:-1]) / 20 if len(vol) > 21 else 0
    vr = vol[-1] / avg_v if avg_v else None
    touch21 = up and any(lo[i] <= e21[i] * 1.005 for i in (-1, -2)) and last > e21[-1]
    touch50 = up and any(lo[i] <= e50[i] * 1.005 for i in (-1, -2)) and last > e50[-1]

    sig, score = [], 0
    if x921 == 1 and last > e200[-1]:
        sig.append("9 EMA crossed above 21 EMA, above the 200 EMA"); score += 3
    if x921 == 1 and last <= e200[-1]:
        sig.append("Early bounce: 9 EMA crossed above 21 EMA, still below the 200 EMA"); score += 1
    if touch21 or touch50:
        sig.append(f"Pullback held the {'21' if touch21 else '50'} EMA in an uptrend"); score += 1
    if x50_200 == 1:
        sig.append("Golden cross: 50 EMA crossed above the 200 EMA"); score += 2
    if x50 == 1:
        sig.append("Reclaimed the 50 EMA" + ("" if last > e200[-1] else ", still below the 200 EMA")); score += 1
    if x921 == -1:
        sig.append("Trim warning: 9 EMA crossed below 21 EMA"); score -= 2
    if x50 == -1 and trend != "Down":
        sig.append("Sell warning: closed below the 50 EMA"); score -= 3
    if x50_200 == -1:
        sig.append("Death cross: 50 EMA crossed below the 200 EMA"); score -= 3
    extended = vs50 > 20 or r > 75
    if extended:
        sig.append(f"Extended: {vs50:.0f}% above the 50 EMA, RSI {r:.0f}. Use a smaller size")
    if vr and vr >= 2 and sig:
        sig[-1] += f" (volume {vr:.1f}x average)"
    levels = {"9": e9[-1], "21": e21[-1], "50": e50[-1]}
    if long_ok:
        levels["200"] = e200[-1]
    stack = " > ".join(k for k, _ in sorted(levels.items(), key=lambda kv: -kv[1]))
    # The line that cancels the call: the 21 EMA for buy-side calls, the level to reclaim for sell-side ones.
    line = e21[-1] if score >= 0 else (e21[-1] if last < e21[-1] else e50[-1])
    return dict(price=last, change=(last / c[-2] - 1) * 100 if len(c) > 1 else 0.0,
                change20=(last / c[-21] - 1) * 100 if len(c) > 21 else None,
                trend=trend, ema9=e9[-1], ema21=e21[-1], ema50=e50[-1], ema200=e200[-1] if long_ok else None,
                vs50=vs50, rsi=r, volume_ratio=vr, signals=sig, score=score, extended=extended, stack=stack,
                line=line, asof=bars[-1]["t"].isoformat())


def bucket(row: dict, today: date) -> str:
    days = None
    if row.get("earnings"):
        try:
            days = (date.fromisoformat(row["earnings"]) - today).days
        except ValueError:
            pass
    row["earnings_in"] = days
    s = row["score"]
    if days is not None and 0 <= days <= 3 and s > 0:
        return BUCKETS[2]
    if s >= 3 and row["trend"] == "Up":
        return BUCKETS[0]
    if s <= -2:
        return BUCKETS[1]
    if s > 0 or row["extended"] or (row["trend"] == "Up" and abs(row["vs50"]) <= 3) or (days is not None and 0 <= days <= 14):
        return BUCKETS[3]
    return BUCKETS[4]


def call(row: dict) -> str:
    """A plain one-word call per bucket, with the news tone nudging Watch names."""
    b = row["bucket"]
    bad = sum(1 for n in row.get("news", []) if n["tone"] == "bad")
    good = sum(1 for n in row.get("news", []) if n["tone"] == "good")
    if b == BUCKETS[0]:
        return "Avoid for now" if bad > good + 1 else "Buy-watch"
    if b == BUCKETS[1]:
        return "Trim-watch"
    if b == BUCKETS[2]:
        return "Wait"
    if b == BUCKETS[3]:
        if row["extended"]:
            return "Hold, don't chase"
        return "Hold" if row["trend"] != "Down" or row["score"] > 0 else "Wait"
    return ""


# ----------------------------------------------------------------------------
# Scan
# ----------------------------------------------------------------------------
EVENTS_DAYS = 3  # earnings dates and analyst targets change slowly: ask again after this many days


def events_fresh(ev, today: date) -> bool:
    """Is a kept answer still good? Not when it is old, or when the earnings date is near (they do get moved)."""
    try:
        if (today - date.fromisoformat(ev["seen"])).days not in range(EVENTS_DAYS):
            return False
        return not ev.get("earnings") or ev["seen"] == today.isoformat() or (date.fromisoformat(ev["earnings"]) - today).days > 5
    except (TypeError, KeyError, ValueError):
        return False


def scan(lists: dict[str, list[str]], workers: int = 8, with_news: bool = True, progress=None, each=None,
         known: dict | None = None) -> dict:
    """`each(ticker, bars, meta)` gets every ticker's prices, for other pages that need them (buy_ideas.py).
    `known` keeps earnings dates and analyst targets between scans, which saves about a third of the requests."""
    known = {} if known is None else known
    tick2lists: dict[str, list[str]] = {}
    for name, ts in lists.items():
        for t in ts:
            tick2lists.setdefault(t, []).append(name)
    yh = Yahoo()
    yh.crumb()
    today = datetime.now(timezone.utc).date()
    done = [0]

    def one(sym: str):
        try:
            bars, meta = yh.history(sym)
            if len(bars) < 30:
                raise ValueError("too little price history")
            row = dict(ticker=sym, lists=tick2lists[sym], name=meta.get("longName") or meta.get("shortName") or sym,
                       type=meta.get("instrumentType", ""), currency=meta.get("currency", "USD"), **analyse(bars))
            if row["type"] in ("EQUITY", "ETF"):
                ev = known.get(sym)
                if not events_fresh(ev, today):
                    ev = {**yh.events(sym), "seen": today.isoformat()}
                    if len(ev) > 1:  # an empty answer is asked for again next time
                        known[sym] = ev
                row.update({k: v for k, v in ev.items() if k not in ("seen", "target")})
                if ev.get("target") and row.get("price"):
                    row["target_upside"] = round((ev["target"] / row["price"] - 1) * 100, 1)
            row["bucket"] = bucket(row, today)
            if each:
                try:
                    each(sym, bars, meta)
                except Exception as exc:  # never at the cost of the scan itself
                    print(f"{sym}: {type(exc).__name__}: {exc}", file=sys.stderr)
            return row, None
        except Exception as exc:
            return None, f"{sym}: {type(exc).__name__}"
        finally:
            done[0] += 1
            if progress:
                progress(done[0], len(tick2lists))

    rows, failed = [], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row, err in pool.map(one, list(tick2lists)):
            (rows.append(row) if row else failed.append(err))
    rows.sort(key=lambda r: (BUCKETS.index(r["bucket"]), -abs(r["score"]), r["ticker"]))
    if with_news:
        flagged = [r for r in rows if r["bucket"] != BUCKETS[4]]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for r, n in zip(flagged, pool.map(lambda r: yh.news(r["ticker"], n=12), flagged)):
                # Yahoo mixes in articles about other companies, and advice pieces ("3 stocks to buy")
                keys = [r["ticker"]] if r["type"] == "ETF" else company_keys(r["ticker"], r["name"])
                r["news"] = [x for x in n if names_it(x["title"], keys) and not FLUFF.search(x["title"])][:6]
    for r in rows:
        r["call"] = call(r)
    counts = {b: sum(1 for r in rows if r["bucket"] == b) for b in BUCKETS}
    return dict(ran_at=datetime.now(timezone.utc).isoformat(), tickers=len(tick2lists), counts=counts,
                rows=rows, failed=failed, lists=list(lists))


# ----------------------------------------------------------------------------
# My portfolio: only the news that matters for your holdings
# ----------------------------------------------------------------------------
LEVERAGED_RE = re.compile(r"\b([2-4])x\b|\bultra(pro)?\b", re.I)
FUND_WORDS = {"ETF", "ETFS", "DAILY", "BULL", "BEAR", "LONG", "SHORT", "SHARES", "TARGET", "TRUST", "FUND", "INDEX",
              "T-REX", "REX", "PROSHARES", "DIREXION", "GRANITESHARES", "LEVERAGE", "LEVERAGED", "THE", "USD", "US"}
ALIASES = {"GOOG": ["google", "alphabet"], "GOOGL": ["google", "alphabet"], "META": ["meta", "facebook"],
           "BRK-B": ["berkshire"], "BRK-A": ["berkshire"]}

# A headline "matters" when it is about one of these, in this order of importance.
MATTERS = [
    ("Earnings", r"earnings|results|quarter(ly)?|\bq[1-4]\b|revenue|\beps\b|guidance|outlook|forecast|\bbeats?\b|\bmiss(es|ed)?\b|profit warning"),
    ("Filing", r"\b8-k\b|\b10-q\b|\b10-k\b|\bs-1\b|\bs-3\b|13d|13g|sec filing|offering|private placement|dilut|warrants?\b|reverse split|insiders? (sold|sells|bought|buys)|form 4|share sale"),
    ("Analysts", r"upgrade|downgrade|price target|initiat\w* coverage|overweight|underweight|outperform|underperform|\brating\b"),
    ("Management", r"\bceo\b|\bcfo\b|chief executive|chief financial|resign|steps? down|appoint|names new|board of directors"),
    ("Deal", r"acqui|merger|\bmerge\b|buyout|takeover|agrees to buy|deal to buy|stake in|spin-?off|partnership|contract|awarded|joint venture"),
    ("Legal", r"lawsuit|\bsues?\b|probe|investigat|subpoena|sec charges|\bfda\b|approval|recall|antitrust|export (control|ban|rules?)|tariff|delist|bankrupt"),
    ("Big move", r"\bwhy\b.*\b(up|down|soar|jump|surg|plung|tumbl|fall|sink|slid|rall)\w*|stock (soars|jumps|plunges|tumbles|sinks|surges)"),
]
_MATTERS = [(k, re.compile(p, re.I)) for k, p in MATTERS]
FLUFF = re.compile(r"should you|buy before|better buy|\bvs\.?\b|millionaire|retire|prediction:|top \d+|\d+ (stocks|reasons)"
                   r"|is it time|time to buy|forever|could make you|if you invested|dividend stock|best .* to buy"
                   r"|time to (sell|buy)|too late to|earnings dates|stock (price )?forecasts?|price forecast"
                   r"|^(is|are|will|do|does|can|could|should|has|have)\b.*\?$"
                   r"|what you need to know|what would it take|^opinion:|(out|under)performs broader|lags market|is this the", re.I)


def google_news(query: str, days: int = 3) -> list[dict]:
    """Google News search RSS (free, no key): extra coverage for holdings that Yahoo's feed misses."""
    try:
        import feedparser
        from urllib.parse import quote_plus
        url = f"https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q={quote_plus(query)}+when:{days}d"
        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
        parsed = feedparser.parse(r.content)
    except Exception:
        return []
    out = []
    for e in parsed.entries[:30]:
        stamp = e.get("published_parsed")
        if not stamp:
            continue
        title, source = e.get("title", ""), ""
        if " - " in title:
            title, source = title.rsplit(" - ", 1)
        out.append(dict(title=title.strip(), source=source.strip(), link=e.get("link", ""),
                        published=datetime(*stamp[:6], tzinfo=timezone.utc).isoformat(), tone=tone(title)))
    return out


def leverage(name: str, kind: str = "ETF") -> int:
    """2 for a 2x fund, 3 for UltraPro and 3x funds, 1 for everything else (Ultra Clean is a company)."""
    m = LEVERAGED_RE.search(name or "") if kind == "ETF" else None
    return 1 if not m else int(m.group(1)) if m.group(1) else 3 if m.group(2) else 2


def fund_underlying(name: str, ticker: str) -> str | None:
    """'Direxion Daily MU Bull 2X Shares' -> 'MU'; 'T-Rex 2X Long NVIDIA Daily Target ETF' -> 'NVIDIA'."""
    for tok in re.findall(r"\b[A-Z][A-Z.\-]{0,6}\b", name or ""):
        if tok not in FUND_WORDS and tok != ticker and not re.fullmatch(r"[2-4]X", tok):
            return tok
    return None


def names_it(title: str, keys: list[str]) -> bool:
    return any(re.search(r"\b" + re.escape(k) + r"\b", title, re.I) for k in keys if k)


def matters(title: str, keys: list[str]) -> str | None:
    """The reason a headline matters, or None. It must name the company (or ticker) and not be advice fluff."""
    if not names_it(title, keys) or FLUFF.search(title):
        return None
    for label, pat in _MATTERS:
        if pat.search(title):
            return label
    return None


COMMON_FIRST = {"planet", "block", "target", "general", "first", "united", "american", "international", "global",
                "digital", "energy", "advanced", "applied", "new", "national", "royal", "western", "eastern", "joint",
                "the", "bank", "capital", "true", "vertical", "rocket", "sun", "solar", "core", "life", "health"}


def company_keys(ticker: str, name: str) -> list[str]:
    """Words a headline must contain to be about this company: the ticker, plus its name ('Micron';
    two words when the first is a common word, like 'Planet Labs')."""
    keys = [ticker.split("-")[0]] + ALIASES.get(ticker, [])
    words = [re.sub(r"[^A-Za-z0-9&]", "", w) for w in re.split(r"[\s.]+", name or "")]
    words = [w for w in words if w]
    while words and words[0].lower() in {"joint", "stock", "company", "public", "limited", "the"}:
        words.pop(0)  # "Joint Stock Company Kaspi.kz" -> "Kaspi"
    if words and len(words[0]) >= 3 and words[0].upper() not in FUND_WORDS:
        keys.append(" ".join(words[:2]) if words[0].lower() in COMMON_FIRST and len(words) > 1 else words[0])
    return keys


def portfolio(tickers: list[str], workers: int = 6) -> dict:
    yh = Yahoo()
    yh.crumb()
    today = datetime.now(timezone.utc).date()

    def one(sym: str) -> dict:
        row = dict(ticker=sym)
        try:
            bars, meta = yh.history(sym)
            name = meta.get("longName") or meta.get("shortName") or sym
            lev = leverage(name, meta.get("instrumentType") or "ETF")
            under = fund_underlying(name, sym) if lev > 1 else None
            a = analyse(bars) if len(bars) >= 30 else {}
            row.update(name=name, leverage=lev, underlying=under, price=bars[-1]["c"],
                       change=(bars[-1]["c"] / bars[-2]["c"] - 1) * 100 if len(bars) > 1 else 0.0,
                       change5=(bars[-1]["c"] / bars[-6]["c"] - 1) * 100 if len(bars) > 6 else None,
                       trend=a.get("trend"), line=a.get("line"), signals=a.get("signals", []), asof=bars[-1]["t"].isoformat())
            row["big_move"] = abs(row["change"]) >= 5 * lev
            ev = yh.events(under if under and under.isalpha() and len(under) <= 5 else sym) if meta.get("instrumentType") in ("EQUITY", "ETF") else {}
            row.update({k: ev[k] for k in ("earnings", "earnings_estimated", "target_upside", "rating") if k in ev})
            if row.get("earnings"):
                try:
                    row["earnings_in"] = (date.fromisoformat(row["earnings"]) - today).days
                except ValueError:
                    pass
            # News for the company, or for the stock behind a 2x/3x fund.
            q, qname, um = under or sym, name, {}
            if under:
                try:
                    _, um = yh.history(under) if under.isalpha() and len(under) <= 5 else ([], {})
                    qname = um.get("shortName") or um.get("longName") or under
                except Exception:
                    qname = under
                row["underlying_name"] = qname
            # An index fund, held or behind a 2x fund (QQQ, SPY): only its ticker, or every "Invesco" headline would count.
            index_fund = (um if under else meta).get("instrumentType") == "ETF"
            names = [q] if index_fund else company_keys(q, qname)
            keys = names + ([under] if under else [])
            gq = f'"{names[-1]}" stock' if len(names) > 1 else f"{q} stock"
            seen, items = set(), []
            for n in yh.news(q, days=3, n=12) + google_news(gq):
                why = matters(n["title"], keys)
                if why and n["title"] not in seen:
                    seen.add(n["title"])
                    n["why"] = why
                    items.append(n)
            order = [k for k, _ in MATTERS]
            items.sort(key=lambda n: n["published"], reverse=True)  # newest first within each reason
            items.sort(key=lambda n: order.index(n["why"]))
            row["news"] = items[:5]
        except Exception as exc:
            row["error"] = type(exc).__name__
        return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(one, list(dict.fromkeys(tickers))))
    # Holdings with something to know first: big moves, earnings within 14 days, then news count.
    def rank(r):
        soon = r.get("earnings_in") is not None and 0 <= r["earnings_in"] <= 14
        return (not r.get("big_move"), not soon, -len(r.get("news", [])), r["ticker"])
    rows.sort(key=rank)
    return dict(ran_at=datetime.now(timezone.utc).isoformat(), rows=rows)


# ----------------------------------------------------------------------------
# Big jumps: any US-listed stock up 25%+ today on a green candle
# ----------------------------------------------------------------------------
MAJOR_EXCHANGES = ["NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS"]  # Nasdaq tiers, NYSE, NYSE American, Arca, Cboe


def big_jumps(min_pct: float = 25, min_price: float = 1, min_volume: int = 300_000, yh: "Yahoo | None" = None,
              with_news: bool = True) -> list[dict]:
    """Every stock on a major US exchange up at least min_pct today, from Yahoo's free screener.
    'green' means the price is above today's open (the day's candle is green, not a gap that faded)."""
    yh = yh or Yahoo()
    crumb = yh.crumb()
    body = {"offset": 0, "size": 100, "sortField": "percentchange", "sortType": "DESC", "quoteType": "EQUITY",
            "userId": "", "userIdType": "guid",
            "query": {"operator": "AND", "operands": [
                {"operator": "gt", "operands": ["percentchange", min_pct]},
                {"operator": "eq", "operands": ["region", "us"]},
                {"operator": "or", "operands": [{"operator": "eq", "operands": ["exchange", e]} for e in MAJOR_EXCHANGES]},
                {"operator": "gt", "operands": ["intradayprice", min_price]},
                {"operator": "gt", "operands": ["dayvolume", min_volume]}]}}
    quotes = None
    for attempt in range(2):
        try:
            r = yh.s.post(f"{YF1}/v1/finance/screener", params={"crumb": crumb} if crumb else {}, json=body, timeout=20)
            if r.status_code in (401, 403) and attempt == 0:
                yh._crumb, crumb = None, yh.crumb()
                continue
            r.raise_for_status()
            quotes = (r.json().get("finance", {}).get("result") or [{}])[0].get("quotes", [])
            break
        except (requests.RequestException, ValueError):
            if attempt:
                break
    if quotes is None:  # the full-market screener refused us: fall back to Yahoo's ready-made gainer lists
        quotes, answered = {}, False
        for sid in ("day_gainers", "small_cap_gainers", "aggressive_small_caps"):
            try:
                j = yh.get(f"{YF1}/v1/finance/screener/predefined/saved", scrIds=sid, count=250)
                for q in (j["finance"]["result"] or [{}])[0].get("quotes", []):
                    quotes[q["symbol"]] = q
                answered = True
            except Exception:
                pass
        if not answered:  # don't report "no stock jumped" when nobody could be asked
            raise RuntimeError(NO_ANSWER)
        quotes = [q for q in quotes.values() if (q.get("regularMarketChangePercent") or 0) >= min_pct
                  and q.get("exchange") in MAJOR_EXCHANGES and (q.get("regularMarketPrice") or 0) >= min_price
                  and (q.get("regularMarketVolume") or 0) >= min_volume]
        quotes.sort(key=lambda q: -q["regularMarketChangePercent"])
    out = []
    for q in quotes:
        price, opn = q.get("regularMarketPrice"), q.get("regularMarketOpen")
        if not price:
            continue
        avg = q.get("averageDailyVolume3Month") or 0
        ts = q.get("regularMarketTime")
        out.append(dict(
            ticker=q["symbol"], name=q.get("longName") or q.get("shortName") or q["symbol"],
            change=q.get("regularMarketChangePercent", 0.0), price=price, open=opn,
            prev_close=q.get("regularMarketPreviousClose"), high=q.get("regularMarketDayHigh"),
            green=bool(opn and price > opn), market_cap=q.get("marketCap"), volume=q.get("regularMarketVolume"),
            rel_volume=(q.get("regularMarketVolume") or 0) / avg if avg else None,
            from_52w_high=(price / q["fiftyTwoWeekHigh"] - 1) * 100 if q.get("fiftyTwoWeekHigh") else None, exchange=q.get("fullExchangeName") or q.get("exchange"),
            day=datetime.fromtimestamp(ts, timezone.utc).astimezone(timezone(timedelta(hours=-5))).date().isoformat() if ts else None,
        ))
    if with_news:
        with ThreadPoolExecutor(max_workers=6) as pool:
            days = 2 if us_market_open() else 5  # weekends and holidays: reach back to the last session

            def why(x):  # what moved it: headlines that name the company (strict, these are often unknown names)
                short = jump_name(x["name"])
                tick = re.compile(r"\b" + re.escape(x["ticker"]) + r"\b")
                name_re = re.compile(r"\b" + re.escape(short.lower()) + r"\b") if short else None
                items, seen = [], set()
                q = f'"{short}" OR "{x["ticker"]}" stock' if short else f'"{x["ticker"]}" stock'
                for n in yh.news(x["ticker"], days=days, n=8) + google_news(q, days=days):
                    t = n["title"]
                    if t not in seen and not QUOTE_PAGE.search(t) and (tick.search(t) or (name_re and name_re.search(t.lower()))):
                        seen.add(t)
                        items.append(n)
                return sorted(items, key=lambda n: n["published"], reverse=True)[:3]
            for row, n in zip(out, pool.map(why, out)):
                row["news"] = n
    return out


# Quote and data pages that news searches return, which say nothing about why a stock moved.
QUOTE_PAGE = re.compile(r"market cap –|stock price|price today|historical prices|live chart|quote comparison|"
                        r"\b(call|put) \(|sec filings|\bstocks?$|price forecast|should you buy", re.I)


def jump_name(name: str) -> str:
    """'Eagle Nuclear Energy Corp.' -> 'Eagle Nuclear'; 'Commerce.com, Inc.' -> 'Commerce.com'. Two words,
    because one common word ('Eagle', 'Jupiter') matches other companies' headlines."""
    name = re.split(r",| - ", name or "")[0]
    words = [w.strip(".") for w in name.split()]
    words = [w for w in words if w and w.lower() not in {"inc", "corp", "corporation", "co", "ltd", "limited", "plc", "lp",
                                                          "holdings", "group", "company", "the", "sa", "nv", "ag"}]
    if not words:
        return ""
    return " ".join(words[:2]) if len(words) > 1 or len(words[0]) < 5 else words[0]


def notify_windows(title: str, body: str) -> bool:
    """A Windows notification (toast) through PowerShell, which every Windows 10/11 PC has. No extra packages."""
    if os.name != "nt":
        return False
    import subprocess
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
        "$t = [Security.SecurityElement]::Escape($env:DB_TITLE); $b = [Security.SecurityElement]::Escape($env:DB_BODY);"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        "$x.LoadXml(\"<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>\");"
        "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    env = dict(os.environ, DB_TITLE=title[:120], DB_BODY=body[:400])
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       env=env, timeout=20, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False


def us_market_open(now: datetime | None = None) -> bool:
    """Regular session, 9:30 AM to 4:00 PM New York time on weekdays (holidays not checked)."""
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        ny = now.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        ny = now.astimezone(timezone(timedelta(hours=-5)))
    return ny.weekday() < 5 and (9, 30) <= (ny.hour, ny.minute) < (16, 0)


# ----------------------------------------------------------------------------
# Text report and Telegram
# ----------------------------------------------------------------------------
def fmt_price(v: float) -> str:
    return f"{v:,.2f}" if v >= 1 else f"{v:.4f}"


def row_line(r: dict) -> str:
    bits = [f"{r['ticker']} {fmt_price(r['price'])} ({r['change']:+.1f}%)", r["call"] or r["bucket"]]
    if r["signals"]:
        bits.append(r["signals"][0])
    bits.append(f"line {fmt_price(r['line'])}")
    if r.get("earnings_in") is not None and 0 <= r["earnings_in"] <= 14:
        bits.append(f"earnings in {r['earnings_in']}d")
    tones = [n["tone"] for n in r.get("news", []) if n["tone"]]
    if tones:
        bits.append(f"news {tones.count('good')} good / {tones.count('bad')} bad")
    return " · ".join(bits)


def text_report(res: dict, top: int = 10) -> str:
    c = res["counts"]
    lines = [f"Watchlist signals ({res['tickers']} tickers)",
             f"{c[BUCKETS[0]]} turning up · {c[BUCKETS[1]]} turning down · {c[BUCKETS[2]]} wait for earnings · {c[BUCKETS[3]]} watch"]
    for b in BUCKETS[:3]:
        grp = [r for r in res["rows"] if r["bucket"] == b][:top]
        if grp:
            lines.append("")
            lines.append(HEADINGS[b].upper())
            lines += [f"- {row_line(r)}" for r in grp]
    lines.append("")
    lines.append("Signals only, never trades. In our 10-year test no signal beat simply holding the same stocks: check the news first.")
    return "\n".join(lines)


def send_telegram(token: str, chat_ids: str, text: str) -> None:
    chunks, cur = [], ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > 3900:
            chunks.append(cur)
            cur = ""
        cur += line
    if cur:
        chunks.append(cur)
    for chat in [c.strip() for c in str(chat_ids).split(",") if c.strip()]:
        for ch in chunks:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              json={"chat_id": chat, "text": ch, "disable_web_page_preview": True}, timeout=20)
            if not r.ok:
                raise RuntimeError(f"Telegram said {r.status_code}: {r.text[:200]}")


# ----------------------------------------------------------------------------
# Saved watchlists and results (used by the desktop app)
# ----------------------------------------------------------------------------
class SignalStore:
    """Your watchlists and the last scan, kept next to state.json. Never part of the repository."""

    def __init__(self, folder: Path):
        self.lists_path = folder / "watchlists.json"
        self.result_path = folder / "signals.json"
        self.events_path = folder / "signal_events.json"
        self.lock = threading.Lock()
        self.busy = False
        self.progress = (0, 0)
        self.error = ""
        self.tried: datetime | None = None  # when the last scan started
        self.each = None  # called with each ticker's prices during a scan, see scan()
        self.lists: dict[str, list[str]] = {}
        self.result: dict | None = None
        self.folio: dict | None = None      # last "My portfolio" check
        self.folio_busy = False
        self.jumps: dict | None = None      # last "Big jumps" check
        self.jumps_busy = False
        self.alerted_path = folder / "alerted.json"
        try:
            self.alerted: dict = json.loads(self.alerted_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.alerted = {}
        if not isinstance(self.alerted, dict):
            self.alerted = {}
        for path, attr in ((self.lists_path, "lists"), (self.result_path, "result")):
            if path.exists():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        setattr(self, attr, loaded)
                except (OSError, ValueError):
                    pass

    def save_lists(self, lists: dict[str, list[str]]) -> None:
        clean = {str(k)[:60]: parse_tickers(" ".join(v)) for k, v in lists.items()}
        self.lists = {k: v for k, v in clean.items() if v}
        write_text(self.lists_path, json.dumps(self.lists, indent=1))

    def run(self, with_news: bool = True, after=None) -> bool:
        with self.lock:
            if self.busy or not self.lists:
                return False
            self.busy, self.error, self.progress = True, "", (0, len({t for v in self.lists.values() for t in v}))
            self.tried = datetime.now(timezone.utc)

        def go():
            try:
                try:
                    known = json.loads(self.events_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    known = {}
                known = {t: v for t, v in known.items() if t in {t for l in self.lists.values() for t in l}} if isinstance(known, dict) else {}
                res = scan(self.lists, with_news=with_news, progress=lambda d, t: setattr(self, "progress", (d, t)), each=self.each,
                           known=known)
                if not res["rows"]:  # keep the last good scan, and try again later
                    raise RuntimeError(NO_ANSWER)
                self.result = res
                write_text(self.result_path, json.dumps(res, default=str))
                write_text(self.events_path, json.dumps(known))
                if after:
                    after(res)
            except Exception as exc:
                self.error = reason(exc)
            finally:
                self.busy = False

        threading.Thread(target=go, daemon=True).start()
        return True

    def portfolio_list(self, chosen: str = "") -> str:
        """The list that holds your holdings: the one you chose, else the first named like 'portfolio'."""
        if chosen in self.lists:
            return chosen
        for name in self.lists:
            if re.search(r"portf?o|holding", name, re.I):
                return name
        return ""

    def run_portfolio(self, chosen: str = "", max_age_min: int = 0) -> bool:
        name = self.portfolio_list(chosen)
        if self.folio_busy or not name:
            return False
        if max_age_min and self.folio and self.folio.get("list") == name and self.folio.get("tickers") == self.lists[name]:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(self.folio["ran_at"])
            if age < timedelta(minutes=min(max_age_min, 5) if self.folio.get("error") else max_age_min):
                return False
        self.folio_busy = True
        tickers = list(self.lists[name])

        def go():
            try:
                res = portfolio(tickers)
                if all(r.get("error") for r in res["rows"]):
                    raise RuntimeError(NO_ANSWER)
                res.update(list=name, tickers=tickers)
                self.folio = res
            except Exception as exc:
                last = self.folio if self.folio and self.folio.get("list") == name else {}
                self.folio = dict(ran_at=datetime.now(timezone.utc).isoformat(), rows=last.get("rows", []), list=name,
                                  tickers=tickers, error=reason(exc))
            finally:
                self.folio_busy = False

        threading.Thread(target=go, daemon=True).start()
        return True

    def run_jumps(self, settings: dict, force: bool = False, alert=None) -> bool:
        """Check for big jumps: every 15 minutes while the US market is open, and once after the close.
        `alert(rows)` gets the green jumps not alerted before today (each ticker once a day)."""
        if self.jumps_busy:
            return False
        now = datetime.now(timezone.utc)
        if not force and self.jumps:
            last = datetime.fromisoformat(self.jumps["ran_at"])
            if self.jumps.get("error"):
                if now - last < timedelta(minutes=5):
                    return False
            elif us_market_open(now):
                if now - last < timedelta(minutes=15):
                    return False
            elif last >= last_us_close(now.astimezone()):
                return False
        self.jumps_busy = True
        mine = {t: [k for k, v in self.lists.items() if t in v] for t in {t for v in self.lists.values() for t in v}}

        def go():
            try:
                rows = big_jumps(float(settings.get("jumps_min_pct") or 25), float(settings.get("jumps_min_price") or 1),
                                 int(settings.get("jumps_min_volume") or 300_000))
                for r in rows:
                    r["lists"] = mine.get(r["ticker"], [])
                self.jumps = dict(ran_at=now.isoformat(), rows=rows, market_open=us_market_open(now))
                fresh = []
                ny_today = last_us_close(now + timedelta(hours=8)).date().isoformat()  # this trading day in New York
                for r in rows:
                    key = f"{r['ticker']}|{r.get('day')}"
                    # alert only for today's session, so opening the app on a weekend doesn't pop up old news
                    if r["green"] and r.get("day") == ny_today and key not in self.alerted:
                        self.alerted[key] = now.isoformat()
                        fresh.append(r)
                if fresh:
                    cutoff = (now - timedelta(days=7)).isoformat()
                    self.alerted = {k: v for k, v in self.alerted.items() if v >= cutoff}
                    write_text(self.alerted_path, json.dumps(self.alerted))
                    if alert:
                        alert(fresh)
            except Exception as exc:
                self.jumps = dict(ran_at=now.isoformat(), rows=(self.jumps or {}).get("rows", []),
                                  error=reason(exc))
            finally:
                self.jumps_busy = False

        threading.Thread(target=go, daemon=True).start()
        return True

    def due(self, at: str = "", now: datetime | None = None) -> bool:
        """Is a scan due? With `at` ("HH:MM", your PC's time): on weekdays once that time has passed and
        today's scan hasn't run. Without it: once after every US market close (4:15 PM New York time)."""
        if not self.lists or self.busy:
            return False
        now = now or datetime.now().astimezone()
        if self.error and self.tried and now - self.tried < timedelta(minutes=15):
            return False  # the last scan failed: don't hammer Yahoo every minute
        if at:
            if now.weekday() >= 5:
                return False
            try:
                hh, mm = (int(x) for x in at.split(":"))
                slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            except ValueError:
                return False
            if now < slot:
                return False
        else:
            slot = last_us_close(now)
        if not self.result:
            return True
        return datetime.fromisoformat(self.result["ran_at"]) < slot


def last_us_close(now: datetime) -> datetime:
    """The most recent weekday 4:15 PM in New York (holidays are not skipped: a rescan is harmless)."""
    try:
        from zoneinfo import ZoneInfo
        ny = now.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # no time zone data: approximate with UTC-5
        ny = now.astimezone(timezone(timedelta(hours=-5)))
    slot = ny.replace(hour=16, minute=15, second=0, microsecond=0)
    if ny < slot:
        slot -= timedelta(days=1)
    while slot.weekday() >= 5:
        slot -= timedelta(days=1)
    return slot


# ----------------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------------
def _app_folder() -> Path:
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "DailyBrief"
    return Path.home() / ".daily-brief"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Watchlist EMA, news and earnings signals (signals only, no trades)")
    ap.add_argument("--lists", nargs="*", help="list files ('Name: A, B' per line, or tickers); default: the app's saved watchlists")
    ap.add_argument("--top", type=int, default=10, help="names per bucket in the report")
    ap.add_argument("--no-news", action="store_true")
    ap.add_argument("--json", help="also write the full result to this file")
    ap.add_argument("--telegram", action="store_true",
                    help="send the report with TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (or the app's saved settings)")
    a = ap.parse_args(argv)

    folder = _app_folder()
    if a.lists:
        lists: dict[str, list[str]] = {}
        for f in a.lists:
            p = Path(f)
            for k, v in parse_lists(p.read_text(encoding="utf-8"), default_name=p.stem).items():
                lists.setdefault(k, []).extend(t for t in v if t not in lists.get(k, []))
    else:
        lists = SignalStore(folder).lists
    if not lists:
        print("No watchlists. Pass --lists FILE, or add them in the Daily Brief app's Signals tab.", file=sys.stderr)
        return 2
    t0 = time.time()
    res = scan(lists, with_news=not a.no_news)
    report = text_report(res, a.top)
    print(report)
    print(f"\n({res['tickers']} tickers in {time.time() - t0:.0f}s; failed: {', '.join(res['failed']) or 'none'})")
    if a.json:
        Path(a.json).write_text(json.dumps(res, default=str, indent=1), encoding="utf-8")
    if a.telegram:
        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
        if not (token and chat):
            try:
                st = json.loads((folder / "state.json").read_text(encoding="utf-8")).get("settings", {})
                token, chat = token or st.get("signals_telegram_token", ""), chat or st.get("signals_telegram_chat", "")
            except (OSError, ValueError):
                pass
        if not (token and chat):
            print("Telegram: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or save them in the app.", file=sys.stderr)
            return 3
        send_telegram(token, chat, report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
