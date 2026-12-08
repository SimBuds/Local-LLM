"""
Image tasks for run-vision.py. Every image is drawn at run time from a seed by
_png.py, so the right answer is known exactly and scored without a judge.

Five task types, each answered as a flat JSON object:

  chart   read each bar's value off a labelled axis          (integers)
  table   read every cell of a grid of numbers               (integers)
  digits  read back lines of random digits                   (strings)
  count   count the squares of each colour                   (integers)
  diff    say which bars differ between two charts           (booleans)
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass

from _png import GLYPH_H, Canvas, text_width

WHITE, BLACK, GRID, BAR = (255, 255, 255), (0, 0, 0), (200, 200, 200), (40, 90, 200)
WIDTH, HEIGHT = 640, 480
LEFT, RIGHT, BASELINE = 90, 610, 420
PX_PER_UNIT = 3          # the axis runs 0 to 100, so the plot is 300 px high
LABELS = "ABCDEFGH"
TABLE_SCALE = 3
SQUARE = 40
SHAPE_COLOURS = {"red": (220, 40, 40), "green": (40, 160, 60),
                 "blue": (40, 90, 200), "yellow": (240, 200, 0)}
JSON_TYPES = {int: "integer", str: "string", bool: "boolean"}


@dataclass(frozen=True)
class VisionTask:
    key: str
    prompt: str
    images: tuple[bytes, ...]
    schema: dict
    expected: dict[str, int | str | bool]


def _schema(expected: dict, **extra) -> dict:
    """One required property per expected key, typed as its value is."""
    return {"type": "object",
            "properties": {k: {"type": JSON_TYPES[type(v)], **extra} for k, v in expected.items()},
            "required": list(expected), "additionalProperties": False}


# --- bar charts ---------------------------------------------------------------

def bar_centre(index: int, bars: int) -> int:
    """The x pixel at the middle of bar `index` of `bars`."""
    slot = (RIGHT - LEFT) // bars
    return LEFT + slot * index + slot // 2


def _draw_chart(values: dict[str, int], grid: int) -> bytes:
    bars = len(values)
    width = min(60, (RIGHT - LEFT) // bars - 16)
    c = Canvas(WIDTH, HEIGHT, WHITE)
    for tick in range(0, 101, grid):
        y = BASELINE - tick * PX_PER_UNIT
        c.rect(LEFT, y, RIGHT - LEFT, 1, BLACK if tick == 0 else GRID)
        c.text(LEFT - 12 - text_width(str(tick), 2), y - 7, str(tick), BLACK, scale=2)
    c.rect(LEFT, BASELINE - 100 * PX_PER_UNIT, 1, 100 * PX_PER_UNIT, BLACK)
    for i, (label, value) in enumerate(values.items()):
        x = bar_centre(i, bars)
        c.rect(x - width // 2, BASELINE - value * PX_PER_UNIT, width, value * PX_PER_UNIT, BAR)
        c.text(x - text_width(label, 3) // 2, BASELINE + 12, label, BLACK, scale=3)
    return c.png()


def _chart_values(rng: random.Random, bars: int) -> dict[str, int]:
    return {LABELS[i]: rng.randrange(1, 20) * 5 for i in range(bars)}


def chart_task(seed: int, bars: int, grid: int = 10) -> VisionTask:
    """A bar chart of `bars` values, each a multiple of 5 from 5 to 95, with a
    labelled gridline every `grid` units. A wider grid means more of the values
    sit between lines and have to be judged by eye."""
    expected = _chart_values(random.Random(seed), bars)
    return VisionTask(
        key=f"chart_{bars}_s{seed}" if grid == 10 else f"chart_{bars}_g{grid}_s{seed}",
        prompt=(f"The image is a bar chart with {bars} bars labelled "
                f"{LABELS[0]} to {LABELS[bars - 1]}. Read the value of each bar from "
                f"the vertical axis. Every value is a multiple of 5. Reply with a JSON "
                f"object that gives each label its value as an integer."),
        images=(_draw_chart(expected, grid),),
        schema=_schema(expected),
        expected=expected,
    )


def diff_task(seed: int, bars: int) -> VisionTask:
    """Two charts with the same labels. Between one and all but one of the bars
    change value, and the answer says which."""
    rng = random.Random(seed)
    first = _chart_values(rng, bars)
    changed = set(rng.sample(list(first), rng.randrange(1, min(4, bars))))
    second = {label: rng.choice([v for v in range(5, 100, 5) if abs(v - value) >= 10])
              if label in changed else value for label, value in first.items()}
    expected = {label: label in changed for label in first}
    return VisionTask(
        key=f"diff_{bars}_s{seed}",
        prompt=(f"The two images are bar charts with the same {bars} bars, labelled "
                f"{LABELS[0]} to {LABELS[bars - 1]}. For each label, say whether its bar "
                f"has a different value in the second image than in the first. Reply "
                f"with a JSON object that gives each label true if it changed and false "
                f"if it did not."),
        images=(_draw_chart(first, 10), _draw_chart(second, 10)),
        schema=_schema(expected),
        expected=expected,
    )


# --- tables and digits --------------------------------------------------------

def table_task(seed: int, rows: int, cols: int) -> VisionTask:
    """A grid of two and three digit numbers, rows lettered and columns numbered."""
    rng = random.Random(seed)
    expected = {f"{LABELS[r]}{col + 1}": rng.randrange(10, 1000)
                for r in range(rows) for col in range(cols)}
    cell_w, cell_h = (WIDTH - 120) // cols, (HEIGHT - 60) // (rows + 1)
    left, top = 90, 30
    c = Canvas(WIDTH, HEIGHT, WHITE)

    def put(text: str, col: int, row: int) -> None:
        """Centre `text` in a cell. Column 0 and row 0 hold the headers."""
        x = (left - cell_w if col == 0 else left + (col - 1) * cell_w)
        cx = 45 if col == 0 else x + cell_w // 2
        cy = top + row * cell_h + cell_h // 2
        c.text(cx - text_width(text, TABLE_SCALE) // 2, cy - GLYPH_H * TABLE_SCALE // 2,
               text, BLACK, scale=TABLE_SCALE)

    for r in range(rows + 2):
        c.rect(left, top + r * cell_h, cols * cell_w, 1, GRID)
    for col in range(cols + 1):
        c.rect(left + col * cell_w, top, 1, (rows + 1) * cell_h, GRID)
    for col in range(cols):
        put(str(col + 1), col + 1, 0)
    for r in range(rows):
        put(LABELS[r], 0, r + 1)
        for col in range(cols):
            put(str(expected[f"{LABELS[r]}{col + 1}"]), col + 1, r + 1)

    return VisionTask(
        key=f"table_{rows}x{cols}_s{seed}",
        prompt=(f"The image is a table of numbers with {rows} rows labelled "
                f"{LABELS[0]} to {LABELS[rows - 1]} and {cols} columns labelled 1 to {cols}. "
                f"Reply with a JSON object that gives every cell its number as an "
                f"integer. The key for a cell is its row letter followed by its column "
                f"number, for example A1."),
        images=(c.png(),),
        schema=_schema(expected),
        expected=expected,
    )


def digits_task(seed: int, lines: int, length: int, scale: int) -> VisionTask:
    """`lines` rows of `length` random digits. A smaller `scale` is smaller print."""
    rng = random.Random(seed)
    expected = {f"line{i + 1}": "".join(rng.choice("0123456789") for _ in range(length))
                for i in range(lines)}
    pitch = (GLYPH_H + 5) * scale
    block_w, block_h = text_width("0" * length, scale), lines * pitch - 5 * scale
    if block_w > WIDTH - 40 or block_h > HEIGHT - 40:
        raise ValueError(f"{lines} lines of {length} digits at scale {scale} do not fit "
                         f"a {WIDTH}x{HEIGHT} image")
    c = Canvas(WIDTH, HEIGHT, WHITE)
    for i, text in enumerate(expected.values()):
        c.text((WIDTH - block_w) // 2, (HEIGHT - block_h) // 2 + i * pitch, text, BLACK,
               scale=scale)
    return VisionTask(
        key=f"digits_{lines}x{length}_s{seed}",
        prompt=(f"The image shows {lines} lines of {length} digits each. Reply with a "
                f"JSON object that gives each line as a string of its digits, with keys "
                f"line1 to line{lines} from top to bottom."),
        images=(c.png(),),
        schema=_schema(expected, pattern=f"^[0-9]{{{length}}}$"),
        expected=expected,
    )


# --- counting -----------------------------------------------------------------

def count_task(seed: int) -> VisionTask:
    """Coloured squares scattered without overlap. Count each colour."""
    rng = random.Random(seed)
    expected = {name: rng.randrange(1, 8) for name in SHAPE_COLOURS}
    cell = 80                                   # one square per cell, so none overlap
    cells = [(cx, cy) for cx in range(WIDTH // cell) for cy in range(HEIGHT // cell)]
    rng.shuffle(cells)
    c = Canvas(WIDTH, HEIGHT, WHITE)
    for name, n in expected.items():
        for _ in range(n):
            cx, cy = cells.pop()
            c.rect(cx * cell + rng.randrange(cell - SQUARE), cy * cell + rng.randrange(cell - SQUARE),
                   SQUARE, SQUARE, SHAPE_COLOURS[name])
    names = list(expected)
    return VisionTask(
        key=f"count_s{seed}",
        prompt=(f"The image shows coloured squares on a white background. Count the "
                f"squares of each colour: {', '.join(names[:-1])} and {names[-1]}. Reply "
                f"with a JSON object that gives each colour its count as an integer."),
        images=(c.png(),),
        schema=_schema(expected),
        expected=expected,
    )


# --- scoring ------------------------------------------------------------------

def evaluate(task: VisionTask, text: str) -> dict:
    """Score one reply. An image is right only when every value is right and the
    reply names exactly the keys asked for."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"valid_json": False, "n_pass": 0, "n_checks": len(task.expected), "ok": False}
    answer = parsed if isinstance(parsed, dict) else {}
    # Same type as well as equal: True == 1 in Python, and "40" is not a reading of 40.
    n_pass = sum(1 for key, value in task.expected.items()
                 if type(answer.get(key)) is type(value) and answer[key] == value)
    return {"valid_json": True, "n_pass": n_pass, "n_checks": len(task.expected),
            "ok": n_pass == len(task.expected) and set(answer) == set(task.expected)}


# chart_5_s11 is the easy anchor: qwen4 read it 2 of 2 in the first run
# (TESTING-HISTORY.md, *Image benchmark: the first task*).
TASKS = {t.key: t for t in (
    chart_task(11, 5),
    chart_task(21, 8, grid=20),
    chart_task(22, 8, grid=20),
    table_task(31, 4, 3),
    table_task(32, 6, 4),
    digits_task(41, 4, 8, 4),
    digits_task(42, 8, 12, 2),
    count_task(51),
    count_task(52),
    diff_task(61, 5),
    diff_task(62, 8),
)}
