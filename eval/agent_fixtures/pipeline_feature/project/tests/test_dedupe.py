import unittest
from datetime import date

from pipeline.dedupe import dedupe
from tests.helpers import listing


class DedupeTests(unittest.TestCase):
    def test_newest_duplicate_wins_and_order_is_first_seen(self):
        old = listing(id="A", posted=date(2026, 2, 1))
        other = listing(id="B", title="Analyst")
        new = listing(id="C", company=" northwind  freight ", posted=date(2026, 3, 5))
        self.assertEqual([x.id for x in dedupe([old, other, new])], ["C", "B"])

    def test_same_day_keeps_the_better_paid_then_the_first(self):
        low = listing(id="A", salary=90000)
        high = listing(id="B", salary=99000)
        again = listing(id="C", salary=99000)
        self.assertEqual([x.id for x in dedupe([low, high, again])], ["B"])


if __name__ == "__main__":
    unittest.main()
