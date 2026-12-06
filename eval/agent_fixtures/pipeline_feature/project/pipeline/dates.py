"""Dates as the sources write them."""

from datetime import datetime

from pipeline.errors import RecordError

FORMATS = ("%Y-%m-%d", "%d/%m/%Y")


def parse_day(text, where):
    for fmt in FORMATS:
        try:
            return datetime.strptime(str(text).strip(), fmt).date()
        except ValueError:
            continue
    raise RecordError(f"{where}: bad date {text!r}")


def age_days(posted, today):
    return (today - posted).days
