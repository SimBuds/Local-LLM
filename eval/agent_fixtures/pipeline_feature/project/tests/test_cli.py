import contextlib
import io
import json
import unittest

from pipeline.cli import main
from tests.helpers import temp_file

CSV = ("id,title,company,salary,posted,tags\n"
       "L-1,Data Engineer,Northwind,95000,2026-03-01,python\n"
       "L-2,Analyst,Tallis,40000,2026-03-01,sql\n")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_run_filters_scores_and_prints_json(self):
        settings = temp_file(self, "c.json", json.dumps({"min_salary": 50000}))
        code, out, _ = run("run", "--config", settings, "--input", temp_file(self, "a.csv", CSV),
                           "--format", "json", "--today", "2026-03-10")
        self.assertEqual(code, 0)
        self.assertEqual([(r["id"], r["score"]) for r in json.loads(out)], [("L-1", 40)])

    def test_bad_config_exits_2_with_a_message(self):
        settings = temp_file(self, "c.json", json.dumps({"min_salary": "lots"}))
        code, out, err = run("run", "--config", settings, "--input", temp_file(self, "a.csv", CSV))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("error: min_salary", err)

    def test_unsupported_input_exits_2(self):
        settings = temp_file(self, "c.json", "{}")
        code, _, err = run("run", "--config", settings, "--input", temp_file(self, "a.xml", ""))
        self.assertEqual(code, 2)
        self.assertIn("unsupported file type", err)


if __name__ == "__main__":
    unittest.main()
