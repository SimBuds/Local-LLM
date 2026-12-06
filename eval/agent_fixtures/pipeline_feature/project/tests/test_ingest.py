import unittest
from datetime import date

from pipeline.errors import RecordError
from pipeline.ingest.csv_source import load_csv
from pipeline.ingest.jsonl_source import load_jsonl
from tests.helpers import temp_file


class CsvTests(unittest.TestCase):
    def test_aliased_headers_and_salary_forms(self):
        path = temp_file(self, "a.csv", "ref,role,employer,pay,date,tags\n"
                         "L-1, Data  Engineer ,Northwind,95k,01/03/2026,SQL; python\n"
                         'L-2,Analyst,Tallis,"64,000",2026-03-02,\n')
        first, second = load_csv(path)
        self.assertEqual((first.id, first.title, first.salary), ("L-1", "Data Engineer", 95000))
        self.assertEqual(first.posted, date(2026, 3, 1))
        self.assertEqual(first.tags, ("python", "sql"))
        self.assertEqual((second.salary, second.tags), (64000, ()))

    def test_missing_field_names_the_line(self):
        path = temp_file(self, "a.csv", "id,title,company,salary,posted\nL-1,,Northwind,1,2026-03-01\n")
        with self.assertRaisesRegex(RecordError, r"a\.csv:2: missing title"):
            load_csv(path)


class JsonlTests(unittest.TestCase):
    def test_nested_record_and_blank_lines(self):
        path = temp_file(self, "f.jsonl",
                         '{"job": {"ref": "F-1", "role": "SRE", "employer": "Orrin", "tags": ["OnCall"]},'
                         ' "pay": {"annual": 121000}, "meta": {"posted": "2026-03-06"}}\n\n')
        (only,) = load_jsonl(path)
        self.assertEqual((only.id, only.company, only.salary, only.tags),
                         ("F-1", "Orrin", 121000, ("oncall",)))

    def test_bad_line_is_reported(self):
        path = temp_file(self, "f.jsonl", "{not json\n")
        with self.assertRaisesRegex(RecordError, r"f\.jsonl:1: not JSON"):
            load_jsonl(path)


if __name__ == "__main__":
    unittest.main()
