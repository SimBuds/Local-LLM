import json
import unittest

from pipeline.export import to_json
from pipeline.models import Scored
from pipeline.report import render_text
from tests.helpers import listing


class ReportTests(unittest.TestCase):
    def test_text_report_has_a_header_a_row_each_and_a_total(self):
        lines = render_text([Scored(listing(), 70)]).splitlines()
        self.assertTrue(lines[0].startswith("ID | Title | Company"))
        self.assertTrue(lines[0].endswith("Salary | Score"))
        self.assertTrue(lines[1].startswith("T-1 | Data Engineer | Northwind Freight"))
        self.assertTrue(lines[1].endswith("95000 | 70"))
        self.assertIn("Total: 1", lines)

    def test_json_output_is_a_list_of_records(self):
        (record,) = json.loads(to_json([Scored(listing(), 70)]))
        self.assertEqual(record["id"], "T-1")
        self.assertEqual(record["posted"], "2026-03-01")
        self.assertEqual(record["tags"], ["python", "sql"])
        self.assertEqual(record["score"], 70)


if __name__ == "__main__":
    unittest.main()
