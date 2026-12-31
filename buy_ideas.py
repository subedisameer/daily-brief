#!/usr/bin/env python3
"""Buy ideas: the strongest stock of each of your watchlists, with chart formations as timing hints.

Uses the prices the watchlist scan has just downloaded, so it costs no extra requests, and only finished
trading days. Your lists and the ideas stay in your own data folder. Nothing here trades.

How the list is made:
  1. Only companies' shares. Funds, indexes, rates and crypto are left out.
  2. Strength is the gain from 252 to 21 trading days ago, dividends included. The latest month is left out
     because the strongest stocks of one month often give some of it back in the next.
  3. A stock needs a positive gain and a price above its 200-day average (EMA).
  4. The strongest stock of each list makes the page, up to ten. Your portfolio list is not a sector.
A formation that appeared in the last three sessions is added as a hint, with the price that cancels it.

How far to trust it: tested from 2017 to 2026 on 350 large US companies that were well known in 2016, one stock
per sector, changed once a month, 0.1% cost per trade. It gained 11% a year; all of them together 13%, the S&P
500 14%. Random groups instead of sectors gave 11% to 21%. On lists of today's popular stocks it looks far better,
which is hindsight. No formation did clearly better over 20 days than another of these stocks bought on the same
day: the differences were -0.3 to +0.1 points, all within the noise.
"""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import signals
from storage import write_text

MAX_IDEAS = 10
YEAR, MONTH = 252, 21     # trading days
MIN_BARS = 274            # a year for the 52-week high, plus the 20 days in which it must be the first
RECENT = 3                # sessions in which a formation still counts
CHART_DAYS = 126          # about six months


def rsi_series(c: list[float], n: int) -> list[float]:
    """Every day's RSI, with the same maths as signals.rsi (which gives only the last one)."""
    out, up, dn = [50.0], None, None
    for a, b in zip(c, c[1:]):
        u, w = max(b - a, 0.0), max(a - b, 0.0)
        up = u if up is None else up + (u - up) / n
        dn = w if dn is None else dn + (w - dn) / n
        out.append(100 - 100 / (1 + up / dn) if dn else 100.0)
    return out


class Chart:
    """One stock's daily candles, its averages, and the five formations.

    Each formation method answers for day i with None or its cancel price and the stretch of chart to
    color: from day `start` to day i, between the prices `lo` and `hi`."""

    # In the order they are looked for: name, and the days in which the same one may not have come up before.
    KINDS = {"pullback": ("Pullback to its average", 5), "flag": ("Bull flag", 0), "base": ("Breakout from a tight base", 10),
             "high": ("52-week high on heavy volume", 20), "dip": ("Sharp dip in an uptrend", 0)}

    def __init__(self, bars: list[dict]):
        self.days = [b["t"] for b in bars]
        self.c = [b["c"] for b in bars]
        self.o = [b["o"] if b["o"] is not None else b["c"] for b in bars]
        # Yahoo's high and low now and then miss the open or close of the same day
        self.h = [max(b["h"] or b["c"], b["c"], o) for b, o in zip(bars, self.o)]
        self.l = [min(b["l"] or b["c"], b["c"], o) for b, o in zip(bars, self.o)]
        self.v = [b["v"] or 0 for b in bars]
        self.e21, self.e50, self.e200 = (signals.ema(self.c, n) for n in (21, 50, 200))
        self.r14, self.r2 = rsi_series(self.c, 14), rsi_series(self.c, 2)

    def heavy(self, i: int) -> bool:
        usual = sum(self.v[i - 49:i + 1]) / 50
        return usual > 0 and self.v[i] >= 1.5 * usual

    def uptrend(self, i: int) -> bool:
        return self.c[i] > self.e200[i] and self.e50[i] > self.e200[i]

    def _since_peak(self, i: int) -> dict:
        """The slide from the highest price of the past 20 days to day i."""
        top = max(range(i - 20, i + 1), key=lambda k: self.h[k])
        top = min(top, i - 2)
        return dict(start=top, lo=min(self.l[top:i + 1]), hi=max(self.h[top:i + 1]))

    def pullback(self, i: int) -> dict | None:
        if not (self.uptrend(i) and self.e50[i] > self.e50[i - 20] and self.c[i] > self.o[i] and 38 <= self.r14[i] <= 62):
            return None
        for line, back, days in ((self.e21, 10, 21), (self.e50, 20, 50)):
            if min(self.l[i - 1:i + 1]) <= line[i] * 1.01 and self.c[i] > line[i] > line[i - back]:
                return dict(cancel=line[i] * 0.97, average=days, **self._since_peak(i))
        return None

    def base(self, i: int) -> dict | None:
        if not (self.uptrend(i) and self.heavy(i)):
            return None
        hi, lo = max(self.h[i - 25:i]), min(self.l[i - 25:i])
        return dict(cancel=lo, start=i - 25, lo=lo, hi=hi) if hi / lo - 1 < 0.15 and self.c[i] > hi else None

    def flag(self, i: int) -> dict | None:
        if self.c[i] <= self.e50[i]:
            return None
        top = max(range(i - 15, i), key=lambda k: self.h[k])
        if not 3 <= i - top <= 12:
            return None
        peak, foot = self.h[top], min(self.l[top - 10:top + 1])
        lo, hi = min(self.l[top + 1:i]), max(self.h[top + 1:i])
        if peak / foot - 1 < 0.15 or peak - lo > (peak - foot) / 2 or lo < peak * 0.85:
            return None
        return dict(cancel=lo, start=top, lo=lo, hi=hi) if self.c[i] > hi >= self.c[i - 1] else None

    def high(self, i: int) -> dict | None:
        old = max(self.c[i - YEAR:i])
        if self.c[i] <= old or not self.heavy(i):
            return None
        return dict(cancel=self.e21[i] * 0.97, start=i - YEAR + self.c[i - YEAR:i].index(old), lo=old, hi=old)

    def dip(self, i: int) -> dict | None:
        if not (self.uptrend(i) and self.r2[i] < 10 <= self.r2[i - 1]):
            return None
        return dict(cancel=self.c[i] * 0.92, **self._since_peak(i))

    def formation(self, kind: str, i: int) -> dict | None:
        look = getattr(self, kind)
        found = look(i)
        return found if found and not any(look(k) for k in range(i - self.KINDS[kind][1], i)) else None

    def latest_formation(self) -> dict | None:
        """The first formation, in the order of KINDS, that came up lately and has not been cancelled since."""
        last = len(self.c) - 1
        for kind, (name, _) in self.KINDS.items():
            for i in range(last, last - RECENT, -1):
                found = self.formation(kind, i)
                if found and min(self.c[i:]) > found["cancel"]:
                    return dict(found, kind=kind, name=name, at=i)
        return None


# ----------------------------------------------------------------------------
# From prices to the list
# ----------------------------------------------------------------------------
def tidy(v: float) -> float:
    return float(f"{v:.6g}")


def digest(bars: list[dict]) -> dict | None:
    """What the page needs to know about one stock, or None when its history is too short."""
    if len(bars) < MIN_BARS:
        return None
    ch = Chart(bars)
    close, e50, e200 = ch.c[-1], ch.e50[-1], ch.e200[-1]
    adjusted = [b.get("a") or b["c"] for b in bars]  # dividends added back
    found = ch.latest_formation()
    first = max(0, len(bars) - CHART_DAYS)
    above50 = close > e50
    out = dict(close=tidy(close), asof=ch.days[-1].isoformat(), gain=(adjusted[-1 - MONTH] / adjusted[-1 - YEAR] - 1) * 100,
               above200=close > e200, above50=above50, formation=None,
               # without a formation, the average that would be lost next
               cancel=tidy(e50 if above50 else e200), cancel_is="50-day average" if above50 else "200-day average")
    if found:
        out.update(cancel=tidy(found["cancel"]), cancel_is="")
        out["formation"] = dict(kind=found["kind"], name=found["name"], day=ch.days[found["at"]].isoformat(), average=found.get("average"),
                                start=max(0, found["start"] - first), end=found["at"] - first, lo=tidy(found["lo"]), hi=tidy(found["hi"]))
    out["chart"] = dict(days=[d.isoformat() for d in ch.days[first:]],
                        **{k: [tidy(x) for x in getattr(ch, k)[first:]] for k in ("o", "h", "l", "c", "e50", "e200")})
    return out


def choose(stocks: dict[str, dict], lists: dict[str, list[str]], portfolio: str = "") -> dict:
    """The strongest stock of each list. One that leads several lists is shown once, with all of them."""
    asofs = [s["asof"] for s in stocks.values()]
    session = max(set(asofs), key=lambda d: (asofs.count(d), d)) if asofs else ""
    fresh = (date.fromisoformat(session) - timedelta(days=7)).isoformat() if session else ""
    ranked = sorted((t for t, s in stocks.items() if s["asof"] >= fresh), key=lambda t: -stocks[t]["gain"])
    place = {t: i + 1 for i, t in enumerate(ranked)}
    leaders: dict[str, list[str]] = {}
    sectors = [name for name in lists if name != portfolio]
    for name in sectors:
        best = min((t for t in lists[name] if t in place and stocks[t]["gain"] > 0 and stocks[t]["above200"]), key=place.get, default=None)
        if best:
            leaders.setdefault(best, []).append(name)
    owned = set(lists.get(portfolio, []))
    ideas = [dict(ticker=t, sectors=leaders[t], owned=t in owned, top=-(-100 * place[t] // len(ranked)), **stocks[t])
             for t in sorted(leaders, key=place.get)[:MAX_IDEAS]]
    return dict(session=session, ideas=ideas, checked=len(ranked), sectors=len(sectors))


class BuyIdeas:
    """The latest list, kept next to state.json."""

    def __init__(self, folder: Path):
        self.path = folder / "buy_ideas.json"
        self.lock = threading.Lock()
        self.pending: dict[str, dict] = {}
        self.error = ""
        self.result: dict | None = None
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("ideas"), list):
                self.result = saved
        except (OSError, ValueError):
            pass

    def collect(self, ticker: str, bars: list[dict], meta: dict) -> None:
        """Called by the watchlist scan with each ticker's prices. A day that is still trading is left out."""
        if meta.get("instrumentType") != "EQUITY":
            return
        closed = signals.last_us_close(datetime.now(timezone.utc)).date()
        found = digest([b for b in bars if b["t"] <= closed])
        if found:
            found.update(name=meta.get("longName") or meta.get("shortName") or ticker, currency=meta.get("currency") or "USD")
            with self.lock:
                self.pending[ticker] = found

    def update(self, scan: dict, lists: dict[str, list[str]], portfolio: str = "") -> None:
        """Called when the scan is done."""
        with self.lock:
            stocks, self.pending = self.pending, {}
        if len(scan["failed"]) > scan["tickers"] / 2:  # the leaders of half a watchlist would mislead: keep the last list
            self.error = "Yahoo Finance answered for fewer than half of your tickers, so this is the last complete list."
            return
        new, old = choose(stocks, lists, portfolio), self.result
        since = {i["ticker"]: i["since"] for i in (old or {}).get("ideas", [])}
        for i in new["ideas"]:
            i["since"] = since.get(i["ticker"], new["session"])
        new["first"] = (old or {}).get("first") or new["session"]
        for i in new["ideas"]:  # not on the very first list, when everything would be new
            i["new"] = new["first"] < i["since"] == new["session"]
        new["ran_at"] = datetime.now(timezone.utc).isoformat()
        self.result, self.error = new, ""
        write_text(self.path, json.dumps(new, ensure_ascii=False))

    def view(self, sig: "signals.SignalStore") -> dict:
        """For the window: without tickers you removed since, and with the earnings dates of the last scan."""
        res = self.result
        if res:
            mine = {t for ts in sig.lists.values() for t in ts}
            today = date.today().isoformat()
            soon = {r["ticker"]: r for r in (sig.result or {}).get("rows", []) if (r.get("earnings") or "") >= today}
            res = dict(res, ideas=[dict(i, earnings=soon.get(i["ticker"], {}).get("earnings"),
                                        earnings_estimated=soon.get(i["ticker"], {}).get("earnings_estimated"))
                                   for i in res["ideas"] if i["ticker"] in mine])
        return dict(busy=sig.busy, progress=list(sig.progress), lists=len(sig.lists), error=sig.error or self.error, result=res)
