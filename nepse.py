#!/usr/bin/env python3
"""NEPSE: your Nepal shares, from the messages your broker already sends you.

Paste the "Purchased on ..." and "Sold on ..." messages, any number at once, old or new. The app keeps the trades,
works out the average cost, fees, tax and profit, checks each trade against rules that were tested on NEPSE's own
history, and follows the news, notices, results and dividends of what you hold. Plain rules only: no AI, no account
and no key. Nothing here logs in to a broker or places a trade. Your trades stay in your own data folder.

Free data, both MIT licensed and read as plain files from GitHub:
  * github.com/Shubhamnpk/yonepse: prices during the day, company notices, results and dividends
  * github.com/binayabaral/nepal-market-data: daily price history

What was tested (about 270 NEPSE shares that traded enough, every trading day from June 2018 to December 2026, each
compared with the average share on the same day). About 60 chart rules and a machine-learning model (LightGBM) went in:
  * Falling on its own: a share that fell 15% in a month, or closed under its lower Bollinger band, while the NEPSE index
    had not lost 3% that month. It did 1 to 2% worse over the next month and about 3% worse over three (95% range 1.4 to
    4.7%), with the same sign in 2018-20, 2021-22, 2023-24 and 2025-26. The one result that held up in every check.
  * Falling together with the whole market: no worse than other shares afterwards, so it doesn't count against a buy.
  * Strong (above the 200-day average and within 10% of the one-year high): +3.8% over the next month against +1.5% for
    all shares. Much of that is the market itself rising; against shares on the same day the lead was 0.7%.
  * Downtrend (9-day average under the 21-day, price under the 200-day): +0.4% over the next month.
  * A one-day jump of more than 5%: buying after it did worse than other shares in 30 of 35 quarters, but the size of the
    effect depends on how you average, so it only takes a "good" entry down to "fair".
  * New listings: no dependable difference, only bigger swings.
  * MACD, Supertrend, RSI, Ichimoku, moving-average crosses, volume breakouts and LightGBM: nothing dependable. Not used.
These are averages over many shares and small: buying and selling once costs about 1%.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import threading
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

import ai
import holdings_photo
import nepse_look
import portfolio_daily as pd
import signals
from storage import write_text

LIVE = "https://raw.githubusercontent.com/Shubhamnpk/yonepse/main/data"
PAST = "https://raw.githubusercontent.com/binayabaral/nepal-market-data/main/data/nepse"
NEPAL = timezone(timedelta(hours=5, minutes=45))
INDEX = "NEPSE_INDEX"

STRONG, STEADY, WEAK, FALLING, NEW = "Strong", "Steady", "Weak trend", "Falling", "Newly listed"
GOOD, FAIR, POOR, EARLY = "Good", "Fair", "Weak", "Early"  # entries are good, fair or weak; exits good, fair or early
NEW_DAYS = 130        # trading days during which a share counts as newly listed
EARLY_DAYS = 10       # trading days before a result says anything about a trade meant to last months
FLIP_DAYS = 10        # sold this soon after buying = a quick flip
SMALL_COST = 1.3      # % of the amount that buying and selling may cost before the trade counts as too small
BIG_DAY = 5.0


# ----------------------------------------------------------------------------
# Fees and tax
# ----------------------------------------------------------------------------
def commission(amount: float) -> float:
    """Broker's commission on one share's trade: the whole amount at the rate of its slab, Rs 10 at least."""
    for limit, rate in ((50_000, .0036), (500_000, .0033), (2_000_000, .0031), (10_000_000, .0027)):
        if amount <= limit:
            return max(10.0, amount * rate)
    return amount * .0024


SEBON_FEE, DP_FEE = .00015, 25.0


def trade_fee(amount: float) -> float:
    """Commission, SEBON fee and the Rs 25 DP charge. Checked against real bills to the paisa."""
    return commission(amount) + amount * SEBON_FEE + DP_FEE


def tax_rate(held_days: int | None, sold: date) -> float:
    """Capital gains tax for individuals on listed shares. When the holding time isn't known: the higher rate."""
    long = held_days is not None and held_days > 365
    if sold >= date(2026, 9, 22):
        return .0375 if long else .05
    return .05 if long else .075


# ----------------------------------------------------------------------------
# Reading what you paste
# ----------------------------------------------------------------------------
SYM = r"[A-Z][A-Z0-9]{1,14}(?:[-/][A-Z0-9]{1,8})?"
NUM = r"\d[\d,]*(?:\.\d+)?"
DAY = r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
MSG = re.compile(rf"(?:\bB\.?\s*No\.?\s*[:.]?\s*(\d{{1,3}})\b\W*)?\b(purchased|bought|sold)\s+on\s*:?\s*({DAY})", re.I)
LEG = re.compile(rf"\b({SYM})\s*[-:]?\s*({NUM})\s*(?:kitta|shares?|units?)?\s*@\s*(?:Rs\.?\s*|NPR\s*)?({NUM})", re.I)
BILL = re.compile(rf"\bB(?:ill)?\.?\s*Am(?:oun)?t\.?\s*[:.]?\s*(?:Rs\.?\s*|NPR\s*)?({NUM})", re.I)
TYPED = re.compile(rf"^\s*(bought|buy|purchased|sold|sell)\s+({SYM})\s+({NUM})\s*(?:kitta|shares?)?\s*(?:@|at)\s*(?:Rs\.?\s*)?({NUM})(?:\s+(?:on\s+)?({DAY}))?\s*$", re.I)
HELD = re.compile(rf"^\s*(?:\d{{1,3}}[.)]?\s+)?({SYM})[\s:]+({NUM})\s*(?:kitta|shares?|units?)?(?:\s*(?:@|at\b)?\s*(?:Rs\.?\s*)?({NUM}))?(?:\s+(?:Rs\.?\s*)?{NUM})*\s*$", re.I)
BOILER = re.compile(r"please|transfer|amount|edis|wacc|branch|penalty|dear|regard|thank|a/c", re.I)


def num(text: str) -> float:
    return float(text.replace(",", ""))


def read_day(text: str, today: date) -> date:
    y, m, d = (int(x) for x in re.split(r"[-/.]", text))
    if y >= 2070:
        raise ValueError(f"{text} looks like a Nepali date. Write it as an English date, like {today.isoformat()}.")
    try:
        day = date(y, m, d)
    except ValueError:
        raise ValueError(f"{text} is not a date.") from None
    if day > today:
        raise ValueError(f"{text} is in the future.")
    if y < 1994:
        raise ValueError(f"{text} is too old.")
    return day


def message_id(side: str, day: str, broker: str, legs: list[dict]) -> str:
    key = "|".join([side, day, broker] + sorted(f"{g['symbol']}:{g['qty']:g}:{g['price']:g}" for g in legs))
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def bill_for(legs: list[dict]) -> float:
    return sum(g["qty"] * g["price"] + trade_fee(g["qty"] * g["price"]) for g in legs)


def rs(v: float) -> str:
    """12345678.9 -> Rs 1,23,45,679, the way amounts are written in Nepal."""
    n = f"{abs(v):.0f}"
    head, tail = n[:-3], n[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return ("−" if v <= -0.5 else "") + "Rs " + (head + "," + tail if head else tail)


def parse(text: str, today: date, known: set[str] | None = None) -> dict:
    """Finds broker messages, trades you typed and holdings lines ("NABIL 100 @ 512.30") in any mix of text. A holdings line counts from today, or from its date
    when it ends with one ("NABIL 100 @ 512.30 on 2026-12-01").
    {'messages': [...], 'holdings': [...], 'unread': [lines], 'warnings': [sentences]}. Your client code and
    the broker's bank account, which the messages contain, are not kept."""
    text = text.replace("&amp;", "&").replace("\r", "\n").replace("\u00a0", " ").replace("＠", "@")
    out = dict(messages=[], holdings=[], unread=[], warnings=[])
    marks = list(MSG.finditer(text))
    loose = [text[:marks[0].start()] if marks else text]

    def symbol(raw: str) -> str:
        s = raw.upper().replace("/", "-")
        if known and s not in known:
            hint = f"{s} is not a NEPSE symbol the app knows. Check the spelling: it has no price for it."
            if hint not in out["warnings"]:
                out["warnings"].append(hint)
        return s

    for m, nxt in zip(marks, marks[1:] + [None]):
        body = text[m.end():nxt.start() if nxt else len(text)]
        side = "sell" if m[2].lower() == "sold" else "buy"
        # the shares are inside the brackets; a message without them is read up to the end of its line
        shares = re.match(r"[^()\n]{0,80}\(([^)]*)\)", body) or re.match(r"[^()\n]{0,80}\((.*?)(?=\n\s*\n|$)", body, re.S) or re.match(r"(.*)", body)
        legs = [dict(symbol=symbol(g[1]), qty=num(g[2]), price=num(g[3])) for g in LEG.finditer(shares[1]) if num(g[2]) > 0 and num(g[3]) > 0]
        cut = "(" in shares[0] and not shares[0].endswith(")")
        rest = body[shares.end():]
        loose.append(rest.partition("\n")[2])
        label = f"{'Sold' if side == 'sell' else 'Purchased'} on {m[3]}"
        try:
            day = read_day(m[3], today)
        except ValueError as exc:
            out["warnings"].append(f"Not added, {label}: {exc}")
            continue
        if not legs:
            out["warnings"].append(f"Not added, {label}: no shares found in that message.")
            continue
        if shares[1].count("@") > len(legs):
            out["warnings"].append(f"{label}: one of the shares could not be read. Compare it with the message.")
        bill = BILL.search(rest)
        bill = num(bill[1]) if bill else None
        if cut:
            out["warnings"].append(f"{label}: the message looks cut off after {legs[-1]['symbol']}. If shares are missing, delete it below and paste the whole message.")
        elif bill and side == "buy":
            due = bill_for(legs)
            if abs(due - bill) > max(80.0, due * .002):
                out["warnings"].append(f"{label}: the shares add up to {rs(due)} with fees but the bill says {rs(bill)}. Check that no share is missing.")
        broker = m[1] or ""
        out["messages"].append(dict(id=message_id(side, day.isoformat(), broker, legs), side=side, date=day.isoformat(),
                                    broker=broker, bill=bill if side == "buy" else None, legs=legs))
    for line in "\n".join(loose).splitlines():
        line = line.strip().strip("|")
        if not line:
            continue
        typed = TYPED.match(line)
        if typed:
            try:
                day = read_day(typed[5], today) if typed[5] else today
            except ValueError as exc:
                out["warnings"].append(f"Not added, {line}: {exc}")
                continue
            side = "sell" if typed[1].lower() in ("sold", "sell") else "buy"
            legs = [dict(symbol=symbol(typed[2]), qty=num(typed[3]), price=num(typed[4]))]
            if legs[0]["qty"] > 0 and legs[0]["price"] > 0:
                out["messages"].append(dict(id=message_id(side, day.isoformat(), "", legs), side=side, date=day.isoformat(), broker="", bill=None, legs=legs))
                continue
        when = today
        dated = re.search(rf"\s+(?:on|as of|from)\s+({DAY})\s*$", line, re.I)
        if dated:
            try:
                when, line = read_day(dated[1], today), line[:dated.start()]
            except ValueError as exc:
                out["warnings"].append(f"Not added, {line}: {exc}")
                continue
        # "NABIL, 100, 512.30": commas between the fields, not inside the numbers
        plain = re.sub(r"\s*[;|\t]\s*", " ", line)
        if re.match(rf"^{SYM}\s*,", plain, re.I):
            plain = re.sub(r"\s*,\s*", " ", plain)
        held = HELD.match(plain)
        if held and (held[1].upper().replace("/", "-") in known if known else held[1] == held[1].upper()):
            price = num(held[3]) if held[3] else None
            out["holdings"].append(dict(symbol=held[1].upper().replace("/", "-"), qty=num(held[2]), cost=price or None, date=when.isoformat()))
        elif not BOILER.search(line) and re.search(r"[A-Za-z]{2}", line):
            out["unread"].append(line[:120])
    return out


# ----------------------------------------------------------------------------
# Prices
# ----------------------------------------------------------------------------
def read_history(text: str) -> list[dict]:
    """Daily bars from the history file. 'k' is what the exchange took off the price that day for bonus or right
    shares: 0.80 means yesterday's 500 became 400 before trading began. It comes from the day's official % change."""
    bars: list[dict] = []
    for r in csv.DictReader(io.StringIO(text)):
        def f(key):
            try:
                v = float(r.get(key) or "nan")
            except ValueError:
                return None
            return v if math.isfinite(v) else None
        try:
            day = date.fromisoformat((r.get("published_date") or "")[:10])
        except ValueError:
            continue
        c = f("close")
        if not c or c <= 0 or (bars and day <= bars[-1]["t"]):
            continue
        bars.append(bar(day, c, f("open"), f("high"), f("low"), f("traded_quantity"), f("per_change"), bars[-1] if bars else None))
    return bars


def bar(day: date, c: float, o=None, h=None, low=None, v=None, change=None, prev: dict | None = None) -> dict:
    k = 1.0
    if prev:
        if change is not None and change > -99 and day >= date(2018, 6, 1):  # earlier files hold wrong % changes
            k = c / (1 + change / 100) / prev["c"]
        if not .2 < k < .985:
            k = 1.0
        if k == 1 and c / prev["c"] < .83:  # further than a share may fall in a day: an adjustment without a record
            k = c / prev["c"]
    return dict(t=day, c=c, o=o or c, h=max(h or c, c), l=min(low or c, c), v=v or 0, k=k)


def adjust(bars: list[dict]) -> list[dict]:
    """Adds 'a', 'ah', 'al' (close, high, low with bonus and right shares taken out) and 'x' (the factor between them)."""
    x = 1.0
    for b in reversed(bars):
        b["x"], b["a"], b["ah"], b["al"] = x, b["c"] * x, b["h"] * x, b["l"] * x
        x *= b["k"]
    return bars


def at(bars: list[dict], day: date) -> int:
    """Index of the last bar on or before a day, or -1."""
    return bisect_right(bars, day, key=lambda b: b["t"]) - 1


class Chart:
    """A share's averages for every day, so a trade can be judged with only what was known at the time."""

    def __init__(self, bars: list[dict]):
        self.bars = bars
        self.a = [b["a"] for b in bars]
        self.e9, self.e21, self.e50, self.e200 = (signals.ema(self.a, n) for n in (9, 21, 50, 200))

    def facts(self, i: int, index: "Chart | None" = None) -> dict | None:
        """What the tested rules say about the share on day i, next to the NEPSE index on that day."""
        if i < 0 or i >= len(self.a):
            return None
        a, n = self.a, i + 1
        last = a[i]
        out = dict(day=self.bars[i]["t"].isoformat(), n=n, change=pd.pct(last, a[i - 1]) if i else 0.0,
                   month=pd.pct(last, a[i - 21]) if n > 21 else None)
        band = None
        if n >= 20:
            win = a[i - 19:i + 1]
            mid = sum(win) / 20
            band = mid - 2 * math.sqrt(sum((v - mid) ** 2 for v in win) / 20)
        fell = (out["month"] is not None and out["month"] < -15) or (band is not None and last < band)
        k = at(index.bars, self.bars[i]["t"]) if index else -1
        out["market_month"] = pd.pct(index.bars[k]["c"], index.bars[k - 21]["c"]) if k >= 21 else None
        out["falling"] = fell and out["market_month"] is not None and out["market_month"] > -3
        out["fell_with_market"] = fell and out["market_month"] is not None and out["market_month"] <= -3
        out["jumped"] = out["change"] > BIG_DAY
        out["new"] = n < NEW_DAYS
        out.update(above50=last > self.e50[i], gap50=pd.pct(last, self.e50[i])) if n >= 50 else out.update(above50=None, gap50=None)
        if n >= 200:
            high = max(b["ah"] for b in self.bars[max(0, i - 249):i + 1])
            out.update(above=last > self.e200[i], gap200=pd.pct(last, self.e200[i]), from_high=pd.pct(last, high))
            out["strong"] = out["above"] and last > .9 * high
            out["weak"] = self.e9[i] < self.e21[i] and not out["above"]
        else:
            out.update(above=None, gap200=None, from_high=None, strong=False, weak=False)
        out["state"] = FALLING if out["falling"] else NEW if out["new"] else WEAK if out["weak"] else STRONG if out["strong"] else STEADY
        return out


def entry(f: dict | None) -> dict:
    """Good, fair or weak moment to buy, by the tested rules, with the reasons."""
    if not f:
        return dict(verdict="", checks=[])
    checks = []
    if f["falling"]:
        fell = f"down {abs(f['month']):.0f}% in a month" if (f["month"] or 0) < -15 else "at the bottom of its range after a sharp fall"
        checks.append(pd.check(False, f"It was falling on its own ({fell}) while NEPSE was not. Such shares did about 3% worse than others over the next 3 months, in every period tested."))
    elif f["fell_with_market"]:
        checks.append(pd.check(None, "It had fallen together with the whole market. In the tests such shares did as well as others afterwards."))
    if f["jumped"]:
        checks.append(pd.check(False, f"It had just jumped {f['change']:.0f}% in one day. Buying after a jump did worse than other shares in 30 of the 35 quarters tested."))
    if f["new"]:
        checks.append(pd.check(None, f"It was newly listed ({f['n']} trading days), so there is too little history for the trend rules. Expect bigger swings."))
    if f["weak"]:
        checks.append(pd.check(False, f"It was in a downtrend, {abs(f['gap200']):.0f}% below its 200-day average. Such shares gained 0.4% on average over the next month, against 3.8% for strong ones."))
    if f["strong"]:
        checks.append(pd.check(True, f"It was above its 200-day average and within {max(1, abs(f['from_high'])):.0f}% of its one-year high. Such shares gained 3.8% on average over the next month, against 1.5% for all shares."))
    elif f["above"] is not None and not f["weak"]:
        checks.append(pd.check(True if f["above"] else None, f"It was {abs(f['gap200']):.0f}% {'above' if f['above'] else 'below'} its 200-day average and {abs(f['from_high']):.0f}% under its one-year high."))
    verdict = POOR if f["falling"] or f["weak"] else GOOD if f["strong"] and not f["jumped"] else FAIR
    return dict(verdict=verdict, checks=checks)


def leaving(f: dict | None) -> dict:
    """Good, fair or early moment to sell, by the same rules turned around."""
    if not f:
        return dict(verdict="", checks=[])
    if f["falling"]:
        return dict(verdict=GOOD, checks=[pd.check(True, "It was falling on its own while NEPSE was not. Such shares did about 3% worse than others over the next 3 months, so leaving fits the tests.")])
    if f["jumped"]:
        return dict(verdict=GOOD, checks=[pd.check(True, f"You sold after a one-day jump of {f['change']:.0f}%. After such a jump shares did worse than others in 30 of the 35 quarters tested.")])
    if f["weak"]:
        return dict(verdict=GOOD, checks=[pd.check(True, f"It was in a downtrend, {abs(f['gap200']):.0f}% below its 200-day average. Such shares gained only 0.4% on average over the next month.")])
    if f["strong"]:
        return dict(verdict=EARLY, checks=[pd.check(False, f"It was still strong: above its 200-day average and within {max(1, abs(f['from_high'])):.0f}% of its one-year high. Shares like that gained the most in the tests: 3.8% on average over the next month.")])
    if f["new"]:
        return dict(verdict=FAIR, checks=[pd.check(None, "It was too newly listed for the trend rules.")])
    return dict(verdict=FAIR, checks=[pd.check(None, "Neither strong nor weak: the tested rules had no opinion.")])


# ----------------------------------------------------------------------------
# From trades to holdings
# ----------------------------------------------------------------------------
def leg_costs(msg: dict) -> list[float]:
    """What each share in a purchase cost with fees. When the bill amount is known the total matches it exactly."""
    gross = [g["qty"] * g["price"] for g in msg["legs"]]
    fees = [trade_fee(a) for a in gross]
    if msg.get("bill"):
        extra = msg["bill"] - sum(gross)
        if 0 < extra < 3 * sum(fees):  # a bill far off means a share is missing from the paste
            fees = [f * extra / sum(fees) for f in fees]
    return [a + f for a, f in zip(gross, fees)]


def replay(messages: list[dict], openings: dict[str, dict], bonuses: dict[str, list[tuple[date, float]]]) -> tuple[dict, list[dict], list[dict]]:
    """Walks through every trade in order. (positions by symbol, sales, buys).

    `openings` are holdings you entered: {'NABIL': {qty, cost, date}}. They count as the truth at the end of that day,
    so older messages for the share don't change the quantity again; they still get their own remarks.
    Average cost is what MeroShare calls WACC, with fees included. The oldest shares are taken as sold first for tax."""
    steps: dict[str, list[tuple]] = {}
    for m in messages:
        day = date.fromisoformat(m["date"])
        costs = leg_costs(m) if m["side"] == "buy" else [0.0] * len(m["legs"])
        for i, (g, cost) in enumerate(zip(m["legs"], costs)):
            steps.setdefault(g["symbol"], []).append((day, 1 if m["side"] == "buy" else 2, m["side"], dict(g, id=f"{m['id']}-{i}", date=m["date"], cost=cost)))
    for s, o in openings.items():
        steps.setdefault(s, []).append((date.fromisoformat(o["date"]), 3, "opening", o))
    positions, sales, buys = {}, [], []
    for s, todo in steps.items():
        first = min(t[0] for t in todo)
        todo = todo + [(d, 0, "bonus", dict(pct=p)) for d, p in bonuses.get(s, []) if d > first]
        qty, cost, lots, missing, extra = 0.0, 0.0, [], 0.0, []
        for day, _, kind, g in sorted(todo, key=lambda t: (t[0], t[1])):
            if kind == "buy":
                buys.append(dict(id=g["id"], symbol=s, date=g["date"], qty=g["qty"], price=g["price"], paid=g["cost"],
                                 before=cost / qty if qty and cost is not None else None))
                qty += g["qty"]
                cost = cost + g["cost"] if cost is not None else None
                lots.append([day, g["qty"]])
            elif kind == "bonus":
                more = math.floor(qty * g["pct"] / 100 + 1e-9)
                if more:
                    extra.append(dict(date=day.isoformat(), pct=g["pct"], qty=more))
                    qty += more
                    lots.append([day, more])
            elif kind == "opening":
                if qty != g["qty"]:
                    lots = [[None, g["qty"]]] if g["qty"] else []
                qty, cost, missing, extra = g["qty"], g["cost"] * g["qty"] if g.get("cost") else None, 0.0, []
            else:
                have = min(qty, g["qty"])
                gross, fee = g["qty"] * g["price"], trade_fee(g["qty"] * g["price"])
                sale = dict(id=g["id"], symbol=s, date=g["date"], qty=g["qty"], price=g["price"], received=gross - fee, unknown=g["qty"] - have)
                aged, left = 0.0, have
                ages_known = True
                while left > 1e-9 and lots:
                    take = min(left, lots[0][1])
                    if lots[0][0] is None:
                        ages_known = False
                    else:
                        aged += take * (day - lots[0][0]).days
                    lots[0][1] -= take
                    left -= take
                    if lots[0][1] <= 1e-9:
                        lots.pop(0)
                if have and cost is not None:
                    avg = cost / qty
                    part = have / g["qty"]
                    held = round(aged / have) if ages_known else None
                    gain = (gross - fee) * part - avg * have
                    tax = max(0.0, gain) * tax_rate(held, day)
                    sale.update(avg=avg, gain=gain, tax=tax, net=gain - tax, gain_pct=gain / (avg * have) * 100, held=held)
                    cost -= avg * have
                missing += g["qty"] - have
                qty -= have
                if qty <= 1e-9:
                    qty, cost, lots = 0.0, 0.0, []
                sales.append(sale)
        positions[s] = dict(qty=qty, cost=cost, avg=cost / qty if qty and cost is not None else None, missing=missing, bonus=extra,
                            since=min((d.isoformat() for d, _ in lots if d), default=None))
    order = lambda r: (r["date"], r["qty"] * r["price"])  # noqa: E731  newest day first, biggest amount first
    return positions, sorted(sales, key=order, reverse=True), sorted(buys, key=order, reverse=True)


# ----------------------------------------------------------------------------
# Companies: results, dividends, notices
# ----------------------------------------------------------------------------
QUARTER = {"First Quarter": 1, "Second Quarter": 2, "Third Quarter": 3, "Fourth Quarter": 4}


def read_results(data: list[dict]) -> dict[str, list[dict]]:
    """Every company's quarterly results, newest first. The file lists them in no fixed order."""
    out = {}
    for x in data:
        by: dict[tuple, dict] = {}
        for r in x.get("reports") or []:
            q, year = QUARTER.get(r.get("quarter")), str(r.get("fy") or "")[:4]
            sent = sorted(d["submitted_date"] for d in r.get("documents") or [] if d.get("submitted_date"))
            if not q or not year.isdigit() or r.get("profit") is None or not sent:
                continue
            by[(int(year), q)] = dict(fy=r.get("fy_nepali") or r["fy"], q=q, year=int(year), profit=r["profit"], eps=r.get("eps"), book=r.get("net_worth_per_share"), sent=sent[0],
                                       shares=nepse_look.share_count(r["profit"], r.get("paid_up_capital"), r.get("eps"), q))
        if by and x.get("symbol"):
            out[x["symbol"].replace("/", "-")] = [by[k] for k in sorted(by, reverse=True)][:12]
    return out


def results_view(reports: list[dict], on: str = "9999") -> dict | None:
    """The latest quarter known on a day, against the same quarter a year earlier (profits add up during the year)."""
    seen = [r for r in reports if r["sent"] <= on]
    if not seen:
        return None
    r = seen[0]
    old = next((o for o in seen if (o["year"], o["q"]) == (r["year"] - 1, r["q"])), None)
    out = dict(r, loss=r["profit"] < 0, sure=bool(r.get("shares")))
    names = {1: "first 3 months", 2: "first 6 months", 3: "first 9 months", 4: "full year"}
    text = f"{'Loss' if r['profit'] < 0 else 'Profit'} of {crore(abs(r['profit']))} in the {names[r['q']]} of {r['fy']}"
    if not out["sure"]:
        return dict(out, text=text + ". The report's own numbers don't agree with each other, so check it on the company's site.")
    if not nepse_look.comparable(r, old):
        old = None
    if old and old["profit"] > 0 and r["profit"] > 0:
        out["growth"] = pd.pct(r["profit"], old["profit"])
        text += f", {r['profit'] / old['profit']:.0f} times as much as a year before" if out["growth"] >= 200 else f", {abs(out['growth']):.0f}% {'more' if out['growth'] >= 0 else 'less'} than a year before"
    elif old:
        text += f", against a {'loss' if old['profit'] < 0 else 'profit'} of {crore(abs(old['profit']))} a year before"
    return dict(out, text=text + ".")


def tidy(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def typed_amount(v) -> float:
    """An amount someone typed: "50,000" or nothing."""
    try:
        n = float(str(v or 0).replace(",", "").replace("Rs", "").strip(" .") or 0)
    except ValueError:
        raise ValueError("Type the amount as a number, like 50000.") from None
    return n if math.isfinite(n) and n > 0 else 0.0


def crore(v: float) -> str:
    return f"Rs {v / 1e7:,.2f} crore" if v >= 1e7 else f"Rs {v / 1e5:,.1f} lakh"


def read_dividends(data: dict) -> dict[str, list[dict]]:
    """{'SMHL': [{bonus, cash, announced, close}]}, newest first."""
    out: dict[str, list[dict]] = {}
    names, cols = data.get("symbols") or [], data.get("columns") or []
    for rec in data.get("records") or []:
        r = dict(zip(cols, rec))
        try:
            s = names[r["symbol"]].replace("/", "-")
            row = dict(bonus=float(r.get("bonus") or 0), cash=float(r.get("cash") or 0), announced=r.get("announce") or "", close=r.get("bookclose") or "", year=r.get("fiscalYear") or "")
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        out.setdefault(s, []).append(row)
    for rows in out.values():
        rows.sort(key=lambda d: d["announced"], reverse=True)
    return out


def read_notices(data: list[dict]) -> dict[str, list[dict]]:
    """Company notices sent to NEPSE, newest first, with the book close date when one is given."""
    out: dict[str, list[dict]] = {}
    for x in data:
        s = (x.get("symbol") or "").replace("/", "-")
        if not s or not x.get("title") or not x.get("publishedAt"):
            continue
        body = " ".join(re.sub(r"<[^>]+>", " ", x.get("body") or "").split())
        docs = x.get("documents") or []
        row = dict(date=x["publishedAt"][:10], title=" ".join(x["title"].split())[:160], text=body[:400], link=(docs[0].get("fileUrl") if docs else "") or "")
        m = re.search(r"Book Close Date\s*:\s*(\d{1,2})/(\d{1,2})/(20[0-6]\d)\b", body)  # other years are Nepali dates
        if m:
            try:
                row["close"] = date(int(m[3]), int(m[1]), int(m[2])).isoformat()
            except ValueError:
                pass
        for key, pat in (("bonus", r"Bonus Shares?\s*:\s*([\d.]+)\s*%"), ("cash", r"Cash Dividend\s*:\s*([\d.]+)\s*%"), ("right", r"Right Shares?\s*:\s*([\d.]+)\s*%")):
            m = re.search(pat, body, re.I)
            if m and float(m[1].rstrip(".") or 0):
                row[key] = float(m[1].rstrip("."))
        out.setdefault(s, []).append(row)
    for rows in out.values():
        rows.sort(key=lambda d: d["date"], reverse=True)
    return out


def bonus_dates(bars: list[dict], dividends: list[dict], notices: list[dict]) -> tuple[list[tuple[date, float]], list[dict]]:
    """Which price adjustments were bonus shares. (bonuses [(day, %)], adjustments nothing explains)."""
    found, odd = [], []
    offers = [(d["bonus"], d["announced"]) for d in dividends if d["bonus"]] + [(n["bonus"], n["date"]) for n in notices if n.get("bonus") and not n.get("right")]
    for b in bars:
        if b["k"] == 1:
            continue
        day = b["t"].isoformat()
        near = [(abs(b["k"] - 1 / (1 + p / 100)), p) for p, when in offers if when and when <= day and (b["t"] - date.fromisoformat(when[:10])).days <= 330]
        best = min(near, default=None)
        if best and best[0] < .015:
            found.append((b["t"], best[1]))
        else:
            odd.append(dict(date=day, pct=(1 - b["k"]) * 100))
    return found, odd


PRICE_LINE = re.compile(r"\b(rises?|falls?|edges?|holds?|gains?|drops?|slips?|jumps?|climbs?|closes?|trades?)\b.*\bto [\d,.]+$|\bat [\d,.]+$|share price|top (gainers|losers)|dividend history|^what does .* own|^highest |^nepse (52|top|quarterly)", re.I)
NAME_TAIL = re.compile(r"\b(limited|ltd|company|co|pvt|public|nepal ltd)\b\.?", re.I)


BROAD_FIRST = {"mount", "mountain", "nepal", "upper", "super", "united", "first", "national", "new", "green", "river", "vision", "general", "rural",
               "global", "asian", "central", "sagarmatha", "himalaya", "himalayan", "everest", "api", "people", "peoples", "city", "janaki", "civil"}
BROAD_SECOND = {"development", "investment", "power", "energy", "hydro", "hydropower", "insurance", "finance", "hotels"}


def news_name(name: str) -> str:
    """The part of a company's name that headlines use: 'Kumari Bank', but 'Mount Everest Power' (not the mountain)."""
    words = NAME_TAIL.sub(" ", name).title().split()
    broad = words and (words[0].lower() in BROAD_FIRST or (words[1:2] or [""])[0].lower() in BROAD_SECOND)
    return " ".join(words[:3 if broad else 2])


def company_news(symbol: str, name: str) -> list[dict]:
    """Headlines of the past two weeks that name the company. Lines that only repeat the price are left out."""
    short = news_name(name)
    if len(short) < 5:
        return []
    out, seen = [], set()
    for n in signals.google_news(f'"{short}" Nepal', 14):
        t = n["title"]
        if (short.lower() in t.lower() or f"({symbol})" in t) and not PRICE_LINE.search(t) and t.lower() not in seen:
            seen.add(t.lower())
            out.append(n)
    return sorted(out, key=lambda n: n["published"], reverse=True)[:4]


# ----------------------------------------------------------------------------
# The market data, kept on disk so the page opens at once and works offline
# ----------------------------------------------------------------------------
class Market:
    def __init__(self, folder: Path):
        self.folder = folder
        self.http = requests.Session()
        self.http.headers["User-Agent"] = "DailyBrief"
        self.prices: dict[str, dict] = {}
        self.updated = ""
        self.index_now: dict = {}
        self.results: dict[str, list[dict]] = {}
        self.dividends: dict[str, list[dict]] = {}
        self.notices: dict[str, list[dict]] = {}
        self.names: dict[str, dict] = {}
        self.months: dict[str, dict] = {}
        self.charts: dict[str, Chart] = {}
        self.sectors: dict[str, dict] = {}   # how each sector moved lately
        self.asked: dict[str, datetime] = {}

    def fetch(self, url: str) -> requests.Response:
        r = self.http.get(url, timeout=30)
        r.raise_for_status()
        return r

    def file(self, name: str, url: str, max_age: timedelta, now: datetime, read=json.loads):
        """A file no older than max_age, else a fresh copy, else the old copy. None when there is neither."""
        path = self.folder / name
        asked = self.asked.get(name)
        try:
            age = now - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        except OSError:
            age = None
        if age is None or age > max_age:
            if not asked or now - asked > timedelta(minutes=5):
                self.asked[name] = now
                try:
                    text = self.fetch(url).content.decode("utf-8")
                    data = read(text)
                    self.folder.mkdir(parents=True, exist_ok=True)
                    write_text(path, text)
                    return data
                except (requests.RequestException, ValueError, OSError):
                    pass
        try:
            return read(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def load(self, now: datetime, max_age: timedelta) -> None:
        jobs = dict(live=("live.json", f"{LIVE}/nepse_data.json", max_age), notices=("notices.json", f"{LIVE}/notify/disclosures.json", max(max_age, timedelta(hours=1))),
                    dividends=("dividends.json", f"{LIVE}/dividend/history.json", timedelta(hours=20)), results=("results.json", f"{LIVE}/company/financials.json", timedelta(hours=20)),
                    index=("indices.json", f"{LIVE}/market/indices.json", max_age), names=("names.json", f"{LIVE}/other/securities.json", timedelta(days=7)))
        with ThreadPoolExecutor(6) as pool:
            got = dict(zip(jobs, pool.map(lambda j: self.file(*j, now), jobs.values())))
        try:
            if got["live"]:
                self.prices = {x["symbol"].replace("/", "-"): x for x in got["live"] if x.get("symbol") and x.get("ltp")}
                self.updated = max((str(x.get("last_updated") or "") for x in self.prices.values()), default="")
            self.index_now = next((x for x in got["index"] or [] if x.get("index") == "NEPSE Index"), self.index_now)
            if got["names"]:
                self.names = {x["symbol"].replace("/", "-"): dict(name=x.get("securityName") or x.get("companyName") or "", sector=x.get("sectorName") or "", kind=x.get("instrumentType") or "")
                              for x in got["names"] if x.get("symbol")}
            self.results = read_results(got["results"]) if got["results"] else self.results
            self.dividends = read_dividends(got["dividends"]) if got["dividends"] else self.dividends
            self.notices = read_notices(got["notices"]) if got["notices"] else self.notices
        except (KeyError, TypeError, AttributeError) as exc:  # the free files changed their layout: say so, keep the rest
            raise ValueError(f"the free NEPSE data has a new layout ({type(exc).__name__})") from exc

    def known(self) -> set[str]:
        return set(self.names) | set(self.prices)

    def month(self, key: str, now: datetime) -> dict:
        """Closing prices of every share for one month, to fill the days the history file doesn't have yet."""
        fresh = key >= (now.astimezone(NEPAL) - timedelta(days=2)).strftime("%Y-%m")
        data = self.file(f"month-{key}.json", f"{LIVE}/ltp/monthly/{key}.json", timedelta(hours=3) if fresh else timedelta(days=30), now)
        return data if isinstance(data, dict) else {}

    def chart(self, symbol: str, now: datetime) -> Chart | None:
        hist = self.file(f"{symbol}.csv", f"{PAST}/{symbol}.csv", timedelta(hours=6), now, read_history)
        bars = hist or []
        today = now.astimezone(NEPAL).date()
        if symbol != INDEX:
            start = bars[-1]["t"] if bars else today - timedelta(days=62)
            if (today - start).days <= 100:  # a share that stopped trading long ago has nothing to fill
                months = sorted({(start + timedelta(days=n)).strftime("%Y-%m") for n in range((today - start).days + 1)})
                for key in months:
                    m = self.months.get(key) or {}
                    for row in (m.get("series") or {}).get(symbol) or []:
                        try:
                            day, c = date.fromisoformat(m["dates"][row[0]]), float(row[1])
                        except (IndexError, KeyError, TypeError, ValueError):
                            continue
                        if c > 0 and (not bars or day > bars[-1]["t"]) and day < today:
                            bars.append(bar(day, c, v=row[2] if len(row) > 2 else 0, prev=bars[-1] if bars else None))
            live = self.prices.get(symbol)
            try:
                day = date.fromisoformat(str(live["last_updated"])[:10]) if live else None
            except (KeyError, ValueError):
                day = None
            if day and (not bars or day > bars[-1]["t"]):
                bars.append(bar(day, float(live["ltp"]), h=live.get("high"), low=live.get("low"), v=live.get("volume"),
                                change=live.get("percent_change"), prev=bars[-1] if bars else None))
        elif bars and self.index_now:
            try:
                day, c = date.fromisoformat(str(self.index_now["generatedTime"])[:10]), float(self.index_now["currentValue"])
                if day > bars[-1]["t"] and c > 0:
                    bars.append(bar(day, c, prev=bars[-1]))
            except (KeyError, TypeError, ValueError):
                pass
        return Chart(adjust(bars)) if bars else None

    def load_charts(self, symbols: list[str], now: datetime) -> None:
        today = now.astimezone(NEPAL).date()
        keys = sorted({(today - timedelta(days=n)).strftime("%Y-%m") for n in (0, 31, 62)})
        with ThreadPoolExecutor(6) as pool:
            self.months = dict(zip(keys, pool.map(lambda k: self.month(k, now), keys)))
            for s, c in zip(symbols, pool.map(lambda s: self.chart(s, now), symbols)):
                if c:
                    self.charts[s] = c
        self.sectors = nepse_look.sector_moves(self.months, self.names)


# ----------------------------------------------------------------------------
# Judging trades
# ----------------------------------------------------------------------------
def since(chart: Chart, index: Chart | None, day: date, price: float) -> dict | None:
    """What the price did after a trade, bonus and right shares taken out, next to NEPSE over the same days."""
    bars = chart.bars
    i = at(bars, day)
    if i < 0 or (day - bars[i]["t"]).days > 10:
        return None
    out = dict(change=pd.pct(bars[-1]["a"], price * bars[i]["x"]), days=len(bars) - 1 - i)
    if index:
        a, b = at(index.bars, day), at(index.bars, bars[-1]["t"])
        if a >= 0 and b >= a:
            out["market"] = pd.pct(index.bars[b]["c"], index.bars[a]["c"])
    return out


def judge_buy(b: dict, market: Market, sales: list[dict]) -> dict:
    chart, day = market.charts.get(b["symbol"]), date.fromisoformat(b["date"])
    out = dict(b, name=(market.names.get(b["symbol"]) or {}).get("name", ""), verdict="", checks=[], result=None, score="")
    amount = b["qty"] * b["price"]
    if chart:
        # judged on the evening before, because that is what you could have known
        f = chart.facts(at(chart.bars, day - timedelta(days=1)), market.charts.get(INDEX))
        out["below"] = bool(f and f["above"] is False)
        e = entry(f)
        out.update(verdict=e["verdict"], checks=list(e["checks"]), result=since(chart, market.charts.get(INDEX), day, b["price"]))
    res = results_view(market.results.get(b["symbol"], []), b["date"])
    if res and res["loss"] and res["sure"]:
        out["checks"].append(pd.check(False, f"The company was making a loss: {res['text']}"))
    if b.get("before") and b["price"] < b["before"] * .95 and out["verdict"] == POOR:
        out["checks"].append(pd.check(False, f"You already held it at {b['before']:,.2f} and bought more while it was weak. That makes one weak share a bigger part of your money."))
    cost = (trade_fee(amount) * 2) / amount * 100
    if cost > SMALL_COST:
        out["checks"].append(pd.check(False, f"The amount is small ({rs(amount)}): buying and selling it costs about {cost:.1f}%."))
    flip = next((s for s in sorted(sales, key=lambda s: s["date"]) if s["symbol"] == b["symbol"] and s["date"] >= b["date"]), None)
    if flip and chart:
        kept = at(chart.bars, date.fromisoformat(flip["date"])) - at(chart.bars, day)
        if kept <= FLIP_DAYS:
            out["flip"] = kept
            out["checks"].append(pd.check(False, f"You sold {flip['qty']:g} of this share {'the same day' if kept == 0 else 'on the next trading day' if kept == 1 else f'only {kept} trading days later'}. For a trade meant to last months that mostly pays fees."))
    r = out["result"]
    if r:
        after = r["change"] - cost
        out["score"] = "Too early to call" if r["days"] < EARLY_DAYS else "Right so far" if after > 0 else "Wrong so far" if r["change"] < 0 else "About flat after costs"
    return out


def judge_sale(s: dict, market: Market) -> dict:
    chart, day = market.charts.get(s["symbol"]), date.fromisoformat(s["date"])
    out = dict(s, name=(market.names.get(s["symbol"]) or {}).get("name", ""), verdict="", checks=[], result=None, score="")
    if chart:
        e = leaving(chart.facts(at(chart.bars, day - timedelta(days=1)), market.charts.get(INDEX)))
        out.update(verdict=e["verdict"], checks=list(e["checks"]), result=since(chart, market.charts.get(INDEX), day, s["price"]))
    if s.get("gain") is not None:
        text = f"{'Profit' if s['gain'] >= 0 else 'Loss'} of {rs(abs(s['gain']))} ({s['gain_pct']:+.1f}%) after fees"
        if s["tax"] >= 1:
            text += f", about {rs(s['net'])} after {rs(s['tax'])} tax"
        out["checks"].append(pd.check(s["gain"] >= 0, text + (f". Held {s['held']} days on average." if s.get("held") is not None else ".")))
    if s["unknown"]:
        out["checks"].append(pd.check(None, f"The app doesn't know what you paid for {s['unknown']:g} of these shares. Paste the older buy message to see the profit."))
    r = out["result"]
    if r:
        out["score"] = "Too early to call" if r["days"] < EARLY_DAYS else "Right so far" if r["change"] < 0 else "Sold too early so far" if r["change"] > 3 else "About flat since"
    return out


def habits(buys: list[dict], sales: list[dict], messages: list[dict]) -> dict:
    """What your own trades add up to: the part a trading partner would point at."""
    fees = 0.0
    for m in messages:
        gross = [g["qty"] * g["price"] for g in m["legs"]]
        fees += sum(leg_costs(m)) - sum(gross) if m["side"] == "buy" else sum(trade_fee(a) for a in gross)
    known = [s for s in sales if s.get("gain") is not None]
    out = dict(buys=len(buys), sales=len(sales), fees=fees, flips=sum(1 for b in buys if "flip" in b),
               known=len(known), gain=sum(s["gain"] for s in known), tax=sum(s["tax"] for s in known), wins=sum(1 for s in known if s["gain"] > 0))
    up, down = [s["gain_pct"] for s in known if s["gain"] > 0], [s["gain_pct"] for s in known if s["gain"] <= 0]
    out.update(avg_win=pd.mean(up) if up else None, avg_loss=pd.mean(down) if down else None)
    table = []
    for v in (GOOD, FAIR, POOR):
        done = [b for b in buys if b["verdict"] == v and b["result"]]
        ripe = [b["result"]["change"] - b["result"].get("market", 0) for b in done if b["result"]["days"] >= EARLY_DAYS]
        table.append(dict(verdict=v, count=len(done), ripe=len(ripe), beat=pd.mean(ripe) if ripe else None))
    out["entries"] = table
    notes = []
    weak = next(t["count"] for t in table if t["verdict"] == POOR)
    judged = sum(t["count"] for t in table)
    if judged >= 5 and weak / judged >= .4:
        notes.append(f"{weak} of your {judged} buys were weak entries: the share was in a downtrend or falling on its own. {sum(1 for b in buys if b.get('below'))} were below their 200-day average when you bought.")
    if out["flips"] >= 2:
        notes.append(f"You sold {out['flips']} of {len(buys)} buys within {FLIP_DAYS} trading days. That doesn't fit trades meant to last months.")
    small = sum(1 for b in buys if trade_fee(b["qty"] * b["price"]) * 2 / (b["qty"] * b["price"]) * 100 > SMALL_COST)
    if small >= 2:
        notes.append(f"{small} buys were so small that fees take more than {SMALL_COST}% of them.")
    if len(up) >= 3 and len(down) >= 3 and out["avg_win"] < -out["avg_loss"]:
        notes.append(f"Your average loss ({out['avg_loss']:.0f}%) is bigger than your average win ({out['avg_win']:+.0f}%). Smaller losses would help more than more wins.")
    out["notes"] = notes
    return out


# ----------------------------------------------------------------------------
# What you hold now
# ----------------------------------------------------------------------------
def upcoming(symbol: str, market: Market, today: date) -> dict | None:
    """The next book close with a dividend or right shares."""
    best = None
    for n in market.notices.get(symbol, []):
        if n.get("close") and n["close"] > today.isoformat() and any(n.get(k) for k in ("bonus", "cash", "right")):
            if best is None or len([k for k in ("bonus", "cash", "right") if n.get(k)]) > len([k for k in ("bonus", "cash", "right") if best.get(k)]):
                best = n
    for d in market.dividends.get(symbol, []):
        if not best and d["close"] and d["close"] > today.isoformat():
            best = dict(close=d["close"], bonus=d["bonus"] or None, cash=d["cash"] or None)
    if not best:
        return None
    parts = [f"{tidy(best['bonus'])}% bonus shares" if best.get("bonus") else "", f"{tidy(best['cash'])}% cash (Rs {tidy(best['cash'])} a share)" if best.get("cash") else "",
             f"{tidy(best['right'])}% right shares" if best.get("right") else ""]
    parts = [p for p in parts if p]
    return dict(close=best["close"], days=(date.fromisoformat(best["close"]) - today).days, text=" and ".join(parts), right=bool(best.get("right")))


def holding(symbol: str, p: dict, market: Market, today: date) -> dict:
    info, chart = market.names.get(symbol) or {}, market.charts.get(symbol)
    row = dict(symbol=symbol, name=info.get("name", ""), sector=info.get("sector", ""), qty=p["qty"], avg=p["avg"], since=p["since"], bonus=p["bonus"], missing=p["missing"])
    row["results"] = results_view(market.results.get(symbol, []))
    row["coming"] = upcoming(symbol, market, today)
    cut = (today - timedelta(days=21)).isoformat()
    row["notices"] = [n for n in market.notices.get(symbol, []) if n["date"] >= cut][:4]
    if not chart:
        return dict(row, error="No price found for this symbol.")
    b, f = chart.bars[-1], chart.facts(len(chart.bars) - 1, market.charts.get(INDEX))
    row.update(price=b["c"], day=f["change"], asof=f["day"], facts=f, state=f["state"], short=pd.short_view(chart.bars), value=p["qty"] * b["c"])
    if (today - b["t"]).days > 10:
        row["stale"] = True
    cap = (market.prices.get(symbol) or {}).get("market_cap")
    row["earnings"] = nepse_look.earnings(market.results.get(symbol, []), b["c"], cap, row["sector"], today) if info.get("kind") == "Equity" else None
    if p["cost"] is not None and p["qty"] > 0:
        out = row["value"] - trade_fee(row["value"])
        row.update(cost=p["cost"], gain=out - p["cost"], gain_pct=pd.pct(out, p["cost"]), breakeven=break_even(p["cost"], p["qty"]))
    return row


def best_since(chart: Chart, row: dict) -> float | None:
    """The highest close since you bought what you hold now, as a gain on your average cost in %."""
    if not row.get("avg") or not row.get("since"):
        return None
    i = at(chart.bars, date.fromisoformat(row["since"]))
    return pd.pct(max(chart.a[max(0, i):]), row["avg"])


def break_even(cost: float, qty: float) -> float:
    """The selling price at which you get back everything you paid, fees included."""
    amount = cost
    for _ in range(4):
        amount = cost + trade_fee(amount)
    return amount / qty


def total(rows: list[dict]) -> dict:
    good = [r for r in rows if "price" in r]
    value = sum(r["value"] for r in good)
    for r in good:
        r["weight"] = r["value"] / value * 100 if value else 0
    costed = [r for r in good if r.get("cost") is not None]
    cost, gain = sum(r["cost"] for r in costed), sum(r["gain"] for r in costed)
    before = sum(r["value"] / (1 + r["day"] / 100) for r in good)
    sectors: dict[str, float] = {}
    for r in good:
        if r["sector"]:
            sectors[r["sector"]] = sectors.get(r["sector"], 0) + r["weight"]
    return dict(value=value, count=len(rows), day=pd.pct(value, before) if before else None, day_money=value - before, cost=cost, gain=gain if costed else None,
                gain_pct=gain / cost * 100 if cost else None, costed=len(costed), sectors=sorted(([k, v] for k, v in sectors.items()), key=lambda x: -x[1]))


def attention(rows: list[dict], messages: list[dict], states: dict[str, str], odd: dict[str, list[dict]], today: date, lim: dict, told: list[str]) -> list[dict]:
    """What is worth a look today, most urgent first."""
    out = []

    def add(rank, symbol, tone, text, link=""):
        out.append(dict(rank=rank, symbol=symbol, tone=tone, text=text, link=link))

    for m in messages:
        age = (today - date.fromisoformat(m["date"])).days
        if 0 <= age <= 4:
            names = ", ".join(g["symbol"] for g in m["legs"][:4]) + (f" and {len(m['legs']) - 4} more" if len(m["legs"]) > 4 else "")
            if m["side"] == "sell":
                add(0, "Sold", "bad", f"{names} on {pd.day_name(m['date'])}: make sure WACC and EDIS are done in MeroShare. The deadline is the next trading day, and missing it costs a penalty.")
            else:
                add(0, "Bought", "", f"{names} on {pd.day_name(m['date'])}: " + (f"{rs(m['bill'])} is due" if m.get("bill") else "payment is due") + " to your broker by the next trading day, if you haven't paid.")
    gaps = [r for r in rows if r["missing"]]
    if gaps:
        g = gaps[0]
        add(4, "Missing", "", f"what you paid for {', '.join(r['symbol'] for r in gaps)}, which you sold. Paste the older buy messages, or type what you had before the sale, like "
            f"\"{g['symbol']} {g['missing']:g} @ 250 on 2026-12-01\". Then the app can show your real profit.")
    for r in rows:
        s = r["symbol"]
        for o in odd.get(s, []):
            if (today - date.fromisoformat(o["date"])).days <= 45:
                add(1, s, "bad", f"the exchange cut its price by {o['pct']:.0f}% on {pd.day_name(o['date'])}, most likely for right shares. If your quantity changed, type the new holding in the box.")
        if "price" not in r or r["qty"] <= 0:
            continue
        c = r["coming"]
        if c and c["days"] <= 14:
            add(1, s, "good", f"book closes on {pd.day_name(c['close'])} for {c['text']}. Only holders before that day get it, and the price is usually cut by the same amount."
                + (" You must apply and pay for right shares yourself." if c["right"] else ""))
        if abs(r["day"]) >= BIG_DAY:
            add(1, s, "good" if r["day"] > 0 else "bad", f"moved {r['day']:+.1f}% on {pd.day_name(r['asof'])}.")
        was = states.get(s)
        if r["state"] == FALLING:
            add(2 if was != FALLING else 4, s, "bad", "is falling on its own while NEPSE is not. In the tests such shares did about 3% worse than others over the next 3 months. Check whether your reason for holding it still stands before buying more.")
        elif was and was != r["state"] and NEW not in (was, r["state"]):
            add(3, s, "good" if r["state"] == STRONG else "bad" if r["state"] == WEAK else "", f"went from {was.lower()} to {r['state'].lower()}.")
        for c in r["look"]["money"] if "look" in r else []:
            if c["rank"]:
                add(c["rank"] if s not in told else 4, s, "bad", c["text"][3:])  # without its "It "; urgent only on the first day
        for n in r["notices"][:1]:
            if (today - date.fromisoformat(n["date"])).days <= 3:
                add(4, s, "", f"notice of {pd.day_name(n['date'])}: {n['title']}", n["link"])
    good = [r for r in rows if "price" in r and r["qty"] > 0]
    if len(good) >= 3:
        big = [r for r in good if lim["share"] and r["weight"] > lim["share"]]
        if big:
            names = ", ".join(f"{r['symbol']} {r['weight']:.0f}%" for r in big[:6])
            add(5, "Size", "", f"{names}: over your limit of {lim['share']:.0f}% of your NEPSE money for one share.")
        wide = [(n, w) for n, w in total(good)["sectors"] if lim["sector"] and w > lim["sector"]]
        if wide:
            names = ", ".join(f"{n} {w:.0f}%" for n, w in wide)
            add(5, "Sector", "", f"{names}: over your limit of {lim['sector']:.0f}% for one sector.")
    return sorted(out, key=lambda a: a["rank"])


def before_buying(chart: Chart, r: dict, lim: dict, held: dict | None, mine: dict | None, amount: float) -> list[dict]:
    """Your own limits, checked before the money is spent."""
    out, f, a = [], r["facts"], chart.a
    if lim["days"] and f["n"] < lim["days"]:
        out.append(pd.check(False, f"It has {f['n']} trading days of prices. Your minimum is {lim['days']:.0f}."))
    rise = pd.pct(a[-1], a[-21]) if len(a) > 20 else 0
    if rise > 20 or (f["gap50"] or 0) > 12:
        why = f"up {rise:.0f}% in 20 trading days" if rise > 20 else f"{f['gap50']:.0f}% above its 50-day average"
        out.append(pd.check(False, f"You would be chasing: it is already {why}. This is a common trading rule, not something the tests confirmed."))
    if held and held.get("avg") and r["price"] < held["avg"] * .98:
        out.append(pd.check(False, f"You already hold it at {held['avg']:,.2f}. Buying now adds to a falling share, which your rules advise against."))
    if mine and amount > 0 and mine["value"]:
        whole = mine["value"] + amount
        part = ((held["value"] if held else 0) + amount) / whole * 100
        sec = (dict(mine["sectors"]).get(r["sector"], 0) / 100 * mine["value"] + amount) / whole * 100
        if lim["share"] and part > lim["share"]:
            out.append(pd.check(False, f"It would be {part:.0f}% of your NEPSE money. Your limit for one share is {lim['share']:.0f}%."))
        if lim["sector"] and r["sector"] and sec > lim["sector"]:
            out.append(pd.check(False, f"{r['sector']} would be {sec:.0f}% of your NEPSE money. Your limit for one sector is {lim['sector']:.0f}%."))
    if lim["stop"]:
        out.append(pd.check(None, f"If you buy at {r['price']:,.2f}, your {lim['stop']:.0f}% stop is about {r['price'] * (1 - lim['stop'] / 100):,.2f}."))
    return out


def notification(res: dict) -> tuple[str, str]:
    t = res["total"]
    title = "NEPSE today"
    if t["day"] is not None:
        title += f": {t['day']:+.1f}% ({rs(t['day_money'])})"
    first = [a for a in res["attention"] if a["rank"] <= 3][:3]
    return title, ". ".join(f"{a['symbol']}: {a['text'].split('. ')[0].rstrip('.')}" for a in first) + "." if first else "Nothing on your NEPSE shares needs a decision today."


# ----------------------------------------------------------------------------
# The page's data and the background runs
# ----------------------------------------------------------------------------
class NepseDesk:
    def __init__(self, folder: Path):
        self.path = folder / "nepse.json"
        self.market = Market(folder / "nepse_data")
        self.lock = threading.RLock()
        self.running = threading.Lock()
        self.busy = False
        self.dirty = False      # something was pasted while a run was going
        self.error = ""
        self.ran: datetime | None = None
        self.result: dict | None = None
        self.news: dict[str, dict] = {}
        saved = pd._read(self.path, dict)
        self.messages: list[dict] = [m for m in saved.get("messages") or [] if isinstance(m, dict) and m.get("legs")]
        self.openings: dict[str, dict] = saved.get("openings") or {}
        self.states: dict = saved.get("states") or {}     # {'day': ..., 'now': {symbol: state}, 'before': {...}}
        self.notified: str = saved.get("notified") or ""
        self.limits: dict = nepse_look.limits(saved.get("limits"))
        self.said: dict[str, dict] = {}   # AI explanations of today, by symbol

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text(self.path, json.dumps(dict(messages=self.messages, openings=self.openings, states=self.states, notified=self.notified, limits=self.limits), ensure_ascii=False))

    @property
    def used(self) -> bool:
        return bool(self.messages or self.openings)

    def add(self, text: str, now: datetime | None = None) -> dict:
        """Adds everything readable in a paste. Messages that are already there are skipped, so pasting twice is safe."""
        now = now or datetime.now(timezone.utc)
        if not self.market.known():
            try:
                self.market.load(now, timedelta(hours=12))
            except ValueError:
                pass
        got = parse(text, now.astimezone(NEPAL).date(), self.market.known() or None)
        with self.lock:
            have, added, again = {m["id"] for m in self.messages}, [], 0
            for m in got["messages"]:
                if m["id"] in have:
                    again += 1
                    continue
                if any(o["side"] == m["side"] and o["date"] == m["date"] and o["broker"] == m["broker"] for o in self.messages) and m["broker"]:
                    got["warnings"].append(f"There was already another {'sale' if m['side'] == 'sell' else 'purchase'} message for {m['date']}. Both are kept. If one replaces the other, delete the old one below.")
                have.add(m["id"])
                self.messages.append(m)
                added.append(m)
            for h in got["holdings"]:
                self.openings[h["symbol"]] = dict(qty=h["qty"], cost=h["cost"], date=h["date"])
            self.messages.sort(key=lambda m: m["date"])
            if added or got["holdings"]:
                self.dirty = True
                self.save()
        return dict(messages=len(added), trades=sum(len(m["legs"]) for m in added), again=again, holdings=len(got["holdings"]), unread=got["unread"][:8], warnings=got["warnings"][:12])

    def remove(self, key: str) -> None:
        with self.lock:
            if key.startswith("held:"):
                self.openings.pop(key[5:], None)
            else:
                self.messages = [m for m in self.messages if m["id"] != key]
            self.dirty = True
            self.save()

    def set_limits(self, new: dict) -> None:
        with self.lock:
            self.limits = nepse_look.limits({**self.limits, **{k: v for k, v in new.items() if k in nepse_look.LIMITS}})
            self.dirty = True
            self.save()

    def photo(self, image: bytes, how: str, settings: dict, now: datetime | None = None) -> dict:
        """The table on a screenshot, for you to check. Nothing is saved here, not even the picture."""
        if not self.market.prices:
            self.market.load(now or datetime.now(timezone.utc), timedelta(hours=12))
        prices = {s: float(x["ltp"]) for s, x in self.market.prices.items()}
        mine = {r["symbol"]: dict(qty=r["qty"], avg=r["avg"]) for r in (self.result or {}).get("rows", []) if r["qty"] > 0}
        return holdings_photo.read(image, how, settings, self.market.known(), prices, mine)

    def known_position(self, symbol: str) -> dict | None:
        return next((r for r in (self.result or {}).get("rows", []) if r["symbol"] == symbol), None)

    def explain(self, symbol: str, settings: dict) -> dict:
        """The verdict in plain words by the free AI you set up. It sees public facts only: not your quantity, cost or limits."""
        row = self.known_position(symbol)
        if not row or "look" not in row:
            raise ValueError("Open the page again: that share has no verdict yet.")
        facts = nepse_look.facts_text(row)
        text, label = ai.generate(nepse_look.explain_prompt(facts), settings)
        text = nepse_look.keep_honest(text, facts)
        if not text:
            raise ai.AIError("The AI's answer used numbers that are not in the facts, so the app left it out. Try again.")
        self.said[symbol] = row["said"] = dict(text=text, label=label, day=row["asof"])
        return row["said"]

    def due(self, now: datetime | None = None) -> bool:
        if self.busy or not self.used:
            return False
        now = now or datetime.now(timezone.utc)
        if self.ran is None or self.dirty:
            return True
        local = now.astimezone(NEPAL)
        trading = local.weekday() < 5 and (10, 45) <= (local.hour, local.minute) < (16, 30)
        return now - self.ran >= (timedelta(minutes=15) if trading or self.error else timedelta(hours=3))

    def run(self, after=None, wait: bool = False, now: datetime | None = None, fresh: bool = False) -> bool:
        """`after(result)` is called once per trading day, after the close, for the notification."""
        if not self.running.acquire(blocking=False):
            return False
        self.busy = True

        def go():
            at_now = now or datetime.now(timezone.utc)
            try:
                self.market.load(at_now, timedelta(minutes=2 if fresh else 12))
                if not self.market.prices:
                    raise ValueError("no answer from the free NEPSE price file on GitHub")
                self.dirty = True
                while self.dirty:
                    self.dirty = False
                    self.build(at_now)
                    self.error = ""
                    self.build(at_now, news=True)
                self.tell(after, at_now)
            except Exception as exc:  # the page shows it and the next run tries again
                self.error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            finally:
                self.ran, self.busy = at_now, False
                self.running.release()

        t = threading.Thread(target=go, daemon=True)
        t.start()
        if wait:
            t.join()
        return True

    def build(self, now: datetime, news: bool = False) -> dict:
        today, mk = now.astimezone(NEPAL).date(), self.market
        with self.lock:
            messages, openings = [dict(m) for m in self.messages], {k: dict(v) for k, v in self.openings.items()}
        symbols = sorted({g["symbol"] for m in messages for g in m["legs"]} | set(openings))
        if not news:
            mk.load_charts(symbols + [INDEX], now)
        bonuses, odd = {}, {}
        for s in symbols:
            if s in mk.charts:
                bonuses[s], odd[s] = bonus_dates(mk.charts[s].bars, mk.dividends.get(s, []), mk.notices.get(s, []))
        positions, sales, buys = replay(messages, openings, bonuses)
        rows = [holding(s, p, mk, today) for s, p in positions.items() if p["qty"] > 0 or p["missing"]]
        if news:
            self.fetch_news([r for r in rows if r["qty"] > 0], now)
        for r in rows:
            r["news"] = (self.news.get(r["symbol"]) or {}).get("items", [])
        held = [r for r in rows if r["qty"] > 0]
        sums = total(held)
        held.sort(key=lambda r: -r.get("value", 0))
        session = max((r["asof"] for r in held if "asof" in r), default="")
        if session and session != self.states.get("day"):
            self.states = dict(day=session, before=self.states.get("now") or {}, now={}, told=self.states.get("stops") or [], stops=[])
        self.states["now"] = {r["symbol"]: r["state"] for r in held if "state" in r}
        judged_sales = [judge_sale(s, mk) for s in sales]
        judged_buys = [judge_buy(b, mk, sales) for b in buys]
        lim, weights = nepse_look.limits(self.limits), dict(sums["sectors"])
        for r in held:
            if "price" in r:
                r["look"] = nepse_look.look(r, mk.sectors, buys, lim, best_since(mk.charts[r["symbol"]], r), weights.get(r["sector"], 0))
                said = self.said.get(r["symbol"])
                r["said"] = said if said and said["day"] == r["asof"] else None
        self.states["stops"] = [r["symbol"] for r in held if any(c["rank"] for c in (r.get("look") or {}).get("money", []))]
        index = mk.charts.get(INDEX)
        line = ""
        if index and len(index.bars) >= 200:
            f, last = index.facts(len(index.bars) - 1), index.bars[-1]
            line = f"NEPSE index {last['c']:,.0f} ({f['change']:+.1f}% on {pd.day_name(last['t'].isoformat())}), {abs(f['gap200']):.0f}% {'above' if f['above'] else 'below'} its 200-day average."
        for r in rows:
            r["odd"] = [o for o in odd.get(r["symbol"], []) if r["since"] and o["date"] > r["since"]]
        res = dict(ran_at=now.isoformat(), prices_at=mk.updated, session=session, market=line, total=sums, rows=held, buys=judged_buys, sales=judged_sales,
                   habits=habits(judged_buys, judged_sales, messages),
                   attention=attention(held + [r for r in rows if r["qty"] <= 0 and r["missing"]], messages, self.states.get("before") or {}, {r["symbol"]: r["odd"] for r in rows}, today,
                                        lim, self.states.get("told") or []))
        self.result = res
        return res

    def fetch_news(self, rows: list[dict], now: datetime) -> None:
        old = [r for r in rows if r["symbol"] not in self.news or now - self.news[r["symbol"]]["at"] > timedelta(hours=4)]
        with ThreadPoolExecutor(3) as pool:  # Google refuses many searches at once
            for r, items in zip(old, pool.map(lambda r: company_news(r["symbol"], r["name"]), old)):
                self.news[r["symbol"]] = dict(at=now, items=items)

    def tell(self, after, now: datetime) -> None:
        """After the 3 PM close, once a day, when today's prices are in."""
        local, res = now.astimezone(NEPAL), self.result
        day = local.date().isoformat()
        with self.lock:
            fresh = bool(res and res["rows"]) and res["session"] == day and (local.hour, local.minute) >= (15, 10) and self.notified < day
            if fresh:
                self.notified = day
            self.save()
        if fresh and after:
            after(res)

    def check(self, symbol: str, amount: float = 0, now: datetime | None = None) -> dict:
        """Before you buy: the same checks for any NEPSE share, on today's price."""
        now = now or datetime.now(timezone.utc)
        s, mk = symbol.strip().upper().replace("/", "-"), self.market
        if not re.fullmatch(SYM, s):
            raise ValueError("Type a NEPSE symbol, like NABIL.")
        if not mk.prices:
            mk.load(now, timedelta(minutes=12))
        if mk.known() and s not in mk.known():
            raise ValueError(f"{s} is not a NEPSE symbol the app knows.")
        mk.load_charts([s, INDEX], now)
        if s not in mk.charts:
            raise ValueError(f"No prices found for {s}.")
        r = holding(s, dict(qty=0, avg=None, cost=None, since=None, bonus=[], missing=0), mk, now.astimezone(NEPAL).date())
        e = entry(r["facts"])
        checks = [dict(c, text=re.sub(r"^It was ", "It is ", c["text"]).replace("It had just jumped", "It just jumped").replace("It had fallen", "It has fallen").replace("while NEPSE was not", "while NEPSE is not")) for c in e["checks"]]
        look = nepse_look.share_checks(r, mk.sectors)
        checks += [pd.check(c["ok"], c["text"]) for c in look if c["topic"] in ("sector", "profit", "price for its profit")]
        checks += before_buying(mk.charts[s], r, nepse_look.limits(self.limits), self.known_position(s), (self.result or {}).get("total"), amount)
        if r["coming"]:
            checks.append(pd.check(None, f"Book closes on {pd.day_name(r['coming']['close'])} for {r['coming']['text']}. The price is usually cut by the same amount."))
        if amount > 0:
            cost = trade_fee(amount) * 2 / amount * 100
            checks.append(pd.check(None if cost <= SMALL_COST else False, f"Buying and selling {rs(amount)} costs about {cost:.1f}% in fees, so the price must rise that much before you gain."))
        return dict(symbol=s, name=r["name"], sector=r["sector"], price=r["price"], day=r["day"], asof=r["asof"], state=r["state"], verdict=e["verdict"], checks=checks, notices=r["notices"][:3])

    def view(self) -> dict:
        with self.lock:
            log = [dict(id=m["id"], side=m["side"], date=m["date"], broker=m["broker"], bill=m["bill"], legs=m["legs"]) for m in reversed(self.messages)]
            held = [dict(id=f"held:{s}", symbol=s, **o) for s, o in sorted(self.openings.items())]
        return dict(limits=self.limits, busy=self.busy, error=self.error, used=self.used, result=self.result if self.used else None, log=log, held=held)
