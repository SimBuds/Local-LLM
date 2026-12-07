"""
Image tasks for run-vision.py. Every image is drawn at run time from a seed by
_png.py, so the right answer is known exactly and scored without a judge.

The first task type is a bar chart: read each bar's value off a labelled axis.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass

from _png import Canvas, text_width

WHITE, BLACK, GRID, BAR = (255, 255, 255), (0, 0, 0), (200, 200, 200), (40, 90, 200)
WIDTH, HEIGHT = 640, 480
LEFT, RIGHT, BASELINE = 90, 610, 420
PX_PER_UNIT = 3          # the axis runs 0 to 100, so the plot is 300 px high
BAR_WIDTH = 60
LABELS = "ABCDEFGH"


@dataclass(frozen=True)
class VisionTask:
    key: str
    prompt: str
    images: tuple[bytes, ...]
    schema: dict
    expected: dict[str, int]


def bar_centre(index: int, bars: int) -> int:
    """The x pixel at the middle of bar `index` of `bars`."""
    slot = (RIGHT - LEFT) // bars
    return LEFT + slot * index + slot // 2


def chart_task(seed: int, bars: int) -> VisionTask:
    """A bar chart of `bars` values, each a multiple of 5 from 5 to 95."""
    rng = random.Random(seed)
    expected = {LABELS[i]: rng.randrange(1, 20) * 5 for i in range(bars)}

    c = Canvas(WIDTH, HEIGHT, WHITE)
    for tick in range(0, 101, 10):
        y = BASELINE - tick * PX_PER_UNIT
        c.rect(LEFT, y, RIGHT - LEFT, 1, BLACK if tick == 0 else GRID)
        c.text(LEFT - 12 - text_width(str(tick), 2), y - 7, str(tick), BLACK, scale=2)
    c.rect(LEFT, BASELINE - 100 * PX_PER_UNIT, 1, 100 * PX_PER_UNIT, BLACK)
    for i, (label, value) in enumerate(expected.items()):
        x = bar_centre(i, bars)
        c.rect(x - BAR_WIDTH // 2, BASELINE - value * PX_PER_UNIT,
               BAR_WIDTH, value * PX_PER_UNIT, BAR)
        c.text(x - text_width(label, 3) // 2, BASELINE + 12, label, BLACK, scale=3)

    return VisionTask(
        key=f"chart_{bars}_s{seed}",
        prompt=(f"The image is a bar chart with {bars} bars labelled "
                f"{LABELS[0]} to {LABELS[bars - 1]}. Read the value of each bar from "
                f"the vertical axis. Every value is a multiple of 5. Reply with a JSON "
                f"object that gives each label its value as an integer."),
        images=(c.png(),),
        schema={"type": "object",
                "properties": {label: {"type": "integer"} for label in expected},
                "required": list(expected), "additionalProperties": False},
        expected=expected,
    )


def evaluate(task: VisionTask, text: str) -> dict:
    """Score one reply. A chart is right only when every bar is right and the
    reply names exactly the chart's bars."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"valid_json": False, "n_pass": 0, "n_checks": len(task.expected), "ok": False}
    answer = parsed if isinstance(parsed, dict) else {}
    # type() and not isinstance(): True == 1 in Python, and a bool is not a reading.
    n_pass = sum(1 for label, value in task.expected.items()
                 if type(answer.get(label)) is int and answer[label] == value)
    return {"valid_json": True, "n_pass": n_pass, "n_checks": len(task.expected),
            "ok": n_pass == len(task.expected) and set(answer) == set(task.expected)}


TASKS = {t.key: t for t in (chart_task(seed, 5) for seed in (11, 12, 13))}
