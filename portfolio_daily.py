#!/usr/bin/env python3
"""My portfolio, once a day: a short-term view, a longer-term view and the risks of the whole portfolio.

Runs after each US market close, always on finished trading days, so a view doesn't flicker while the
market is open. Free data only (Yahoo Finance's public endpoints): no account, key or AI model.
Everything it knows about you (tickers, sizes, history) stays in your own data folder. Nothing here trades.

Each holding gets two views, and every check that went into them is shown:
  * Short term (days to weeks), a trend light from price only. Up = the 9-day average above the 21-day, the
    21-day above the 50-day, and the price above the 200-day. Down = the 9-day below the 21-day and the price
    below the 200-day. Anything else = Mixed. (Exponential averages, dividends added back.) Only 2x, 3x and
    inverse funds get an action from it: Keep, Tighten stop or Exit signal.
  * Long term (2 to 5 years), a verdict: Hold, Add on weakness, Review thesis or Consider exiting. It weighs
    two price checks (above the 200-day average; ahead of the S&P 500 over 12 months, leaving out the latest
    month) and two business checks (sales growing with profit or free cash flow; analysts' profit estimate
    for next year raised or cut over 90 days). Buy ratings and price targets are shown but not counted,
    because analysts rate most stocks a buy.
  * A 2x or 3x fund is judged long term on the stock behind it, and the page shows how far it drifted from it.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import signals
from storage import write_text

MARKET = "SPY"  # the S&P 500 fund: what "ahead of the market" is measured against
UP, MIXED, DOWN, NEW = "Up", "Mixed", "Down", "Too new"
HOLD, ADD, REVIEW, EXIT = "Hold", "Add on weakness", "Review thesis", "Consider exiting"
CASH = "CASH"
KEEP_DAYS = 260          # about a year of trading days in the history file
RETRY = timedelta(minutes=15)
FIGURE_TRIES = 6         # extra runs a day when company figures are missing
BUSINESS_MAX_AGE = 10    # days that company figures are reused when Yahoo doesn't send new ones


# ----------------------------------------------------------------------------
# Position sizes (optional): "NVDA 10 @ 120.50" per line
# ----------------------------------------------------------------------------
def parse_positions(text: str) -> tuple[dict[str, dict], list[str]]:
    """{'NVDA': {'shares': 10.0, 'cost': 120.5}} plus the lines that could not be read. Cost is optional.
    A line like "CASH 1500" is the cash in the account."""
    out: dict[str, dict] = {}
    bad = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        clean = line.replace("$", "")
        if re.match(r"^[^\s,]+\s*,", clean):  # NVDA, 10, 120.50
            parts = [p for p in re.split(r"[,\s@]+", clean) if p]
        else:                                 # NVDA 1,000 @ 120.50
            parts = [p for p in re.split(r"[\s@;]+", re.sub(r"(?<=\d),(?=\d{3}\b)", "", clean)) if p]
        parts = [p for p in parts if p.lower() not in {"shares", "share", "at"}]
        ticker = signals.norm_ticker(parts[0]) if parts else ""
        try:
            nums = [float(p) for p in parts[1:]]
        except ValueError:
            nums = []
        ok = (signals.TICKER_RE.match(ticker) and re.search(r"[A-Z]", ticker) and len(nums) in (1, 2)
              and all(math.isfinite(n) for n in nums) and nums[0] > 0 and (len(nums) == 1 or nums[1] >= 0))
        if not ok:
            bad.append(line)
            continue
        shares, cost = nums[0], nums[1] if len(nums) == 2 else None
        if ticker in out:  # bought in parts: add the shares and average the cost
            old = out[ticker]
            both = old["cost"] is not None and cost is not None
            cost = (old["cost"] * old["shares"] + cost * shares) / (old["shares"] + shares) if both else None
            shares += old["shares"]
        out[ticker] = dict(shares=shares, cost=cost)
    return out, bad


def positions_to_text(positions: dict[str, dict]) -> str:
    return "\n".join(f"{t} {p['shares']:.10g}" + (f" @ {p['cost']:.10g}" if p.get("cost") is not None else "")
                     for t, p in positions.items())


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
def fetch_bars(yh: "signals.Yahoo", sym: str, until: date) -> tuple[list[dict], dict]:
    """Two years of daily bars up to and including `until`. 'a' is the close with dividends added back."""
    res = yh.get(f"{signals.YF1}/v8/finance/chart/{sym}", range="2y", interval="1d")["chart"]["result"][0]
    q, meta = res["indicators"]["quote"][0], res.get("meta", {})
    adj = ((res["indicators"].get("adjclose") or [{}])[0] or {}).get("adjclose") or q.get("close") or []
    shift = meta.get("gmtoffset") or 0  # the bar's date where it trades, not in UTC
    bars: dict[date, dict] = {}
    for i, ts in enumerate(res.get("timestamp") or []):
        c = q["close"][i]
        day = datetime.fromtimestamp(ts + shift, timezone.utc).date()
        live = meta.get("regularMarketTime")
        if c is None and i == len(res["timestamp"]) - 1 and live and \
                datetime.fromtimestamp(live + shift, timezone.utc).date() == day:
            c = meta.get("regularMarketPrice")  # Yahoo sometimes leaves the newest bar empty
        if c is None or day > until:
            continue
        low = q["low"][i]
        bars[day] = dict(t=day, c=c, l=low if low is not None else c, h=q["high"][i] or c, o=q["open"][i] or c,
                         v=q["volume"][i], a=adj[i] if adj[i] is not None else c)
    return [bars[d] for d in sorted(bars)], meta


MODULES = ("financialData,defaultKeyStatistics,summaryDetail,assetProfile,earningsTrend,calendarEvents,"
           "recommendationTrend,secFilings,insiderTransactions")
FILINGS = {"8-K": "company news filed with the SEC", "10-Q": "quarterly report", "10-K": "annual report", "S-1": "share sale plan",
           "S-3": "share sale plan", "424B5": "share sale", "424B3": "share sale", "SC 13D": "a large holder's stake", "6-K": "company news filed with the SEC"}


def get_crumb(yh: "signals.Yahoo", waits=(3, 8)) -> None:
    """Yahoo's company figures need its session code ("crumb"). When it is busy it refuses one for a few seconds."""
    for wait in waits:
        if yh.crumb():
            return
        time.sleep(wait)


def fetch_business(yh: "signals.Yahoo", sym: str) -> dict:
    """Company figures, ratings, filings and the next earnings date, or {} when Yahoo doesn't answer."""
    for attempt in range(3):
        crumb = yh.crumb()
        if not crumb:
            return {}
        try:
            r = yh.s.get(f"{signals.YF2}/v10/finance/quoteSummary/{sym}", params=dict(modules=MODULES, crumb=crumb), timeout=20)
            if r.status_code in (401, 403):  # "Invalid Crumb": ask for a new one
                if yh._crumb == crumb:
                    yh._crumb = None
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(1 + 2 * attempt)
                continue
            r.raise_for_status()
            return read_business(r.json()["quoteSummary"]["result"][0])
        except Exception:
            return {}
    return {}


def fetch_basics(yh: "signals.Yahoo", sym: str) -> dict:
    """Sales growth, profit margin and free cash flow only, from a Yahoo address that needs no session code."""
    kinds = ("quarterlyOperatingRevenue", "trailingOperatingRevenue", "trailingNetIncome", "trailingFreeCashFlow")
    now = int(time.time())
    try:
        found = yh.get(f"{signals.YF2}/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}", type=",".join(kinds),
                       period1=now - 2 * 365 * 86400, period2=now)["timeseries"]["result"]
    except Exception:
        return {}
    data = {r["meta"]["type"][0]: [(date.fromisoformat(x["asOfDate"]), x["reportedValue"]["raw"]) for x in r.get(r["meta"]["type"][0]) or [] if x]
            for r in found}
    sales, year, profit, fcf = (data.get(k) or [] for k in kinds)
    out = {}
    if sales:
        day, latest = sales[-1]
        before = next((v for d, v in sales if abs((day - d).days - 365) <= 20), None)
        if before and before > 0:
            out["growth"] = latest / before - 1
    if year and profit and year[-1][0] == profit[-1][0] and year[-1][1] > 0:
        out["margin"] = profit[-1][1] / year[-1][1]
    if fcf:
        out["fcf"] = fcf[-1][1]
    return out


def read_business(r: dict) -> dict:
    def raw(v):
        v = v.get("raw") if isinstance(v, dict) else v
        return v if isinstance(v, (int, float)) and math.isfinite(v) else None

    def num(module: str, key: str):
        return raw((r.get(module) or {}).get(key))

    out = dict(sector=(r.get("assetProfile") or {}).get("sector"),
               growth=num("financialData", "revenueGrowth"), margin=num("financialData", "profitMargins"),
               fcf=num("financialData", "freeCashflow"), forward_pe=num("summaryDetail", "forwardPE"),
               target=num("financialData", "targetMeanPrice"), analysts=num("financialData", "numberOfAnalystOpinions"))
    for t in (r.get("earningsTrend") or {}).get("trend") or []:
        if t.get("period") == "+1y":
            eps = {k: raw(v) for k, v in (t.get("epsTrend") or {}).items()}
            now, old = eps.get("current"), eps.get("90daysAgo")
            if now is not None and old:
                out["revision"] = (now - old) / abs(old) * 100
    for t in (r.get("recommendationTrend") or {}).get("trend") or []:
        if t.get("period") == "0m":
            votes = {k: raw(t.get(k)) or 0 for k in ("strongBuy", "buy", "hold", "sell", "strongSell")}
            if sum(votes.values()):
                out["buy_share"] = (votes["strongBuy"] + votes["buy"]) / sum(votes.values()) * 100
                out["ratings"] = sum(votes.values())
    earn = (r.get("calendarEvents") or {}).get("earnings") or {}
    if earn.get("earningsDate"):
        out["earnings"] = earn["earningsDate"][0].get("fmt")
        out["earnings_estimated"] = bool(earn.get("isEarningsDateEstimate"))
    out["filings"] = [dict(date=f.get("date"), type=f["type"], what=FILINGS[f["type"]], title=f.get("title") or "", link=f.get("edgarUrl") or "")
                      for f in (r.get("secFilings") or {}).get("filings") or [] if f.get("type") in FILINGS and f.get("date")][:8]
    out["insider_sales"] = [dict(date=(t.get("startDate") or {}).get("fmt"), who=t.get("filerRelation") or "Insider", value=raw(t.get("value")))
                            for t in (r.get("insiderTransactions") or {}).get("transactions") or []
                            if str(t.get("transactionText", "")).startswith("Sale") and raw(t.get("value")) and (t.get("startDate") or {}).get("fmt")][:30]
    return {k: v for k, v in out.items() if v not in (None, [])}


# ----------------------------------------------------------------------------
# The two views
# ----------------------------------------------------------------------------
def pct(a: float, b: float) -> float:
    return (a / b - 1) * 100 if b else 0.0


def change_over(bars: list[dict], n: int, end: int = 0) -> float | None:
    """% change over n bars, ending `end` bars ago, dividends included."""
    if len(bars) < n + end + 1:
        return None
    return pct(bars[-1 - end]["a"], bars[-1 - end - n]["a"])


def change_since(bars: list[dict], start: date, end: date) -> float | None:
    """% change between two dates, using the last close on or before each. Works for any trading calendar."""
    def at(day):
        for b in reversed(bars):
            if b["t"] <= day:
                return b if (day - b["t"]).days <= 7 else None
        return None
    a, b = at(start), at(end)
    return pct(b["a"], a["a"]) if a and b else None


def check(ok: bool | None, text: str) -> dict:
    """ok: True speaks for the holding, False against it, None is for information only."""
    return dict(ok=ok, text=text)


def side(ok: bool) -> str:
    return "above" if ok else "below"


def short_view(bars: list[dict]) -> dict:
    """The trend light for days to weeks, from price only."""
    if len(bars) < 60:
        return dict(view=NEW, checks=[], level=None)
    c = [b["a"] for b in bars]
    last = c[-1]
    e9, e21, e50 = (signals.ema(c, n)[-1] for n in (9, 21, 50))
    slow, slow_name = (signals.ema(c, 200)[-1], "200-day") if len(c) >= 200 else (e50, "50-day")
    view = UP if e9 > e21 > e50 and last > slow else DOWN if e9 < e21 and last < slow else MIXED
    level, level_name = (e50, "50-day") if last > slow or slow_name == "50-day" else (slow, "200-day")
    r = signals.rsi(c)
    return dict(view=view, rsi=r, note="stretched" if r > 70 else "oversold" if r < 30 else "", level=level, level_name=level_name,
                checks=[check(e9 > e21, f"9-day average {side(e9 > e21)} the 21-day"),
                        check(e21 > e50, f"21-day average {side(e21 > e50)} the 50-day"),
                        check(last > slow, f"Price {side(last > slow)} its {slow_name} average ({fmt(slow)})")])


def fund_action(view: str) -> str:
    """For 2x, 3x and inverse funds only. A risk label: in ten years of data these funds fell further after an exit
    signal (1 in 20 lost 39% or more within a month, 28% after Keep), but on average they did not end lower."""
    return {UP: "Keep", DOWN: "Exit signal", MIXED: "Tighten stop"}.get(view, "")


def price_checks(bars: list[dict], market: list[dict], company: bool) -> list[dict]:
    c = [b["a"] for b in bars]
    if len(c) < 220:
        return []
    e200, end = signals.ema(c, 200)[-1], bars[-1]["t"]
    checks = [check(c[-1] > e200, f"Price {side(c[-1] > e200)} its 200-day average")]
    a, b = end - timedelta(days=365), end - timedelta(days=30)
    mine, them = change_since(bars, a, b), change_since(market, a, b)
    if mine is not None and company and them is not None:
        checks.append(check(mine > them, f"{mine:+.0f}% over the 12 months before last month, S&P 500 {them:+.0f}%"))
    elif mine is not None and not company:  # a bond or index fund isn't in a race with the S&P 500
        checks.append(check(mine > 0, f"{mine:+.0f}% over the 12 months before last month"))
    return checks


def business_checks(biz: dict) -> list[dict]:
    out = []
    g, m, fcf = biz.get("growth"), biz.get("margin"), biz.get("fcf")
    if g is not None and (m is not None or fcf is not None):
        earns = (m or 0) > 0 or (fcf or 0) > 0
        text = f"Sales {g * 100:+.0f}% vs a year ago, " + (f"{m * 100:.0f}% profit margin" if (m or 0) > 0 else
                                                          "free cash flow is positive" if earns else "losing money")
        out.append(check(g > 0 and earns, text))
    rev = biz.get("revision")
    if rev is not None:
        flat = abs(rev) < 2
        out.append(check(None if flat else rev > 0, "Analysts' profit estimate for next year is about unchanged in 90 days" if flat
                         else f"Analysts {'raised' if rev > 0 else 'cut'} next year's profit estimate {abs(rev):.0f}% in 90 days"))
    return out


def long_view(bars: list[dict], market: list[dict], biz: dict, company: bool, trend: str) -> dict:
    """The verdict for 2 to 5 years, from trend, momentum and (for companies) the business."""
    price, firm = price_checks(bars, market, company), business_checks(biz)
    info = []
    if biz.get("buy_share") is not None:
        info.append(f"{biz['buy_share']:.0f}% Buy ratings from {biz['ratings']} analysts")
    if biz.get("target"):
        info.append(f"average price target {pct(biz['target'], bars[-1]['c']):+.0f}%")
    checks = price + firm + ([check(None, (", ".join(info))[:1].upper() + ", ".join(info)[1:])] if info else [])
    if not price and not firm:
        return dict(view=NEW, why="Too little history for a long-term verdict.", checks=checks, business=False)
    if company and not firm:  # price alone can't say whether a company is worth owning for years
        return dict(view="", why="The company figures didn't load, so there is no verdict yet.", checks=checks, business=False)
    for_it, against = sum(k["ok"] is True for k in checks), sum(k["ok"] is False for k in checks)
    firm_bad = sum(k["ok"] is False for k in firm)
    score = for_it - against
    if firm_bad == 2 and score <= -3:
        view, why = EXIT, "The business and the price are both getting worse."
    elif firm_bad and score < 2:
        view, why = REVIEW, "A business check failed: is your reason for owning it still true?"
    elif score <= -2:
        view, why = REVIEW, "The price has been weak for a long time."
    elif score >= 2 and firm and not firm_bad and trend != UP:
        view, why = ADD, "The business and the longer trend are healthy, and the price has pulled back."
    elif score >= 2:
        view, why = HOLD, "The longer trend is healthy." if not firm else "The business and the longer trend are healthy."
    elif firm and not firm_bad and against:
        view, why = HOLD, "The business is healthy but the price isn't. No reason to add until it is back above its 200-day average." \
            if price and price[0]["ok"] is False else "The business is healthy; the price is behind the market."
    else:
        view, why = HOLD, "Nothing here points to a change."
    return dict(view=view, why=why, checks=checks, business=len(firm))


def fmt(v: float) -> str:
    return signals.fmt_price(v)


# ----------------------------------------------------------------------------
# Funds that multiply or bet against something
# ----------------------------------------------------------------------------
MULT = re.compile(r"\b([1-4](?:\.\d+)?)x\b", re.I)
INVERSE = re.compile(r"\b(bear|inverse)\b|\bshort\b(?![ -]?(term|duration|maturity|treasury|bond|income))", re.I)


def fund_factor(name: str, kind: str) -> float:
    """2.0 for a 2x fund, -3.0 for a 3x bear fund, -1.0 for a plain inverse fund, 1.0 for everything else."""
    if kind != "ETF":
        return 1.0
    # "Ultra-Short Income" is a bond fund, "UltraShort QQQ" bets against the Nasdaq
    ultra_short_bonds = re.search(r"ultra[ -]?short", name, re.I) and not re.search(r"proshares", name, re.I)
    m = MULT.search(name)
    if m:
        size = float(m.group(1))
    elif re.search(r"\bultrapro\b", name, re.I):
        size = 3.0
    elif re.search(r"proshares ultra", name, re.I):
        size = 2.0
    else:
        size = 1.0
    bets_against = not ultra_short_bonds and (INVERSE.search(name) or re.search(r"ultrashort", name, re.I))
    if size == 1 and bets_against and not re.search(r"proshares|direxion|inverse|bear|1x", name, re.I):
        bets_against = False  # "short" in a plain fund's name rarely means a bet against something
    return -size if bets_against else size


def fund_drift(fund: list[dict], under: list[dict], factor: float) -> dict | None:
    """What the fund did over a year against `factor` times what it tracks."""
    end = min(fund[-1]["t"], under[-1]["t"])
    start = max(end - timedelta(days=365), fund[0]["t"], under[0]["t"])
    f, u = change_since(fund, start, end), change_since(under, start, end)
    if f is None or u is None or (end - start).days < 60:
        return None
    return dict(fund=f, under=u, plain=max(-100.0, u * factor), days=(end - start).days)


# ----------------------------------------------------------------------------
# The whole portfolio
# ----------------------------------------------------------------------------
def day_returns(bars: list[dict], days: list[date]) -> list[float] | None:
    """Daily returns on the market's own trading days, so crypto and shares line up. None if days are missing."""
    px = {b["t"]: b["a"] for b in bars}
    out = []
    for prev, day in zip(days, days[1:]):
        if prev not in px or day not in px:
            return None
        out.append(px[day] / px[prev] - 1)
    return out


def mean(xs):
    return sum(xs) / len(xs)


def cov(a, b):
    ma, mb = mean(a), mean(b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (len(a) - 1)


def corr(a, b):
    d = math.sqrt(cov(a, a) * cov(b, b))
    return cov(a, b) / d if d else 0.0


def portfolio_risk(series: dict[str, list[dict]], weights: dict[str, float], market: list[dict], span: int = 251) -> dict | None:
    """Past-year behaviour of today's mix. Holdings too new to have the full span are left out and named."""
    days = [b["t"] for b in market][-span:]
    rets, left_out = {}, []
    for t in weights:
        r = day_returns(series[t], days)
        if r is None:
            left_out.append(t)
        else:
            rets[t] = r
    invested, covered = sum(weights.values()), sum(weights[t] for t in rets)
    if not rets or covered < invested / 2 or len(days) < 100:
        return None
    w = {t: weights[t] * invested / covered for t in rets}  # adds up to less than 1 when part of the account is cash
    port = [sum(w[t] * rets[t][i] for t in rets) for i in range(len(days) - 1)]
    mkt = day_returns(market, days)
    beta = cov(port, mkt) / cov(mkt, mkt)
    level, peak, drop = 1.0, 1.0, 0.0
    for r in port:
        level *= 1 + r
        peak = max(peak, level)
        drop = min(drop, level / peak - 1)
    worst = min(range(len(port)), key=lambda i: port[i])
    names, pairs = list(rets), []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            pairs.append((corr(rets[a], rets[b]), a, b))
    pairs.sort(reverse=True)
    return dict(beta=beta, vol=math.sqrt(cov(port, port) * 252) * 100, market_vol=math.sqrt(cov(mkt, mkt) * 252) * 100,
                drop=drop * 100, worst_day=port[worst] * 100, worst_date=days[worst + 1].isoformat(),
                avg_corr=mean([p[0] for p in pairs]) if pairs else None,
                twins=[dict(a=a, b=b, corr=c) for c, a, b in pairs[:3] if c >= 0.85], left_out=left_out)


def weigh(rows: list[dict], positions: dict[str, dict]) -> tuple[dict[str, float], str, list[str]]:
    """Each holding's share of the account. By value when sizes are known, else every holding counts the same."""
    good = [r for r in rows if not r.get("error")]
    sized = {r["ticker"]: positions[r["ticker"]]["shares"] * r["close"] for r in good
             if r["ticker"] in positions and r.get("currency") == "USD"}
    if sized:
        total = sum(sized.values()) + (positions.get(CASH) or {}).get("shares", 0)
        return {t: v / total for t, v in sized.items()}, "value", [r["ticker"] for r in rows if r["ticker"] not in sized]
    return ({r["ticker"]: 1 / len(good) for r in good} if good else {}), "equal", []


def summarise(rows: list[dict], series: dict[str, list[dict]], market: list[dict], positions: dict[str, dict]) -> dict:
    weights, basis, unsized = weigh(rows, positions)
    by = {r["ticker"]: r for r in rows}
    for t, w in weights.items():
        by[t]["weight"] = w * 100
    cash = 1 - sum(weights.values()) if basis == "value" else 0.0

    def change(key):
        """The account's change over a period, from what today's holdings (and cash) were worth at its start."""
        if not weights or any(by[t].get(key) is None for t in weights):
            return None
        return (1 / (cash + sum(w / (1 + by[t][key] / 100) for t, w in weights.items())) - 1) * 100

    out = dict(basis=basis, unsized=unsized, count=len(weights), day=change("day"), month=change("month"),
               market_day=change_over(market, 1), market_month=change_over(market, 21),
               geared=sum(w * 100 for t, w in weights.items() if by[t].get("factor", 1) != 1))
    if weights:
        top = max(weights, key=weights.get)
        out["largest"] = dict(ticker=top, weight=weights[top] * 100)
    if basis == "value":
        held = sum(positions[t]["shares"] * by[t]["close"] for t in weights)
        money = (positions.get(CASH) or {}).get("shares")
        out["value"] = held + (money or 0)
        if money is not None:
            out.update(cash=money, cash_pct=money / out["value"] * 100)
        if out["day"] is not None:
            out["day_money"] = out["value"] - out["value"] / (1 + out["day"] / 100)
        costed = [t for t in weights if positions[t].get("cost")]
        if costed:
            cost = sum(positions[t]["shares"] * positions[t]["cost"] for t in costed)
            now = sum(positions[t]["shares"] * by[t]["close"] for t in costed)
            out.update(gain=now - cost, gain_pct=pct(now, cost), costed=len(costed))
            for t in costed:
                by[t]["gain_pct"] = pct(by[t]["close"], positions[t]["cost"])
    sectors: dict[str, float] = {}
    for t, w in weights.items():
        s = by[t].get("sector")
        if s:
            sectors[s] = sectors.get(s, 0) + w * 100
    out["sectors"] = sorted(({"name": k, "weight": v} for k, v in sectors.items()), key=lambda x: -x["weight"])
    out["risk"] = portfolio_risk(series, weights, market)
    return out


def risk_notes(rows: list[dict], total: dict) -> list[str]:
    """Plain sentences about the mix. Sizes are only mentioned when they are known."""
    notes = []
    risk, by_value = total.get("risk"), total["basis"] == "value"
    if by_value:
        for r in sorted((r for r in rows if r.get("weight", 0) >= 20), key=lambda r: -r["weight"])[:3]:
            notes.append(f"{r['ticker']} is {r['weight']:.0f}% of the account. A 20% fall in it alone would cost about {r['weight'] * 0.2:.0f}% of the total.")
        if total["geared"] >= 10:
            notes.append(f"{total['geared']:.0f}% of the account is in 2x, 3x or inverse funds, which are built for single days, not for holding.")
    top = total["sectors"][0] if total["sectors"] else None
    if top and top["weight"] >= 50 and total["count"] >= 3:
        notes.append(f"{top['name']} is {top['weight']:.0f}% of the account" + ("" if by_value else " (counting each holding the same)")
                     + ", so one bad week for that sector hits most of it.")
    if risk and risk["beta"] >= 1.3:
        b = risk["beta"]
        notes.append(f"This mix moved about {b:.1f} times as much as the S&P 500 over the past year: a 10% market fall would point to roughly {b * 10:.0f}% down here.")
    owned = {r["ticker"] for r in rows}
    doubled = set()
    for r in rows:
        if r.get("tracks") in owned:
            doubled.add(frozenset((r["tracks"], r["ticker"])))
            notes.append(f"You own {r['tracks']} and also bet {'against' if r['factor'] < 0 else 'on'} it through {r['ticker']} ({abs(r['factor']):g}x).")
    for p in (risk or {}).get("twins", []):
        if frozenset((p["a"], p["b"])) not in doubled:
            notes.append(f"{p['a']} and {p['b']} moved almost together over the past year, so owning both spreads little risk.")
    return notes


# ----------------------------------------------------------------------------
# The next two weeks: US market holidays
# ----------------------------------------------------------------------------
def nth(year: int, month: int, weekday: int, n: int) -> date:
    """The nth weekday (Monday = 0) of a month; n = -1 is the last one."""
    if n < 0:
        last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        return last - timedelta(days=(last.weekday() - weekday) % 7)
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    m = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    n = (a + 11 * h + 22 * m) // 451
    return date(y, (h + m - 7 * n + 114) // 31, (h + m - 7 * n + 114) % 31 + 1)


def market_holidays(y: int) -> dict[date, str]:
    """Days the New York Stock Exchange is closed, by its published rules (not one-off closures)."""
    out = {nth(y, 1, 0, 3): "Martin Luther King Jr. Day", nth(y, 2, 0, 3): "Presidents' Day", easter(y) - timedelta(days=2): "Good Friday",
           nth(y, 5, 0, -1): "Memorial Day", nth(y, 9, 0, 1): "Labor Day", nth(y, 11, 3, 4): "Thanksgiving"}
    for d, name in ((date(y, 1, 1), "New Year's Day"), (date(y, 6, 19), "Juneteenth"), (date(y, 7, 4), "Independence Day"), (date(y, 12, 25), "Christmas Day")):
        if d.weekday() == 6:
            out[d + timedelta(days=1)] = name
        elif d.weekday() == 5:
            if d.month != 1:  # a Saturday New Year's Day is not moved to the Friday
                out[d - timedelta(days=1)] = name
        else:
            out[d] = name
    return out


def coming_up(rows: list[dict], session: date, days: int = 14) -> list[dict]:
    out = [dict(date=d.isoformat(), text=f"US market closed: {name}") for y in (session.year, session.year + 1)
           for d, name in market_holidays(y).items() if 0 < (d - session).days <= days]
    for r in rows:
        if 0 <= (r.get("earnings_in") if r.get("earnings_in") is not None else -1) <= days:
            who = r["ticker"] if not r.get("tracks") else f"{r['tracks']} (behind {r['ticker']})"
            out.append(dict(date=r["earnings"], text=f"{who} reports earnings" + (" (estimated date)" if r.get("earnings_estimated") else "")))
    return sorted(out, key=lambda x: x["date"])


# ----------------------------------------------------------------------------
# One holding: data, views, and a plain sentence
# ----------------------------------------------------------------------------
def resolve_underlying(yh: "signals.Yahoo", name: str, sym: str) -> str | None:
    """The ticker behind a 2x/3x or inverse fund: 'T-Rex 2X Long NVIDIA Daily Target ETF' -> 'NVDA'."""
    word = signals.fund_underlying(name, sym)
    if not word:
        return None
    try:
        quotes = yh.get(f"{signals.YF1}/v1/finance/search", q=word, quotesCount=5, newsCount=0).get("quotes", [])
    except Exception:
        return None
    for q in quotes:
        if q.get("symbol") == word and q.get("quoteType") in ("EQUITY", "ETF"):
            return word
    for q in quotes:
        full = (q.get("longname") or q.get("shortname") or "").upper()
        if q.get("quoteType") == "EQUITY" and "." not in q.get("symbol", ".") and full.startswith(word):
            return q["symbol"]
    return None


class Figures:
    """Company figures, fetched once per company in a run (a stock and its 2x fund need the same ones)."""

    def __init__(self, yh: "signals.Yahoo", until: date, old: dict[str, dict] | None = None):
        self.yh, self.until, self.old = yh, until, old or {}
        self.found: dict[str, dict] = {}
        self.locks: dict[str, threading.Lock] = {}
        self.lock = threading.Lock()

    def get(self, sym: str) -> dict:
        with self.lock:
            lock = self.locks.setdefault(sym, threading.Lock())
        with lock:
            if sym not in self.found and (self.old.get(sym) or {}).get("seen") == self.until.isoformat():  # never set on the basic figures
                self.found[sym] = self.old[sym]  # already fetched for this trading day
            if sym not in self.found:
                biz = fetch_business(self.yh, sym)
                if biz:
                    biz = dict(biz, seen=self.until.isoformat())
                else:  # Yahoo didn't answer today: these figures change about once a quarter, so recent ones will do
                    last = self.old.get(sym) or {}
                    fresh = last and (self.until - date.fromisoformat(last.get("seen", "2000-01-01"))).days <= BUSINESS_MAX_AGE
                    biz = last if fresh else dict(fetch_basics(self.yh, sym), basic=True)
                self.found[sym] = biz
            return self.found[sym]


def analyse_holding(yh: "signals.Yahoo", sym: str, market: list[dict], until: date, figures: Figures) -> tuple[dict, list[dict]]:
    bars, meta = fetch_bars(yh, sym, until)
    if len(bars) < 2:
        raise ValueError("no price history")
    if (until - bars[-1]["t"]).days > 7:
        raise ValueError("no recent price")
    kind = meta.get("instrumentType", "")
    name = meta.get("longName") or meta.get("shortName") or sym
    factor = fund_factor(name, kind)
    biz = figures.get(sym) if kind == "EQUITY" else {}
    short = short_view(bars)
    row = dict(ticker=sym, name=name, kind=kind, currency=meta.get("currency", "USD"), close=bars[-1]["c"], asof=bars[-1]["t"].isoformat(),
               day=change_over(bars, 1), month=change_over(bars, 21), from_high=pct(bars[-1]["a"], max(b["a"] for b in bars[-252:])),
               factor=factor, short=short)
    row["big_move"] = row["day"] is not None and abs(row["day"]) > 5 * max(1, abs(factor))
    company = kind == "EQUITY"
    if factor == 1:
        row["long"] = long_view(bars, market, biz, company, short["view"])
    else:
        short["action"] = fund_action(short["view"])
        row["long"] = dict(view="", why="This kind of fund resets every day, so it isn't built to be held for years.", checks=[], business=False)
        under = resolve_underlying(yh, name, sym)
        if under:
            row["tracks"] = under
            try:
                ubars, umeta = fetch_bars(yh, under, until)
                row["drift"] = fund_drift(bars, ubars, factor)
                if factor > 0:
                    company = umeta.get("instrumentType") == "EQUITY"
                    biz = figures.get(under) if company else {}
                    row["long"] = long_view(ubars, market, biz, company, short_view(ubars)["view"])
                    row["long"]["why"] = f"For {under} itself, not this fund: {row['long']['why']}"
            except Exception:
                pass
    row.update(biz=biz, sector=biz.get("sector"), company=company)
    if biz.get("earnings"):
        try:
            row["earnings_in"] = (date.fromisoformat(biz["earnings"]) - until).days
            row.update(earnings=biz["earnings"], earnings_estimated=biz.get("earnings_estimated", False))
        except ValueError:
            pass
    row["filings"] = [f for f in biz.get("filings", []) if 0 <= (until - date.fromisoformat(f["date"])).days <= 7]
    sales = [s for s in biz.get("insider_sales", []) if 0 <= (until - date.fromisoformat(s["date"])).days <= 14]
    if sum(s["value"] for s in sales) >= 1e6:
        row["insiders"] = dict(value=sum(s["value"] for s in sales), who=sorted({s["who"] for s in sales}))
    return row, bars


# ----------------------------------------------------------------------------
# What changed, what needs attention, and the notification
# ----------------------------------------------------------------------------
def changes(rows: list[dict], before: dict | None) -> list[dict]:
    """Trend lights that turned Up or Down (or stopped being Down) and new long-term verdicts since the last trading day."""
    out = []
    old = (before or {}).get("views") or {}
    for r in rows:
        prev = old.get(r["ticker"])
        if r.get("error") or not prev:
            continue
        now, was = r["short"]["view"], prev.get("short")
        if was and now != was and NEW not in (now, was) and (now in (UP, DOWN) or was == DOWN):
            out.append(dict(ticker=r["ticker"], term="short", now=now, was=was))
        now, was = r["long"]["view"], prev.get("long")
        # company figures (partly) missing on one of the days: the two verdicts aren't comparable
        if was and now and now != was and NEW not in (now, was) and prev.get("business") == r["long"]["business"]:
            out.append(dict(ticker=r["ticker"], term="long", now=now, was=was))
    return out


# A headline reports something that happened, not an opinion piece about the share.
EVENT = re.compile(r"\b(reports?|posts?|reported|announces?|beats?|miss(es|ed)?|tops|raises?|raised|cuts?|lowers?|warns?|upgrade[sd]?|downgrade[sd]?"
                   r"|initiate[sd]?|reiterates?|acquires?|acquired|to (buy|acquire|merge|sell)|agrees|merger|files?|filed|prices|resigns?|steps? down|appoints?|names"
                   r"|sues?|sued|probe[sd]?|investigat\w+|subpoena\w*|approv\w+|recalls?|rejects?|wins?|awarded|signs?|lays? off|layoffs|delist\w*|bankrupt\w*)\b", re.I)
OPINION = re.compile(r"\?|\bhow\b|\bwhy\b|\bhere'?s\b|here is|take profits|buy more|to watch|shares? (sold|bought|acquired) by|sells? \d|holders|options|outlook 20|commentary|what it means|\bcould\b|does not|analysis:|valuation", re.I)
NEWS_DAYS = 2


def event_news(items: list[dict], now: datetime) -> list[dict]:
    """The holding's headlines from the past two days that report an event. The page still lists the others."""
    cut = (now - timedelta(days=NEWS_DAYS)).isoformat()
    return [n for n in items if n.get("published", "") >= cut and EVENT.search(n["title"]) and not OPINION.search(n["title"])]




def attention(rows: list[dict], changed: list[dict], news: dict[str, list[dict]] | None = None, now: datetime | None = None) -> list[dict]:
    """What is worth a look today, most urgent first. `news` holds the headlines that matter per holding."""
    out = []
    news = news or {}
    good = {r["ticker"]: r for r in rows if not r.get("error")}
    used = set()

    def add(rank, ticker, tone, text, item=None):
        out.append(dict(rank=rank, ticker=ticker, tone=tone, text=text,
                        headline=(item or {}).get("title"), source=(item or {}).get("source"), link=(item or {}).get("link")))
        if item:
            used.add(item.get("title"))

    for t, r in good.items():
        first = next((n for n in news.get(t) or [] if r["big_move"]), None)
        soon = r.get("earnings_in")
        if soon is not None and 0 <= soon <= 3:
            when = "today" if soon == 0 else f"on {day_name(r['earnings'])}"
            add(0, t, "warn", f"{r['tracks'] + ' ' if r.get('tracks') else ''}reports earnings {when}{' (estimated date)' if r.get('earnings_estimated') else ''}. Decide your size before, not after.")
        if r["big_move"]:
            add(1, t, "good" if r["day"] > 0 else "bad", f"moved {r['day']:+.1f}% in one day." + ("" if first else " No headline found that explains it."), first)
        if r["short"].get("action") == "Exit signal" and not any(c["ticker"] == t and c["term"] == "short" for c in changed):
            add(5, t, "bad", "is still on an exit signal: price below its 200-day average, trend down. Falls run deeper in this state.")
    for c in changed:
        r = good[c["ticker"]]
        if c["term"] == "short":
            act = r["short"].get("action")
            text = f"short-term trend went from {c['was']} to {c['now']}." + (f" For this fund that means: {act}." if act else "")
            add(1 if act == "Exit signal" else 3, c["ticker"], {UP: "good", DOWN: "bad"}.get(c["now"], ""), text)
        else:
            add(2, c["ticker"], "bad" if c["now"] in (EXIT, REVIEW) else "good" if c["now"] == ADD else "", f"long-term verdict went from {c['was']} to {c['now']}. {r['long']['why']}")
    for t, r in good.items():
        for f in r.get("filings", [])[:1]:
            share_sale = "share sale" in f["what"]
            add(2 if share_sale else 4, t, "bad" if share_sale else "", f"filed {article(f['type'])} {f['type']} ({f['what']}) on {day_name(f['date'])}.",
                dict(title=f["title"], source="SEC filing", link=f["link"]))
        if r.get("insiders"):
            add(6, t, "", f"insiders sold ${r['insiders']['value'] / 1e6:.1f}M of shares in two weeks. Often planned long ahead, so a weak sign alone.")
        d = r.get("drift")
        if d and d["fund"] < d["plain"] - 10:
            add(7, t, "bad", f"did {d['fund']:+.0f}% in {round(d['days'] / 30.4)} months while {r['tracks']} did {d['under']:+.0f}%. {r['factor']:g}x of that would be {d['plain']:+.0f}%: daily resets cost the rest.")
        if r["kind"] == "EQUITY" or r.get("biz"):  # headlines about index funds and coins are about their market, not an event
            for n in [n for n in event_news(news.get(t) or [], now or datetime.now(timezone.utc)) if n["title"] not in used][:1]:
                add(3, t, n.get("tone") or "", f"{(n.get('why') or 'company').lower()} news.", n)
    return sorted(out, key=lambda x: x["rank"])


def article(word: str) -> str:
    return "an" if word[:1] in "8AEFHILMNORSX" else "a"


def day_name(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def market_line(market: list[dict], vix: float | None) -> str:
    s = short_view(market)
    text = f"S&P 500 short-term trend: {s['view']}, {side(s['checks'][2]['ok'])} its 200-day average."
    if vix is None:
        return text
    mood = "calm" if vix < 16 else "normal" if vix < 22 else "nervous" if vix < 30 else "fearful"
    return f"{text} VIX fear gauge {vix:.0f} ({mood})."


def notification(res: dict) -> tuple[str, str]:
    t = res["total"]
    title = f"Portfolio, {day_name(res['session'])}"
    if t["day"] is not None:
        title += f": {t['day']:+.1f}% (S&P 500 {t['market_day']:+.1f}%)"
    first: dict[str, str] = {}
    for a in res["attention"]:
        if a["rank"] <= 4 and a["ticker"] not in first:
            first[a["ticker"]] = a["headline"] if a["headline"] and a["rank"] >= 3 else a["text"].split(". ")[0].rstrip(".")
    bits = [f"{k}: {v}" for k, v in list(first.items())[:3]]
    body = ". ".join(bits) + "." if bits else "Nothing on your holdings needs a decision today."
    if len(first) > 3:
        body += f" {len(first) - 3} more in the app."
    return title, body


# ----------------------------------------------------------------------------
# The daily run
# ----------------------------------------------------------------------------
def analyse_portfolio(tickers: list[str], positions: dict[str, dict], history: list[dict] | None = None, now: datetime | None = None,
                      old_rows: list[dict] | None = None, news: dict[str, list[dict]] | None = None,
                      yh: "signals.Yahoo | None" = None, workers: int = 6) -> dict:
    yh = yh or signals.Yahoo()
    now = now or datetime.now(timezone.utc)
    closed = signals.last_us_close(now).date()
    market, _ = fetch_bars(yh, MARKET, closed)
    if len(market) < 220:
        raise ValueError("Yahoo sent too little S&P 500 history")
    session = market[-1]["t"]  # the last day the US market really traded, so holidays are skipped
    try:
        vix = fetch_bars(yh, "^VIX", session)[0][-1]["c"]
    except Exception:
        vix = None
    get_crumb(yh)
    figures = Figures(yh, session, {r.get("tracks") or r["ticker"]: r["biz"] for r in old_rows or [] if (r.get("biz") or {}).get("seen")})
    series: dict[str, list[dict]] = {}

    def one(sym: str) -> dict:
        try:
            row, bars = analyse_holding(yh, sym, market, session, figures)
            series[sym] = bars
            return row
        except Exception as exc:
            return dict(ticker=sym, error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(one, list(dict.fromkeys(tickers))))
    if rows and sum(1 for r in rows if r.get("error")) > len(rows) / 2:
        raise ValueError("Yahoo answered for fewer than half of your holdings")
    total = summarise(rows, series, market, positions)
    before = next((d for d in reversed(history or []) if d["session"] < session.isoformat()), None)
    changed = changes(rows, before)
    return dict(ran_at=now.isoformat(), session=session.isoformat(), rows=rows, total=total, changes=changed, missing=[r["ticker"] for r in rows if r.get("company") and r["biz"].get("basic")],
                compared_with=before["session"] if before else None, attention=attention(rows, changed, news, now),
                coming=coming_up(rows, session), notes=risk_notes(rows, total), market=market_line(market, vix))


def _read(path: Path, kind: type):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, kind) else kind()
    except (OSError, ValueError):
        return kind()


class DailyPortfolio:
    """Position sizes, the latest analysis and one line per trading day, kept next to state.json."""

    def __init__(self, folder: Path):
        self.pos_path = folder / "positions.json"
        self.day_path = folder / "portfolio_daily.json"
        self.crumb_path = folder / "yahoo.json"
        self.lock = threading.Lock()
        self.busy = False
        self.error = ""
        self.tried: datetime | None = None
        self.figure_tries = 0
        self.positions: dict[str, dict] = {
            t: p for t, p in _read(self.pos_path, dict).items() if isinstance(p, dict) and isinstance(p.get("shares"), (int, float))}
        saved = _read(self.day_path, dict)
        self.result: dict | None = saved.get("result")
        self.history: list[dict] = saved.get("history") or []
        self.notified: str = saved.get("notified") or ""

    def connect(self) -> "signals.Yahoo":
        """A Yahoo session that starts with the code that worked last time, so it rarely has to ask for a new one."""
        yh, last = signals.Yahoo(), _read(self.crumb_path, dict)
        if isinstance(last.get("crumb"), str) and isinstance(last.get("cookies"), dict):
            yh._crumb = last["crumb"]
            for name, value in last["cookies"].items():
                yh.s.cookies.set(name, value, domain=".yahoo.com")
        return yh

    def save_positions(self, text: str) -> dict[str, dict]:
        found, bad = parse_positions(text)
        if bad:
            raise ValueError("Can't read: " + "; ".join(bad[:3]) + ". Write one per line, like NVDA 10 @ 120.50.")
        self.positions = found
        write_text(self.pos_path, json.dumps(found))
        return found

    def due(self, tickers: list[str], now: datetime | None = None) -> bool:
        """After each US close, and straight away when the holdings or their sizes changed."""
        if self.busy or not tickers:
            return False
        now = now or datetime.now(timezone.utc)
        if self.tried and now - self.tried < RETRY and self.error:
            return False
        r = self.result
        if not r or r.get("tickers") != tickers or r.get("sizes") != self.positions:
            return True
        ran = datetime.fromisoformat(r["ran_at"])
        if ran < signals.last_us_close(now):
            return True
        return bool(r.get("missing")) and self.figure_tries < FIGURE_TRIES and now - ran >= RETRY

    def run(self, tickers: list[str], after=None, news: dict[str, list[dict]] | None = None, wait: bool = False, now: datetime | None = None) -> bool:
        """`after(result)` is called once for each trading day, for the notification."""
        with self.lock:
            if self.busy or not tickers:
                return False
            self.busy = True

        def go():
            self.tried = now or datetime.now(timezone.utc)
            try:
                yh = self.connect()
                sizes = {t: dict(p) for t, p in self.positions.items()}
                res = analyse_portfolio(tickers, sizes, self.history, self.tried, (self.result or {}).get("rows"), news, yh)
                res.update(tickers=list(tickers), sizes=sizes)
                line = dict(session=res["session"], day=res["total"]["day"], market_day=res["total"]["market_day"], changes=res["changes"],
                            views={r["ticker"]: dict(short=r["short"]["view"], long=r["long"]["view"], business=r["long"]["business"])
                                   for r in res["rows"] if not r.get("error")})
                self.history = ([d for d in self.history if d["session"] != res["session"]] + [line])
                self.history = sorted(self.history, key=lambda d: d["session"])[-KEEP_DAYS:]
                again = self.result and self.result.get("session") == res["session"]
                self.figure_tries = self.figure_tries + 1 if again and res["missing"] else 0
                self.result, self.error = res, ""
                fresh = res["session"] > self.notified
                if fresh:
                    self.notified = res["session"]
                write_text(self.day_path, json.dumps(dict(result=res, history=self.history, notified=self.notified), ensure_ascii=False))
                if yh._crumb and any((r.get("biz") or {}).get("seen") == res["session"] for r in res["rows"]):
                    write_text(self.crumb_path, json.dumps(dict(crumb=yh._crumb, cookies=yh.s.cookies.get_dict())))
                if fresh and after:
                    after(res)
            except Exception as exc:
                self.error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            finally:
                self.busy = False

        t = threading.Thread(target=go, daemon=True)
        t.start()
        if wait:
            t.join()
        return True

    def view(self, tickers: list[str]) -> dict:
        """For the window. Holdings you removed since the last run are left out at once."""
        res = self.result
        if res:
            res = {k: v for k, v in res.items() if k not in ("tickers", "sizes")}
            res["rows"] = [r for r in res["rows"] if r["ticker"] in tickers]
            res["attention"] = [a for a in res["attention"] if a["ticker"] in tickers]
            res = res if res["rows"] else None
        return dict(busy=self.busy, error=self.error, result=res, positions_text=positions_to_text(self.positions),
                    history=[{k: d.get(k) for k in ("session", "day", "market_day", "changes")} for d in self.history[-30:]][::-1])
