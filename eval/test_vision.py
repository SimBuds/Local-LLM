#!/usr/bin/env python3
"""
Unit tests for the image benchmark: the PNG writer, the generated chart task and
run-vision.py's scoring and summary. No live server: gateway calls are patched.

    python3 -m unittest eval/test_vision.py -v
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

_PATH = Path(__file__).resolve().parent / "run-vision.py"
_spec = importlib.util.spec_from_file_location("run_vision", _PATH)
rv = importlib.util.module_from_spec(_spec)
sys.modules["run_vision"] = rv
_spec.loader.exec_module(rv)

import _png  # noqa: E402  (run-vision.py put eval/ on sys.path)
import vision_tasks as vt  # noqa: E402


def decode(png: bytes) -> tuple[int, int, list[list[tuple[int, int, int]]]]:
    """A minimal PNG reader for what _png writes: 8-bit RGB, filter 0 rows."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    at, chunks = 8, []
    while at < len(png):
        (n,), kind = struct.unpack(">I", png[at:at + 4]), png[at + 4:at + 8]
        body = png[at + 8:at + 8 + n]
        (crc,) = struct.unpack(">I", png[at + 8 + n:at + 12 + n])
        assert crc == zlib.crc32(kind + body), kind
        chunks.append((kind, body))
        at += 12 + n
    assert [k for k, _ in chunks][0] == b"IHDR" and chunks[-1][0] == b"IEND"
    w, h, depth, colour, _c, _f, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    assert (depth, colour, interlace) == (8, 2, 0)
    raw = zlib.decompress(b"".join(b for k, b in chunks if k == b"IDAT"))
    rows = []
    for y in range(h):
        line = raw[y * (1 + 3 * w):(y + 1) * (1 + 3 * w)]
        assert line[0] == 0
        rows.append([tuple(line[1 + 3 * x:4 + 3 * x]) for x in range(w)])
    return w, h, rows


class PngTests(unittest.TestCase):
    def test_a_blank_canvas_decodes_to_its_background(self):
        w, h, rows = decode(_png.Canvas(4, 3, (10, 20, 30)).png())
        self.assertEqual((w, h), (4, 3))
        self.assertEqual({px for row in rows for px in row}, {(10, 20, 30)})

    def test_a_rect_covers_exactly_its_pixels(self):
        c = _png.Canvas(6, 5, (255, 255, 255))
        c.rect(1, 2, 3, 2, (9, 8, 7))
        _w, _h, rows = decode(c.png())
        inside = {(x, y) for y, row in enumerate(rows) for x, px in enumerate(row) if px == (9, 8, 7)}
        self.assertEqual(inside, {(x, y) for x in (1, 2, 3) for y in (2, 3)})

    def test_a_rect_past_the_edge_is_clipped_not_wrapped(self):
        c = _png.Canvas(4, 4, (0, 0, 0))
        c.rect(2, 2, 10, 10, (1, 1, 1))
        c.rect(-5, -5, 6, 6, (2, 2, 2))
        _w, _h, rows = decode(c.png())
        self.assertEqual(rows[0], [(2, 2, 2), (0, 0, 0), (0, 0, 0), (0, 0, 0)])
        self.assertEqual(rows[3], [(0, 0, 0), (0, 0, 0), (1, 1, 1), (1, 1, 1)])

    def test_text_draws_the_glyph_at_the_scale_asked(self):
        c = _png.Canvas(20, 20, (255, 255, 255))
        c.text(0, 0, "1", (0, 0, 0), scale=2)
        _w, _h, rows = decode(c.png())
        ink = {(x, y) for y, row in enumerate(rows) for x, px in enumerate(row) if px == (0, 0, 0)}
        want = {(gx * 2 + dx, gy * 2 + dy)
                for gy, line in enumerate(_png.FONT["1"]) for gx, bit in enumerate(line) if bit == "#"
                for dx in (0, 1) for dy in (0, 1)}
        self.assertEqual(ink, want)

    def test_every_glyph_is_five_by_seven_and_distinct(self):
        self.assertEqual({(len(g), *{len(r) for r in g}) for g in _png.FONT.values()}, {(7, 5)})
        self.assertEqual(len({tuple(g) for g in _png.FONT.values()}), len(_png.FONT))

    def test_text_width_matches_what_text_draws(self):
        self.assertEqual(_png.text_width("100", 3), 3 * 5 * 3 + 2 * 3)
        self.assertEqual(_png.text_width("", 3), 0)

    def test_a_character_without_a_glyph_raises(self):
        with self.assertRaises(KeyError):
            _png.Canvas(10, 10, (0, 0, 0)).text(0, 0, "?", (1, 1, 1))


class ChartTaskTests(unittest.TestCase):
    def test_the_same_seed_gives_the_same_image_and_answer(self):
        a, b = vt.chart_task(7, 5), vt.chart_task(7, 5)
        self.assertEqual(a.images, b.images)
        self.assertEqual(a.expected, b.expected)

    def test_different_seeds_give_different_charts(self):
        self.assertNotEqual(vt.chart_task(1, 5).expected, vt.chart_task(2, 5).expected)

    def test_values_are_steps_of_five_inside_the_axis(self):
        for seed in range(20):
            for v in vt.chart_task(seed, 5).expected.values():
                self.assertEqual(v % 5, 0)
                self.assertTrue(5 <= v <= 95, v)

    def test_each_bar_is_drawn_to_the_height_of_its_value(self):
        task = vt.chart_task(3, 5)
        _w, _h, rows = decode(task.images[0])
        for label, value in task.expected.items():
            x = vt.bar_centre(list(task.expected).index(label), len(task.expected))
            height = sum(1 for y in range(len(rows)) if rows[y][x] == vt.BAR)
            self.assertEqual(height, value * vt.PX_PER_UNIT, label)

    def test_the_schema_requires_one_integer_per_bar(self):
        task = vt.chart_task(3, 5)
        self.assertEqual(task.schema["required"], list(task.expected))
        self.assertEqual({p["type"] for p in task.schema["properties"].values()}, {"integer"})

    def test_an_eight_bar_chart_draws_every_bar_to_its_value_without_touching(self):
        task = vt.chart_task(5, 8, grid=20)
        _w, _h, rows = decode(task.images[0])
        for i, value in enumerate(task.expected.values()):
            x = vt.bar_centre(i, 8)
            self.assertEqual(sum(1 for row in rows if row[x] == vt.BAR), value * vt.PX_PER_UNIT)
        gap = (vt.bar_centre(0, 8) + vt.bar_centre(1, 8)) // 2
        self.assertEqual(sum(1 for row in rows if row[gap] == vt.BAR), 0)

    def test_the_grid_argument_sets_how_many_gridlines_are_drawn(self):
        for grid, lines in ((10, 10), (20, 5)):
            _w, _h, rows = decode(vt.chart_task(5, 8, grid=grid).images[0])
            self.assertEqual(sum(1 for row in rows if row[vt.LEFT + 2] == vt.GRID), lines)


def ink(text: str, scale: int) -> int:
    """Pixels text() fills for `text`."""
    return sum(line.count("#") for ch in text for line in _png.FONT[ch]) * scale * scale


def count(rows, colour) -> int:
    return sum(1 for row in rows for px in row if px == colour)


class TableTaskTests(unittest.TestCase):
    def test_keys_are_row_letter_then_column_number(self):
        task = vt.table_task(1, 2, 3)
        self.assertEqual(list(task.expected), ["A1", "A2", "A3", "B1", "B2", "B3"])

    def test_every_header_and_cell_is_drawn_whole(self):
        # Equal ink means nothing was clipped and no two texts overlap.
        task = vt.table_task(4, 6, 4)
        _w, _h, rows = decode(task.images[0])
        texts = ["A", "B", "C", "D", "E", "F", "1", "2", "3", "4",
                 *(str(v) for v in task.expected.values())]
        self.assertEqual(count(rows, vt.BLACK), sum(ink(t, vt.TABLE_SCALE) for t in texts))

    def test_cells_are_two_or_three_digit_numbers(self):
        for seed in range(10):
            for v in vt.table_task(seed, 6, 4).expected.values():
                self.assertTrue(10 <= v <= 999, v)


class DigitsTaskTests(unittest.TestCase):
    def test_each_line_is_a_string_of_the_asked_length(self):
        task = vt.digits_task(2, 4, 8, 4)
        self.assertEqual(list(task.expected), ["line1", "line2", "line3", "line4"])
        for line in task.expected.values():
            self.assertRegex(line, r"^[0-9]{8}$")

    def test_every_digit_is_drawn_whole_at_both_sizes(self):
        for lines, length, scale in ((4, 8, 4), (8, 12, 2)):
            task = vt.digits_task(2, lines, length, scale)
            _w, _h, rows = decode(task.images[0])
            self.assertEqual(count(rows, vt.BLACK),
                             sum(ink(t, scale) for t in task.expected.values()))

    def test_a_grid_too_big_for_the_canvas_is_refused(self):
        with self.assertRaises(ValueError):
            vt.digits_task(2, 4, 40, 4)


class CountTaskTests(unittest.TestCase):
    def test_each_colour_covers_exactly_its_count_of_squares(self):
        # Equal area means no square overlaps another or leaves the canvas.
        for seed in range(10):
            task = vt.count_task(seed)
            _w, _h, rows = decode(task.images[0])
            for name, n in task.expected.items():
                self.assertEqual(count(rows, vt.SHAPE_COLOURS[name]), n * vt.SQUARE ** 2, name)

    def test_every_colour_appears_at_least_once(self):
        for seed in range(10):
            self.assertTrue(all(1 <= n <= 7 for n in vt.count_task(seed).expected.values()))


class DiffTaskTests(unittest.TestCase):
    def test_the_two_charts_differ_exactly_on_the_bars_marked_true(self):
        for seed in range(10):
            task = vt.diff_task(seed, 5)
            self.assertEqual(len(task.images), 2)
            (_a, _b, first), (_c, _d, second) = (decode(i) for i in task.images)
            for i, (label, changed) in enumerate(task.expected.items()):
                x = vt.bar_centre(i, 5)
                heights = [sum(1 for row in rows if row[x] == vt.BAR) for rows in (first, second)]
                self.assertEqual(heights[0] != heights[1], changed, (seed, label))

    def test_at_least_one_bar_changes_and_at_least_one_stays(self):
        for seed in range(20):
            flags = list(vt.diff_task(seed, 5).expected.values())
            self.assertTrue(any(flags) and not all(flags), seed)


def near_miss(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 5
    return value[:-1] + str((int(value[-1]) + 1) % 10)


class EveryTaskTests(unittest.TestCase):
    """Each task in the default set: the right answer passes and a near miss fails."""

    def test_keys_match_and_are_unique(self):
        self.assertEqual([t.key for t in vt.TASKS.values()], list(vt.TASKS))

    def test_the_set_holds_every_task_type(self):
        kinds = {k.split("_")[0] for k in vt.TASKS}
        self.assertEqual(kinds, {"chart", "table", "digits", "count", "diff"})
        self.assertGreaterEqual(len(vt.TASKS), 10)

    def test_the_right_answer_passes(self):
        for task in vt.TASKS.values():
            with self.subTest(task=task.key):
                r = vt.evaluate(task, json.dumps(task.expected))
                self.assertTrue(r["ok"])
                self.assertEqual(r["n_pass"], r["n_checks"])

    def test_one_wrong_value_anywhere_fails(self):
        for task in vt.TASKS.values():
            for label, value in task.expected.items():
                with self.subTest(task=task.key, label=label):
                    r = vt.evaluate(task, json.dumps({**task.expected, label: near_miss(value)}))
                    self.assertFalse(r["ok"])
                    self.assertEqual(r["n_pass"], r["n_checks"] - 1)

    def test_the_right_value_as_the_wrong_type_fails(self):
        for task in vt.TASKS.values():
            with self.subTest(task=task.key):
                swapped = {k: (str(v) if type(v) is int else 1 if v is True else 0 if v is False
                               else int(v)) for k, v in task.expected.items()}
                self.assertEqual(vt.evaluate(task, json.dumps(swapped))["n_pass"], 0)

    def test_the_same_seed_gives_the_same_task(self):
        for build in (lambda: vt.table_task(3, 4, 3), lambda: vt.digits_task(3, 4, 8, 4),
                      lambda: vt.count_task(3), lambda: vt.diff_task(3, 5)):
            a, b = build(), build()
            self.assertEqual((a.images, a.expected, a.prompt), (b.images, b.expected, b.prompt))

    def test_the_schema_names_every_key_with_its_type(self):
        names = {int: "integer", str: "string", bool: "boolean"}
        for task in vt.TASKS.values():
            with self.subTest(task=task.key):
                self.assertEqual(task.schema["required"], list(task.expected))
                self.assertEqual({k: p["type"] for k, p in task.schema["properties"].items()},
                                 {k: names[type(v)] for k, v in task.expected.items()})

    def test_every_image_fits_a_telegram_sized_budget(self):
        for task in vt.TASKS.values():
            for image in task.images:
                w, h, _rows = decode(image)
                self.assertEqual((w, h), (vt.WIDTH, vt.HEIGHT), task.key)


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.task = vt.chart_task(3, 5)

    def test_the_right_answer_passes(self):
        r = vt.evaluate(self.task, json.dumps(self.task.expected))
        self.assertTrue(r["ok"])
        self.assertEqual((r["n_pass"], r["n_checks"]), (5, 5))

    def test_one_wrong_value_fails_and_counts_the_rest(self):
        wrong = dict(self.task.expected)
        first = next(iter(wrong))
        wrong[first] += 5
        r = vt.evaluate(self.task, json.dumps(wrong))
        self.assertFalse(r["ok"])
        self.assertEqual((r["n_pass"], r["n_checks"]), (4, 5))

    def test_a_missing_bar_fails(self):
        short = dict(self.task.expected)
        short.popitem()
        self.assertFalse(vt.evaluate(self.task, json.dumps(short))["ok"])

    def test_an_extra_key_fails(self):
        r = vt.evaluate(self.task, json.dumps({**self.task.expected, "Z": 10}))
        self.assertFalse(r["ok"])

    def test_a_reply_that_is_not_json_fails_with_nothing_right(self):
        r = vt.evaluate(self.task, "A is 40, B is 10")
        self.assertFalse(r["ok"])
        self.assertFalse(r["valid_json"])
        self.assertEqual(r["n_pass"], 0)

    def test_json_that_is_not_an_object_fails(self):
        self.assertFalse(vt.evaluate(self.task, "[40, 10]")["ok"])

    def test_a_true_is_not_a_one(self):
        # bool is an int in Python, and 1 == True.
        answer = {k: True for k in self.task.expected}
        self.assertEqual(vt.evaluate(self.task, json.dumps(answer))["n_pass"], 0)


class RefuseTextOnlyTests(unittest.TestCase):
    def test_a_model_without_a_projector_is_refused_by_name(self):
        with mock.patch.object(rv, "has_projector", side_effect=lambda m: m == "qwen4"):
            with self.assertRaises(SystemExit) as cm:
                rv.require_projector(["qwen4", "lite:think"])
        self.assertIn("lite", str(cm.exception))
        self.assertNotIn("qwen4", str(cm.exception).split("projector")[0])

    def test_models_with_projectors_pass(self):
        with mock.patch.object(rv, "has_projector", return_value=True):
            rv.require_projector(["qwen4"])


class SummaryTests(unittest.TestCase):
    def summary_for(self, results: dict) -> str:
        tasks = list(vt.TASKS.values())
        args = argparse.Namespace(attempts=2, thinking="off")
        with tempfile.TemporaryDirectory() as d:
            rv.write_summary(Path(d), results, args, tasks)
            return (Path(d) / "summary.md").read_text(encoding="utf-8")

    @staticmethod
    def attempt(ok: bool, right: int) -> dict:
        return {"ok": True, "valid_json": True, "passed": ok, "n_pass": right, "n_checks": 5,
                "elapsed_s": 2.0, "tok_per_s": 40.0, "prompt_tokens": 400, "text": "{}"}

    def test_models_are_ranked_by_charts_read_right(self):
        keys = list(vt.TASKS)
        text = self.summary_for({
            "weak": {k: [self.attempt(False, 3), self.attempt(False, 4)] for k in keys},
            "strong": {k: [self.attempt(True, 5), self.attempt(True, 5)] for k in keys}})
        self.assertLess(text.index("`strong`"), text.index("`weak`"))
        n = len(keys) * 2
        self.assertIn(f"| 1 | `strong` | {n}/{n} | {n * 5}/{n * 5} |", text)
        self.assertIn(f"| 2 | `weak` | 0/{n} | {n * 7 // 2}/{n * 5} |", text)
        self.assertIn("Images right", text)

    def test_a_model_whose_calls_all_failed_is_shown_as_failed_not_zero(self):
        keys = list(vt.TASKS)
        text = self.summary_for({"dead": {k: [{"ok": False, "error": "x"}] for k in keys}})
        self.assertIn("(all failed)", text)

    def test_the_summary_says_how_a_chart_is_scored(self):
        keys = list(vt.TASKS)
        text = self.summary_for({"m": {k: [self.attempt(True, 5)] for k in keys}})
        self.assertIn("every value", text)
        self.assertIn("thinking off", text)


if __name__ == "__main__":
    unittest.main()
