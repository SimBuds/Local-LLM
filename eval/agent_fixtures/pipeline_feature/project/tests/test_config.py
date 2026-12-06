import unittest

from pipeline.config import load_config, validate
from pipeline.errors import ConfigError
from tests.helpers import temp_file


class ConfigTests(unittest.TestCase):
    def test_defaults_fill_what_is_left_out(self):
        config = validate({"min_salary": 50000})
        self.assertEqual(config["min_salary"], 50000)
        self.assertEqual(config["exclude_companies"], [])
        self.assertEqual(config["salary_tiers"], [(120000, 40), (90000, 30), (60000, 15)])

    def test_names_are_compared_in_lower_case(self):
        config = validate({"exclude_companies": [" Brackwater "], "tag_weights": {"SQL": 10}})
        self.assertEqual(config["exclude_companies"], ["brackwater"])
        self.assertEqual(config["tag_weights"], {"sql": 10})

    def test_unknown_setting_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "unknown setting: colour"):
            validate({"colour": "red"})

    def test_wrong_types_are_refused(self):
        for bad in ({"min_salary": "1"}, {"min_salary": True}, {"required_tags": "sql"},
                    {"tag_weights": {"sql": 1.5}}, {"salary_tiers": [[1]]}):
            with self.subTest(bad), self.assertRaises(ConfigError):
                validate(bad)

    def test_file_that_is_not_json(self):
        with self.assertRaisesRegex(ConfigError, "not JSON"):
            load_config(temp_file(self, "c.json", "{"))


if __name__ == "__main__":
    unittest.main()
