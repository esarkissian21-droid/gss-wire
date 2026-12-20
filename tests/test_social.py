import importlib.util
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "social_collect", os.path.join(HERE, "..", "research", "social_collect.py"))
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)


def post(text, langs=("en",), op="create"):
    return json.dumps({"kind": "commit", "commit": {"operation": op,
                       "collection": "app.bsky.feed.post",
                       "record": {"text": text, "langs": list(langs)}}})


class Social20261219(unittest.TestCase):
    allowed = {"NVDA", "TRV", "SPY"}

    def test_cashtags_only_listed_once_per_post(self):
        self.assertEqual(sc.tags_in("$nvda to the moon $NVDA $TRV $5 $ABCDEF", self.allowed),
                         {"NVDA", "TRV"})

    def test_ignores_prices_and_unlisted(self):
        self.assertEqual(sc.tags_in("paid $40 for $XYZ", self.allowed), set())
        self.assertEqual(sc.tags_in("US$SPY", self.allowed), set())

    def test_tally_counts_creates_only(self):
        msgs = [post("$SPY up"), post("$SPY $NVDA", langs=("ja",)), post("$SPY", op="delete"),
                "not json", json.dumps({"kind": "identity"})]
        self.assertEqual(sc.tally(msgs, self.allowed),
                         {"posts": 2, "en": 1, "tags": {"NVDA": 1, "SPY": 2}})

    def test_frozen_universe_loads(self):
        u = sc.universe()
        self.assertIn("TRV", u)
        self.assertGreater(len(u), 40)


if __name__ == "__main__":
    unittest.main()
