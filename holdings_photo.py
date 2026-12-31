"""Reads a screenshot of your holdings (MeroShare, TMS or a broker's app) into symbol, quantity and average price.

First choice: the text reader built into Windows. It runs on this PC for a second or two, needs no key, and the picture
goes nowhere. Second choice, only when you press the button for it: Groq, with your own free key. Either way nothing is
saved until you have checked the table, and the picture itself is never saved.
"""
from __future__ import annotations

import base64
import json
import os
import re

import requests

import ai

VISION_MODEL = "qwen/qwen3.8-27b"
MAX_BYTES = 12_000_000
PNG, JPEG = b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"

NUM = re.compile(r"^(?:Rs\.?|NPR)?\s*([\d,]*\d(?:\.\d+)?)$", re.I)
LOOKALIKE = str.maketrans("OILSBZGQ", "01158260")
# What a column is, by the words above it. The first that fits wins.
HEADS = [("skip", r"%|percent|gain|profit|p\s*/?\s*l\b|change|loss|s\.?\s*n\b|free(?!ze)|lock|pledge|frozen|lien"),
         ("total", r"value|amount|total cost|invest|worth"),
         ("cost", r"wacc|avg|average|cost|buy|purchase"),
         ("price", r"ltp|clos|price|rate|market|last traded"),
         ("qty", r"balance|qty|quantity|quantit|units?\b|kitta|holding|shares?\b|total")]


class PhotoError(ValueError):
    """A message that can be shown to the user as it is."""


# ----------------------------------------------------------------------------
# The two readers
# ----------------------------------------------------------------------------
def windows_words(image: bytes) -> list[dict]:
    """Every word on the picture with its place, read by Windows itself: [{t, x, y, w, h}]."""
    if os.name != "nt":
        raise PhotoError("The built-in text reader only exists on Windows.")
    import asyncio

    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
        # Windows calls its collections through these two
        import winrt.windows.foundation  # noqa: F401
        import winrt.windows.foundation.collections  # noqa: F401
    except ImportError as exc:
        raise PhotoError(f"The Windows text reader could not be loaded ({exc}).") from exc

    async def read() -> list[dict]:
        engine = None
        for tag in ("en-US", "en-GB", "en"):
            lang = Language(tag)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
                break
        engine = engine or OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise PhotoError("Windows has no text reader for English on this PC. Add it in Windows Settings, Time & language, Language: install English with \"Optical character recognition\".")
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(image)
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        result = await engine.recognize_async(bitmap)
        out = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                out.append(dict(t=word.text, x=r.x, y=r.y, w=r.width, h=r.height))
        return out

    try:
        return asyncio.run(read())
    except PhotoError:
        raise
    except OSError as exc:
        raise PhotoError("Windows could not read that picture. Try a sharper or larger screenshot.") from exc


def groq_rows(image: bytes, key: str) -> list[dict]:
    """The same table, read by a free model at Groq. The picture leaves the PC, so this only runs on a click."""
    if not key:
        raise PhotoError("Add your own free Groq key in Settings first.")
    kind = "image/png" if image.startswith(PNG) else "image/jpeg"
    ask = ("This is a screenshot of a list of shares someone holds on the Nepal Stock Exchange. Return JSON only: "
           '{"rows": [{"symbol": "...", "quantity": 0, "average_price": null}]}. One row per share, in order. '
           "symbol: the short code exactly as written. quantity: the number of shares held (current balance). "
           "average_price: only if the picture has a column with the average cost, WACC or buying price per share, else null. "
           "Never use the last price, closing price or a value as average_price. Copy digits exactly, guess nothing, and ignore names, account numbers and totals.")
    body = {"model": VISION_MODEL, "temperature": 0, "max_completion_tokens": 3000, "response_format": {"type": "json_object"},
            "reasoning_effort": "none", "reasoning_format": "hidden",
            "messages": [{"role": "user", "content": [{"type": "text", "text": ask},
                                                       {"type": "image_url", "image_url": {"url": f"data:{kind};base64," + base64.b64encode(image).decode()}}]}]}
    text = ai.groq_post(key, body)
    text = ai.THINK_RE.sub("", text)
    try:
        rows = json.loads(text[text.index("{"):text.rindex("}") + 1])["rows"]
        return [dict(symbol=str(r.get("symbol") or ""), qty=number(r.get("quantity")), cost=number(r.get("average_price")), sure=True) for r in rows if isinstance(r, dict)]
    except (ValueError, KeyError, TypeError) as exc:
        raise PhotoError("Groq's answer could not be read. Try again, or type the shares.") from exc


def number(v) -> float | None:
    """100, "1,234.50" or "Rs 512.30" as a number, else None."""
    m = NUM.match(str(v if v is not None else "").strip())
    return float(m[1].replace(",", "")) if m else None


# ----------------------------------------------------------------------------
# From words on a picture to a table
# ----------------------------------------------------------------------------
def fix_symbol(raw: str, known: set[str]) -> tuple[str, bool]:
    """(symbol, read exactly). Letters that look alike (O and 0, I and 1, S and 5) are put right when only one symbol fits."""
    s = re.sub(r"[^A-Z0-9/-]", "", raw.upper()).replace("/", "-").strip("-")
    if s in known:
        return s, True
    if len(s) >= 3:
        fits = [k for k in known if len(k) == len(s) and k.translate(LOOKALIKE) == s.translate(LOOKALIKE)]
        if len(fits) == 1:
            return fits[0], False
    return "", False


def lines_of(words: list[dict]) -> list[list[dict]]:
    """Words that stand next to each other, top to bottom, each line left to right."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: w["y"] + w["h"] / 2):
        mid = w["y"] + w["h"] / 2
        for line in reversed(lines[-3:]):
            ref = line[0]
            if abs(ref["y"] + ref["h"] / 2 - mid) < .6 * min(ref["h"], w["h"]):
                line.append(w)
                break
        else:
            lines.append([w])
    return [glue(sorted(line, key=lambda w: w["x"])) for line in lines]


def glue(line: list[dict]) -> list[dict]:
    """Puts "1 ,234 .50" back together: numbers cut at a comma or point, with next to no space between."""
    out: list[dict] = []
    for w in line:
        last = out[-1] if out else None
        if last and w["x"] - last["x"] - last["w"] < .45 * w["h"] and re.fullmatch(r"[\d,.]+", last["t"]) and re.fullmatch(r"[\d,.]+", w["t"]) and (last["t"][-1] in ",." or w["t"][0] in ",."):
            last.update(t=last["t"] + w["t"], w=w["x"] + w["w"] - last["x"])
        else:
            out.append(dict(w))
    return out


def head_kind(text: str) -> str:
    return next((kind for kind, pattern in HEADS if re.search(pattern, text, re.I)), "")


def read_table(words: list[dict], known: set[str], prices: dict[str, float]) -> list[dict]:
    """[{symbol, qty, cost, sure}]. A column counts as the quantity or the average price by its heading, checked with the
    share prices the app knows: quantity times price must give the value next to it."""
    lines = lines_of(words)
    rows, first = [], None
    for n, line in enumerate(lines):
        for i, w in enumerate(line):
            if not re.search(r"[A-Z]", w["t"]) or w["t"] != w["t"].upper():
                continue
            symbol, exact = fix_symbol(w["t"], known)
            if symbol:
                cells = [(number(c["t"]), c["x"] + c["w"] / 2, c["x"], c["x"] + c["w"]) for c in line[i + 1:]]
                cells = [c for c in cells if c[0] is not None]
                rows.append(dict(n=n, symbol=symbol, exact=exact, cells=cells))
                if cells and first is None:
                    first = n
                break
    table = [r for r in rows if r["cells"]]
    if len(table) * 2 < len(rows) or not table:
        return read_cards(lines, rows)
    # columns: numbers that stand above each other
    columns: list[dict] = []
    for r in table:
        for v, mid, left, right in r["cells"]:
            col = next((c for c in columns if left < c["right"] and right > c["left"]), None)
            if col:
                col.update(left=min(col["left"], left), right=max(col["right"], right))
            else:
                columns.append(dict(left=left, right=right, kind=""))
    columns.sort(key=lambda c: c["left"])
    for r in table:
        r["at"] = {}
        for v, mid, left, right in r["cells"]:
            i = next(i for i, c in enumerate(columns) if left < c["right"] and right > c["left"])
            r["at"].setdefault(i, v)
    top = [w for line in lines[max(0, first - 6):first] for w in line if number(w["t"]) is None]
    for i, c in enumerate(columns):
        lo = (columns[i - 1]["right"] + c["left"]) / 2 if i else c["left"] - (c["right"] - c["left"])
        hi = (c["right"] + columns[i + 1]["left"]) / 2 if i + 1 < len(columns) else float("inf")
        c["kind"] = head_kind(" ".join(w["t"] for w in top if lo <= w["x"] + w["w"] / 2 < hi))
    qty_col, proof = find_quantity(table, columns, prices)
    cost_col = next((i for i, c in enumerate(columns) if c["kind"] == "cost" and i != qty_col), None)
    out = []
    for r in table:
        q = r["at"].get(qty_col)
        out.append(dict(symbol=r["symbol"], qty=q, cost=r["at"].get(cost_col), sure=bool(r["exact"] and q and (fits(r, qty_col, prices) if proof else columns[qty_col]["kind"] == "qty"))))
    return out


def find_quantity(table: list[dict], columns: list[dict], prices: dict[str, float]) -> tuple[int | None, bool]:
    """(the column with the quantities, proven by the arithmetic). Quantity times a price in the row must give a third number."""
    votes: dict[int, int] = {}
    for r in table:
        for i, q in r["at"].items():
            if q and q == int(q) and columns[i]["kind"] not in ("cost", "price", "total", "skip") and fits(r, i, prices):
                votes[i] = votes.get(i, 0) + 1
    if votes:
        best = max(votes, key=lambda i: votes[i])
        if votes[best] * 2 >= len(table):
            return best, True
    named = [i for i, c in enumerate(columns) if c["kind"] == "qty"]
    if named:
        return named[0], False
    whole = [i for i, c in enumerate(columns) if c["kind"] == "" and all(r["at"].get(i) is None or r["at"][i] == int(r["at"][i]) for r in table)]
    return (whole[0] if whole else None), False


def fits(row: dict, i: int, prices: dict[str, float]) -> bool:
    """Does the number in column i, times a likely price in the row, give another number in the row?"""
    q, live = row["at"][i], prices.get(row["symbol"])
    others = [v for j, v in row["at"].items() if j != i and v]
    near = [p for p in others if live and .75 < p / live < 1.35] or ([live] if live else [])
    return any(abs(q * p - v) <= max(1.0, v * .002) for p in near for v in others if v is not p)


def read_cards(lines: list[list[dict]], rows: list[dict]) -> list[dict]:
    """Phone apps that show one share per block: "NABIL", and below it "Qty 100  Avg. 512.30"."""
    out = []
    for r, nxt in zip(rows, rows[1:] + [None]):
        text = " ".join(w["t"] for line in lines[r["n"]:nxt["n"] if nxt else r["n"] + 8] for w in line)
        found = lambda words: re.search(rf"\b(?:{words})\w*\.?(?:\s+(?:qty|quantity|balance|price|rate|cost|units?))?\s*[:=]?\s*(?:Rs\.?|NPR)?\s*([\d,]*\d(?:\.\d+)?)", text, re.I)  # noqa: E731
        q, c = found("qty|quantity|units?|kitta|balance|holding|shares?"), found("wacc|avg|average|cost|buy")
        if q:
            out.append(dict(symbol=r["symbol"], qty=number(q[1]), cost=number(c[1]) if c else None, sure=False))
    return out


# ----------------------------------------------------------------------------
# What the page shows for you to check
# ----------------------------------------------------------------------------
def to_check(rows: list[dict], known: set[str], prices: dict[str, float], mine: dict[str, dict]) -> list[dict]:
    """Rows ready for the table on the page: one per share, with what the app already knows and what looks odd."""
    out: dict[str, dict] = {}
    for r in rows:
        symbol, exact = fix_symbol(r["symbol"], known)
        if not symbol or symbol in out:
            continue
        qty, cost, have, live = r["qty"], r["cost"], mine.get(symbol) or {}, prices.get(symbol)
        notes = []
        if not qty:
            notes.append("Type the quantity: it could not be read.")
        elif not (r["sure"] and exact):
            notes.append("Compare this line with your picture.")
        if cost and live and not .2 < cost / live < 5:
            notes.append(f"An average price of {cost:,.2f} looks far from the price now ({live:,.2f}).")
        same = bool(have.get("qty")) and have["qty"] == qty
        if same and not cost and have.get("avg"):
            cost = round(have["avg"], 2)
        elif have.get("qty") and qty and not same:
            notes.append(f"The app had {have['qty']:g} from your messages.")
        # the same quantity, and no new price: nothing to change
        settled = same and (not r["cost"] or bool(have.get("avg")) and abs(r["cost"] - have["avg"]) <= .01 * have["avg"])
        out[symbol] = dict(symbol=symbol, qty=qty, cost=cost, price=live, same=settled, notes=notes)
    return list(out.values())


def read(image: bytes, how: str, settings: dict, known: set[str], prices: dict[str, float], mine: dict[str, dict]) -> dict:
    if not image.startswith((PNG, JPEG)):
        raise PhotoError("That is not a PNG or JPG picture.")
    if len(image) > MAX_BYTES:
        raise PhotoError("That picture is too large. Cut it down to the table with your shares.")
    if not known:
        raise PhotoError("The app has no NEPSE symbols yet. Check your internet connection and try again.")
    try:
        found = groq_rows(image, ai.groq_key(settings)) if how == "groq" else read_table(windows_words(image), known, prices)
    except requests.RequestException as exc:
        raise PhotoError(f"Could not reach Groq ({type(exc).__name__}).") from exc
    rows = to_check(found, known, prices, mine)
    seen = {r["symbol"] for r in rows}
    return dict(rows=rows, how=how, absent=sorted(s for s in mine if s not in seen) if rows else [])
