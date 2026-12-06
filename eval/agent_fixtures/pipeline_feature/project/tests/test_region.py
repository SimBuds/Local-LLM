"""First acceptance test for docs/region.md. It covers only part of it."""

import unittest

from pipeline.filters import apply_filters
from pipeline.ingest.csv_source import load_csv
from tests.helpers import config, temp_file


class RegionTests(unittest.TestCase):
    def load(self):
        return load_csv(temp_file(self, "a.csv", "id,title,company,salary,posted,region\n"
                                  "L-1,Data Engineer,Northwind,95000,2026-03-01,  North \n"
                                  "L-2,Analyst,Tallis,70000,2026-03-01,south\n"))

    def test_csv_region_is_trimmed_and_lower_cased(self):
        self.assertEqual([x.region for x in self.load()], ["north", "south"])

    def test_excluded_region_is_dropped(self):
        kept = apply_filters(self.load(), config(exclude_regions=["North"]))
        self.assertEqual([x.id for x in kept], ["L-2"])


if __name__ == "__main__":
    unittest.main()
