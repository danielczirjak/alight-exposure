"""Unit checks of exposure.versions against the stage-2 spec's grammars and orders.

    python3 -m unittest discover -s stage-2/tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from exposure.versions import order_key  # noqa: E402


def same(eco, a, b):
    return order_key(eco, a) == order_key(eco, b) and order_key(eco, a) is not None


def older(eco, a, b):
    return order_key(eco, a) < order_key(eco, b)


class Grammar(unittest.TestCase):
    def valid(self, eco, *texts):
        for t in texts:
            self.assertIsNotNone(order_key(eco, t), f"{eco} {t!r} should be valid")

    def invalid(self, eco, *texts):
        for t in texts:
            self.assertIsNone(order_key(eco, t), f"{eco} {t!r} should be invalid")

    def test_plain(self):
        self.valid("plain", "0.0.0", "1.10.0", "999999999.0.1")
        self.invalid("plain", "1.0", "01.0.0", "1.0.0\n", "1.0.0-rc.1", "1000000000.0.0", "١.0.0")

    def test_wren(self):
        self.valid("wren", "1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7",
                   "1.0.0+01", "1.0.0-0a", "1.0.0-a-b.--", "1.0.0-0")
        self.invalid("wren", "1.0.0-01", "1.0.0-", "1.0.0+", "1.0.0-a..b", "1.0", "1.0.0-é",
                     "01.0.0", "1.0.0+a+b")

    def test_heron(self):
        self.valid("heron", "2.0", "1.4.2", "1!0.3", "2.0rc1", "2.0.post3", "3.1.dev0", "1",
                   "1.2.3.4.5", "0!0")
        self.invalid("heron", "1.2.3.4.5.6", "2.0rc1.post1", "2.0-rc1", "2.0.rc1", "v1.0",
                     "01.0", "1!", "2.0post1", "2.0.a1")

    def test_heron_73_characters_is_grammatical_but_over_64(self):
        n = "999999999"
        text = f"{n}!{n}.{n}.{n}.{n}.{n}.post{n}"
        self.assertEqual(len(text), 73)
        self.assertIsNone(order_key("heron", text))
        self.assertIsNotNone(order_key("heron", f"{n}!{n}.{n}.{n}"))

    def test_crane(self):
        self.valid("crane", "1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "1a", "1.", "1-~",
                   "007", "1:1-0")
        self.invalid("crane", "a1", ":1", "1-", "1--1", "1_2", "1234567890", "1.2-1234567890",
                     "01:1.0", "1 .0")

    def test_64_character_limit_everywhere(self):
        self.assertIsNone(order_key("crane", "1" + "." * 64))
        self.assertIsNotNone(order_key("crane", "1" + "." * 63))


class Orders(unittest.TestCase):
    def test_wren(self):
        self.assertTrue(older("wren", "1.0.0-alpha", "1.0.0-1"))
        self.assertTrue(older("wren", "1.0.0-rc10", "1.0.0-rc2"))
        self.assertTrue(older("wren", "1.0.0-rc.1", "1.0.0"))
        self.assertTrue(older("wren", "1.0.0-alpha", "1.0.0-alpha.1"))
        self.assertTrue(older("wren", "1.0.0-alpha.beta", "1.0.0-alpha.1"))  # numeric is newer
        self.assertTrue(older("wren", "1.0.0-beta.2", "1.0.0-beta.11"))
        self.assertTrue(same("wren", "1.0.0+a", "1.0.0+b"))
        self.assertTrue(same("wren", "1.0.0-rc.1+x", "1.0.0-rc.1"))
        self.assertTrue(older("wren", "1.9.0", "1.10.0"))
        self.assertTrue(older("wren", "2.0.0-rc.1", "2.0.0"))

    def test_heron(self):
        self.assertTrue(same("heron", "2.0", "2.0.0"))
        self.assertTrue(same("heron", "2.0", "0!2.0"))
        self.assertTrue(older("heron", "9.0", "1!0.1"))
        chain = ["2.0.dev1", "2.0a1", "2.0b1", "2.0rc1", "2.0", "2.0.post1"]
        for a, b in zip(chain, chain[1:]):
            self.assertTrue(older("heron", a, b), (a, b))
        self.assertTrue(older("heron", "2.0rc1", "2.0rc2"))
        self.assertTrue(older("heron", "1.9", "1.10"))

    def test_crane(self):
        self.assertTrue(same("crane", "1a", "1a0"))
        self.assertTrue(same("crane", "1.", "1.0"))
        self.assertTrue(same("crane", "1", "1-0"))
        self.assertTrue(same("crane", "1.02", "1.2"))
        self.assertTrue(same("crane", "0:1.0-1", "1.0-1"))
        self.assertTrue(older("crane", "1-~", "1"))
        self.assertTrue(older("crane", "1.0", "1.0.0"))
        self.assertTrue(older("crane", "1.0~rc1-1", "1.0-1"))
        self.assertTrue(older("crane", "1.0~rc1", "1.0"))
        self.assertTrue(older("crane", "1.0", "1.0a"))
        self.assertTrue(older("crane", "1.0a", "1.0."))
        self.assertTrue(older("crane", "1.0.", "1.0+"))
        self.assertTrue(older("crane", "1.0-1", "1.0-2"))
        self.assertTrue(older("crane", "1.2", "1:0.1"))
        self.assertTrue(older("crane", "1.0A", "1.0a"))
        self.assertTrue(older("crane", "1.9", "1.10"))
        self.assertTrue(older("crane", "1.0~~", "1.0~"))

    def test_crane_tilde_after_zero_parts(self):
        """Verifier's T18 defect: "~" must stay older after an all-zero part and against an
        absent revision."""
        self.assertTrue(older("crane", "2:0~rc1", "2:0"))
        self.assertTrue(older("crane", "1-0~", "1"))
        self.assertTrue(older("crane", "0~", "0"))
        self.assertTrue(older("crane", "1.0~", "1.0"))
        self.assertTrue(older("crane", "1~~", "1~"))
        self.assertTrue(older("crane", "1~", "1"))
        self.assertTrue(older("crane", "0~", "00"))
        self.assertTrue(same("crane", "0", "00"))
        self.assertTrue(same("crane", "1-0", "1-00"))
        self.assertTrue(older("crane", "1.0-0~", "1.0"))


if __name__ == "__main__":
    unittest.main()
