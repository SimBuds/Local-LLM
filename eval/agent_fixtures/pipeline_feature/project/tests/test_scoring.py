import unittest
from datetime import date

from pipeline.scoring import score, score_all
from tests.helpers import TODAY, config, listing


class ScoringTests(unittest.TestCase):
    def test_salary_tier_tags_and_freshness_add_up(self):
        settings = config(tag_weights={"python": 20, "sql": 10})
        self.assertEqual(score(listing(), settings, TODAY), 30 + 30 + 10)

    def test_stale_listing_gets_no_fresh_bonus(self):
        self.assertEqual(score(listing(posted=date(2026, 2, 1), tags=()), config(), TODAY), 30)

    def test_score_stays_between_0_and_100(self):
        high = config(tag_weights={"python": 90})
        low = config(tag_weights={"python": -90})
        self.assertEqual(score(listing(), high, TODAY), 100)
        self.assertEqual(score(listing(), low, TODAY), 0)

    def test_ranking_is_by_score_then_id(self):
        items = [listing(id="B"), listing(id="A"), listing(id="C", salary=130000)]
        self.assertEqual([s.listing.id for s in score_all(items, config(), TODAY)], ["C", "A", "B"])


if __name__ == "__main__":
    unittest.main()
