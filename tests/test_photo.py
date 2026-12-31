"""Screenshots of holdings: from words on a picture to a table. The pictures and all numbers in them are made up."""
import base64
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ai  # noqa: E402
import holdings_photo as photo  # noqa: E402

PRICES = {"NABIL": 561.0, "UPPER": 184.2, "HIDCL": 236.5, "SHIVM": 559.0, "NTC": 938.5, "CBBL": 816.0}
KNOWN = set(PRICES) | {"ILBS", "LLBS", "SHL", "NICD83-84"}
HELD = {"NABIL": 100, "UPPER": 250, "HIDCL": 1200, "SHIVM": 55, "NTC": 40, "CBBL": 18}
COST = {"NABIL": 510.51, "UPPER": 206.30, "HIDCL": 215.22, "SHIVM": 626.08, "NTC": 854.04, "CBBL": 913.92}
AVG = {"NABIL": 532.95, "UPPER": 174.99, "HIDCL": 224.67, "SHIVM": 531.05}
PIXEL = photo.PNG + b"rest"


def words(name):
    return json.loads((HERE / "pictures" / f"{name}.json").read_text(encoding="utf-8"))


def table(ws, prices=PRICES):
    return {r["symbol"]: r for r in photo.read_table(ws, KNOWN, prices)}


class Tables(unittest.TestCase):
    def test_meroshare_has_quantities_but_no_cost(self):
        got = table(words("meroshare"))
        self.assertEqual({s: r["qty"] for s, r in got.items()}, HELD)
        self.assertEqual({r["cost"] for r in got.values()}, {None})
        self.assertTrue(all(r["sure"] for r in got.values()))

    def test_a_table_with_the_average_cost(self):
        got = table(words("wacc"))
        self.assertEqual({s: (r["qty"], r["cost"]) for s, r in got.items()}, {s: (HELD[s], COST[s]) for s in HELD})

    def test_without_headings_the_arithmetic_finds_the_quantity(self):
        ws = words("meroshare")
        first = next(w["y"] for w in ws if w["t"] == "NABIL")
        ws = [w for w in ws if w["y"] >= first - 2]
        self.assertEqual({s: r["qty"] for s, r in table(ws).items()}, HELD)

    def test_old_prices_still_work_with_headings(self):
        got = table(words("meroshare"), {})
        self.assertEqual({s: r["qty"] for s, r in got.items()}, HELD)

    def test_a_misread_digit_is_marked(self):
        ws = words("meroshare")
        next(w for w in ws if w["t"] == "250")["t"] = "260"
        got = table(ws)
        self.assertFalse(got["UPPER"]["sure"])
        self.assertTrue(got["NABIL"]["sure"])

    def test_a_missing_number_leaves_the_quantity_open(self):
        ws = [w for w in words("meroshare") if w["t"] != "1,200"]
        got = table(ws)
        self.assertIsNone(got["HIDCL"]["qty"])
        self.assertEqual(got["UPPER"]["qty"], 250)

    def test_phone_cards(self):
        got = table(words("phone"))
        self.assertEqual({s: (r["qty"], r["cost"]) for s, r in got.items()}, {s: (HELD[s], AVG[s]) for s in AVG})

    def test_numbers_cut_in_two(self):
        line = [dict(t="1", x=10, y=0, w=6, h=12), dict(t=",234", x=17, y=0, w=20, h=12), dict(t=".50", x=38, y=0, w=14, h=12), dict(t="99", x=90, y=0, w=12, h=12)]
        self.assertEqual([w["t"] for w in photo.glue(line)], ["1,234.50", "99"])

    def test_nothing_on_the_picture(self):
        self.assertEqual(photo.read_table([], KNOWN, PRICES), [])
        self.assertEqual(photo.read_table([dict(t="Hello", x=0, y=0, w=30, h=10)], KNOWN, PRICES), [])


class Symbols(unittest.TestCase):
    def test_letters_that_look_alike(self):
        self.assertEqual(photo.fix_symbol("NABIL", KNOWN), ("NABIL", True))
        self.assertEqual(photo.fix_symbol("NAB1L", KNOWN), ("NABIL", False))
        self.assertEqual(photo.fix_symbol("CB8L", KNOWN), ("CBBL", False))
        self.assertEqual(photo.fix_symbol("NICD83/84", KNOWN), ("NICD83-84", True))

    def test_never_a_guess_between_two(self):
        self.assertEqual(photo.fix_symbol("1LBS", KNOWN), ("", False))
        self.assertEqual(photo.fix_symbol("TOTAL", KNOWN), ("", False))


class Checking(unittest.TestCase):
    def row(self, mine=None, **k):
        r = dict(dict(symbol="NABIL", qty=100.0, cost=None, sure=True), **k)
        return photo.to_check([r], KNOWN, PRICES, {"NABIL": mine} if mine else {})[0]

    def test_known_cost_is_filled_in_only_for_the_same_quantity(self):
        same = self.row(dict(qty=100, avg=512.304))
        self.assertEqual((same["cost"], same["same"]), (512.3, True))
        other = self.row(dict(qty=80, avg=512.3))
        self.assertEqual((other["cost"], other["same"]), (None, False))
        self.assertIn("The app had 80", other["notes"][0])

    def test_a_new_cost_is_a_change(self):
        self.assertFalse(self.row(dict(qty=100, avg=500.0), cost=520.0)["same"])
        self.assertTrue(self.row(dict(qty=100, avg=500.0), cost=500.4)["same"])

    def test_odd_numbers_are_pointed_out(self):
        self.assertIn("far from the price now", self.row(cost=51230.0)["notes"][0])
        self.assertIn("could not be read", self.row(qty=None)["notes"][0])
        self.assertIn("Compare this line", self.row(sure=False)["notes"][0])

    def test_a_share_appears_once(self):
        r = dict(symbol="NTC", qty=1.0, cost=None, sure=True)
        self.assertEqual(len(photo.to_check([r, dict(r, qty=2.0)], KNOWN, PRICES, {})), 1)


class Reading(unittest.TestCase):
    def test_only_pictures(self):
        for bad in (b"", b"GIF89a", b"<html>"):
            with self.assertRaises(photo.PhotoError):
                photo.read(bad, "pc", {}, KNOWN, PRICES, {})

    def test_on_this_pc_nothing_is_sent(self):
        with mock.patch.object(photo, "windows_words", return_value=words("meroshare")), mock.patch("requests.post") as post:
            got = photo.read(PIXEL, "pc", {"groq_api_key": "gsk_x"}, KNOWN, PRICES, {"NABIL": dict(qty=100, avg=500.0), "SHL": dict(qty=5, avg=None)})
        post.assert_not_called()
        self.assertEqual((len(got["rows"]), got["absent"]), (6, ["SHL"]))

    def test_groq_needs_a_key(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}), self.assertRaises(photo.PhotoError):
            photo.read(PIXEL, "groq", {}, KNOWN, PRICES, {})

    def test_groq_answer(self):
        answer = '{"rows": [{"symbol": "NABIL", "quantity": "1,000", "average_price": 512.3}, {"symbol": "TOTAL", "quantity": 5}, {"symbol": "NTC", "quantity": null}]}'
        with mock.patch.object(ai, "groq_post", return_value=answer) as post:
            got = photo.read(PIXEL, "groq", {"groq_api_key": "gsk_x"}, KNOWN, PRICES, {})
        self.assertEqual([(r["symbol"], r["qty"], r["cost"]) for r in got["rows"]], [("NABIL", 1000, 512.3), ("NTC", None, None)])
        sent = post.call_args.args[1]["messages"][0]["content"][1]["image_url"]["url"]
        self.assertEqual(base64.b64decode(sent.split(",")[1]), PIXEL)
        with mock.patch.object(ai, "groq_post", return_value="sorry"), self.assertRaises(photo.PhotoError):
            photo.read(PIXEL, "groq", {"groq_api_key": "gsk_x"}, KNOWN, PRICES, {})


@unittest.skipUnless(os.name == "nt", "the text reader is part of Windows")
class OnWindows(unittest.TestCase):
    def test_real_pictures(self):
        for name, cost in (("meroshare", {}), ("wacc", COST), ("phone", AVG)):
            try:
                ws = photo.windows_words((HERE / "pictures" / f"{name}.png").read_bytes())
            except photo.PhotoError as exc:
                self.skipTest(str(exc))
            got = table(ws)
            print(f"\n{name}: " + ", ".join(f"{s} {r['qty']} @ {r['cost']}{'' if r['sure'] else ' (?)'}" for s, r in got.items()) + "\n  " + " ".join(w["t"] for w in ws))
            want = AVG if name == "phone" else HELD
            for s in want:
                with self.subTest(picture=name, share=s):
                    self.assertIn(s, got)
                    self.assertEqual((got[s]["qty"], got[s]["cost"]), (HELD[s], cost.get(s)))


if __name__ == "__main__":
    unittest.main()
