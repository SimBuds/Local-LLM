"""Listings from the partner feed: one JSON object per line."""

import json

from pipeline.errors import RecordError
from pipeline.ingest.normalize import build_listing


def load_jsonl(path):
    listings = []
    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            where = f"{path}:{line_no}"
            try:
                doc = json.loads(line)
            except json.JSONDecodeError:
                raise RecordError(f"{where}: not JSON") from None
            if not isinstance(doc, dict):
                raise RecordError(f"{where}: not an object")
            job = doc.get("job") or {}
            pay = doc.get("pay") or {}
            meta = doc.get("meta") or {}
            raw = {
                "id": job.get("ref"),
                "title": job.get("role"),
                "company": job.get("employer"),
                "salary": pay.get("annual"),
                "posted": meta.get("posted"),
                "tags": job.get("tags"),
            }
            if isinstance(doc.get("meta"), dict):
                raw["region"] = doc["meta"].get("region")
            listings.append(build_listing(raw, where))
    return listings
