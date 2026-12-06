"""Turns one raw record, keyed by canonical field name, into a Listing."""

from pipeline.dates import parse_day
from pipeline.errors import RecordError
from pipeline.models import Listing
from pipeline.text import clean, key

REQUIRED = ("id", "title", "company", "salary", "posted")


def parse_salary(value, where):
    text = str(value).strip().lower().replace(",", "")
    scale = 1
    if text.endswith("k"):
        text, scale = text[:-1], 1000
    if not text.isdigit():
        raise RecordError(f"{where}: bad salary {value!r}")
    return int(text) * scale


def parse_tags(value):
    if value is None:
        return ()
    parts = value.split(";") if isinstance(value, str) else value
    return tuple(sorted({key(p) for p in parts if key(p)}))


def parse_region(value):
    return key(value or "") or "unknown"


def build_listing(raw, where):
    missing = [f for f in REQUIRED if not clean(raw.get(f) or "")]
    if missing:
        raise RecordError(f"{where}: missing {', '.join(missing)}")
    return Listing(
        id=clean(raw["id"]),
        title=clean(raw["title"]),
        company=clean(raw["company"]),
        salary=parse_salary(raw["salary"], where),
        posted=parse_day(raw["posted"], where),
        tags=parse_tags(raw.get("tags")),
        region=parse_region(raw.get("region")),
    )
