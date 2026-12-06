import unittest

from pipeline.filters import apply_filters
from tests.helpers import config, listing


class FilterTests(unittest.TestCase):
    def test_minimum_salary_is_inclusive(self):
        items = [listing(id="A", salary=59999), listing(id="B", salary=60000)]
        self.assertEqual([x.id for x in apply_filters(items, config(min_salary=60000))], ["B"])

    def test_excluded_company_ignores_case(self):
        items = [listing(id="A", company="BRACKWATER"), listing(id="B")]
        kept = apply_filters(items, config(exclude_companies=["Brackwater"]))
        self.assertEqual([x.id for x in kept], ["B"])

    def test_every_required_tag_must_be_present(self):
        items = [listing(id="A", tags=("sql",)), listing(id="B")]
        kept = apply_filters(items, config(required_tags=["sql", "python"]))
        self.assertEqual([x.id for x in kept], ["B"])


if __name__ == "__main__":
    unittest.main()
