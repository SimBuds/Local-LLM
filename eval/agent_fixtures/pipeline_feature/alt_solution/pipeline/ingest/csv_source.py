"""Listings from a CSV export. Headers vary by exporter, so they are mapped."""

import csv

from pipeline.ingest.normalize import build_listing
from pipeline.text import key

# header as exported -> canonical field. A column not named here is ignored.
ALIASES = {
    "id": "id", "ref": "id",
    "title": "title", "role": "title",
    "company": "company", "employer": "company",
    "salary": "salary", "pay": "salary",
    "posted": "posted", "date": "posted",
    "tags": "tags",
}


def load_csv(path):
    listings = []
    with open(path, newline="", encoding="utf-8") as f:
        for line_no, row in enumerate(csv.DictReader(f), 2):
            raw = {}
            for header, value in row.items():
                field = ALIASES.get(key(header or ""))
                if key(header or "") in ("region", "area"):
                    raw["region"] = value
                if field:
                    raw[field] = value
            listings.append(build_listing(raw, f"{path}:{line_no}"))
    return listings
