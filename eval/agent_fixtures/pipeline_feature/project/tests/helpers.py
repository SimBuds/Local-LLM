"""Builders shared by the tests."""

import tempfile
from datetime import date
from pathlib import Path

from pipeline.config import validate
from pipeline.models import Listing

TODAY = date(2026, 3, 10)

BASE = {"id": "T-1", "title": "Data Engineer", "company": "Northwind Freight",
        "salary": 95000, "posted": date(2026, 3, 1), "tags": ("python", "sql")}


def listing(**changes):
    return Listing(**{**BASE, **changes})


def config(**settings):
    return validate(settings)


def temp_file(case, name, text):
    """Write `text` to a file that is removed when the test ends."""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    path = Path(folder.name) / name
    path.write_text(text, encoding="utf-8")
    return str(path)
