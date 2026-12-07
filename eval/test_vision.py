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

    def test_the_default_set_is_three_charts_with_unique_keys(self):
        self.assertEqual(len(vt.TASKS), 3)
        self.assertEqual(len({t.expected and tuple(t.expected.values()) for t in vt.TASKS.values()}), 3)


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
        self.assertIn("| 1 | `strong` | 6/6 | 30/30 |", text)
        self.assertIn("| 2 | `weak` | 0/6 | 21/30 |", text)

    def test_a_model_whose_calls_all_failed_is_shown_as_failed_not_zero(self):
        keys = list(vt.TASKS)
        text = self.summary_for({"dead": {k: [{"ok": False, "error": "x"}] for k in keys}})
        self.assertIn("(all failed)", text)

    def test_the_summary_says_how_a_chart_is_scored(self):
        keys = list(vt.TASKS)
        text = self.summary_for({"m": {k: [self.attempt(True, 5)] for k in keys}})
        self.assertIn("every bar", text)
        self.assertIn("thinking off", text)


if __name__ == "__main__":
    unittest.main()
